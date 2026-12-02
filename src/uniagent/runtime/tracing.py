from agents import (
    TracingProcessor,
    add_trace_processor,
    set_tracing_disabled,
    set_tracing_export_api_key,
)

from ..config import Settings, settings


def configure_tracing(cfg: Settings | None = None) -> None:
    """Apply positive-boolean TracingSettings to the OpenAI Agents SDK."""
    effective = cfg or settings
    set_tracing_disabled(not effective.tracing.enabled)
    if effective.tracing.api_key is not None:
        set_tracing_export_api_key(effective.tracing.api_key.get_secret_value())


def register_trace_processor(processor: TracingProcessor) -> None:
    """Attach an external SDK TracingProcessor (e.g., Langfuse, Logfire, OTLP)."""
    add_trace_processor(processor)
