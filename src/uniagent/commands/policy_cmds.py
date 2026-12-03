from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from uniperm import perm_guard

from ..context import resolve_turn_context
from ..exceptions import InvalidCommandArgError
from ..i18n import t
from ..runtime import ALL_AGENTS, GLOBAL_SCOPE, binding_service, policy_manager, skill_catalog
from .definition import PERM_AGENT_ADMIN, agent_cmd
from .helpers import run_agent_command


async def _resolve_scope(arp: Arparma, path: str, bot: Bot, event: Event) -> str:
    if bool(arp.query(f"{path}.is_global.value", False)):
        return GLOBAL_SCOPE
    ctx = await resolve_turn_context(bot, event)
    return ctx.session_key


def _resolve_target(arp: Arparma, path: str) -> str:
    raw = arp.query(f"{path}.target_agent.agent")
    return str(raw).strip().lower() if raw else ALL_AGENTS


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


async def exec_tool_list(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
    rows = await policy_manager.list_tool_statuses(ctx.session_key)
    if not rows:
        return t("reply.tool_empty")
    lines = [t("reply.tool_header", scope=ctx.session_key, count=len(rows))]
    for name, enabled, approval, perm_node in rows:
        lines.append(
            t("reply.tool_item", name=name, enabled=enabled, approval=approval, perm=perm_node)
        )
    return "\n".join(lines)


async def exec_tool_toggle(arp: Arparma, bot: Bot, event: Event, *, enabled: bool) -> str:
    sub = "enable" if enabled else "disable"
    name = str(arp.query(f"tool.{sub}.name")).strip()
    scope = await _resolve_scope(arp, f"tool.{sub}", bot, event)
    new_en, req_ap, perm_node = await policy_manager.set_tool_policy(scope, name, enabled=enabled)
    return _fmt_tool_updated(name, scope, new_en, req_ap, perm_node)


async def exec_tool_approval(arp: Arparma, bot: Bot, event: Event) -> str:
    name = str(arp.query("tool.approval.name")).strip()
    mode = str(arp.query("tool.approval.mode")).strip().lower()
    if mode not in ("on", "off", "default"):
        raise InvalidCommandArgError("Approval mode must be 'on', 'off', or 'default'.")
    scope = await _resolve_scope(arp, "tool.approval", bot, event)
    if mode == "default":
        new_en, req_ap, perm_node = await policy_manager.set_tool_policy(
            scope, name, reset_approval=True
        )
    else:
        new_en, req_ap, perm_node = await policy_manager.set_tool_policy(
            scope, name, require_approval=(mode == "on")
        )
    return _fmt_tool_updated(name, scope, new_en, req_ap, perm_node)


async def exec_tool_perm(arp: Arparma, bot: Bot, event: Event) -> str:
    name = str(arp.query("tool.perm.name")).strip()
    raw_node = str(arp.query("tool.perm.node")).strip()
    scope = await _resolve_scope(arp, "tool.perm", bot, event)
    if raw_node.lower() in ("clear", "none", "-"):
        new_en, req_ap, perm_node = await policy_manager.set_tool_policy(
            scope, name, reset_perm=True
        )
    else:
        new_en, req_ap, perm_node = await policy_manager.set_tool_policy(
            scope, name, perm_node=raw_node
        )
    return _fmt_tool_updated(name, scope, new_en, req_ap, perm_node)


# --- Skill commands (backed by unified ResourceBindingService + SkillCatalog) ---


async def exec_skill_list(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
    rows = await binding_service.list_skill_statuses(ctx.session_key)
    if not rows:
        return t("reply.skill_empty")
    lines = [t("reply.skill_header", scope=ctx.session_key, count=len(rows))]
    for name, enabled, perm, desc in rows:
        lines.append(
            t("reply.skill_item", name=name, enabled=enabled, perm=perm, desc=desc or "-")
        )
    return "\n".join(lines)


async def exec_skill_toggle(arp: Arparma, bot: Bot, event: Event, *, enabled: bool) -> str:
    sub = "enable" if enabled else "disable"
    name = str(arp.query(f"skill.{sub}.name")).strip()
    target = _resolve_target(arp, f"skill.{sub}")
    scope = await _resolve_scope(arp, f"skill.{sub}", bot, event)
    new_en, perm = await binding_service.set_binding(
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
    target = _resolve_target(arp, "skill.perm")
    scope = await _resolve_scope(arp, "skill.perm", bot, event)
    if raw_node.lower() in ("clear", "none", "-"):
        new_en, perm = await binding_service.set_binding(
            "skill", name, target_agent=target, scope_key=scope, reset_perm=True
        )
    else:
        new_en, perm = await binding_service.set_binding(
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


@agent_cmd.assign("tool.perm", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_tool_perm(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "tool.perm", lambda: exec_tool_perm(arp, bot, event))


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


@agent_cmd.assign("skill.perm", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_skill_perm(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "skill.perm", lambda: exec_skill_perm(arp, bot, event))


@agent_cmd.assign("skill.reload", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_skill_reload(matcher: Matcher) -> None:
    await run_agent_command(matcher, "skill.reload", exec_skill_reload)
