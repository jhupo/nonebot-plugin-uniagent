import contextlib
import inspect
import re
import weakref
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, Literal, TypeVar, overload

from agents import Agent, AgentBase
from nonebot_plugin_orm import get_session
from sqlalchemy import delete, select
from uniperm import get_node, register_node

from ..config import Config, plugin_config
from ..context import TurnContext, check_turn_perm
from ..models import AgentPolicyRecord, SceneRouteRecord, utcnow
from ._store import GLOBAL_SCOPE, load_scoped_rows
from .strategies import (
    DEFAULT_ROUTER_INSTRUCTIONS,
    MountedAgent,
    RoutingStrategy,
    SDKRouterStrategy,
)

_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_STICKY_MAX_ENTRIES = 4096


def _sticky_key(ctx: TurnContext) -> tuple[str, str]:
    uid = ctx.perm.user_id if ctx.perm and ctx.perm.user_id else "anonymous"
    return (ctx.session_key, uid)


class AgentRouterRegistry:
    """Plug-and-play registry with auto default RBAC nodes, pinning, stickiness, and strategy."""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._mounted: dict[str, MountedAgent] = {}
        self._name_to_key: dict[str, str] = {}
        self._seen_agents: weakref.WeakSet[AgentBase[Any]] = weakref.WeakSet()
        self._sticky: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._default_strategy = SDKRouterStrategy()
        self._strategy: RoutingStrategy = self._default_strategy

    def mount(
        self,
        agent: AgentBase[Any],
        *,
        key: str,
        description: str,
        mode: Literal["handoff", "tool"] = "handoff",
        perm_node: str | None = None,
        handoff_input_type: type[Any] | None = None,
        routable: bool = True,
        formatter: Callable[[Any], Any] | None = None,
        replace: bool = False,
    ) -> MountedAgent:
        clean = key.strip().lower()
        if not _KEY_RE.match(clean):
            raise ValueError(
                f"Invalid mounted agent key '{key}'. Must match ^[a-z0-9][a-z0-9_-]{{0,63}}$."
            )
        if clean in self._mounted and not replace:
            raise ValueError(f"Agent key '{clean}' is already mounted (pass replace=True).")

        resolved_perm: str | None = (
            perm_node.strip() if perm_node else (f"uniagent.agent.{clean}" if routable else None)
        )
        if resolved_perm and get_node(resolved_perm) is None:
            register_node(
                resolved_perm,
                description=f"Access mounted agent '{clean}'",
                default=self._cfg.uniagent_default_agent_perm,
            )

        entry = MountedAgent(
            key=clean,
            agent=agent,
            description=description.strip() or agent.name,
            mode=mode,
            perm_node=resolved_perm,
            handoff_input_type=handoff_input_type,
            routable=routable,
            formatter=formatter,
        )
        self._mounted[clean] = entry
        self._name_to_key[agent.name] = clean
        return entry

    def unmount(self, key: str) -> bool:
        clean = key.strip().lower()
        entry = self._mounted.pop(clean, None)
        if entry is None:
            return False
        self._name_to_key.pop(entry.agent.name, None)
        return True

    def get(self, key: str) -> MountedAgent | None:
        return self._mounted.get(key.strip().lower())

    def list_mounted(self) -> list[MountedAgent]:
        return [self._mounted[k] for k in sorted(self._mounted)]

    def track_agent(self, agent: AgentBase[Any]) -> None:
        """Weakly track an ad-hoc (unmounted) AgentBase so commands can introspect it via SDK."""
        with contextlib.suppress(TypeError):
            self._seen_agents.add(agent)

    def all_agents(self) -> list[AgentBase[Any]]:
        """Return deduplicated live AgentBase instances (mounted + weakly tracked ad-hoc)."""
        seen_ids: set[int] = set()
        out: list[AgentBase[Any]] = []
        for entry in self.list_mounted():
            aid = id(entry.agent)
            if aid not in seen_ids:
                seen_ids.add(aid)
                out.append(entry.agent)
        for agent in list(self._seen_agents):
            aid = id(agent)
            if aid not in seen_ids:
                seen_ids.add(aid)
                out.append(agent)
        return out

    def agent_identifiers(self, agent: AgentBase[Any]) -> list[str]:
        """Return matching identifiers (mounted key + agent.name) for resource binding lookup."""
        ids: list[str] = []
        mapped = self._name_to_key.get(agent.name)
        if mapped:
            ids.append(mapped)
        name_low = agent.name.strip().lower()
        if name_low and name_low not in ids:
            ids.append(name_low)
        return ids

    def set_strategy(self, strategy: RoutingStrategy | None) -> None:
        self._strategy = strategy if strategy is not None else self._default_strategy

    def resumable_key_for(self, agent: AgentBase[Any]) -> str:
        """Return 'mounted:<key>' when `agent` is registered via @uniagent.agent."""
        mapped = self._name_to_key.get(agent.name)
        return f"mounted:{mapped}" if mapped else ""

    def resolve_resumable_entry(
        self,
        resumable_key: str,
        agent_name: str = "",
    ) -> tuple[AgentBase[Any], Callable[[Any], Any] | None] | None:
        """Resolve an Agent and optional formatter for cross-restart HITL resumption."""
        target = (
            resumable_key.removeprefix("mounted:") if resumable_key.startswith("mounted:") else ""
        )
        if target == "__router__":
            return (
                self._default_strategy.compose(
                    [e for e in self.list_mounted() if e.routable],
                    instructions=DEFAULT_ROUTER_INSTRUCTIONS,
                    model=self._cfg.uniagent_router_model,
                ),
                None,
            )
        if target == "__default__":
            return (
                Agent[TurnContext](
                    name="uniagent_default",
                    instructions=DEFAULT_ROUTER_INSTRUCTIONS,
                ),
                None,
            )
        if target:
            entry = self._mounted.get(target)
            if entry is not None:
                return entry.agent, entry.formatter
        if resumable_key and resumable_key in self._mounted:
            entry = self._mounted[resumable_key]
            return entry.agent, entry.formatter
        if agent_name:
            mapped = self._name_to_key.get(agent_name)
            if mapped and mapped in self._mounted:
                entry = self._mounted[mapped]
                return entry.agent, entry.formatter
        return None

    def record_last_agent(self, ctx: TurnContext, agent_name: str | None) -> None:
        if not agent_name:
            return
        key = self._name_to_key.get(agent_name)
        if not key:
            return
        skey = _sticky_key(ctx)
        self._sticky[skey] = key
        self._sticky.move_to_end(skey)
        while len(self._sticky) > _STICKY_MAX_ENTRIES:
            self._sticky.popitem(last=False)

    def get_last_agent(self, ctx: TurnContext) -> str | None:
        return self._sticky.get(_sticky_key(ctx))

    async def set_agent_enabled(self, scope_key: str, agent_key: str, enabled: bool) -> None:
        clean = agent_key.strip().lower()
        async with get_session() as sess:
            row = await sess.scalar(
                select(AgentPolicyRecord).where(
                    AgentPolicyRecord.scope_key == scope_key,
                    AgentPolicyRecord.agent_key == clean,
                )
            )
            if row is None:
                sess.add(
                    AgentPolicyRecord(
                        scope_key=scope_key,
                        agent_key=clean,
                        enabled=enabled,
                        updated_at=utcnow(),
                    )
                )
            else:
                row.enabled = enabled
                row.updated_at = utcnow()
            await sess.commit()

    async def _effective_agent_flags(self, session_key: str) -> dict[str, bool]:
        rows = await load_scoped_rows(AgentPolicyRecord, session_key)
        flags: dict[str, bool] = {}
        for row in rows:
            if row.scope_key == GLOBAL_SCOPE:
                flags[row.agent_key] = row.enabled
        for row in rows:
            if row.scope_key == session_key:
                flags[row.agent_key] = row.enabled
        return flags

    async def pin_session(self, session_key: str, agent_key: str) -> None:
        clean = agent_key.strip().lower()
        async with get_session() as sess:
            row = await sess.scalar(
                select(SceneRouteRecord).where(SceneRouteRecord.session_key == session_key)
            )
            if row is None:
                sess.add(
                    SceneRouteRecord(
                        session_key=session_key,
                        agent_key=clean,
                        updated_at=utcnow(),
                    )
                )
            else:
                row.agent_key = clean
                row.updated_at = utcnow()
            await sess.commit()

    async def unpin_session(self, session_key: str) -> bool:
        async with get_session() as sess:
            res = await sess.execute(
                delete(SceneRouteRecord).where(SceneRouteRecord.session_key == session_key)
            )
            await sess.commit()
            return bool(res.rowcount)

    async def get_pinned_key(self, session_key: str) -> str | None:
        async with get_session() as sess:
            row = await sess.scalar(
                select(SceneRouteRecord).where(SceneRouteRecord.session_key == session_key)
            )
            return row.agent_key if row is not None else None

    async def list_route_statuses(
        self, session_key: str
    ) -> tuple[str | None, list[tuple[MountedAgent, bool]]]:
        pinned = await self.get_pinned_key(session_key)
        flags = await self._effective_agent_flags(session_key)
        rows = [(entry, flags.get(entry.key, True)) for entry in self.list_mounted()]
        return pinned, rows

    async def resolve_agent(
        self,
        ctx: TurnContext,
        *,
        query_text: str = "",
        strategy: RoutingStrategy | None = None,
    ) -> tuple[AgentBase[Any], str]:
        flags = await self._effective_agent_flags(ctx.session_key)

        pinned_key = await self.get_pinned_key(ctx.session_key)
        if pinned_key:
            pinned = self._mounted.get(pinned_key)
            if (
                pinned is not None
                and flags.get(pinned.key, True)
                and await check_turn_perm(ctx, pinned.perm_node)
            ):
                return pinned.agent, f"mounted:{pinned.key}"

        candidates: list[MountedAgent] = []
        for entry in self.list_mounted():
            if not entry.routable:
                continue
            if not flags.get(entry.key, True):
                continue
            if not await check_turn_perm(ctx, entry.perm_node):
                continue
            candidates.append(entry)

        active_strategy = strategy or self._strategy
        return await active_strategy.route(
            ctx,
            query_text,
            candidates,
            last_agent_key=self.get_last_agent(ctx),
        )


