from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any, Literal, overload

from agents import (
    AgentBase,
    InputGuardrailTripwireTriggered,
    OutputGuardrailTripwireTriggered,
    Runner,
    RunState,
    ToolInputGuardrailTripwireTriggered,
    ToolOutputGuardrailTripwireTriggered,
)
from agents.stream_events import StreamEvent
from nonebot import logger

from ..config import plugin_config
from ..context import TurnContext
from ..i18n import t
from ..types import TOutput, TurnOutcome, TurnStream
from .concurrency import concurrency_controller
from .hitl import OutputFormatter, approval_service
from .hooks import extract_status_text, extract_text_delta, render_terminal_outcome
from .prepare import assemble_run_kwargs, finalize_result, prepare_agent
from .renderer import StreamRenderer, renderer_registry

_GUARDRAIL_ERRORS = (
    InputGuardrailTripwireTriggered,
    OutputGuardrailTripwireTriggered,
    ToolInputGuardrailTripwireTriggered,
    ToolOutputGuardrailTripwireTriggered,
)


def _is_structured_agent(agent: AgentBase[Any]) -> bool:
    ot = getattr(agent, "output_type", None)
    return ot is not None and ot is not str


async def _execute_single_run(
    agent: AgentBase[Any],
    input_data: Any,
    ctx: TurnContext,
    *,
    output_type: type[Any] | None = None,
    mcp_servers: Sequence[str] | None = None,
    extra_tools: Sequence[Any] | None = None,
    resumable_key: str = "",
    inject_mcps: bool = True,
    run_kwargs: dict[str, Any],
) -> TurnOutcome[Any]:
    is_resumed = isinstance(input_data, RunState)
    prepared = await prepare_agent(
        agent,
        context=ctx,
        output_type=output_type,
        mcp_server_names=mcp_servers,
        extra_tools=extra_tools,
        is_resumed=is_resumed,
        inject_mcps=inject_mcps,
    )
    kwargs = await assemble_run_kwargs(prepared, ctx, run_kwargs, is_resumed=is_resumed)
    try:
        result = await Runner.run(prepared, input_data, context=ctx, **kwargs)  # type: ignore[arg-type]
    except _GUARDRAIL_ERRORS as exc:
        return TurnOutcome(status="guardrail_blocked", blocked_reason=str(exc))
    return await finalize_result(agent, prepared, result, ctx, resumable_key=resumable_key)


async def _run_with_coalesce(
    agent: AgentBase[Any],
    input_data: Any,
    ctx: TurnContext,
    batch_executor: Callable[
        [AgentBase[Any], Any, TurnContext, tuple[Any, ...]],
        Awaitable[TurnOutcome[Any]],
    ],
    *,
    extra_tools: Sequence[Any] | None = None,
    on_batch_error: Callable[[TurnContext, Exception], Awaitable[None]] | None = None,
) -> TurnOutcome[Any]:
    """Shared concurrency, debounce, and leader-drain loop for run() and reply()."""
    is_resumed = isinstance(input_data, RunState)
    mode = plugin_config.uniagent_concurrency
    cur_tools = tuple(extra_tools or ())

    if mode == "coalesce" and not is_resumed and plugin_config.uniagent_debounce_ms > 0:
        should_run, agent, input_data, ctx, cur_tools = (
            await concurrency_controller.debounce_or_merge(
                ctx.session_key, agent, input_data, ctx, extra_tools=cur_tools
            )
        )
        if not should_run:
            return TurnOutcome(status="merged")

    async with concurrency_controller.acquire(ctx.session_key, mode=mode) as acquired:
        if not acquired:
            if mode == "coalesce" and not is_resumed:
                buffered = concurrency_controller.enqueue_pending(
                    ctx.session_key, agent, input_data, ctx, extra_tools=cur_tools
                )
                return TurnOutcome(status="merged" if buffered else "busy")
            return TurnOutcome(status="busy")

        cur_agent, cur_input, cur_ctx = agent, input_data, ctx
        last_outcome: TurnOutcome[Any] | None = None
        first_error: Exception | None = None

        while True:
            try:
                last_outcome = await batch_executor(cur_agent, cur_input, cur_ctx, cur_tools)
            except Exception as exc:
                logger.warning(f"[uniagent] batch error for '{cur_ctx.session_key}': {exc}")
                if on_batch_error is not None:
                    await on_batch_error(cur_ctx, exc)
                if not concurrency_controller.has_pending(ctx.session_key):
                    raise
                first_error = first_error or exc

            nxt = concurrency_controller.drain_next_batch(ctx.session_key)
            if nxt is None:
                break
            cur_agent, cur_input, cur_ctx, cur_tools = nxt

        if last_outcome is None and first_error is not None:
            raise first_error
        return last_outcome or TurnOutcome(status="completed")


