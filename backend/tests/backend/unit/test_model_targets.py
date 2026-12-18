from __future__ import annotations

from typing import Any

import pytest

from harness_adapters.model.targets import (
    ModelTarget,
    clear_model_target,
    continuation_target_id,
    current_model_target,
    model_target_from_payload,
    normalize_model_endpoint,
    use_model_target,
    validate_model_name,
)
from harness_host import model_injection
from harness_host.model_injection import ExternalModelSettings, build_external_model

_SERVER_SETTINGS = ExternalModelSettings(
    endpoint_url="https://server.example/v1/chat/completions",
    model="server-model",
    provider_id="external",
    api_key="server-key",
)


def test_continuation_target_identity_binds_endpoint_and_model_without_disclosing_endpoint() -> (
    None
):
    identity = continuation_target_id("provider", "https://provider.example/v1", "model-one")
    assert identity == continuation_target_id(
        "provider", "https://provider.example/v1/chat/completions", "model-one"
    )
    assert identity != continuation_target_id(
        "provider", "https://provider.example/v1", "model-two"
    )
    assert identity != continuation_target_id("provider", "https://other.example/v1", "model-one")
    assert "provider.example" not in identity


@pytest.mark.parametrize(
    ("endpoint", "expected"),
    [
        ("https://api.deepseek.com", "https://api.deepseek.com/chat/completions"),
        ("https://api.deepseek.com/", "https://api.deepseek.com/chat/completions"),
        (
            "https://api.openai.com/v1",
            "https://api.openai.com/v1/chat/completions",
        ),
        (
            "https://api.openai.com/v1/",
            "https://api.openai.com/v1/chat/completions",
        ),
        (
            "https://api.openai.com/v1/chat/completions",
            "https://api.openai.com/v1/chat/completions",
        ),
        (
            "http://localhost:11434/v1",
            "http://localhost:11434/v1/chat/completions",
        ),
        (
            "http://127.0.0.1:11434",
            "http://127.0.0.1:11434/chat/completions",
        ),
        (
            "http://[::1]:11434/v1",
            "http://[::1]:11434/v1/chat/completions",
        ),
    ],
)
def test_normalize_model_endpoint_appends_the_chat_completions_path(
    endpoint: str, expected: str
) -> None:
    assert normalize_model_endpoint(endpoint) == expected


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://provider.example/v1",
        "provider.example/v1",
        "https://",
        "https://user:secret@provider.example/v1",
        "https://provider.example/v1?redirect=1",
        "https://provider.example/v1#fragment",
        "ftp://provider.example/v1",
        "https://provider.example:invalid/v1",
    ],
)
def test_normalize_model_endpoint_rejects_unsafe_targets(endpoint: str) -> None:
    with pytest.raises(ValueError):
        normalize_model_endpoint(endpoint)


@pytest.mark.parametrize(
    "name",
    ["a", "deepseek-chat", "gpt-4o-mini", "meta-llama/Llama-3-70B", "model:1", "vendor.model_x"],
)
def test_validate_model_name_accepts_provider_names(name: str) -> None:
    validate_model_name(name)


@pytest.mark.parametrize("name", ["", " leading", "model name", "-leading", "x" * 121])
def test_validate_model_name_rejects_invalid_names(name: str) -> None:
    with pytest.raises(ValueError):
        validate_model_name(name)


def test_validate_model_name_rejects_non_text() -> None:
    with pytest.raises(ValueError):
        validate_model_name(1)  # type: ignore[arg-type]


def test_model_target_normalizes_its_endpoint_and_compares_by_value() -> None:
    target = ModelTarget("https://provider.example/v1/", "fixture-model")
    assert target.endpoint_url == "https://provider.example/v1/chat/completions"
    assert target == ModelTarget("https://provider.example/v1", "fixture-model")


def test_model_target_from_payload_requires_name_and_endpoint() -> None:
    target = model_target_from_payload(
        {"name": "fixture-model", "endpoint": "https://provider.example/v1"}
    )
    assert target == ModelTarget("https://provider.example/v1", "fixture-model")

    limited = model_target_from_payload(
        {
            "name": "fixture-model",
            "endpoint": "https://provider.example/v1",
            "max_context_tokens": 131_072,
            "max_output_tokens": 32_768,
        }
    )
    assert limited.max_context_tokens == 131_072
    assert limited.max_output_tokens == 32_768

    invalid_payloads: list[Any] = [
        None,
        "fixture-model",
        {},
        {"name": "fixture-model"},
        {"endpoint": "https://provider.example/v1"},
        {"name": "fixture-model", "endpoint": "https://provider.example/v1", "api_key": "x"},
        {"name": 1, "endpoint": "https://provider.example/v1"},
        {"name": "fixture-model", "endpoint": "http://provider.example/v1"},
        {
            "name": "fixture-model",
            "endpoint": "https://provider.example/v1",
            "max_context_tokens": 131_072,
            "max_output_tokens": 131_072,
        },
    ]
    for payload in invalid_payloads:
        with pytest.raises(ValueError):
            model_target_from_payload(payload)


