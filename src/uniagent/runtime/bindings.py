from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from nonebot_plugin_orm import get_session
from sqlalchemy import delete, select

from ..context import TurnContext, check_turn_perm
from ..models import ResourceBindingRecord, utcnow
from .policies import GLOBAL_SCOPE
from .skills import SkillSpec, skill_catalog

ResourceKind = Literal["mcp", "skill", "tool"]
ALL_AGENTS = "*"


@dataclass(frozen=True)
class ResolvedBindings:
    """Authorized dynamic resource bindings resolved for a single agent turn."""

    mcp_names: list[str] = field(default_factory=list)
    tool_names: list[str] = field(default_factory=list)
    skills: list[SkillSpec] = field(default_factory=list)


class ToolPool:
    """Optional registry of reusable SDK tools that admins can bind to agents at runtime."""

    def __init__(self) -> None:
        self._tools: dict[str, Any] = {}

    def register(self, tool: Any, *, name: str | None = None, replace: bool = True) -> str:
        resolved = (name or getattr(tool, "name", "") or "").strip()
        if not resolved:
            raise ValueError("Tool name must be non-empty (or pass name=...).")
        if resolved in self._tools and not replace:
            raise ValueError(f"Tool '{resolved}' is already registered in ToolPool.")
        self._tools[resolved] = tool
        return resolved

    def unregister(self, name: str) -> bool:
        return self._tools.pop(name.strip(), None) is not None

    def get(self, name: str) -> Any | None:
        return self._tools.get(name.strip())

    def list_names(self) -> list[str]:
        return sorted(self._tools)


