from typing import Any, Literal

from nonebot import get_plugin_config
from pydantic import BaseModel, ConfigDict, Field, SecretStr


class ProviderProfile(BaseModel):
    """Configuration for a model provider registered into SDK MultiProvider."""

    model_config = ConfigDict(extra="allow")

    kind: Literal["openai", "chat_completions", "litellm", "any_llm"] = "openai"
    base_url: str | None = None
    api_key: SecretStr | None = None
    use_responses_websocket: bool = False
    headers: dict[str, str] = Field(default_factory=dict)
    options: dict[str, Any] = Field(default_factory=dict)


class SessionSettings(BaseModel):
    """Conversation history backend, isolation granularity, and wrappers."""

    backend: Literal[
        "sqlalchemy",
        "sqlite",
        "redis",
        "mongodb",
        "dapr",
        "conversations",
        "memory",
    ] = "sqlalchemy"
    isolation: Literal["scene", "member", "user"] = "scene"
    sqlite_path: str | None = None
    redis_url: str | None = None
    mongodb_url: str | None = None
    compaction: bool = False
    encrypt_key: SecretStr | None = None


class SandboxSettings(BaseModel):
    """Sandbox lifecycle and cleanup configuration."""

    mode: Literal["ephemeral", "persistent"] = "ephemeral"
    idle_ttl_seconds: int = Field(default=1800, ge=0)
    workspace_inbox: str = "inbox"
    workspace_outbox: str = "outbox"


class TracingSettings(BaseModel):
    """SDK tracing and observability settings."""

    enabled: bool = True
    api_key: SecretStr | None = None
    include_sensitive_data: bool = True


class ConcurrencySettings(BaseModel):
    """Per-session concurrency policy and turn budget."""

    mode: Literal["queue", "reject", "cancel_previous"] = "queue"
    max_turns: int = Field(default=20, ge=1)
    stream_throttle_ms: int = Field(default=400, ge=50)
    approval_ttl_seconds: int = Field(default=1800, ge=60)


class MCPServerProfile(BaseModel):
    """Declarative MCP server definition managed by SDK MCPServerManager."""

    transport: Literal["stdio", "sse", "streamable_http"] = "stdio"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    cache_tools_list: bool = True
    timeout: float = Field(default=10.0, gt=0)


class Settings(BaseModel):
    """Scoped settings for uniagent (configured under UNIAGENT in NoneBot2)."""

    default_model: str | None = None
    stream: bool = True
    max_file_bytes: int = Field(default=50 * 1024 * 1024, ge=0)
    reply_max_bytes: int = Field(default=3500, ge=0)
    concurrency: ConcurrencySettings = Field(default_factory=ConcurrencySettings)
    session: SessionSettings = Field(default_factory=SessionSettings)
    sandbox: SandboxSettings = Field(default_factory=SandboxSettings)
    tracing: TracingSettings = Field(default_factory=TracingSettings)
    providers: dict[str, ProviderProfile] = Field(default_factory=dict)
    mcp_servers: dict[str, MCPServerProfile] = Field(default_factory=dict)


class Config(BaseModel):
    """Root NoneBot2 plugin config exposing the single `uniagent` namespace."""

    uniagent: Settings = Field(default_factory=Settings)


settings: Settings = get_plugin_config(Config).uniagent
