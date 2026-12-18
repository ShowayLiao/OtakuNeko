from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.fakes.side_effects import SQLiteSideEffectLedger, SQLiteSideEffectTool
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_core.contracts.approval import ApprovalDecision, SubmitApprovalCommand
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.reconciliation import (
    ReconcileInvocationCommand,
    ReconciliationOutcome,
    ReconciliationSource,
)
from harness_core.contracts.session import CommandActor
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolResult,
    ToolStatus,
)
from harness_core.state.recovery import RecoveryError


def _capability(mode: ReconciliationMode) -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id="synthetic-payments",
        capability_version="1.0.0",
        action_id="charge",
        description="Apply one synthetic payment effect.",
        input_schema={
            "type": "object",
            "properties": {"amount": {"type": "integer", "minimum": 1}},
            "required": ["amount"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"effect_id": {"type": "string"}, "applied": {"type": "boolean"}},
            "required": ["effect_id", "applied"],
        },
        effect_class=EffectClass.EXTERNAL_SIDE_EFFECT,
        risk_class=RiskClass.MEDIUM,
        permission_requirements=("effects:write",),
        approval_policy_ref="synthetic-effect-approval",
        timeout_seconds=5.0,
        retry_class=RetryClass.RECONCILE_ONLY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        reconciliation_mode=mode,
    )


def _model(*, include_tool_turn: bool = True) -> ScriptedModel:
    turns = []
    if include_tool_turn:
        proposal = ToolProposal(
            proposal_id="proposal-batch07-charge",
            capability_id="synthetic-payments",
            capability_version="1.0.0",
            action_id="charge",
            arguments={"amount": 25},
        )
        turns.append(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            )
        )
    turns.append(
        ScriptedTurn(
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(disposition=Disposition.ANSWERED, content="已处理。"),
            ),
            finish_reason=FinishReason.STOP,
        )
    )
    return ScriptedModel(
        provider_id="batch07-fake",
        model_id="batch07-script",
        turns=tuple(turns),
        capabilities=fake_model_capabilities(),
    )


def _context(run_id: str):
    return make_context(
        run_id=run_id,
        capability_allowlist=("synthetic-payments",),
        scopes=frozenset({"effects:write"}),
    )


def _actor() -> CommandActor:
    return CommandActor(principal_id="user-1", tenant_id="tenant-1", session_id="session-1")


async def _approve(harness, request, context) -> None:
    waiting = await harness.runtime.run(request, context)
    assert waiting.state.status is RunStatus.WAITING_APPROVAL
    assert waiting.state.pending_approval_ref is not None
    await harness.runtime.submit_approval(
        SubmitApprovalCommand(
            command_id=f"approve-{context.run_id}",
            expected_state_version=waiting.state.state_version,
            actor=_actor(),
            run_id=context.run_id,
            approval_id=waiting.state.pending_approval_ref,
            decision=ApprovalDecision.APPROVE,
        )
    )


class UnknownBeforeApplyOnce(SQLiteSideEffectTool):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.calls = 0

    async def invoke(self, invocation, context):
        self.calls += 1
        if self.calls == 1:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.UNKNOWN_OUTCOME,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
                error_code="response_unavailable",
            )
        return await super().invoke(invocation, context)


class AlwaysUnknownBeforeApply(SQLiteSideEffectTool):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.calls = 0

    async def invoke(self, invocation, context):
        self.calls += 1
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.UNKNOWN_OUTCOME,
            attempt=invocation.attempt,
            error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
            error_code="response_unavailable",
        )


class UnknownQueryTool(SQLiteSideEffectTool):
    async def query_outcome(self, invocation, context):
        from harness_core.contracts.reconciliation import ReconciliationObservation

        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.UNKNOWN,
        )


class InjectedProcessCrash(BaseException):
    pass


