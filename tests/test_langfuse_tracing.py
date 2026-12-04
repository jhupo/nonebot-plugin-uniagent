import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock, Mock

import pytest
from nonebot import get_driver, get_plugin_config
from nonebot.config import Config as NoneBotConfig
from pydantic import SecretStr

import uniagent
from uniagent.config import Config
from uniagent.runtime import providers

_INSTRUMENTATION = "openinference.instrumentation.openai_agents"


@pytest.fixture
def tracing_stubs(monkeypatch: pytest.MonkeyPatch) -> Mock:
    calls = Mock()
    langfuse = ModuleType("langfuse")
    langfuse.Langfuse = calls.Langfuse
    instrumentation = ModuleType(_INSTRUMENTATION)
    instrumentation.OpenAIAgentsInstrumentor = calls.OpenAIAgentsInstrumentor
    monkeypatch.setitem(sys.modules, "langfuse", langfuse)
    monkeypatch.setitem(sys.modules, _INSTRUMENTATION, instrumentation)
    monkeypatch.setattr(providers, "_langfuse_flushers", [])
    monkeypatch.setattr(providers, "set_tracing_disabled", calls.set_disabled)
    monkeypatch.setattr(providers, "set_tracing_export_api_key", calls.set_export_key)
    monkeypatch.setattr(providers, "logger", calls.logger)
    return calls


def test_nonebot_dotenv_configures_langfuse(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tracing_stubs: Mock
) -> None:
    dotenv = tmp_path / ".env"
    settings = {
        "UNIAGENT_TRACING": "true",
        "LANGFUSE_PUBLIC_KEY": "pk-test",
        "LANGFUSE_SECRET_KEY": "sk-test",
        "LANGFUSE_BASE_URL": "https://langfuse.example",
    }
    for name in settings:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("UNIAGENT_TRACING_API_KEY", raising=False)
    dotenv.write_text(
        "\n".join(f"{key}={value}" for key, value in settings.items()), encoding="ascii"
    )
    monkeypatch.setattr(get_driver(), "config", NoneBotConfig(_env_file=dotenv))
    cfg = get_plugin_config(Config)

    assert isinstance(cfg.langfuse_public_key, SecretStr)
    assert isinstance(cfg.langfuse_secret_key, SecretStr)
    providers.configure_tracing(cfg)
    providers.configure_tracing(cfg)

    tracing_stubs.Langfuse.assert_called_once_with(
        public_key="pk-test", secret_key="sk-test", host="https://langfuse.example"
    )
    tracing_stubs.OpenAIAgentsInstrumentor.return_value.instrument.assert_called_once_with(
        exclusive_processor=True
    )
    tracing_stubs.set_disabled.assert_called_with(False)
    tracing_stubs.set_export_key.assert_not_called()
    tracing_stubs.logger.warning.assert_not_called()


def test_explicit_openai_key_keeps_sdk_exporter(tracing_stubs: Mock) -> None:
    cfg = Config(
        langfuse_public_key="pk-test",
        langfuse_secret_key="sk-test",
        uniagent_tracing_api_key="openai-test",
    )

    providers.configure_tracing(cfg)

    tracing_stubs.set_export_key.assert_called_once_with("openai-test")
    tracing_stubs.Langfuse.assert_called_once_with(
        public_key="pk-test", secret_key="sk-test", host=None
    )
    tracing_stubs.OpenAIAgentsInstrumentor.return_value.instrument.assert_called_once_with(
        exclusive_processor=False
    )


def test_instrumentor_without_exclusive_keyword_still_initializes(tracing_stubs: Mock) -> None:
    def instrument() -> None:
        tracing_stubs.legacy_instrument()

    tracing_stubs.OpenAIAgentsInstrumentor.return_value.instrument = instrument
    providers.configure_tracing(
        Config(langfuse_public_key="pk-test", langfuse_secret_key="sk-test")
    )
    providers._flush_langfuse()

    tracing_stubs.legacy_instrument.assert_called_once_with()
    tracing_stubs.Langfuse.return_value.flush.assert_called_once_with()
    tracing_stubs.logger.warning.assert_not_called()


