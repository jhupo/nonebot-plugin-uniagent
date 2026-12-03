from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from uniperm import perm_guard

from ..context import resolve_turn_context
from ..i18n import t
from ..runtime import GLOBAL_SCOPE, agent_router
from .definition import PERM_AGENT_ADMIN, agent_cmd
from .helpers import run_agent_command


async def exec_route_list(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
    pinned, rows = await agent_router.list_route_statuses(ctx.session_key)
    if not rows:
        return t("reply.route_empty")
    lines = [t("reply.route_header", scope=ctx.session_key, pin=pinned or "auto", count=len(rows))]
    for entry, enabled in rows:
        lines.append(
            t(
                "reply.route_item",
                agent_key=entry.key,
                mode=entry.mode,
                enabled=enabled,
                perm=entry.perm_node or "-",
                desc=entry.description,
            )
        )
    return "\n".join(lines)


async def exec_route_pin(arp: Arparma, bot: Bot, event: Event) -> str:
    agent_key = str(arp.query("route.pin.key")).strip().lower()
    if agent_router.get(agent_key) is None:
        return t("reply.route_not_found", agent_key=agent_key)
    ctx = await resolve_turn_context(bot, event)
    await agent_router.pin_session(ctx.session_key, agent_key)
    return t("reply.route_pinned", session_key=ctx.session_key, agent_key=agent_key)


async def exec_route_unpin(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
    removed = await agent_router.unpin_session(ctx.session_key)
    msg_key = "reply.route_unpinned" if removed else "reply.route_not_pinned"
    return t(msg_key, session_key=ctx.session_key)


async def exec_route_toggle(arp: Arparma, bot: Bot, event: Event, *, enabled: bool) -> str:
    sub = "enable" if enabled else "disable"
    agent_key = str(arp.query(f"route.{sub}.key")).strip().lower()
    if agent_router.get(agent_key) is None:
        return t("reply.route_not_found", agent_key=agent_key)
    if bool(arp.query(f"route.{sub}.is_global.value", False)):
        scope = GLOBAL_SCOPE
    else:
        ctx = await resolve_turn_context(bot, event)
        scope = ctx.session_key
    await agent_router.set_agent_enabled(scope, agent_key, enabled)
    return t("reply.route_updated", agent_key=agent_key, scope=scope, enabled=enabled)


@agent_cmd.assign("route.list", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_route_list(bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "route.list", lambda: exec_route_list(bot, event))


@agent_cmd.assign("route.pin", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_route_pin(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "route.pin", lambda: exec_route_pin(arp, bot, event))


@agent_cmd.assign("route.unpin", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_route_unpin(bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "route.unpin", lambda: exec_route_unpin(bot, event))


@agent_cmd.assign("route.enable", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_route_enable(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(
        matcher, "route.enable", lambda: exec_route_toggle(arp, bot, event, enabled=True)
    )


@agent_cmd.assign("route.disable", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_route_disable(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(
        matcher, "route.disable", lambda: exec_route_toggle(arp, bot, event, enabled=False)
    )
