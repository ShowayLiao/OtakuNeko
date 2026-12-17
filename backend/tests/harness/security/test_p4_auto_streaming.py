"""P4：auto 权限模式使用真实流式调用，评审必须等模型终结并结算预算后才发生。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.approval_reviewer import ScriptedApprovalReviewer
from harness_adapters.fakes.models import fake_model_capabilities
from harness_core.contracts.approval import AutoReviewOutcome
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewResult,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import PermissionMode, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamFact,
    ModelStreamFailed,
    ModelStreamOpened,
    ModelTextDelta,
    ModelToolCallBlockClosed,
    ToolProposal,
    ToolProposalReady,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)

_WRITE_CAPABILITY = CapabilityDefinition(
    capability_id="anime",
    capability_version="1.0.0",
    action_id="save",
    description="Save an item after approval.",
    input_schema={
        "type": "object",
        "properties": {"resource_id": {"type": "string"}},
        "required": ["resource_id"],
        "additionalProperties": False,
    },
    output_schema={"type": "object", "properties": {"saved": {"type": "boolean"}}},
    effect_class=EffectClass.WRITE,
    risk_class=RiskClass.MEDIUM,
    permission_requirements=("anime:write",),
    approval_policy_ref="test-write-v1",
    timeout_seconds=5.0,
    retry_class=RetryClass.NO_RETRY,
    idempotency_requirement=IdempotencyRequirement.REQUIRED,
    concurrency_class=ConcurrencyClass.SERIAL,
)

_PROPOSAL = ToolProposal(
    proposal_id="save-1",
    capability_id="anime",
    capability_version="1.0.0",
    action_id="save",
    arguments={"resource_id": "item-1"},
)


class _AutoStreamModel:
    capabilities = replace(fake_model_capabilities(), supports_stream=True)

    def __init__(self, *, fail_after_proposal: bool = False) -> None:
        self._fail_after_proposal = fail_after_proposal
        self.requests: list[ModelRequest] = []
        self.text_deltas: list[str] = []
        self.proposal_emitted = asyncio.Event()
        self.complete_model = asyncio.Event()

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable test model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        self.requests.append(request)
        if len(self.requests) > 1:
            yield ModelStreamOpened(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                ordered_offset=0,
            )
            yield ModelCompleted(
                model_call_id=request.model_call_id,
                response=ModelResponse(
                    model_call_id=request.model_call_id,
                    provider_id="scripted",
                    model_id="scripted-v1",
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(disposition=Disposition.ANSWERED, content="完成"),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
                ordered_offset=1,
            )
            return

        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        delta = ModelTextDelta(
            model_call_id=request.model_call_id,
            text="正在保存",
            ordered_offset=1,
        )
        self.text_deltas.append(delta.text)
        yield delta
        yield ModelToolCallBlockClosed(
            model_call_id=request.model_call_id,
            proposal_index=0,
            provider_tool_id=_PROPOSAL.proposal_id,
            ordered_offset=2,
        )
        yield ToolProposalReady(
            model_call_id=request.model_call_id,
            proposal_index=0,
            proposal=_PROPOSAL,
            provider_tool_id=_PROPOSAL.proposal_id,
            ordered_offset=3,
        )
        self.proposal_emitted.set()
        if self._fail_after_proposal:
            yield ModelStreamFailed(
                model_call_id=request.model_call_id,
                error_code="provider_transport_error",
                ordered_offset=4,
            )
            return
        await self.complete_model.wait()
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                model_id="scripted-v1",
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(_PROPOSAL,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ordered_offset=4,
        )


class _WriteTool:
    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, _context: object) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"saved": True},
        )


def _event_types(events: list) -> list[str]:
    return [event.event_type for event in events]


def test_auto_mode_streams_text_and_reviews_after_model_completion() -> None:
    async def scenario() -> None:
        tool = _WriteTool()
        model = _AutoStreamModel()
        reviewer = ScriptedApprovalReviewer(
            results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
        )
        harness = make_runtime(
            model=model,  # type: ignore[arg-type]
            definitions=(_WRITE_CAPABILITY,),
            tool=tool,  # type: ignore[arg-type]
            budget=make_budget(max_steps=20),
            approval_reviewer=reviewer,
        )
        context = make_context(
            run_id="run-auto-stream",
            scopes=frozenset({"anime:write"}),
        )
        request = replace(
            make_run_request(session_id=context.session_id),
            permission_mode=PermissionMode.AUTO,
        )

        task = asyncio.create_task(harness.runtime.run(request, context))
        await asyncio.wait_for(model.proposal_emitted.wait(), timeout=5)

        # 提案调用仍在飞行：既不能评审，也不能派发。
        assert reviewer.requests == []
        assert tool.invocations == []

        model.complete_model.set()
        outcome = await asyncio.wait_for(task, timeout=10)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert model.text_deltas == ["正在保存"]
        assert model.requests[0].stream is True
        assert len(model.requests) == 2
        assert len(reviewer.requests) == 1
        assert len(tool.invocations) == 1
        # 提案调用 1 + 评审调用 1 + 收尾回答 1，评审与提案各自结算
        assert outcome.state.budget_snapshot.used_model_calls == 3
        assert outcome.state.budget_snapshot.reserved_model_calls == 0

        events = await harness.journal.list_events(context.run_id)
        ordered = _event_types(events)
        assert ordered.index(EventType.MODEL_COMPLETED.value) < ordered.index(
            EventType.APPROVAL_REVIEW_STARTED.value
        )
        assert ordered.index(EventType.APPROVAL_REVIEW_RESOLVED.value) < ordered.index(
            EventType.APPROVAL_REVIEW_APPLIED.value
        )

    asyncio.run(scenario())


def test_auto_mode_stream_escalation_waits_for_human_after_termination() -> None:
    async def scenario() -> None:
        tool = _WriteTool()
        model = _AutoStreamModel()
        reviewer = ScriptedApprovalReviewer(
            results=(
                ApprovalReviewResult(
                    decision=ApprovalReviewDecision.ESCALATE,
                    reason="saving requires a human decision",
                ),
            )
        )
        harness = make_runtime(
            model=model,  # type: ignore[arg-type]
            definitions=(_WRITE_CAPABILITY,),
            tool=tool,  # type: ignore[arg-type]
            budget=make_budget(max_steps=20),
            approval_reviewer=reviewer,
        )
        context = make_context(
            run_id="run-auto-stream-escalated",
            scopes=frozenset({"anime:write"}),
        )
        request = replace(
            make_run_request(session_id=context.session_id),
            permission_mode=PermissionMode.AUTO,
        )

        task = asyncio.create_task(harness.runtime.run(request, context))
        await asyncio.wait_for(model.proposal_emitted.wait(), timeout=5)
        assert reviewer.requests == []
        model.complete_model.set()
        outcome = await asyncio.wait_for(task, timeout=10)

        assert outcome.state.status is RunStatus.WAITING_APPROVAL
        assert tool.invocations == []
        approval_id = outcome.state.pending_approval_ref
        assert isinstance(approval_id, str)
        approval = await harness.journal.load_approval(approval_id)
        assert approval is not None
        assert approval.review is not None
        assert approval.review.outcome is AutoReviewOutcome.ESCALATED
        assert approval.review.reason == "saving requires a human decision"

        events = await harness.journal.list_events(context.run_id)
        ordered = _event_types(events)
        assert ordered.index(EventType.MODEL_COMPLETED.value) < ordered.index(
            EventType.APPROVAL_REVIEW_STARTED.value
        )

    asyncio.run(scenario())


def test_auto_mode_stream_failure_never_reviews_or_dispatches() -> None:
    async def scenario() -> None:
        tool = _WriteTool()
        model = _AutoStreamModel(fail_after_proposal=True)
        reviewer = ScriptedApprovalReviewer(
            results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
        )
        harness = make_runtime(
            model=model,  # type: ignore[arg-type]
            definitions=(_WRITE_CAPABILITY,),
            tool=tool,  # type: ignore[arg-type]
            budget=make_budget(max_steps=20),
            approval_reviewer=reviewer,
        )
        context = make_context(
            run_id="run-auto-stream-failed",
            scopes=frozenset({"anime:write"}),
        )
        request = replace(
            make_run_request(session_id=context.session_id),
            permission_mode=PermissionMode.AUTO,
        )

        outcome = await asyncio.wait_for(harness.runtime.run(request, context), timeout=10)

        assert outcome.state.status is RunStatus.FAILED
        assert reviewer.requests == []
        assert tool.invocations == []
        events = await harness.journal.list_events(context.run_id)
        assert not any(
            event.event_type == EventType.APPROVAL_REVIEW_STARTED.value for event in events
        )

    asyncio.run(scenario())
