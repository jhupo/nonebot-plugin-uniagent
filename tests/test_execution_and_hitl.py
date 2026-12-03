from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import nonebot
import pytest
from agents import (
    Agent,
    GuardrailFunctionOutput,
    Model,
    ModelResponse,
    RunContextWrapper,
    Usage,
    function_tool,
    input_guardrail,
)
from agents.items import TResponseStreamEvent
from nonebot import require
from nonebot.adapters import Bot, Event
from nonebot.internal.adapter import Adapter
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseOutputText,
    ResponseTextDeltaEvent,
)
from pydantic import BaseModel

require("nonebot_plugin_orm")
require("uniperm")
require("uniagent")

from nonebot_plugin_orm import init_orm

import uniagent
from uniagent import (
    ApprovalAlreadyResolvedError,
    ApprovalScopeDeniedError,
    FileTooLargeError,
    InvalidCommandArgError,
    PlainChunkRenderer,
    StdioMCPForbiddenError,
    TurnContext,
    TurnOutcome,
)
from uniagent.execution import approval_service, concurrency_controller


class _ScriptedModel(Model):
    """Deterministic offline SDK Model returning scripted ModelResponses."""

    def __init__(self, responses: list[ModelResponse]) -> None:
        self._responses = list(responses)
        self.calls: int = 0
        self.last_instructions: str = ""
        self.last_tool_names: list[str] = []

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
        self.calls += 1
        self.last_instructions = str(system_instructions or "")
        self.last_tool_names = [str(getattr(tool, "name", "")) for tool in (tools or ())]
        return self._responses.pop(0)

    def stream_response(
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
    ) -> AsyncIterator[TResponseStreamEvent]:
        resp = self._responses.pop(0)
        self.calls += 1

        async def _iter() -> AsyncIterator[Any]:
            from openai.types.responses import Response, ResponseCompletedEvent

            for idx, item in enumerate(resp.output):
                if isinstance(item, ResponseOutputMessage):
                    for c_idx, part in enumerate(item.content):
                        if isinstance(part, ResponseOutputText) and part.text:
                            yield ResponseTextDeltaEvent(
                                type="response.output_text.delta",
                                content_index=c_idx,
                                delta=part.text,
                                item_id=item.id,
                                logprobs=[],
                                output_index=idx,
                                sequence_number=idx + 1,
                            )

            full_resp = Response(
                id="resp_test",
                created_at=0.0,
                model="fake-model",
                object="response",
                output=resp.output,
                parallel_tool_calls=False,
                tool_choice="auto",
                tools=[],
            )
            yield ResponseCompletedEvent(
                type="response.completed",
                response=full_resp,
                sequence_number=99,
            )

        return _iter()


def _text_resp(text: str) -> ModelResponse:
    msg = ResponseOutputMessage(
        id="msg_1",
        role="assistant",
        status="completed",
        type="message",
        content=[ResponseOutputText(annotations=[], text=text, type="output_text")],
    )
    return ModelResponse(output=[msg], usage=Usage(), response_id="resp_1")


def _tool_call_resp(name: str, args_json: str, call_id: str = "call_1") -> ModelResponse:
    call = ResponseFunctionToolCall(
        id="fc_1",
        call_id=call_id,
        name=name,
        arguments=args_json,
        type="function_call",
        status="completed",
    )
    return ModelResponse(output=[call], usage=Usage(), response_id="resp_tc")


@dataclass
class _FakeSender:
    id: str
    staff_id: str | None = None
    display_name: str | None = None
    identity: str | None = "internal"
    is_admin: bool | None = True


@dataclass
class _FakeConversation:
    id: str
    kind: str = "group"
    name: str | None = "Ops"


class _DingAdapter(Adapter):
    @classmethod
    def get_name(cls) -> str:
        return "dingtalk"

    def __init__(self) -> None:
        super().__init__(nonebot.get_driver())

    async def _call_api(self, bot: Bot, api: str, **data):
        return None


