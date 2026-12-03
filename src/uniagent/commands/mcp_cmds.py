from typing import Literal, cast

from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from nonebot.permission import SUPERUSER
from uniperm import perm_guard

from ..exceptions import InvalidCommandArgError, StdioMCPForbiddenError
from ..i18n import t
from ..runtime import mcp_registry
from .definition import PERM_AGENT_ADMIN, agent_cmd
from .helpers import run_agent_command

_VALID_TRANSPORTS = ("streamable_http", "sse", "stdio")


async def exec_mcp_list() -> str:
    rows = await mcp_registry.status_rows()
    if not rows:
        return t("reply.mcp_empty")
    active = sum(1 for _, _, _, status in rows if status == "active")
    lines = [t("reply.mcp_header", active=active, total=len(rows))]
    for name, transport, source, status in rows:
        lines.append(
            t("reply.mcp_item", name=name, transport=transport, source=source, status=status)
        )
    return "\n".join(lines)


async def exec_mcp_add(arp: Arparma, bot: Bot, event: Event) -> str:
    name = str(arp.query("mcp.add.name")).strip()
    transport = str(arp.query("mcp.add.transport")).strip().lower()
    target = str(arp.query("mcp.add.target")).strip()
    extra_args = [str(a) for a in (arp.query("mcp.add.extra") or ())]

    if transport not in _VALID_TRANSPORTS:
        raise InvalidCommandArgError(
            f"Unsupported MCP transport '{transport}'. Use: {_VALID_TRANSPORTS}"
        )

    if transport == "stdio":
        if not await SUPERUSER(bot, event):
            raise StdioMCPForbiddenError(name)
        await mcp_registry.add_server(name, transport="stdio", command=target, args=extra_args)
    else:
        t_lit = cast(Literal["sse", "streamable_http"], transport)
        await mcp_registry.add_server(name, transport=t_lit, url=target)

    return t("reply.mcp_added", name=name, transport=transport)


async def exec_mcp_remove(arp: Arparma) -> str:
    name = str(arp.query("mcp.remove.name")).strip()
    removed = await mcp_registry.remove_server(name)
    return t("reply.mcp_removed" if removed else "reply.mcp_not_found", name=name)


async def exec_mcp_toggle(arp: Arparma, *, enabled: bool) -> str:
    sub = "enable" if enabled else "disable"
    name = str(arp.query(f"mcp.{sub}.name")).strip()
    if not await mcp_registry.set_enabled(name, enabled):
        return t("reply.mcp_not_found", name=name)
    return t("reply.mcp_toggled", name=name, state="enabled" if enabled else "disabled")


async def exec_mcp_reload() -> str:
    active, total = await mcp_registry.reload()
    return t("reply.mcp_reloaded", active=active, total=total)


@agent_cmd.assign("mcp.list", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_mcp_list(matcher: Matcher) -> None:
    await run_agent_command(matcher, "mcp.list", exec_mcp_list)


@agent_cmd.assign("mcp.add", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_mcp_add(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "mcp.add", lambda: exec_mcp_add(arp, bot, event))


@agent_cmd.assign("mcp.remove", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_mcp_remove(arp: Arparma, matcher: Matcher) -> None:
    await run_agent_command(matcher, "mcp.remove", lambda: exec_mcp_remove(arp))


@agent_cmd.assign("mcp.enable", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_mcp_enable(arp: Arparma, matcher: Matcher) -> None:
    await run_agent_command(matcher, "mcp.enable", lambda: exec_mcp_toggle(arp, enabled=True))


@agent_cmd.assign("mcp.disable", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_mcp_disable(arp: Arparma, matcher: Matcher) -> None:
    await run_agent_command(matcher, "mcp.disable", lambda: exec_mcp_toggle(arp, enabled=False))


@agent_cmd.assign("mcp.reload", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_mcp_reload(matcher: Matcher) -> None:
    await run_agent_command(matcher, "mcp.reload", exec_mcp_reload)
