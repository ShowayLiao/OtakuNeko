"""Offline tests for the P3 live-model adapter.

These tests only *resolve* the live gateway configuration; they never perform a
model call or open a network connection.  All credentials are dummy values.
"""

from __future__ import annotations

import json

import pytest
from benchmark.adapters.live import (
    LiveModel,
    LiveModeUnavailable,
    describe_live_target,
    load_live_model,
    model_settings_from_environ,
    validate_live_mode,
)

from harness_host.model_injection import HostModelConfigError

_DUMMY_KEY = "test-key-not-real"
_COMPLETE_ENV = {
    "HARNESS_MODEL_ENDPOINT": "https://model.example.test/v1",
    "HARNESS_MODEL_NAME": "test-model",
    "HARNESS_MODEL_API_KEY": _DUMMY_KEY,
    "HARNESS_MODEL_PROVIDER": "test-provider",
}


def test_complete_environment_resolves_live_model() -> None:
    live = load_live_model(dict(_COMPLETE_ENV))

    assert isinstance(live, LiveModel)
    assert live.provider_id == "test-provider"
    assert live.model_id == "test-model"
    assert live.gateway is not None


def test_settings_summary_never_contains_api_key_or_create_credentials() -> None:
    live = load_live_model(dict(_COMPLETE_ENV))
    summary = dict(live.settings_summary)

    assert set(summary) == {
        "provider",
        "model",
        "endpoint_host",
        "supports_tools",
        "supports_stream",
        "supports_structured_output",
        "max_context_tokens",
        "reasoning_mode",
        "timeout_seconds",
    }
    assert summary["endpoint_host"] == "model.example.test"
    encoded = json.dumps(summary)
    assert _DUMMY_KEY not in encoded
    assert "model.example.test/v1" not in encoded


def test_describe_live_target_is_secret_free_json() -> None:
    live = load_live_model(dict(_COMPLETE_ENV))
    target = describe_live_target(live)

    assert target["provider_id"] == "test-provider"
    assert target["model_id"] == "test-model"
    assert target["settings.endpoint_host"] == "model.example.test"
    encoded = json.dumps(dict(target))
    assert _DUMMY_KEY not in encoded


def test_provider_defaults_to_external() -> None:
    environ = {
        key: value for key, value in _COMPLETE_ENV.items() if key != "HARNESS_MODEL_PROVIDER"
    }
    live = load_live_model(environ)

    assert live.provider_id == "external"
    assert live.settings_summary["provider"] == "external"


def test_empty_environment_means_live_mode_unconfigured() -> None:
    assert model_settings_from_environ({}) is None
    with pytest.raises(LiveModeUnavailable, match="HARNESS_MODEL"):
        load_live_model({})


def test_partial_environment_raises_config_error() -> None:
    with pytest.raises(HostModelConfigError):
        model_settings_from_environ({"HARNESS_MODEL_ENDPOINT": "https://model.example.test/v1"})


def test_insecure_non_local_endpoint_is_rejected() -> None:
    environ = dict(_COMPLETE_ENV)
    environ["HARNESS_MODEL_ENDPOINT"] = "http://model.example.test/v1"

    with pytest.raises(HostModelConfigError, match="HTTPS"):
        load_live_model(environ)


def test_loopback_http_endpoint_is_allowed_offline() -> None:
    environ = dict(_COMPLETE_ENV)
    environ["HARNESS_MODEL_ENDPOINT"] = "http://127.0.0.1:9/v1"

    live = load_live_model(environ)

    assert live.settings_summary["endpoint_host"] == "127.0.0.1:9"


def test_require_budget_flag_does_not_bypass_missing_settings() -> None:
    with pytest.raises(LiveModeUnavailable):
        load_live_model({}, require_budget=False)


def test_validate_live_mode_requires_budget() -> None:
    with pytest.raises(LiveModeUnavailable, match="budget"):
        validate_live_mode(dict(_COMPLETE_ENV), budget_configured=False)


def test_validate_live_mode_requires_settings() -> None:
    with pytest.raises(LiveModeUnavailable, match="HARNESS_MODEL"):
        validate_live_mode({}, budget_configured=True)


def test_validate_live_mode_accepts_configured_budget() -> None:
    validate_live_mode(dict(_COMPLETE_ENV), budget_configured=True)