class _DingBot(Bot):
    def __init__(self, *, fail_card: bool = False) -> None:
        super().__init__(_DingAdapter(), "ding1")
        self.sent: list[str] = []
        self.card_updates: list[str] = []
        self.fail_card = fail_card

    async def send(self, event: Event, message, **kwargs):
        if getattr(message, "type", None) == "card":
            if self.fail_card:
                raise RuntimeError("AICard.Instance.Write denied")
            return {"success": True, "result": {"outTrackId": "track_1"}}
        self.sent.append(str(message))
        return {"errcode": 0}

    async def update_card(self, track_id: str, update_id: str, messages: list, *, flow_status: str):
        self.card_updates.append(flow_status)
        return {"success": True}

    async def download_file(self, code: str, *, max_bytes: int = 0) -> bytes:
        return f"bytes:{code}:{max_bytes}".encode()


class _DingEvent(Event):
    sender: _FakeSender
    conversation: _FakeConversation
    msg_id: str = "m1"

    def get_type(self) -> str:
        return "message"

    def get_event_name(self) -> str:
        return "message.group.text"

    def get_event_description(self) -> str:
        return "ding"

    def get_user_id(self) -> str:
        return self.sender.id

    def get_session_id(self) -> str:
        return f"group_{self.conversation.id}_{self.sender.id}"

    def get_message(self):
        return []

    def is_tome(self) -> bool:
        return True


class _OrderReport(BaseModel):
    order_id: str
    severity: str


async def test_run_structured_output_stream_and_reply_formatter() -> None:
    await init_orm()
    bot = _DingBot(fail_card=True)
    ev = _DingEvent(
        sender=_FakeSender(id="alice", staff_id="alice", display_name="Alice"),
        conversation=_FakeConversation(id="cid_ops", kind="group", name="Ops"),
    )
    ctx = await uniagent.resolve_turn_context(bot, ev)

    # 1. Structured output via run() + output_as().
    model_run = _ScriptedModel([_text_resp('{"order_id": "ORD-9", "severity": "high"}')])
    agent_struct = Agent[TurnContext](
        name="report_agent",
        instructions="Return structured report.",
        model=model_run,
        output_type=_OrderReport,
    )
    out = await uniagent.run(agent_struct, "analyze order 9", context=ctx)
    assert out.completed is True
    report = out.output_as(_OrderReport)
    assert report.order_id == "ORD-9" and report.severity == "high"
    assert bot.sent == []  # run() never sends channel messages!

    # 2. stream() exposes TurnStream events + final outcome().
    model_stream = _ScriptedModel([_text_resp("hello streamed")])
    agent_text = Agent[TurnContext](name="chat_agent", instructions="Chat.", model=model_stream)
    ts = uniagent.stream(agent_text, "hi", context=ctx)
    events = [e async for e in ts]
    assert events
    stream_out = await ts.outcome()
    assert stream_out.output == "hello streamed"

    # 3. reply() suppresses raw JSON deltas for structured agents and uses formatter.
    deltas: list[str] = []

    class _SpyRenderer(PlainChunkRenderer):
        async def on_delta(self, delta: str, accumulated: str) -> None:
            deltas.append(delta)
            await super().on_delta(delta, accumulated)

    model_reply = _ScriptedModel([_text_resp('{"order_id": "ORD-10", "severity": "low"}')])
    agent_reply = Agent[TurnContext](
        name="report_reply",
        instructions="Return report.",
        model=model_reply,
        output_type=_OrderReport,
    )
    res_reply = await uniagent.reply(
        agent_reply,
        "check 10",
        context=ctx,
        formatter=lambda r: f"Order {r.order_id} => {r.severity}",
        renderer=_SpyRenderer(ctx),
    )
    assert deltas == []  # raw JSON was suppressed during streaming
    assert res_reply.output_as(_OrderReport).order_id == "ORD-10"
    assert bot.sent == ["Order ORD-10 => low"]  # fell back cleanly when send_card failed!

    # 4. /agent clear clears session history.
    cleared = await uniagent.dispatch_agent(uniagent.agent_alc.parse("/agent clear"), bot, ev)
    assert "Cleared" in cleared


