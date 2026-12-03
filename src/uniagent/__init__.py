from nonebot import get_driver, require
from nonebot.plugin import PluginMetadata

require("nonebot_plugin_orm")
require("nonebot_plugin_alconna")
require("uniperm")

from . import commands as _commands  # noqa: F401
from . import models as _models  # noqa: F401
from .commands import (
    PERM_AGENT_ADMIN,
    PERM_AGENT_APPROVE,
    PERM_AGENT_CHAT,
    PERM_AGENT_CLEAR,
    agent_alc,
    agent_cmd,
    dispatch_agent,
    format_agent_help,
)
from .config import Config, MCPServerProfile, ProviderProfile, plugin_config
from .context import (
    TurnContext,
    TurnCtx,
    check_turn_perm,
    derive_session_key,
    get_turn_context,
    perm_enabled,
    resolve_turn_context,
)
from .exceptions import (
    AgentPluginError,
    ApprovalAlreadyResolvedError,
    ApprovalExpiredError,
    ApprovalNotFoundError,
    ApprovalScopeDeniedError,
    FileTooLargeError,
    InvalidCommandArgError,
    ResumableAgentMissingError,
    StdioMCPForbiddenError,
)
from .execution import (
    PlainChunkRenderer,
    StreamRenderer,
    approve,
    bind_resumable,
    on_completed,
    prepare_input,
    register_renderer,
    reject,
    reply,
    run,
    stream,
)
from .i18n import t
from .runtime import (
    MountedAgent,
    RoutingStrategy,
    ScopedLazySkillSource,
    SDKRouterStrategy,
    SkillSpec,
    agent_router,
    binding_service,
    configure_tracing,
    mcp_registry,
    mcp_servers,
    mount_agent,
    policy_manager,
    register_provider,
    register_tool,
    register_trace_processor,
    resolve_agent,
    sandbox_store,
    set_routing_strategy,
    skill_catalog,
    unmount_agent,
    unregister_tool,
)
from .types import ApprovalSummary, OutputArtifact, TurnOutcome, TurnStatus, TurnStream

__plugin_meta__ = PluginMetadata(
    name=t("plugin.name"),
    description=t("plugin.description"),
    usage=t("plugin.usage"),
    type="application",
    homepage="https://github.com/jhupo/nonebot-plugin-uniagent",
    config=Config,
    supported_adapters=None,
)

configure_tracing(plugin_config)

_driver = get_driver()


@_driver.on_startup
async def _on_startup() -> None:
    await mcp_registry.startup()
    skill_catalog.reload()
    sandbox_store.start_reaper()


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
    "Config",
    "FileTooLargeError",
    "InvalidCommandArgError",
    "MCPServerProfile",
    "MountedAgent",
    "OutputArtifact",
    "PERM_AGENT_ADMIN",
    "PERM_AGENT_APPROVE",
    "PERM_AGENT_CHAT",
    "PERM_AGENT_CLEAR",
    "PlainChunkRenderer",
    "ProviderProfile",
    "ResumableAgentMissingError",
    "RoutingStrategy",
    "SDKRouterStrategy",
    "ScopedLazySkillSource",
    "SkillSpec",
    "StdioMCPForbiddenError",
    "StreamRenderer",
    "TurnContext",
    "TurnCtx",
    "TurnOutcome",
    "TurnStatus",
    "TurnStream",
    "agent_alc",
    "agent_cmd",
    "agent_router",
    "approve",
    "bind_resumable",
    "binding_service",
    "check_turn_perm",
    "derive_session_key",
    "dispatch_agent",
    "format_agent_help",
    "get_turn_context",
    "mcp_servers",
    "mount_agent",
    "on_completed",
    "perm_enabled",
    "plugin_config",
    "policy_manager",
    "prepare_input",
    "register_provider",
    "register_renderer",
    "register_tool",
    "register_trace_processor",
    "reject",
    "reply",
    "resolve_agent",
    "resolve_turn_context",
    "run",
    "set_routing_strategy",
    "skill_catalog",
    "stream",
    "unmount_agent",
    "unregister_tool",
]
