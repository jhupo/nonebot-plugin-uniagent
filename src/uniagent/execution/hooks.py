import inspect
import weakref
from collections.abc import Awaitable, Callable
from typing import Any

from agents import AgentBase
from agents.items import HandoffOutputItem, ToolCallItem
from agents.stream_events import (
    AgentUpdatedStreamEvent,
    RawResponsesStreamEvent,
    RunItemStreamEvent,
    StreamEvent,
)
from nonebot import logger

from ..context import TurnContext
from ..i18n import t
from ..types import TurnOutcome
from .hitl import OutputFormatter
from .renderer import StreamRenderer, format_default_output

CompletionCallback = Callable[[TurnOutcome[Any], TurnContext], Awaitable[None] | None]


class CompletionHookRegistry:
    """Weak identity-keyed completion hook registry supporting unhashable dataclass Agents."""

    def __init__(self) -> None:
        self._hooks: dict[int, list[CompletionCallback]] = {}

    def register(self, agent: AgentBase[Any], fn: CompletionCallback) -> None:
        key = id(agent)
        if key not in self._hooks:
            self._hooks[key] = []
            weakref.finalize(agent, self._hooks.pop, key, None)
        self._hooks[key].append(fn)

    async def emit(
        self,
        agent: AgentBase[Any],
        outcome: TurnOutcome[Any],
        context: TurnContext,
    ) -> None:
        for fn in list(self._hooks.get(id(agent), ())):
            try:
                res = fn(outcome, context)
                if inspect.isawaitable(res):
                    await res
            except Exception as exc:
                logger.warning(f"[uniagent] on_completed hook error for '{agent.name}': {exc}")


completion_hooks = CompletionHookRegistry()


def on_completed(
    agent: AgentBase[Any],
) -> Callable[[CompletionCallback], CompletionCallback]:
    """Register a weak-keyed callback invoked when `agent` completes (direct or HITL resumed)."""

    def _decorator(fn: CompletionCallback) -> CompletionCallback:
        completion_hooks.register(agent, fn)
        return fn

    return _decorator


def extract_text_delta(ev: StreamEvent) -> str | None:
    if not isinstance(ev, RawResponsesStreamEvent):
        return None
    data = ev.data
    if getattr(data, "type", None) == "response.output_text.delta":
        delta = getattr(data, "delta", None)
        if isinstance(delta, str) and delta:
            return delta
    return None


def extract_status_text(ev: StreamEvent) -> str | None:
    if isinstance(ev, AgentUpdatedStreamEvent):
        return t("reply.handoff", agent=ev.new_agent.name)
    if isinstance(ev, RunItemStreamEvent):
        item = ev.item
        if isinstance(item, ToolCallItem):
            raw = getattr(item, "raw_item", None)
            name = getattr(raw, "name", None) or getattr(raw, "type", "tool")
            return t("reply.tool_running", tool=str(name))
        if isinstance(item, HandoffOutputItem):
            target = getattr(item, "target_agent", None)
            if target is not None:
                return t("reply.handoff", agent=target.name)
    return None


async def render_terminal_outcome(
    renderer: StreamRenderer,
    outcome: TurnOutcome[Any],
    formatter: OutputFormatter | None,
    send_artifacts: bool,
) -> None:
    if outcome.status == "merged":
        return
    if outcome.status == "busy":
        await renderer.on_error(t("reply.busy"))
        return
    if outcome.status == "guardrail_blocked":
        await renderer.on_error(t("reply.guardrail_blocked", reason=outcome.blocked_reason or ""))
        return
    if outcome.status == "approval_required":
        await renderer.on_approval(outcome.approvals)
        return

    rendered = formatter(outcome.output) if formatter else format_default_output(outcome.output)
    await renderer.on_finish(rendered, outcome)
    if send_artifacts and outcome.artifacts:
        await renderer.on_artifacts(outcome.artifacts)