async def test_hitl_approval_resumption_anti_replay_and_guardrail() -> None:
    await init_orm()
    bot = _DingBot(fail_card=True)
    ev_ops = _DingEvent(
        sender=_FakeSender(id="alice", staff_id="alice", display_name="Alice"),
        conversation=_FakeConversation(id="cid_hitl", kind="group", name="Ops"),
    )
    ev_other = _DingEvent(
        sender=_FakeSender(id="bob", staff_id="bob", display_name="Bob"),
        conversation=_FakeConversation(id="cid_other", kind="group", name="Other"),
    )
    ctx_ops = await uniagent.resolve_turn_context(bot, ev_ops)
    ctx_other = await uniagent.resolve_turn_context(bot, ev_other)

    executed: list[str] = []
    completed_outcomes: list[TurnOutcome[Any]] = []

    @function_tool(needs_approval=True)
    async def restart_node(ctx: RunContextWrapper[TurnContext], host: str) -> str:
        who = ctx.context.perm.user_id if ctx.context.perm else "none"
        executed.append(f"{host}:{who}")
        return f"restarted {host}"

    model = _ScriptedModel(
        [
            _tool_call_resp("restart_node", '{"host": "node-1"}'),
            _text_resp("Node node-1 is back online."),
        ]
    )
    ops_agent = uniagent.agent(
        Agent[TurnContext](
            name="hitl_ops",
            instructions="Restart nodes when approved.",
            model=model,
            tools=[restart_node],
        ),
        key="hitl_ops_key",
        routable=False,
        replace=True,
    )

    @uniagent.on_completed(ops_agent)
    async def _on_done(outcome: TurnOutcome[Any], _ctx: TurnContext) -> None:
        completed_outcomes.append(outcome)

    try:
        # Step 1: Tool requires approval -> paused without executing restart_node.
        # No manual resumable_key needed: @uniagent.agent auto-wires cross-restart recovery!
        first = await uniagent.run(
            ops_agent,
            "restart node-1",
            context=ctx_ops,
            use_session=False,
        )
        assert first.status == "approval_required"
        assert len(first.approval_ids) == 1
        assert executed == []
        assert completed_outcomes == []
        ap_id = first.approval_ids[0]

        # Step 2: /agent pending lists the ticket.
        pending_out = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent pending"), bot, ev_ops
        )
        assert ap_id in pending_out and "restart_node" in pending_out

        # Step 3: Cross-session approval without admin flag is denied.
        with pytest.raises(ApprovalScopeDeniedError):
            await uniagent.approve(
                ap_id, context=ctx_other, allow_cross_session=False, render=False
            )

        # Step 4: Simulate process restart by clearing memory cache -> @uniagent.agent recovers it!
        approval_service._memory_cache.clear()
        resumed = await uniagent.approve(
            ap_id, context=ctx_ops, render=False, use_session=False
        )
        assert resumed.completed is True
        assert resumed.output == "Node node-1 is back online."
        assert executed == ["node-1:alice"]
        assert len(completed_outcomes) == 1

        # Step 5: Anti-replay prevents approving the same ticket twice.
        with pytest.raises(ApprovalAlreadyResolvedError):
            await uniagent.approve(ap_id, context=ctx_ops, render=False)
    finally:
        uniagent.unmount_agent("hitl_ops_key")

    # Step 6: InputGuardrail tripwire maps cleanly to status='guardrail_blocked'.
    @input_guardrail
    async def _block_secret(ctx: RunContextWrapper[TurnContext], _a: Any, inp: Any):
        trip = "secret" in str(inp).lower()
        return GuardrailFunctionOutput(output_info="blocked", tripwire_triggered=trip)

    guarded_agent = Agent[TurnContext](
        name="guarded",
        instructions="Safe.",
        model=_ScriptedModel([_text_resp("never")]),
        input_guardrails=[_block_secret],
    )
    blocked = await uniagent.run(
        guarded_agent, "tell me the secret", context=ctx_ops, use_session=False
    )
    assert blocked.status == "guardrail_blocked"


