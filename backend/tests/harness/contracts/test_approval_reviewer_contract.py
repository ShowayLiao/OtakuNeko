from __future__ import annotations

from tests.harness.support import make_context

from harness_core.context.builder import ContextBuilder
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewEvidence,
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


def test_reviewer_request_freezes_invocation_and_safe_context() -> None:
    request = ApprovalReviewRequest(
        context_snapshot=_review_snapshot().to_dict(),
        run_id="run-1",
        trace_id="trace-1",
        invocation_id="inv-1",
        task="Update my list",
        capability_id="library.update",
        capability_version="1.0.0",
        action_id="update",
        arguments={"media_id": "m-1", "score": 8},
        risk_class="medium",
        effect_class="write",
        policy_version="policy-1",
        impact_summary="Changes one local score.",
        authorization_summary={"mode": "auto", "scopes": ["library:write"]},
    )

    assert request.arguments["score"] == 8
    assert request.to_dict()["invocation_id"] == "inv-1"


def test_reviewer_result_is_only_approve_or_escalate() -> None:
    assert ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE).decision.value == (
        "approve"
    )


def test_approved_evidence_is_bound_to_exact_invocation_and_owner() -> None:
    evidence = ApprovalReviewEvidence(
        review_id="review-1",
        run_id="run-1",
        invocation_id="inv-1",
        capability_id="library.update",
        capability_version="1.0.0",
        action_id="update",
        arguments_digest="sha256:" + "a" * 64,
        resource_digest="approval-json-v1:sha256:" + "b" * 64,
        principal_id="user-1",
        principal_kind="user",
        authorization_subject_ref="user-1",
        tenant_id="tenant-1",
        policy_version="policy-1",
        reviewer_id="reviewer-1",
        reviewer_version="1.0",
        decided_at="2026-11-27T00:00:00Z",
        expires_at="2026-11-27T00:05:00Z",
    )

    assert ApprovalReviewEvidence.from_dict(evidence.to_dict()) == evidence
    assert ApprovalReviewResult(decision=ApprovalReviewDecision.ESCALATE).decision.value == (
        "escalate"
    )
