from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from uniperm import perm_guard

from ..context import resolve_turn_context
from ..exceptions import InvalidCommandArgError
from ..i18n import t
from ..runtime import (
    ALL_AGENTS,
    agent_router,
    effective_tool_policies,
    list_mcps,
    list_skills,
    list_tools,
    load_binding_rows,
    overlay_bindings,
    resolve_mcps,
    set_binding,
    set_tool_policy,
    skill_catalog,
)
from .definition import PERM_AGENT_ADMIN, agent_cmd
from .helpers import resolve_cmd_scope, resolve_cmd_target, run_agent_command


def _fmt_tool_updated(
    name: str,
    scope: str,
    enabled: bool,
    req_ap: bool | None,
    perm_node: str | None,
) -> str:
    ap_label = "default" if req_ap is None else ("on" if req_ap else "off")
    return t(
        "reply.tool_updated",
        name=name,
        scope=scope,
        enabled=enabled,
        approval=ap_label,
        perm=perm_node or "-",
    )


# --- Tool commands ---


async def exec_tool_list(arp: Arparma, bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
    raw_agent = arp.query("tool.list.target_agent.agent")
    if raw_agent:
        agent_key = str(raw_agent).strip().lower()
        mounted = agent_router.get(agent_key)
        if mounted is None:
            return t("reply.route_not_found", agent_key=agent_key)
        active_tools = [tool.name for tool in await list_tools(ctx, agent_key=agent_key)]
        declared_tools = [
            tool.name for tool in await list_tools(ctx, agent_key=agent_key, include_disabled=True)
        ]
        agent_ids = agent_router.agent_identifiers(mounted.agent)
        mcp_names = sorted(
            {
                *(
                    str(getattr(srv, "name", "") or type(srv).__name__)
                    for srv in await list_mcps(ctx, agent_key=agent_key)
                ),
                *(await resolve_mcps(agent_ids, ctx)),
            }
        )
        skill_names = [meta.name for meta in await list_skills(ctx, agent_key=agent_key)]
        return t(
            "reply.tool_agent_summary",
            agent_key=mounted.key,
            scope=ctx.session_key,
            active_tools=", ".join(active_tools) or "-",
            declared_tools=", ".join(declared_tools) or "-",
            mcp_servers=", ".join(mcp_names) or "-",
            skills=", ".join(skill_names) or "-",
        )

    sdk_tools = await list_tools(ctx, include_disabled=True)
    policies = await effective_tool_policies(ctx.session_key)
    all_names = sorted({tool.name for tool in sdk_tools} | set(policies.keys()))
    if not all_names:
        return t("reply.tool_empty")
    lines = [t("reply.tool_header", scope=ctx.session_key, count=len(all_names))]
    for name in all_names:
        enabled, req_ap, perm_node = policies.get(name, (True, None, None))
        ap_label = "default" if req_ap is None else ("on" if req_ap else "off")
        lines.append(
            t(
                "reply.tool_item",
                name=name,
                enabled=enabled,
                approval=ap_label,
                perm=perm_node or "-",
            )
        )
    return "\n".join(lines)


async def exec_tool_toggle(arp: Arparma, bot: Bot, event: Event, *, enabled: bool) -> str:
    sub = "enable" if enabled else "disable"
    name = str(arp.query(f"tool.{sub}.name")).strip()
    scope = await resolve_cmd_scope(arp, f"tool.{sub}", bot, event)
    new_en, req_ap, perm_node = await set_tool_policy(scope, name, enabled=enabled)
    return _fmt_tool_updated(name, scope, new_en, req_ap, perm_node)


async def exec_tool_approval(arp: Arparma, bot: Bot, event: Event) -> str:
    name = str(arp.query("tool.approval.name")).strip()
    mode = str(arp.query("tool.approval.mode")).strip().lower()
    if mode not in ("on", "off", "default"):
        raise InvalidCommandArgError("Approval mode must be 'on', 'off', or 'default'.")
    scope = await resolve_cmd_scope(arp, "tool.approval", bot, event)
    if mode == "default":
        new_en, req_ap, perm_node = await set_tool_policy(scope, name, reset_approval=True)
    else:
        new_en, req_ap, perm_node = await set_tool_policy(
            scope, name, require_approval=(mode == "on")
        )
    return _fmt_tool_updated(name, scope, new_en, req_ap, perm_node)


async def exec_tool_perm(arp: Arparma, bot: Bot, event: Event) -> str:
    name = str(arp.query("tool.perm.name")).strip()
    raw_node = str(arp.query("tool.perm.node")).strip()
    scope = await resolve_cmd_scope(arp, "tool.perm", bot, event)
    if raw_node.lower() in ("clear", "none", "-"):
        new_en, req_ap, perm_node = await set_tool_policy(scope, name, reset_perm=True)
    else:
        new_en, req_ap, perm_node = await set_tool_policy(scope, name, perm_node=raw_node)
    return _fmt_tool_updated(name, scope, new_en, req_ap, perm_node)


# --- Skill commands ---


async def exec_skill_list(arp: Arparma, bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
    raw_agent = arp.query("skill.list.target_agent.agent")
    agent_key = str(raw_agent).strip().lower() if raw_agent else None
    sdk_skills = {
        meta.name: meta.description
        for meta in await list_skills(ctx, agent_key=agent_key, include_disabled=True)
    }
    target = agent_key or ALL_AGENTS
    rows = await load_binding_rows(ctx.session_key, kind="skill", targets=[ALL_AGENTS, target])
    eff = overlay_bindings(rows, ctx.session_key, [target])
    all_names = sorted(set(sdk_skills) | set(eff))
    if not all_names:
        return t("reply.skill_empty")
    lines = [t("reply.skill_header", scope=ctx.session_key, count=len(all_names))]
    for name in all_names:
        enabled, perm = eff.get(name, (True, None))
        desc = sdk_skills.get(name, "(not on disk)")
        lines.append(
            t(
                "reply.skill_item",
                name=name,
                enabled=enabled,
                perm=perm or "-",
                desc=desc or "-",
            )
        )
    return "\n".join(lines)


async def exec_skill_toggle(arp: Arparma, bot: Bot, event: Event, *, enabled: bool) -> str:
    sub = "enable" if enabled else "disable"
    name = str(arp.query(f"skill.{sub}.name")).strip()
    target = resolve_cmd_target(arp, f"skill.{sub}")
    scope = await resolve_cmd_scope(arp, f"skill.{sub}", bot, event)
    new_en, perm = await set_binding(
        "skill", name, target_agent=target, scope_key=scope, enabled=enabled
    )
    return t(
        "reply.skill_updated",
        name=name,
        target=target,
        scope=scope,
        enabled=new_en,
        perm=perm or "-",
    )


async def exec_skill_perm(arp: Arparma, bot: Bot, event: Event) -> str:
    name = str(arp.query("skill.perm.name")).strip()
    raw_node = str(arp.query("skill.perm.node")).strip()
    target = resolve_cmd_target(arp, "skill.perm")
    scope = await resolve_cmd_scope(arp, "skill.perm", bot, event)
    if raw_node.lower() in ("clear", "none", "-"):
        new_en, perm = await set_binding(
            "skill", name, target_agent=target, scope_key=scope, reset_perm=True
        )
    else:
        new_en, perm = await set_binding(
            "skill", name, target_agent=target, scope_key=scope, perm_node=raw_node
        )
    return t(
        "reply.skill_updated",
        name=name,
        target=target,
        scope=scope,
        enabled=new_en,
        perm=perm or "-",
    )


async def exec_skill_reload() -> str:
    return t("reply.skill_reloaded", count=skill_catalog.reload())


# --- Matcher bindings ---


@agent_cmd.assign("tool.list", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_tool_list(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "tool.list", lambda: exec_tool_list(arp, bot, event))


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


@agent_cmd.assign("tool.perm", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_tool_perm(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "tool.perm", lambda: exec_tool_perm(arp, bot, event))


@agent_cmd.assign("skill.list", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_skill_list(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "skill.list", lambda: exec_skill_list(arp, bot, event))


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


@agent_cmd.assign("skill.perm", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_skill_perm(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "skill.perm", lambda: exec_skill_perm(arp, bot, event))


@agent_cmd.assign("skill.reload", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_skill_reload(matcher: Matcher) -> None:
    await run_agent_command(matcher, "skill.reload", exec_skill_reload)
