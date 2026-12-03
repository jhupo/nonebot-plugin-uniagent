from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from uniperm import perm_guard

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
    skill_catalog,
)
from .definition import PERM_AGENT_ADMIN, agent_cmd
from .helpers import run_agent_command


async def exec_status(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
    model_name, model_source = await policy_manager.resolve_model(ctx.session_key)
    mcp_rows = await mcp_registry.status_rows()
    mcp_active = sum(1 for _, _, _, status in mcp_rows if status == "active")
    skills = skill_catalog.list_specs()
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


async def exec_model_list(bot: Bot, event: Event) -> str:
    ctx = await resolve_turn_context(bot, event)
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
        ctx = await resolve_turn_context(bot, event)
        scope = ctx.session_key
    saved = await policy_manager.set_model_override(scope, model_name)
    return t("reply.model_updated", scope=scope, model=saved)


async def exec_model_reset(arp: Arparma, bot: Bot, event: Event) -> str:
    if bool(arp.query("model.reset.is_global.value", False)):
        scope = GLOBAL_SCOPE
    else:
        ctx = await resolve_turn_context(bot, event)
        scope = ctx.session_key
    cleared = await policy_manager.clear_model_override(scope)
    key = "reply.model_reset" if cleared else "reply.model_reset_none"
    return t(key, scope=scope)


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
        ctx = await resolve_turn_context(bot, event)
        session_key = ctx.session_key
    else:
        session_key = str(target)
    removed = await sandbox_store.release(session_key)
    key = "reply.sandbox_released" if removed else "reply.sandbox_not_found"
    return t(key, session_key=session_key)


@agent_cmd.assign("status", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_status(bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "status", lambda: exec_status(bot, event))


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
