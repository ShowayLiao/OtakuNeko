from __future__ import annotations

import asyncio
import base64
import json

import httpx
import pytest

from harness_adapters.model.attachments import AttachmentContent, use_attachment_reader
from harness_adapters.model.credentials import (
    current_model_credential,
    use_model_credential,
)
from harness_adapters.model.errors import ProviderAuthenticationError
from harness_adapters.model.targets import ModelTarget, use_model_target
from harness_core.contracts.context import (
    ContextMessage,
    ImagePart,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import ModelRequest
from harness_core.contracts.reasoning import ReasoningMode
from harness_host.model_injection import (
    API_KEY_ENV,
    DEEPSEEK_THINKING_PROTOCOL,
    DOCUMENT_MIME_TYPES_ENV,
    ENDPOINT_ENV,
    IMAGE_INPUT_ENV,
    MAX_DOCUMENT_MIME_TYPES,
    MODEL_ENV,
    ExternalModelSettings,
    HostModelConfigError,
    build_external_model,
    load_external_model_settings,
)


def _settings(**overrides: str):
    environ = {
        ENDPOINT_ENV: "https://provider.example/v1/chat/completions",
        MODEL_ENV: "fixture-model",
        API_KEY_ENV: "private-env-key",
    }
    environ.update(overrides)
    return load_external_model_settings(environ)


def _request() -> ModelRequest:
    return ModelRequest(
        model_call_id="model-call-1",
        run_id="run-1",
        trace_id="trace-1",
        messages=(
            ContextMessage(
                role=MessageRole.SYSTEM,
                content="System policy",
                trust=TrustLabel.TRUSTED_INSTRUCTION,
                source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="policy"),
            ),
            ContextMessage(
                role=MessageRole.USER,
                content="hello",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-1"),
            ),
        ),
        output_reserve_tokens=64,
    )


def test_loader_requires_complete_external_injection_and_redacts_key():
    assert load_external_model_settings({}) is None
    with pytest.raises(HostModelConfigError, match="requires endpoint"):
        load_external_model_settings({ENDPOINT_ENV: "https://provider.example/v1/chat/completions"})
    settings = _settings()
    assert settings is not None
    assert "private-env-key" not in repr(settings)


def test_injected_model_uses_env_key_and_per_run_override():
    captured: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request.headers["authorization"])
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "model": "fixture-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
            },
        )

    async def scenario() -> None:
        settings = _settings()
        assert settings is not None
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        gateway = build_external_model(settings, client=client)
        try:
            assert current_model_credential() is None
            first = await gateway.infer(_request())
            assert first.decision.final is not None
            assert first.decision.final.content == "ok"
            with use_model_credential("per-run-frontend-key"):
                await gateway.infer(_request())
            await gateway.infer(_request())
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert captured == [
        "Bearer private-env-key",
        "Bearer per-run-frontend-key",
        "Bearer private-env-key",
    ]


def test_browser_placeholder_model_derives_capabilities_from_the_run_target():
    """The browser passes its endpoint per Run, after the gateway is constructed."""
    settings = ExternalModelSettings(
        endpoint_url="",
        model="",
        provider_id="browser-byok",
        api_key="",
        supports_tools=True,
        supports_stream=True,
        supports_structured_output=True,
    )
    gateway = build_external_model(settings)
    try:
        assert gateway.capabilities.reasoning.supported is False
        assert gateway.capabilities.supports_parallel_tool_calls is False
        assert gateway.capabilities.supports_structured_output is True
        assert gateway.capabilities.structured_output_mode == "json_schema"

        with use_model_target(
            ModelTarget(endpoint_url="https://api.deepseek.com", model="deepseek-flash")
        ):
            reasoning = gateway.capabilities.reasoning
            assert reasoning.supported is True
            assert reasoning.continuation_protocol == DEEPSEEK_THINKING_PROTOCOL
            assert reasoning.requires_continuation_with_tools is True
            assert reasoning.default_mode is ReasoningMode.ENABLED
            assert gateway.capabilities.supports_parallel_tool_calls is True
            assert gateway.capabilities.supports_structured_output is True
            assert gateway.capabilities.structured_output_mode == "json_object"

        with use_model_target(
            ModelTarget(endpoint_url="https://provider.example/v1", model="fixture-model")
        ):
            assert gateway.capabilities.reasoning.supported is False
            assert gateway.capabilities.supports_parallel_tool_calls is False
            assert gateway.capabilities.structured_output_mode == "json_schema"

        assert gateway.capabilities.reasoning.supported is False
        assert gateway.capabilities.structured_output_mode == "json_schema"
    finally:
        asyncio.run(gateway.aclose())