class CrashJournal:
    def __init__(
        self,
        journal: SQLiteRunJournal,
        *,
        crash_on_intent: int | None = None,
        crash_on_success_attempt: int | None = None,
        crash_after_reconciliation_projection: bool = False,
    ) -> None:
        self._journal = journal
        self._crash_on_intent = crash_on_intent
        self._crash_on_success_attempt = crash_on_success_attempt
        self._crash_after_reconciliation_projection = crash_after_reconciliation_projection
        self._intent_count = 0

    def __getattr__(self, name):
        return getattr(self._journal, name)

    async def load_checkpoint(self, run_id):
        return await self._journal.load_checkpoint(run_id)

    async def commit(self, commit):
        result = await self._journal.commit(commit)
        if self._crash_on_intent is not None and any(
            event.event_type == EventType.TOOL_INTENT for event in commit.events
        ):
            self._intent_count += 1
            if self._intent_count == self._crash_on_intent:
                self._crash_on_intent = None
                raise InjectedProcessCrash
        if self._crash_on_success_attempt is not None and any(
            item.status is ToolStatus.SUCCEEDED and item.attempt == self._crash_on_success_attempt
            for item in commit.invocation_results
        ):
            self._crash_on_success_attempt = None
            raise InjectedProcessCrash
        if (
            self._crash_after_reconciliation_projection
            and not commit.events
            and commit.new_state.status is RunStatus.RECOVERING
            and commit.new_state.current_step_id is None
        ):
            events = await self._journal.list_events(commit.run_id)
            if any(
                event.event_type == EventType.TOOL_RECONCILED
                and event.payload.get("outcome") == ReconciliationOutcome.CONFIRMED_SUCCEEDED.value
                for event in events
            ):
                self._crash_after_reconciliation_projection = False
                raise InjectedProcessCrash
        return result


class BlockingUnknownQueryTool(SQLiteSideEffectTool):
    def __init__(self, path: Path) -> None:
        super().__init__(path, lose_response=True)
        self.query_started = asyncio.Event()
        self.release_query = asyncio.Event()

    async def query_outcome(self, invocation, context):
        from harness_core.contracts.reconciliation import ReconciliationObservation

        self.query_started.set()
        await self.release_query.wait()
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.UNKNOWN,
        )


def test_unknown_query_after_intent_crash_commits_events_in_sequence_order(tmp_path) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "missing-result-journal.sqlite3")
        wrapped = CrashJournal(journal, crash_on_intent=1)
        tool = UnknownQueryTool(tmp_path / "missing-result-effects.sqlite3")
        request = make_run_request(client_request_id="batch07-unknown-after-intent")
        context = _context("run-batch07-unknown-after-intent")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.QUERY),),
            tool=tool,
            reconciliation_port=tool,
            journal=wrapped,
        )
        try:
            await _approve(harness, request, context)
            with pytest.raises(InjectedProcessCrash):
                await harness.runtime.resume(request, context)

            waiting = await harness.runtime.resume(request, context)

            assert waiting.state.status is RunStatus.WAITING_RECONCILIATION
            result = await journal.load_result(waiting.state.pending_invocation_ref or "")
            assert result is not None and result.status is ToolStatus.UNKNOWN_OUTCOME
            events = await journal.list_events(context.run_id)
            assert [event.sequence for event in events] == sorted(
                event.sequence for event in events
            )
            assert events[-2].event_type == EventType.TOOL_UNKNOWN_OUTCOME
            assert events[-1].event_type == EventType.TOOL_RECONCILED
        finally:
            journal.close()

    asyncio.run(scenario())


def test_recovery_settles_prior_attempt_reservation_before_redelivery(tmp_path) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "retry-budget-journal.sqlite3")
        wrapped = CrashJournal(
            journal,
            crash_on_intent=2,
            crash_on_success_attempt=3,
        )
        tool = UnknownBeforeApplyOnce(tmp_path / "retry-budget-effects.sqlite3")
        request = make_run_request(client_request_id="batch07-retry-budget")
        context = _context("run-batch07-retry-budget")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.QUERY),),
            tool=tool,
            reconciliation_port=tool,
            journal=wrapped,
        )
        try:
            await _approve(harness, request, context)
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context)
            with pytest.raises(InjectedProcessCrash):
                await harness.runtime.resume(request, context)
            with pytest.raises(InjectedProcessCrash):
                await harness.runtime.resume(request, context)

            outcome = await harness.runtime.resume(request, context)

            assert outcome.state.status is RunStatus.SUCCEEDED
            assert outcome.state.budget_snapshot.reserved_tool_calls == 0
            assert outcome.state.budget_snapshot.used_tool_calls == 3
            assert tool.ledger.effect_count == 1
        finally:
            journal.close()

    asyncio.run(scenario())


