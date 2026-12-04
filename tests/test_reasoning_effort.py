from pathlib import Path

import pytest
from agents import ModelSettings, RunConfig
from nonebot import get_driver, get_plugin_config
from nonebot.config import Config as NoneBotConfig
from openai.types.shared import Reasoning, ReasoningEffort

from uniagent.config import Config
from uniagent.runtime.providers import ProviderRegistry


@pytest.mark.parametrize(
    ("value", "expected"), [("high", "high"), ("", None), ('"   "', None), ('" high "', "high")]
)
def test_reasoning_effort_from_nonebot_dotenv(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    value: str,
    expected: ReasoningEffort | None,
) -> None:
    monkeypatch.delenv("UNIAGENT_REASONING_EFFORT", raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"UNIAGENT_REASONING_EFFORT={value}\n", encoding="ascii")
    monkeypatch.setattr(get_driver(), "config", NoneBotConfig(_env_file=dotenv))

    assert get_plugin_config(Config).uniagent_reasoning_effort == expected


@pytest.mark.parametrize("overrides", [None, {"model_settings": None}])
def test_configured_effort_supplies_default_model_settings(overrides: dict | None) -> None:
    registry = ProviderRegistry(Config(uniagent_reasoning_effort="high"))

    run_config = registry.make_run_config(overrides=overrides)

    assert run_config.model_settings == ModelSettings(reasoning=Reasoning(effort="high"))


@pytest.mark.parametrize("caller_effort", [None, "low"])
def test_caller_settings_merge_with_configured_effort(
    caller_effort: ReasoningEffort | None,
) -> None:
    registry = ProviderRegistry(Config(uniagent_reasoning_effort="high"))
    caller_reasoning = Reasoning(effort=caller_effort) if caller_effort is not None else None
    caller_settings = ModelSettings(temperature=0.2, reasoning=caller_reasoning)
    overrides = {"model_settings": caller_settings}

    run_config = registry.make_run_config(overrides=overrides)

    assert run_config.model_settings == ModelSettings(
        temperature=0.2, reasoning=Reasoning(effort=caller_effort or "high")
    )
    assert overrides["model_settings"] is caller_settings
    assert caller_settings.reasoning is caller_reasoning


def test_dict_model_settings_merge_with_configured_effort() -> None:
    registry = ProviderRegistry(Config(uniagent_reasoning_effort="high"))

    run_config = registry.make_run_config(overrides={"model_settings": {"temperature": 0.2}})

    assert run_config.model_settings == ModelSettings(
        temperature=0.2, reasoning=Reasoning(effort="high")
    )


def test_unset_effort_preserves_sdk_model_settings_default_and_overrides() -> None:
    registry = ProviderRegistry(Config())
    caller_settings = ModelSettings(temperature=0.2)

    assert registry.make_run_config().model_settings is None
    run_config = registry.make_run_config(overrides={"model_settings": caller_settings})
    assert run_config.model_settings is caller_settings


def test_explicit_run_config_passes_through() -> None:
    registry = ProviderRegistry(Config(uniagent_reasoning_effort="high"))
    run_config = RunConfig()

    assert registry.make_run_config(overrides=run_config) is run_config
    assert run_config.model_settings is None
