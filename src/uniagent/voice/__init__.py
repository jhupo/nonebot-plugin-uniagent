from typing import Any

from agents import AgentBase


def create_voice_pipeline(agent: AgentBase[Any], **kwargs: Any) -> Any:
    """Create an SDK VoicePipeline wrapping `agent` (requires optional [voice] extra)."""
    try:
        from agents.voice import SingleAgentVoiceWorkflow, VoicePipeline
    except ImportError as exc:
        raise RuntimeError(
            "Voice features require the optional extra: "
            "pip install 'nonebot-plugin-uniagent[voice]'"
        ) from exc
    return VoicePipeline(workflow=SingleAgentVoiceWorkflow(agent), **kwargs)


__all__ = ["create_voice_pipeline"]
