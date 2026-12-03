from collections.abc import Awaitable, Callable

from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher

from .admin_cmds import (
    exec_clear,
    exec_model_list,
    exec_model_reset,
    exec_model_set,
    exec_sandbox_list,
    exec_sandbox_release,
    exec_session_cancel,
    exec_session_clear,
    exec_session_info,
    exec_session_list,
    exec_session_pop,
    exec_status,
)
from .definition import (
    PERM_AGENT_ADMIN,
    PERM_AGENT_APPROVE,
    PERM_AGENT_CHAT,
    PERM_AGENT_CLEAR,
    agent_alc,
    agent_cmd,
    format_agent_help,
)
from .hitl_cmds import exec_approve, exec_pending, exec_reject
from .manage_cmds import (
    exec_mcp_add,
    exec_mcp_list,
    exec_mcp_reload,
    exec_mcp_remove,
    exec_mcp_toggle,
    exec_skill_list,
    exec_skill_reload,
    exec_skill_toggle,
    exec_tool_approval,
    exec_tool_list,
    exec_tool_toggle,
)

_Dispatcher = Callable[[Arparma, Bot, Event, bool], Awaitable[str]]

_DISPATCH_TABLE: tuple[tuple[str, _Dispatcher], ...] = (
    ("status", lambda _a, b, e, _r: exec_status(b, e)),
    ("session.info", lambda _a, b, e, _r: exec_session_info(b, e)),
    ("session.list", lambda _a, _b, _e, _r: exec_session_list()),
    ("session.clear", lambda a, b, e, _r: exec_session_clear(a, b, e)),
    ("session.pop", lambda a, b, e, _r: exec_session_pop(a, b, e)),
    ("session.cancel", lambda a, b, e, _r: exec_session_cancel(a, b, e)),
    ("model.list", lambda _a, b, e, _r: exec_model_list(b, e)),
    ("model.set", lambda a, b, e, _r: exec_model_set(a, b, e)),
    ("model.reset", lambda a, b, e, _r: exec_model_reset(a, b, e)),
    ("clear", lambda a, b, e, _r: exec_clear(a, b, e)),
    ("pending", lambda a, b, e, _r: exec_pending(a, b, e)),
    ("approve", lambda a, b, e, r: exec_approve(a, b, e, render=r)),
    ("reject", lambda a, b, e, r: exec_reject(a, b, e, render=r)),
    ("mcp.list", lambda _a, _b, _e, _r: exec_mcp_list()),
    ("mcp.add", lambda a, b, e, _r: exec_mcp_add(a, b, e)),
    ("mcp.remove", lambda a, _b, _e, _r: exec_mcp_remove(a)),
    ("mcp.enable", lambda a, _b, _e, _r: exec_mcp_toggle(a, enabled=True)),
    ("mcp.disable", lambda a, _b, _e, _r: exec_mcp_toggle(a, enabled=False)),
    ("mcp.reload", lambda _a, _b, _e, _r: exec_mcp_reload()),
    ("tool.list", lambda _a, b, e, _r: exec_tool_list(b, e)),
    ("tool.enable", lambda a, b, e, _r: exec_tool_toggle(a, b, e, enabled=True)),
    ("tool.disable", lambda a, b, e, _r: exec_tool_toggle(a, b, e, enabled=False)),
    ("tool.approval", lambda a, b, e, _r: exec_tool_approval(a, b, e)),
    ("skill.list", lambda _a, b, e, _r: exec_skill_list(b, e)),
    ("skill.enable", lambda a, b, e, _r: exec_skill_toggle(a, b, e, enabled=True)),
    ("skill.disable", lambda a, b, e, _r: exec_skill_toggle(a, b, e, enabled=False)),
    ("skill.reload", lambda _a, _b, _e, _r: exec_skill_reload()),
    ("sandbox.list", lambda _a, _b, _e, _r: exec_sandbox_list()),
    ("sandbox.release", lambda a, b, e, _r: exec_sandbox_release(a, b, e)),
)


async def dispatch_agent(arp: Arparma, bot: Bot, event: Event, *, render: bool = False) -> str:
    """Dispatch a parsed /agent Arparma result directly (convenient for tests/automation)."""
    for path, handler in _DISPATCH_TABLE:
        if arp.find(path):
            return await handler(arp, bot, event, render)
    return format_agent_help(arp)


@agent_cmd.handle()
async def _on_agent_help(arp: Arparma, matcher: Matcher) -> None:
    """Fallback returning compact tiered help for `/agent` or parent subcommand groups."""
    await matcher.finish(format_agent_help(arp))


__all__ = [
    "PERM_AGENT_ADMIN",
    "PERM_AGENT_APPROVE",
    "PERM_AGENT_CHAT",
    "PERM_AGENT_CLEAR",
    "agent_alc",
    "agent_cmd",
    "dispatch_agent",
    "format_agent_help",
]
