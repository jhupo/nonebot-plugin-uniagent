from asyncio import to_thread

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
    on_completed,
    prepare_input,
    reject,
    renderer,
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
    SessionFile,
    agent,
    agent_router,
    configure_tracing,
    file_store,
    get_session_file,
    list_mcps,
    list_session_files,
    list_skills,
    list_tools,
    mcp_registry,
    mcp_servers,
    register_provider,
    register_trace_processor,
    resolve_agent,
    safe_purge_expired,
    sandbox_available,
    sandbox_store,
    save_session_file,
    set_routing_strategy,
    skill_catalog,
    unmount_agent,
)
from .runtime.providers import _flush_langfuse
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
    await safe_purge_expired()


@_driver.on_shutdown
async def _on_shutdown() -> None:
    try:
        await mcp_registry.shutdown()
        await sandbox_store.shutdown_all()
    finally:
        await to_thread(_flush_langfuse)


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
    "SessionFile",
    "StdioMCPForbiddenError",
    "StreamRenderer",
    "TurnContext",
    "TurnCtx",
    "TurnOutcome",
    "TurnStatus",
    "TurnStream",
    "agent",
    "agent_alc",
    "agent_cmd",
    "agent_router",
    "approve",
    "check_turn_perm",
    "derive_session_key",
    "dispatch_agent",
    "file_store",
    "format_agent_help",
    "get_session_file",
    "get_turn_context",
    "list_mcps",
    "list_session_files",
    "list_skills",
    "list_tools",
    "mcp_servers",
    "on_completed",
    "perm_enabled",
    "plugin_config",
    "prepare_input",
    "register_provider",
    "register_trace_processor",
    "reject",
    "renderer",
    "reply",
    "resolve_agent",
    "resolve_turn_context",
    "run",
    "sandbox_available",
    "save_session_file",
    "set_routing_strategy",
    "skill_catalog",
    "stream",
    "unmount_agent",
]
