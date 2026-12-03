from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from nonebot.adapters import Bot, Event
from nonebot.params import Depends
from uniperm import PermContext, resolve_perm_context

from .config import plugin_config


@dataclass
class TurnContext:
    """Host-agnostic per-turn context passed inside RunContextWrapper[TurnContext]."""

    session_key: str
    bot: Bot | None = None
    event: Event | None = None
    perm: PermContext | None = None
    attachments: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


def derive_session_key(
    perm: PermContext,
    isolation: Literal["scene", "member", "user"] = "scene",
) -> str:
    """Compute a deterministic session key from PermContext and isolation mode."""
    scope = perm.scope or "default"
    uid = perm.user_id or "anonymous"
    sid = perm.scene_id
    is_group = bool(sid and perm.scene_type not in (None, "private"))

    if isolation == "scene" and is_group:
        return f"scene:{scope}:{sid}"
    if isolation == "member" and is_group:
        return f"member:{scope}:{sid}:{uid}"
    return f"user:{scope}:{uid}"


async def resolve_turn_context(
    bot: Bot,
    event: Event,
    *,
    isolation: Literal["scene", "member", "user"] | None = None,
) -> TurnContext:
    """Resolve PermContext and construct a TurnContext for a NoneBot2 event."""
    mode = isolation or plugin_config.uniagent_session_isolation
    perm = await resolve_perm_context(bot, event)
    return TurnContext(
        session_key=derive_session_key(perm, isolation=mode),
        bot=bot,
        event=event,
        perm=perm,
    )


async def get_turn_context(bot: Bot, event: Event) -> TurnContext:
    """Lightweight NoneBot2 dependency resolving TurnContext (zero LLM side effects)."""
    return await resolve_turn_context(bot, event)


TurnCtx = Annotated[TurnContext, Depends(get_turn_context)]
