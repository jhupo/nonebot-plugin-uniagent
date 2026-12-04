from contextlib import AsyncExitStack

import pytest
from nonebot.dependencies import Dependent
from nonebot.matcher import Matcher
from pydantic import TypeAdapter, ValidationError
from test_execution_and_hitl import _DingBot, _DingEvent, _FakeConversation, _FakeSender
from uniperm import PermContext

from uniagent.context import TurnContext, TurnCtx


async def test_nonebot_resolves_turnctx_for_matcher_handler() -> None:
    async def handler(ctx: TurnCtx) -> TurnContext:
        return ctx

    bot = _DingBot()
    event = _DingEvent(
        sender=_FakeSender(id="turnctx_user", staff_id="turnctx_user"),
        conversation=_FakeConversation(id="turnctx_scene"),
    )
    dependent = Dependent.parse(call=handler, allow_types=Matcher.HANDLER_PARAM_TYPES)
    async with AsyncExitStack() as stack:
        values = await dependent.solve(bot=bot, event=event, stack=stack, dependency_cache={})

    ctx = await handler(**values)
    assert isinstance(ctx, TurnContext)
    assert ctx.bot is bot
    assert ctx.event is event
    assert isinstance(ctx.perm, PermContext)
    assert ctx.perm.user_id == "turnctx_user"
    assert ctx.perm.scene_id == "turnctx_scene"


def test_turnctx_requires_a_turncontext_instance() -> None:
    context = TurnContext(session_key="example")
    assert TypeAdapter(TurnContext).validate_python(context) is context

    adapter = TypeAdapter(TurnCtx)
    assert adapter.validate_python(context) is context
    with pytest.raises(ValidationError, match="is_instance_of"):
        adapter.validate_python({"session_key": "example"})


def test_auto_chat_skips_command_start_prefixes(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from nonebot import get_driver

    from uniagent.commands import _not_command

    monkeypatch.setattr(get_driver().config, "command_start", {"/", ""})
    assert not _not_command(SimpleNamespace(get_plaintext=lambda: "/kb --help"))
    assert not _not_command(SimpleNamespace(get_plaintext=lambda: "  /unknown"))
    assert _not_command(SimpleNamespace(get_plaintext=lambda: "hello world"))
