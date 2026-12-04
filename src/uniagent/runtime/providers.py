from collections.abc import Callable
from inspect import Parameter, signature
from threading import Lock
from typing import Any

from agents import (
    AsyncOpenAI,
    ModelProvider,
    ModelSettings,
    MultiProvider,
    OpenAIProvider,
    RunConfig,
    TracingProcessor,
    add_trace_processor,
    set_tracing_disabled,
    set_tracing_export_api_key,
)
from agents.models.multi_provider import MultiProviderMap
from nonebot import logger
from nonebot_plugin_orm import get_session
from openai.types.shared import Reasoning
from sqlalchemy import delete, select

from ..config import Config, ProviderProfile, plugin_config
from ..context import TurnContext
from ..models import ModelOverrideRecord, utcnow
from ._store import GLOBAL_SCOPE, load_scoped_rows

_langfuse_lock = Lock()
_langfuse_flushers: list[Callable[[], None]] = []


def _configure_langfuse(cfg: Config, *, exclusive: bool) -> None:
    if cfg.langfuse_public_key is None or cfg.langfuse_secret_key is None:
        return
    public_key = cfg.langfuse_public_key.get_secret_value()
    secret_key = cfg.langfuse_secret_key.get_secret_value()
    if not public_key.strip() or not secret_key.strip():
        return

    with _langfuse_lock:
        if _langfuse_flushers:
            return
        try:
            from langfuse import Langfuse
            from openinference.instrumentation.openai_agents import OpenAIAgentsInstrumentor

            parameters = signature(Langfuse).parameters
            endpoint_name = (
                "base_url" if "host" not in parameters and "base_url" in parameters else "host"
            )
            client = Langfuse(
                public_key=public_key,
                secret_key=secret_key,
                **{endpoint_name: cfg.langfuse_base_url},
            )
            instrument = OpenAIAgentsInstrumentor().instrument
            parameters = signature(instrument).parameters
            # OpenTelemetry forwards **kwargs to the OpenInference implementation.
            if "exclusive_processor" in parameters or any(
                param.kind is Parameter.VAR_KEYWORD for param in parameters.values()
            ):
                instrument(exclusive_processor=exclusive)
            else:
                instrument()
        except ImportError:
            logger.warning(
                "[uniagent] Langfuse tracing is unavailable. "
                "Install nonebot-plugin-uniagent[langfuse]."
            )
        except Exception as exc:
            logger.warning(f"[uniagent] Langfuse tracing setup failed ({type(exc).__name__}).")
        else:
            _langfuse_flushers.append(client.flush)


def _flush_langfuse() -> None:
    with _langfuse_lock:
        flushers = tuple(_langfuse_flushers)
    for flush in flushers:
        try:
            flush()
        except Exception as exc:
            logger.warning(f"[uniagent] Langfuse trace flush failed ({type(exc).__name__}).")


def configure_tracing(cfg: Config | None = None) -> None:
    """Configure SDK tracing and initialize optional Langfuse instrumentation."""
    effective = cfg or plugin_config
    set_tracing_disabled(not effective.uniagent_tracing)
    api_key = effective.uniagent_tracing_api_key
    export_key = api_key.get_secret_value() if api_key is not None else None
    if export_key is not None:
        set_tracing_export_api_key(export_key)
    if effective.uniagent_tracing:
        _configure_langfuse(effective, exclusive=not (export_key or "").strip())


def register_trace_processor(processor: TracingProcessor) -> None:
    """Attach an external SDK TracingProcessor (e.g., Langfuse, Logfire, OTLP)."""
    add_trace_processor(processor)


def _create_provider(profile: ProviderProfile) -> ModelProvider:
    api_key = profile.api_key.get_secret_value() if profile.api_key else None
    if profile.kind in ("openai", "chat_completions"):
        client = (
            AsyncOpenAI(
                api_key=api_key,
                base_url=profile.base_url,
                default_headers=profile.headers or None,
            )
            if profile.headers
            else None
        )
        return OpenAIProvider(
            api_key=None if client else api_key,
            base_url=None if client else profile.base_url,
            openai_client=client,
            use_responses=(profile.kind == "openai"),
            use_responses_websocket=(
                profile.use_responses_websocket if profile.kind == "openai" else False
            ),
        )

    if profile.kind == "litellm":
        from agents.extensions.models.litellm_provider import LitellmProvider

        return LitellmProvider()

    if profile.kind == "any_llm":
        from agents.extensions.models.any_llm_provider import AnyLLMProvider

        return AnyLLMProvider()

    raise ValueError(f"Unsupported provider kind: {profile.kind}")


