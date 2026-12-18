"""Contract checks for private control facts and safe public model progress."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import (
    DecisionKind,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamEvent,
    ModelStreamFact,
    ModelStreamFailed,
    ModelStreamOpened,
    ModelTextDelta,
    ModelToolCallBlockClosed,
    ProviderToolBlockFinalityUnsupported,
    StreamEventKind,
    ToolProposal,
    ToolProposalReady,
)
from harness_core.contracts.tools import ToolDefinitionProjection
from harness_core.runtime.model_calls import ModelStreamFailureError, validated_model_stream


def _public_event(kind: StreamEventKind, payload: dict[str, object]) -> ModelStreamEvent:
    return ModelStreamEvent(
        model_call_id="model-stream-1",
        kind=kind,
        ordered_offset=0,
        safe_payload=payload,
    )


def _request(
    *,
    stream: bool = True,
    tool_definitions: tuple[ToolDefinitionProjection, ...] = (),
) -> ModelRequest:
    return ModelRequest(
        model_call_id="model-stream-1",
        run_id="run-stream-1",
        trace_id="trace-stream-1",
        messages=(
            ContextMessage(
                role=MessageRole.USER,
                content="search",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-1"),
            ),
        ),
        required_provider_features=frozenset({"tools"})
        | (frozenset({"stream"}) if stream else frozenset()),
        tool_definitions=tool_definitions,
        stream=stream,
    )


def _streamed_proposal(proposal_id: str) -> ToolProposal:
    return ToolProposal(
        proposal_id=proposal_id,
        capability_id="catalog",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": "science fiction"},
    )


def _model_response(proposal: ToolProposal) -> ModelResponse:
    return ModelResponse(
        model_call_id="model-stream-1",
        provider_id="scripted",
        model_id="scripted-1",
        decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )


def test_public_stream_rejects_legacy_serialized_tool_proposal_chunks() -> None:
    with pytest.raises(ContractValidationError):
        _public_event(
            StreamEventKind.TOOL_PROPOSAL_DELTA,
            {
                "format": "proposal-json-ascii-v1",
                "proposal_index": 0,
                "chunk_index": 0,
                "chunk_count": 1,
                "proposal_json_chunk": '{"arguments":{"query":"private"}}',
            },
        )


def test_public_completion_rejects_internal_decision_fields() -> None:
    with pytest.raises(ContractValidationError):
        _public_event(
            StreamEventKind.COMPLETED,
            {
                "finish_reason": "tool_proposals",
                "decision_kind": "invoke",
                "proposal_count": 1,
            },
        )


def test_public_text_progress_accepts_only_text_and_refusal_projection() -> None:
    event = _public_event(
        StreamEventKind.TEXT_DELTA,
        {"text": "I cannot help with that request.", "disposition": "refused"},
    )

    assert event.to_dict()["safe_payload"] == {
        "text": "I cannot help with that request.",
        "disposition": "refused",
    }


def test_public_stream_rejects_untrusted_error_text() -> None:
    with pytest.raises(ContractValidationError):
        _public_event(
            StreamEventKind.FAILED,
            {"error": "CREDENTIAL-CANARY provider response body"},
        )

    with pytest.raises(ContractValidationError):
        ModelStreamEvent.from_dict(
            {
                "model_call_id": "model-stream-1",
                "kind": "failed",
                "ordered_offset": 0,
                "safe_payload": {"error": "provider detail: CREDENTIAL-CANARY"},
            }
        )

    assert _public_event(
        StreamEventKind.FAILED,
        {"error": "provider_http_429"},
    ).safe_payload == {"error": "provider_http_429"}


def test_model_text_delta_enforces_utf8_byte_limit_in_core_contract() -> None:
    with pytest.raises(ContractValidationError):
        ModelTextDelta(
            model_call_id="model-stream-1",
            text="雪" * 1_366,
            ordered_offset=0,
        )

    with pytest.raises(ContractValidationError):
        _public_event(
            StreamEventKind.TEXT_DELTA,
            {"text": "x" * 4_097},
        )

    accepted = ModelTextDelta(
        model_call_id="model-stream-1",
        text="x" * 4_096,
        ordered_offset=0,
    )
    event = ModelStreamEvent.project(accepted, ordered_offset=0)
    assert event is not None
    assert len(event.safe_payload["text"].encode("utf-8")) == 4_096


def test_internal_stream_failure_rejects_untrusted_error_text() -> None:
    with pytest.raises(ContractValidationError):
        ModelStreamFailed(
            model_call_id="model-stream-1",
            error_code="CREDENTIAL-CANARY-provider-response-body",
            ordered_offset=0,
        )

    failure = ModelStreamFailed(
        model_call_id="model-stream-1",
        error_code="provider_http_429",
        ordered_offset=0,
    )
    assert failure.error_code == "provider_http_429"


def test_stream_failure_accepts_local_limit_diagnostics() -> None:
    failure = ModelStreamFailed(
        model_call_id="model-stream-1",
        error_code="provider_stream_limit_exceeded",
        ordered_offset=0,
        limit="bytes",
        frames=3,
        content_bytes=99,
    )
    assert failure.limit == "bytes"
    assert failure.frames == 3
    assert failure.content_bytes == 99

    with pytest.raises(ContractValidationError):
        ModelStreamFailed(
            model_call_id="model-stream-1",
            error_code="provider_stream_limit_exceeded",
            ordered_offset=0,
            limit="provider",
            frames=3,
            content_bytes=99,
        )
    with pytest.raises(ContractValidationError):
        ModelStreamFailed(
            model_call_id="model-stream-1",
            error_code="provider_stream_limit_exceeded",
            ordered_offset=0,
            limit="frames",
            frames=-1,
            content_bytes=0,
        )
    with pytest.raises(ContractValidationError):
        ModelStreamFailed(
            model_call_id="model-stream-1",
            error_code="provider_stream_limit_exceeded",
            ordered_offset=0,
            frames=3,
            content_bytes=99,
        )


def test_scripted_tool_proposal_becomes_ready_only_after_block_close() -> None:
    assert callable(getattr(ScriptedModel, "stream_control", None))
    proposal = ToolProposal(
        proposal_id="tool-call-1",
        capability_id="catalog",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": "science fiction"},
    )
    turn = ScriptedTurn(
        decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )
    model = ScriptedModel(
        provider_id="scripted",
        model_id="scripted-1",
        turns=(turn,),
        capabilities=fake_model_capabilities(),
    )

    async def collect() -> list[object]:
        return [event async for event in model.stream_control(_request())]

    events = asyncio.run(collect())
    names = [type(event).__name__ for event in events]
    block_closed = names.index("ModelToolCallBlockClosed")
    proposal_ready = names.index("ToolProposalReady")

    assert names[0] == "ModelStreamOpened"
    assert block_closed < proposal_ready < names.index("ModelCompleted")
    chunks = [event for event in events if type(event).__name__ == "ModelToolCallChunk"]
    assert chunks
    assert "".join(event.tool_name_delta for event in chunks) == "search"
    assert "".join(event.arguments_delta for event in chunks) == '{"query":"science fiction"}'
    assert not any(hasattr(event, "to_dict") for event in events)

    reference_model = ScriptedModel(
        provider_id="scripted",
        model_id="scripted-1",
        turns=(turn,),
        capabilities=fake_model_capabilities(),
    )
    expected = asyncio.run(reference_model.infer(_request(stream=False)))
    terminal = next(event for event in events if type(event).__name__ == "ModelCompleted")
    assert terminal.response == expected


def test_finality_unsupported_after_ready_proposal_is_rejected() -> None:
    proposal = _streamed_proposal("provider-tool-1")
    request = _request(
        tool_definitions=(
            ToolDefinitionProjection(
                capability_id="catalog",
                capability_version="1.0.0",
                action_id="search",
                description="Search catalog",
                input_schema={"type": "object"},
            ),
        )
    )

    class _Model:
        async def stream_control(self, _request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
            yield ModelStreamOpened(
                model_call_id="model-stream-1",
                provider_id="scripted",
                ordered_offset=0,
            )
            yield ModelToolCallBlockClosed(
                model_call_id="model-stream-1",
                proposal_index=0,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=1,
            )
            yield ToolProposalReady(
                model_call_id="model-stream-1",
                proposal_index=0,
                proposal=proposal,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=2,
            )
            yield ProviderToolBlockFinalityUnsupported(
                model_call_id="model-stream-1",
                provider_id="scripted",
                ordered_offset=3,
            )
            yield ModelCompleted(
                model_call_id="model-stream-1",
                response=_model_response(proposal),
                ordered_offset=4,
            )

    async def collect() -> None:
        async for _ in validated_model_stream(_Model(), request, await_controlled=lambda op: op):
            pass

    with pytest.raises(ModelStreamFailureError, match="model_protocol_conflict"):
        asyncio.run(collect())


def test_ready_proposal_provider_id_must_match_closed_block() -> None:
    proposal = _streamed_proposal("provider-tool-b")
    request = _request()

    class _Model:
        async def stream_control(self, _request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
            yield ModelStreamOpened(
                model_call_id="model-stream-1",
                provider_id="scripted",
                ordered_offset=0,
            )
            yield ModelToolCallBlockClosed(
                model_call_id="model-stream-1",
                proposal_index=0,
                provider_tool_id="provider-tool-a",
                ordered_offset=1,
            )
            yield ToolProposalReady(
                model_call_id="model-stream-1",
                proposal_index=0,
                proposal=proposal,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=2,
            )
            yield ModelCompleted(
                model_call_id="model-stream-1",
                response=_model_response(proposal),
                ordered_offset=3,
            )

    async def collect() -> None:
        async for _ in validated_model_stream(_Model(), request, await_controlled=lambda op: op):
            pass

    with pytest.raises(ModelStreamFailureError, match="model_protocol_conflict"):
        asyncio.run(collect())