def test_model_target_context_nests_and_clears() -> None:
    outer = ModelTarget("https://provider-one.example/v1", "model-one")
    inner = ModelTarget("https://provider-two.example/v1", "model-two")
    assert current_model_target() is None
    with use_model_target(outer):
        assert current_model_target() == outer
        with use_model_target(inner):
            assert current_model_target() == inner
        assert current_model_target() == outer
    assert current_model_target() is None

    with use_model_target(outer):
        clear_model_target()
        assert current_model_target() is None
    assert current_model_target() is None


def test_injected_gateway_resolves_the_run_scoped_target_on_every_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[Any] = []

    class _FakeChatGateway:
        def __init__(
            self, *, config: Any, feature_profile: Any, client: Any, observer: Any = None
        ) -> None:
            captured.append(config)

    monkeypatch.setattr(model_injection, "ChatCompletionsModelGateway", _FakeChatGateway)
    gateway = build_external_model(_SERVER_SETTINGS, client=object())

    gateway._gateway()
    assert captured[-1].endpoint_url == _SERVER_SETTINGS.endpoint_url
    assert captured[-1].model == _SERVER_SETTINGS.model

    first = ModelTarget("https://provider-one.example/v1", "model-one")
    second = ModelTarget("https://provider-two.example/v1", "model-two")
    with use_model_target(first):
        first_identity = gateway.provider_id
        gateway._gateway()
    with use_model_target(second):
        second_identity = gateway.provider_id
        gateway._gateway()

    assert captured[-2].endpoint_url == "https://provider-one.example/v1/chat/completions"
    assert captured[-2].model == "model-one"
    assert captured[-1].endpoint_url == "https://provider-two.example/v1/chat/completions"
    assert captured[-1].model == "model-two"
    assert first_identity != second_identity

    gateway._gateway()
    assert captured[-1].endpoint_url == _SERVER_SETTINGS.endpoint_url
    assert captured[-1].model == _SERVER_SETTINGS.model


def test_model_target_accepts_and_validates_an_optional_context_window() -> None:
    payload = {
        "name": "fixture-model",
        "endpoint": "https://provider.example/v1",
        "max_context_tokens": 131_072,
    }
    assert model_target_from_payload(payload).max_context_tokens == 131_072
    without_window = {"name": "fixture-model", "endpoint": "https://provider.example/v1"}
    assert model_target_from_payload(without_window).max_context_tokens is None

    for invalid in (0, 1_023, 2_000_001, True, 1.5, "131072"):
        with pytest.raises(ValueError):
            ModelTarget(
                "https://provider.example/v1",
                "fixture-model",
                max_context_tokens=invalid,  # type: ignore[arg-type]
            )


def test_model_target_accepts_and_validates_an_optional_output_cap() -> None:
    payload = {
        "name": "fixture-model",
        "endpoint": "https://provider.example/v1",
        "max_context_tokens": 1_000_000,
        "max_output_tokens": 384_000,
    }
    target = model_target_from_payload(payload)
    assert target.max_output_tokens == 384_000
    assert (
        model_target_from_payload(
            {"name": "fixture-model", "endpoint": "https://provider.example/v1"}
        ).max_output_tokens
        is None
    )

    for invalid in (0, 2_000_001, True, 1.5, "384000"):
        with pytest.raises(ValueError):
            ModelTarget(
                "https://provider.example/v1",
                "fixture-model",
                max_output_tokens=invalid,  # type: ignore[arg-type]
            )
    with pytest.raises(ValueError):
        ModelTarget(
            "https://provider.example/v1",
            "fixture-model",
            max_context_tokens=131_072,
            max_output_tokens=131_072,
        )


def test_injected_gateway_capabilities_reflect_the_run_scoped_window() -> None:
    settings = ExternalModelSettings(
        endpoint_url="https://server.example/v1",
        model="server-model",
        provider_id="external",
        api_key="server-key",
        max_context_tokens=4_096,
    )
    gateway = build_external_model(settings, client=object())

    assert gateway.capabilities.max_context_tokens == 4_096
    declared = ModelTarget(
        "https://provider.example/v1",
        "fixture-model",
        max_context_tokens=131_072,
    )
    with use_model_target(declared):
        assert gateway.capabilities.max_context_tokens == 131_072
    with use_model_target(ModelTarget("https://provider.example/v1", "fixture-model")):
        assert gateway.capabilities.max_context_tokens == 4_096
