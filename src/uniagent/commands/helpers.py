from collections.abc import Awaitable, Callable

from nonebot import logger
from nonebot.exception import MatcherException
from nonebot.matcher import Matcher

from ..exceptions import AgentPluginError
from ..i18n import t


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
