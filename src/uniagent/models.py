from datetime import datetime, timezone
from typing import Any

from nonebot_plugin_orm import Model
from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column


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


class MCPServerRecord(Model):
    """Dynamically managed MCP server configuration stored in ORM."""

    __tablename__ = "uniagent_mcp_server"

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    transport: Mapped[str] = mapped_column(String(32), default="streamable_http")
    command: Mapped[str | None] = mapped_column(String(256), nullable=True)
    args: Mapped[list[str]] = mapped_column(JSON, default=list)
    env: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    headers: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ToolPolicyRecord(Model):
    """Per-session or global enablement and approval override for agent tools."""

    __tablename__ = "uniagent_tool_policy"
    __table_args__ = (UniqueConstraint("scope_key", "tool_name", name="uq_uniagent_tool_policy"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope_key: Mapped[str] = mapped_column(String(256), index=True)
    tool_name: Mapped[str] = mapped_column(String(128), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    require_approval: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    perm_node: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ResourceBindingRecord(Model):
    """Unified binding of an MCP server or skill to a target agent and scope."""

    __tablename__ = "uniagent_binding"
    __table_args__ = (
        UniqueConstraint(
            "resource_kind",
            "resource_name",
            "target_agent",
            "scope_key",
            name="uq_uniagent_binding",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    resource_kind: Mapped[str] = mapped_column(String(16), index=True)
    resource_name: Mapped[str] = mapped_column(String(128), index=True)
    target_agent: Mapped[str] = mapped_column(String(64), default="*", index=True)
    scope_key: Mapped[str] = mapped_column(String(256), default="global", index=True)
    perm_node: Mapped[str | None] = mapped_column(String(128), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ModelOverrideRecord(Model):
    """Per-session or global runtime model override stored in ORM."""

    __tablename__ = "uniagent_model_override"

    scope_key: Mapped[str] = mapped_column(String(256), primary_key=True)
    model_name: Mapped[str] = mapped_column(String(256))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentPolicyRecord(Model):
    """Per-session or global enablement override for mounted business agents."""

    __tablename__ = "uniagent_agent_policy"
    __table_args__ = (
        UniqueConstraint("scope_key", "agent_key", name="uq_uniagent_agent_policy"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope_key: Mapped[str] = mapped_column(String(256), index=True)
    agent_key: Mapped[str] = mapped_column(String(64), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SceneRouteRecord(Model):
    """Explicit scene/session pin binding directly to a mounted agent key."""

    __tablename__ = "uniagent_scene_route"

    session_key: Mapped[str] = mapped_column(String(256), primary_key=True)
    agent_key: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UniAgentFile(Model):
    """Persisted per-session uploaded file metadata."""

    __tablename__ = "uniagent_file"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    session_key: Mapped[str] = mapped_column(String(256), index=True)
    name: Mapped[str] = mapped_column(String(256))
    mime_type: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_path: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
