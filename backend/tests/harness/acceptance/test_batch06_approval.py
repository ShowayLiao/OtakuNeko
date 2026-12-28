"""Approval wait, persistence, and execution-time revalidation acceptance tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_core.contracts.approval import (
    ApprovalDecision,
    ApprovalStatus,
    SubmitApprovalCommand,
)
from harness_core.contracts.codec import format_utc
from harness_core.contracts.execution import (
    RunStatus,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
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
from harness_core.runtime.cancellation import CancellationToken
from harness_core.runtime.engine import RunOutcome

WRITE_CAPABILITY = CapabilityDefinition(
    capability_id="anime",
    capability_version="1.0.0",
    action_id="save",
    description="Save a synthetic resource after approval.",
    input_schema={
        "type": "object",
        "properties": {
            "resource_id": {"type": "string"},
            "mode": {"type": "string", "default": "save"},
            "secret_note": {"type": "string"},
        },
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


class SyntheticWriteTool:
    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, context) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"saved": True},
        )


def _scripted_model(*, resource_id: str = "resource-7") -> ScriptedModel:
    proposal = ToolProposal(
        proposal_id="proposal-save",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="save",
        arguments={"resource_id": resource_id, "secret_note": "private note"},
    )
    return ScriptedModel(
        provider_id="approval-fake",
        model_id="approval-script",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="已保存。",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


def _actor():
    from harness_core.contracts.session import CommandActor

    return CommandActor(principal_id="user-1", tenant_id="tenant-1", session_id="session-1")


def _command(waiting: RunOutcome, *, decision: ApprovalDecision, command_id: str):
    assert waiting.state.pending_approval_ref is not None
    return SubmitApprovalCommand(
        command_id=command_id,
        expected_state_version=waiting.state.state_version,
        actor=_actor(),
        run_id=waiting.state.run_id,
        approval_id=waiting.state.pending_approval_ref,
        decision=decision,
    )


def _context(run_id: str = "run-approval-1", *, deadline: str | None = None):
    return make_context(
        run_id=run_id,
        scopes=frozenset({"anime:write"}),
        deadline=deadline,
    )


def test_approved_invocation_survives_sqlite_restart_and_executes_once(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "approvals.sqlite3"
        tool = SyntheticWriteTool()
        model = _scripted_model()
        request = make_run_request(client_request_id="approval-restart")
        context = _context()
        first_journal = SQLiteRunJournal(path)
        first = make_runtime(
            model=model,
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=first_journal,
        )

        waiting = await first.runtime.run(request, context)
        assert waiting.state.status is RunStatus.WAITING_APPROVAL
        assert waiting.result is None
        assert waiting.state.pending_invocation_ref is not None
        assert waiting.state.pending_approval_ref is not None
        assert waiting.state.budget_snapshot.used_tool_calls == 0
        assert waiting.state.budget_snapshot.reserved_tool_calls == 0
        assert tool.invocations == []
        approval = await first_journal.load_approval(waiting.state.pending_approval_ref)
        assert approval is not None and approval.status is ApprovalStatus.PENDING
        assert approval.display_arguments == {
            "resource_id": "resource-7",
            "mode": "save",
        }
        first_journal.close()

        second_journal = SQLiteRunJournal(path)
        second = make_runtime(
            model=model,
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=second_journal,
        )
        still_waiting = await second.runtime.resume(request, context)
        assert still_waiting.state.status is RunStatus.WAITING_APPROVAL
        assert still_waiting.state.budget_snapshot == waiting.state.budget_snapshot
        assert tool.invocations == []

        command = _command(still_waiting, decision=ApprovalDecision.APPROVE, command_id="approve-1")
        receipt = await second.runtime.submit_approval(command)
        assert receipt.status is ApprovalStatus.APPROVED
        assert await second.runtime.submit_approval(command) == receipt

        completed = await second.runtime.resume(request, context)
        assert completed.state.status is RunStatus.SUCCEEDED
        assert completed.result is not None and completed.result.status is RunStatus.SUCCEEDED
        assert len(tool.invocations) == 1
        invocation = tool.invocations[0]
        assert invocation.invocation_id == approval.invocation_id
        assert invocation.approval_ref == approval.approval_id
        assert invocation.arguments == {
            "resource_id": "resource-7",
            "mode": "save",
            "secret_note": "private note",
        }
        assert completed.state.budget_snapshot.used_tool_calls == 1
        assert completed.state.budget_snapshot.reserved_tool_calls == 0
        persisted = await second_journal.load_approval(approval.approval_id)
        assert persisted is not None and persisted.status is ApprovalStatus.CONSUMED
        events = await second_journal.list_events(context.run_id)
        requested = [event for event in events if event.event_type == "approval.requested"]
        resolved = [event for event in events if event.event_type == "approval.resolved"]
        assert len(requested) == len(resolved) == 1
        assert requested[0].invocation_id == resolved[0].invocation_id == invocation.invocation_id
        second_journal.close()

    asyncio.run(scenario())


def test_rejection_and_revocation_never_dispatch_synthetic_write() -> None:
    async def scenario(decision: ApprovalDecision, expected: ApprovalStatus) -> None:
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id=f"approval-{decision.value}")
        context = _context(f"run-approval-{decision.value}")
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        )
        waiting = await harness.runtime.run(request, context)
        command = _command(waiting, decision=decision, command_id=f"command-{decision.value}")
        receipt = await harness.runtime.submit_approval(command)
        assert receipt.status is expected
        outcome = await harness.runtime.resume(request, context)
        if decision is ApprovalDecision.REJECT:
            # Reject feeds a REJECTED tool observation back to the model so the
            # Run can respond gracefully without executing the write.
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert outcome.final_answer is not None
            events = await journal.list_events(context.run_id)
            assert any(
                event.event_type == "tool.failed"
                and event.payload.get("status") == ToolStatus.REJECTED.value
                and event.payload.get("error_code") == "approval_rejected"
                for event in events
            )
        else:
            assert outcome.state.status is RunStatus.FAILED
            assert outcome.result is not None
            assert outcome.result.safe_error_code == "approval_revoked"
        assert tool.invocations == []
        stored = await journal.load_approval(command.approval_id)
        assert stored is not None and stored.status is expected

    asyncio.run(scenario(ApprovalDecision.REJECT, ApprovalStatus.REJECTED))
    asyncio.run(scenario(ApprovalDecision.REVOKE, ApprovalStatus.REVOKED))


def test_approved_request_can_be_revoked_before_resume() -> None:
    async def scenario() -> None:
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="approval-revoke-approved")
        context = _context("run-approval-revoke-approved")
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        )
        waiting = await harness.runtime.run(request, context)
        approve = _command(
            waiting,
            decision=ApprovalDecision.APPROVE,
            command_id="approve-before-revoke",
        )
        assert (await harness.runtime.submit_approval(approve)).status is ApprovalStatus.APPROVED
        revoke = _command(
            waiting,
            decision=ApprovalDecision.REVOKE,
            command_id="revoke-before-resume",
        )
        assert (await harness.runtime.submit_approval(revoke)).status is ApprovalStatus.REVOKED

        outcome = await harness.runtime.resume(request, context)
        assert outcome.state.status is RunStatus.FAILED
        assert outcome.result is not None and outcome.result.safe_error_code == "approval_revoked"
        assert tool.invocations == []

    asyncio.run(scenario())


def test_cancelling_waiting_approval_revokes_request_without_dispatch() -> None:
    async def scenario() -> None:
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="approval-cancel")
        context = _context("run-approval-cancel")
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        )
        waiting = await harness.runtime.run(request, context)
        approval_id = waiting.state.pending_approval_ref
        assert approval_id is not None

        cancelled = await harness.runtime.cancel(context.run_id)

        assert cancelled is not None and cancelled.status is RunStatus.CANCELLED
        assert cancelled.pending_approval_ref is None
        approval = await journal.load_approval(approval_id)
        assert approval is not None and approval.status is ApprovalStatus.REVOKED
        assert tool.invocations == []

    asyncio.run(scenario())


def test_expired_run_deadline_closes_approval_without_dispatch() -> None:
    async def scenario() -> None:
        now = datetime(2026, 10, 29, tzinfo=UTC)
        tick = [0.0]
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        deadline = format_utc(now + timedelta(seconds=10))
        context = _context("run-approval-deadline", deadline=deadline)
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
            clock=lambda: now,
            monotonic_clock=lambda: tick[0],
        )
        waiting = await harness.runtime.run(
            make_run_request(client_request_id="approval-deadline"),
            context,
        )
        assert waiting.state.status is RunStatus.WAITING_APPROVAL
        tick[0] = 20.0
        now = now + timedelta(seconds=11)

        outcome = await harness.runtime.resume(
            make_run_request(client_request_id="approval-deadline"),
            context,
        )
        assert outcome.state.status is RunStatus.TIMED_OUT
        assert tool.invocations == []
        assert outcome.result is not None and outcome.result.safe_error_code == "deadline_exceeded"
        assert outcome.state.pending_approval_ref is None

    asyncio.run(scenario())


def test_expired_approval_ttl_is_persisted_and_never_dispatches() -> None:
    async def scenario() -> None:
        now = datetime(2026, 10, 29, tzinfo=UTC)
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="approval-ttl")
        context = _context("run-approval-ttl")
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
            clock=lambda: now,
        )
        waiting = await harness.runtime.run(request, context)
        approval_id = waiting.state.pending_approval_ref
        assert approval_id is not None
        now += timedelta(minutes=16)

        outcome = await harness.runtime.resume(request, context)
        assert outcome.state.status is RunStatus.FAILED
        assert tool.invocations == []
        approval = await journal.load_approval(approval_id)
        assert approval is not None and approval.status is ApprovalStatus.EXPIRED

    asyncio.run(scenario())


def test_cancelled_waiting_approval_releases_inmemory_session_admission() -> None:
    async def scenario() -> None:
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        )
        service = SessionService(runtime=harness.runtime, journal=journal)
        identity = AuthenticatedIdentity(
            principal_id="user-1",
            principal_kind="user",
            tenant_id="tenant-1",
            roles=frozenset({"user"}),
            scopes=frozenset({"anime:write"}),
            capability_allowlist=frozenset({"anime"}),
            policy_version="policy-1",
        )
        session = service.create_session(identity)
        waiting = await service.run(
            identity,
            make_run_request(session_id=session.session_id, client_request_id="cancel-waiting"),
        )
        assert waiting.state.status is RunStatus.WAITING_APPROVAL

        await service.cancel_run(
            identity,
            waiting.state.run_id,
            command_id="cancel-waiting-command",
            expected_state_version=waiting.state.state_version,
        )
        stored = await journal.load_run(waiting.state.run_id)
        assert stored is not None and stored.status is RunStatus.CANCELLED

        next_run = await service.run(
            identity,
            make_run_request(session_id=session.session_id, client_request_id="next-request"),
        )
        assert next_run.state.status is RunStatus.SUCCEEDED
        assert tool.invocations == []

    asyncio.run(scenario())


def test_oversized_approval_display_fails_run_without_leaving_it_running() -> None:
    async def scenario() -> None:
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="approval-display-too-large")
        context = _context("run-approval-display-too-large")
        harness = make_runtime(
            model=_scripted_model(resource_id="r" * 40_000),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        )

        outcome = await harness.runtime.run(request, context)

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.result is not None
        assert outcome.result.safe_error_code == "approval_display_too_large"
        stored = await journal.load_run(context.run_id)
        assert stored is not None and stored.status is RunStatus.FAILED
        assert stored.pending_approval_ref is None
        assert tool.invocations == []

    asyncio.run(scenario())


def test_cancelled_token_while_resuming_pending_approval_revokes_it() -> None:
    async def scenario() -> None:
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="approval-cancelled-token")
        context = _context("run-approval-cancelled-token")
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        )
        waiting = await harness.runtime.run(request, context)
        approval_id = waiting.state.pending_approval_ref
        assert approval_id is not None
        cancellation = CancellationToken()
        cancellation.cancel()

        outcome = await harness.runtime.resume(request, context, cancellation=cancellation)

        assert outcome.state.status is RunStatus.CANCELLED
        assert outcome.result is not None and outcome.result.safe_error_code == "cancelled"
        approval = await journal.load_approval(approval_id)
        assert approval is not None and approval.status is ApprovalStatus.REVOKED
        assert tool.invocations == []

    asyncio.run(scenario())
