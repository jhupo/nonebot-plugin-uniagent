from typing import Any
from unittest.mock import Mock

import pytest
from agents import Agent, function_tool

import uniagent
from uniagent import MountedAgent, SDKRouterStrategy, TurnContext, TurnOutcome
from uniagent.execution import hooks
from uniagent.runtime import strategies


async def test_on_completed_global_and_agent_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = hooks.CompletionHookRegistry()
    monkeypatch.setattr(hooks, "completion_hooks", registry)
    logger = Mock()
    monkeypatch.setattr(hooks, "logger", logger)
    agent = Agent[TurnContext](name="worker")
    other = Agent[TurnContext](name="worker")
    ctx = TurnContext(session_key="hooks")
    outcome = TurnOutcome[str](status="completed", output="done")
    calls: list[tuple[str, TurnOutcome[Any], TurnContext]] = []

    @uniagent.on_completed()
    def with_parentheses(result: TurnOutcome[Any], context: TurnContext) -> None:
        calls.append(("with parentheses", result, context))
        raise ValueError("hook failed")

    @uniagent.on_completed
    async def bare(result: TurnOutcome[Any], context: TurnContext) -> None:
        calls.append(("bare", result, context))

    @uniagent.on_completed(agent)
    async def agent_only(result: TurnOutcome[Any], context: TurnContext) -> None:
        calls.append(("agent only", result, context))

    await registry.emit(agent, outcome, ctx)
    await registry.emit(other, outcome, ctx)

    assert calls == [
        ("agent only", outcome, ctx),
        ("with parentheses", outcome, ctx),
        ("bare", outcome, ctx),
        ("with parentheses", outcome, ctx),
        ("bare", outcome, ctx),
    ]
    assert with_parentheses.__name__ == "with_parentheses"
    assert bare.__name__ == "bare"
    assert agent_only.__name__ == "agent_only"
    assert logger.warning.call_count == 2


@pytest.mark.parametrize("has_candidates", [False, True])
async def test_router_resolves_instructions_and_adds_tools(has_candidates: bool) -> None:
    @function_tool
    def lookup() -> str:
        """Look up a value."""
        return "found"

    ctx = TurnContext(session_key="route-test")
    candidates = (
        [
            MountedAgent("ops", Agent(name="Ops"), "Operations", mode="tool"),
            MountedAgent("docs", Agent(name="Docs"), "Documentation"),
        ]
        if has_candidates
        else []
    )
    extra_tools = [lookup]
    instructions = Mock(
        side_effect=lambda turn, entries: f"Route {turn.session_key} to {len(entries)} agents."
    )
    strategy = SDKRouterStrategy(
        instructions=instructions, model="test-model", extra_tools=extra_tools
    )

    router, key = await strategy.route(ctx, "hello", candidates, last_agent_key="ops")

    instructions.assert_called_once_with(ctx, candidates)
    assert isinstance(router, Agent)
    assert router.model == "test-model"
    assert isinstance(router.instructions, str)
    assert router.tools[0] is lookup
    assert extra_tools == [lookup]
    prompt = f"Route route-test to {len(candidates)} agents."
    if has_candidates:
        assert key == "mounted:__router__"
        assert router.name == "uniagent_router"
        assert router.instructions.startswith(f"{prompt}\n\nContext hint:")
        assert "'ops'" in router.instructions
        assert [tool.name for tool in router.tools] == ["lookup", "ask_ops"]
        assert [entry.tool_name for entry in router.handoffs] == ["transfer_to_docs"]
    else:
        assert key == "mounted:__default__"
        assert router.name == "uniagent_default"
        assert router.instructions == prompt
        assert router.tools == [lookup]
        assert router.handoffs == []


async def test_router_preserves_literal_instructions_and_model_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(strategies.plugin_config, "uniagent_router_model", "configured-model")

    router, key = await SDKRouterStrategy(instructions="Literal prompt.").route(
        TurnContext(session_key="route-test"), "hello", []
    )

    assert isinstance(router, Agent)
    assert key == "mounted:__default__"
    assert router.instructions == "Literal prompt."
    assert router.model == "configured-model"
    assert router.tools == []