class ResourceBindingService:
    """Unified ORM binding service for MCP servers, skills, and pooled tools per agent/scope."""

    async def set_binding(
        self,
        resource_kind: ResourceKind,
        resource_name: str,
        *,
        target_agent: str = ALL_AGENTS,
        scope_key: str = GLOBAL_SCOPE,
        enabled: bool | None = None,
        perm_node: str | None = None,
        reset_perm: bool = False,
    ) -> tuple[bool, str | None]:
        clean_name = resource_name.strip()
        clean_target = target_agent.strip().lower() or ALL_AGENTS
        clean_perm = perm_node.strip() if perm_node else None
        async with get_session() as sess:
            row = await sess.scalar(
                select(ResourceBindingRecord).where(
                    ResourceBindingRecord.resource_kind == resource_kind,
                    ResourceBindingRecord.resource_name == clean_name,
                    ResourceBindingRecord.target_agent == clean_target,
                    ResourceBindingRecord.scope_key == scope_key,
                )
            )
            if row is None:
                row = ResourceBindingRecord(
                    resource_kind=resource_kind,
                    resource_name=clean_name,
                    target_agent=clean_target,
                    scope_key=scope_key,
                    enabled=True if enabled is None else enabled,
                    perm_node=None if reset_perm else clean_perm,
                    updated_at=utcnow(),
                )
                sess.add(row)
            else:
                if enabled is not None:
                    row.enabled = enabled
                if reset_perm:
                    row.perm_node = None
                elif clean_perm is not None:
                    row.perm_node = clean_perm
                row.updated_at = utcnow()
            result = (row.enabled, row.perm_node)
            await sess.commit()
        return result

    async def remove_binding(
        self,
        resource_kind: ResourceKind,
        resource_name: str,
        *,
        target_agent: str = ALL_AGENTS,
        scope_key: str = GLOBAL_SCOPE,
    ) -> bool:
        clean_name = resource_name.strip()
        clean_target = target_agent.strip().lower() or ALL_AGENTS
        async with get_session() as sess:
            res = await sess.execute(
                delete(ResourceBindingRecord).where(
                    ResourceBindingRecord.resource_kind == resource_kind,
                    ResourceBindingRecord.resource_name == clean_name,
                    ResourceBindingRecord.target_agent == clean_target,
                    ResourceBindingRecord.scope_key == scope_key,
                )
            )
            await sess.commit()
            return bool(res.rowcount)

    async def list_bindings(
        self,
        session_key: str,
        *,
        target_agent: str | None = None,
    ) -> list[tuple[str, str, str, bool, str]]:
        stmt = select(ResourceBindingRecord).where(
            ResourceBindingRecord.scope_key.in_([GLOBAL_SCOPE, session_key])
        )
        if target_agent is not None:
            clean_t = target_agent.strip().lower()
            stmt = stmt.where(ResourceBindingRecord.target_agent.in_([ALL_AGENTS, clean_t]))
        async with get_session() as sess:
            rows = list((await sess.scalars(stmt)).all())

        merged: dict[tuple[str, str, str], tuple[bool, str | None]] = {}
        for scope_order in (GLOBAL_SCOPE, session_key):
            for row in rows:
                if row.scope_key != scope_order:
                    continue
                k = (row.resource_kind, row.resource_name, row.target_agent)
                prev_en, prev_perm = merged.get(k, (True, None))
                _ = prev_en
                merged[k] = (
                    row.enabled,
                    row.perm_node if row.perm_node is not None else prev_perm,
                )

        return [
            (kind, name, target, enabled, perm or "-")
            for (kind, name, target), (enabled, perm) in sorted(merged.items())
        ]

    async def list_skill_statuses(
        self,
        session_key: str,
        *,
        target_agent: str = ALL_AGENTS,
    ) -> list[tuple[str, bool, str, str]]:
        specs = {s.name: s for s in skill_catalog.list_specs()}
        rows = await self._load_rows_for_scopes(
            session_key, kind="skill", targets=[ALL_AGENTS, target_agent.strip().lower()]
        )
        effective = self._overlay_by_name(rows, session_key, [target_agent.strip().lower()])
        names = sorted(set(specs) | set(effective))
        out: list[tuple[str, bool, str, str]] = []
        for name in names:
            enabled, perm = effective.get(name, (True, None))
            desc = specs[name].description if name in specs else "(not on disk)"
            out.append((name, enabled, perm or "-", desc))
        return out

    async def _load_rows_for_scopes(
        self,
        session_key: str,
        *,
        kind: ResourceKind | None = None,
        targets: Sequence[str] | None = None,
    ) -> list[ResourceBindingRecord]:
        stmt = select(ResourceBindingRecord).where(
            ResourceBindingRecord.scope_key.in_([GLOBAL_SCOPE, session_key])
        )
        if kind is not None:
            stmt = stmt.where(ResourceBindingRecord.resource_kind == kind)
        if targets is not None:
            stmt = stmt.where(ResourceBindingRecord.target_agent.in_(list(set(targets))))
        async with get_session() as sess:
            return list((await sess.scalars(stmt)).all())

    @staticmethod
    def _overlay_by_name(
        rows: list[ResourceBindingRecord],
        session_key: str,
        agent_ids: Sequence[str],
    ) -> dict[str, tuple[bool, str | None]]:
        """Overlay order: (*, global) < (*, session) < (agent_id, global) < (agent_id, session)."""
        norm_ids = [aid.strip().lower() for aid in agent_ids if aid.strip()]
        tiers: list[tuple[set[str], str]] = [
            ({ALL_AGENTS}, GLOBAL_SCOPE),
            ({ALL_AGENTS}, session_key),
            (set(norm_ids), GLOBAL_SCOPE),
            (set(norm_ids), session_key),
        ]
        merged: dict[str, tuple[bool, str | None]] = {}
        for target_set, scope in tiers:
            for row in rows:
                if row.target_agent in target_set and row.scope_key == scope:
                    _prev_en, prev_perm = merged.get(row.resource_name, (True, None))
                    merged[row.resource_name] = (
                        row.enabled,
                        row.perm_node if row.perm_node is not None else prev_perm,
                    )
        return merged

    async def resolve_for_turn(
        self,
        agent_ids: Sequence[str],
        context: TurnContext,
    ) -> ResolvedBindings:
        """Resolve all authorized MCP, pooled tool, and skill bindings for this agent turn."""
        norm_ids = [aid.strip().lower() for aid in agent_ids if aid.strip()]
        all_rows = await self._load_rows_for_scopes(context.session_key)

        by_kind: dict[str, list[ResourceBindingRecord]] = {"mcp": [], "tool": [], "skill": []}
        targeted_skills: set[str] = set()
        for row in all_rows:
            if row.resource_kind == "skill" and row.target_agent != ALL_AGENTS:
                targeted_skills.add(row.resource_name)
            if row.target_agent == ALL_AGENTS or row.target_agent in norm_ids:
                by_kind.setdefault(row.resource_kind, []).append(row)

        mcp_eff = self._overlay_by_name(by_kind["mcp"], context.session_key, norm_ids)
        mcp_names: list[str] = []
        for name, (enabled, perm) in sorted(mcp_eff.items()):
            if enabled and await check_turn_perm(context, perm):
                mcp_names.append(name)

        tool_eff = self._overlay_by_name(by_kind["tool"], context.session_key, norm_ids)
        tool_names: list[str] = []
        for name, (enabled, perm) in sorted(tool_eff.items()):
            if enabled and await check_turn_perm(context, perm):
                tool_names.append(name)

        # Skills: discovered skills with NO targeted agent bindings default to enabled for '*';
        # skills explicitly bound to specific agents only attach to those targeted agents.
        skill_eff = self._overlay_by_name(by_kind["skill"], context.session_key, norm_ids)
        skills: list[SkillSpec] = []
        for spec in skill_catalog.list_specs():
            if spec.name in skill_eff:
                enabled, perm = skill_eff[spec.name]
            elif spec.name in targeted_skills:
                continue
            else:
                enabled, perm = True, None
            if enabled and await check_turn_perm(context, perm):
                skills.append(spec)

        return ResolvedBindings(mcp_names=mcp_names, tool_names=tool_names, skills=skills)


tool_pool = ToolPool()
binding_service = ResourceBindingService()


def register_tool(tool: Any, *, name: str | None = None, replace: bool = True) -> str:
    """Register a reusable SDK tool into ToolPool for runtime `/agent bind add tool`."""
    return tool_pool.register(tool, name=name, replace=replace)


def unregister_tool(name: str) -> bool:
    """Remove a tool from ToolPool."""
    return tool_pool.unregister(name)