agent_router = AgentRouterRegistry(plugin_config)

TAgent = TypeVar("TAgent", bound=AgentBase[Any])


def _derive_key(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", raw.strip().lower()).strip("_-")
    if not cleaned:
        raise ValueError(f"Cannot derive a valid agent key from '{raw}'. Pass key=... explicitly.")
    return cleaned[:64]


@overload
def agent(
    target: TAgent,
    *,
    key: str | None = None,
    description: str | None = None,
    mode: Literal["handoff", "tool"] = "handoff",
    perm_node: str | None = None,
    handoff_input_type: type[Any] | None = None,
    routable: bool = True,
    formatter: Callable[[Any], Any] | None = None,
    replace: bool = False,
) -> TAgent: ...


@overload
def agent(
    target: Callable[[], TAgent],
    *,
    key: str | None = None,
    description: str | None = None,
    mode: Literal["handoff", "tool"] = "handoff",
    perm_node: str | None = None,
    handoff_input_type: type[Any] | None = None,
    routable: bool = True,
    formatter: Callable[[Any], Any] | None = None,
    replace: bool = False,
) -> TAgent: ...


@overload
def agent(
    target: None = None,
    *,
    key: str | None = None,
    description: str | None = None,
    mode: Literal["handoff", "tool"] = "handoff",
    perm_node: str | None = None,
    handoff_input_type: type[Any] | None = None,
    routable: bool = True,
    formatter: Callable[[Any], Any] | None = None,
    replace: bool = False,
) -> Callable[[TAgent | Callable[[], TAgent]], TAgent]: ...


def agent(
    target: TAgent | Callable[[], TAgent] | None = None,
    *,
    key: str | None = None,
    description: str | None = None,
    mode: Literal["handoff", "tool"] = "handoff",
    perm_node: str | None = None,
    handoff_input_type: type[Any] | None = None,
    routable: bool = True,
    formatter: Callable[[Any], Any] | None = None,
    replace: bool = False,
) -> Any:
    """Declare and register a native SDK Agent/SandboxAgent (decorator or expression form)."""

    def _register(obj: TAgent | Callable[[], TAgent]) -> TAgent:
        fn_doc: str | None = None
        fn_name: str | None = None
        if isinstance(obj, AgentBase):
            instance = obj
        elif callable(obj):
            fn_doc = inspect.getdoc(obj)
            fn_name = getattr(obj, "__name__", None)
            instance = obj()
            if not isinstance(instance, AgentBase):
                raise TypeError(
                    f"@uniagent.agent factory must return AgentBase, got {type(instance).__name__}."
                )
        else:
            raise TypeError(
                f"uniagent.agent() expects an AgentBase or factory, got {type(obj).__name__}."
            )

        resolved_key = key or _derive_key(instance.name or fn_name or "agent")
        resolved_desc = (
            description
            or getattr(instance, "handoff_description", None)
            or fn_doc
            or instance.name
        )
        agent_router.mount(
            instance,
            key=resolved_key,
            description=str(resolved_desc),
            mode=mode,
            perm_node=perm_node,
            handoff_input_type=handoff_input_type,
            routable=routable,
            formatter=formatter,
            replace=replace,
        )
        return instance

    if target is not None:
        return _register(target)
    return _register


def unmount_agent(key: str) -> bool:
    """Unmount a previously mounted business plugin Agent."""
    return agent_router.unmount(key)


def set_routing_strategy(strategy: RoutingStrategy | None) -> None:
    """Replace the active RoutingStrategy (SDKRouter, custom prompt, JEV, vector, etc.)."""
    agent_router.set_strategy(strategy)


async def resolve_agent(
    ctx: TurnContext,
    *,
    query_text: str = "",
    strategy: RoutingStrategy | None = None,
) -> tuple[AgentBase[Any], str]:
    """Resolve the target Agent and resumable key for a TurnContext."""
    return await agent_router.resolve_agent(ctx, query_text=query_text, strategy=strategy)