def test_lost_response_is_reconciled_from_independent_ledger(tmp_path) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
        tool = SQLiteSideEffectTool(tmp_path / "effects.sqlite3", lose_response=True)
        request = make_run_request(client_request_id="batch07-query-success")
        context = _context("run-batch07-query-success")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.QUERY),),
            tool=tool,
            reconciliation_port=tool,
            journal=journal,
        )
        try:
            await _approve(harness, request, context)
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context)

            waiting = await journal.load_run(context.run_id)
            assert waiting is not None
            assert waiting.status is RunStatus.WAITING_RECONCILIATION
            invocation = await journal.load_invocation(waiting.pending_invocation_ref or "")
            assert invocation is not None
            unknown = await journal.load_result(invocation.invocation_id)
            assert unknown is not None and unknown.status is ToolStatus.UNKNOWN_OUTCOME
            assert tool.ledger.effect_count == 1

            outcome = await harness.runtime.resume(request, context)
            assert outcome.state.status is RunStatus.SUCCEEDED
            resolved = await journal.load_result(invocation.invocation_id)
            assert resolved is not None and resolved.status is ToolStatus.SUCCEEDED
            assert resolved.output is not None
            assert tool.ledger.effect_count == 1
            events = await journal.list_events(context.run_id)
            reconciled = [e for e in events if e.event_type == EventType.TOOL_RECONCILED]
            assert reconciled[-1].payload["outcome"] == "confirmed_succeeded"
            assert reconciled[-1].payload["source"] == ReconciliationSource.ADAPTER_QUERY.value
        finally:
            journal.close()

    asyncio.run(scenario())


def test_reconciliation_result_advances_the_loop_fact_cursor_before_next_model_call(
    tmp_path,
) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "cursor-journal.sqlite3")
        wrapped = CrashJournal(journal, crash_after_reconciliation_projection=True)
        tool = SQLiteSideEffectTool(tmp_path / "cursor-effects.sqlite3", lose_response=True)
        request = make_run_request(client_request_id="batch07-reconciliation-cursor")
        context = _context("run-batch07-reconciliation-cursor")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.QUERY),),
            tool=tool,
            reconciliation_port=tool,
            journal=wrapped,
        )
        try:
            await _approve(harness, request, context)
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context)

            with pytest.raises(InjectedProcessCrash):
                await harness.runtime.resume(request, context)

            events = await journal.list_events(context.run_id)
            reconciled = next(
                event
                for event in events
                if event.event_type == EventType.TOOL_RECONCILED
                and event.payload.get("outcome") == ReconciliationOutcome.CONFIRMED_SUCCEEDED.value
            )
            checkpoint = await journal.load_checkpoint(context.run_id)
            assert checkpoint is not None
            assert (
                checkpoint.serialized_control_state["consumed_fact_sequence"] == reconciled.sequence
            )
            result_ref = checkpoint.serialized_control_state["tool_result_refs"][-1]
            assert result_ref["fact_id"] == reconciled.event_id
            assert result_ref["invocation_id"] == reconciled.invocation_id
            assert result_ref["status"] == ToolStatus.SUCCEEDED.value

            outcome = await harness.runtime.resume(request, context)
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert tool.ledger.effect_count == 1
        finally:
            journal.close()

    asyncio.run(scenario())


