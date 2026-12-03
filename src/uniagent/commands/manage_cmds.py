from typing import Literal, cast

from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from nonebot.permission import SUPERUSER
from uniperm import perm_guard

from ..config import plugin_config
from ..context import resolve_turn_context
from ..exceptions import InvalidCommandArgError, StdioMCPForbiddenError
from ..i18n import t
from ..runtime import GLOBAL_SCOPE, mcp_registry, policy_manager
from .definition import PERM_AGENT_ADMIN, agent_cmd
from .helpers import run_agent_command

_VALID_TRANSPORTS = ("streamable_http", "sse", "stdio")


async def _resolve_scope(arp: Arparma, path: str, bot: Bot, event: Event) -> str:
    if bool(arp.query(f"{path}.is_global.value", False)):
        return GLOBAL_SCOPE
    ctx = await resolve_turn_context(
        bot, event, isolation=plugin_config.uniagent_session_isolation
    )
    return ctx.session_key


# --- MCP commands ---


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
        await mcp_registry.add_server(
            name,
            transport="stdio",
            command=target,
            args=extra_args,
        )
    else:
        t_lit = cast(Literal["sse", "streamable_http"], transport)
        await mcp_registry.add_server(name, transport=t_lit, url=target)

    return t("reply.mcp_added", name=name, transport=transport)


async def exec_mcp_remove(arp: Arparma) -> str:
    name = str(arp.query("mcp.remove.name")).strip()
    removed = await mcp_registry.remove_server(name)
    key = "reply.mcp_removed" if removed else "reply.mcp_not_found"
    return t(key, name=name)


async def exec_mcp_toggle(arp: Arparma, *, enabled: bool) -> str:
    sub = "enable" if enabled else "disable"
    name = str(arp.query(f"mcp.{sub}.name")).strip()
    found = await mcp_registry.set_enabled(name, enabled)
    if not found:
        return t("reply.mcp_not_found", name=name)
    return t("reply.mcp_toggled", name=name, state="enabled" if enabled else "disabled")


async def exec_mcp_reload() -> str:
    active, total = await mcp_registry.reload()
    return t("reply.mcp_reloaded", active=active, total=total)


# --- Tool policy commands ---


async def exec_tool_list(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(
        bot, event, isolation=plugin_config.uniagent_session_isolation
    )
    rows = await policy_manager.list_tool_statuses(ctx.session_key)
    if not rows:
        return t("reply.tool_empty")
    lines = [t("reply.tool_header", scope=ctx.session_key, count=len(rows))]
    for name, enabled, approval in rows:
        lines.append(t("reply.tool_item", name=name, enabled=enabled, approval=approval))
    return "\n".join(lines)


async def exec_tool_toggle(arp: Arparma, bot: Bot, event: Event, *, enabled: bool) -> str:
    sub = "enable" if enabled else "disable"
    name = str(arp.query(f"tool.{sub}.name")).strip()
    scope = await _resolve_scope(arp, f"tool.{sub}", bot, event)
    new_en, req_ap = await policy_manager.set_tool_policy(scope, name, enabled=enabled)
    ap_label = "default" if req_ap is None else ("on" if req_ap else "off")
    return t("reply.tool_updated", name=name, scope=scope, enabled=new_en, approval=ap_label)


async def exec_tool_approval(arp: Arparma, bot: Bot, event: Event) -> str:
    name = str(arp.query("tool.approval.name")).strip()
    mode = str(arp.query("tool.approval.mode")).strip().lower()
    if mode not in ("on", "off", "default"):
        raise InvalidCommandArgError("Approval mode must be 'on', 'off', or 'default'.")
    scope = await _resolve_scope(arp, "tool.approval", bot, event)
    if mode == "default":
        new_en, req_ap = await policy_manager.set_tool_policy(scope, name, reset_approval=True)
    else:
        new_en, req_ap = await policy_manager.set_tool_policy(
            scope, name, require_approval=(mode == "on")
        )
    ap_label = "default" if req_ap is None else ("on" if req_ap else "off")
    return t("reply.tool_updated", name=name, scope=scope, enabled=new_en, approval=ap_label)


# --- Skill commands ---


async def exec_skill_list(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(
        bot, event, isolation=plugin_config.uniagent_session_isolation
    )
    rows = await policy_manager.list_skill_statuses(ctx.session_key)
    if not rows:
        return t("reply.skill_empty")
    lines = [t("reply.skill_header", scope=ctx.session_key, count=len(rows))]
    for name, enabled, desc in rows:
        lines.append(t("reply.skill_item", name=name, enabled=enabled, desc=desc or "-"))
    return "\n".join(lines)


async def exec_skill_toggle(arp: Arparma, bot: Bot, event: Event, *, enabled: bool) -> str:
    sub = "enable" if enabled else "disable"
    name = str(arp.query(f"skill.{sub}.name")).strip()
    scope = await _resolve_scope(arp, f"skill.{sub}", bot, event)
    await policy_manager.set_skill_enabled(scope, name, enabled)
    return t("reply.skill_updated", name=name, scope=scope, enabled=enabled)


async def exec_skill_reload() -> str:
    count = policy_manager.reload_skills()
    return t("reply.skill_reloaded", count=count)


# --- Matcher bindings ---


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


@agent_cmd.assign("tool.list", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_tool_list(bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "tool.list", lambda: exec_tool_list(bot, event))


@agent_cmd.assign("tool.enable", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_tool_enable(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(
        matcher, "tool.enable", lambda: exec_tool_toggle(arp, bot, event, enabled=True)
    )


@agent_cmd.assign("tool.disable", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_tool_disable(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(
        matcher, "tool.disable", lambda: exec_tool_toggle(arp, bot, event, enabled=False)
    )


@agent_cmd.assign("tool.approval", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_tool_approval(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "tool.approval", lambda: exec_tool_approval(arp, bot, event))


@agent_cmd.assign("skill.list", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_skill_list(bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "skill.list", lambda: exec_skill_list(bot, event))


@agent_cmd.assign("skill.enable", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_skill_enable(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(
        matcher, "skill.enable", lambda: exec_skill_toggle(arp, bot, event, enabled=True)
    )


@agent_cmd.assign("skill.disable", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_skill_disable(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(
        matcher, "skill.disable", lambda: exec_skill_toggle(arp, bot, event, enabled=False)
    )


@agent_cmd.assign("skill.reload", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_skill_reload(matcher: Matcher) -> None:
    await run_agent_command(matcher, "skill.reload", exec_skill_reload)
