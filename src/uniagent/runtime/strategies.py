from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from agents import Agent, AgentBase, handoff

from ..config import plugin_config
from ..context import TurnContext, perm_enabled

DEFAULT_ROUTER_INSTRUCTIONS = (
    "You are a unified assistant router. "
    "Answer simple general questions directly. "
    "For domain-specific requests, call the matching tool or hand off to the right specialist. "
    "If a user's later message corrects, cancels, or changes the topic of an earlier message, "
    "follow the latest intent. Never claim to execute privileged tools unavailable in this turn."
)


@dataclass(frozen=True)
class MountedAgent:
    """Metadata describing a business plugin Agent declared via @uniagent.agent."""

    key: str
    agent: AgentBase[Any]
    description: str
    mode: Literal["handoff", "tool"] = "handoff"
    perm_node: str | None = None
    handoff_input_type: type[Any] | None = None
    routable: bool = True
    formatter: Callable[[Any], Any] | None = None


class RoutingStrategy(Protocol):
    """Pluggable intent-routing strategy (SDK Router, prompt classifier, JEV, or vector)."""

    async def route(
        self,
        ctx: TurnContext,
        query_text: str,
        candidates: list[MountedAgent],
        *,
        last_agent_key: str | None = None,
    ) -> tuple[AgentBase[Any], str]: ...


class SDKRouterStrategy:
    """Default strategy composing an OpenAI Agents SDK Router with handoffs and as_tool."""

    def __init__(
        self,
        *,
        instructions: str | Callable[[TurnContext, list[MountedAgent]], str] = (
            DEFAULT_ROUTER_INSTRUCTIONS
        ),
        model: str | None = None,
        extra_tools: Sequence[Any] = (),
    ) -> None:
        self.instructions = instructions
        self.model = model
        self.extra_tools = tuple(extra_tools)

    def compose(
        self,
        candidates: list[MountedAgent],
        *,
        instructions: str,
        model: str | None,
    ) -> Agent[TurnContext]:
        tools: list[Any] = list(self.extra_tools)
        handoffs_list: list[Any] = []
        for entry in candidates:
            guard = perm_enabled(entry.perm_node) if entry.perm_node else True
            if entry.mode == "tool":
                tools.append(
                    entry.agent.as_tool(  # type: ignore[union-attr]
                        tool_name=f"ask_{entry.key}",
                        tool_description=entry.description,
                        is_enabled=guard,
                    )
                )
            else:
                kwargs: dict[str, Any] = {
                    "tool_name_override": f"transfer_to_{entry.key}",
                    "tool_description_override": entry.description,
                    "is_enabled": guard,
                }
                if entry.handoff_input_type is not None:
                    kwargs["input_type"] = entry.handoff_input_type
                handoffs_list.append(handoff(entry.agent, **kwargs))  # type: ignore[arg-type]

        agent_kwargs: dict[str, Any] = {
            "name": "uniagent_router",
            "instructions": instructions,
            "tools": tools,
            "handoffs": handoffs_list,
        }
        if model:
            agent_kwargs["model"] = model
        return Agent[TurnContext](**agent_kwargs)

    async def route(
        self,
        ctx: TurnContext,
        query_text: str,
        candidates: list[MountedAgent],
        *,
        last_agent_key: str | None = None,
    ) -> tuple[AgentBase[Any], str]:
        eff_model = self.model or plugin_config.uniagent_router_model
        instructions = self.instructions
        if callable(instructions):
            instructions = instructions(ctx, candidates)
        if not candidates:
            kwargs: dict[str, Any] = {
                "name": "uniagent_default",
                "instructions": instructions,
                "tools": list(self.extra_tools),
            }
            if eff_model:
                kwargs["model"] = eff_model
            return Agent[TurnContext](**kwargs), "mounted:__default__"

        if last_agent_key and any(c.key == last_agent_key for c in candidates):
            instructions = (
                f"{instructions}\n\n"
                f"Context hint: The previous turn for this user was handled by "
                f"'{last_agent_key}'. If this message is a follow-up to that specialist, "
                "prefer routing back to it; if the user changed topics, route to the newly "
                "matching specialist."
            )
        router = self.compose(candidates, instructions=instructions, model=eff_model)
        return router, "mounted:__router__"
