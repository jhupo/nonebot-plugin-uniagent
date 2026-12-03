from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from uniperm import check_perm, perm_guard

from ..config import plugin_config
from ..context import resolve_turn_context
from ..exceptions import InvalidCommandArgError
from ..execution import concurrency_controller
from ..i18n import t
from ..runtime import binding_service, policy_manager, sandbox_store, session_manager
from .definition import PERM_AGENT_ADMIN, PERM_AGENT_CLEAR, agent_cmd
from .helpers import run_agent_command


async def _resolve_target_session(target: str | None, bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
    if target is None or target.strip() == "" or target.strip() == ctx.session_key:
        return ctx.session_key
    if not await check_perm(bot, event, PERM_AGENT_ADMIN):
        raise InvalidCommandArgError("Cross-session operation requires uniagent.admin permission.")
    return target.strip()


async def exec_clear(arp: Arparma, bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
    await session_manager.clear_session(ctx.session_key)
    if bool(arp.query("clear.sandbox.value", False)):
        await sandbox_store.release(ctx.session_key)
        return t("reply.session_cleared_sandbox", session_key=ctx.session_key)
    return t("reply.session_cleared", session_key=ctx.session_key)


async def exec_session_info(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
    msg_count = await session_manager.count_items(ctx.session_key)
    busy = concurrency_controller.is_busy(ctx.session_key)
    model_name, model_source = await policy_manager.resolve_model(ctx.session_key)
    resolved = await binding_service.resolve_for_turn((), ctx)
    return t(
        "reply.session_info",
        session_key=ctx.session_key,
        isolation=plugin_config.uniagent_session_isolation,
        backend=plugin_config.uniagent_session_backend,
        messages=msg_count,
        busy=busy,
        model=model_name or "(sdk-default)",
        model_source=model_source,
        skills_count=len(resolved.skills),
    )


async def exec_session_list() -> str:
    rows = await session_manager.list_sessions()
    if not rows:
        return t("reply.session_empty", backend=plugin_config.uniagent_session_backend)
    lines = [t("reply.session_header", count=len(rows))]
    for s_key, count in rows:
        lines.append(t("reply.session_item", session_key=s_key, messages=count))
    return "\n".join(lines)


async def exec_session_clear(arp: Arparma, bot: Bot, event: Event) -> str:
    raw_target = arp.query("session.clear.session_key")
    session_key = await _resolve_target_session(
        str(raw_target) if raw_target is not None else None, bot, event
    )
    await session_manager.clear_session(session_key)
    if bool(arp.query("session.clear.sandbox.value", False)):
        await sandbox_store.release(session_key)
        return t("reply.session_cleared_sandbox", session_key=session_key)
    return t("reply.session_cleared", session_key=session_key)


async def exec_session_pop(arp: Arparma, bot: Bot, event: Event) -> str:
    raw_count = arp.query("session.pop.count")
    count = 1 if raw_count is None else int(raw_count)
    if count < 1:
        raise InvalidCommandArgError("count must be >= 1.")
    ctx = await resolve_turn_context(bot, event)
    removed = await session_manager.pop_items(ctx.session_key, count=count)
    return t("reply.session_popped", removed=removed, session_key=ctx.session_key)


async def exec_session_cancel(arp: Arparma, bot: Bot, event: Event) -> str:
    raw_target = arp.query("session.cancel.session_key")
    session_key = await _resolve_target_session(
        str(raw_target) if raw_target is not None else None, bot, event
    )
    cancelled = concurrency_controller.cancel(session_key)
    key = "reply.session_cancelled" if cancelled else "reply.session_not_running"
    return t(key, session_key=session_key)


@agent_cmd.assign("clear", parameterless=[perm_guard(PERM_AGENT_CLEAR)])
async def _on_clear(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "clear", lambda: exec_clear(arp, bot, event))


@agent_cmd.assign("session.info", parameterless=[perm_guard(PERM_AGENT_CLEAR)])
async def _on_session_info(bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "session.info", lambda: exec_session_info(bot, event))


@agent_cmd.assign("session.list", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_session_list(matcher: Matcher) -> None:
    await run_agent_command(matcher, "session.list", exec_session_list)


@agent_cmd.assign("session.clear", parameterless=[perm_guard(PERM_AGENT_CLEAR)])
async def _on_session_clear(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "session.clear", lambda: exec_session_clear(arp, bot, event))


@agent_cmd.assign("session.pop", parameterless=[perm_guard(PERM_AGENT_CLEAR)])
async def _on_session_pop(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "session.pop", lambda: exec_session_pop(arp, bot, event))


@agent_cmd.assign("session.cancel", parameterless=[perm_guard(PERM_AGENT_CLEAR)])
async def _on_session_cancel(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "session.cancel", lambda: exec_session_cancel(arp, bot, event))