def test_query_can_resolve_an_effect_after_consumed_approval_expires(tmp_path) -> None:
    async def scenario() -> None:
        now = [datetime(2026, 10, 29, 12, 0, tzinfo=UTC)]
        journal = SQLiteRunJournal(tmp_path / "expired-approval-journal.sqlite3")
        tool = SQLiteSideEffectTool(
            tmp_path / "expired-approval-effects.sqlite3", lose_response=True
        )
        request = make_run_request(client_request_id="batch07-expired-approval-query")
        context = _context("run-batch07-expired-approval-query")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.QUERY),),
            tool=tool,
            reconciliation_port=tool,
            journal=journal,
            clock=lambda: now[0],
        )
        try:
            await _approve(harness, request, context)
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context)
            now[0] += timedelta(minutes=16)

            outcome = await harness.runtime.resume(request, context)

            assert outcome.state.status is RunStatus.SUCCEEDED
            assert tool.ledger.effect_count == 1
        finally:
            journal.close()

    asyncio.run(scenario())


def test_query_confirmed_not_applied_retries_same_invocation_after_approval_expires(
    tmp_path,
) -> None:
    async def scenario() -> None:
        now = [datetime(2026, 10, 29, 12, 0, tzinfo=UTC)]
        journal = SQLiteRunJournal(tmp_path / "expired-retry-journal.sqlite3")
        tool = UnknownBeforeApplyOnce(tmp_path / "expired-retry-effects.sqlite3")
        request = make_run_request(client_request_id="batch07-expired-retry-query")
        context = _context("run-batch07-expired-retry-query")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.QUERY),),
            tool=tool,
            reconciliation_port=tool,
            journal=journal,
            clock=lambda: now[0],
        )
        try:
            await _approve(harness, request, context)
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context)
            waiting = await journal.load_run(context.run_id)
            assert waiting is not None
            assert waiting.status is RunStatus.WAITING_RECONCILIATION
            invocation_id = waiting.pending_invocation_ref
            assert invocation_id is not None

            now[0] += timedelta(minutes=16)

            outcome = await harness.runtime.resume(request, context)

            assert outcome.state.status is RunStatus.SUCCEEDED
            assert tool.calls == 2
            assert tool.ledger.effect_count == 1
            final_invocation = await journal.load_invocation(invocation_id)
            assert final_invocation is not None
            assert final_invocation.attempt == 2
            result = await journal.load_result(invocation_id)
            assert result is not None and result.status is ToolStatus.SUCCEEDED
        finally:
            journal.close()

    asyncio.run(scenario())


def test_manual_confirmed_not_applied_retries_same_invocation_and_key(tmp_path) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "manual-journal.sqlite3")
        tool = UnknownBeforeApplyOnce(tmp_path / "manual-effects.sqlite3")
        request = make_run_request(client_request_id="batch07-manual-retry")
        context = _context("run-batch07-manual-retry")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.MANUAL),),
            tool=tool,
            reconciliation_port=tool,
            journal=journal,
        )
        try:
            await _approve(harness, request, context)
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context)
            waiting = await journal.load_run(context.run_id)
            assert waiting is not None and waiting.pending_invocation_ref is not None
            invocation = await journal.load_invocation(waiting.pending_invocation_ref)
            assert invocation is not None

            malformed_success = ReconcileInvocationCommand(
                command_id="manual-malformed-success",
                expected_state_version=waiting.state_version,
                actor=_actor(),
                run_id=context.run_id,
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
                output={"receipt": "not-an-accepted-output"},
            )
            with pytest.raises(RecoveryError, match="does not match the contract"):
                await harness.runtime.resume(
                    request,
                    context,
                    reconciliation=malformed_success,
                )
            unchanged = await journal.load_run(context.run_id)
            assert unchanged is not None
            assert unchanged.state_version == waiting.state_version
            assert tool.ledger.effect_count == 0

            forged = ReconcileInvocationCommand(
                command_id="manual-forged",
                expected_state_version=waiting.state_version,
                actor=CommandActor(
                    principal_id="other-user", tenant_id="tenant-1", session_id="session-1"
                ),
                run_id=context.run_id,
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.CONFIRMED_NOT_APPLIED,
            )
            with pytest.raises(RecoveryError, match="actor"):
                await harness.runtime.resume(request, context, reconciliation=forged)
            unchanged = await journal.load_run(context.run_id)
            assert unchanged is not None
            assert unchanged.state_version == waiting.state_version
            assert tool.ledger.effect_count == 0

            command = ReconcileInvocationCommand(
                command_id="manual-confirm-not-applied",
                expected_state_version=waiting.state_version,
                actor=_actor(),
                run_id=context.run_id,
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.CONFIRMED_NOT_APPLIED,
            )
            outcome = await harness.runtime.resume(request, context, reconciliation=command)

            assert outcome.state.status is RunStatus.SUCCEEDED
            final_invocation = await journal.load_invocation(invocation.invocation_id)
            assert final_invocation is not None
            assert final_invocation.attempt == 2
            assert final_invocation.idempotency_key == invocation.idempotency_key
            result = await journal.load_result(invocation.invocation_id)
            assert result is not None and result.status is ToolStatus.SUCCEEDED
            assert result.attempt == 2
            assert tool.calls == 2
            assert tool.ledger.effect_count == 1
            events = await journal.list_events(context.run_id)
            audit = [e for e in events if e.event_type == EventType.TOOL_RECONCILED]
            assert audit[-1].payload["outcome"] == "confirmed_not_applied"
            assert audit[-1].payload["source"] == ReconciliationSource.MANUAL.value
            assert audit[-1].payload["command_id"] == command.command_id
        finally:
            journal.close()

    asyncio.run(scenario())