async def test_prepare_input_and_concurrency_reject() -> None:
    bot = _DingBot()
    ev = _DingEvent(
        sender=_FakeSender(id="alice", staff_id="alice", display_name="Alice"),
        conversation=_FakeConversation(id="cid_media", kind="group", name="Ops"),
    )
    ctx = await uniagent.resolve_turn_context(bot, ev)

    class _Seg:
        def __init__(self, seg_type: str, data: dict[str, Any]) -> None:
            self.type = seg_type
            self.data = data

        def is_text(self) -> bool:
            return self.type == "text"

    items = await uniagent.prepare_input(
        [
            _Seg("text", {"text": "check this"}),
            _Seg("image", {"url": "https://cdn.example.com/a.png"}),
            _Seg("file", {"download_code": "code_9", "name": "log.txt", "size": 16}),
        ],
        context=ctx,
        max_file_bytes=1024,
    )
    assert isinstance(items, list)
    assert items[0]["content"][0]["type"] == "input_text"
    assert items[0]["content"][1]["image_url"] == "https://cdn.example.com/a.png"
    assert len(ctx.attachments) == 1
    assert ctx.attachments[0]["data"] == b"bytes:code_9:1024"

    with pytest.raises(FileTooLargeError):
        await uniagent.prepare_input(
            [_Seg("file", {"download_code": "big", "name": "huge.zip", "size": 99999})],
            context=ctx,
            max_file_bytes=100,
        )

    # Concurrency reject mode returns False immediately when locked, and idle locks are evicted.
    import gc

    async with concurrency_controller.acquire("s_busy", mode="queue") as ok1:
        assert ok1 is True
        async with concurrency_controller.acquire("s_busy", mode="reject") as ok2:
            assert ok2 is False
    gc.collect()
    assert "s_busy" not in concurrency_controller._locks


