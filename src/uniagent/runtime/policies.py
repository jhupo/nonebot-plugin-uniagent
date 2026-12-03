from copy import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agents import AgentBase, FunctionTool
from nonebot_plugin_orm import get_session
from sqlalchemy import delete, select

from ..config import Config, plugin_config
from ..models import ModelOverrideRecord, SkillPolicyRecord, ToolPolicyRecord, utcnow

GLOBAL_SCOPE = "global"


@dataclass(frozen=True)
class SkillSpec:
    """Discovered SKILL.md metadata and instructions body."""

    name: str
    description: str
    path: Path
    body: str


def _parse_skill_md(path: Path) -> SkillSpec:
    text = path.read_text(encoding="utf-8")
    name = path.parent.name
    desc = ""
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            front, body = parts[1], parts[2].strip()
            for raw_line in front.splitlines():
                line = raw_line.strip()
                if ":" not in line or line.startswith("#"):
                    continue
                k, _, v = line.partition(":")
                val = v.strip().strip('"').strip("'")
                if k.strip() == "name" and val:
                    name = val
                elif k.strip() == "description" and val:
                    desc = val
    return SkillSpec(name=name, description=desc, path=path, body=body)


class PolicyManager:
    """Runtime overlay for tool enablement/approval and SKILL.md discovery/enablement."""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._observed_tools: set[str] = set()
        self._skills: dict[str, SkillSpec] = {}
        self._skills_loaded = False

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
    ) -> tuple[bool, bool | None]:
        clean = tool_name.strip()
        self._observed_tools.add(clean)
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
                row.updated_at = utcnow()
            result = (row.enabled, row.require_approval)
            await sess.commit()
        return result

    async def _effective_tool_policies(
        self, session_key: str
    ) -> dict[str, tuple[bool, bool | None]]:
        async with get_session() as sess:
            rows = list(
                (
                    await sess.scalars(
                        select(ToolPolicyRecord).where(
                            ToolPolicyRecord.scope_key.in_([GLOBAL_SCOPE, session_key])
                        )
                    )
                ).all()
            )
        merged: dict[str, tuple[bool, bool | None]] = {}
        for row in rows:
            if row.scope_key == GLOBAL_SCOPE:
                merged[row.tool_name] = (row.enabled, row.require_approval)
        for row in rows:
            if row.scope_key == session_key:
                prev_en, prev_ap = merged.get(row.tool_name, (True, None))
                merged[row.tool_name] = (
                    row.enabled,
                    row.require_approval if row.require_approval is not None else prev_ap,
                )
        return merged

    async def list_tool_statuses(self, session_key: str) -> list[tuple[str, bool, str]]:
        policies = await self._effective_tool_policies(session_key)
        all_names = sorted(self._observed_tools | set(policies.keys()))
        rows: list[tuple[str, bool, str]] = []
        for name in all_names:
            enabled, req_ap = policies.get(name, (True, None))
            ap_label = "default" if req_ap is None else ("on" if req_ap else "off")
            rows.append((name, enabled, ap_label))
        return rows

    async def apply_tool_policies(self, tools: list[Any], session_key: str) -> list[Any]:
        policies = await self._effective_tool_policies(session_key)
        if not policies:
            return tools
        filtered: list[Any] = []
        for tool in tools:
            name = getattr(tool, "name", None)
            if not isinstance(name, str) or name not in policies:
                filtered.append(tool)
                continue
            enabled, req_ap = policies[name]
            if not enabled:
                continue
            if req_ap is not None and isinstance(tool, FunctionTool):
                cloned = copy(tool)
                cloned.needs_approval = req_ap
                filtered.append(cloned)
            else:
                filtered.append(tool)
        return filtered

    # Skills
    def reload_skills(self) -> int:
        found: dict[str, SkillSpec] = {}
        for raw_dir in self._cfg.uniagent_skills_dirs:
            root = Path(raw_dir)
            if not root.is_dir():
                continue
            for md in sorted(root.rglob("SKILL.md")):
                spec = _parse_skill_md(md)
                found[spec.name] = spec
        self._skills = found
        self._skills_loaded = True
        return len(found)

    def _ensure_skills(self) -> None:
        if not self._skills_loaded:
            self.reload_skills()

    async def set_skill_enabled(self, scope_key: str, skill_name: str, enabled: bool) -> None:
        clean = skill_name.strip()
        async with get_session() as sess:
            row = await sess.scalar(
                select(SkillPolicyRecord).where(
                    SkillPolicyRecord.scope_key == scope_key,
                    SkillPolicyRecord.skill_name == clean,
                )
            )
            if row is None:
                sess.add(
                    SkillPolicyRecord(
                        scope_key=scope_key,
                        skill_name=clean,
                        enabled=enabled,
                        updated_at=utcnow(),
                    )
                )
            else:
                row.enabled = enabled
                row.updated_at = utcnow()
            await sess.commit()

    async def _effective_skill_flags(self, session_key: str) -> dict[str, bool]:
        async with get_session() as sess:
            rows = list(
                (
                    await sess.scalars(
                        select(SkillPolicyRecord).where(
                            SkillPolicyRecord.scope_key.in_([GLOBAL_SCOPE, session_key])
                        )
                    )
                ).all()
            )
        flags: dict[str, bool] = {}
        for row in rows:
            if row.scope_key == GLOBAL_SCOPE:
                flags[row.skill_name] = row.enabled
        for row in rows:
            if row.scope_key == session_key:
                flags[row.skill_name] = row.enabled
        return flags

    async def list_skill_statuses(self, session_key: str) -> list[tuple[str, bool, str]]:
        self._ensure_skills()
        flags = await self._effective_skill_flags(session_key)
        all_names = sorted(set(self._skills.keys()) | set(flags.keys()))
        return [
            (
                name,
                flags.get(name, True),
                self._skills[name].description if name in self._skills else "(not on disk)",
            )
            for name in all_names
        ]

    async def active_skills(self, session_key: str) -> list[SkillSpec]:
        self._ensure_skills()
        if not self._skills:
            return []
        flags = await self._effective_skill_flags(session_key)
        return [spec for name, spec in self._skills.items() if flags.get(name, True)]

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
        async with get_session() as sess:
            rows = list(
                (
                    await sess.scalars(
                        select(ModelOverrideRecord).where(
                            ModelOverrideRecord.scope_key.in_([GLOBAL_SCOPE, session_key])
                        )
                    )
                ).all()
            )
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
