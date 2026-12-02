from pathlib import Path
from typing import Any

from agents import OpenAIResponsesCompactionSession, Session
from agents.memory.session import SessionABC
from nonebot import require

require("nonebot_plugin_orm")

import nonebot_plugin_orm as nb_orm

from ..config import Settings, settings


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

    def __init__(self, cfg: Settings) -> None:
        self._cfg = cfg
        self._memory_sessions: dict[str, _InMemorySession] = {}
        self._sqlalchemy_tables_ready = False

    async def _get_orm_engine(self) -> Any:
        engines = getattr(nb_orm, "_engines", {})
        if "uniagent" in engines:
            return engines["uniagent"]
        if "" in engines:
            return engines[""]
        raise RuntimeError("nonebot_plugin_orm has not been initialized yet.")

    async def get_session(self, session_key: str) -> Session:
        s_cfg = self._cfg.session
        backend = s_cfg.backend
        base: Any

        if backend == "memory":
            base = self._memory_sessions.setdefault(session_key, _InMemorySession(session_key))
        elif backend == "sqlalchemy":
            from agents.extensions.memory.sqlalchemy_session import SQLAlchemySession

            engine = await self._get_orm_engine()
            create_tables = not self._sqlalchemy_tables_ready
            base = SQLAlchemySession(
                session_key,
                engine=engine,
                create_tables=create_tables,
                sessions_table="uniagent_sessions",
                messages_table="uniagent_messages",
            )
            self._sqlalchemy_tables_ready = True
        elif backend == "sqlite":
            from agents.memory.sqlite_session import SQLiteSession

            db_path = Path(s_cfg.sqlite_path) if s_cfg.sqlite_path else ":memory:"
            base = SQLiteSession(session_key, db_path)
        elif backend == "redis":
            from agents.extensions.memory.redis_session import RedisSession

            if not s_cfg.redis_url:
                raise ValueError("session.redis_url is required when session.backend='redis'.")
            base = RedisSession.from_url(session_key, url=s_cfg.redis_url)
        elif backend == "mongodb":
            from agents.extensions.memory.mongodb_session import MongoDBSession

            if not s_cfg.mongodb_url:
                raise ValueError("session.mongodb_url is required when session.backend='mongodb'.")
            base = MongoDBSession.from_url(session_key, url=s_cfg.mongodb_url)
        elif backend == "dapr":
            from agents.extensions.memory.dapr_session import DaprSession

            base = DaprSession.from_address(session_key)
        elif backend == "conversations":
            from agents import OpenAIConversationsSession

            base = OpenAIConversationsSession(conversation_id=session_key)
        else:
            raise ValueError(f"Unsupported session backend: {backend}")

        wrapped: Any = base
        if s_cfg.encrypt_key is not None:
            from agents.extensions.memory.encrypt_session import EncryptedSession

            wrapped = EncryptedSession(
                session_id=session_key,
                underlying_session=wrapped,
                encryption_key=s_cfg.encrypt_key.get_secret_value(),
            )

        if s_cfg.compaction:
            wrapped = OpenAIResponsesCompactionSession(
                session_id=session_key,
                underlying_session=wrapped,
            )

        return wrapped

    async def clear_session(self, session_key: str) -> None:
        sess = await self.get_session(session_key)
        await sess.clear_session()


session_manager = SessionManager(settings)
