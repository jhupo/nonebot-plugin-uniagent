import json
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Literal
from uuid import uuid4

from agents import AgentBase, RunState, ToolApprovalItem
from agents.result import RunResultBase
from nonebot_plugin_orm import get_session
from sqlalchemy import select, update

from ..config import plugin_config
from ..context import TurnContext
from ..exceptions import (
    ApprovalAlreadyResolvedError,
    ApprovalExpiredError,
    ApprovalNotFoundError,
    ApprovalScopeDeniedError,
    ResumableAgentMissingError,
)
from ..models import ApprovalRecord, utcnow
from ..runtime import agent_router
from ..types import ApprovalSummary

OutputFormatter = Callable[[Any], Any]
ResumableFactory = AgentBase[Any] | Callable[[], AgentBase[Any]]


def _parse_args(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except Exception:
        return {"raw": raw}


def _item_kind(item: ToolApprovalItem) -> Literal["tool", "mcp"]:
    raw = getattr(item, "raw_item", None)
    raw_type = getattr(raw, "type", "") if raw is not None else ""
    if "mcp" in str(raw_type).lower():
        return "mcp"
    return "tool"


class ApprovalService:
    """Durable HITL approval service with atomic anti-replay claiming and cross-session guards."""

    def __init__(self) -> None:
        self._memory_cache: dict[str, tuple[AgentBase[Any], OutputFormatter | None]] = {}
        self._resumable_bindings: dict[str, tuple[ResumableFactory, OutputFormatter | None]] = {}

    def bind_resumable(
        self,
        key: str,
        agent: ResumableFactory,
        *,
        formatter: OutputFormatter | None = None,
    ) -> None:
        """Explicitly bind a key to an Agent or factory for cross-restart HITL resumption."""
        clean = key.strip()
        if not clean:
            raise ValueError("resumable key must be non-empty.")
        self._resumable_bindings[clean] = (agent, formatter)

    def _resolve_agent(
        self,
        approval_id: str,
        resumable_key: str,
    ) -> tuple[AgentBase[Any], OutputFormatter | None]:
        if approval_id in self._memory_cache:
            return self._memory_cache[approval_id]
        if resumable_key and resumable_key in self._resumable_bindings:
            target, fmt = self._resumable_bindings[resumable_key]
            agent = target() if callable(target) else target
            return agent, fmt
        if resumable_key.startswith("mounted:"):
            resolved = agent_router.resolve_resumable(resumable_key)
            if resolved is not None:
                return resolved, None
        raise ResumableAgentMissingError(approval_id, resumable_key or "<unbound>")

    async def create_approvals(
        self,
        agent: AgentBase[Any],
        result: RunResultBase,
        context: TurnContext,
        *,
        resumable_key: str = "",
        formatter: OutputFormatter | None = None,
    ) -> list[ApprovalSummary]:
        interruptions = list(getattr(result, "interruptions", None) or [])
        if not interruptions:
            return []

        state_json = result.to_state().to_string(context_serializer=lambda _: {})
        now = utcnow()
        expires_at = now + timedelta(seconds=plugin_config.uniagent_approval_ttl)
        requester = context.perm.user_id if context.perm and context.perm.user_id else ""

        approval_id = f"ap_{uuid4().hex[:8]}"
        if len(interruptions) == 1:
            first_item = interruptions[0]
            kind: Literal["tool", "mcp"] = _item_kind(first_item)
            tool_name = str(first_item.name or "unknown_tool")
            tool_args = _parse_args(first_item.arguments)
        else:
            # Expose every pending tool/MCP call in a batched interruption so nothing is
            # approved silently when the user approves this ticket.
            kind = "mcp" if any(_item_kind(it) == "mcp" for it in interruptions) else "tool"
            names = [str(it.name or "unknown_tool") for it in interruptions]
            tool_name = ", ".join(names)
            tool_args = {
                "calls": [
                    {
                        "kind": _item_kind(it),
                        "tool": str(it.name or "unknown_tool"),
                        "args": _parse_args(it.arguments),
                    }
                    for it in interruptions
                ]
            }

        summaries: list[ApprovalSummary] = []

        async with get_session() as sess:
            sess.add(
                ApprovalRecord(
                    approval_id=approval_id,
                    session_key=context.session_key,
                    agent_name=agent.name,
                    resumable_key=resumable_key,
                    requester_id=requester,
                    item_kind=kind,
                    tool_name=tool_name,
                    tool_args=tool_args,
                    run_state_json=state_json,
                    status="pending",
                    decided_by="",
                    expires_at=expires_at,
                    created_at=now,
                )
            )
            await sess.commit()

        self._memory_cache[approval_id] = (agent, formatter)
        summaries.append(
            ApprovalSummary(
                approval_id=approval_id,
                session_key=context.session_key,
                item_kind=kind,
                tool_name=tool_name,
                tool_args=tool_args,
                requester_id=requester,
            )
        )
        return summaries

    async def list_pending(self, session_key: str | None = None) -> list[ApprovalSummary]:
        now = utcnow()
        stmt = select(ApprovalRecord).where(ApprovalRecord.status == "pending")
        if session_key is not None:
            stmt = stmt.where(ApprovalRecord.session_key == session_key)
        stmt = stmt.order_by(ApprovalRecord.created_at.asc())
        async with get_session() as sess:
            rows = list((await sess.scalars(stmt)).all())

        out: list[ApprovalSummary] = []
        for row in rows:
            exp = row.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=now.tzinfo)
            if exp <= now:
                continue
            out.append(
                ApprovalSummary(
                    approval_id=row.approval_id,
                    session_key=row.session_key,
                    item_kind="mcp" if row.item_kind == "mcp" else "tool",
                    tool_name=row.tool_name,
                    tool_args=dict(row.tool_args or {}),
                    requester_id=row.requester_id,
                )
            )
        return out

    async def claim_and_restore(
        self,
        approval_id: str,
        *,
        decision: Literal["approve", "reject"],
        context: TurnContext,
        reason: str = "",
        allow_cross_session: bool = False,
    ) -> tuple[AgentBase[Any], RunState[Any, Any], OutputFormatter | None, ApprovalSummary]:
        """Atomically claim a pending approval and restore RunState with fresh TurnContext."""
        now = utcnow()
        decided_by = context.perm.user_id if context.perm and context.perm.user_id else ""
        target_status = "approved" if decision == "approve" else "rejected"

        async with get_session() as sess:
            row = await sess.scalar(
                select(ApprovalRecord).where(ApprovalRecord.approval_id == approval_id)
            )
            if row is None:
                raise ApprovalNotFoundError(approval_id)
            if row.status != "pending":
                raise ApprovalAlreadyResolvedError(approval_id, row.status)
            exp = row.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=now.tzinfo)
            if exp <= now:
                await sess.execute(
                    update(ApprovalRecord)
                    .where(
                        ApprovalRecord.approval_id == approval_id,
                        ApprovalRecord.status == "pending",
                    )
                    .values(status="expired")
                )
                await sess.commit()
                raise ApprovalExpiredError(approval_id)
            if not allow_cross_session and row.session_key != context.session_key:
                raise ApprovalScopeDeniedError(approval_id)

            state_json = row.run_state_json
            resumable_key = row.resumable_key
            summary = ApprovalSummary(
                approval_id=row.approval_id,
                session_key=row.session_key,
                item_kind="mcp" if row.item_kind == "mcp" else "tool",
                tool_name=row.tool_name,
                tool_args=dict(row.tool_args or {}),
                requester_id=row.requester_id,
            )

            # Atomic anti-replay claim so two concurrent clicks cannot run a tool twice.
            res = await sess.execute(
                update(ApprovalRecord)
                .where(
                    ApprovalRecord.approval_id == approval_id,
                    ApprovalRecord.status == "pending",
                )
                .values(status=target_status, decided_by=decided_by)
            )
            await sess.commit()
            if not res.rowcount:
                raise ApprovalAlreadyResolvedError(approval_id, target_status)

        agent, formatter = self._resolve_agent(approval_id, resumable_key)
        self._memory_cache.pop(approval_id, None)

        state = await RunState.from_string(
            agent,  # type: ignore[arg-type]
            state_json,
            context_override=context,
        )
        for item in state.get_interruptions():
            if decision == "approve":
                state.approve(item)
            else:
                state.reject(item, rejection_message=reason or None)

        return agent, state, formatter, summary


approval_service = ApprovalService()


def bind_resumable(
    key: str,
    agent: ResumableFactory,
    *,
    formatter: OutputFormatter | None = None,
) -> None:
    """Bind an Agent or factory to `key` for cross-restart HITL approval resumption."""
    approval_service.bind_resumable(key, agent, formatter=formatter)
