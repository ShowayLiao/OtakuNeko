"""P7 附件端口与多模态模型投影契约测试：端口、能力声明、图片/文档 content block。"""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from harness_adapters.model.attachments import (
    AttachmentContent,
    AttachmentReadError,
    current_attachment_reader,
    use_attachment_reader,
)
from harness_adapters.model.chat_completions import (
    MAX_IMAGE_ATTACHMENT_BYTES,
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    ContextMessage,
    FilePart,
    ImagePart,
    MessageRole,
    SourceKind,
    SourceRef,
    TextPart,
    TrustLabel,
)
from harness_core.contracts.models import (
    ModelRequest,
    ProviderCapabilities,
    UsageAvailability,
)
from harness_core.ports.models import ModelCapabilityError

FIXTURES = Path(__file__).parents[1] / "fixtures" / "model_protocol"
PNG_BYTES = b"\x89PNG\r\n\x1a\nfixture-image"


def _completion_body() -> dict[str, Any]:
    return json.loads((FIXTURES / "chat_completion_text.json").read_text(encoding="utf-8"))


def _config() -> ChatCompletionsConfig:
    return ChatCompletionsConfig(
        endpoint_url="https://provider.example/v1/chat/completions",
        model="fixture-model",
        provider_id="fixture-provider",
        api_key="private-api-key",
    )


def _profile(**overrides: Any) -> ChatCompletionsFeatureProfile:
    values: dict[str, Any] = {
        "supports_tools": True,
        "supports_stream": True,
        "usage_availability": UsageAvailability.AVAILABLE,
    }
    values.update(overrides)
    return ChatCompletionsFeatureProfile(**values)


def _capabilities(**overrides: Any) -> ProviderCapabilities:
    values: dict[str, Any] = {
        "supports_tools": True,
        "supports_stream": True,
        "supports_structured_output": False,
        "supports_parallel_tool_calls": False,
        "usage_availability": UsageAvailability.UNKNOWN,
    }
    values.update(overrides)
    return ProviderCapabilities(**values)


def _attachment(**overrides: Any) -> AttachmentContent:
    values: dict[str, Any] = {
        "data": PNG_BYTES,
        "mime_type": "image/png",
        "filename": "shot.png",
    }
    values.update(overrides)
    return AttachmentContent(**values)


def _image_part(**overrides: Any) -> ImagePart:
    values: dict[str, Any] = {"attachment_id": "att-1", "mime_type": "image/png"}
    values.update(overrides)
    return ImagePart(**values)


def _file_part(**overrides: Any) -> FilePart:
    values: dict[str, Any] = {
        "attachment_id": "att-2",
        "mime_type": "application/pdf",
        "filename": "brief.pdf",
    }
    values.update(overrides)
    return FilePart(**values)


def _user_message(
    content: str = "look at this",
    *,
    parts: tuple[TextPart | ImagePart | FilePart, ...] = (),
) -> ContextMessage:
    return ContextMessage(
        role=MessageRole.USER,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-1"),
        parts=parts,
    )


def _request(
    user_message: ContextMessage,
    *,
    required_provider_features: frozenset[str] = frozenset(),
) -> ModelRequest:
    return ModelRequest(
        model_call_id="model-call-1",
        run_id="run-1",
        trace_id="trace-private",
        messages=(
            ContextMessage(
                role=MessageRole.SYSTEM,
                content="System policy",
                trust=TrustLabel.TRUSTED_INSTRUCTION,
                source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="policy"),
            ),
            user_message,
        ),
        output_reserve_tokens=64,
        required_provider_features=required_provider_features,
    )


class _Reader:
    def __init__(
        self,
        content: AttachmentContent | None = None,
        *,
        error: AttachmentReadError | None = None,
    ) -> None:
        self.content = content
        self.error = error
        self.read_ids: list[str] = []

    async def read(self, attachment_id: str) -> AttachmentContent:
        self.read_ids.append(attachment_id)
        if self.error is not None:
            raise self.error
        if self.content is None:
            raise AssertionError("reader has no content")
        return self.content


