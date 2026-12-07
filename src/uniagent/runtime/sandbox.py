import asyncio
import contextlib
import json
from datetime import datetime, timedelta
from typing import Any

from agents.result import RunResultBase
from agents.sandbox import SandboxArchiveLimits, SandboxRunConfig, sandboxes
from agents.sandbox.session.sandbox_session_state import SandboxSessionState
from agents.sandbox.snapshot import NoopSnapshotSpec
from nonebot import logger
from nonebot_plugin_orm import get_session
from sqlalchemy import delete, select

from ..config import Config, plugin_config
from ..models import SandboxState, utcnow

try:
    from docker import from_env as _docker_from_env
except ImportError:
    _docker_from_env = None

_UnixLocalSandboxClient: Any = getattr(sandboxes, "UnixLocalSandboxClient", None)


class SandboxStateStore:
    """Persist, restore, and idle-reap SDK SandboxSessionState records."""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._live_sessions: dict[str, Any] = {}
        self._live_last_used: dict[str, datetime] = {}
        self._reaper_task: asyncio.Task[None] | None = None
        self._docker_client: Any = None

    def is_available(self) -> bool:
        backend = self._cfg.uniagent_sandbox_backend
        if backend == "local":
            return _UnixLocalSandboxClient is not None
        if backend == "docker":
            image = (self._cfg.uniagent_sandbox_image or "").strip()
            return bool(image) and _docker_from_env is not None
        return False

    async def _backend_kwargs(self) -> dict[str, Any]:
        if not self.is_available():
            return {}
        if self._cfg.uniagent_sandbox_backend == "local":
            return {
                "client": _UnixLocalSandboxClient(),
                "snapshot": NoopSnapshotSpec(),
                "archive_limits": SandboxArchiveLimits(),
            }
        if self._docker_client is None:
            assert _docker_from_env is not None
            self._docker_client = await asyncio.to_thread(_docker_from_env, timeout=15)
        image = (self._cfg.uniagent_sandbox_image or "").strip()
        return {
            "client": sandboxes.DockerSandboxClient(self._docker_client),
            "options": sandboxes.DockerSandboxClientOptions(
                image=image,
                network_mode=self._cfg.uniagent_sandbox_network,
            ),
            "snapshot": NoopSnapshotSpec(),
            "archive_limits": SandboxArchiveLimits(),
        }

    async def load_state(self, session_key: str) -> SandboxSessionState | None:
        if self._cfg.uniagent_sandbox_mode != "persistent":
            return None
        async with get_session() as sess:
            row = await sess.scalar(
                select(SandboxState).where(SandboxState.session_key == session_key)
            )
            if row is None:
                return None
            ttl = self._cfg.uniagent_sandbox_idle_ttl
            if ttl > 0:
                updated = row.updated_at
                if updated.tzinfo is None:
                    updated = updated.replace(tzinfo=utcnow().tzinfo)
                if utcnow() - updated > timedelta(seconds=ttl):
                    await sess.delete(row)
                    await sess.commit()
                    return None
            return SandboxSessionState.model_validate_json(row.session_state_json)

    async def save_state(
        self,
        session_key: str,
        agent_name: str,
        state: SandboxSessionState | dict[str, Any],
    ) -> None:
        if self._cfg.uniagent_sandbox_mode != "persistent":
            return
        payload = (
            state.model_dump_json()
            if hasattr(state, "model_dump_json")
            else json.dumps(state, ensure_ascii=False)
        )
        now = utcnow()
        async with get_session() as sess:
            row = await sess.scalar(
                select(SandboxState).where(SandboxState.session_key == session_key)
            )
            if row is None:
                sess.add(
                    SandboxState(
                        session_key=session_key,
                        agent_name=agent_name,
                        session_state_json=payload,
                        updated_at=now,
                        created_at=now,
                    )
                )
            else:
                row.agent_name = agent_name
                row.session_state_json = payload
                row.updated_at = now
            await sess.commit()

    async def capture_result(
        self,
        session_key: str,
        agent_name: str,
        result: RunResultBase,
    ) -> None:
        """Capture live sandbox session or serialized resume state produced by Runner."""
        if self._cfg.uniagent_sandbox_mode != "persistent":
            return
        live = getattr(result, "_sandbox_session", None)
        if live is not None:
            self._live_sessions[session_key] = live
            self._live_last_used[session_key] = utcnow()
            live_state = getattr(live, "state", None)
            if live_state is not None:
                await self.save_state(session_key, agent_name, live_state)
                return
        resume_state = getattr(result, "_sandbox_resume_state", None)
        if isinstance(resume_state, dict) and resume_state:
            await self.save_state(session_key, agent_name, resume_state)

    async def make_run_config(self, session_key: str) -> SandboxRunConfig | None:
        kwargs = await self._backend_kwargs()
        if self._cfg.uniagent_sandbox_mode == "persistent":
            live = self._live_sessions.get(session_key)
            if live is not None:
                self._live_last_used[session_key] = utcnow()
                kwargs["session"] = live
            else:
                state = await self.load_state(session_key)
                if state is not None:
                    kwargs["session_state"] = state
        return SandboxRunConfig(**kwargs) if kwargs else None

    async def reap_idle(self) -> int:
        """Shutdown live in-process sandbox sessions idle past uniagent_sandbox_idle_ttl."""
        ttl = self._cfg.uniagent_sandbox_idle_ttl
        if ttl <= 0:
            return 0
        now = utcnow()
        expired = [
            key
            for key, last_used in list(self._live_last_used.items())
            if now - last_used > timedelta(seconds=ttl)
        ]
        reaped = 0
        for key in expired:
            self._live_last_used.pop(key, None)
            live = self._live_sessions.pop(key, None)
            if live is not None and hasattr(live, "shutdown"):
                try:
                    await live.shutdown()
                    reaped += 1
                except Exception as exc:
                    logger.warning(f"[uniagent] failed to reap idle sandbox '{key}': {exc}")
            elif live is not None:
                reaped += 1
        return reaped

    def start_reaper(self) -> None:
        """Start background idle-sandbox reaper when persistent mode and TTL are enabled."""
        if (
            self._cfg.uniagent_sandbox_mode != "persistent"
            or self._cfg.uniagent_sandbox_idle_ttl <= 0
            or (self._reaper_task is not None and not self._reaper_task.done())
        ):
            return
        interval = max(10, min(60, self._cfg.uniagent_sandbox_idle_ttl // 2 or 10))

        async def _loop() -> None:
            while True:
                await asyncio.sleep(interval)
                await self.reap_idle()

        self._reaper_task = asyncio.create_task(_loop())

    async def stop_reaper(self) -> None:
        if self._reaper_task is not None and not self._reaper_task.done():
            self._reaper_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reaper_task
        self._reaper_task = None

    async def list_states(self) -> list[tuple[str, str]]:
        async with get_session() as sess:
            rows = list(
                (await sess.scalars(select(SandboxState).order_by(SandboxState.session_key))).all()
            )
        return [(r.session_key, r.agent_name) for r in rows]

    async def release(self, session_key: str) -> bool:
        self._live_last_used.pop(session_key, None)
        live = self._live_sessions.pop(session_key, None)
        if live is not None and hasattr(live, "shutdown"):
            try:
                await live.shutdown()
            except Exception as exc:
                logger.warning(f"[uniagent] failed to shutdown sandbox '{session_key}': {exc}")

        async with get_session() as sess:
            res = await sess.execute(
                delete(SandboxState).where(SandboxState.session_key == session_key)
            )
            await sess.commit()
            return bool(res.rowcount)

    async def shutdown_all(self) -> None:
        await self.stop_reaper()
        self._live_last_used.clear()
        for key in list(self._live_sessions):
            live = self._live_sessions.pop(key, None)
            if live is not None and hasattr(live, "shutdown"):
                try:
                    await live.shutdown()
                except Exception as exc:
                    logger.warning(f"[uniagent] sandbox shutdown error '{key}': {exc}")
        if self._docker_client is not None:
            with contextlib.suppress(Exception):
                self._docker_client.close()
            self._docker_client = None


sandbox_store = SandboxStateStore(plugin_config)


def sandbox_available() -> bool:
    """Return True when a configured sandbox backend (e.g. Docker) is ready."""
    return sandbox_store.is_available()