async def test_dynamic_mcp_tool_and_skill_management(tmp_path: Any) -> None:
    await init_orm()
    bot = _DingBot()
    ev_normal = _DingEvent(
        sender=_FakeSender(id="alice", staff_id="alice", display_name="Alice"),
        conversation=_FakeConversation(id="cid_dyn", kind="group", name="DynOps"),
    )
    ev_super = _DingEvent(
        sender=_FakeSender(id="super1", staff_id="super1", display_name="Super"),
        conversation=_FakeConversation(id="cid_dyn", kind="group", name="DynOps"),
    )
    ctx = await uniagent.resolve_turn_context(bot, ev_normal)

    # 1. Dynamic MCP: remote streamable_http allowed; stdio restricted to SUPERUSER.
    out_add = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent mcp add docs streamable_http https://mcp.example.com/mcp"),
        bot,
        ev_normal,
    )
    assert "docs" in out_add

    with pytest.raises(StdioMCPForbiddenError):
        await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent mcp add localfs stdio echo hello"),
            bot,
            ev_normal,
        )

    out_stdio = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent mcp add localfs stdio echo hello"),
        bot,
        ev_super,
    )
    assert "localfs" in out_stdio

    out_dis = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent mcp disable localfs"), bot, ev_super
    )
    assert "disabled" in out_dis

    out_list = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent mcp list"), bot, ev_super
    )
    assert "docs" in out_list and "localfs" in out_list and "disabled" in out_list

    out_rm = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent mcp remove localfs"), bot, ev_super
    )
    assert "Removed" in out_rm
    await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent mcp remove docs"), bot, ev_super
    )

    # 2. Dynamic Tool disable + dynamic HITL approval override without mutating caller's tool.
    @function_tool
    async def safe_ping(host: str) -> str:
        return f"pong:{host}"

    @function_tool
    async def danger_drop(table: str) -> str:
        return f"dropped:{table}"

    model_tools = _ScriptedModel(
        [
            _text_resp("only safe_ping visible"),
            _tool_call_resp("safe_ping", '{"host": "db-1"}', call_id="call_dyn_1"),
            _text_resp("pinged after approval"),
        ]
    )
    agent = Agent[TurnContext](
        name="dyn_agent",
        instructions="Base instructions.",
        model=model_tools,
        tools=[safe_ping, danger_drop],
    )

    await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent tool disable danger_drop"), bot, ev_normal
    )
    out1 = await uniagent.run(agent, "hello", context=ctx, use_session=False)
    assert out1.completed is True
    assert model_tools.last_tool_names == ["safe_ping"]

    # Turn on dynamic approval for safe_ping (which originally has needs_approval=False).
    await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent tool approval safe_ping on"), bot, ev_normal
    )
    out_ap = await uniagent.run(agent, "ping db-1", context=ctx, use_session=False)
    assert out_ap.status == "approval_required"
    assert safe_ping.needs_approval is False  # Original caller tool is never mutated.

    resumed = await uniagent.approve(
        out_ap.approval_ids[0], context=ctx, render=False, use_session=False
    )
    assert resumed.completed is True
    assert resumed.output == "pinged after approval"

    tool_list_out = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent tool list"), bot, ev_normal
    )
    assert "safe_ping" in tool_list_out and "approval=on" in tool_list_out
    assert "danger_drop" in tool_list_out and "enabled=False" in tool_list_out

    # 3. SKILL.md discovery, injection into instructions, and runtime disable.
    skill_dir = tmp_path / "incident-triage"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: incident-triage\ndescription: Standard triage SOP\n---\n"
        "Always check logs first.\n",
        encoding="utf-8",
    )
    uniagent.plugin_config.uniagent_skills_dirs = [str(tmp_path)]
    try:
        reload_out = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent skill reload"), bot, ev_normal
        )
        assert "1" in reload_out

        skill_list = await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent skill list"), bot, ev_normal
        )
        assert "incident-triage" in skill_list and "Standard triage SOP" in skill_list

        model_skill = _ScriptedModel([_text_resp("with skill"), _text_resp("without skill")])
        skill_agent = Agent[TurnContext](
            name="skill_agent",
            instructions="Ops base.",
            model=model_skill,
        )
        await uniagent.run(skill_agent, "help", context=ctx, use_session=False)
        # Progressive disclosure: only index is injected (never full body), plus read_skill tool!
        assert "incident-triage" in model_skill.last_instructions
        assert "Always check logs first." not in model_skill.last_instructions
        assert "read_skill" in model_skill.last_tool_names

        await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent skill disable incident-triage"), bot, ev_normal
        )
        await uniagent.run(skill_agent, "help again", context=ctx, use_session=False)
        assert "incident-triage" not in model_skill.last_instructions
        assert "read_skill" not in model_skill.last_tool_names
    finally:
        uniagent.plugin_config.uniagent_skills_dirs = []
        uniagent.skill_catalog.reload()

    # 4. Bare /agent & parent subcommands return compact tiered help; Literal rejects invalid args.
    assert uniagent.agent_cmd.handlers[-1].call.__name__ == "_on_agent_help"
    help_root = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent"), bot, ev_normal
    )
    help_mcp = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent mcp"), bot, ev_normal
    )
    assert "/agent session <...>" in help_root and "/agent mcp <...>" in help_root
    assert "/agent mcp add" not in help_root
    assert "/agent mcp add" in help_mcp and "/agent session" not in help_mcp

    bad_parse = uniagent.agent_alc.parse("/agent tool approval safe_ping invalid_mode")
    assert bad_parse.matched is False

    # 5. Multi-tool parallel HITL interruption lists ALL tools so nothing is approved silently.
    @function_tool(needs_approval=True)
    async def op_alpha(x: str) -> str:
        return f"alpha:{x}"

    @function_tool(needs_approval=True)
    async def op_beta(y: str) -> str:
        return f"beta:{y}"

    multi_resp = ModelResponse(
        output=[
            ResponseFunctionToolCall(
                id="fc_m1",
                call_id="call_m1",
                name="op_alpha",
                arguments='{"x": "1"}',
                type="function_call",
            ),
            ResponseFunctionToolCall(
                id="fc_m2",
                call_id="call_m2",
                name="op_beta",
                arguments='{"y": "2"}',
                type="function_call",
            ),
        ],
        usage=Usage(),
        response_id="resp_multi",
    )
    multi_agent = Agent[TurnContext](
        name="multi_hitl_agent",
        instructions="Run both.",
        model=_ScriptedModel([multi_resp, _text_resp("both done")]),
        tools=[op_alpha, op_beta],
    )
    multi_out = await uniagent.run(multi_agent, "do both", context=ctx, use_session=False)
    assert multi_out.status == "approval_required"
    assert len(multi_out.approvals) == 1
    summary = multi_out.approvals[0]
    assert "op_alpha" in summary.tool_name and "op_beta" in summary.tool_name
    assert len(summary.tool_args["calls"]) == 2
    resumed_multi = await uniagent.approve(
        summary.approval_id, context=ctx, render=False, use_session=False
    )
    assert resumed_multi.completed is True
    assert resumed_multi.output == "both done"


