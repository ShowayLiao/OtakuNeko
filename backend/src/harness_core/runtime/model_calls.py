"""Validated internal model-stream consumption for Runtime coordination."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable

from harness_core.contracts.models import (
    ModelCompleted,
    ModelRequest,
    ModelRequestEvidence,
    ModelStreamFact,
    ModelStreamFailed,
    ModelStreamOpened,
    ModelTextDelta,
    ModelToolCallBlockClosed,
    ModelToolCallChunk,
    ProviderToolBlockFinalityUnsupported,
    ToolProposal,
    ToolProposalReady,
)
from harness_core.ports.models import ModelGateway


class ModelStreamFailureError(Exception):
    def __init__(
        self,
        error_code: str,
        *,
        limit: str | None = None,
        frames: int | None = None,
        content_bytes: int | None = None,
        request_evidence: ModelRequestEvidence | None = None,
    ) -> None:
        self.error_code = error_code
        self.limit = limit
        self.frames = frames
        self.content_bytes = content_bytes
        self.request_evidence = request_evidence
        super().__init__(error_code)


async def validated_model_stream(
    model: ModelGateway,
    request: ModelRequest,
    *,
    await_controlled: Callable[[Awaitable[ModelStreamFact]], Awaitable[ModelStreamFact]],
) -> AsyncIterator[ModelStreamFact]:
    """Yield validated provider facts; terminal success waits for stream exhaustion."""

    iterator = model.stream_control(request).__aiter__()
    opened = False
    finality_unsupported = False
    closed_proposals: dict[int, str | None] = {}
    ready_proposals: list[ToolProposal] = []
    terminal: ModelCompleted | None = None
    exhausted = False
    try:
        while True:
            try:
                fact = await await_controlled(iterator.__anext__())
            except StopAsyncIteration:
                exhausted = True
                break
            if terminal is not None:
                raise ModelStreamFailureError("model_protocol_conflict")
            if fact.model_call_id != request.model_call_id:
                raise ModelStreamFailureError("invalid_model_response")
            if isinstance(fact, ModelStreamOpened):
                if opened:
                    raise ModelStreamFailureError("model_protocol_conflict")
                opened = True
            elif isinstance(fact, ProviderToolBlockFinalityUnsupported):
                if (
                    not opened
                    or finality_unsupported
                    or not request.tool_definitions
                    or ready_proposals
                ):
                    raise ModelStreamFailureError("model_protocol_conflict")
                finality_unsupported = True
            elif isinstance(fact, ModelTextDelta):
                if not opened:
                    raise ModelStreamFailureError("model_protocol_conflict")
            elif isinstance(fact, ModelToolCallChunk):
                if not opened or finality_unsupported or fact.proposal_index in closed_proposals:
                    raise ModelStreamFailureError("model_protocol_conflict")
            elif isinstance(fact, ModelToolCallBlockClosed):
                if not opened or finality_unsupported or fact.proposal_index in closed_proposals:
                    raise ModelStreamFailureError("model_protocol_conflict")
                closed_proposals[fact.proposal_index] = fact.provider_tool_id
            elif isinstance(fact, ToolProposalReady):
                if not opened or fact.proposal_index != len(ready_proposals):
                    raise ModelStreamFailureError("model_protocol_conflict")
                if not finality_unsupported and fact.proposal_index not in closed_proposals:
                    raise ModelStreamFailureError("model_protocol_conflict")
                if (
                    fact.provider_tool_id is not None
                    and fact.provider_tool_id != fact.proposal.proposal_id
                ):
                    raise ModelStreamFailureError("model_protocol_conflict")
                closed_provider_tool_id = closed_proposals.get(fact.proposal_index)
                if (
                    not finality_unsupported
                    and closed_provider_tool_id is not None
                    and fact.provider_tool_id is not None
                    and closed_provider_tool_id != fact.provider_tool_id
                ):
                    raise ModelStreamFailureError("model_protocol_conflict")
                ready_proposals.append(fact.proposal)
            elif isinstance(fact, ModelCompleted):
                if not opened:
                    raise ModelStreamFailureError("model_protocol_conflict")
                response = fact.response
                if response.model_call_id != request.model_call_id:
                    raise ModelStreamFailureError("invalid_model_response")
                if response.decision.proposals != tuple(ready_proposals):
                    raise ModelStreamFailureError("model_protocol_conflict")
                terminal = fact
            elif isinstance(fact, ModelStreamFailed):
                raise ModelStreamFailureError(
                    fact.error_code,
                    limit=fact.limit,
                    frames=fact.frames,
                    content_bytes=fact.content_bytes,
                    request_evidence=fact.request_evidence,
                )
            else:
                raise ModelStreamFailureError("model_protocol_error")
            if not isinstance(fact, ModelCompleted):
                yield fact
    finally:
        close = getattr(iterator, "aclose", None)
        if close is not None and not exhausted:
            await close()
    if terminal is None:
        raise ModelStreamFailureError("model_outcome_unknown")
    yield terminal


__all__ = ["ModelStreamFailureError", "validated_model_stream"]
