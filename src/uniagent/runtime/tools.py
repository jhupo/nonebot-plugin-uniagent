from copy import copy
from typing import Any

from agents import FunctionTool, RunContextWrapper, Tool
from nonebot import logger
from nonebot_plugin_orm import get_session
from sqlalchemy import select

from ..context import TurnContext, check_turn_perm
from ..models import ToolPolicyRecord, utcnow
from ._store import GLOBAL_SCOPE, load_scoped_rows
from .mcp import mcp_registry, resolve_mcps
from .router import agent_router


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


async def set_tool_policy(
    scope_key: str,
    tool_name: str,
    *,
    enabled: bool | None = None,
    require_approval: bool | None = None,
    reset_approval: bool = False,
    perm_node: str | None = None,
    reset_perm: bool = False,
) -> tuple[bool, bool | None, str | None]:
    """Create or update dynamic enablement, approval, and perm_node policy for a tool."""
    clean = tool_name.strip()
    clean_perm = perm_node.strip() if perm_node else None
    async with get_session() as sess:
        row = await sess.scalar(
            select(ToolPolicyRecord).where(
                ToolPolicyRecord.scope_key == scope_key,
                ToolPolicyRecord.tool_name == clean,
            )
        )
        if row is None:
            row = ToolPolicyRecord(
                scope_key=scope_key,
                tool_name=clean,
                enabled=True if enabled is None else enabled,
                require_approval=None if reset_approval else require_approval,
                perm_node=None if reset_perm else clean_perm,
                updated_at=utcnow(),
            )
            sess.add(row)
        else:
            if enabled is not None:
                row.enabled = enabled
            if reset_approval:
                row.require_approval = None
            elif require_approval is not None:
                row.require_approval = require_approval
            if reset_perm:
                row.perm_node = None
            elif clean_perm is not None:
                row.perm_node = clean_perm
            row.updated_at = utcnow()
        result = (row.enabled, row.require_approval, row.perm_node)
        await sess.commit()
    return result


async def apply_tool_policies(tools: list[Any], context: TurnContext) -> list[Any]:
    """Filter tools and apply approval/perm overrides per turn without mutating originals."""
    policies = await effective_tool_policies(context.session_key)
    if not policies:
        return tools
    filtered: list[Any] = []
    for tool in tools:
        name = getattr(tool, "name", None)
        if not isinstance(name, str) or name not in policies:
            filtered.append(tool)
            continue
        enabled, req_ap, perm_node = policies[name]
        if not enabled:
            continue
        if perm_node and not await check_turn_perm(context, perm_node):
            continue
        if req_ap is not None and isinstance(tool, FunctionTool):
            cloned = copy(tool)
            cloned.needs_approval = req_ap
            filtered.append(cloned)
        else:
            filtered.append(tool)
    return filtered


async def list_tools(
    context: TurnContext,
    *,
    agent_key: str | None = None,
    include_disabled: bool = False,
) -> list[Tool]:
    """Return native SDK Tool instances across all (or one) mounted/live agents."""
    if agent_key is not None:
        mounted = agent_router.get(agent_key)
        agents = [mounted.agent] if mounted is not None else []
    else:
        agents = agent_router.all_agents()

    run_ctx = RunContextWrapper(context)
    by_name: dict[str, Tool] = {}

    for ag in agents:
        target = ag
        bound_mcps = await resolve_mcps(agent_router.agent_identifiers(ag), context)
        if bound_mcps and hasattr(ag, "clone"):
            existing_mcps = list(getattr(ag, "mcp_servers", ()))
            extra_mcps = [
                srv
                for srv in mcp_registry.get_active_servers(*bound_mcps)
                if srv not in existing_mcps
            ]
            if extra_mcps:
                target = ag.clone(mcp_servers=[*existing_mcps, *extra_mcps])

        if include_disabled:
            candidates: list[Any] = list(getattr(target, "tools", ()))
            if hasattr(target, "get_mcp_tools") and getattr(target, "mcp_servers", ()):
                try:
                    candidates.extend(await target.get_mcp_tools(run_ctx))
                except Exception as exc:
                    logger.debug(f"[uniagent] skipped MCP tools on '{target.name}': {exc}")
        else:
            try:
                live = await target.get_all_tools(run_ctx)
            except Exception as exc:
                logger.debug(f"[uniagent] fallback get_all_tools on '{target.name}': {exc}")
                live = list(getattr(target, "tools", ()))
            candidates = await apply_tool_policies(list(live), context)

        for tool in candidates:
            name = getattr(tool, "name", None)
            if isinstance(name, str) and name and name not in by_name:
                by_name[name] = tool

    return [by_name[k] for k in sorted(by_name)]