def test_session_reconciliation_is_limited_to_authenticated_run_owner(tmp_path) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "session-journal.sqlite3")
        tool = UnknownBeforeApplyOnce(tmp_path / "session-effects.sqlite3")
        identity = AuthenticatedIdentity(
            principal_id="user-1",
            principal_kind="user",
            tenant_id="tenant-1",
            roles=frozenset({"user"}),
            scopes=frozenset({"effects:write"}),
            capability_allowlist=frozenset({"synthetic-payments"}),
            policy_version="policy-1",
        )
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.MANUAL),),
            tool=tool,
            reconciliation_port=tool,
            journal=journal,
        )
        service = SessionService(runtime=harness.runtime, journal=journal)
        session = service.create_session(identity)
        request = make_run_request(
            session_id=session.session_id,
            client_request_id="batch07-session-reconcile",
        )
        try:
            approval_wait = await service.run(identity, request)
            approval_id = approval_wait.state.pending_approval_ref
            assert approval_id is not None
            await harness.runtime.submit_approval(
                SubmitApprovalCommand(
                    command_id="approve-session-reconcile",
                    expected_state_version=approval_wait.state.state_version,
                    actor=identity.actor(session_id=session.session_id),
                    run_id=approval_wait.state.run_id,
                    approval_id=approval_id,
                    decision=ApprovalDecision.APPROVE,
                )
            )
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await service.resume_run(identity, approval_wait.state.run_id, request)

            pending = await journal.load_run(approval_wait.state.run_id)
            assert pending is not None
            assert pending.status is RunStatus.WAITING_RECONCILIATION
            with pytest.raises(SessionAccessDenied):
                await service.reconcile_run(
                    AuthenticatedIdentity(
                        principal_id="user-2",
                        principal_kind="user",
                        tenant_id="tenant-1",
                        roles=frozenset({"user"}),
                        scopes=frozenset({"effects:write"}),
                        capability_allowlist=frozenset({"synthetic-payments"}),
                        policy_version="policy-1",
                    ),
                    approval_wait.state.run_id,
                    request,
                    command_id="forged-session-reconcile",
                    expected_state_version=pending.state_version,
                    outcome=ReconciliationOutcome.CONFIRMED_NOT_APPLIED,
                )

            outcome = await service.reconcile_run(
                identity,
                approval_wait.state.run_id,
                request,
                command_id="owner-session-reconcile",
                expected_state_version=pending.state_version,
                outcome=ReconciliationOutcome.CONFIRMED_NOT_APPLIED,
            )
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert tool.ledger.effect_count == 1

            replay = await service.reconcile_run(
                identity,
                approval_wait.state.run_id,
                request,
                command_id="owner-session-reconcile",
                expected_state_version=pending.state_version,
                outcome=ReconciliationOutcome.CONFIRMED_NOT_APPLIED,
            )
            assert replay.state == outcome.state
            with pytest.raises(RecoveryError, match="reused with different content"):
                await service.reconcile_run(
                    identity,
                    approval_wait.state.run_id,
                    request,
                    command_id="owner-session-reconcile",
                    expected_state_version=pending.state_version,
                    outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
                    output={"effect_id": "effect:changed", "applied": True},
                )
        finally:
            journal.close()

    asyncio.run(scenario())


