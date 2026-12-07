from typing import Any, Literal

from nonebot import get_plugin_config
from openai.types.shared import ReasoningEffort
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


class ProviderProfile(BaseModel):
    """Configuration for a model provider registered into SDK MultiProvider."""

    model_config = ConfigDict(extra="allow")

    kind: Literal["openai", "chat_completions", "litellm", "any_llm"] = "openai"
    base_url: str | None = None
    api_key: SecretStr | None = None
    use_responses_websocket: bool = False
    headers: dict[str, str] = Field(default_factory=dict)
    options: dict[str, Any] = Field(default_factory=dict)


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


class Config(BaseModel):
    """Flat, env-friendly NoneBot2 plugin configuration for uniagent."""

    uniagent_model: str | None = None
    uniagent_reasoning_effort: ReasoningEffort | None = None
    uniagent_stream: bool = True
    uniagent_tracing: bool = True
    uniagent_tracing_api_key: SecretStr | None = None
    uniagent_tracing_sensitive_data: bool = True
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str | None = None
    uniagent_max_turns: int = Field(default=20, ge=1)
    uniagent_concurrency: Literal["queue", "reject", "cancel_previous", "coalesce"] = "queue"
    uniagent_max_concurrency: int = Field(default=16, ge=0)
    uniagent_max_queue_size: int = Field(default=3, ge=0)
    uniagent_debounce_ms: int = Field(default=0, ge=0)
    uniagent_coalesce_scope: Literal["user", "session"] = "user"
    uniagent_coalesce_max: int = Field(default=10, ge=1)
    uniagent_tag_group_sender: bool = True
    uniagent_router_model: str | None = None
    uniagent_default_agent_perm: Literal["allow", "deny"] = "allow"
    uniagent_auto_chat: bool = False
    uniagent_approval_ttl: int = Field(default=1800, ge=60)
    uniagent_session_backend: Literal[
        "sqlalchemy",
        "sqlite",
        "redis",
        "mongodb",
        "dapr",
        "conversations",
        "memory",
    ] = "sqlalchemy"
    uniagent_session_isolation: Literal["scene", "member", "user"] = "scene"
    uniagent_session_sqlite_path: str | None = None
    uniagent_session_redis_url: str | None = None
    uniagent_session_mongodb_url: str | None = None
    uniagent_session_compaction: bool = False
    uniagent_session_encrypt_key: SecretStr | None = None
    uniagent_sandbox_mode: Literal["ephemeral", "persistent"] = "ephemeral"
    uniagent_sandbox_idle_ttl: int = Field(default=1800, ge=0)
    uniagent_sandbox_backend: Literal["none", "local", "docker"] = "none"
    uniagent_sandbox_image: str | None = None
    uniagent_sandbox_network: str = "none"
    uniagent_max_file_bytes: int = Field(default=50 * 1024 * 1024, ge=0)
    uniagent_files_dir: str | None = None
    uniagent_file_ttl: int = Field(default=7 * 86400, ge=0)
    uniagent_max_session_files: int = Field(default=50, ge=1)
    uniagent_max_session_file_bytes: int = Field(default=200 * 1024 * 1024, ge=0)
    uniagent_reply_max_bytes: int = Field(default=3500, ge=0)
    uniagent_skills_dirs: list[str] = Field(default_factory=list)
    uniagent_providers: dict[str, ProviderProfile] = Field(default_factory=dict)
    uniagent_mcp_servers: dict[str, MCPServerProfile] = Field(default_factory=dict)

    @field_validator("uniagent_reasoning_effort", mode="before")
    @classmethod
    def _normalize_reasoning_effort(cls, value: object) -> object:
        return (value.strip() or None) if isinstance(value, str) else value


plugin_config: Config = get_plugin_config(Config)
