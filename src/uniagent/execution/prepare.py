from collections.abc import Sequence
from typing import Any

from agents import AgentBase
from agents.result import RunResultBase
from agents.sandbox import SandboxAgent

from ..config import plugin_config
from ..context import TurnContext, sender_label
from ..runtime import (
    agent_router,
    apply_tool_policies,
    file_store,
    format_sandbox_uploads_index,
    format_skills_index,
    make_read_skill_tool,
    make_sandbox_skill_overrides,
    make_sandbox_upload_overrides,
    mcp_registry,
    provider_registry,
    resolve_mcps,
    resolve_model,
    resolve_skills,
    sandbox_store,
    session_manager,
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
    extra_tools: Sequence[Any] | None = None,
    is_resumed: bool = False,
    inject_mcps: bool = True,
) -> AgentBase[Any]:
    """Clone and equip an Agent or SandboxAgent with policies, bindings, and progressive skills."""
    agent_router.track_agent(agent)
    injected_tools = tuple(extra_tools or ())
    target_ids = agent_router.agent_identifiers(agent)
    bound_mcps = await resolve_mcps(target_ids, context) if inject_mcps else []
    allowed_skills = await resolve_skills(target_ids, context)

    clone_kwargs: dict[str, Any] = {}
    if output_type is not None:
        clone_kwargs["output_type"] = output_type

    # 1. Merge DI-injected extra_tools + apply dynamic tool enablement/approval/perm_node policies.
    orig_tools = list(getattr(agent, "tools", ()))
    combined_tools = list(orig_tools)
    existing_tool_names = {
        str(getattr(tool, "name", "")) for tool in combined_tools if getattr(tool, "name", None)
    }
    for tool in injected_tools:
        t_name = str(getattr(tool, "name", ""))
        if t_name and t_name in existing_tool_names:
            continue
        combined_tools.append(tool)
        if t_name:
            existing_tool_names.add(t_name)

    filtered_tools = await apply_tool_policies(combined_tools, context)

    # 2. Progressive-disclosure skills: native SDK LazySkillSource for SandboxAgent,
    #    compact index + read_skill tool for regular Agent.
    extra_sections: list[str] = []
    if allowed_skills:
        if isinstance(agent, SandboxAgent):
            clone_kwargs.update(make_sandbox_skill_overrides(agent, allowed_skills))
        else:
            extra_sections.append(format_skills_index(allowed_skills))
            if "read_skill" not in existing_tool_names:
                filtered_tools.append(make_read_skill_tool(allowed_skills))
                existing_tool_names.add("read_skill")

    if len(filtered_tools) != len(orig_tools) or any(
        a is not b for a, b in zip(filtered_tools, orig_tools, strict=False)
    ):
        clone_kwargs["tools"] = filtered_tools

    # 2.5 Auto-mount persisted session files read-only at uploads/ for SandboxAgent.
    if isinstance(agent, SandboxAgent) and context.session_key:
        try:
            await file_store.purge_expired(session_key=context.session_key)
            session_files = await file_store.list_files(context.session_key, limit=20)
        except Exception:
            session_files = []
        if session_files:
            base_manifest = clone_kwargs.get(
                "default_manifest", getattr(agent, "default_manifest", None)
            )
            clone_kwargs.update(
                make_sandbox_upload_overrides(
                    base_manifest,
                    file_store.session_dir(context.session_key),
                    include_host_grant=plugin_config.uniagent_sandbox_backend == "docker",
                )
            )
            extra_sections.append(format_sandbox_uploads_index(session_files))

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
    all_mcp_names: list[str] = list(dict.fromkeys([*(mcp_server_names or ()), *bound_mcps]))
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

    sandbox_cfg = (
        await sandbox_store.make_run_config(context.session_key)
        if isinstance(agent, SandboxAgent)
        else None
    )
    resolved_model, _ = await resolve_model(context.session_key)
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