def test_injected_model_missing_credential_is_fail_closed():
    async def scenario() -> None:
        settings = _settings()
        assert settings is not None
        gateway = build_external_model(
            ExternalModelSettings(
                endpoint_url=settings.endpoint_url,
                model=settings.model,
                provider_id=settings.provider_id,
                api_key="",
            )
        )
        with pytest.raises(ProviderAuthenticationError, match="provider_authentication_failed"):
            await gateway.infer(_request())

    asyncio.run(scenario())


def test_deepseek_target_uses_max_tokens_parameter():
    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "model": "deepseek-flash",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
            },
        )

    async def scenario() -> None:
        settings = _settings()
        assert settings is not None
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        gateway = build_external_model(settings, client=client)
        try:
            with use_model_target(
                ModelTarget(endpoint_url="https://api.deepseek.com", model="deepseek-flash")
            ):
                await gateway.infer(_request())
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert captured[0]["max_tokens"] == 64
    assert "max_completion_tokens" not in captured[0]


def _image_request() -> ModelRequest:
    return ModelRequest(
        model_call_id="model-call-1",
        run_id="run-1",
        trace_id="trace-1",
        messages=(
            ContextMessage(
                role=MessageRole.SYSTEM,
                content="System policy",
                trust=TrustLabel.TRUSTED_INSTRUCTION,
                source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="policy"),
            ),
            ContextMessage(
                role=MessageRole.USER,
                content="hello",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-1"),
                parts=(ImagePart(attachment_id="att-1", mime_type="image/png"),),
            ),
        ),
        output_reserve_tokens=64,
    )


def test_loader_parses_multimodal_env_settings():
    settings = _settings()
    assert settings is not None
    assert settings.supports_image_input is False
    assert settings.supported_document_mime_types == ()

    enabled = _settings(
        **{
            IMAGE_INPUT_ENV: "true",
            DOCUMENT_MIME_TYPES_ENV: "application/pdf, TEXT/PLAIN , application/pdf",
        }
    )
    assert enabled is not None
    assert enabled.supports_image_input is True
    assert enabled.supported_document_mime_types == ("application/pdf", "text/plain")

    disabled = _settings(**{IMAGE_INPUT_ENV: "0"})
    assert disabled is not None
    assert disabled.supports_image_input is False


def test_loader_rejects_invalid_multimodal_env_settings():
    with pytest.raises(HostModelConfigError, match="SUPPORTS_IMAGE_INPUT must be a boolean"):
        _settings(**{IMAGE_INPUT_ENV: "maybe"})
    with pytest.raises(HostModelConfigError, match="must be comma-separated MIME types"):
        _settings(**{DOCUMENT_MIME_TYPES_ENV: "not-a-mime-type"})
    too_many = ",".join(f"application/type-{index}" for index in range(MAX_DOCUMENT_MIME_TYPES + 1))
    with pytest.raises(HostModelConfigError, match="accepts at most"):
        _settings(**{DOCUMENT_MIME_TYPES_ENV: too_many})


def test_injected_model_capabilities_include_multimodal_settings():
    settings = _settings(
        **{
            IMAGE_INPUT_ENV: "1",
            DOCUMENT_MIME_TYPES_ENV: "application/pdf,text/plain",
        }
    )
    assert settings is not None
    gateway = build_external_model(settings)
    try:
        capabilities = gateway.capabilities
        assert capabilities.supports_image_input is True
        assert capabilities.supported_document_mime_types == ("application/pdf", "text/plain")
        assert capabilities.supported_features == frozenset(
            {"tools", "structured_output", "image_input", "document_input"}
        )
    finally:
        asyncio.run(gateway.aclose())


def test_injected_model_projects_image_parts_through_attachment_reader():
    captured: list[dict[str, object]] = []
    image = b"\x89PNG\r\n\x1a\ninjected-image"

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "model": "fixture-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
            },
        )

    class Reader:
        async def read(self, attachment_id: str) -> AttachmentContent:
            assert attachment_id == "att-1"
            return AttachmentContent(data=image, mime_type="image/png", filename="shot.png")

    async def scenario() -> None:
        settings = _settings(**{IMAGE_INPUT_ENV: "1"})
        assert settings is not None
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        gateway = build_external_model(settings, client=client)
        try:
            with use_attachment_reader(Reader()):
                await gateway.infer(_image_request())
        finally:
            await client.aclose()

    asyncio.run(scenario())
    encoded = base64.b64encode(image).decode("ascii")
    assert captured[0]["messages"] == [
        {"role": "system", "content": "System policy"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "hello"},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/png;base64,{encoded}",
                        "detail": "auto",
                    },
                },
            ],
        },
    ]


def test_run_credential_resolver_is_reevaluated_for_every_model_call() -> None:
    authorized = True

    def resolve_credential() -> str | None:
        if not authorized:
            raise RuntimeError("authorization revoked")
        return "background-key"

    with use_model_credential(resolve_credential):
        assert current_model_credential() == "background-key"
        authorized = False
        with pytest.raises(RuntimeError, match="authorization revoked"):
            current_model_credential()
