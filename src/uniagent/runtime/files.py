"""Persisted per-session uploaded file store with TTL and quota management."""

import asyncio
import contextlib
import mimetypes
import re
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

from agents.sandbox.entries import LocalDir
from agents.sandbox.manifest import Manifest
from agents.sandbox.workspace_paths import SandboxPathGrant
from nonebot import logger
from nonebot_plugin_orm import get_session
from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, desc, select

from ..config import Config, plugin_config
from ..models import UniAgentFile, utcnow

_UNSAFE_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _sanitize_filename(raw_name: str | None) -> str:
    base = Path(raw_name or "").name.strip()
    cleaned = _UNSAFE_CHARS.sub("_", base).strip(". ")
    return cleaned[:180] or "attachment.bin"


def _write_atomic(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.{uuid4().hex}.part"
    try:
        tmp.write_bytes(data)
        tmp.replace(dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _unlink_quiet(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)


def _is_expired(expires_at: datetime | None, now: datetime) -> bool:
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=now.tzinfo)
    return expires_at <= now


class SessionFile(BaseModel):
    """Metadata and local path handle for a persisted session file."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    id: str
    session_key: str
    name: str
    mime_type: str
    size: int
    sha256: str
    path: Path
    created_at: datetime
    expires_at: datetime | None = None

    def read_bytes(self) -> bytes:
        return self.path.read_bytes()

    async def aread_bytes(self) -> bytes:
        return await asyncio.to_thread(self.path.read_bytes)


class SessionFileStore:
    """Persist uploaded attachments per session_key with TTL and quota eviction."""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg

    def base_dir(self) -> Path:
        if self._cfg.uniagent_files_dir:
            return Path(self._cfg.uniagent_files_dir).resolve()
        try:
            import nonebot_plugin_localstore as store

            return (store.get_plugin_data_dir() / "files").resolve()
        except Exception:
            return (Path.cwd() / "data" / "uniagent" / "files").resolve()

    def session_dir(self, session_key: str) -> Path:
        digest = sha256(session_key.encode("utf-8")).hexdigest()[:24]
        return self.base_dir() / digest

    def _to_handle(self, row: UniAgentFile) -> SessionFile:
        return SessionFile(
            id=row.id,
            session_key=row.session_key,
            name=row.name,
            mime_type=row.mime_type,
            size=row.size,
            sha256=row.sha256,
            path=self.base_dir() / row.storage_path,
            created_at=row.created_at,
            expires_at=row.expires_at,
        )

    async def save(
        self,
        session_key: str,
        *,
        name: str,
        data: bytes,
        mime_type: str | None = None,
    ) -> SessionFile:
        safe_name = _sanitize_filename(name)
        file_id = f"f_{uuid4().hex[:12]}"
        resolved_mime = (
            mime_type
            or mimetypes.guess_type(safe_name)[0]
            or "application/octet-stream"
        )
        digest = sha256(data).hexdigest()
        now = utcnow()
        ttl = self._cfg.uniagent_file_ttl
        expires_at = (now + timedelta(seconds=ttl)) if ttl > 0 else None

        sdir = self.session_dir(session_key)
        disk_name = f"{file_id}_{safe_name}"
        dest = sdir / disk_name
        rel_path = dest.relative_to(self.base_dir()).as_posix()

        await asyncio.to_thread(_write_atomic, dest, data)

        row = UniAgentFile(
            id=file_id,
            session_key=session_key,
            name=safe_name,
            mime_type=resolved_mime,
            size=len(data),
            sha256=digest,
            storage_path=rel_path,
            created_at=now,
            expires_at=expires_at,
        )
        evicted_paths: list[Path] = []
        try:
            async with get_session() as sess:
                sess.add(row)
                await sess.flush()

                rows = list(
                    (
                        await sess.scalars(
                            select(UniAgentFile)
                            .where(UniAgentFile.session_key == session_key)
                            .order_by(desc(UniAgentFile.created_at), desc(UniAgentFile.id))
                        )
                    ).all()
                )
                max_files = self._cfg.uniagent_max_session_files
                max_bytes = self._cfg.uniagent_max_session_file_bytes
                kept_count = 0
                kept_bytes = 0
                for existing in rows:
                    expired = _is_expired(existing.expires_at, now)
                    over_count = kept_count >= max_files
                    over_bytes = (
                        max_bytes > 0
                        and kept_count > 0
                        and kept_bytes + existing.size > max_bytes
                    )
                    if expired or over_count or over_bytes:
                        evicted_paths.append(self.base_dir() / existing.storage_path)
                        await sess.delete(existing)
                    else:
                        kept_count += 1
                        kept_bytes += existing.size
                await sess.commit()
        except BaseException:
            await asyncio.to_thread(_unlink_quiet, dest)
            raise

        for path in evicted_paths:
            await asyncio.to_thread(_unlink_quiet, path)

        return SessionFile(
            id=file_id,
            session_key=session_key,
            name=safe_name,
            mime_type=resolved_mime,
            size=len(data),
            sha256=digest,
            path=dest,
            created_at=now,
            expires_at=expires_at,
        )

    async def list_files(self, session_key: str, *, limit: int = 20) -> list[SessionFile]:
        now = utcnow()
        async with get_session() as sess:
            rows = list(
                (
                    await sess.scalars(
                        select(UniAgentFile)
                        .where(UniAgentFile.session_key == session_key)
                        .order_by(desc(UniAgentFile.created_at), desc(UniAgentFile.id))
                        .limit(max(1, limit))
                    )
                ).all()
            )
        results: list[SessionFile] = []
        for row in rows:
            if _is_expired(row.expires_at, now):
                continue
            handle = self._to_handle(row)
            if handle.path.is_file():
                results.append(handle)
        return results

    async def get_file(
        self, session_key: str, file_ref: str | None = None
    ) -> SessionFile | None:
        now = utcnow()
        ref = file_ref.strip() if isinstance(file_ref, str) and file_ref.strip() else None
        async with get_session() as sess:
            if ref is None:
                rows = list(
                    (
                        await sess.scalars(
                            select(UniAgentFile)
                            .where(UniAgentFile.session_key == session_key)
                            .order_by(desc(UniAgentFile.created_at), desc(UniAgentFile.id))
                            .limit(5)
                        )
                    ).all()
                )
            else:
                by_id = await sess.scalar(
                    select(UniAgentFile).where(
                        UniAgentFile.session_key == session_key,
                        UniAgentFile.id == ref,
                    )
                )
                if by_id is not None:
                    rows = [by_id]
                else:
                    rows = list(
                        (
                            await sess.scalars(
                                select(UniAgentFile)
                                .where(
                                    UniAgentFile.session_key == session_key,
                                    UniAgentFile.name == ref,
                                )
                                .order_by(desc(UniAgentFile.created_at), desc(UniAgentFile.id))
                                .limit(5)
                            )
                        ).all()
                    )
        for row in rows:
            if _is_expired(row.expires_at, now):
                continue
            handle = self._to_handle(row)
            if handle.path.is_file():
                return handle
        return None

    async def purge_expired(self, *, session_key: str | None = None) -> int:
        now = utcnow()
        removed_paths: list[Path] = []
        async with get_session() as sess:
            stmt = select(UniAgentFile).where(UniAgentFile.expires_at.is_not(None))
            if session_key is not None:
                stmt = stmt.where(UniAgentFile.session_key == session_key)
            rows = list((await sess.scalars(stmt)).all())
            for row in rows:
                if _is_expired(row.expires_at, now):
                    removed_paths.append(self.base_dir() / row.storage_path)
                    await sess.delete(row)
            if removed_paths:
                await sess.commit()
        for path in removed_paths:
            await asyncio.to_thread(_unlink_quiet, path)
        return len(removed_paths)

    async def clear_session(self, session_key: str) -> int:
        removed_paths: list[Path] = []
        async with get_session() as sess:
            rows = list(
                (
                    await sess.scalars(
                        select(UniAgentFile).where(UniAgentFile.session_key == session_key)
                    )
                ).all()
            )
            for row in rows:
                removed_paths.append(self.base_dir() / row.storage_path)
            if rows:
                await sess.execute(
                    delete(UniAgentFile).where(UniAgentFile.session_key == session_key)
                )
                await sess.commit()
        for path in removed_paths:
            await asyncio.to_thread(_unlink_quiet, path)
        return len(removed_paths)


file_store = SessionFileStore(plugin_config)


async def save_session_file(
    session_key: str,
    *,
    name: str,
    data: bytes,
    mime_type: str | None = None,
) -> SessionFile:
    return await file_store.save(session_key, name=name, data=data, mime_type=mime_type)


async def list_session_files(session_key: str, *, limit: int = 20) -> list[SessionFile]:
    return await file_store.list_files(session_key, limit=limit)


async def get_session_file(
    session_key: str, file_ref: str | None = None
) -> SessionFile | None:
    return await file_store.get_file(session_key, file_ref)


def format_sandbox_uploads_index(files: list[SessionFile]) -> str:
    """Render a compact index of persisted session files mounted under uploads/."""
    lines = [
        "## Session Uploads",
        "Uploaded files for this session are mounted read-only under `uploads/`:",
    ]
    for item in files:
        lines.append(
            f"- `uploads/{item.path.name}` (file_id={item.id}, name={item.name}, "
            f"type={item.mime_type}, size={item.size} bytes)"
        )
    return "\n".join(lines)


def make_sandbox_upload_overrides(
    base_manifest: Any,
    session_dir: Path,
    *,
    include_host_grant: bool = False,
) -> dict[str, Any]:
    """Attach a session's persisted file directory read-only at uploads/ in a manifest."""
    manifest = (
        base_manifest.model_copy(deep=True)
        if isinstance(base_manifest, Manifest)
        else Manifest()
    )
    entries = dict(manifest.entries)
    entries.setdefault("uploads", LocalDir(src=session_dir))
    manifest.entries = entries

    if include_host_grant:
        grants = list(manifest.extra_path_grants)
        host_str = str(session_dir)
        if all(g.host_path != host_str for g in grants):
            grants.append(
                SandboxPathGrant(
                    path="/uploads",
                    host_path=host_str,
                    read_only=True,
                    description="Persisted session uploaded files",
                )
            )
        manifest.extra_path_grants = tuple(grants)
    return {"default_manifest": manifest}


async def safe_purge_expired() -> int:
    try:
        return await file_store.purge_expired()
    except Exception as exc:
        logger.debug(f"[uniagent] skipped file_store purge: {exc}")
        return 0
