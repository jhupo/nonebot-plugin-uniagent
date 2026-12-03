from typing import Any, Literal

from agents.mcp import (
    MCPServer,
    MCPServerManager,
    MCPServerSse,
    MCPServerStdio,
    MCPServerStreamableHttp,
)
from nonebot import logger
from nonebot_plugin_orm import get_session
from sqlalchemy import delete, select

from ..config import Config, MCPServerProfile, plugin_config
from ..models import MCPServerRecord, utcnow


def _instantiate_mcp_server(name: str, profile: MCPServerProfile) -> MCPServer:
    if profile.transport == "stdio":
        if not profile.command:
            raise ValueError(f"MCP server '{name}' with transport='stdio' requires 'command'.")
        params: dict[str, Any] = {"command": profile.command, "args": list(profile.args)}
        if profile.env:
            params["env"] = dict(profile.env)
        return MCPServerStdio(
            params=params,  # type: ignore[arg-type]
            name=name,
            cache_tools_list=profile.cache_tools_list,
            client_session_timeout_seconds=profile.timeout,
        )

    if profile.transport == "sse":
        if not profile.url:
            raise ValueError(f"MCP server '{name}' with transport='sse' requires 'url'.")
        params = {"url": profile.url}
        if profile.headers:
            params["headers"] = dict(profile.headers)
        return MCPServerSse(
            params=params,  # type: ignore[arg-type]
            name=name,
            cache_tools_list=profile.cache_tools_list,
            client_session_timeout_seconds=profile.timeout,
        )

    if profile.transport == "streamable_http":
        if not profile.url:
            raise ValueError(
                f"MCP server '{name}' with transport='streamable_http' requires 'url'."
            )
        params = {"url": profile.url}
        if profile.headers:
            params["headers"] = dict(profile.headers)
        return MCPServerStreamableHttp(
            params=params,  # type: ignore[arg-type]
            name=name,
            cache_tools_list=profile.cache_tools_list,
            client_session_timeout_seconds=profile.timeout,
        )

    raise ValueError(f"Unsupported MCP transport '{profile.transport}' for '{name}'.")


