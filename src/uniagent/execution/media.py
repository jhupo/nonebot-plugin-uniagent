import base64
import mimetypes
from pathlib import Path
from typing import Any

from agents.items import ToolCallOutputItem
from agents.result import RunResultBase

from ..config import plugin_config
from ..context import TurnContext, is_group_context, sender_label
from ..exceptions import FileTooLargeError
from ..types import OutputArtifact


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def split_utf8_chunks(text: str, max_bytes: int = 3500) -> list[str]:
    """Split long replies into UTF-8 byte-bounded chunks preserving paragraph/line boundaries."""
    if not text:
        return [""]
    if max_bytes <= 0 or _utf8_len(text) <= max_bytes:
        return [text]

    parts: list[str] = []
    cur = ""
    for para in text.split("\n\n"):
        sep = "\n\n" if cur else ""
        candidate = f"{cur}{sep}{para}"
        if _utf8_len(candidate) <= max_bytes:
            cur = candidate
            continue
        if cur:
            parts.append(cur)
            cur = ""
        if _utf8_len(para) <= max_bytes:
            cur = para
            continue
        for line in para.split("\n"):
            l_sep = "\n" if cur else ""
            if _utf8_len(f"{cur}{l_sep}{line}") <= max_bytes:
                cur = f"{cur}{l_sep}{line}"
            else:
                if cur:
                    parts.append(cur)
                    cur = ""
                buf = ""
                for ch in line:
                    if _utf8_len(buf + ch) > max_bytes and buf:
                        parts.append(buf)
                        buf = ch
                    else:
                        buf += ch
                cur = buf
    if cur:
        parts.append(cur)
    return parts or [text]


async def _download_segment_bytes(
    data: dict[str, Any],
    context: TurnContext | None,
    max_bytes: int,
) -> bytes | None:
    raw = data.get("raw") or data.get("content")
    if isinstance(raw, bytes):
        if max_bytes > 0 and len(raw) > max_bytes:
            raise FileTooLargeError(len(raw), max_bytes)
        return raw

    path_val = data.get("path")
    if isinstance(path_val, (str, Path)) and Path(path_val).is_file():
        p = Path(path_val)
        size = p.stat().st_size
        if max_bytes > 0 and size > max_bytes:
            raise FileTooLargeError(size, max_bytes)
        return p.read_bytes()

    code = data.get("download_code") or data.get("id")
    size_hint = data.get("size")
    if isinstance(size_hint, int) and max_bytes > 0 and size_hint > max_bytes:
        raise FileTooLargeError(size_hint, max_bytes)

    bot = context.bot if context else None
    if isinstance(code, str) and code.strip() and bot is not None and hasattr(bot, "download_file"):
        return await bot.download_file(code.strip(), max_bytes=max_bytes)  # type: ignore[attr-defined]
    return None


def should_tag_group_sender(context: TurnContext | None, explicit: bool | None = None) -> bool:
    if explicit is not None:
        return explicit and is_group_context(context)
    return (
        plugin_config.uniagent_tag_group_sender
        and plugin_config.uniagent_session_isolation == "scene"
        and is_group_context(context)
    )


def format_sender_tag(context: TurnContext | None) -> str:
    return f"[Sender: {sender_label(context)}] "


def merge_inputs(inputs: list[Any]) -> Any:
    """Merge multiple text or multimodal SDK input payloads in chronological order."""
    if not inputs:
        return ""
    if len(inputs) == 1:
        return inputs[0]

    has_multimodal = any(isinstance(item, list) for item in inputs)
    if not has_multimodal:
        lines = [f"[Message {idx}] {str(item)}" for idx, item in enumerate(inputs, start=1)]
        return "\n".join(lines)

    merged_content: list[dict[str, Any]] = []
    for idx, item in enumerate(inputs, start=1):
        if isinstance(item, str):
            merged_content.append({"type": "input_text", "text": f"[Message {idx}] {item}"})
        elif isinstance(item, list):
            for entry in item:
                if isinstance(entry, dict) and isinstance(entry.get("content"), list):
                    for part in entry["content"]:
                        if isinstance(part, dict) and part.get("type") == "input_text":
                            txt = str(part.get("text") or "")
                            merged_content.append(
                                {"type": "input_text", "text": f"[Message {idx}] {txt}"}
                            )
                        elif isinstance(part, dict):
                            merged_content.append(part)
        else:
            merged_content.append({"type": "input_text", "text": f"[Message {idx}] {item!s}"})
    return [{"role": "user", "content": merged_content}]


