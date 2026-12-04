from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from agents import RunContextWrapper
from nonebot.adapters import Bot, Event
from nonebot.params import Depends
from nonebot.permission import SUPERUSER
from pydantic import ConfigDict, InstanceOf
from uniperm import PermContext, check_perm, evaluate_subjects, resolve_perm_context

from .config import plugin_config


@dataclass
class TurnContext:
    """Host-agnostic per-turn context passed inside RunContextWrapper[TurnContext]."""

    __pydantic_config__ = ConfigDict(arbitrary_types_allowed=True)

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


def is_group_context(ctx: TurnContext | None) -> bool:
    """Return True when `ctx` originates from a non-private group/channel scene."""
    if ctx is None or ctx.perm is None:
        return False
    return bool(ctx.perm.scene_id and ctx.perm.scene_type not in (None, "private"))


def sender_label(ctx: TurnContext | None) -> str:
    """Return a concise speaker label like 'Alice (uid_1)' for group attribution."""
    if ctx is None or ctx.perm is None:
        return "anonymous"
    uid = ctx.perm.user_id or "anonymous"
    name = (ctx.perm.user_name or "").strip()
    if name and name != uid:
        return f"{name} ({uid})"
    return uid


async def _eval_single_perm(perm: PermContext, node: str) -> bool:
    keys = [entry.key for entry in perm.subjects]
    res = await evaluate_subjects(keys, node)
    return bool(res.allowed)


async def check_turn_perm(ctx: TurnContext | None, node: str | None) -> bool:
    """Check a uniperm node for `ctx`, supporting multi-user intersection on coalesced turns."""
    if not node:
        return True
    if ctx is None:
        return False
    # If multiple users were coalesced in session scope, enforce least-privilege intersection.
    coalesced_perms = ctx.metadata.get("_coalesce_perms")
    if isinstance(coalesced_perms, list) and coalesced_perms:
        for perm in coalesced_perms:
            if not isinstance(perm, PermContext) or not await _eval_single_perm(perm, node):
                return False
        return True

    if ctx.bot is not None and ctx.event is not None and await SUPERUSER(ctx.bot, ctx.event):
        return True
    if ctx.perm is not None:
        return await _eval_single_perm(ctx.perm, node)
    if ctx.bot is not None and ctx.event is not None:
        return await check_perm(ctx.bot, ctx.event, node)
    return False


def perm_enabled(
    node: str | None,
) -> Callable[[RunContextWrapper[Any], Any], Awaitable[bool]]:
    """Build an SDK-compatible async `is_enabled` callback gated by a uniperm node."""

    async def _is_enabled(wrapper: RunContextWrapper[Any], _agent: Any) -> bool:
        ctx = getattr(wrapper, "context", None)
        return await check_turn_perm(ctx if isinstance(ctx, TurnContext) else None, node)

    return _is_enabled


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


TurnCtx = Annotated[TurnContext, InstanceOf(), Depends(get_turn_context)]
