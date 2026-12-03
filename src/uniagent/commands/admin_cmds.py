from arclet.alconna import Arparma
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from uniperm import perm_guard

from ..config import plugin_config
from ..context import resolve_turn_context
from ..i18n import t
from ..runtime import sandbox_store, session_manager
from .definition import PERM_AGENT_ADMIN, PERM_AGENT_CLEAR, agent_cmd
from .helpers import run_agent_command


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


@agent_cmd.assign("clear", parameterless=[perm_guard(PERM_AGENT_CLEAR)])
async def _on_clear(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(matcher, "clear", lambda: exec_clear(arp, bot, event))


@agent_cmd.assign("sandbox.list", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_sandbox_list(matcher: Matcher) -> None:
    await run_agent_command(matcher, "sandbox.list", exec_sandbox_list)


@agent_cmd.assign("sandbox.release", parameterless=[perm_guard(PERM_AGENT_ADMIN)])
async def _on_sandbox_release(arp: Arparma, bot: Bot, event: Event, matcher: Matcher) -> None:
    await run_agent_command(
        matcher, "sandbox.release", lambda: exec_sandbox_release(arp, bot, event)
    )
