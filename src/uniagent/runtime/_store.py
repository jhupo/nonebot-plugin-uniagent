from collections.abc import Sequence
from typing import Any, Literal

from nonebot_plugin_orm import get_session
from sqlalchemy import delete, select

from ..models import ResourceBindingRecord, ToolPolicyRecord, utcnow

GLOBAL_SCOPE = "global"
ALL_AGENTS = "*"
ResourceKind = Literal["mcp", "skill"]


async def load_scoped_rows(model_cls: Any, session_key: str) -> list[Any]:
    """Load ORM rows matching GLOBAL_SCOPE or `session_key`."""
    async with get_session() as sess:
        return list(
            (
                await sess.scalars(
                    select(model_cls).where(model_cls.scope_key.in_([GLOBAL_SCOPE, session_key]))
                )
            ).all()
        )


async def effective_tool_policies(
    session_key: str,
) -> dict[str, tuple[bool, bool | None, str | None]]:
    """Resolve global + session-scoped ToolPolicyRecord overlays."""
    rows = await load_scoped_rows(ToolPolicyRecord, session_key)
    merged: dict[str, tuple[bool, bool | None, str | None]] = {}
    for row in rows:
        if row.scope_key == GLOBAL_SCOPE:
            merged[row.tool_name] = (row.enabled, row.require_approval, row.perm_node)
    for row in rows:
        if row.scope_key == session_key:
            _, prev_ap, prev_perm = merged.get(row.tool_name, (True, None, None))
            merged[row.tool_name] = (
                row.enabled,
                row.require_approval if row.require_approval is not None else prev_ap,
                row.perm_node if row.perm_node is not None else prev_perm,
            )
    return merged


async def load_binding_rows(
    session_key: str,
    *,
    kind: ResourceKind | None = None,
    targets: Sequence[str] | None = None,
) -> list[ResourceBindingRecord]:
    """Load ResourceBindingRecord rows for global + `session_key`."""
    stmt = select(ResourceBindingRecord).where(
        ResourceBindingRecord.scope_key.in_([GLOBAL_SCOPE, session_key])
    )
    if kind is not None:
        stmt = stmt.where(ResourceBindingRecord.resource_kind == kind)
    if targets is not None:
        stmt = stmt.where(ResourceBindingRecord.target_agent.in_(list(set(targets))))
    async with get_session() as sess:
        return list((await sess.scalars(stmt)).all())


def overlay_bindings(
    rows: Sequence[ResourceBindingRecord],
    session_key: str,
    agent_ids: Sequence[str],
) -> dict[str, tuple[bool, str | None]]:
    """4-tier overlay: (*, global) < (*, session) < (agent_id, global) < (agent_id, session)."""
    norm_ids = {aid.strip().lower() for aid in agent_ids if aid.strip()}
    tiers: tuple[tuple[set[str], str], ...] = (
        ({ALL_AGENTS}, GLOBAL_SCOPE),
        ({ALL_AGENTS}, session_key),
        (norm_ids, GLOBAL_SCOPE),
        (norm_ids, session_key),
    )
    merged: dict[str, tuple[bool, str | None]] = {}
    for target_set, scope in tiers:
        for row in rows:
            if row.target_agent in target_set and row.scope_key == scope:
                _, prev_perm = merged.get(row.resource_name, (True, None))
                merged[row.resource_name] = (
                    row.enabled,
                    row.perm_node if row.perm_node is not None else prev_perm,
                )
    return merged


async def set_binding(
    resource_kind: ResourceKind,
    resource_name: str,
    *,
    target_agent: str = ALL_AGENTS,
    scope_key: str = GLOBAL_SCOPE,
    enabled: bool | None = None,
    perm_node: str | None = None,
    reset_perm: bool = False,
) -> tuple[bool, str | None]:
    """Create or update an MCP/skill resource binding."""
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
    resource_kind: ResourceKind,
    resource_name: str,
    *,
    target_agent: str = ALL_AGENTS,
    scope_key: str = GLOBAL_SCOPE,
) -> bool:
    """Delete an MCP/skill resource binding."""
    async with get_session() as sess:
        res = await sess.execute(
            delete(ResourceBindingRecord).where(
                ResourceBindingRecord.resource_kind == resource_kind,
                ResourceBindingRecord.resource_name == resource_name.strip(),
                ResourceBindingRecord.target_agent == (target_agent.strip().lower() or ALL_AGENTS),
                ResourceBindingRecord.scope_key == scope_key,
            )
        )
        await sess.commit()
        return bool(res.rowcount)


async def list_bindings(
    session_key: str,
    *,
    target_agent: str | None = None,
) -> list[tuple[str, str, str, bool, str]]:
    """List effective MCP/skill bindings for `session_key` (optionally filtered by agent)."""
    targets = None if target_agent is None else [ALL_AGENTS, target_agent.strip().lower()]
    rows = await load_binding_rows(session_key, targets=targets)
    merged: dict[tuple[str, str, str], tuple[bool, str | None]] = {}
    for scope_order in (GLOBAL_SCOPE, session_key):
        for row in rows:
            if row.scope_key != scope_order:
                continue
            k = (row.resource_kind, row.resource_name, row.target_agent)
            _, prev_perm = merged.get(k, (True, None))
            merged[k] = (
                row.enabled,
                row.perm_node if row.perm_node is not None else prev_perm,
            )
    return [
        (kind, name, target, enabled, perm or "-")
        for (kind, name, target), (enabled, perm) in sorted(merged.items())
    ]
