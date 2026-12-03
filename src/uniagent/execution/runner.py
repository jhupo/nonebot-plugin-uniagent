import inspect
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any, Literal, overload

from agents import (
    AgentBase,
    InputGuardrailTripwireTriggered,
    OutputGuardrailTripwireTriggered,
    Runner,
    ToolInputGuardrailTripwireTriggered,
    ToolOutputGuardrailTripwireTriggered,
)
from agents.items import HandoffOutputItem, ToolCallItem
from agents.result import RunResultBase
from agents.stream_events import (
    AgentUpdatedStreamEvent,
    RawResponsesStreamEvent,
    RunItemStreamEvent,
    StreamEvent,
)
from nonebot import logger

from ..config import plugin_config
from ..context import TurnContext
from ..i18n import t
from ..runtime import (
    mcp_registry,
    policy_manager,
    provider_registry,
    sandbox_store,
    session_manager,
)
from ..types import OutputArtifact, TOutput, TurnOutcome, TurnStream
from .concurrency import concurrency_controller
from .hitl import OutputFormatter, approval_service
from .media import extract_artifacts
from .renderer import StreamRenderer, format_default_output, renderer_registry

CompletionCallback = Callable[[TurnOutcome[Any], TurnContext], Awaitable[None] | None]

_GUARDRAIL_ERRORS = (
    InputGuardrailTripwireTriggered,
    OutputGuardrailTripwireTriggered,
    ToolInputGuardrailTripwireTriggered,
    ToolOutputGuardrailTripwireTriggered,
)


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


async def _prepare_agent(
    agent: AgentBase[Any],
    *,
    session_key: str,
    output_type: type[Any] | None = None,
    mcp_server_names: Sequence[str] | None = None,
) -> AgentBase[Any]:
    policy_manager.observe_agent_tools(agent)
    clone_kwargs: dict[str, Any] = {}
    if output_type is not None:
        clone_kwargs["output_type"] = output_type

    orig_tools = list(getattr(agent, "tools", ()))
    if orig_tools:
        new_tools = await policy_manager.apply_tool_policies(orig_tools, session_key)
        if len(new_tools) != len(orig_tools) or any(
            a is not b for a, b in zip(new_tools, orig_tools, strict=False)
        ):
            clone_kwargs["tools"] = new_tools

    skills = await policy_manager.active_skills(session_key)
    if skills:
        base_inst = getattr(agent, "instructions", None)
        if base_inst is None or isinstance(base_inst, str):
            skill_blocks = "\n\n".join(f"### Skill: {s.name}\n{s.body}" for s in skills)
            prefix = f"{base_inst.rstrip()}\n\n" if base_inst else ""
            clone_kwargs["instructions"] = f"{prefix}## Active Skills\n\n{skill_blocks}"

    if mcp_server_names:
        existing = list(getattr(agent, "mcp_servers", ()))
        extra = mcp_registry.get_active_servers(*mcp_server_names)
        merged = list(existing)
        for srv in extra:
            if srv not in merged:
                merged.append(srv)
        clone_kwargs["mcp_servers"] = merged

    if clone_kwargs and hasattr(agent, "clone"):
        return agent.clone(**clone_kwargs)
    return agent


def _is_structured_agent(agent: AgentBase[Any]) -> bool:
    ot = getattr(agent, "output_type", None)
    return ot is not None and ot is not str


def _extract_text_delta(ev: StreamEvent) -> str | None:
    if not isinstance(ev, RawResponsesStreamEvent):
        return None
    data = ev.data
    if getattr(data, "type", None) == "response.output_text.delta":
        delta = getattr(data, "delta", None)
        if isinstance(delta, str) and delta:
            return delta
    return None


def _extract_status_text(ev: StreamEvent) -> str | None:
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


async def _finalize_result(
    starting_agent: AgentBase[Any],
    prepared_agent: AgentBase[Any],
    result: RunResultBase,
    context: TurnContext,
    *,
    resumable_key: str = "",
    formatter: OutputFormatter | None = None,
) -> TurnOutcome[Any]:
    if getattr(result, "interruptions", None):
        approvals = await approval_service.create_approvals(
            prepared_agent,
            result,
            context,
            resumable_key=resumable_key,
            formatter=formatter,
        )
        return TurnOutcome(
            status="approval_required",
            raw_result=result,
            approval_ids=[a.approval_id for a in approvals],
            approvals=approvals,
        )

    await sandbox_store.capture_result(context.session_key, starting_agent.name, result)
    artifacts: list[OutputArtifact] = extract_artifacts(result)
    outcome = TurnOutcome(
        status="completed",
        output=result.final_output,
        raw_result=result,
        artifacts=artifacts,
    )
    await completion_hooks.emit(starting_agent, outcome, context)
    return outcome