class ProviderRegistry:
    """Assemble and expose an SDK MultiProvider from Config and custom registrations."""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._custom: dict[str, ModelProvider] = {}
        self._cached: MultiProvider | None = None

    def register(self, prefix: str, provider: ModelProvider) -> None:
        clean = prefix.strip().lower()
        if not clean:
            raise ValueError("Provider prefix must be non-empty.")
        self._custom[clean] = provider
        self._cached = None

    def list_provider_prefixes(self) -> list[str]:
        return sorted(set(self._cfg.uniagent_providers.keys()) | set(self._custom.keys()))

    def get_multi_provider(self) -> MultiProvider:
        if self._cached is not None:
            return self._cached

        pmap = MultiProviderMap()
        default_profile = self._cfg.uniagent_providers.get("default")

        for name, profile in self._cfg.uniagent_providers.items():
            if name != "default":
                pmap.add_provider(name, _create_provider(profile))

        for prefix, provider in self._custom.items():
            pmap.add_provider(prefix, provider)

        default_key = (
            default_profile.api_key.get_secret_value()
            if default_profile and default_profile.api_key
            else None
        )
        default_base = default_profile.base_url if default_profile else None
        default_use_responses = (
            False
            if default_profile and default_profile.kind == "chat_completions"
            else None
        )
        default_ws = default_profile.use_responses_websocket if default_profile else False

        self._cached = MultiProvider(
            provider_map=pmap,
            openai_api_key=default_key,
            openai_base_url=default_base,
            openai_use_responses=default_use_responses,
            openai_use_responses_websocket=default_ws,
        )
        return self._cached

    def make_run_config(
        self,
        *,
        context: TurnContext | None = None,
        workflow_name: str = "uniagent",
        model: str | None = None,
        sandbox: Any = None,
        overrides: RunConfig | dict[str, Any] | None = None,
    ) -> RunConfig:
        if isinstance(overrides, RunConfig):
            return overrides

        extra = dict(overrides) if isinstance(overrides, dict) else {}
        effort = self._cfg.uniagent_reasoning_effort
        if effort is not None:
            default_settings = ModelSettings(reasoning=Reasoning(effort=effort))
            extra["model_settings"] = default_settings.resolve(extra.get("model_settings"))

        trace_meta: dict[str, Any] = {}
        group_id: str | None = None
        if context is not None:
            group_id = context.session_key
            if context.perm is not None:
                trace_meta["user_id"] = context.perm.user_id or ""
                trace_meta["scene_id"] = context.perm.scene_id or ""
                trace_meta["scope"] = context.perm.scope or ""
        if "trace_metadata" in extra and isinstance(extra["trace_metadata"], dict):
            trace_meta.update(extra.pop("trace_metadata"))

        return RunConfig(
            model=extra.pop("model", model or self._cfg.uniagent_model),
            model_provider=extra.pop("model_provider", self.get_multi_provider()),
            tracing_disabled=extra.pop("tracing_disabled", not self._cfg.uniagent_tracing),
            trace_include_sensitive_data=extra.pop(
                "trace_include_sensitive_data",
                self._cfg.uniagent_tracing_sensitive_data,
            ),
            workflow_name=extra.pop("workflow_name", workflow_name),
            group_id=extra.pop("group_id", group_id),
            trace_metadata=trace_meta or None,
            sandbox=extra.pop("sandbox", sandbox),
            **extra,
        )


provider_registry = ProviderRegistry(plugin_config)


def register_provider(prefix: str, provider: ModelProvider) -> None:
    """Register a custom SDK ModelProvider under `prefix` inside MultiProvider."""
    provider_registry.register(prefix, provider)


async def set_model_override(scope_key: str, model_name: str) -> str:
    """Set a runtime model override for `scope_key` (session_key or GLOBAL_SCOPE)."""
    clean = model_name.strip()
    async with get_session() as sess:
        row = await sess.scalar(
            select(ModelOverrideRecord).where(ModelOverrideRecord.scope_key == scope_key)
        )
        if row is None:
            sess.add(
                ModelOverrideRecord(
                    scope_key=scope_key,
                    model_name=clean,
                    updated_at=utcnow(),
                )
            )
        else:
            row.model_name = clean
            row.updated_at = utcnow()
        await sess.commit()
    return clean


async def clear_model_override(scope_key: str) -> bool:
    """Clear a runtime model override for `scope_key`."""
    async with get_session() as sess:
        res = await sess.execute(
            delete(ModelOverrideRecord).where(ModelOverrideRecord.scope_key == scope_key)
        )
        await sess.commit()
        return bool(res.rowcount)


async def resolve_model(session_key: str) -> tuple[str | None, str]:
    """Resolve effective model name and source ('session'|'global'|'config'|'default')."""
    rows = await load_scoped_rows(ModelOverrideRecord, session_key)
    by_scope = {row.scope_key: row.model_name for row in rows}
    if session_key in by_scope:
        return by_scope[session_key], "session"
    if GLOBAL_SCOPE in by_scope:
        return by_scope[GLOBAL_SCOPE], "global"
    if plugin_config.uniagent_model:
        return plugin_config.uniagent_model, "config"
    return None, "default"


async def list_model_overrides() -> list[tuple[str, str]]:
    """List all persisted model overrides."""
    async with get_session() as sess:
        rows = list(
            (
                await sess.scalars(
                    select(ModelOverrideRecord).order_by(ModelOverrideRecord.scope_key)
                )
            ).all()
        )
    return [(r.scope_key, r.model_name) for r in rows]
