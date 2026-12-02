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
    PlainChunkRenderer,
    TurnContext,
    TurnOutcome,
)


class _ScriptedModel(Model):
    """Deterministic offline SDK Model returning scripted ModelResponses."""

    def __init__(self, responses: list[ModelResponse]) -> None:
        self._responses = list(responses)
        self.calls: int = 0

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
    ops_agent = Agent[TurnContext](
        name="hitl_ops",
        instructions="Restart nodes when approved.",
        model=model,
        tools=[restart_node],
    )

    @uniagent.on_completed(ops_agent)
    async def _on_done(outcome: TurnOutcome[Any], _ctx: TurnContext) -> None:
        completed_outcomes.append(outcome)

    uniagent.bind_resumable("hitl_ops_key", ops_agent)

    # Step 1: Tool requires approval -> paused without executing restart_node.
    first = await uniagent.run(
        ops_agent,
        "restart node-1",
        context=ctx_ops,
        resumable_key="hitl_ops_key",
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
        await uniagent.approve(ap_id, context=ctx_other, allow_cross_session=False, render=False)

    # Step 4: Simulate process restart by clearing memory cache -> bind_resumable recovers it!
    uniagent.approval_service._memory_cache.clear()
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

    # Concurrency reject mode returns False immediately when locked.
    async with uniagent.concurrency_controller.acquire("s_busy", mode="queue") as ok1:
        assert ok1 is True
        async with uniagent.concurrency_controller.acquire("s_busy", mode="reject") as ok2:
            assert ok2 is False