async def _assemble_run_kwargs(
    agent: AgentBase[Any],
    context: TurnContext,
    extra: dict[str, Any],
) -> dict[str, Any]:
    kwargs = dict(extra)
    use_session = kwargs.pop("use_session", True)
    if "session" not in kwargs and use_session:
        kwargs["session"] = await session_manager.get_session(context.session_key)
    if "max_turns" not in kwargs:
        kwargs["max_turns"] = plugin_config.uniagent_max_turns

    sandbox_cfg = await sandbox_store.make_run_config(context.session_key)
    resolved_model, _ = await policy_manager.resolve_model(context.session_key)
    overrides = kwargs.pop("run_config", None)
    kwargs["run_config"] = provider_registry.make_run_config(
        context=context,
        workflow_name=agent.name,
        model=resolved_model,
        sandbox=sandbox_cfg,
        overrides=overrides,
    )
    return kwargs


@overload
async def run(
    agent: AgentBase[Any],
    input_data: Any,
    *,
    output_type: type[TOutput],
    context: TurnContext | None = None,
    session_key: str | None = None,
    mcp_servers: Sequence[str] | None = None,
    resumable_key: str = "",
    **run_kwargs: Any,
) -> TurnOutcome[TOutput]: ...


@overload
async def run(
    agent: AgentBase[Any],
    input_data: Any,
    *,
    output_type: None = None,
    context: TurnContext | None = None,
    session_key: str | None = None,
    mcp_servers: Sequence[str] | None = None,
    resumable_key: str = "",
    **run_kwargs: Any,
) -> TurnOutcome[Any]: ...


async def run(
    agent: AgentBase[Any],
    input_data: Any,
    *,
    output_type: type[Any] | None = None,
    context: TurnContext | None = None,
    session_key: str | None = None,
    mcp_servers: Sequence[str] | None = None,
    resumable_key: str = "",
    **run_kwargs: Any,
) -> TurnOutcome[Any]:
    """Execute a native SDK Agent/SandboxAgent and return TurnOutcome without sending replies."""
    ctx = context or TurnContext(session_key=session_key or f"ephemeral:{agent.name}")
    prepared = await _prepare_agent(
        agent,
        session_key=ctx.session_key,
        output_type=output_type,
        mcp_server_names=mcp_servers,
    )

    async with concurrency_controller.acquire(
        ctx.session_key, mode=plugin_config.uniagent_concurrency
    ) as acquired:
        if not acquired:
            return TurnOutcome(status="busy")
        kwargs = await _assemble_run_kwargs(prepared, ctx, run_kwargs)
        try:
            result = await Runner.run(prepared, input_data, context=ctx, **kwargs)  # type: ignore[arg-type]
        except _GUARDRAIL_ERRORS as exc:
            return TurnOutcome(status="guardrail_blocked", blocked_reason=str(exc))
        return await _finalize_result(
            agent,
            prepared,
            result,
            ctx,
            resumable_key=resumable_key,
        )


def stream(
    agent: AgentBase[Any],
    input_data: Any,
    *,
    output_type: type[Any] | None = None,
    context: TurnContext | None = None,
    session_key: str | None = None,
    mcp_servers: Sequence[str] | None = None,
    resumable_key: str = "",
    formatter: OutputFormatter | None = None,
    **run_kwargs: Any,
) -> TurnStream[Any]:
    """Return a TurnStream exposing raw SDK StreamEvents, cancel(), and final outcome()."""
    ctx = context or TurnContext(session_key=session_key or f"ephemeral:{agent.name}")
    holder: dict[str, Any] = {"outcome": None, "stream_result": None}

    async def _gen() -> AsyncIterator[StreamEvent]:
        prepared = await _prepare_agent(
            agent,
            session_key=ctx.session_key,
            output_type=output_type,
            mcp_server_names=mcp_servers,
        )
        async with concurrency_controller.acquire(
            ctx.session_key, mode=plugin_config.uniagent_concurrency
        ) as acquired:
            if not acquired:
                holder["outcome"] = TurnOutcome(status="busy")
                return
            kwargs = await _assemble_run_kwargs(prepared, ctx, run_kwargs)
            try:
                stream_res = Runner.run_streamed(prepared, input_data, context=ctx, **kwargs)  # type: ignore[arg-type]
                holder["stream_result"] = stream_res
                async for ev in stream_res.stream_events():
                    yield ev
                holder["outcome"] = await _finalize_result(
                    agent,
                    prepared,
                    stream_res,
                    ctx,
                    resumable_key=resumable_key,
                    formatter=formatter,
                )
            except _GUARDRAIL_ERRORS as exc:
                holder["outcome"] = TurnOutcome(
                    status="guardrail_blocked",
                    blocked_reason=str(exc),
                )

    async def _get_outcome() -> TurnOutcome[Any]:
        return holder["outcome"] or TurnOutcome(status="completed")

    def _cancel() -> None:
        sr = holder.get("stream_result")
        if sr is not None and hasattr(sr, "cancel"):
            sr.cancel()

    return TurnStream(_gen(), _get_outcome, _cancel)


