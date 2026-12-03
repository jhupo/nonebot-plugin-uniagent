from typing import cast

from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from uniperm import perm_guard

from ..context import resolve_turn_context
from ..exceptions import InvalidCommandArgError
from ..i18n import t
from ..runtime import ALL_AGENTS, GLOBAL_SCOPE, ResourceKind, binding_service
from .definition import PERM_AGENT_ADMIN, agent_cmd
from .helpers import run_agent_command

_VALID_KINDS = ("mcp", "skill", "tool")


async def _resolve_scope(arp: Arparma, path: str, bot: Bot, event: Event) -> str:
    if bool(arp.query(f"{path}.is_global.value", False)):
        return GLOBAL_SCOPE
    ctx = await resolve_turn_context(bot, event)
    return ctx.session_key


def _resolve_target(arp: Arparma, path: str) -> str:
    raw = arp.query(f"{path}.target_agent.agent")
    return str(raw).strip().lower() if raw else ALL_AGENTS


async def exec_bind_list(arp: Arparma, bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
    raw_agent = arp.query("bind.list.target_agent.agent")
    target = str(raw_agent).strip().lower() if raw_agent else None
    rows = await binding_service.list_bindings(ctx.session_key, target_agent=target)
    if not rows:
        return t("reply.bind_empty", scope=ctx.session_key)
    lines = [t("reply.bind_header", scope=ctx.session_key, count=len(rows))]
    for kind, name, tgt, enabled, perm in rows:
        lines.append(
            t("reply.bind_item", kind=kind, name=name, target=tgt, enabled=enabled, perm=perm)
        )
    return "\n".join(lines)


async def exec_bind_add(arp: Arparma, bot: Bot, event: Event) -> str:
    kind_raw = str(arp.query("bind.add.kind")).strip().lower()
    if kind_raw not in _VALID_KINDS:
        raise InvalidCommandArgError(f"Unsupported resource kind '{kind_raw}'.")
    kind = cast(ResourceKind, kind_raw)
    name = str(arp.query("bind.add.name")).strip()
    target = _resolve_target(arp, "bind.add")
    scope = await _resolve_scope(arp, "bind.add", bot, event)
    raw_perm = arp.query("bind.add.perm.node")
    perm_val = str(raw_perm).strip() if raw_perm else None
    _, saved_perm = await binding_service.set_binding(
        kind,
        name,
        target_agent=target,
        scope_key=scope,
        enabled=True,
        perm_node=perm_val,
    )
    return t(
        "reply.bind_added",
        kind=kind,
        name=name,
        target=target,
        scope=scope,
        perm=saved_perm or "-",
    )


async def exec_bind_remove(arp: Arparma, bot: Bot, event: Event) -> str:
    kind_raw = str(arp.query("bind.remove.kind")).strip().lower()
    if kind_raw not in _VALID_KINDS:
        raise InvalidCommandArgError(f"Unsupported resource kind '{kind_raw}'.")
    kind = cast(ResourceKind, kind_raw)
    name = str(arp.query("bind.remove.name")).strip()
    target = _resolve_target(arp, "bind.remove")
    scope = await _resolve_scope(arp, "bind.remove", bot, event)
    removed = await binding_service.remove_binding(
        kind, name, target_agent=target, scope_key=scope
    )
    msg_key = "reply.bind_removed" if removed else "reply.bind_not_found"
    return t(msg_key, kind=kind, name=name, target=target, scope=scope)


@agent_cmd.assign("bind.list", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_bind_list(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "bind.list", lambda: exec_bind_list(arp, bot, event))


@agent_cmd.assign("bind.add", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_bind_add(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "bind.add", lambda: exec_bind_add(arp, bot, event))


@agent_cmd.assign("bind.remove", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_bind_remove(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "bind.remove", lambda: exec_bind_remove(arp, bot, event))
