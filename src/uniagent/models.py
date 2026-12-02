from datetime import datetime, timezone
from typing import Any

from nonebot import require
from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

require("nonebot_plugin_orm")

from nonebot_plugin_orm import Model


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ApprovalRecord(Model):
    """Durable HITL approval ticket storing serialized SDK RunState."""

    __tablename__ = "uniagent_approval"

    approval_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    session_key: Mapped[str] = mapped_column(String(256), index=True)
    agent_name: Mapped[str] = mapped_column(String(128))
    resumable_key: Mapped[str] = mapped_column(String(128), default="")
    requester_id: Mapped[str] = mapped_column(String(128), default="")
    item_kind: Mapped[str] = mapped_column(String(16), default="tool")
    tool_name: Mapped[str] = mapped_column(String(128))
    tool_args: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    run_state_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    decided_by: Mapped[str] = mapped_column(String(128), default="")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SandboxState(Model):
    """Persisted SDK SandboxSessionState keyed by session_key."""

    __tablename__ = "uniagent_sandbox_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_key: Mapped[str] = mapped_column(String(256), unique=True, index=True)
    agent_name: Mapped[str] = mapped_column(String(128), default="")
    session_state_json: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
