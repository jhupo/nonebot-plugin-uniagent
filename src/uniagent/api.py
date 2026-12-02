from collections.abc import Callable, Sequence
from typing import Any, Literal, overload

from agents import AgentBase, ModelProvider
from agents.mcp import MCPServer

from .context import TurnContext
from .execution import (
    CompletionCallback,
    OutputFormatter,
    RendererFactory,
    ResumableFactory,
    StreamRenderer,
    approval_service,
    completion_hooks,
    execute_reply,
    execute_run,
    execute_stream,
    prepare_input,
    renderer_registry,
    resume_approval,
)
from .runtime import mcp_registry, provider_registry, register_trace_processor
from .types import TOutput, TurnOutcome, TurnStream


def on_completed(
    agent: AgentBase[Any],
) -> Callable[[CompletionCallback], CompletionCallback]:
    """Register a weak-keyed callback invoked when `agent` completes (direct or HITL resumed)."""

    def _decorator(fn: CompletionCallback) -> CompletionCallback:
        completion_hooks.register(agent, fn)
        return fn

    return _decorator


def bind_resumable(
    key: str,
    agent: ResumableFactory,
    *,
    formatter: OutputFormatter | None = None,
) -> None:
    """Bind an Agent or factory to `key` for cross-restart HITL approval resumption."""
    approval_service.bind_resumable(key, agent, formatter=formatter)


def register_provider(prefix: str, provider: ModelProvider) -> None:
    """Register a custom SDK ModelProvider under `prefix` inside MultiProvider."""
    provider_registry.register(prefix, provider)


def register_renderer(adapter_name: str, factory: RendererFactory) -> None:
    """Register a custom StreamRenderer factory for a NoneBot2 adapter name."""
    renderer_registry.register(adapter_name, factory)


def mcp_servers(*names: str) -> list[MCPServer]:
    """Synchronously return configured MCPServer instances (safe at plugin import time)."""
    return mcp_registry.get_servers(*names)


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
    **kwargs: Any,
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
    **kwargs: Any,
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
    **kwargs: Any,
) -> TurnOutcome[Any]:
    """Execute a native SDK Agent/SandboxAgent and return TurnOutcome without sending replies."""
    return await execute_run(
        agent,
        input_data,
        output_type=output_type,
        context=context,
        session_key=session_key,
        mcp_servers=mcp_servers,
        resumable_key=resumable_key,
        **kwargs,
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
    **kwargs: Any,
) -> TurnStream[Any]:
    """Return a TurnStream exposing raw SDK StreamEvents, cancel(), and final outcome()."""
    return execute_stream(
        agent,
        input_data,
        output_type=output_type,
        context=context,
        session_key=session_key,
        mcp_servers=mcp_servers,
        resumable_key=resumable_key,
        formatter=formatter,
        **kwargs,
    )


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
    **kwargs: Any,
) -> TurnOutcome[Any]:
    """Execute an Agent/SandboxAgent, render output + artifacts, and return TurnOutcome."""
    return await execute_reply(
        agent,
        input_data,
        context=context,
        formatter=formatter,
        renderer=renderer,
        stream=stream,
        send_artifacts=send_artifacts,
        output_type=output_type,
        mcp_servers=mcp_servers,
        resumable_key=resumable_key,
        **kwargs,
    )


async def approve(
    approval_id: str,
    *,
    context: TurnContext,
    allow_cross_session: bool = False,
    render: bool = True,
    **kwargs: Any,
) -> TurnOutcome[Any]:
    """Approve a pending HITL request and resume execution."""
    return await resume_approval(
        approval_id,
        decision="approve",
        context=context,
        allow_cross_session=allow_cross_session,
        render=render,
        **kwargs,
    )


async def reject(
    approval_id: str,
    *,
    context: TurnContext,
    reason: str = "",
    allow_cross_session: bool = False,
    render: bool = True,
    **kwargs: Any,
) -> TurnOutcome[Any]:
    """Reject a pending HITL request and resume execution."""
    return await resume_approval(
        approval_id,
        decision="reject",
        context=context,
        reason=reason,
        allow_cross_session=allow_cross_session,
        render=render,
        **kwargs,
    )


async def resolve_approval(
    approval_id: str,
    *,
    decision: Literal["approve", "reject"],
    context: TurnContext,
    reason: str = "",
    allow_cross_session: bool = False,
    render: bool = True,
    **kwargs: Any,
) -> TurnOutcome[Any]:
    """Approve or reject a pending HITL request."""
    return await resume_approval(
        approval_id,
        decision=decision,
        context=context,
        reason=reason,
        allow_cross_session=allow_cross_session,
        render=render,
        **kwargs,
    )


__all__ = [
    "approve",
    "bind_resumable",
    "mcp_servers",
    "on_completed",
    "prepare_input",
    "register_provider",
    "register_renderer",
    "register_trace_processor",
    "reject",
    "reply",
    "resolve_approval",
    "run",
    "stream",
]
