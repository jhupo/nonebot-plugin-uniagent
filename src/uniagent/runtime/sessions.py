from pathlib import Path
from typing import Any

import nonebot_plugin_orm as nb_orm
from agents import OpenAIResponsesCompactionSession, Session
from agents.memory.session import SessionABC

from ..config import Config, plugin_config


class _InMemorySession(SessionABC):
    """Lightweight in-process SDK Session implementation for backend='memory'."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self._items: list[dict[str, Any]] = []

    async def get_items(self, limit: int | None = None) -> list[Any]:
        if limit is None:
            return list(self._items)
        if limit <= 0:
            return []
        return list(self._items[-limit:])

    async def add_items(self, items: list[Any]) -> None:
        self._items.extend(items)

    async def pop_item(self) -> Any | None:
        return self._items.pop() if self._items else None

    async def clear_session(self) -> None:
        self._items.clear()


class SessionManager:
    """Create SDK-native Session backends with optional EncryptSession & Compaction wrappers."""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._memory_sessions: dict[str, _InMemorySession] = {}

    async def _get_orm_engine(self) -> Any:
        # nonebot-plugin-orm exposes AsyncEngine instances via _engines (no public get_engine yet).
        engines = getattr(nb_orm, "_engines", {})
        if "uniagent" in engines:
            return engines["uniagent"]
        if "" in engines:
            return engines[""]
        raise RuntimeError("nonebot_plugin_orm has not been initialized yet.")

    async def get_session(self, session_key: str) -> Session:
        backend = self._cfg.uniagent_session_backend
        base: Any

        if backend == "memory":
            base = self._memory_sessions.setdefault(session_key, _InMemorySession(session_key))
        elif backend == "sqlalchemy":
            from agents.extensions.memory.sqlalchemy_session import SQLAlchemySession

            engine = await self._get_orm_engine()
            base = SQLAlchemySession(
                session_key,
                engine=engine,
                create_tables=True,
                sessions_table="uniagent_sessions",
                messages_table="uniagent_messages",
                ensure_ascii=False,
            )
        elif backend == "sqlite":
            from agents.memory.sqlite_session import SQLiteSession

            raw_path = self._cfg.uniagent_session_sqlite_path
            if not raw_path:
                raise ValueError(
                    "uniagent_session_sqlite_path is required for backend='sqlite' "
                    "(use backend='memory' for ephemeral storage)."
                )
            base = SQLiteSession(session_key, Path(raw_path))
        elif backend == "redis":
            from agents.extensions.memory.redis_session import RedisSession

            if not self._cfg.uniagent_session_redis_url:
                raise ValueError("uniagent_session_redis_url is required for backend='redis'.")
            base = RedisSession.from_url(session_key, url=self._cfg.uniagent_session_redis_url)
        elif backend == "mongodb":
            from agents.extensions.memory.mongodb_session import MongoDBSession

            if not self._cfg.uniagent_session_mongodb_url:
                raise ValueError("uniagent_session_mongodb_url is required for backend='mongodb'.")
            base = MongoDBSession.from_url(
                session_key, url=self._cfg.uniagent_session_mongodb_url
            )
        elif backend == "dapr":
            from agents.extensions.memory.dapr_session import DaprSession

            base = DaprSession.from_address(session_key)
        elif backend == "conversations":
            from agents import OpenAIConversationsSession

            base = OpenAIConversationsSession(conversation_id=session_key)
        else:
            raise ValueError(f"Unsupported session backend: {backend}")

        wrapped: Any = base
        if self._cfg.uniagent_session_encrypt_key is not None:
            from agents.extensions.memory.encrypt_session import EncryptedSession

            wrapped = EncryptedSession(
                session_id=session_key,
                underlying_session=wrapped,
                encryption_key=self._cfg.uniagent_session_encrypt_key.get_secret_value(),
            )

        if self._cfg.uniagent_session_compaction:
            wrapped = OpenAIResponsesCompactionSession(
                session_id=session_key,
                underlying_session=wrapped,
            )

        return wrapped

    async def clear_session(self, session_key: str) -> None:
        sess = await self.get_session(session_key)
        await sess.clear_session()

    async def count_items(self, session_key: str) -> int:
        sess = await self.get_session(session_key)
        return len(await sess.get_items())

    async def pop_items(self, session_key: str, count: int = 1) -> int:
        """Pop up to `count` recent history items from the session."""
        sess = await self.get_session(session_key)
        removed = 0
        for _ in range(max(0, count)):
            item = await sess.pop_item()
            if item is None:
                break
            removed += 1
        return removed

    async def sanitize_trailing_calls(self, session_key: str) -> int:
        """Remove dangling trailing function_call items lacking outputs to prevent API 400s."""
        sess = await self.get_session(session_key)
        items = await sess.get_items()
        if not items:
            return 0

        answered_ids: set[str] = set()
        for item in items:
            if isinstance(item, dict) and item.get("type") == "function_call_output":
                cid = item.get("call_id")
                if isinstance(cid, str) and cid:
                    answered_ids.add(cid)

        removed = 0
        for item in reversed(items):
            if not isinstance(item, dict):
                break
            if item.get("type") == "function_call":
                cid = item.get("call_id")
                if isinstance(cid, str) and cid not in answered_ids:
                    popped = await sess.pop_item()
                    if popped is None:
                        break
                    removed += 1
                    continue
            break
        return removed

    async def list_sessions(self) -> list[tuple[str, int]]:
        """List stored sessions and their message counts when supported by the backend."""
        backend = self._cfg.uniagent_session_backend
        if backend == "memory":
            return sorted(
                (sid, len(sess._items)) for sid, sess in self._memory_sessions.items()
            )
        if backend == "sqlalchemy":
            from sqlalchemy import text

            engine = await self._get_orm_engine()
            try:
                async with engine.connect() as conn:
                    res = await conn.execute(
                        text(
                            "SELECT s.session_id, COUNT(m.id) "
                            "FROM uniagent_sessions s "
                            "LEFT JOIN uniagent_messages m ON s.session_id = m.session_id "
                            "GROUP BY s.session_id "
                            "ORDER BY s.session_id"
                        )
                    )
                    return [(str(row[0]), int(row[1])) for row in res.fetchall()]
            except Exception:
                return []
        return []


session_manager = SessionManager(plugin_config)