_start_stream = stream


async def reply(
    agent: AgentBase[Any],
    input_data: Any,
    *,
    context: TurnContext,
    formatter: OutputFormatter | None = None,
    renderer: StreamRenderer | None = None,
    stream: bool | None = None,
    send_artifacts: bool = True,
    output_type: type[Any] | None = None,
    mcp_servers: Sequence[str] | None = None,
    resumable_key: str = "",
    **run_kwargs: Any,
) -> TurnOutcome[Any]:
    """Execute an Agent/SandboxAgent, render output + artifacts, and return TurnOutcome."""
    active_renderer = renderer or renderer_registry.resolve(context)
    use_stream = plugin_config.uniagent_stream if stream is None else stream
    is_structured = (
        output_type is not None and output_type is not str
    ) or _is_structured_agent(agent)

    if not use_stream:
        outcome = await run(
            agent,
            input_data,
            output_type=output_type,
            context=context,
            mcp_servers=mcp_servers,
            resumable_key=resumable_key,
            **run_kwargs,
        )
        await _render_terminal(active_renderer, outcome, formatter, send_artifacts)
        return outcome

    await active_renderer.on_start(context)
    ts = _start_stream(
        agent,
        input_data,
        output_type=output_type,
        context=context,
        mcp_servers=mcp_servers,
        resumable_key=resumable_key,
        formatter=formatter,
        **run_kwargs,
    )
    accumulated = ""
    async for ev in ts:
        if not is_structured:
            delta = _extract_text_delta(ev)
            if delta:
                accumulated += delta
                await active_renderer.on_delta(delta, accumulated)
                continue
        status_text = _extract_status_text(ev)
        if status_text:
            await active_renderer.on_status(status_text)

    outcome = await ts.outcome()
    await _render_terminal(active_renderer, outcome, formatter, send_artifacts)
    return outcome


async def _render_terminal(
    renderer: StreamRenderer,
    outcome: TurnOutcome[Any],
    formatter: OutputFormatter | None,
    send_artifacts: bool,
) -> None:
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


async def resume_approval(
    approval_id: str,
    *,
    decision: Literal["approve", "reject"],
    context: TurnContext,
    reason: str = "",
    allow_cross_session: bool = False,
    render: bool = True,
    **run_kwargs: Any,
) -> TurnOutcome[Any]:
    """Claim a pending HITL approval, restore RunState with fresh TurnContext, and resume."""
    agent, state, formatter, _summary = await approval_service.claim_and_restore(
        approval_id,
        decision=decision,
        context=context,
        reason=reason,
        allow_cross_session=allow_cross_session,
    )
    if render and context.bot is not None and context.event is not None:
        return await reply(
            agent,
            state,
            context=context,
            formatter=formatter,
            **run_kwargs,
        )
    return await run(agent, state, context=context, **run_kwargs)


async def approve(
    approval_id: str,
    *,
    context: TurnContext,
    allow_cross_session: bool = False,
    render: bool = True,
    **run_kwargs: Any,
) -> TurnOutcome[Any]:
    """Approve a pending HITL request and resume execution."""
    return await resume_approval(
        approval_id,
        decision="approve",
        context=context,
        allow_cross_session=allow_cross_session,
        render=render,
        **run_kwargs,
    )


async def reject(
    approval_id: str,
    *,
    context: TurnContext,
    reason: str = "",
    allow_cross_session: bool = False,
    render: bool = True,
    **run_kwargs: Any,
) -> TurnOutcome[Any]:
    """Reject a pending HITL request and resume execution."""
    return await resume_approval(
        approval_id,
        decision="reject",
        context=context,
        reason=reason,
        allow_cross_session=allow_cross_session,
        render=render,
        **run_kwargs,
    )