async def prepare_input(
    source: Any,
    *,
    context: TurnContext | None = None,
    max_file_bytes: int | None = None,
    tag_sender: bool | None = None,
) -> str | list[dict[str, Any]]:
    """Convert text, UniMessage, or adapter Message into SDK input items with attachment guard."""
    prefix = format_sender_tag(context) if should_tag_group_sender(context, tag_sender) else ""
    if isinstance(source, str):
        return f"{prefix}{source}" if prefix and source else source

    limit = plugin_config.uniagent_max_file_bytes if max_file_bytes is None else max_file_bytes
    text_parts: list[str] = []
    content_items: list[dict[str, Any]] = []

    if not hasattr(source, "__iter__"):
        raw_str = str(source)
        return f"{prefix}{raw_str}" if prefix and raw_str else raw_str

    for seg in source:
        seg_type = str(getattr(seg, "type", "")).lower()
        seg_data = dict(getattr(seg, "data", None) or {})

        if seg_type == "text" or (hasattr(seg, "is_text") and seg.is_text()):
            txt = str(seg_data.get("text") or str(seg))
            if txt:
                text_parts.append(txt)
            continue

        if seg_type == "image":
            url = seg_data.get("url")
            if isinstance(url, str) and url.startswith(("https://", "http://", "data:")):
                content_items.append({"type": "input_image", "image_url": url})
            else:
                img_bytes = await _download_segment_bytes(seg_data, context, limit)
                if img_bytes:
                    name = str(seg_data.get("name") or "image.png")
                    mime = mimetypes.guess_type(name)[0] or "image/png"
                    b64 = base64.b64encode(img_bytes).decode("ascii")
                    content_items.append(
                        {"type": "input_image", "image_url": f"data:{mime};base64,{b64}"}
                    )
            continue

        if seg_type in ("file", "audio", "video"):
            name = str(seg_data.get("name") or f"attachment.{seg_type}")
            raw_bytes = await _download_segment_bytes(seg_data, context, limit)
            if context is not None:
                context.attachments.append(
                    {
                        "kind": seg_type,
                        "name": name,
                        "size": len(raw_bytes) if raw_bytes is not None else seg_data.get("size"),
                        "data": raw_bytes,
                        "url": seg_data.get("url"),
                        "download_code": seg_data.get("download_code") or seg_data.get("id"),
                    }
                )
            text_parts.append(f"[Attached {seg_type}: {name}]")

    merged_text = "\n".join(part for part in text_parts if part).strip()
    if prefix and merged_text:
        merged_text = f"{prefix}{merged_text}"
    if not content_items:
        return merged_text

    if merged_text:
        content_items.insert(0, {"type": "input_text", "text": merged_text})
    return [{"role": "user", "content": content_items}]


def extract_artifacts(result: RunResultBase | None) -> list[OutputArtifact]:
    """Extract ToolOutputImage and ToolOutputFileContent artifacts from SDK RunResult items."""
    if result is None:
        return []
    artifacts: list[OutputArtifact] = []
    for item in getattr(result, "new_items", ()):
        if not isinstance(item, ToolCallOutputItem):
            continue
        outputs = item.output if isinstance(item.output, list) else [item.output]
        for out in outputs:
            if isinstance(out, dict):
                out_type = out.get("type")
                if out_type == "image":
                    url = out.get("image_url")
                    if isinstance(url, str) and url:
                        artifacts.append(OutputArtifact(kind="image", name="image.png", url=url))
                elif out_type == "file":
                    fname = str(out.get("filename") or "output.bin")
                    fdata = out.get("file_data")
                    furl = out.get("file_url")
                    raw = base64.b64decode(fdata) if isinstance(fdata, str) and fdata else None
                    if raw is not None or isinstance(furl, str):
                        artifacts.append(
                            OutputArtifact(
                                kind="file",
                                name=fname,
                                data=raw,
                                url=furl if isinstance(furl, str) else None,
                            )
                        )
            else:
                cls_name = type(out).__name__
                if cls_name == "ToolOutputImage":
                    url = getattr(out, "image_url", None)
                    if isinstance(url, str) and url:
                        artifacts.append(OutputArtifact(kind="image", name="image.png", url=url))
                elif cls_name == "ToolOutputFileContent":
                    fname = str(getattr(out, "filename", None) or "output.bin")
                    fdata = getattr(out, "file_data", None)
                    furl = getattr(out, "file_url", None)
                    raw = base64.b64decode(fdata) if isinstance(fdata, str) and fdata else None
                    if raw is not None or isinstance(furl, str):
                        artifacts.append(
                            OutputArtifact(
                                kind="file",
                                name=fname,
                                data=raw,
                                url=furl if isinstance(furl, str) else None,
                            )
                        )
    return artifacts
