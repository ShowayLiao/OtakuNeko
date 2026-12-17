"""Request-evidence coverage for the Chat Completions ModelGateway adapter."""

from __future__ import annotations

import asyncio
import hashlib
import json

import httpx
import pytest
from tests.harness.support import FIXED_NOW

from harness_adapters.model.chat_completions import (
    THINKING_PROTOCOL,
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.errors import ProviderProtocolError, ProviderUnavailableError
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.events import public_event
from harness_core.contracts.models import (
    ModelCompleted,
    ModelRequest,
    ModelRequestEvidence,
    ModelStreamFailed,
    ModelStreamOpened,
    UsageAvailability,
)
from harness_core.contracts.reasoning import ReasoningConfig, ReasoningMode
from harness_core.contracts.tools import ToolDefinitionProjection
from harness_core.events.projector import EventProjector
from harness_core.runtime.model_calls import (
    ModelStreamFailureError,
    validated_model_stream,
)

STREAM_FIXTURE = (
    'data: {"id":"chatcmpl-stream-1","model":"fixture-model","choices":[{"index":0,'
    '"delta":{"role":"assistant","content":"hello "},"finish_reason":null}]}\n\n'
    'data: {"id":"chatcmpl-stream-1","model":"fixture-model","choices":[{"index":0,'
    '"delta":{"content":"world"},"finish_reason":null}]}\n\n'
    'data: {"id":"chatcmpl-stream-1","model":"fixture-model","choices":[{"index":0,'
    '"delta":{},"finish_reason":"stop"}],'
    '"usage":{"prompt_tokens":7,"completion_tokens":2,"total_tokens":9}}\n\n'
    "data: [DONE]\n\n"
)


def _digest(content: object) -> str:
    encoded = json.dumps(
        content,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
        sort_keys=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _request(**overrides: object) -> ModelRequest:
    values = {
        "model_call_id": "model-call-1",
        "run_id": "run-1",
        "trace_id": "trace-private",
        "messages": (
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
        "output_reserve_tokens": 64,
    }
    values.update(overrides)
    return ModelRequest(**values)


def _tool_definition() -> ToolDefinitionProjection:
    return ToolDefinitionProjection(
        capability_id="anime-search",
        capability_version="1.2.0",
        action_id="search",
        description="Search for anime",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    )


def _gateway(
    handler: object,
    *,
    profile: ChatCompletionsFeatureProfile | None = None,
) -> tuple[ChatCompletionsModelGateway, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(
        config=ChatCompletionsConfig(
            endpoint_url="https://provider.example/v1/chat/completions",
            model="fixture-model",
            provider_id="fixture-provider",
            api_key="private-api-key",
        ),
        feature_profile=profile
        or ChatCompletionsFeatureProfile(
            supports_tools=True,
            supports_stream=True,
            usage_availability=UsageAvailability.AVAILABLE,
        ),
        client=client,
    )
    return gateway, client


def test_infer_evidence_hashes_match_the_wire_request() -> None:
    captured: dict[str, httpx.Request] = {}

    def handler(incoming: httpx.Request) -> httpx.Response:
        captured["request"] = incoming
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-text-1",
                "model": "fixture-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "fixture answer"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
            },
        )

    async def scenario() -> object:
        gateway, client = _gateway(handler)
        try:
            return await gateway.infer(_request(tool_definitions=(_tool_definition(),)))
        finally:
            await client.aclose()

    response = asyncio.run(scenario())
    sent = captured["request"]
    payload = json.loads(sent.content)
    evidence = response.request_evidence
    assert evidence is not None
    assert evidence.request_hash == hashlib.sha256(sent.content).hexdigest()
    assert evidence.messages_hash == _digest(payload["messages"])
    assert evidence.system_prompt_hash == _digest(payload["messages"][0]["content"])
    assert evidence.tools_hash == _digest(payload["tools"])
    assert evidence.provider_id == "fixture-provider"
    assert evidence.model_id == "fixture-model"
    assert evidence.streaming is False
    assert evidence.output_token_limit == 64
    assert evidence.prompt_cache_key_scope is None
    assert evidence.request_parameters["max_completion_tokens"] == 64
    assert "provider.example" not in json.dumps(evidence.to_dict())
    assert "private-api-key" not in json.dumps(evidence.to_dict())
    assert "System policy" not in json.dumps(evidence.to_dict())
    assert "hello" not in json.dumps(evidence.to_dict())


def test_request_evidence_records_cache_key_scope_without_the_raw_key() -> None:
    captured: dict[str, httpx.Request] = {}

    def handler(incoming: httpx.Request) -> httpx.Response:
        captured["request"] = incoming
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-text-1",
                "model": "fixture-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    profile = ChatCompletionsFeatureProfile(
        supports_tools=False,
        supports_stream=True,
        supports_prompt_cache_key=True,
    )

    async def scenario() -> object:
        gateway, client = _gateway(handler, profile=profile)
        try:
            return await gateway.infer(_request())
        finally:
            await client.aclose()

    response = asyncio.run(scenario())
    payload = json.loads(captured["request"].content)
    evidence = response.request_evidence
    assert evidence is not None
    assert evidence.prompt_cache_key_scope == "run"
    assert (
        evidence.prompt_cache_key_digest
        == hashlib.sha256(payload["prompt_cache_key"].encode("utf-8")).hexdigest()
    )
    assert payload["prompt_cache_key"] not in json.dumps(evidence.to_dict())


def test_stream_completed_response_carries_request_evidence() -> None:
    captured: dict[str, httpx.Request] = {}

    def handler(incoming: httpx.Request) -> httpx.Response:
        captured["request"] = incoming
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=STREAM_FIXTURE.encode("utf-8"),
        )

    async def scenario() -> list[object]:
        gateway, client = _gateway(handler)
        try:
            return [fact async for fact in gateway.stream_control(_request())]
        finally:
            await client.aclose()

    facts = asyncio.run(scenario())
    completed = [fact for fact in facts if isinstance(fact, ModelCompleted)]
    assert len(completed) == 1
    response = completed[0].response
    evidence = response.request_evidence
    assert evidence is not None
    assert evidence.streaming is True
    assert evidence.request_hash == hashlib.sha256(captured["request"].content).hexdigest()
    payload = json.loads(captured["request"].content)
    assert payload["stream"] is True
    assert payload["stream_options"] == {"include_usage": True}
    assert evidence.request_parameters["stream_options"] == {"include_usage": True}
    assert response.usage is not None
    assert response.usage.total_tokens == 9
    assert response.usage.provider_usage["total_tokens"] == 9


