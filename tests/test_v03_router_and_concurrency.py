import asyncio
from datetime import timedelta
from typing import Any

from agents import Agent, Model, ModelResponse, Usage, function_tool
from nonebot import require
from openai.types.responses import ResponseOutputMessage, ResponseOutputText

require("nonebot_plugin_orm")
require("uniperm")
require("uniagent")

from nonebot_plugin_orm import init_orm
from test_execution_and_hitl import (
    _DingBot,
    _DingEvent,
    _FakeConversation,
    _FakeSender,
    _ScriptedModel,
    _text_resp,
)
from uniperm import grant_subject, register_node

import uniagent
from uniagent import TurnContext
from uniagent.execution import concurrency_controller
from uniagent.models import utcnow
from uniagent.runtime import sandbox_store, session_manager


class _SlowRecordingModel(Model):
    """Scripted model with controllable gate and optional first-call failure."""

    def __init__(self, *, fail_first: bool = False) -> None:
        self.fail_first = fail_first
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.received_inputs: list[tuple[str, Any]] = []
        self._call_no = 0

    async def get_response(
        self,
        system_instructions: Any,
        input: Any,
        model_settings: Any,
        tools: Any,
        output_schema: Any,
        handoffs: Any,
        tracing: Any,
        *,
        previous_response_id: Any = None,
        conversation_id: Any = None,
        prompt: Any = None,
    ) -> ModelResponse:
        self._call_no += 1
        call_no = self._call_no
        self.received_inputs.append((str(system_instructions or ""), input))
        if call_no == 1:
            self.started.set()
            await self.release.wait()
            if self.fail_first:
                raise RuntimeError("simulated upstream 503")
        return ModelResponse(
            output=[
                ResponseOutputMessage(
                    id=f"msg_{call_no}",
                    role="assistant",
                    status="completed",
                    type="message",
                    content=[
                        ResponseOutputText(
                            annotations=[],
                            text=f"ok:{call_no}",
                            type="output_text",
                        )
                    ],
                )
            ],
            usage=Usage(),
            response_id=f"resp_{call_no}",
        )

    def stream_response(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError


async def test_mounted_router_pin_rbac_and_sticky_isolation() -> None:
    await init_orm()
    register_node("test.kb.read", description="Read test KB", default="deny")
    register_node("test.ops.use", description="Use test Ops", default="deny")

    await grant_subject("user:Ding:bob_r", "test.kb.read")
    await grant_subject("user:Ding:alice_r", "test.kb.read")
    await grant_subject("user:Ding:alice_r", "test.ops.use")

    bot = _DingBot()
    ev_bob = _DingEvent(
        sender=_FakeSender(id="bob_r", staff_id="bob_r", display_name="Bob"),
        conversation=_FakeConversation(id="cid_route_1", kind="group", name="Collab"),
    )
    ev_alice = _DingEvent(
        sender=_FakeSender(id="alice_r", staff_id="alice_r", display_name="Alice"),
        conversation=_FakeConversation(id="cid_route_1", kind="group", name="Collab"),
    )
    ev_super = _DingEvent(
        sender=_FakeSender(id="super1", staff_id="super1", display_name="Super"),
        conversation=_FakeConversation(id="cid_route_1", kind="group", name="Collab"),
    )
    ctx_bob = await uniagent.resolve_turn_context(bot, ev_bob)
    ctx_alice = await uniagent.resolve_turn_context(bot, ev_alice)

    kb_agent = uniagent.agent(
        Agent[TurnContext](
            name="kb_specialist",
            handoff_description="Search company docs",
            instructions="KB.",
            model=_ScriptedModel([]),
        ),
        key="kb",
        mode="tool",
        perm_node="test.kb.read",
        replace=True,
    )

    @uniagent.agent(key="ops", mode="handoff", perm_node="test.ops.use", replace=True)
    def ops_agent() -> Agent[TurnContext]:
        """Run live server operations"""
        return Agent[TurnContext](
            name="ops_specialist", instructions="Ops.", model=_ScriptedModel([])
        )

    assert kb_agent.name == "kb_specialist" and ops_agent.name == "ops_specialist"
    try:
        # 1. Dynamic RBAC filtering: bob only sees kb tool; alice sees kb tool + ops handoff.
        bob_target, bob_key = await uniagent.resolve_agent(ctx_bob)
        alice_target, alice_key = await uniagent.resolve_agent(ctx_alice)
        assert bob_key == "mounted:__router__" and alice_key == "mounted:__router__"
        assert [t.name for t in bob_target.tools] == ["ask_kb"]
        assert list(bob_target.handoffs) == []
        assert [t.name for t in alice_target.tools] == ["ask_kb"]
        assert len(alice_target.handoffs) == 1

        # 2. Sticky memory is isolated per (session_key, user_id).
        uniagent.agent_router.record_last_agent(ctx_alice, "ops_specialist")
        alice_sticky, _ = await uniagent.resolve_agent(ctx_alice)
        bob_sticky, _ = await uniagent.resolve_agent(ctx_bob)
        assert "ops" in str(alice_sticky.instructions)
        assert "ops" not in str(bob_sticky.instructions)

        # 3. /agent route pin ops: alice gets zero-token direct route; bob cannot bypass RBAC!
        pin_out = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent route pin ops"), bot, ev_super
        )
        assert "ops" in pin_out

        alice_pinned, alice_pkey = await uniagent.resolve_agent(ctx_alice)
        bob_pinned, bob_pkey = await uniagent.resolve_agent(ctx_bob)
        assert alice_pinned is ops_agent and alice_pkey == "mounted:ops"
        assert bob_pinned is not ops_agent and bob_pkey == "mounted:__router__"

        list_out = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent route list"), bot, ev_super
        )
        assert "pin=ops" in list_out and "kb" in list_out

        # 4. Custom RoutingStrategy (e.g., rule/JEV/prompt/vector router) swaps cleanly.
        class _KeywordStrategy:
            async def route(
                self,
                ctx: TurnContext,
                query_text: str,
                candidates: list[uniagent.MountedAgent],
                *,
                last_agent_key: str | None = None,
            ) -> tuple[Any, str]:
                for item in candidates:
                    if item.key in query_text.lower():
                        return item.agent, f"mounted:{item.key}"
                return candidates[0].agent, f"mounted:{candidates[0].key}"

        await uniagent.dispatch_agent(uniagent.agent_alc.parse("/agent route unpin"), bot, ev_super)
        uniagent.set_routing_strategy(_KeywordStrategy())
        try:
            chosen_alice, chosen_key = await uniagent.resolve_agent(
                ctx_alice, query_text="please check ops node"
            )
            assert chosen_alice is ops_agent and chosen_key == "mounted:ops"
            # Bob still cannot reach ops even with custom strategy because RBAC filters first!
            chosen_bob, chosen_bob_key = await uniagent.resolve_agent(
                ctx_bob, query_text="please check ops node"
            )
            assert chosen_bob is kb_agent and chosen_bob_key == "mounted:kb"
        finally:
            uniagent.set_routing_strategy(None)

        # 5. Disable kb for this session.
        await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent route disable kb"), bot, ev_super
        )
        bob_after, _ = await uniagent.resolve_agent(ctx_bob)
        assert bob_after.name == "uniagent_default"
    finally:
        uniagent.unmount_agent("kb")
        uniagent.unmount_agent("ops")


