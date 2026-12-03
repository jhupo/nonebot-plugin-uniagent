from collections.abc import Awaitable, Callable

from arclet.alconna import Arparma
from nonebot import logger
from nonebot.adapters import Bot, Event
from nonebot.exception import MatcherException
from nonebot.matcher import Matcher

from ..context import resolve_turn_context
from ..exceptions import AgentPluginError
from ..i18n import t
from ..runtime import ALL_AGENTS, GLOBAL_SCOPE


async def resolve_cmd_scope(arp: Arparma, path: str, bot: Bot, event: Event) -> str:
    """Resolve '--global' flag to GLOBAL_SCOPE, otherwise current event's session_key."""
    if bool(arp.query(f"{path}.is_global.value", False)):
        return GLOBAL_SCOPE
    ctx = await resolve_turn_context(bot, event)
    return ctx.session_key


def resolve_cmd_target(arp: Arparma, path: str) -> str:
    """Resolve optional '--agent <key>' option, defaulting to ALL_AGENTS ('*')."""
    raw = arp.query(f"{path}.target_agent.agent")
    return str(raw).strip().lower() if raw else ALL_AGENTS


async def run_agent_command(
    matcher: Matcher,
    subcmd: str,
    action: Callable[[], Awaitable[str]],
) -> None:
    """Execute a /agent subcommand and map AgentPluginError to localized replies."""
    try:
        output = await action()
    except MatcherException:
        raise
    except AgentPluginError as exc:
        logger.warning(f"[uniagent] /agent {subcmd} error code='{exc.code}': {exc}")
        await matcher.finish(t(f"error.{exc.code}", **exc.params))
    if output:
        await matcher.finish(output)
    await matcher.finish()
