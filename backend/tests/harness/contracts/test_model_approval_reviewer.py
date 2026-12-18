from __future__ import annotations

import asyncio
from dataclasses import replace

from tests.harness.support import make_context

from harness_adapters.model.approval_reviewer import ModelGatewayApprovalReviewer
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewRequest,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ProviderCapabilities,
    UsageAvailability,
)


class _Model:
    provider_id = "fake-provider"
    capabilities = ProviderCapabilities(
        supports_tools=True,
        supports_stream=True,
        supports_structured_output=True,
        supports_parallel_tool_calls=False,
        usage_availability=UsageAvailability.UNKNOWN,
    )

    def __init__(self, content: str) -> None:
        self.content = content
        self.request: ModelRequest | None = None

    async def infer(self, request: ModelRequest) -> ModelResponse:
        self.request = request
        return ModelResponse(
            model_call_id=request.model_call_id,
            provider_id=self.provider_id,
            model_id="fake-model",
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(disposition=Disposition.ANSWERED, content=self.content),
            ),
            finish_reason=FinishReason.STOP,
        )

    def stream_control(self, request: ModelRequest):
        raise AssertionError("review must not stream")

    def stream(self, request: ModelRequest):
        raise AssertionError("review must not stream")


def _request() -> ApprovalReviewRequest:
    snapshot = ContextBuilder(
        system_instruction="Review this exact call.",
        model_context_limit=2048,
        reserved_output_tokens=128,
    ).build(
        execution_context=make_context(),
        model_call_id="review-call-1",
        user_text='{"task":"Update my list"}',
        user_ref="approval-review:inv-1",
    )
    return ApprovalReviewRequest(
        context_snapshot=snapshot.to_dict(),
        run_id="run-1",
        trace_id="trace-1",
        invocation_id="inv-1",
        task="Update my list",
        capability_id="library.update",
        capability_version="1.0.0",
        action_id="update",
        arguments={"media_id": "m-1"},
        risk_class="medium",
        effect_class="write",
        policy_version="policy-1",
    )


def test_model_gateway_reviewer_uses_tool_free_non_stream_request() -> None:
    model = _Model('{"decision":"approve","reason":"Within requested scope."}')
    reviewer = ModelGatewayApprovalReviewer(model)  # type: ignore[arg-type]

    result = asyncio.run(reviewer.review(_request()))

    assert result.decision is ApprovalReviewDecision.APPROVE
    assert model.request is not None
    assert model.request.tool_definitions == ()
    assert model.request.stream is False
    assert model.request.response_schema is not None


def test_model_gateway_reviewer_requests_generic_json_in_json_object_mode() -> None:
    model = _Model('{"decision":"approve","reason":"Within requested scope."}')
    model.capabilities = replace(_Model.capabilities, structured_output_mode="json_object")
    reviewer = ModelGatewayApprovalReviewer(model)  # type: ignore[arg-type]

    result = asyncio.run(reviewer.review(_request()))

    assert result.decision is ApprovalReviewDecision.APPROVE
    assert model.request is not None
    assert model.request.response_schema is None
    assert model.request.required_provider_features == frozenset({"structured_output"})


def test_model_gateway_reviewer_escalates_invalid_output() -> None:
    reviewer = ModelGatewayApprovalReviewer(_Model("not-json"))  # type: ignore[arg-type]

    result = asyncio.run(reviewer.review(_request()))

    assert result.decision is ApprovalReviewDecision.ESCALATE
    assert result.reason == "review_output_invalid"