async def test_session_model_status_and_pending_all() -> None:
    import asyncio

    await init_orm()
    bot = _DingBot()
    ev_user = _DingEvent(
        sender=_FakeSender(id="bob", staff_id="bob", display_name="Bob"),
        conversation=_FakeConversation(id="cid_sess_1", kind="group", name="SessRoom"),
    )
    ev_super = _DingEvent(
        sender=_FakeSender(id="super1", staff_id="super1", display_name="Super"),
        conversation=_FakeConversation(id="cid_sess_2", kind="group", name="AdminRoom"),
    )
    ctx_user = await uniagent.resolve_turn_context(bot, ev_user)

    # 1. Run a turn with session persistence, inspect /agent session info, list, pop, clear.
    agent = Agent[TurnContext](
        name="sess_agent",
        instructions="Echo.",
        model=_ScriptedModel([_text_resp("turn-1"), _text_resp("turn-2")]),
    )
    r1 = await uniagent.run(agent, "hello 1", context=ctx_user)
    assert r1.completed is True

    info_out = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent session info"), bot, ev_user
    )
    assert ctx_user.session_key in info_out and "Messages: 2" in info_out

    list_out = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent session list"), bot, ev_super
    )
    assert ctx_user.session_key in list_out

    pop_out = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent session pop 1"), bot, ev_user
    )
    assert "1" in pop_out

    clear_out = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse(f"/agent session clear {ctx_user.session_key}"), bot, ev_super
    )
    assert ctx_user.session_key in clear_out

    # Non-admin cannot clear another session.
    with pytest.raises(InvalidCommandArgError):
        await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent session clear scene:other:999"), bot, ev_user
        )

    # 2. Session cancel terminates an in-flight turn cleanly.
    started = asyncio.Event()

    async def _slow_turn() -> None:
        async with concurrency_controller.acquire(ctx_user.session_key, mode="queue"):
            started.set()
            await asyncio.sleep(10)

    task = asyncio.create_task(_slow_turn())
    await started.wait()
    cancel_out = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent session cancel"), bot, ev_user
    )
    assert "Cancelled" in cancel_out
    with pytest.raises(asyncio.CancelledError):
        await task

    # 3. Runtime model override (global & session precedence) + reset.
    await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent model set openai/gpt-global --global"), bot, ev_super
    )
    await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent model set deepseek/deepseek-chat"), bot, ev_user
    )
    model_out = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent model list"), bot, ev_user
    )
    assert "deepseek/deepseek-chat" in model_out and "(session)" in model_out

    # Reset session override -> falls back to global override.
    await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent model reset"), bot, ev_user
    )
    model_out2 = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent model list"), bot, ev_user
    )
    assert "openai/gpt-global" in model_out2 and "(global)" in model_out2
    await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent model reset --global"), bot, ev_super
    )

    # 4. /agent status & /agent pending --all.
    @function_tool(needs_approval=True)
    async def guarded_op(tag: str) -> str:
        return tag

    ap_agent = Agent[TurnContext](
        name="ap_all_agent",
        instructions="Call tool.",
        model=_ScriptedModel([_tool_call_resp("guarded_op", '{"tag": "x"}', call_id="c_all")]),
        tools=[guarded_op],
    )
    ap_res = await uniagent.run(ap_agent, "run", context=ctx_user, use_session=False)
    assert ap_res.status == "approval_required"
    ap_id = ap_res.approval_ids[0]

    # Non-admin denied --all.
    with pytest.raises(InvalidCommandArgError):
        await uniagent.dispatch_agent(
            uniagent.agent_alc.parse("/agent pending --all"), bot, ev_user
        )

    # Admin in another room sees cross-session pending ticket via --all.
    all_pending = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent pending --all"), bot, ev_super
    )
    assert ap_id in all_pending and ctx_user.session_key in all_pending

    status_out = await uniagent.dispatch_agent(
        uniagent.agent_alc.parse("/agent status"), bot, ev_super
    )
    assert "UniAgent Runtime Status" in status_out and "Pending approvals:" in status_out