def test_langfuse_base_url_constructor(
    monkeypatch: pytest.MonkeyPatch, tracing_stubs: Mock
) -> None:
    def langfuse(*, public_key: str, secret_key: str, base_url: str) -> Mock:
        return tracing_stubs.Langfuse(
            public_key=public_key, secret_key=secret_key, base_url=base_url
        )

    monkeypatch.setattr(sys.modules["langfuse"], "Langfuse", langfuse)
    providers.configure_tracing(
        Config(
            langfuse_public_key="pk-test",
            langfuse_secret_key="sk-test",
            langfuse_base_url="https://langfuse.example",
        )
    )

    tracing_stubs.Langfuse.assert_called_once_with(
        public_key="pk-test", secret_key="sk-test", base_url="https://langfuse.example"
    )


def test_empty_openai_key_still_uses_langfuse_only(tracing_stubs: Mock) -> None:
    providers.configure_tracing(
        Config(
            langfuse_public_key="pk-test",
            langfuse_secret_key="sk-test",
            uniagent_tracing_api_key="",
        )
    )

    tracing_stubs.OpenAIAgentsInstrumentor.return_value.instrument.assert_called_once_with(
        exclusive_processor=True
    )


@pytest.mark.parametrize(
    ("enabled", "public_key", "secret_key"),
    [
        (True, None, None),
        (True, None, "sk-test"),
        (True, "pk-test", None),
        (True, "pk-test", " "),
        (False, "pk-test", "sk-test"),
    ],
)
def test_langfuse_is_skipped_without_enabled_tracing_and_both_keys(
    tracing_stubs: Mock, enabled: bool, public_key: str | None, secret_key: str | None
) -> None:
    providers.configure_tracing(
        Config(
            uniagent_tracing=enabled, langfuse_public_key=public_key, langfuse_secret_key=secret_key
        )
    )

    tracing_stubs.set_disabled.assert_called_once_with(not enabled)
    tracing_stubs.Langfuse.assert_not_called()
    tracing_stubs.OpenAIAgentsInstrumentor.assert_not_called()
    tracing_stubs.logger.warning.assert_not_called()


@pytest.mark.parametrize("missing_package", ["langfuse", _INSTRUMENTATION])
def test_missing_optional_package_warns_and_keeps_sdk_tracing(
    monkeypatch: pytest.MonkeyPatch, tracing_stubs: Mock, missing_package: str
) -> None:
    monkeypatch.setitem(sys.modules, missing_package, None)

    providers.configure_tracing(
        Config(langfuse_public_key="pk-test", langfuse_secret_key="sk-test")
    )

    tracing_stubs.set_disabled.assert_called_once_with(False)
    tracing_stubs.Langfuse.assert_not_called()
    tracing_stubs.OpenAIAgentsInstrumentor.assert_not_called()
    tracing_stubs.logger.warning.assert_called_once()
    assert "nonebot-plugin-uniagent[langfuse]" in tracing_stubs.logger.warning.call_args.args[0]


def test_setup_failure_warns_without_credentials(tracing_stubs: Mock) -> None:
    tracing_stubs.Langfuse.side_effect = ValueError("sk-test")

    providers.configure_tracing(
        Config(langfuse_public_key="pk-test", langfuse_secret_key="sk-test")
    )

    tracing_stubs.OpenAIAgentsInstrumentor.assert_not_called()
    tracing_stubs.logger.warning.assert_called_once()
    assert "sk-test" not in tracing_stubs.logger.warning.call_args.args[0]


async def test_nonebot_shutdown_flushes_langfuse(
    monkeypatch: pytest.MonkeyPatch, tracing_stubs: Mock
) -> None:
    monkeypatch.setattr(uniagent.mcp_registry, "shutdown", AsyncMock())
    monkeypatch.setattr(uniagent.sandbox_store, "shutdown_all", AsyncMock())
    providers.configure_tracing(
        Config(langfuse_public_key="pk-test", langfuse_secret_key="sk-test")
    )

    await uniagent._on_shutdown()

    tracing_stubs.Langfuse.return_value.flush.assert_called_once_with()
