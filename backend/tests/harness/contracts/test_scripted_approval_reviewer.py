from __future__ import annotations

import asyncio

from tests.harness.support import make_context

from harness_adapters.fakes.approval_reviewer import ScriptedApprovalReviewer
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewRequest,
    ApprovalReviewResult,
)


def _review_snapshot():
    return ContextBuilder(
        system_instruction="Review one exact proposed invocation.",
        model_context_limit=2048,
        reserved_output_tokens=128,
    ).build(
        execution_context=make_context(),
        model_call_id="review-model-1",
        user_text='{"task":"Update my list"}',
        user_ref="approval-review:inv-1",
    )


def test_scripted_reviewer_returns_configured_result_and_records_request() -> None:
    expected = ApprovalReviewResult(decision=ApprovalReviewDecision.ESCALATE)
    reviewer = ScriptedApprovalReviewer(results=(expected,))
    request = ApprovalReviewRequest(
        context_snapshot=_review_snapshot().to_dict(),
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

    result = asyncio.run(reviewer.review(request))

    assert result is expected
    assert reviewer.requests == [request]