def test_unknown_query_remains_waiting_without_resubmission(tmp_path) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "unknown-journal.sqlite3")
        tool = UnknownQueryTool(tmp_path / "unknown-effects.sqlite3", lose_response=True)
        request = make_run_request(client_request_id="batch07-still-unknown")
        context = _context("run-batch07-still-unknown")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.QUERY),),
            tool=tool,
            reconciliation_port=tool,
            journal=journal,
        )
        try:
            await _approve(harness, request, context)
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context)
            unknown = await harness.runtime.resume(request, context)

            assert unknown.state.status is RunStatus.WAITING_RECONCILIATION
            assert tool.ledger.effect_count == 1
            events = await journal.list_events(context.run_id)
            audit = [e for e in events if e.event_type == EventType.TOOL_RECONCILED]
            assert audit[-1].payload["outcome"] == "unknown"
            assert len([e for e in events if e.event_type == EventType.TOOL_INTENT]) == 1
        finally:
            journal.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("waiting_kind", ["approval", "reconciliation"])
def test_legacy_v1_waiting_run_can_be_cancelled(tmp_path, waiting_kind: str) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / f"legacy-cancel-{waiting_kind}.sqlite3")
        tool = AlwaysUnknownBeforeApply(tmp_path / f"legacy-effects-{waiting_kind}.sqlite3")
        context = _context(f"run-legacy-cancel-{waiting_kind}")
        request = make_run_request(client_request_id=f"legacy-cancel-{waiting_kind}")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.MANUAL),),
            tool=tool,
            reconciliation_port=tool,
            budget=make_budget(schema_version="1.0"),
            journal=journal,
        )
        try:
            if waiting_kind == "approval":
                waiting = await harness.runtime.run(request, context)
                assert waiting.state.status is RunStatus.WAITING_APPROVAL
            else:
                await _approve(harness, request, context)
                with pytest.raises(RecoveryError, match="requires reconciliation"):
                    await harness.runtime.resume(request, context)
                waiting_state = await journal.load_run(context.run_id)
                assert waiting_state is not None
                assert waiting_state.status is RunStatus.WAITING_RECONCILIATION

            cancelled = await harness.runtime.cancel(context.run_id)
            checkpoint = await journal.load_checkpoint(context.run_id)
            assert cancelled is not None and cancelled.status is RunStatus.CANCELLED
            assert checkpoint is not None and checkpoint.checkpoint_version == "1.0"
            assert checkpoint.budget_snapshot.schema_version == "1.0"
        finally:
            journal.close()

    asyncio.run(scenario())


def test_unknown_retry_attempt_waits_for_a_fresh_reconciliation(tmp_path) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "retry-unknown-journal.sqlite3")
        tool = AlwaysUnknownBeforeApply(tmp_path / "retry-unknown-effects.sqlite3")
        request = make_run_request(client_request_id="batch07-retry-still-unknown")
        context = _context("run-batch07-retry-still-unknown")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.MANUAL),),
            tool=tool,
            reconciliation_port=tool,
            journal=journal,
        )
        try:
            await _approve(harness, request, context)
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context)
            waiting = await journal.load_run(context.run_id)
            assert waiting is not None and waiting.pending_invocation_ref is not None
            invocation_id = waiting.pending_invocation_ref
            command = ReconcileInvocationCommand(
                command_id="confirm-first-attempt-not-applied",
                expected_state_version=waiting.state_version,
                actor=_actor(),
                run_id=context.run_id,
                invocation_id=invocation_id,
                outcome=ReconciliationOutcome.CONFIRMED_NOT_APPLIED,
            )
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context, reconciliation=command)

            after_retry = await journal.load_run(context.run_id)
            assert after_retry is not None
            assert after_retry.status is RunStatus.WAITING_RECONCILIATION
            stored = await journal.load_invocation(invocation_id)
            result = await journal.load_result(invocation_id)
            assert stored is not None and stored.attempt == 2
            assert result is not None and result.status is ToolStatus.UNKNOWN_OUTCOME
            assert result.attempt == 2

            waiting_again = await harness.runtime.resume(request, context)

            assert waiting_again.state.status is RunStatus.WAITING_RECONCILIATION
            assert tool.calls == 2
            assert tool.ledger.effect_count == 0
        finally:
            journal.close()

    asyncio.run(scenario())