async def test_shared_group_role_tool_perm_and_sender_tagging() -> None:
    await init_orm()
    register_node("test.sandbox.exec", description="Execute sandbox shell", default="deny")
    await grant_subject("user:Ding:ops_u", "test.sandbox.exec")

    bot = _DingBot()
    ev_member = _DingEvent(
        sender=_FakeSender(id="mem_u", staff_id="mem_u", display_name="MemberBob"),
        conversation=_FakeConversation(id="cid_shared_1", kind="group", name="OpsGroup"),
    )
    ev_ops = _DingEvent(
        sender=_FakeSender(id="ops_u", staff_id="ops_u", display_name="OpsAlice"),
        conversation=_FakeConversation(id="cid_shared_1", kind="group", name="OpsGroup"),
    )
    ev_super = _DingEvent(
        sender=_FakeSender(id="super1", staff_id="super1", display_name="Super"),
        conversation=_FakeConversation(id="cid_shared_1", kind="group", name="OpsGroup"),
    )
    ctx_member = await uniagent.resolve_turn_context(bot, ev_member)
    ctx_ops = await uniagent.resolve_turn_context(bot, ev_ops)
    assert ctx_member.session_key == ctx_ops.session_key  # Same shared group session!

    @function_tool
    async def read_logs(service: str) -> str:
        return f"logs:{service}"

    @function_tool
    async def exec_shell(cmd: str) -> str:
        return f"ran:{cmd}"

    # Bind dynamic perm_node to exec_shell via /agent tool perm.
    perm_out = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent tool perm exec_shell test.sandbox.exec"),
        bot,
        ev_super,
    )
    assert "perm=test.sandbox.exec" in perm_out

    model = _ScriptedModel([_text_resp("member reply"), _text_resp("ops reply")])
    shared_agent = Agent[TurnContext](
        name="shared_group_agent",
        instructions="Assist the team.",
        model=model,
        tools=[read_logs, exec_shell],
    )

    # Group sender tagging prefixes speaker name & injects speaker boundary into instructions.
    inp_member = await uniagent.prepare_input("check status", context=ctx_member)
    assert "[Sender: MemberBob (mem_u)]" in str(inp_member)

    await uniagent.run(shared_agent, inp_member, context=ctx_member, use_session=False)
    assert model.last_tool_names == ["read_logs"]
    assert "Current speaker: MemberBob (mem_u)" in model.last_instructions

    inp_ops = await uniagent.prepare_input("run diag", context=ctx_ops)
    await uniagent.run(shared_agent, inp_ops, context=ctx_ops, use_session=False)
    assert model.last_tool_names == ["read_logs", "exec_shell"]
    assert "Current speaker: OpsAlice (ops_u)" in model.last_instructions