def _make_gateway(
    handler: Any, *, profile: ChatCompletionsFeatureProfile
) -> tuple[ChatCompletionsModelGateway, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(config=_config(), feature_profile=profile, client=client)
    return gateway, client


def _infer_payload(
    *,
    profile: ChatCompletionsFeatureProfile,
    user_message: ContextMessage,
    reader: _Reader | None = None,
) -> dict[str, Any]:
    captured: dict[str, httpx.Request] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["request"] = request
        return httpx.Response(200, json=_completion_body())

    async def scenario() -> None:
        gateway, client = _make_gateway(handler, profile=profile)
        try:
            with use_attachment_reader(reader):
                await gateway.infer(_request(user_message))
        finally:
            await client.aclose()

    asyncio.run(scenario())
    return json.loads(captured["request"].content)


def _infer_failure(
    *,
    profile: ChatCompletionsFeatureProfile,
    user_message: ContextMessage,
    reader: _Reader | None = None,
    required_provider_features: frozenset[str] = frozenset(),
) -> BaseException:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=_completion_body())

    async def scenario() -> BaseException:
        gateway, client = _make_gateway(handler, profile=profile)
        try:
            with (
                use_attachment_reader(reader),
                pytest.raises((ModelCapabilityError, AttachmentReadError)) as caught,
            ):
                await gateway.infer(
                    _request(
                        user_message,
                        required_provider_features=required_provider_features,
                    )
                )
        finally:
            await client.aclose()
        return caught.value

    error = asyncio.run(scenario())
    # 失败必须发生在请求发出之前，避免把附件字节或能力缺陷带到网络层。
    assert requests == []
    return error


def test_attachment_content_and_read_error_are_safe_value_types() -> None:
    content = _attachment()
    assert content.data == PNG_BYTES
    assert content.mime_type == "image/png"
    assert content.filename == "shot.png"
    with pytest.raises(AttributeError):
        content.data = b"other"

    error = AttachmentReadError("attachment_not_ready")
    assert error.code == "attachment_not_ready"
    assert str(error) == "attachment_not_ready"
    detailed = AttachmentReadError("attachment_not_ready", "attachment is not ready")
    assert detailed.code == "attachment_not_ready"
    assert str(detailed) == "attachment is not ready"


def test_attachment_reader_contextvar_nests_and_restores_after_error() -> None:
    first = _Reader(_attachment())
    second = _Reader(_attachment())
    assert current_attachment_reader() is None
    with use_attachment_reader(first):
        assert current_attachment_reader() is first
        with use_attachment_reader(second):
            assert current_attachment_reader() is second
        assert current_attachment_reader() is first
    assert current_attachment_reader() is None

    with pytest.raises(RuntimeError, match="boom"), use_attachment_reader(first):
        raise RuntimeError("boom")
    assert current_attachment_reader() is None


def test_attachment_reader_protocol_reads_attachment_content() -> None:
    reader = _Reader(
        _attachment(data=b"doc-bytes", mime_type="application/pdf", filename="brief.pdf")
    )
    content = asyncio.run(reader.read("att-9"))
    assert content == AttachmentContent(
        data=b"doc-bytes", mime_type="application/pdf", filename="brief.pdf"
    )
    assert reader.read_ids == ["att-9"]


def test_image_part_renders_openai_image_url_content_block() -> None:
    reader = _Reader(_attachment())
    payload = _infer_payload(
        profile=_profile(supports_image_input=True),
        user_message=_user_message(parts=(_image_part(detail="high"),)),
        reader=reader,
    )
    encoded = base64.b64encode(PNG_BYTES).decode("ascii")
    assert payload["messages"] == [
        {"role": "system", "content": "System policy"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "look at this"},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/png;base64,{encoded}",
                        "detail": "high",
                    },
                },
            ],
        },
    ]
    assert reader.read_ids == ["att-1"]


