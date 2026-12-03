from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from uniperm import check_perm, perm_guard

from ..config import plugin_config
from ..context import resolve_turn_context
from ..exceptions import InvalidCommandArgError
from ..execution import approval_service, concurrency_controller
from ..i18n import t
from ..runtime import (
    GLOBAL_SCOPE,
    mcp_registry,
    policy_manager,
    provider_registry,
    sandbox_store,
    session_manager,
)
from .definition import PERM_AGENT_ADMIN, PERM_AGENT_CLEAR, agent_cmd
from .helpers import run_agent_command


async def _resolve_target_session(
    target: str | None, bot: Bot, event: Event
) -> str:
    ctx = await resolve_turn_context(
        bot, event, isolation=plugin_config.uniagent_session_isolation
    )
    if target is None or target.strip() == "" or target.strip() == ctx.session_key:
        return ctx.session_key
    if not await check_perm(bot, event, PERM_AGENT_ADMIN):
        raise InvalidCommandArgError("Cross-session operation requires uniagent.admin permission.")
    return target.strip()


# --- Status ---


async def exec_status(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(
        bot, event, isolation=plugin_config.uniagent_session_isolation
    )
    model_name, model_source = await policy_manager.resolve_model(ctx.session_key)
    mcp_rows = await mcp_registry.status_rows()
    mcp_active = sum(1 for _, _, _, status in mcp_rows if status == "active")
    skills = await policy_manager.list_skill_statuses(ctx.session_key)
    pending = await approval_service.list_pending(None)
    sandboxes = await sandbox_store.list_states()
    return t(
        "reply.status_summary",
        model=model_name or "(sdk-default)",
        model_source=model_source,
        backend=plugin_config.uniagent_session_backend,
        isolation=plugin_config.uniagent_session_isolation,
        concurrency=plugin_config.uniagent_concurrency,
        active_turns=concurrency_controller.active_count(),
        mcp_active=mcp_active,
        mcp_total=len(mcp_rows),
        skills_count=len(skills),
        pending_count=len(pending),
        sandbox_count=len(sandboxes),
    )


# --- Session commands ---


async def exec_clear(arp: Arparma, bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(
        bot, event, isolation=plugin_config.uniagent_session_isolation
    )
    await session_manager.clear_session(ctx.session_key)
    drop_sandbox = bool(arp.query("clear.sandbox.value", False))
    if drop_sandbox:
        await sandbox_store.release(ctx.session_key)
        return t("reply.session_cleared_sandbox", session_key=ctx.session_key)
    return t("reply.session_cleared", session_key=ctx.session_key)


async def exec_session_info(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(
        bot, event, isolation=plugin_config.uniagent_session_isolation
    )
    msg_count = await session_manager.count_items(ctx.session_key)
    busy = concurrency_controller.is_busy(ctx.session_key)
    model_name, model_source = await policy_manager.resolve_model(ctx.session_key)
    active_skills = await policy_manager.active_skills(ctx.session_key)
    return t(
        "reply.session_info",
        session_key=ctx.session_key,
        isolation=plugin_config.uniagent_session_isolation,
        backend=plugin_config.uniagent_session_backend,
        messages=msg_count,
        busy=busy,
        model=model_name or "(sdk-default)",
        model_source=model_source,
        skills_count=len(active_skills),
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
    ctx = await resolve_turn_context(
        bot, event, isolation=plugin_config.uniagent_session_isolation
    )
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


# --- Model commands ---


async def exec_model_list(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(
        bot, event, isolation=plugin_config.uniagent_session_isolation
    )
    model_name, source = await policy_manager.resolve_model(ctx.session_key)
    prefixes = provider_registry.list_provider_prefixes()
    overrides = await policy_manager.list_model_overrides()
    override_lines = (
        "\n".join(t("reply.model_override_item", scope=sc, model=m) for sc, m in overrides)
        if overrides
        else t("reply.model_overrides_none")
    )
    return t(
        "reply.model_summary",
        scope=ctx.session_key,
        model=model_name or "(sdk-default)",
        source=source,
        providers=", ".join(prefixes) if prefixes else "(default openai)",
        overrides=override_lines,
    )


async def exec_model_set(arp: Arparma, bot: Bot, event: Event) -> str:
    model_name = str(arp.query("model.set.model")).strip()
    if not model_name:
        raise InvalidCommandArgError("Model name must be non-empty.")
    if bool(arp.query("model.set.is_global.value", False)):
        scope = GLOBAL_SCOPE
    else:
        ctx = await resolve_turn_context(
            bot, event, isolation=plugin_config.uniagent_session_isolation
        )
        scope = ctx.session_key
    saved = await policy_manager.set_model_override(scope, model_name)
    return t("reply.model_updated", scope=scope, model=saved)


async def exec_model_reset(arp: Arparma, bot: Bot, event: Event) -> str:
    if bool(arp.query("model.reset.is_global.value", False)):
        scope = GLOBAL_SCOPE
    else:
        ctx = await resolve_turn_context(
            bot, event, isolation=plugin_config.uniagent_session_isolation
        )
        scope = ctx.session_key
    cleared = await policy_manager.clear_model_override(scope)
    key = "reply.model_reset" if cleared else "reply.model_reset_none"
    return t(key, scope=scope)


# --- Sandbox commands ---


async def exec_sandbox_list() -> str:
    rows = await sandbox_store.list_states()
    if not rows:
        return t("reply.sandbox_empty")
    lines = [t("reply.sandbox_header", count=len(rows))]
    for s_key, agent_name in rows:
        lines.append(t("reply.sandbox_item", session_key=s_key, agent=agent_name or "-"))
    return "\n".join(lines)


async def exec_sandbox_release(arp: Arparma, bot: Bot, event: Event) -> str:
    target = arp.query("sandbox.release.session_key")
    if target is None:
        ctx = await resolve_turn_context(
            bot, event, isolation=plugin_config.uniagent_session_isolation
        )
        session_key = ctx.session_key
    else:
        session_key = str(target)
    removed = await sandbox_store.release(session_key)
    key = "reply.sandbox_released" if removed else "reply.sandbox_not_found"
    return t(key, session_key=session_key)


# --- Matcher bindings ---


@agent_cmd.assign("status", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_status(bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "status", lambda: exec_status(bot, event))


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
    await run_agent_command(
        matcher, "session.clear", lambda: exec_session_clear(arp, bot, event)
    )


@agent_cmd.assign("session.pop", parameterless=[perm_guard(PERM_AGENT_CLEAR)])
async def _on_session_pop(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "session.pop", lambda: exec_session_pop(arp, bot, event))


@agent_cmd.assign("session.cancel", parameterless=[perm_guard(PERM_AGENT_CLEAR)])
async def _on_session_cancel(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(
        matcher, "session.cancel", lambda: exec_session_cancel(arp, bot, event)
    )


@agent_cmd.assign("model.list", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_model_list(bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "model.list", lambda: exec_model_list(bot, event))


@agent_cmd.assign("model.set", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_model_set(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "model.set", lambda: exec_model_set(arp, bot, event))


@agent_cmd.assign("model.reset", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_model_reset(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "model.reset", lambda: exec_model_reset(arp, bot, event))


@agent_cmd.assign("sandbox.list", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_sandbox_list(matcher: Matcher) -> None:
    await run_agent_command(matcher, "sandbox.list", exec_sandbox_list)


@agent_cmd.assign("sandbox.release", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_sandbox_release(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(
        matcher, "sandbox.release", lambda: exec_sandbox_release(arp, bot, event)
    )