def test_cancelling_unknown_effect_preserves_unknown_result_without_rollback(tmp_path) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "cancel-journal.sqlite3")
        tool = SQLiteSideEffectTool(tmp_path / "cancel-effects.sqlite3", lose_response=True)
        request = make_run_request(client_request_id="batch07-cancel-unknown")
        context = _context("run-batch07-cancel-unknown")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.QUERY),),
            tool=tool,
            reconciliation_port=tool,
            journal=journal,
        )
        try:
            await _approve(harness, request, context)
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context)
            waiting = await journal.load_run(context.run_id)
            assert waiting is not None and waiting.pending_invocation_ref is not None
            invocation_id = waiting.pending_invocation_ref

            cancelled = await harness.runtime.cancel(context.run_id)

            assert cancelled is not None and cancelled.status is RunStatus.CANCELLED
            assert cancelled.pending_invocation_ref is None
            unresolved = await journal.load_result(invocation_id)
            assert unresolved is not None
            assert unresolved.status is ToolStatus.UNKNOWN_OUTCOME
            assert tool.ledger.effect_count == 1
            steps = await journal.list_steps(context.run_id)
            tool_steps = [step for step in steps if step.kind.value == "tool"]
            assert len(tool_steps) == 1 and tool_steps[0].status.value == "cancelled"
        finally:
            journal.close()

    asyncio.run(scenario())


def test_persisted_cancel_on_restart_keeps_unresolved_effect_unknown(tmp_path) -> None:
    from harness_core.contracts.codec import digest_json
    from harness_core.contracts.session import CancelCommandReceipt, CancelRunCommand

    journal_path = tmp_path / "cancel-unresolved-journal.sqlite3"
    effects_path = tmp_path / "cancel-unresolved-effects.sqlite3"
    request = make_run_request(client_request_id="batch07-cancel-after-intent")
    context = _context("run-batch07-cancel-after-intent")

    async def scenario() -> None:
        journal = SQLiteRunJournal(journal_path)
        wrapped = CrashJournal(journal, crash_on_intent=1)
        tool = SQLiteSideEffectTool(effects_path)
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.QUERY),),
            tool=tool,
            reconciliation_port=tool,
            journal=wrapped,
        )
        await _approve(harness, request, context)
        with pytest.raises(InjectedProcessCrash):
            await harness.runtime.resume(request, context)

        state = await journal.load_run(context.run_id)
        assert (
            state is not None
            and state.status is RunStatus.RUNNING
            and state.pending_invocation_ref is not None
        )
        invocation_id = state.pending_invocation_ref
        command = CancelRunCommand(
            command_id="cancel-after-intent-restart",
            expected_state_version=state.state_version,
            actor=_actor(),
            run_id=context.run_id,
        )
        await journal.save_cancel_receipt(
            CancelCommandReceipt(
                command_id=command.command_id,
                command_digest=digest_json(command.to_dict()),
                run_id=context.run_id,
                state=state,
            )
        )
        journal.close()

        reopened = SQLiteRunJournal(journal_path)
        restarted_tool = SQLiteSideEffectTool(effects_path)
        restarted = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.QUERY),),
            tool=restarted_tool,
            reconciliation_port=restarted_tool,
            journal=reopened,
        )
        try:
            outcome = await restarted.runtime.resume(request, context)
            result = await reopened.load_result(invocation_id)
            steps = await reopened.list_steps(context.run_id)

            assert outcome.state.status is RunStatus.CANCELLED
            assert result is not None and result.status is ToolStatus.UNKNOWN_OUTCOME
            assert restarted_tool.ledger.effect_count == 0
            tool_steps = [step for step in steps if step.kind.value == "tool"]
            assert len(tool_steps) == 1 and tool_steps[0].status.value == "cancelled"
        finally:
            reopened.close()

    asyncio.run(scenario())