def test_image_part_without_detail_defaults_to_auto() -> None:
    payload = _infer_payload(
        profile=_profile(supports_image_input=True),
        user_message=_user_message(parts=(_image_part(),)),
        reader=_Reader(_attachment()),
    )
    block = payload["messages"][1]["content"][1]
    assert block["image_url"]["detail"] == "auto"


def test_text_parts_append_text_content_blocks() -> None:
    payload = _infer_payload(
        profile=_profile(),
        user_message=_user_message(parts=(TextPart(text="补充说明"),)),
    )
    assert payload["messages"][1]["content"] == [
        {"type": "text", "text": "look at this"},
        {"type": "text", "text": "补充说明"},
    ]


def test_image_part_without_capability_is_rejected_before_http() -> None:
    error = _infer_failure(
        profile=_profile(),
        user_message=_user_message(parts=(_image_part(),)),
        reader=_Reader(_attachment()),
    )
    assert isinstance(error, ModelCapabilityError)
    assert str(error) == "image_input"


def test_image_part_without_reader_is_rejected_before_http() -> None:
    error = _infer_failure(
        profile=_profile(supports_image_input=True),
        user_message=_user_message(parts=(_image_part(),)),
    )
    assert isinstance(error, ModelCapabilityError)
    assert str(error) == "image_input"


def test_image_part_mime_mismatch_is_rejected() -> None:
    error = _infer_failure(
        profile=_profile(supports_image_input=True),
        user_message=_user_message(parts=(_image_part(),)),
        reader=_Reader(_attachment(mime_type="image/jpeg", filename="shot.jpg")),
    )
    assert isinstance(error, AttachmentReadError)
    assert error.code == "attachment_mime_mismatch"


def test_oversized_image_part_is_rejected() -> None:
    error = _infer_failure(
        profile=_profile(supports_image_input=True),
        user_message=_user_message(parts=(_image_part(),)),
        reader=_Reader(_attachment(data=b"x" * (MAX_IMAGE_ATTACHMENT_BYTES + 1))),
    )
    assert isinstance(error, AttachmentReadError)
    assert error.code == "attachment_too_large"


def test_attachment_read_error_propagates_with_its_safe_code() -> None:
    error = _infer_failure(
        profile=_profile(supports_image_input=True),
        user_message=_user_message(parts=(_image_part(),)),
        reader=_Reader(error=AttachmentReadError("attachment_forbidden")),
    )
    assert isinstance(error, AttachmentReadError)
    assert error.code == "attachment_forbidden"


def test_file_part_renders_openai_file_content_block() -> None:
    pdf = b"%PDF-1.7 fixture"
    reader = _Reader(_attachment(data=pdf, mime_type="application/pdf", filename="brief.pdf"))
    payload = _infer_payload(
        profile=_profile(supported_document_mime_types=("application/pdf",)),
        user_message=_user_message(parts=(_file_part(),)),
        reader=reader,
    )
    encoded = base64.b64encode(pdf).decode("ascii")
    assert payload["messages"][1]["content"] == [
        {"type": "text", "text": "look at this"},
        {
            "type": "file",
            "file": {
                "filename": "brief.pdf",
                "file_data": f"data:application/pdf;base64,{encoded}",
            },
        },
    ]
    assert reader.read_ids == ["att-2"]


def test_file_part_without_document_capability_is_rejected_before_http() -> None:
    error = _infer_failure(
        profile=_profile(),
        user_message=_user_message(parts=(_file_part(),)),
        reader=_Reader(_attachment(mime_type="application/pdf", filename="brief.pdf")),
    )
    assert isinstance(error, ModelCapabilityError)
    assert str(error) == "document_input"


def test_file_part_without_reader_is_rejected_before_http() -> None:
    error = _infer_failure(
        profile=_profile(supported_document_mime_types=("application/pdf",)),
        user_message=_user_message(parts=(_file_part(),)),
    )
    assert isinstance(error, ModelCapabilityError)
    assert str(error) == "document_input"


