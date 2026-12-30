"""Regression tests for streamed multi-tool approvals, progress draining, and failure settlement."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context, make_invocation

from harness_adapters.fakes.approval_reviewer import ScriptedApprovalReviewer
from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_core.contracts.approval import (
    ApprovalDecision,
    SubmitApprovalCommand,
)
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewResult,
)
from harness_core.contracts.execution import PermissionMode, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelStreamEvent,
    ModelTextDelta,
    ProviderCapabilities,
    ToolProposal,
    UsageAvailability,
)
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.session import CommandActor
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
from harness_core.loop.state import LoopStateError
from harness_core.policy.authorization import ToolPolicy
from harness_core.runtime.approval import create_approval_request
from harness_core.runtime.engine import _SafeProgressPublisher
from harness_core.tools.executor import PreparedTool, ToolExecutor
from harness_core.tools.registry import StaticCapabilityRegistry
from harness_host.composition import build_approval_lifecycle

WRITE_CAPABILITY = CapabilityDefinition(
    capability_id="anime",
    capability_version="1.0.0",
    action_id="save",
    description="Save a synthetic resource after approval.",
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
    approval_policy_ref="synthetic-write-v1",
    timeout_seconds=5.0,
    retry_class=RetryClass.NO_RETRY,
    idempotency_requirement=IdempotencyRequirement.REQUIRED,
    concurrency_class=ConcurrencyClass.SERIAL,
)

READ_CAPABILITY = CapabilityDefinition(
    capability_id="anime",
    capability_version="1.0.0",
    action_id="read",
    description="Read a synthetic resource.",
    input_schema={
        "type": "object",
        "properties": {"resource_id": {"type": "string"}},
        "required": ["resource_id"],
        "additionalProperties": False,
    },
    output_schema={"type": "object", "properties": {"found": {"type": "boolean"}}},
    effect_class=EffectClass.READ,
    risk_class=RiskClass.LOW,
    permission_requirements=("anime:read",),
    approval_policy_ref=None,
    timeout_seconds=5.0,
    retry_class=RetryClass.READ_ONLY_RETRY,
    idempotency_requirement=IdempotencyRequirement.NONE,
    concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
)


class _DualToolPort:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def invoke(self, invocation: ToolInvocation, context) -> ToolResult:
        del context
        self.calls.append((invocation.action_id, str(invocation.arguments["resource_id"])))
        if invocation.action_id == "save":
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.SUCCEEDED,
                output={"saved": True},
            )
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"found": True},
        )


def _multi_proposal_streaming_model() -> ScriptedModel:
    proposals = (
        ToolProposal(
            proposal_id="call-write-1",
            capability_id="anime",
            capability_version="1.0.0",
            action_id="save",
            arguments={"resource_id": "res-1"},
        ),
        ToolProposal(
            proposal_id="call-read-2",
            capability_id="anime",
            capability_version="1.0.0",
            action_id="read",
            arguments={"resource_id": "res-2"},
        ),
    )
    return ScriptedModel(
        provider_id="stream-multi-fake",
        model_id="stream-multi-model",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=proposals),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="全部完成。"),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=ProviderCapabilities(
            supports_tools=True,
            supports_stream=True,
            supports_structured_output=True,
            supports_parallel_tool_calls=True,
            usage_availability=UsageAvailability.AVAILABLE,
        ),
    )


def _actor() -> CommandActor:
    return CommandActor(
        principal_id="user-1",
        tenant_id="tenant-1",
        session_id="session-1",
    )


def test_streamed_multi_tool_manual_approval_resumes_remaining_proposals(tmp_path: Path) -> None:
    async def run() -> None:
        journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
        try:
            port = _DualToolPort()
            harness = make_runtime(
                model=_multi_proposal_streaming_model(),
                journal=journal,
                definitions=(WRITE_CAPABILITY, READ_CAPABILITY),
                tool=port,
            )
            runtime = harness.runtime
            request = replace(make_run_request(), permission_mode=PermissionMode.MANUAL)
            context = make_context(
                run_id="run-stream-manual-multi",
                scopes=frozenset({"anime:write", "anime:read"}),
                capability_allowlist=frozenset({"anime"}),
            )

            waiting = await runtime.run(request, context)
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            assert waiting.state.pending_approval_ref is not None
            assert port.calls == []

            await runtime.submit_approval(
                SubmitApprovalCommand(
                    command_id="cmd-approve-1",
                    expected_state_version=waiting.state.state_version,
                    actor=_actor(),
                    run_id=context.run_id,
                    approval_id=waiting.state.pending_approval_ref,
                    decision=ApprovalDecision.APPROVE,
                )
            )
            completed = await runtime.resume(request, context)
            assert completed.state.status is RunStatus.SUCCEEDED
            assert completed.final_answer is not None
            assert completed.final_answer.content == "全部完成。"
            assert set(port.calls) == {("save", "res-1"), ("read", "res-2")}
            assert len(port.calls) == 2
        finally:
            journal.close()

    asyncio.run(run())


def test_streamed_multi_tool_auto_approval_completes_all_proposals(tmp_path: Path) -> None:
    async def run() -> None:
        journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
        try:
            port = _DualToolPort()
            reviewer = ScriptedApprovalReviewer(
                results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
            )
            lifecycle = build_approval_lifecycle(reviewer)
            harness = make_runtime(
                model=_multi_proposal_streaming_model(),
                journal=journal,
                definitions=(WRITE_CAPABILITY, READ_CAPABILITY),
                tool=port,
                lifecycle=lifecycle,
                budget=make_budget(max_input_tokens=16384, max_output_tokens=4096),
                context_limit=16384,
            )
            runtime = harness.runtime
            request = replace(make_run_request(), permission_mode=PermissionMode.AUTO)
            context = make_context(
                run_id="run-stream-auto-multi",
                scopes=frozenset({"anime:write", "anime:read"}),
                capability_allowlist=frozenset({"anime"}),
            )

            completed = await runtime.run(request, context)
            assert completed.state.status is RunStatus.SUCCEEDED
            assert completed.final_answer is not None
            assert completed.final_answer.content == "全部完成。"
            assert set(port.calls) == {("save", "res-1"), ("read", "res-2")}
            assert len(port.calls) == 2
        finally:
            journal.close()

    asyncio.run(run())


def test_safe_progress_publisher_flushes_tail_deltas_on_close() -> None:
    async def run() -> None:
        delivered: list[str] = []

        async def sink(event: ModelStreamEvent) -> None:
            await asyncio.sleep(0.01)
            delivered.append(str(event.safe_payload.get("text", "")))

        publisher = _SafeProgressPublisher(sink)
        for index, token in enumerate(("状态", "「已看完」", "、评分 10", "、上述标签。")):
            projected = ModelStreamEvent.project(
                ModelTextDelta(model_call_id="mc-1", text=token, ordered_offset=index),
                ordered_offset=index,
            )
            assert projected is not None
            publisher.publish(projected)
        await publisher.close()
        assert "".join(delivered) == "状态「已看完」、评分 10、上述标签。"

    asyncio.run(run())


def test_unexpected_runtime_error_settles_run_as_failed_instead_of_running(tmp_path: Path) -> None:
    async def run() -> None:
        journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
        try:
            harness = make_runtime(
                model=_multi_proposal_streaming_model(),
                journal=journal,
                definitions=(WRITE_CAPABILITY, READ_CAPABILITY),
                tool=_DualToolPort(),
            )
            runtime = harness.runtime

            async def _boom(*args, **kwargs):
                del args, kwargs
                raise LoopStateError("simulated unexpected loop invariant bug")

            runtime._drive = _boom  # type: ignore[method-assign]
            service = SessionService(runtime=runtime, journal=journal)
            identity = AuthenticatedIdentity(
                principal_id="user-1",
                principal_kind="user",
                tenant_id="tenant-1",
                roles=frozenset({"member"}),
                scopes=frozenset({"anime:write", "anime:read"}),
                capability_allowlist=frozenset({"anime"}),
                policy_version="v1",
            )
            session = service.create_session(identity, idempotency_key="sess-1")
            request = replace(
                make_run_request(),
                session_id=session.session_id,
                client_request_id="req-1",
            )

            raised = False
            try:
                await service.run(identity, request)
            except LoopStateError:
                raised = True
            assert raised

            runs = await service.list_runs(identity, session.session_id)
            assert len(runs) == 1
            assert runs[0].state is not None
            assert runs[0].state.status is RunStatus.FAILED
            assert runs[0].state.terminal_error == "internal_error"
        finally:
            journal.close()

    asyncio.run(run())


def test_streamed_multi_tool_manual_reject_feeds_observation_and_continues(tmp_path: Path) -> None:
    async def run() -> None:
        journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
        try:
            port = _DualToolPort()
            harness = make_runtime(
                model=_multi_proposal_streaming_model(),
                journal=journal,
                definitions=(WRITE_CAPABILITY, READ_CAPABILITY),
                tool=port,
            )
            runtime = harness.runtime
            request = replace(make_run_request(), permission_mode=PermissionMode.MANUAL)
            context = make_context(
                run_id="run-stream-manual-reject",
                scopes=frozenset({"anime:write", "anime:read"}),
                capability_allowlist=frozenset({"anime"}),
            )

            waiting = await runtime.run(request, context)
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            assert waiting.state.pending_approval_ref is not None
            assert port.calls == []

            await runtime.submit_approval(
                SubmitApprovalCommand(
                    command_id="cmd-reject-1",
                    expected_state_version=waiting.state.state_version,
                    actor=_actor(),
                    run_id=context.run_id,
                    approval_id=waiting.state.pending_approval_ref,
                    decision=ApprovalDecision.REJECT,
                )
            )
            completed = await runtime.resume(request, context)
            assert completed.state.status is RunStatus.SUCCEEDED
            assert completed.final_answer is not None
            assert completed.final_answer.content == "全部完成。"
            # Rejected write never executed; subsequent read still ran.
            assert port.calls == [("read", "res-2")]
            events = await journal.list_events(context.run_id)
            assert any(
                event.event_type == "tool.failed"
                and event.payload.get("status") == ToolStatus.REJECTED.value
                and event.payload.get("error_code") == "approval_rejected"
                for event in events
            )
        finally:
            journal.close()

    asyncio.run(run())


class _FakeReconciliationPort:
    async def query_outcome(self, invocation: ToolInvocation, context) -> ReconciliationObservation:
        del context
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
            output={"saved": True},
        )


def test_tool_executor_query_outcome_supports_approval_bypassed_runs() -> None:
    async def run() -> None:
        registry = StaticCapabilityRegistry((WRITE_CAPABILITY,))
        executor = ToolExecutor(
            registry=registry,
            policy=ToolPolicy(),
            port=_DualToolPort(),
            reconciliation_port=_FakeReconciliationPort(),
        )
        context = make_context(
            run_id="run-reconcile-bypass",
            scopes=frozenset({"anime:write"}),
            capability_allowlist=frozenset({"anime"}),
        )
        prepared = executor.prepare(
            proposal=ToolProposal(
                proposal_id="call-1",
                capability_id="anime",
                capability_version="1.0.0",
                action_id="save",
                arguments={"resource_id": "res-1"},
            ),
            context=context,
            invocation_id="inv-1",
            step_id="step-1",
            model_call_id="mc-1",
            idempotency_key="idem-1",
            approval_bypassed=True,
        )
        assert isinstance(prepared, PreparedTool)
        observation = await executor.query_outcome(prepared, context)
        assert observation.outcome is ReconciliationOutcome.CONFIRMED_SUCCEEDED
        assert observation.output == {"saved": True}

    asyncio.run(run())


def test_create_approval_request_truncates_long_mcp_description() -> None:
    context = make_context(
        run_id="run-long-desc",
        scopes=frozenset({"anime:write"}),
        capability_allowlist=frozenset({"anime"}),
    )
    invocation = make_invocation(
        invocation_id="inv-long-desc",
        run_id=context.run_id,
        capability_id=WRITE_CAPABILITY.capability_id,
        capability_version=WRITE_CAPABILITY.capability_version,
        action_id=WRITE_CAPABILITY.action_id,
        arguments={"resource_id": "res-1"},
    )
    approval = create_approval_request(
        approval_id="approval-long-desc",
        invocation=invocation,
        definition=WRITE_CAPABILITY,
        context=context,
        now=datetime(2026, 10, 28, 0, 0, tzinfo=UTC),
        capability_description="A" * 2500,
    )
    assert approval.capability_description is not None
    assert len(approval.capability_description) == 1000
    assert approval.capability_description.endswith("…")


def test_session_resume_raises_recovery_error_when_parked_for_reconciliation(
    tmp_path: Path,
) -> None:
    import pytest

    from harness_core.contracts.tools import ToolErrorCategory
    from harness_core.state.recovery import RecoveryError

    class _UnknownOutcomeWritePort:
        async def invoke(self, invocation: ToolInvocation, context) -> ToolResult:
            del context
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.FAILED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.INTERNAL,
                error_code="internal_error",
            )

    async def run() -> None:
        journal = SQLiteRunJournal(tmp_path / "journal-reconcile.sqlite3")
        try:
            model = ScriptedModel(
                turns=[
                    ScriptedTurn(
                        decision=ModelDecision(
                            kind=DecisionKind.INVOKE,
                            proposals=(
                                ToolProposal(
                                    proposal_id="call-write-1",
                                    capability_id=WRITE_CAPABILITY.capability_id,
                                    capability_version=WRITE_CAPABILITY.capability_version,
                                    action_id=WRITE_CAPABILITY.action_id,
                                    arguments={"resource_id": "res-unknown"},
                                ),
                            ),
                        ),
                        finish_reason=FinishReason.TOOL_PROPOSALS,
                    ),
                ],
                provider_id="fake",
                model_id="fake-model",
                capabilities=ProviderCapabilities(
                    supports_tools=True,
                    supports_stream=True,
                    supports_structured_output=False,
                    supports_parallel_tool_calls=True,
                    usage_availability=UsageAvailability.UNAVAILABLE,
                    max_context_tokens=128_000,
                ),
            )
            harness = make_runtime(
                model=model,
                journal=journal,
                definitions=(WRITE_CAPABILITY,),
                tool=_UnknownOutcomeWritePort(),
            )
            service = SessionService(runtime=harness.runtime, journal=journal)
            identity = AuthenticatedIdentity(
                principal_id="user-1",
                principal_kind="user",
                tenant_id="tenant-1",
                roles=frozenset({"member"}),
                scopes=frozenset({"anime:write"}),
                capability_allowlist=frozenset({"anime"}),
                policy_version="v1",
            )
            session = service.create_session(identity, idempotency_key="sess-reconcile")
            request = replace(
                make_run_request(),
                session_id=session.session_id,
                client_request_id="req-reconcile",
                permission_mode=PermissionMode.MANUAL,
            )
            outcome1 = await service.run(identity, request)
            assert outcome1.state.status is RunStatus.WAITING_APPROVAL
            approval_id = outcome1.state.pending_approval_ref
            assert approval_id is not None

            await service.approve_run(
                identity,
                outcome1.state.run_id,
                session_id=session.session_id,
                approval_id=approval_id,
                command_id="approve-1",
                expected_state_version=outcome1.state.state_version,
                decision=ApprovalDecision.APPROVE,
            )
            latest = await journal.load_run(outcome1.state.run_id)
            assert latest is not None

            with pytest.raises(RecoveryError):
                await service.resume_agent_run(
                    identity,
                    outcome1.state.run_id,
                    command_id="resume-1",
                    session_id=session.session_id,
                    agent_profile_ref=request.agent_profile_ref,
                    expected_state_version=latest.state_version,
                )
            parked = await journal.load_run(outcome1.state.run_id)
            assert parked is not None
            assert parked.status is RunStatus.WAITING_RECONCILIATION
        finally:
            journal.close()

    asyncio.run(run())
