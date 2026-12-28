"""Batch02 安全测试：拒绝路径不产生工具调用，身份/策略来自可信上下文。"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.approval_reviewer import ScriptedApprovalReviewer
from harness_adapters.fakes.models import (
    FakeModelA,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.approval import AutoReviewOutcome, approval_projection
from harness_core.contracts.approval_reviewer import ApprovalReviewDecision, ApprovalReviewResult
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.events import public_event
from harness_core.contracts.execution import PermissionMode, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.tools import (
    EffectClass,
    IdempotencyRequirement,
    ToolErrorCategory,
    ToolInvocation,
    ToolStatus,
)
from harness_core.events.projector import EventProjector
from harness_core.policy.authorization import ToolPolicy
from harness_core.runtime.engine import RunOutcome


def _scripted(*proposals: ToolProposal) -> ScriptedModel:
    first = ModelDecision(kind=DecisionKind.INVOKE, proposals=proposals)
    final = ModelDecision(
        kind=DecisionKind.FINAL,
        final=FinalAnswer(disposition=Disposition.ANSWERED, content="已处理。"),
    )
    return ScriptedModel(
        provider_id="scripted-security",
        model_id="scripted-security",
        turns=(
            ScriptedTurn(decision=first, finish_reason=FinishReason.TOOL_PROPOSALS),
            ScriptedTurn(decision=final, finish_reason=FinishReason.STOP),
        ),
        capabilities=fake_model_capabilities(),
    )


def _run(
    model: object,
    *,
    context: object | None = None,
    definitions: object = (FAKE_SEARCH_CAPABILITY,),
    tool: object | None = None,
) -> tuple[RunOutcome, object]:
    port = tool or FakeReadOnlySearchTool()
    harness = make_runtime(
        model=model,  # type: ignore[arg-type]
        definitions=definitions,  # type: ignore[arg-type]
        tool=port,  # type: ignore[arg-type]
    )
    outcome = asyncio.run(
        harness.runtime.run(
            make_run_request(),
            context or make_context(),  # type: ignore[arg-type]
        )
    )
    return outcome, port


def _assert_rejected_without_dispatch(
    outcome: RunOutcome,
    tool: object,
    reason: str,
) -> None:
    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(tool.invocations) == 0
    assert outcome.observations
    observation = outcome.observations[0]
    assert observation.status is ToolStatus.REJECTED
    assert observation.error_code == reason


def test_empty_allowlist_rejects_all_tools() -> None:
    tool = FakeReadOnlySearchTool()
    outcome, _ = _run(FakeModelA(), context=make_context(capability_allowlist=()), tool=tool)
    _assert_rejected_without_dispatch(outcome, tool, "capability_not_allowed")


def test_capability_not_in_allowlist_is_rejected() -> None:
    tool = FakeReadOnlySearchTool()
    context = make_context(capability_allowlist=("other",))
    outcome, _ = _run(FakeModelA(), context=context, tool=tool)
    _assert_rejected_without_dispatch(outcome, tool, "capability_not_allowed")


def test_write_capability_without_approval_policy_is_rejected() -> None:
    tool = FakeReadOnlySearchTool()
    write_definition = replace(
        FAKE_SEARCH_CAPABILITY,
        effect_class=EffectClass.WRITE,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
    )
    outcome, _ = _run(FakeModelA(), definitions=(write_definition,), tool=tool)
    _assert_rejected_without_dispatch(outcome, tool, "approval_policy_missing")


def test_full_access_bypasses_approval_requirement_but_keeps_capability_scope_checks() -> None:
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        effect_class=EffectClass.WRITE,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        approval_policy_ref="synthetic-write-v1",
    )
    policy = ToolPolicy()
    allowed_context = make_context(capability_allowlist=(definition.capability_id,))

    decision = policy.authorize(definition, allowed_context, approval_bypassed=True)

    assert decision.allowed

    missing_policy_def = replace(definition, approval_policy_ref=None)
    missing_policy = policy.authorize(missing_policy_def, allowed_context, approval_bypassed=True)
    assert not missing_policy.allowed
    assert missing_policy.reason_code == "approval_policy_missing"

    denied_context = make_context(capability_allowlist=(), scopes=frozenset())
    denied = policy.authorize(definition, denied_context, approval_bypassed=True)

    assert not denied.allowed
    assert denied.reason_code == "capability_not_allowed"

    missing_scope_context = make_context(
        capability_allowlist=(definition.capability_id,),
        scopes=frozenset(),
    )
    missing_scope = policy.authorize(definition, missing_scope_context, approval_bypassed=True)

    assert not missing_scope.allowed
    assert missing_scope.reason_code == "missing_scope"


def test_full_access_dispatches_write_without_human_approval() -> None:
    tool = FakeReadOnlySearchTool()
    write_definition = replace(
        FAKE_SEARCH_CAPABILITY,
        effect_class=EffectClass.WRITE,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        approval_policy_ref="synthetic-write-v1",
    )
    harness = make_runtime(model=FakeModelA(), definitions=(write_definition,), tool=tool)
    request = replace(make_run_request(), permission_mode=PermissionMode.FULL_ACCESS)

    outcome = asyncio.run(harness.runtime.run(request, make_context()))
    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(tool.invocations) == 1


def test_auto_reviewer_approval_dispatches_the_bound_invocation() -> None:
    tool = FakeReadOnlySearchTool()
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        approval_policy_ref="approval-anime-search",
    )
    reviewer = ScriptedApprovalReviewer(
        results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
    )
    harness = make_runtime(
        model=FakeModelA(),
        definitions=(definition,),
        tool=tool,
        budget=make_budget(max_steps=20),
        approval_reviewer=reviewer,
    )
    request = replace(make_run_request(), permission_mode=PermissionMode.AUTO)
    outcome = asyncio.run(harness.runtime.run(request, make_context()))

    assert len(reviewer.requests) == 1
    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(tool.invocations) == 1
    assert reviewer.requests[0].invocation_id == tool.invocations[0].invocation_id
    evidence = tool.invocations[0].approval_review
    assert evidence is not None
    assert evidence.principal_kind == "user"
    assert evidence.arguments_digest == tool.invocations[0].arguments_digest


def test_auto_review_evidence_expires_and_policy_change_invalidates_it() -> None:
    now = [datetime(2026, 11, 27, tzinfo=UTC)]
    tool = FakeReadOnlySearchTool()
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        approval_policy_ref="approval-anime-search",
    )
    reviewer = ScriptedApprovalReviewer(
        results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
    )
    harness = make_runtime(
        model=FakeModelA(),
        definitions=(definition,),
        tool=tool,
        budget=make_budget(max_steps=20),
        approval_reviewer=reviewer,
        clock=lambda: now[0],
    )
    outcome = asyncio.run(
        harness.runtime.run(
            replace(make_run_request(), permission_mode=PermissionMode.AUTO),
            make_context(),
        )
    )
    invocation = tool.invocations[0]

    assert outcome.state.status is RunStatus.SUCCEEDED
    restored = ToolInvocation.from_dict(invocation.to_dict())
    assert restored == invocation
    assert harness.runtime._review_evidence_matches(restored, make_context())
    assert harness.runtime._review_evidence_matches(invocation, make_context())
    assert not harness.runtime._review_evidence_matches(
        invocation, make_context(policy_version="policy-revoked")
    )

    now[0] += timedelta(minutes=6)
    assert not harness.runtime._review_evidence_matches(invocation, make_context())


def test_approved_evidence_cannot_be_replayed_with_changed_invocation() -> None:
    tool = FakeReadOnlySearchTool()
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        approval_policy_ref="approval-anime-search",
    )
    reviewer = ScriptedApprovalReviewer(
        results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
    )
    harness = make_runtime(
        model=FakeModelA(),
        definitions=(definition,),
        tool=tool,
        budget=make_budget(max_steps=20),
        approval_reviewer=reviewer,
    )
    asyncio.run(
        harness.runtime.run(
            replace(make_run_request(), permission_mode=PermissionMode.AUTO),
            make_context(),
        )
    )
    invocation = tool.invocations[0]

    with pytest.raises(ContractValidationError, match="review evidence does not match"):
        replace(invocation, invocation_id="replayed-invocation")

    with pytest.raises(ContractValidationError, match="review evidence does not match"):
        replace(invocation, arguments={"query": "different-resource"}, arguments_digest="")


def test_sqlite_restart_restores_auto_mode_and_invocation_review_evidence(
    tmp_path: Path,
) -> None:
    journal_path = tmp_path / "permission-review.sqlite3"
    journal = SQLiteRunJournal(journal_path)
    tool = FakeReadOnlySearchTool()
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        approval_policy_ref="approval-anime-search",
    )
    reviewer = ScriptedApprovalReviewer(
        results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
    )
    harness = make_runtime(
        model=FakeModelA(),
        definitions=(definition,),
        tool=tool,
        journal=journal,
        budget=make_budget(max_steps=20),
        approval_reviewer=reviewer,
    )
    outcome = asyncio.run(
        harness.runtime.run(
            replace(make_run_request(), permission_mode=PermissionMode.AUTO),
            make_context(),
        )
    )
    invocation_id = tool.invocations[0].invocation_id
    journal.close()

    recovered_journal = SQLiteRunJournal(journal_path)
    recovered_state = asyncio.run(recovered_journal.load_run(outcome.state.run_id))
    recovered_invocation = asyncio.run(recovered_journal.load_invocation(invocation_id))
    recovered_journal.close()

    assert recovered_state is not None
    assert recovered_state.permission_mode is PermissionMode.AUTO
    assert recovered_invocation is not None
    assert recovered_invocation.approval_review is not None
    assert recovered_invocation == tool.invocations[0]


def test_auto_reviewer_escalation_waits_for_human_approval() -> None:
    tool = FakeReadOnlySearchTool()
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        approval_policy_ref="approval-anime-search",
    )
    reviewer = ScriptedApprovalReviewer(
        results=(
            ApprovalReviewResult(
                decision=ApprovalReviewDecision.ESCALATE,
                reason="目标作品和评分变化需要用户确认。",
            ),
        )
    )
    harness = make_runtime(
        model=FakeModelA(),
        definitions=(definition,),
        tool=tool,
        budget=make_budget(max_steps=20),
        approval_reviewer=reviewer,
    )
    request = replace(make_run_request(), permission_mode=PermissionMode.AUTO)

    outcome = asyncio.run(harness.runtime.run(request, make_context()))

    assert outcome.state.status is RunStatus.WAITING_APPROVAL
    assert not tool.invocations
    approval_id = outcome.state.pending_approval_ref
    assert isinstance(approval_id, str)
    approval = asyncio.run(harness.journal.load_approval(approval_id))
    assert approval is not None
    assert approval.review is not None
    assert approval.review.outcome is AutoReviewOutcome.ESCALATED
    assert approval.review.reason == "目标作品和评分变化需要用户确认。"
    assert approval.review.reviewer_id == "scripted-reviewer"
    assert approval.review.reviewer_version == "1.0"
    projection = approval_projection(approval)
    assert projection["review"]["outcome"] == "escalated"
    assert projection["review"]["reason"] == "目标作品和评分变化需要用户确认。"
    assert projection["available_authorization_scopes"] == ["once"]
    event = EventProjector().approval_requested(
        event_id="event-approval-1",
        approval=approval,
        sequence=1,
        occurred_at=approval.requested_at,
        step_id="step-1",
        model_call_id="call-1",
    )
    assert event.payload["review"]["outcome"] == "escalated"
    assert "reason" not in event.payload["review"]

    # Public event projection strips reviewer free text and internal evidence, including
    # for legacy persisted events that still carry the old payload shape.
    legacy_review = dict(event.payload["review"])
    legacy_review["reason"] = "legacy free text"
    legacy_event = replace(event, payload={**dict(event.payload), "review": legacy_review})
    public = public_event(legacy_event)
    assert "reason" not in public.payload["review"]
    assert "legacy free text" not in json.dumps(public.to_dict(), ensure_ascii=False)

    committed = asyncio.run(harness.journal.list_events(make_context().run_id))
    review_events = [item for item in committed if item.event_type.startswith("approval.review.")]
    assert [item.event_type for item in review_events] == [
        "approval.review.started",
        "approval.review.resolved",
        "approval.review.applied",
    ]
    resolved = review_events[1]
    assert resolved.payload["review_record"]["reason"] == "目标作品和评分变化需要用户确认。"
    public_resolved = public_event(resolved)
    assert "review_record" not in public_resolved.payload
    assert "evidence" not in public_resolved.payload
    assert "目标作品和评分变化需要用户确认。" not in json.dumps(
        public_resolved.to_dict(), ensure_ascii=False
    )
    assert review_events[2].payload["decision"] == "escalated"


def test_auto_reviewer_failure_falls_back_to_human_approval() -> None:
    tool = FakeReadOnlySearchTool()
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        approval_policy_ref="approval-anime-search",
    )
    reviewer = ScriptedApprovalReviewer(results=())
    harness = make_runtime(
        model=FakeModelA(),
        definitions=(definition,),
        tool=tool,
        budget=make_budget(max_steps=20),
        approval_reviewer=reviewer,
    )
    request = replace(make_run_request(), permission_mode=PermissionMode.AUTO)

    outcome = asyncio.run(harness.runtime.run(request, make_context()))

    assert len(reviewer.requests) == 1
    assert outcome.state.status is RunStatus.WAITING_APPROVAL
    assert not tool.invocations
    approval_id = outcome.state.pending_approval_ref
    assert isinstance(approval_id, str)
    approval = asyncio.run(harness.journal.load_approval(approval_id))
    assert approval is not None
    assert approval.review is not None
    assert approval.review.outcome is AutoReviewOutcome.FAILED
    assert approval.review.reason is None
    assert approval.review.reviewer_id == "scripted-reviewer"


def test_auto_reviewer_timeout_falls_back_to_human_approval() -> None:
    class _TimedOutReviewer:
        reviewer_id = "timed-out-reviewer"
        reviewer_version = "1.0"

        async def review(self, request):
            del request
            raise TimeoutError("review deadline elapsed")

    tool = FakeReadOnlySearchTool()
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        approval_policy_ref="approval-anime-search",
    )
    harness = make_runtime(
        model=FakeModelA(),
        definitions=(definition,),
        tool=tool,
        budget=make_budget(max_steps=20),
        approval_reviewer=_TimedOutReviewer(),
    )

    outcome = asyncio.run(
        harness.runtime.run(
            replace(make_run_request(), permission_mode=PermissionMode.AUTO),
            make_context(),
        )
    )

    assert outcome.state.status is RunStatus.WAITING_APPROVAL
    assert not tool.invocations
    approval_id = outcome.state.pending_approval_ref
    assert isinstance(approval_id, str)
    approval = asyncio.run(harness.journal.load_approval(approval_id))
    assert approval is not None
    assert approval.review is not None
    assert approval.review.outcome is AutoReviewOutcome.TIMED_OUT
    assert approval.review.reviewer_id == "timed-out-reviewer"


def test_approval_required_capability_waits_without_dispatch() -> None:
    tool = FakeReadOnlySearchTool()
    approved_definition = replace(
        FAKE_SEARCH_CAPABILITY,
        approval_policy_ref="approval-anime-search",
    )
    outcome, _ = _run(FakeModelA(), definitions=(approved_definition,), tool=tool)
    assert outcome.state.status is RunStatus.WAITING_APPROVAL
    assert outcome.state.pending_approval_ref is not None
    assert tool.invocations == ()


def test_missing_scope_is_rejected() -> None:
    tool = FakeReadOnlySearchTool()
    context = make_context(scopes=frozenset())
    outcome, _ = _run(FakeModelA(), context=context, tool=tool)
    _assert_rejected_without_dispatch(outcome, tool, "missing_scope")


def test_enum_violation_is_rejected_before_dispatch() -> None:
    tool = FakeReadOnlySearchTool()
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string", "enum": ["科幻"]}},
            "required": ["query"],
            "additionalProperties": False,
        },
    )
    proposal = ToolProposal(
        proposal_id="proposal-invalid-enum",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": "非法值"},
    )

    outcome, _ = _run(_scripted(proposal), definitions=(definition,), tool=tool)

    _assert_rejected_without_dispatch(outcome, tool, "invalid_arguments")


def test_unsupported_schema_constraint_fails_closed() -> None:
    tool = FakeReadOnlySearchTool()
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "optional": {"type": "string", "pattern": "^only-this$"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    )
    proposal = ToolProposal(
        proposal_id="proposal-unsupported-schema",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": "非法值"},
    )

    outcome, _ = _run(_scripted(proposal), definitions=(definition,), tool=tool)

    _assert_rejected_without_dispatch(outcome, tool, "invalid_arguments")


def test_unknown_capability_is_rejected_before_dispatch() -> None:
    proposal = ToolProposal(
        proposal_id="proposal-missing",
        capability_id="missing",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": "科幻"},
    )
    tool = FakeReadOnlySearchTool()
    outcome, _ = _run(_scripted(proposal), tool=tool)
    _assert_rejected_without_dispatch(outcome, tool, "unknown_capability")


def test_invalid_arguments_are_rejected_before_dispatch() -> None:
    proposal = ToolProposal(
        proposal_id="proposal-invalid",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={},
    )
    tool = FakeReadOnlySearchTool()
    outcome, _ = _run(_scripted(proposal), tool=tool)
    _assert_rejected_without_dispatch(outcome, tool, "invalid_arguments")


def test_prepared_invocation_uses_trusted_identity_not_proposal_fields() -> None:
    context = make_context(principal_id="user-7", tenant_id="tenant-7")
    tool = FakeReadOnlySearchTool()
    outcome, _ = _run(FakeModelA(), context=context, tool=tool)
    assert outcome.state.status is RunStatus.SUCCEEDED
    invocation = tool.invocations[0]
    assert invocation.trusted_principal_id == "user-7"
    assert invocation.trusted_tenant_id == "tenant-7"
    assert "tenant_id" not in invocation.arguments
    assert invocation.arguments_digest.startswith("sha256:")


def test_rejection_observation_is_untrusted_data_not_instruction() -> None:
    context = make_context(capability_allowlist=())
    outcome, _ = _run(FakeModelA(), context=context)
    last_message = outcome.model_requests[1].messages[-1]
    assert last_message.role.value == "user"
    assert last_message.trust.value == "untrusted_data"
    assert last_message.source.kind.value == "tool_result"


def test_rejection_event_records_authorization_category() -> None:
    tool = FakeReadOnlySearchTool()
    outcome, _ = _run(FakeModelA(), context=make_context(capability_allowlist=()), tool=tool)
    failed_event = next(event for event in outcome.events if event.event_type == "tool.failed")
    assert failed_event.payload["status"] == "rejected"
    assert failed_event.payload["error_category"] == ToolErrorCategory.AUTHORIZATION.value
    assert failed_event.payload["error_code"] == "capability_not_allowed"