def test_non_json_success_body_is_a_protocol_error_with_evidence() -> None:
    captured: dict[str, httpx.Request] = {}

    def handler(incoming: httpx.Request) -> httpx.Response:
        captured["request"] = incoming
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            content=b"<html>not a chat completion</html>",
        )

    async def scenario() -> None:
        gateway, client = _gateway(handler)
        try:
            await gateway.infer(_request())
        finally:
            await client.aclose()

    with pytest.raises(ProviderProtocolError) as raised:
        asyncio.run(scenario())
    evidence = raised.value.request_evidence
    assert evidence is not None
    assert evidence.request_hash == hashlib.sha256(captured["request"].content).hexdigest()


def test_http_failure_carries_request_evidence() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "upstream down"}})

    async def scenario() -> None:
        gateway, client = _gateway(handler)
        try:
            await gateway.infer(_request())
        finally:
            await client.aclose()

    with pytest.raises(ProviderUnavailableError) as raised:
        asyncio.run(scenario())
    assert raised.value.request_evidence is not None


def test_stream_failure_carries_request_evidence() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"upstream down")

    async def scenario() -> list[object]:
        gateway, client = _gateway(handler)
        try:
            return [fact async for fact in gateway.stream_control(_request())]
        finally:
            await client.aclose()

    facts = asyncio.run(scenario())
    failures = [fact for fact in facts if isinstance(fact, ModelStreamFailed)]
    assert len(failures) == 1
    assert failures[0].request_evidence is not None


def _stream_facts(payload: bytes) -> list[object]:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=payload,
        )

    async def scenario() -> list[object]:
        gateway, client = _gateway(handler)
        try:
            return [fact async for fact in gateway.stream_control(_request())]
        finally:
            await client.aclose()

    return asyncio.run(scenario())


def test_stream_usage_frame_with_empty_choices_still_settles_usage() -> None:
    facts = _stream_facts(
        b'data: {"id":"x","model":"fixture-model","choices":[{"index":0,'
        b'"delta":{"content":"hi"},"finish_reason":null}]}\n\n'
        b'data: {"id":"x","model":"fixture-model","choices":[{"index":0,'
        b'"delta":{},"finish_reason":"stop"}]}\n\n'
        b'data: {"id":"x","model":"fixture-model","choices":[],'
        b'"usage":{"prompt_tokens":5,"completion_tokens":1,"total_tokens":6}}\n\n'
        b"data: [DONE]\n\n"
    )
    completed = [fact for fact in facts if isinstance(fact, ModelCompleted)]
    assert len(completed) == 1
    usage = completed[0].response.usage
    assert usage is not None
    assert usage.input_tokens == 5
    assert usage.total_tokens == 6


def test_stream_without_usage_keeps_usage_unknown() -> None:
    facts = _stream_facts(
        b'data: {"id":"x","model":"fixture-model","choices":[{"index":0,'
        b'"delta":{"content":"hi"},"finish_reason":"stop"}]}\n\n'
        b"data: [DONE]\n\n"
    )
    completed = [fact for fact in facts if isinstance(fact, ModelCompleted)]
    assert len(completed) == 1
    assert completed[0].response.usage is None


