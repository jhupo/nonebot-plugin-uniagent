from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, Literal, TypeVar

from agents.result import RunResultBase
from agents.stream_events import StreamEvent

TOutput = TypeVar("TOutput")

TurnStatus = Literal["completed", "approval_required", "guardrail_blocked", "busy", "merged"]


@dataclass
class OutputArtifact:
    """File or media artifact produced by tools or sandbox execution."""

    kind: Literal["file", "image", "audio", "video"]
    name: str
    data: bytes | None = None
    path: Path | None = None
    url: str | None = None
    mime_type: str | None = None


@dataclass
class ApprovalSummary:
    """User-facing summary of a pending HITL approval request."""

    approval_id: str
    session_key: str
    item_kind: Literal["tool", "mcp"]
    tool_name: str
    tool_args: dict[str, Any] = field(default_factory=dict)
    requester_id: str = ""


@dataclass
class TurnOutcome(Generic[TOutput]):
    """Typed execution envelope preserving structured output, artifacts, and SDK RunResult."""

    status: TurnStatus
    output: TOutput | None = None
    raw_result: RunResultBase | None = None
    artifacts: list[OutputArtifact] = field(default_factory=list)
    approvals: list[ApprovalSummary] = field(default_factory=list)
    blocked_reason: str | None = None

    @property
    def approval_ids(self) -> list[str]:
        return [a.approval_id for a in self.approvals]

    @property
    def completed(self) -> bool:
        return self.status == "completed"

    def output_as(self, cls: type[TOutput]) -> TOutput:
        """Return validated typed output (mirrors SDK RunResult.final_output_as)."""
        if self.raw_result is not None:
            return self.raw_result.final_output_as(cls, raise_if_incorrect_type=True)
        if isinstance(self.output, cls):
            return self.output
        raise TypeError(f"Expected output of type {cls.__name__}, got {type(self.output).__name__}")


class TurnStream(Generic[TOutput]):
    """Async iterable stream handle exposing raw SDK StreamEvents, cancel(), and final outcome()."""

    def __init__(
        self,
        event_iter: AsyncIterator[StreamEvent],
        outcome_getter: Callable[[], Any],
        canceller: Callable[[], None] | None = None,
    ) -> None:
        self._iter = event_iter
        self._outcome_getter = outcome_getter
        self._canceller = canceller
        self._exhausted = False
        self._final_outcome: TurnOutcome[TOutput] | None = None

    def __aiter__(self) -> AsyncIterator[StreamEvent]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[StreamEvent]:
        try:
            async for ev in self._iter:
                yield ev
        finally:
            self._exhausted = True

    def cancel(self) -> None:
        """Request cancellation of the underlying streaming run."""
        if self._canceller is not None:
            self._canceller()

    async def outcome(self) -> TurnOutcome[TOutput]:
        """Drain any remaining events if needed and return the final TurnOutcome."""
        if not self._exhausted:
            async for _ in self._iterate():
                pass
        if self._final_outcome is None:
            self._final_outcome = await self._outcome_getter()
        return self._final_outcome
