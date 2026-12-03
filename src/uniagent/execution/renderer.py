import json
from collections.abc import Callable
from typing import Any, Protocol, TypeVar, overload

from nonebot import logger
from pydantic import BaseModel

from ..config import plugin_config
from ..context import TurnContext
from ..i18n import t
from ..types import ApprovalSummary, OutputArtifact, TurnOutcome
from .media import split_utf8_chunks


def format_default_output(output: Any) -> str:
    """Format str or structured Pydantic/dict output into readable text/Markdown."""
    if output is None:
        return ""
    if isinstance(output, str):
        return output
    if isinstance(output, BaseModel):
        return f"```json\n{output.model_dump_json(indent=2)}\n```"
    if isinstance(output, (dict, list)):
        return f"```json\n{json.dumps(output, ensure_ascii=False, indent=2)}\n```"
    return str(output)


class StreamRenderer(Protocol):
    """Adapter-agnostic lifecycle protocol driven by uniagent.reply()."""

    async def on_start(self, ctx: TurnContext) -> None: ...

    async def on_delta(self, delta: str, accumulated: str) -> None: ...

    async def on_status(self, text: str) -> None: ...

    async def on_approval(self, items: list[ApprovalSummary]) -> None: ...

    async def on_artifacts(self, artifacts: list[OutputArtifact]) -> None: ...

    async def on_finish(self, content: Any, outcome: TurnOutcome[Any]) -> None: ...

    async def on_error(self, message: str) -> None: ...


class PlainChunkRenderer:
    """Universal adapter-agnostic renderer using UTF-8 chunked text and uniseg attachments."""

    def __init__(self, ctx: TurnContext) -> None:
        self.ctx = ctx

    async def _send_text(self, text: str) -> None:
        if not text or self.ctx.bot is None or self.ctx.event is None:
            return
        chunks = split_utf8_chunks(text, max_bytes=plugin_config.uniagent_reply_max_bytes)
        for chunk in chunks:
            await self.ctx.bot.send(self.ctx.event, chunk)

    async def on_start(self, ctx: TurnContext) -> None:
        self.ctx = ctx

    async def on_delta(self, delta: str, accumulated: str) -> None:
        return None

    async def on_status(self, text: str) -> None:
        return None

    async def on_approval(self, items: list[ApprovalSummary]) -> None:
        lines = [
            t(
                "reply.approval_prompt",
                id=item.approval_id,
                kind=item.item_kind,
                tool=item.tool_name,
                args=json.dumps(item.tool_args, ensure_ascii=False),
            )
            for item in items
        ]
        await self._send_text("\n\n".join(lines))

    async def on_artifacts(self, artifacts: list[OutputArtifact]) -> None:
        if not artifacts or self.ctx.bot is None or self.ctx.event is None:
            return
        from nonebot_plugin_alconna.uniseg import File, Image, UniMessage

        for art in artifacts:
            try:
                if art.kind == "image":
                    seg: Any = Image(raw=art.data, path=art.path, url=art.url, name=art.name)
                else:
                    seg = File(raw=art.data, path=art.path, url=art.url, name=art.name)
                await UniMessage(seg).send(target=self.ctx.event, bot=self.ctx.bot)
            except ValueError as exc:
                logger.warning(f"[uniagent] artifact '{art.name}' rejected: {exc}")
                size = len(art.data) if art.data else 0
                await self._send_text(t("reply.artifact_too_large", name=art.name, size=size))
            except Exception as exc:
                logger.warning(f"[uniagent] failed to send artifact '{art.name}': {exc}")

    async def on_finish(self, content: Any, outcome: TurnOutcome[Any]) -> None:
        if content is None:
            return
        if isinstance(content, str):
            await self._send_text(content)
        elif self.ctx.bot is not None and self.ctx.event is not None:
            await self.ctx.bot.send(self.ctx.event, content)

    async def on_error(self, message: str) -> None:
        await self._send_text(message)


RendererFactory = Callable[[TurnContext], StreamRenderer]


class RendererRegistry:
    """Resolve StreamRenderer instances; host apps can register custom platform renderers."""

    def __init__(self) -> None:
        self._factories: dict[str, RendererFactory] = {}

    def register(self, adapter_name: str, factory: RendererFactory) -> None:
        self._factories[adapter_name.strip().lower()] = factory

    def unregister(self, adapter_name: str) -> None:
        self._factories.pop(adapter_name.strip().lower(), None)

    def resolve(self, ctx: TurnContext) -> StreamRenderer:
        if ctx.bot is not None:
            name = ctx.bot.adapter.get_name().lower()
            factory = self._factories.get(name)
            if factory is not None:
                return factory(ctx)
        return PlainChunkRenderer(ctx)


renderer_registry = RendererRegistry()

TRenderer = TypeVar("TRenderer", bound=RendererFactory)


@overload
def renderer(adapter_name: str, factory: TRenderer) -> TRenderer: ...


@overload
def renderer(adapter_name: str, factory: None = None) -> Callable[[TRenderer], TRenderer]: ...


def renderer(adapter_name: str, factory: TRenderer | None = None) -> Any:
    """Register a StreamRenderer for an adapter (decorator `@uniagent.renderer(name)` or call)."""

    def _register(target: TRenderer) -> TRenderer:
        renderer_registry.register(adapter_name, target)
        return target

    if factory is not None:
        return _register(factory)
    return _register
