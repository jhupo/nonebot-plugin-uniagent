from collections.abc import Sequence
from typing import Any

from agents import AgentBase
from agents.result import RunResultBase
from agents.sandbox import SandboxAgent

from ..config import plugin_config
from ..context import TurnContext, sender_label
from ..runtime import (
    agent_router,
    binding_service,
    format_skills_index,
    make_read_skill_tool,
    make_sandbox_skill_overrides,
    mcp_registry,
    policy_manager,
    provider_registry,
    sandbox_store,
    session_manager,
    tool_pool,
)
from ..types import OutputArtifact, TurnOutcome
from .hitl import OutputFormatter, approval_service
from .hooks import completion_hooks
from .media import extract_artifacts, should_tag_group_sender


async def prepare_agent(
    agent: AgentBase[Any],
    *,
    context: TurnContext,
    output_type: type[Any] | None = None,
    mcp_server_names: Sequence[str] | None = None,
    is_resumed: bool = False,
) -> AgentBase[Any]:
    """Clone and equip an Agent or SandboxAgent with policies, bindings, and progressive skills."""
    policy_manager.observe_agent_tools(agent)
    target_ids = agent_router.agent_identifiers(agent)
    resolved = await binding_service.resolve_for_turn(target_ids, context)

    clone_kwargs: dict[str, Any] = {}
    if output_type is not None:
        clone_kwargs["output_type"] = output_type

    # 1. Merge pooled tool bindings + apply dynamic tool enablement/approval/perm_node policies.
    orig_tools = list(getattr(agent, "tools", ()))
    combined_tools = list(orig_tools)
    existing_tool_names = {
        str(getattr(tool, "name", "")) for tool in combined_tools if getattr(tool, "name", None)
    }
    for t_name in resolved.tool_names:
        pooled = tool_pool.get(t_name)
        if pooled is not None and t_name not in existing_tool_names:
            combined_tools.append(pooled)
            existing_tool_names.add(t_name)

    filtered_tools = await policy_manager.apply_tool_policies(combined_tools, context)

    # 2. Progressive-disclosure skills: native SDK LazySkillSource for SandboxAgent,
    #    compact index + read_skill tool for regular Agent.
    extra_sections: list[str] = []
    if resolved.skills:
        if isinstance(agent, SandboxAgent):
            clone_kwargs.update(make_sandbox_skill_overrides(agent, resolved.skills))
        else:
            extra_sections.append(format_skills_index(resolved.skills))
            if "read_skill" not in existing_tool_names:
                filtered_tools.append(make_read_skill_tool(resolved.skills))
                existing_tool_names.add("read_skill")

    if len(filtered_tools) != len(orig_tools) or any(
        a is not b for a, b in zip(filtered_tools, orig_tools, strict=False)
    ):
        clone_kwargs["tools"] = filtered_tools

    # 3. Group speaker identity boundary & pending HITL reminder (for str/None instructions).
    base_inst = getattr(agent, "instructions", None)
    if base_inst is None or isinstance(base_inst, str):
        if should_tag_group_sender(context):
            extra_sections.append(
                f"## Current Speaker\nCurrent speaker: {sender_label(context)}. "
                "Only invoke tools available in this turn; never claim to execute "
                "unavailable privileged actions."
            )

        if not is_resumed:
            try:
                pending = await approval_service.list_pending(context.session_key)
            except Exception:
                pending = []
            if pending:
                ids = ", ".join(f"{p.approval_id}({p.tool_name})" for p in pending[:5])
                extra_sections.append(
                    f"## Pending Approvals\nNote: approval(s) still awaiting decision "
                    f"in this session: {ids}."
                )

        if extra_sections:
            prefix = f"{base_inst.rstrip()}\n\n" if base_inst else ""
            clone_kwargs["instructions"] = prefix + "\n\n".join(extra_sections)

    # 4. Merge explicit + bound active MCP servers.
    all_mcp_names: list[str] = list(dict.fromkeys([*(mcp_server_names or ()), *resolved.mcp_names]))
    if all_mcp_names:
        existing_mcps = list(getattr(agent, "mcp_servers", ()))
        extra_mcps = mcp_registry.get_active_servers(*all_mcp_names)
        merged_mcps = list(existing_mcps)
        for srv in extra_mcps:
            if srv not in merged_mcps:
                merged_mcps.append(srv)
        if len(merged_mcps) != len(existing_mcps):
            clone_kwargs["mcp_servers"] = merged_mcps

    if clone_kwargs and hasattr(agent, "clone"):
        return agent.clone(**clone_kwargs)
    return agent


async def assemble_run_kwargs(
    agent: AgentBase[Any],
    context: TurnContext,
    extra: dict[str, Any],
    *,
    is_resumed: bool = False,
) -> dict[str, Any]:
    kwargs = dict(extra)
    use_session = kwargs.pop("use_session", True)
    if "session" not in kwargs and use_session:
        if not is_resumed:
            await session_manager.sanitize_trailing_calls(context.session_key)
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


async def finalize_result(
    starting_agent: AgentBase[Any],
    prepared_agent: AgentBase[Any],
    result: RunResultBase,
    context: TurnContext,
    *,
    resumable_key: str = "",
    formatter: OutputFormatter | None = None,
) -> TurnOutcome[Any]:
    last_agent = getattr(result, "last_agent", None)
    agent_router.record_last_agent(context, getattr(last_agent, "name", None))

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
