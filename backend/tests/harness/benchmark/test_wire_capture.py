"""Offline probe that captures the rendered wire payload for a model call."""

from __future__ import annotations

import asyncio
import json

from benchmark.adapters.wire_capture import (
    CAPTURED,
    PROBE_API_KEY,
    PROBE_FAILED,
    PROBE_MODEL,
    STREAM_UNSUPPORTED,
    WireProbeGateway,
    WireProbeRecorder,
    wire_payload_sha256,
)

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ModelUsage,
)
from harness_core.contracts.tools import ToolDefinitionProjection


def _message(role: MessageRole, content: str, ref_id: str) -> ContextMessage:
    return ContextMessage(
        role=role,
        content=content,
        trust=(
            TrustLabel.TRUSTED_INSTRUCTION
            if role is MessageRole.SYSTEM
            else TrustLabel.UNTRUSTED_DATA
        ),
        source=SourceRef(
            kind=SourceKind.INSTRUCTION if role is MessageRole.SYSTEM else SourceKind.USER_INPUT,
            ref_id=ref_id,
        ),
    )


def _tool_definitions() -> tuple[ToolDefinitionProjection, ...]:
    return (
        ToolDefinitionProjection(
            capability_id="anime-search",
            capability_version="1.0.0",
            action_id="search",
            description="Search anime",
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        ),
    )


def _request(
    *,
    model_call_id: str = "model-call-1",
    run_id: str = "run-1",
    user_content: str = "Search the catalog",
    stream: bool = False,
    required_provider_features: frozenset[str] = frozenset(),
) -> ModelRequest:
    return ModelRequest(
        model_call_id=model_call_id,
        run_id=run_id,
        trace_id="private-trace-id",
        messages=(
            _message(MessageRole.SYSTEM, "Trusted policy prefix", "policy"),
            _message(MessageRole.USER, user_content, "query"),
        ),
        tool_definitions=_tool_definitions(),
        required_provider_features=required_provider_features,
        stream=stream,
    )


def _turn(content: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
        usage=ModelUsage(input_tokens=7, output_tokens=3),
    )


def _scripted(*, turns: int = 1) -> ScriptedModel:
    return ScriptedModel(
        provider_id="scripted-provider",
        model_id="scripted-model",
        turns=tuple(_turn(f"answer-{index}") for index in range(turns)),
        capabilities=fake_model_capabilities(),
    )


def test_infer_records_rendered_payload_without_credentials() -> None:
    async def scenario() -> None:
        recorder = WireProbeRecorder()
        wrapped = WireProbeGateway(_scripted(), recorder)
        try:
            await wrapped.infer(_request())
        finally:
            await wrapped.aclose()

        assert len(recorder) == 1
        capture = recorder.captures[0]
        assert capture.model_call_id == "model-call-1"
        assert capture.status == CAPTURED
        assert capture.error is None
        payload = capture.payload
        assert payload is not None
        assert payload["model"] == PROBE_MODEL
        assert payload["messages"][0]["role"] == "system"
        assert payload["messages"][1] == {
            "role": "user",
            "content": "Search the catalog",
        }
        assert payload["tools"]
        assert payload["parallel_tool_calls"] is False

        rendered = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        assert PROBE_API_KEY not in rendered
        assert "authorization" not in rendered.lower()
        assert capture.request_sha256 == wire_payload_sha256(payload)
        assert recorder.by_call_id()["model-call-1"] is capture

    asyncio.run(scenario())


def test_infer_passes_wrapped_response_and_requests_through() -> None:
    async def scenario() -> None:
        recorder = WireProbeRecorder()
        inner = _scripted()
        wrapped = WireProbeGateway(inner, recorder)
        request = _request()
        direct = _scripted()
        try:
            response = await wrapped.infer(request)
            expected = await direct.infer(request)
        finally:
            await wrapped.aclose()

        assert response == expected
        assert wrapped.requests == inner.requests
        assert wrapped.requests == (request,)
        assert len(recorder) == 1

    asyncio.run(scenario())


def test_probe_failure_is_recorded_and_real_response_still_returned() -> None:
    async def scenario() -> None:
        recorder = WireProbeRecorder()
        inner = _scripted()
        wrapped = WireProbeGateway(inner, recorder)
        # The offline scripted model accepts this feature, but the probe profile
        # cannot validate a structured-output requirement without a schema.
        request = _request(required_provider_features=frozenset({"structured_output"}))
        try:
            response = await wrapped.infer(request)
        finally:
            await wrapped.aclose()

        assert wrapped.probe_calls == 1
        assert len(recorder) == 1
        capture = recorder.captures[0]
        assert capture.status == PROBE_FAILED
        assert capture.payload is None
        assert capture.request_sha256 is None
        assert capture.error is not None
        assert response.decision.kind is DecisionKind.FINAL
        assert response.finish_reason is FinishReason.STOP

    asyncio.run(scenario())


def test_request_sha256_is_stable_for_identical_payloads() -> None:
    async def scenario() -> None:
        recorder = WireProbeRecorder()
        wrapped = WireProbeGateway(_scripted(turns=3), recorder)
        try:
            await wrapped.infer(_request(model_call_id="call-1"))
            await wrapped.infer(_request(model_call_id="call-2"))
            await wrapped.infer(_request(model_call_id="call-3", user_content="Different question"))
        finally:
            await wrapped.aclose()

        first, second, third = recorder.captures
        assert first.request_sha256 is not None
        assert first.request_sha256 == second.request_sha256
        assert third.request_sha256 != first.request_sha256
        assert second.model_call_id == "call-2"

    asyncio.run(scenario())


def test_stream_requests_are_recorded_without_probing() -> None:
    async def scenario() -> None:
        recorder = WireProbeRecorder()
        inner = _scripted()
        wrapped = WireProbeGateway(inner, recorder)
        request = _request(stream=True)
        try:
            response = await wrapped.infer(request)
        finally:
            await wrapped.aclose()

        assert wrapped.probe_calls == 0
        assert len(recorder) == 1
        capture = recorder.captures[0]
        assert capture.status == STREAM_UNSUPPORTED
        assert capture.payload is None
        assert capture.request_sha256 is None
        assert response.finish_reason is FinishReason.STOP
        assert wrapped.requests == (request,)

    asyncio.run(scenario())


def test_probe_normalises_volatile_identifiers_in_payload() -> None:
    async def scenario() -> None:
        recorder = WireProbeRecorder()
        wrapped = WireProbeGateway(_scripted(), recorder)
        content = "run-" + "a" * 32 + " inv-" + "b" * 64 + " collapse:" + "c" * 64
        try:
            await wrapped.infer(_request(user_content=content))
        finally:
            await wrapped.aclose()

        capture = recorder.captures[0]
        payload = capture.payload
        assert payload is not None
        assert payload["messages"][1]["content"] == "run-<id> inv-<id> collapse:<id>"
        assert capture.request_sha256 == wire_payload_sha256(payload)

    asyncio.run(scenario())