def test_file_part_mime_mismatch_is_rejected() -> None:
    error = _infer_failure(
        profile=_profile(supported_document_mime_types=("application/pdf",)),
        user_message=_user_message(parts=(_file_part(),)),
        reader=_Reader(_attachment(mime_type="text/plain", filename="brief.txt")),
    )
    assert isinstance(error, AttachmentReadError)
    assert error.code == "attachment_mime_mismatch"


def test_plain_text_user_message_keeps_legacy_string_payload() -> None:
    payload = _infer_payload(
        profile=_profile(supports_image_input=True),
        user_message=_user_message("hello"),
    )
    assert payload["messages"] == [
        {"role": "system", "content": "System policy"},
        {"role": "user", "content": "hello"},
    ]


def test_required_image_feature_without_capability_is_rejected_before_http() -> None:
    error = _infer_failure(
        profile=_profile(),
        user_message=_user_message(parts=(_image_part(),)),
        required_provider_features=frozenset({"image_input"}),
    )
    assert isinstance(error, ModelCapabilityError)
    assert "provider does not support required features: image_input" in str(error)


def test_provider_capabilities_omit_multimodal_fields_by_default() -> None:
    # 旧 fixture 只含 P7 之前的字段，必须继续可读且序列化结果完全一致。
    legacy = {
        "supports_tools": True,
        "supports_stream": True,
        "supports_structured_output": False,
        "supports_parallel_tool_calls": False,
        "usage_availability": UsageAvailability.UNKNOWN.value,
    }
    restored = ProviderCapabilities.from_dict(legacy)
    assert restored.supports_image_input is False
    assert restored.supported_document_mime_types == ()
    serialized = restored.to_dict()
    assert "supports_image_input" not in serialized
    assert "supported_document_mime_types" not in serialized
    assert serialized == _capabilities().to_dict()


def test_provider_capabilities_round_trip_multimodal_declarations() -> None:
    capabilities = _capabilities(
        supports_image_input=True,
        supported_document_mime_types=("Application/PDF", "text/plain"),
    )
    assert capabilities.supported_document_mime_types == ("application/pdf", "text/plain")
    assert capabilities.supported_features == frozenset(
        {"tools", "stream", "image_input", "document_input"}
    )
    serialized = capabilities.to_dict()
    assert serialized["supports_image_input"] is True
    assert serialized["supported_document_mime_types"] == ["application/pdf", "text/plain"]
    assert ProviderCapabilities.from_dict(serialized).to_dict() == serialized


def test_provider_capabilities_serialize_structured_output_mode() -> None:
    capabilities = _capabilities(
        supports_structured_output=True,
        structured_output_mode="json_object",
    )
    assert capabilities.supported_features == frozenset({"tools", "stream", "structured_output"})
    serialized = capabilities.to_dict()
    assert serialized["structured_output_mode"] == "json_object"
    assert ProviderCapabilities.from_dict(serialized).to_dict() == serialized


def test_provider_capabilities_reject_mode_without_structured_output() -> None:
    with pytest.raises(ContractValidationError):
        _capabilities(supports_structured_output=False, structured_output_mode="json_object")
    payload = _capabilities().to_dict()
    payload["structured_output_mode"] = "json_schema"
    with pytest.raises(ContractValidationError):
        ProviderCapabilities.from_dict(payload)


def test_feature_profile_declares_structured_output_mode() -> None:
    json_object = _profile(
        supports_structured_output=True,
        structured_output_mode="json_object",
    )
    assert json_object.capabilities.structured_output_mode == "json_object"
    assert _profile().capabilities.structured_output_mode is None


def test_feature_profile_passes_multimodal_capabilities_through() -> None:
    capabilities = _profile(
        supports_image_input=True,
        supported_document_mime_types=("application/pdf",),
    ).capabilities
    assert capabilities.supports_image_input is True
    assert capabilities.supported_document_mime_types == ("application/pdf",)
    assert capabilities.supported_features == frozenset(
        {"tools", "stream", "image_input", "document_input"}
    )

    default = _profile().capabilities
    assert default.supports_image_input is False
    assert default.supported_document_mime_types == ()
    assert "image_input" not in default.supported_features