def test_truncated_stream_reports_incomplete_with_evidence() -> None:
    facts = _stream_facts(
        b'data: {"id":"x","model":"fixture-model","choices":[{"index":0,'
        b'"delta":{"content":"hi"},"finish_reason":null}]}\n\n'
    )
    failures = [fact for fact in facts if isinstance(fact, ModelStreamFailed)]
    assert len(failures) == 1
    assert failures[0].error_code == "provider_response_incomplete"
    assert failures[0].request_evidence is not None


def _evidence() -> ModelRequestEvidence:
    return ModelRequestEvidence(
        request_hash="a" * 64,
        messages_hash="b" * 64,
        provider_id="fixture-provider",
        model_id="fixture-model",
        streaming=True,
        system_prompt_hash="c" * 64,
        output_token_limit=64,
        request_parameters={"max_completion_tokens": 64},
    )


def test_request_evidence_round_trips_through_dict() -> None:
    evidence = _evidence()

    restored = ModelRequestEvidence.from_dict(evidence.to_dict())

    assert restored == evidence


def _thinking_profile() -> ChatCompletionsFeatureProfile:
    return ChatCompletionsFeatureProfile(
        supports_tools=False,
        supports_stream=True,
        usage_availability=UsageAvailability.AVAILABLE,
        reasoning_protocol=THINKING_PROTOCOL,
        supports_reasoning=True,
        reasoning_supported_modes=frozenset(
            {ReasoningMode.AUTO, ReasoningMode.ENABLED, ReasoningMode.DISABLED}
        ),
        reasoning_default_mode=ReasoningMode.ENABLED,
        reasoning_efforts=("low", "high", "max"),
    )


def test_request_evidence_normalizes_the_thinking_flag() -> None:
    captured: dict[str, httpx.Request] = {}

    def handler(incoming: httpx.Request) -> httpx.Response:
        captured["request"] = incoming
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-text-1",
                "model": "fixture-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    async def scenario() -> object:
        gateway, client = _gateway(handler, profile=_thinking_profile())
        try:
            return await gateway.infer(
                _request(reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED))
            )
        finally:
            await client.aclose()

    response = asyncio.run(scenario())
    payload = json.loads(captured["request"].content)
    evidence = response.request_evidence
    assert payload["thinking"] == {"type": "enabled"}
    assert evidence is not None
    assert evidence.request_parameters["thinking_mode"] == "enabled"
    assert "thinking" not in evidence.request_parameters
    assert '"thinking"' not in json.dumps(evidence.to_dict())


def test_thinking_mode_evidence_survives_journal_event_projection() -> None:
    evidence = ModelRequestEvidence(
        request_hash="a" * 64,
        messages_hash="b" * 64,
        provider_id="fixture-provider",
        model_id="fixture-model",
        streaming=True,
        request_parameters={"thinking_mode": "enabled"},
    )

    completed = EventProjector().model_completed(
        event_id="event-1",
        run_id="run-1",
        sequence=1,
        occurred_at=FIXED_NOW,
        model_call_id="model-call-1",
        decision_kind="final",
        finish_reason="stop",
        usage=None,
        request_evidence=evidence.to_dict(),
    )

    assert completed.payload["request_evidence"]["request_parameters"] == {
        "thinking_mode": "enabled"
    }
    assert ModelRequestEvidence.from_dict(completed.payload["request_evidence"]) == evidence
    projected = public_event(completed)
    assert "request_evidence" not in projected.payload


def test_request_evidence_rejects_the_raw_thinking_key() -> None:
    with pytest.raises(ContractValidationError):
        ModelRequestEvidence(
            request_hash="a" * 64,
            messages_hash="b" * 64,
            provider_id="fixture-provider",
            model_id="fixture-model",
            streaming=True,
            request_parameters={"thinking": {"type": "enabled"}},
        )


class _FailingStreamModel:
    def __init__(self, facts: list[object]) -> None:
        self._facts = facts

    async def stream_control(self, request: ModelRequest) -> object:
        for fact in self._facts:
            yield fact


async def _passthrough(awaitable: object) -> object:
    return await awaitable  # type: ignore[misc]


def test_validated_stream_surfaces_failure_evidence() -> None:
    evidence = _evidence()
    model = _FailingStreamModel(
        [
            ModelStreamOpened(
                model_call_id="model-call-1",
                provider_id="fixture-provider",
                ordered_offset=0,
            ),
            ModelStreamFailed(
                model_call_id="model-call-1",
                error_code="provider_protocol_error",
                ordered_offset=1,
                request_evidence=evidence,
            ),
        ]
    )

    async def scenario() -> None:
        async for _ in validated_model_stream(
            model,  # type: ignore[arg-type]
            _request(),
            await_controlled=_passthrough,
        ):
            pass

    with pytest.raises(ModelStreamFailureError) as raised:
        asyncio.run(scenario())
    assert raised.value.request_evidence == evidence
