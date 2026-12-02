from nonebot import get_driver, require
from nonebot.plugin import PluginMetadata

require("nonebot_plugin_orm")
require("nonebot_plugin_alconna")
require("uniperm")

from . import commands as _commands  # noqa: F401
from . import models as _models  # noqa: F401
from .api import (
    approve,
    bind_resumable,
    mcp_servers,
    on_completed,
    prepare_input,
    register_provider,
    register_renderer,
    register_trace_processor,
    reject,
    reply,
    resolve_approval,
    run,
    stream,
)
from .commands import (
    PERM_AGENT_ADMIN,
    PERM_AGENT_APPROVE,
    PERM_AGENT_CHAT,
    PERM_AGENT_CLEAR,
    agent_alc,
    agent_cmd,
    dispatch_agent,
)
from .config import (
    ConcurrencySettings,
    Config,
    MCPServerProfile,
    ProviderProfile,
    SandboxSettings,
    SessionSettings,
    Settings,
    TracingSettings,
    settings,
)
from .context import TurnContext, derive_session_key, resolve_turn_context
from .depends import TurnCtx, get_turn_context
from .exceptions import (
    AgentPluginError,
    ApprovalAlreadyResolvedError,
    ApprovalExpiredError,
    ApprovalNotFoundError,
    ApprovalScopeDeniedError,
    FileTooLargeError,
    ResumableAgentMissingError,
)
from .execution import (
    PlainChunkRenderer,
    StreamRenderer,
    approval_service,
    concurrency_controller,
    renderer_registry,
)
from .i18n import t
from .runtime import (
    configure_tracing,
    mcp_registry,
    provider_registry,
    sandbox_store,
    session_manager,
)
from .types import ApprovalSummary, OutputArtifact, TurnOutcome, TurnStatus, TurnStream
from .voice import create_voice_pipeline

__plugin_meta__ = PluginMetadata(
    name=t("plugin.name"),
    description=t("plugin.description"),
    usage=t("plugin.usage"),
    type="application",
    homepage="https://github.com/jhupo/nonebot-plugin-uniagent",
    config=Config,
    supported_adapters=None,
)

configure_tracing(settings)

_driver = get_driver()


@_driver.on_startup
async def _on_startup() -> None:
    await mcp_registry.startup()


@_driver.on_shutdown
async def _on_shutdown() -> None:
    await mcp_registry.shutdown()
    await sandbox_store.shutdown_all()


__all__ = [
    "AgentPluginError",
    "ApprovalAlreadyResolvedError",
    "ApprovalExpiredError",
    "ApprovalNotFoundError",
    "ApprovalScopeDeniedError",
    "ApprovalSummary",
    "ConcurrencySettings",
    "Config",
    "FileTooLargeError",
    "MCPServerProfile",
    "OutputArtifact",
    "PERM_AGENT_ADMIN",
    "PERM_AGENT_APPROVE",
    "PERM_AGENT_CHAT",
    "PERM_AGENT_CLEAR",
    "PlainChunkRenderer",
    "ProviderProfile",
    "ResumableAgentMissingError",
    "SandboxSettings",
    "SessionSettings",
    "Settings",
    "StreamRenderer",
    "TracingSettings",
    "TurnContext",
    "TurnCtx",
    "TurnOutcome",
    "TurnStatus",
    "TurnStream",
    "agent_alc",
    "agent_cmd",
    "approval_service",
    "approve",
    "bind_resumable",
    "concurrency_controller",
    "configure_tracing",
    "create_voice_pipeline",
    "derive_session_key",
    "dispatch_agent",
    "get_turn_context",
    "mcp_registry",
    "mcp_servers",
    "on_completed",
    "prepare_input",
    "provider_registry",
    "register_provider",
    "register_renderer",
    "register_trace_processor",
    "reject",
    "renderer_registry",
    "reply",
    "resolve_approval",
    "resolve_turn_context",
    "run",
    "sandbox_store",
    "session_manager",
    "settings",
    "stream",
    "t",
]