@overload
async def run(
    agent: AgentBase[Any],
    input_data: Any,
    *,
    output_type: type[TOutput],
    context: TurnContext | None = None,
    session_key: str | None = None,
    mcp_servers: Sequence[str] | None = None,
    extra_tools: Sequence[Any] | None = None,
    resumable_key: str = "",
    bypass_concurrency: bool = False,
    inject_mcps: bool = True,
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
    extra_tools: Sequence[Any] | None = None,
    resumable_key: str = "",
    bypass_concurrency: bool = False,
    inject_mcps: bool = True,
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
    extra_tools: Sequence[Any] | None = None,
    resumable_key: str = "",
    bypass_concurrency: bool = False,
    inject_mcps: bool = True,
    **run_kwargs: Any,
) -> TurnOutcome[Any]:
    """Execute a native SDK Agent/SandboxAgent and return TurnOutcome without sending replies."""
    ctx = context or TurnContext(session_key=session_key or f"ephemeral:{agent.name}")
    if bypass_concurrency:
        return await _execute_single_run(
            agent,
            input_data,
            ctx,
            output_type=output_type,
            mcp_servers=mcp_servers,
            extra_tools=extra_tools,
            resumable_key=resumable_key,
            inject_mcps=inject_mcps,
            run_kwargs=run_kwargs,
        )
    return await _run_with_coalesce(
        agent,
        input_data,
        ctx,
        lambda a, inp, c, tools: _execute_single_run(
            a,
            inp,
            c,
            output_type=output_type,
            mcp_servers=mcp_servers,
            extra_tools=tools,
            resumable_key=resumable_key,
            inject_mcps=inject_mcps,
            run_kwargs=run_kwargs,
        ),
        extra_tools=extra_tools,
    )


