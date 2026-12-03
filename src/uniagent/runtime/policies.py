from copy import copy
from typing import Any

from agents import AgentBase, FunctionTool
from nonebot_plugin_orm import get_session
from sqlalchemy import delete, select

from ..config import Config, plugin_config
from ..context import TurnContext, check_turn_perm
from ..models import ModelOverrideRecord, ToolPolicyRecord, utcnow

GLOBAL_SCOPE = "global"


async def load_scoped_rows(model_cls: Any, session_key: str) -> list[Any]:
    """Load ORM policy rows matching GLOBAL_SCOPE or `session_key`."""
    async with get_session() as sess:
        return list(
            (
                await sess.scalars(
                    select(model_cls).where(model_cls.scope_key.in_([GLOBAL_SCOPE, session_key]))
                )
            ).all()
        )


class PolicyManager:
    """Runtime overlay for tool enablement/approval/perm_node and model overrides."""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._observed_tools: set[str] = set()

    # Tools
    def observe_agent_tools(self, agent: AgentBase[Any]) -> None:
        for tool in getattr(agent, "tools", ()):
            name = getattr(tool, "name", None)
            if isinstance(name, str) and name:
                self._observed_tools.add(name)

    async def set_tool_policy(
        self,
        scope_key: str,
        tool_name: str,
        *,
        enabled: bool | None = None,
        require_approval: bool | None = None,
        reset_approval: bool = False,
        perm_node: str | None = None,
        reset_perm: bool = False,
    ) -> tuple[bool, bool | None, str | None]:
        clean = tool_name.strip()
        self._observed_tools.add(clean)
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

    async def _effective_tool_policies(
        self, session_key: str
    ) -> dict[str, tuple[bool, bool | None, str | None]]:
        rows = await load_scoped_rows(ToolPolicyRecord, session_key)
        merged: dict[str, tuple[bool, bool | None, str | None]] = {}
        for row in rows:
            if row.scope_key == GLOBAL_SCOPE:
                merged[row.tool_name] = (row.enabled, row.require_approval, row.perm_node)
        for row in rows:
            if row.scope_key == session_key:
                _prev_en, prev_ap, prev_perm = merged.get(row.tool_name, (True, None, None))
                merged[row.tool_name] = (
                    row.enabled,
                    row.require_approval if row.require_approval is not None else prev_ap,
                    row.perm_node if row.perm_node is not None else prev_perm,
                )
        return merged

    async def list_tool_statuses(self, session_key: str) -> list[tuple[str, bool, str, str]]:
        policies = await self._effective_tool_policies(session_key)
        all_names = sorted(self._observed_tools | set(policies.keys()))
        rows: list[tuple[str, bool, str, str]] = []
        for name in all_names:
            enabled, req_ap, perm_node = policies.get(name, (True, None, None))
            ap_label = "default" if req_ap is None else ("on" if req_ap else "off")
            rows.append((name, enabled, ap_label, perm_node or "-"))
        return rows

    async def apply_tool_policies(
        self,
        tools: list[Any],
        context: TurnContext,
    ) -> list[Any]:
        policies = await self._effective_tool_policies(context.session_key)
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

    # Model overrides
    async def set_model_override(self, scope_key: str, model_name: str) -> str:
        clean = model_name.strip()
        async with get_session() as sess:
            row = await sess.scalar(
                select(ModelOverrideRecord).where(ModelOverrideRecord.scope_key == scope_key)
            )
            if row is None:
                sess.add(
                    ModelOverrideRecord(
                        scope_key=scope_key,
                        model_name=clean,
                        updated_at=utcnow(),
                    )
                )
            else:
                row.model_name = clean
                row.updated_at = utcnow()
            await sess.commit()
        return clean

    async def clear_model_override(self, scope_key: str) -> bool:
        async with get_session() as sess:
            res = await sess.execute(
                delete(ModelOverrideRecord).where(ModelOverrideRecord.scope_key == scope_key)
            )
            await sess.commit()
            return bool(res.rowcount)

    async def resolve_model(self, session_key: str) -> tuple[str | None, str]:
        """Resolve effective model name and source ('session'|'global'|'config'|'default')."""
        rows = await load_scoped_rows(ModelOverrideRecord, session_key)
        by_scope = {row.scope_key: row.model_name for row in rows}
        if session_key in by_scope:
            return by_scope[session_key], "session"
        if GLOBAL_SCOPE in by_scope:
            return by_scope[GLOBAL_SCOPE], "global"
        if self._cfg.uniagent_model:
            return self._cfg.uniagent_model, "config"
        return None, "default"

    async def list_model_overrides(self) -> list[tuple[str, str]]:
        async with get_session() as sess:
            rows = list(
                (
                    await sess.scalars(
                        select(ModelOverrideRecord).order_by(ModelOverrideRecord.scope_key)
                    )
                ).all()
            )
        return [(r.scope_key, r.model_name) for r in rows]


policy_manager = PolicyManager(plugin_config)