async def test_coalescing_queue_limit_fault_isolation_self_heal_and_reaper() -> None:
    await init_orm()
    bot = _DingBot()
    ev_a = _DingEvent(
        sender=_FakeSender(id="u_a", staff_id="u_a", display_name="UserA"),
        conversation=_FakeConversation(id="cid_conc_1", kind="group", name="ConcRoom"),
    )
    ev_b = _DingEvent(
        sender=_FakeSender(id="u_b", staff_id="u_b", display_name="UserB"),
        conversation=_FakeConversation(id="cid_conc_1", kind="group", name="ConcRoom"),
    )
    ctx_a = await uniagent.resolve_turn_context(bot, ev_a)
    ctx_b = await uniagent.resolve_turn_context(bot, ev_b)

    # 1. Queue mode max_queue_size=1 rejects 3rd concurrent arrival as busy.
    async with concurrency_controller.acquire("s_qlim", mode="queue", max_queue_size=1) as ok1:
        assert ok1 is True
        q_holder = asyncio.Event()

        async def _waiter() -> bool:
            async with concurrency_controller.acquire(
                "s_qlim", mode="queue", max_queue_size=1
            ) as ok:
                q_holder.set()
                return ok

        t_wait = asyncio.create_task(_waiter())
        await asyncio.sleep(0.02)
        async with concurrency_controller.acquire("s_qlim", mode="queue", max_queue_size=1) as ok3:
            assert ok3 is False
    assert await t_wait is True

    # 2. Coalesce mode + leader fault isolation + user-bucket separation.
    prev_mode = uniagent.plugin_config.uniagent_concurrency
    uniagent.plugin_config.uniagent_concurrency = "coalesce"
    try:
        slow_model = _SlowRecordingModel(fail_first=True)
        c_agent = Agent[TurnContext](
            name="coalesce_agent",
            instructions="Handle batched turns.",
            model=slow_model,
        )

        # Turn 1 starts on agent_a (will fail); while running, UserA sends 2 msgs on agent_a
        # and UserB sends 1 msg on a separate unprivileged agent_b -> agent_b MUST NOT upgrade!
        model_b = _SlowRecordingModel(fail_first=False)
        model_b.release.set()
        b_agent = Agent[TurnContext](
            name="unpriv_agent_b",
            instructions="Unprivileged.",
            model=model_b,
        )

        leader = asyncio.create_task(
            uniagent.run(c_agent, "first msg", context=ctx_a, use_session=False)
        )
        await slow_model.started.wait()

        m2 = await uniagent.run(c_agent, "a follow 1", context=ctx_a, use_session=False)
        m3 = await uniagent.run(c_agent, "a follow 2", context=ctx_a, use_session=False)
        m4 = await uniagent.run(b_agent, "b separate", context=ctx_b, use_session=False)
        assert m2.status == "merged" and m3.status == "merged" and m4.status == "merged"

        slow_model.release.set()
        final_out = await leader
        assert final_out.completed is True
        # Call 1 (failed) + Call 2 (UserA merged 2 msgs on c_agent); UserB ran on b_agent!
        assert len(slow_model.received_inputs) == 2
        assert "a follow 1" in str(slow_model.received_inputs[1][1])
        assert "a follow 2" in str(slow_model.received_inputs[1][1])
        assert len(model_b.received_inputs) == 1
        assert "b separate" in str(model_b.received_inputs[0][1])
    finally:
        uniagent.plugin_config.uniagent_concurrency = prev_mode

    # 3. Session trailing orphan function_call self-healing.
    prev_backend = uniagent.plugin_config.uniagent_session_backend
    uniagent.plugin_config.uniagent_session_backend = "memory"
    try:
        sess = await session_manager.get_session("s_orphan")
        await sess.add_items(
            [
                {"role": "user", "content": "hi"},
                {
                    "type": "function_call",
                    "call_id": "call_dangling",
                    "name": "x",
                    "arguments": "{}",
                },
            ]
        )
        removed = await session_manager.sanitize_trailing_calls("s_orphan")
        assert removed == 1
        assert len(await sess.get_items()) == 1
    finally:
        uniagent.plugin_config.uniagent_session_backend = prev_backend

    # 4. Sandbox idle reaper shuts down expired live sandboxes.
    class _FakeLiveSandbox:
        def __init__(self) -> None:
            self.closed = False

        async def shutdown(self) -> None:
            self.closed = True

    fake_sb = _FakeLiveSandbox()
    sandbox_store._live_sessions["s_expired"] = fake_sb
    sandbox_store._live_last_used["s_expired"] = utcnow() - timedelta(seconds=99999)
    reaped = await sandbox_store.reap_idle()
    assert reaped == 1 and fake_sb.closed is True
    assert "s_expired" not in sandbox_store._live_sessions


