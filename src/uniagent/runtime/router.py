import re
from collections import OrderedDict
from typing import Any, Literal

from agents import Agent, AgentBase
from nonebot_plugin_orm import get_session
from sqlalchemy import delete, select
from uniperm import get_node, register_node

from ..config import Config, plugin_config
from ..context import TurnContext, check_turn_perm
from ..models import AgentPolicyRecord, SceneRouteRecord, utcnow
from .policies import GLOBAL_SCOPE, load_scoped_rows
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
        replace: bool = False,
    ) -> MountedAgent:
        clean = key.strip().lower()
        if not _KEY_RE.match(clean):
            raise ValueError(
                f"Invalid mounted agent key '{key}'. Must match ^[a-z0-9][a-z0-9_-]{{0,63}}$."
            )
        if clean in self._mounted and not replace:
            raise ValueError(f"Agent key '{clean}' is already mounted (pass replace=True).")

        resolved_perm = perm_node.strip() if perm_node else f"uniagent.agent.{clean}"
        if get_node(resolved_perm) is None:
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

    def resolve_resumable(self, resumable_key: str) -> AgentBase[Any] | None:
        if not resumable_key.startswith("mounted:"):
            return None
        target = resumable_key.removeprefix("mounted:")
        if target == "__router__":
            return self._default_strategy.compose(
                self.list_mounted(),
                instructions=DEFAULT_ROUTER_INSTRUCTIONS,
                model=self._cfg.uniagent_router_model,
            )
        if target == "__default__":
            return Agent[TurnContext](
                name="uniagent_default",
                instructions=DEFAULT_ROUTER_INSTRUCTIONS,
            )
        entry = self._mounted.get(target)
        return entry.agent if entry is not None else None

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


def mount_agent(
    agent: AgentBase[Any],
    *,
    key: str,
    description: str,
    mode: Literal["handoff", "tool"] = "handoff",
    perm_node: str | None = None,
    handoff_input_type: type[Any] | None = None,
    replace: bool = False,
) -> MountedAgent:
    """Mount a business plugin Agent into the unified plug-and-play router."""
    return agent_router.mount(
        agent,
        key=key,
        description=description,
        mode=mode,
        perm_node=perm_node,
        handoff_input_type=handoff_input_type,
        replace=replace,
    )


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
