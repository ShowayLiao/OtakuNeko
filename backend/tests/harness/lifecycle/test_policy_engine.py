"""P3：approval.policy 经真实 Runtime 路径的权限模式集成测试。"""

from __future__ import annotations

import asyncio
from dataclasses import replace

from tests.harness.batch02_support import RuntimeHarness, make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.approval_reviewer import ScriptedApprovalReviewer
from harness_adapters.fakes.models import FakeModelA
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY
from harness_core.contracts.approval_policy import (
    ApprovalPolicyDecision,
    ApprovalPolicyRequest,
)
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewResult,
)
from harness_core.contracts.execution import PermissionMode, RunStatus
from harness_core.contracts.tools import ToolStatus
from harness_core.runtime.engine import RunOutcome


class _FixedPolicy:
    def __init__(self, decision: ApprovalPolicyDecision, *, policy_id: str) -> None:
        self.policy_id = policy_id
        self.policy_version = "1.0"
        self._decision = decision
        self.requests: list[ApprovalPolicyRequest] = []

    async def decide(self, request: ApprovalPolicyRequest) -> ApprovalPolicyDecision:
        self.requests.append(request)
        return self._decision


def _run(
    mode: PermissionMode,
    *,
    definitions: tuple[object, ...] = (FAKE_SEARCH_CAPABILITY,),
    **runtime_kwargs: object,
) -> tuple[RunOutcome, RuntimeHarness]:
    harness = make_runtime(  # type: ignore[arg-type]
        model=FakeModelA(),
        definitions=definitions,  # type: ignore[arg-type]
        budget=make_budget(max_steps=8),
        **runtime_kwargs,
    )
    outcome = asyncio.run(
        harness.runtime.run(
            replace(make_run_request(), permission_mode=mode),
            make_context(),
        )
    )
    return outcome, harness


def test_deny_policy_blocks_dispatch_in_full_access_mode() -> None:
    deny = _FixedPolicy(ApprovalPolicyDecision.DENY, policy_id="block-search")
    outcome, harness = _run(PermissionMode.FULL_ACCESS, approval_policies=(deny,))

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(harness.tool.invocations) == 0
    assert outcome.observations[0].status is ToolStatus.REJECTED
    assert outcome.observations[0].error_code == "approval_policy_denied"
    assert len(deny.requests) == 1
    assert deny.requests[0].permission_mode == "full_access"
    assert deny.requests[0].capability_id == FAKE_SEARCH_CAPABILITY.capability_id
    assert deny.requests[0].arguments == {"query": "科幻"}


def test_deny_policy_blocks_dispatch_in_manual_mode() -> None:
    deny = _FixedPolicy(ApprovalPolicyDecision.DENY, policy_id="block-search")
    outcome, harness = _run(PermissionMode.MANUAL, approval_policies=(deny,))

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(harness.tool.invocations) == 0
    assert outcome.observations[0].status is ToolStatus.REJECTED
    assert outcome.observations[0].error_code == "approval_policy_denied"


def test_require_human_policy_forces_manual_approval_in_auto_mode() -> None:
    human = _FixedPolicy(
        ApprovalPolicyDecision.REQUIRE_HUMAN_APPROVAL,
        policy_id="human-only",
    )
    reviewer = ScriptedApprovalReviewer(
        results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
    )
    outcome, harness = _run(
        PermissionMode.AUTO,
        approval_policies=(human,),
        approval_reviewer=reviewer,
    )

    assert outcome.state.status is RunStatus.WAITING_APPROVAL
    assert len(harness.tool.invocations) == 0
    assert reviewer.requests == []
    approval_id = outcome.state.pending_approval_ref
    assert isinstance(approval_id, str)
    approval = asyncio.run(harness.journal.load_approval(approval_id))
    assert approval is not None
    assert approval.review is None


def test_abstain_policy_keeps_legacy_auto_review_routing() -> None:
    abstain = _FixedPolicy(ApprovalPolicyDecision.ABSTAIN, policy_id="abstain")
    reviewer = ScriptedApprovalReviewer(
        results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
    )
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        approval_policy_ref="approval-anime-search",
    )
    outcome, harness = _run(
        PermissionMode.AUTO,
        definitions=(definition,),
        approval_policies=(abstain,),
        approval_reviewer=reviewer,
    )

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(harness.tool.invocations) == 1
    assert len(reviewer.requests) == 1
    assert abstain.requests
