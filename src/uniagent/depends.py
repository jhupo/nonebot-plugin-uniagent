from typing import Annotated

from nonebot.adapters import Bot, Event
from nonebot.params import Depends

from .config import settings
from .context import TurnContext, resolve_turn_context


async def get_turn_context(bot: Bot, event: Event) -> TurnContext:
    """Lightweight NoneBot2 dependency resolving TurnContext (zero LLM side effects)."""
    return await resolve_turn_context(bot, event, isolation=settings.session.isolation)


TurnCtx = Annotated[TurnContext, Depends(get_turn_context)]