class ManagedMCPRegistry:
    """Static + ORM-backed dynamic MCP server registry managed via SDK MCPServerManager."""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._servers: dict[str, MCPServer] = {}
        self._sources: dict[str, str] = {}
        self._transports: dict[str, str] = {}
        self._manager: MCPServerManager | None = None
        self._static_loaded = False

    def _ensure_static(self) -> None:
        if self._static_loaded:
            return
        self._static_loaded = True
        for name, profile in self._cfg.uniagent_mcp_servers.items():
            self._servers[name] = _instantiate_mcp_server(name, profile)
            self._sources[name] = "static"
            self._transports[name] = profile.transport
        if self._servers:
            self._manager = MCPServerManager(
                list(self._servers.values()),
                connect_in_parallel=True,
                drop_failed_servers=True,
            )

    def get_servers(self, *names: str) -> list[MCPServer]:
        """Synchronously return instantiated MCPServer objects (safe at import time)."""
        self._ensure_static()
        if not names:
            return list(self._servers.values())
        result: list[MCPServer] = []
        for name in names:
            if name not in self._servers:
                raise KeyError(f"Unknown MCP server '{name}'.")
            result.append(self._servers[name])
        return result

    def get_active_servers(self, *names: str) -> list[MCPServer]:
        self._ensure_static()
        if self._manager is None:
            return []
        active_set = set(self._manager.active_servers)
        selected = self.get_servers(*names) if names else list(self._servers.values())
        return [srv for srv in selected if srv in active_set]

    async def _sync_from_db(self) -> None:
        self._ensure_static()
        async with get_session() as sess:
            rows = list(
                (await sess.scalars(select(MCPServerRecord).order_by(MCPServerRecord.name))).all()
            )

        merged_servers: dict[str, MCPServer] = {}
        merged_sources: dict[str, str] = {}
        merged_transports: dict[str, str] = {}
        for name, profile in self._cfg.uniagent_mcp_servers.items():
            merged_servers[name] = _instantiate_mcp_server(name, profile)
            merged_sources[name] = "static"
            merged_transports[name] = profile.transport

        for row in rows:
            if not row.enabled:
                merged_sources[row.name] = "dynamic"
                merged_transports[row.name] = row.transport
                continue
            profile = MCPServerProfile(
                transport=row.transport,  # type: ignore[arg-type]
                command=row.command,
                args=list(row.args or []),
                env=dict(row.env or {}),
                url=row.url,
                headers=dict(row.headers or {}),
            )
            merged_servers[row.name] = _instantiate_mcp_server(row.name, profile)
            merged_sources[row.name] = "dynamic"
            merged_transports[row.name] = row.transport

        self._servers = merged_servers
        self._sources = merged_sources
        self._transports = merged_transports

    async def add_server(
        self,
        name: str,
        *,
        transport: Literal["stdio", "sse", "streamable_http"] = "streamable_http",
        url: str | None = None,
        command: str | None = None,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> MCPServerProfile:
        clean = name.strip()
        if not clean:
            raise ValueError("MCP server name must be non-empty.")
        profile = MCPServerProfile(
            transport=transport,
            url=url,
            command=command,
            args=args or [],
            env=env or {},
            headers=headers or {},
        )
        # Validate parameters eagerly before saving.
        _instantiate_mcp_server(clean, profile)

        async with get_session() as sess:
            row = await sess.scalar(select(MCPServerRecord).where(MCPServerRecord.name == clean))
            if row is None:
                sess.add(
                    MCPServerRecord(
                        name=clean,
                        transport=transport,
                        command=command,
                        args=profile.args,
                        env=profile.env,
                        url=url,
                        headers=profile.headers,
                        enabled=True,
                        updated_at=utcnow(),
                    )
                )
            else:
                row.transport = transport
                row.command = command
                row.args = profile.args
                row.env = profile.env
                row.url = url
                row.headers = profile.headers
                row.enabled = True
                row.updated_at = utcnow()
            await sess.commit()
        return profile

    async def remove_server(self, name: str) -> bool:
        async with get_session() as sess:
            res = await sess.execute(
                delete(MCPServerRecord).where(MCPServerRecord.name == name.strip())
            )
            await sess.commit()
            return bool(res.rowcount)

    async def set_enabled(self, name: str, enabled: bool) -> bool:
        async with get_session() as sess:
            row = await sess.scalar(
                select(MCPServerRecord).where(MCPServerRecord.name == name.strip())
            )
            if row is None:
                return False
            row.enabled = enabled
            row.updated_at = utcnow()
            await sess.commit()
            return True

    async def startup(self) -> None:
        await self._sync_from_db()
        if not self._servers:
            return
        self._manager = MCPServerManager(
            list(self._servers.values()),
            connect_in_parallel=True,
            drop_failed_servers=True,
        )
        await self._manager.connect_all()
        logger.info(
            f"[uniagent] MCP startup: {len(self._manager.active_servers)}/{len(self._servers)}"
        )

    async def reload(self) -> tuple[int, int]:
        if self._manager is not None:
            await self._manager.cleanup_all()
            self._manager = None
        await self._sync_from_db()
        if not self._servers:
            return 0, 0
        self._manager = MCPServerManager(
            list(self._servers.values()),
            connect_in_parallel=True,
            drop_failed_servers=True,
        )
        await self._manager.connect_all()
        return len(self._manager.active_servers), len(self._servers)

    async def shutdown(self) -> None:
        if self._manager is not None:
            await self._manager.cleanup_all()

    async def status_rows(self) -> list[tuple[str, str, str, str]]:
        """Return (name, transport, source, status) for all static + dynamic MCP servers."""
        await self._sync_from_db()
        active = set(self._manager.active_servers) if self._manager else set()
        rows: list[tuple[str, str, str, str]] = []
        for name in sorted(self._sources):
            srv = self._servers.get(name)
            if srv is None:
                state = "disabled"
            elif srv in active:
                state = "active"
            else:
                state = "disconnected"
            rows.append((name, self._transports[name], self._sources[name], state))
        return rows


mcp_registry = ManagedMCPRegistry(plugin_config)


def mcp_servers(*names: str) -> list[MCPServer]:
    """Synchronously return configured MCPServer instances (safe at plugin import time)."""
    return mcp_registry.get_servers(*names)