async def test_progressive_skills_sandbox_capability_and_unified_bindings(tmp_path: Any) -> None:
    import pytest
    from agents.sandbox import SandboxAgent
    from agents.sandbox.capabilities.skills import Skills
    from agents.sandbox.errors import SkillsConfigError
    from uniperm import get_node

    from uniagent.execution.prepare import prepare_agent

    await init_orm()
    register_node("test.bind.ops", description="Ops binding perm", default="deny")
    await grant_subject("user:Ding:alice_b", "test.bind.ops")

    bot = _DingBot()
    ev_bob = _DingEvent(
        sender=_FakeSender(id="bob_b", staff_id="bob_b", display_name="BobB"),
        conversation=_FakeConversation(id="cid_bind_1", kind="group", name="BindRoom"),
    )
    ev_alice = _DingEvent(
        sender=_FakeSender(id="alice_b", staff_id="alice_b", display_name="AliceB"),
        conversation=_FakeConversation(id="cid_bind_1", kind="group", name="BindRoom"),
    )
    ev_super = _DingEvent(
        sender=_FakeSender(id="super1", staff_id="super1", display_name="Super"),
        conversation=_FakeConversation(id="cid_bind_1", kind="group", name="BindRoom"),
    )
    ctx_bob = await uniagent.resolve_turn_context(bot, ev_bob)
    ctx_alice = await uniagent.resolve_turn_context(bot, ev_alice)

    # 1. Auto-registered default permission node uniagent.agent.<key> via bare @uniagent.agent!
    @uniagent.agent(key="autobiz", replace=True)
    def auto_agent() -> Agent[TurnContext]:
        """Auto perm biz"""
        return Agent[TurnContext](name="auto_biz", instructions="Biz.", model=_ScriptedModel([]))

    mounted_auto = uniagent.agent_router.get("autobiz")
    assert auto_agent.name == "auto_biz" and mounted_auto is not None
    assert mounted_auto.perm_node == "uniagent.agent.autobiz"
    assert mounted_auto.description == "Auto perm biz"
    assert get_node("uniagent.agent.autobiz") is not None
    await grant_subject("user:Ding:bob_b", "uniagent.agent.autobiz", effect="deny")
    assert await uniagent.check_turn_perm(ctx_bob, "uniagent.agent.autobiz") is False
    assert await uniagent.check_turn_perm(ctx_alice, "uniagent.agent.autobiz") is True

    # 2. Prepare disk skills + a secret outside skill root for path-traversal test.
    (tmp_path / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")
    sk_dir = tmp_path / "k8s-ops"
    sk_dir.mkdir()
    (sk_dir / "SKILL.md").write_text(
        "---\nname: k8s-ops\ndescription: Kubernetes runbook\n---\nRun kubectl get pods.\n",
        encoding="utf-8",
    )

    @function_tool
    async def restart_pod(pod: str) -> str:
        return f"restarted:{pod}"

    @function_tool
    async def check_cluster() -> str:
        """Inspect Kubernetes cluster health."""
        return "cluster:ok"

    uniagent.plugin_config.uniagent_skills_dirs = [str(tmp_path)]
    uniagent.skill_catalog.reload()

    ops_sbx = uniagent.agent(
        SandboxAgent(
            name="ops_sandbox",
            handoff_description="Ops sandbox",
            instructions="Sandbox ops.",
            tools=[check_cluster],
        ),
        key="ops_sbx",
        perm_node="test.bind.ops",
        replace=True,
    )
    hr_model = _ScriptedModel([_text_resp("hr ok"), _text_resp("hr bob")])
    hr_agent = uniagent.agent(
        Agent[TurnContext](
            name="hr_bot", handoff_description="HR bot", instructions="HR.", model=hr_model
        ),
        key="hr_bot",
        replace=True,
    )

    try:
        # 2b. Zero prior runs: `list_tools` / `list_skills` / `list_mcps` return native SDK objects!
        from agents import FunctionTool
        from agents.sandbox.capabilities.skills import SkillMetadata

        sdk_tools = await uniagent.list_tools(ctx_alice)
        matched = [tl for tl in sdk_tools if "kubernetes" in getattr(tl, "description", "").lower()]
        assert len(matched) == 1
        assert isinstance(matched[0], FunctionTool)
        assert matched[0].name == "check_cluster"

        sdk_skills = await uniagent.list_skills(ctx_alice, include_disabled=True)
        assert len(sdk_skills) == 1 and isinstance(sdk_skills[0], SkillMetadata)
        assert sdk_skills[0].name == "k8s-ops"
        assert await uniagent.list_mcps(ctx_alice, agent_key="ops_sbx") == []

        cold_tools = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent tool list"), bot, ev_super
        )
        assert "check_cluster" in cold_tools

        # 3. Bind mcp + skill ONLY to ops_sbx with perm_node=test.bind.ops.
        add_mcp = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse(
                "/agent bind add mcp ops_mcp --agent ops_sbx --perm test.bind.ops"
            ),
            bot,
            ev_super,
        )
        assert "ops_mcp" in add_mcp and "ops_sbx" in add_mcp

        add_skill = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse(
                "/agent bind add skill k8s-ops --agent ops_sbx --perm test.bind.ops"
            ),
            bot,
            ev_super,
        )
        assert "k8s-ops" in add_skill and "ops_sbx" in add_skill

        # Live per-agent inspection via SDK `prepared.get_all_tools()` + `Skills` capability:
        # Alice sees check_cluster + k8s-ops; unauthorized Bob sees check_cluster but NOT k8s-ops!
        inspect_alice = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent tool list --agent ops_sbx"), bot, ev_alice
        )
        assert "check_cluster" in inspect_alice and "k8s-ops" in inspect_alice
        inspect_bob = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent tool list --agent ops_sbx"), bot, ev_bob
        )
        assert "check_cluster" in inspect_bob and "k8s-ops" not in inspect_bob

        list_out = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent bind list --agent ops_sbx"), bot, ev_super
        )
        assert "ops_mcp" in list_out and "k8s-ops" in list_out

        # Dynamic tool perm applies cleanly to DI-injected extra_tools without mutating base agent!
        perm_out = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent tool perm restart_pod test.bind.ops"),
            bot,
            ev_super,
        )
        assert "test.bind.ops" in perm_out

        # 4. SandboxAgent gets native SDK Skills(lazy_from=ScopedLazySkillSource) + DI extra_tools!
        prep_alice = await prepare_agent(ops_sbx, context=ctx_alice, extra_tools=[restart_pod])
        assert "restart_pod" in [t.name for t in prep_alice.tools]
        assert [t.name for t in ops_sbx.tools] == ["check_cluster"]  # Base agent untouched.
        skill_caps = [c for c in prep_alice.capabilities if isinstance(c, Skills)]
        assert len(skill_caps) == 1
        lazy_src = skill_caps[0].lazy_from
        assert isinstance(lazy_src, uniagent.ScopedLazySkillSource)
        metas = lazy_src.list_skill_metadata(skills_path=".agents")
        assert [m.name for m in metas] == ["k8s-ops"]
        with pytest.raises(SkillsConfigError):
            await lazy_src.load_skill(
                skill_name="unauthorized-skill", session=None, skills_path=".agents"  # type: ignore[arg-type]
            )

        # Unauthorized Bob gets neither restart_pod (blocked by tool perm) nor k8s-ops on ops_sbx.
        prep_bob = await prepare_agent(ops_sbx, context=ctx_bob, extra_tools=[restart_pod])
        assert "restart_pod" not in [t.name for t in prep_bob.tools]
        assert not [c for c in prep_bob.capabilities if isinstance(c, Skills)]

        # End-to-end run() passes DI extra_tools to authorized caller and blocks unauthorized one.
        await uniagent.run(
            hr_agent, "reboot", context=ctx_alice, extra_tools=[restart_pod], use_session=False
        )
        assert hr_model.last_tool_names == ["restart_pod"]
        await uniagent.run(
            hr_agent, "reboot", context=ctx_bob, extra_tools=[restart_pod], use_session=False
        )
        assert hr_model.last_tool_names == []
        assert not hr_agent.tools

        # Unrelated hr_bot does NOT leak ops_sbx's targeted skill!
        prep_hr = await prepare_agent(hr_agent, context=ctx_alice)
        assert "read_skill" not in [t.name for t in prep_hr.tools]

        # 5. Regular Agent read_skill tool reads authorized SKILL.md and blocks traversal!
        from agents.tool_context import ToolContext

        from uniagent.runtime.skills import make_read_skill_tool

        spec = uniagent.skill_catalog.get("k8s-ops")
        assert spec is not None
        rtool = make_read_skill_tool([spec])
        ok_args = '{"skill_name": "k8s-ops", "file": "SKILL.md"}'
        ok_txt = await rtool.on_invoke_tool(
            ToolContext(
                context=ctx_alice,
                tool_name="read_skill",
                tool_call_id="tc_ok",
                tool_arguments=ok_args,
            ),
            ok_args,
        )
        assert "kubectl get pods" in str(ok_txt)
        bad_args = '{"skill_name": "k8s-ops", "file": "../secret.txt"}'
        bad_txt = await rtool.on_invoke_tool(
            ToolContext(
                context=ctx_alice,
                tool_name="read_skill",
                tool_call_id="tc_bad",
                tool_arguments=bad_args,
            ),
            bad_args,
        )
        assert "forbidden" in str(bad_txt).lower()

        rm_out = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent bind remove mcp ops_mcp --agent ops_sbx"),
            bot,
            ev_super,
        )
        assert "Removed" in rm_out

        # 6. ToolPolicyRecord also governs MCP tools via SDK tool_filter + require_approval!
        from types import SimpleNamespace

        from agents import RunContextWrapper
        from agents.mcp import ToolFilterContext

        from uniagent.config import MCPServerProfile
        from uniagent.runtime.mcp import (
            _instantiate_mcp_server,
            mcp_tool_approval,
            mcp_tool_filter,
        )

        srv = _instantiate_mcp_server(
            "k8s_srv",
            MCPServerProfile(transport="streamable_http", url="http://127.0.0.1:9999/mcp"),
        )
        assert srv.tool_filter is mcp_tool_filter
        assert srv._needs_approval_policy is mcp_tool_approval

        fake_mcp_tool = SimpleNamespace(name="delete_pod")
        await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent tool perm delete_pod test.bind.ops"), bot, ev_super
        )
        await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent tool approval delete_pod on"), bot, ev_super
        )
        assert (
            await mcp_tool_filter(
                ToolFilterContext(RunContextWrapper(ctx_alice), ops_sbx, "k8s_srv"), fake_mcp_tool
            )
            is True
        )
        assert (
            await mcp_tool_filter(
                ToolFilterContext(RunContextWrapper(ctx_bob), ops_sbx, "k8s_srv"), fake_mcp_tool
            )
            is False
        )
        assert await mcp_tool_approval(RunContextWrapper(ctx_alice), ops_sbx, fake_mcp_tool) is True
        await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent tool disable delete_pod"), bot, ev_super
        )
        assert (
            await mcp_tool_filter(
                ToolFilterContext(RunContextWrapper(ctx_alice), ops_sbx, "k8s_srv"), fake_mcp_tool
            )
            is False
        )
    finally:
        uniagent.unmount_agent("autobiz")
        uniagent.unmount_agent("ops_sbx")
        uniagent.unmount_agent("hr_bot")
        uniagent.plugin_config.uniagent_skills_dirs = []
        uniagent.skill_catalog.reload()