def test_cancellation_during_unknown_reconciliation_query_is_persisted(tmp_path) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "query-cancel-journal.sqlite3")
        tool = BlockingUnknownQueryTool(tmp_path / "query-cancel-effects.sqlite3")
        request = make_run_request(client_request_id="batch07-query-cancel")
        context = _context("run-batch07-query-cancel")
        harness = make_runtime(
            model=_model(),
            definitions=(_capability(ReconciliationMode.QUERY),),
            tool=tool,
            reconciliation_port=tool,
            journal=journal,
        )
        try:
            await _approve(harness, request, context)
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context)
            waiting = await journal.load_run(context.run_id)
            assert waiting is not None and waiting.pending_invocation_ref is not None
            invocation_id = waiting.pending_invocation_ref

            resume = asyncio.create_task(harness.runtime.resume(request, context))
            await asyncio.wait_for(tool.query_started.wait(), timeout=2)
            await harness.runtime.cancel(context.run_id)
            tool.release_query.set()
            outcome = await resume

            assert outcome.state.status is RunStatus.CANCELLED
            assert outcome.state.pending_invocation_ref is None
            result = await journal.load_result(invocation_id)
            assert result is not None and result.status is ToolStatus.UNKNOWN_OUTCOME
            assert tool.ledger.effect_count == 1
        finally:
            tool.release_query.set()
            journal.close()

    asyncio.run(scenario())


def _start_worker_until_marker(command: list[str], env: dict[str, str], marker: Path) -> None:
    process = subprocess.Popen(
        command,
        cwd=Path(command[1]).parents[3],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 20
    while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    if not marker.exists():
        process.kill()
        stdout, stderr = process.communicate(timeout=5)
        pytest.fail(
            f"Batch07 worker did not reach its crash point; returncode={process.returncode}, "
            f"stdout={stdout!r}, stderr={stderr!r}"
        )
    process.kill()
    process.communicate(timeout=5)


def _worker_command(backend: Path, *args: str) -> tuple[list[str], dict[str, str]]:
    worker = backend / "tests" / "harness" / "fixtures" / "effect_worker.py"
    env = os.environ.copy()
    extra_paths = [str(backend / "src"), str(backend)]
    current = env.get("PYTHONPATH")
    if current:
        extra_paths.append(current)
    env["PYTHONPATH"] = os.pathsep.join(extra_paths)
    return [sys.executable, str(worker), *args], env


@pytest.mark.parametrize(
    "window",
    [
        "before_intent",
        "after_intent",
        "before_effect",
        "after_effect",
        "before_result_commit",
        "after_result_commit",
    ],
)
def test_process_kill_at_each_effect_window_keeps_effect_count_at_most_one(
    tmp_path,
    window: str,
) -> None:
    backend = Path(__file__).resolve().parents[3]
    journal = tmp_path / f"{window}-journal.sqlite3"
    effects = tmp_path / f"{window}-effects.sqlite3"
    marker = tmp_path / f"{window}.ready"
    run_id = f"run-batch07-{window}"
    shared = (
        "--journal",
        str(journal),
        "--effects",
        str(effects),
        "--marker",
        str(marker),
        "--run-id",
        run_id,
    )
    start, env = _worker_command(backend, "start", "--window", window, *shared)
    _start_worker_until_marker(start, env, marker)

    resume, env = _worker_command(backend, "resume", *shared)
    completed = subprocess.run(
        resume,
        cwd=backend,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    outcome = json.loads(completed.stdout)

    assert outcome["status"] == RunStatus.SUCCEEDED.value
    assert SQLiteSideEffectLedger(effects).effect_count == 1