def stream(
    agent: AgentBase[Any],
    input_data: Any,
    *,
    output_type: type[Any] | None = None,
    context: TurnContext | None = None,
    session_key: str | None = None,
    mcp_servers: Sequence[str] | None = None,
    extra_tools: Sequence[Any] | None = None,
    resumable_key: str = "",
    formatter: OutputFormatter | None = None,
    **run_kwargs: Any,
) -> TurnStream[Any]:
    """Return a TurnStream exposing raw SDK StreamEvents, cancel(), and final outcome()."""
    ctx = context or TurnContext(session_key=session_key or f"ephemeral:{agent.name}")
    is_resumed = isinstance(input_data, RunState)
    holder: dict[str, Any] = {"outcome": None, "stream_result": None}
    stream_mode = (
        "queue"
        if plugin_config.uniagent_concurrency == "coalesce"
        else plugin_config.uniagent_concurrency
    )

    async def _gen() -> AsyncIterator[StreamEvent]:
        async with concurrency_controller.acquire(ctx.session_key, mode=stream_mode) as acquired:
            if not acquired:
                holder["outcome"] = TurnOutcome(status="busy")
                return
            prepared = await prepare_agent(
                agent,
                context=ctx,
                output_type=output_type,
                mcp_server_names=mcp_servers,
                extra_tools=extra_tools,
                is_resumed=is_resumed,
            )
            kwargs = await assemble_run_kwargs(prepared, ctx, run_kwargs, is_resumed=is_resumed)
            try:
                stream_res = Runner.run_streamed(prepared, input_data, context=ctx, **kwargs)  # type: ignore[arg-type]
                holder["stream_result"] = stream_res
                async for ev in stream_res.stream_events():
                    yield ev
                holder["outcome"] = await finalize_result(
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


async def _execute_streamed_once(
    agent: AgentBase[Any],
    input_data: Any,
    ctx: TurnContext,
    active_renderer: StreamRenderer,
    *,
    is_structured: bool,
    output_type: type[Any] | None = None,
    mcp_servers: Sequence[str] | None = None,
    extra_tools: Sequence[Any] | None = None,
    resumable_key: str = "",
    formatter: OutputFormatter | None = None,
    run_kwargs: dict[str, Any],
) -> TurnOutcome[Any]:
    is_resumed = isinstance(input_data, RunState)
    prepared = await prepare_agent(
        agent,
        context=ctx,
        output_type=output_type,
        mcp_server_names=mcp_servers,
        extra_tools=extra_tools,
        is_resumed=is_resumed,
    )
    kwargs = await assemble_run_kwargs(prepared, ctx, run_kwargs, is_resumed=is_resumed)
    await active_renderer.on_start(ctx)
    accumulated = ""
    try:
        stream_res = Runner.run_streamed(prepared, input_data, context=ctx, **kwargs)  # type: ignore[arg-type]
        async for ev in stream_res.stream_events():
            if not is_structured:
                delta = extract_text_delta(ev)
                if delta:
                    accumulated += delta
                    await active_renderer.on_delta(delta, accumulated)
                    continue
            status_text = extract_status_text(ev)
            if status_text:
                await active_renderer.on_status(status_text)
        return await finalize_result(
            agent,
            prepared,
            stream_res,
            ctx,
            resumable_key=resumable_key,
            formatter=formatter,
        )
    except _GUARDRAIL_ERRORS as exc:
        return TurnOutcome(status="guardrail_blocked", blocked_reason=str(exc))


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
    extra_tools: Sequence[Any] | None = None,
    resumable_key: str = "",
    **run_kwargs: Any,
) -> TurnOutcome[Any]:
    """Execute an Agent/SandboxAgent, render output + artifacts, and return TurnOutcome."""
    use_stream = plugin_config.uniagent_stream if stream is None else stream

    async def _exec_and_render(
        batch_agent: AgentBase[Any],
        batch_input: Any,
        batch_ctx: TurnContext,
        batch_tools: tuple[Any, ...],
    ) -> TurnOutcome[Any]:
        batch_renderer = renderer or renderer_registry.resolve(batch_ctx)
        is_structured = (
            output_type is not None and output_type is not str
        ) or _is_structured_agent(batch_agent)
        if not use_stream:
            out = await _execute_single_run(
                batch_agent,
                batch_input,
                batch_ctx,
                output_type=output_type,
                mcp_servers=mcp_servers,
                extra_tools=batch_tools,
                resumable_key=resumable_key,
                run_kwargs=run_kwargs,
            )
        else:
            out = await _execute_streamed_once(
                batch_agent,
                batch_input,
                batch_ctx,
                batch_renderer,
                is_structured=is_structured,
                output_type=output_type,
                mcp_servers=mcp_servers,
                extra_tools=batch_tools,
                resumable_key=resumable_key,
                formatter=formatter,
                run_kwargs=run_kwargs,
            )
        await render_terminal_outcome(batch_renderer, out, formatter, send_artifacts)
        return out

    async def _on_err(batch_ctx: TurnContext, exc: Exception) -> None:
        batch_renderer = renderer or renderer_registry.resolve(batch_ctx)
        await batch_renderer.on_error(t("reply.error_generic", detail=str(exc)))

    outcome = await _run_with_coalesce(
        agent,
        input_data,
        context,
        _exec_and_render,
        extra_tools=extra_tools,
        on_batch_error=_on_err,
    )
    if outcome.status == "busy":
        active_renderer = renderer or renderer_registry.resolve(context)
        await render_terminal_outcome(active_renderer, outcome, formatter, send_artifacts)
    return outcome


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
        return await reply(agent, state, context=context, formatter=formatter, **run_kwargs)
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
