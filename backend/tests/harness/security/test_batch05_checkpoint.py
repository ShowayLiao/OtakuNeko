from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA, FakeModelB, fake_model_capabilities
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import (
    IdempotencyConflict,
    SessionAccessDenied,
    SessionService,
)
from harness_application.sessions.transcript import InMemoryTranscript
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.tools import ToolResult, ToolStatus
from harness_core.runtime.admission import InMemoryRunAdmission
from harness_core.runtime.recovery import RecoveryError, RecoveryPolicy
from harness_core.state.checkpoint import RunCheckpoint


class SimulatedProcessStop(BaseException):
    """Leave the durable Run at an in-flight model boundary."""


class StopDuringModel:
    capabilities = fake_model_capabilities()

    async def infer(self, request):
        raise SimulatedProcessStop("model outcome is unknown")

    async def stream_control(self, request):
        raise SimulatedProcessStop("model outcome is unknown")
        yield request  # pragma: no cover

    async def stream(self, request):
        raise AssertionError("Runtime uses stream_control for these recovery tests")
        yield request  # pragma: no cover


class StopAfterRunStartedJournal:
    def __init__(self, journal) -> None:
        self._journal = journal

    def __getattr__(self, name: str):
        return getattr(self._journal, name)

    async def load_checkpoint(self, run_id: str) -> RunCheckpoint | None:
        return await self._journal.load_checkpoint(run_id)

    async def commit(self, commit):
        result = await self._journal.commit(commit)
        if any(event.event_type == EventType.RUN_STARTED for event in commit.events):
            raise SimulatedProcessStop("Run started")
        return result


class StopAfterApprovalWaitJournal:
    def __init__(self, journal) -> None:
        self._journal = journal

    def __getattr__(self, name: str):
        return getattr(self._journal, name)

    async def load_checkpoint(self, run_id: str) -> RunCheckpoint | None:
        return await self._journal.load_checkpoint(run_id)

    async def commit(self, commit):
        result = await self._journal.commit(commit)
        if commit.new_state.status is RunStatus.WAITING_APPROVAL:
            raise SimulatedProcessStop("approval wait committed")
        return result


class MutableClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 10, 28, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


async def _stopped_run(*, deadline: str | None = None):
    clock = MutableClock()
    harness = make_runtime(model=StopDuringModel(), clock=clock)
    request = make_run_request(client_request_id="batch05-security")
    context = make_context(run_id="run-batch05-security", deadline=deadline)
    with pytest.raises(SimulatedProcessStop):
        await harness.runtime.run(request, context)
    return harness, request, context, clock


def test_recovery_rejects_policy_deadline_and_capability_definition_changes() -> None:
    async def scenario() -> None:
        harness, request, context, _ = await _stopped_run(deadline="2026-10-28T00:10:00Z")
        initial_events = await harness.journal.list_events(context.run_id)

        with pytest.raises(RecoveryError, match="policy version"):
            await harness.runtime.resume(
                request,
                replace(context, policy_version="policy-revoked"),
            )
        with pytest.raises(RecoveryError, match="original absolute Run deadline"):
            await harness.runtime.resume(
                request,
                replace(context, deadline="2026-10-28T00:20:00Z"),
            )

        changed_definition = replace(
            FAKE_SEARCH_CAPABILITY,
            description="A changed capability definition",
        )
        replacement = make_runtime(
            model=FakeModelB(),
            definitions=(changed_definition,),
            journal=harness.journal,
        )
        with pytest.raises(RecoveryError, match="capability definitions changed"):
            await replacement.runtime.resume(request, context)

        assert await harness.journal.list_events(context.run_id) == initial_events

    asyncio.run(scenario())


def test_expired_deadline_settles_inflight_model_budget_without_retry() -> None:
    async def scenario() -> None:
        deadline = "2026-10-28T00:10:00Z"
        harness, request, context, clock = await _stopped_run(deadline=deadline)
        clock.now += timedelta(minutes=11)

        outcome = await harness.runtime.resume(
            request,
            context,
            policy=RecoveryPolicy(retry_unknown_model_call=True),
        )

        assert outcome.state.status is RunStatus.TIMED_OUT
        assert outcome.state.budget_snapshot.used_model_calls == 1
        assert outcome.state.budget_snapshot.reserved_model_calls == 0

    asyncio.run(scenario())


def test_deadline_expires_while_waiting_for_approval() -> None:
    async def scenario() -> None:
        clock = MutableClock()
        journal = InMemoryRunJournal()
        model = FakeModelA()
        approved_definition = replace(
            FAKE_SEARCH_CAPABILITY,
            approval_policy_ref="approval-search-v1",
        )
        harness = make_runtime(
            model=model,
            definitions=(approved_definition,),
            journal=StopAfterApprovalWaitJournal(journal),
            clock=clock,
        )
        request = make_run_request(client_request_id="approval-deadline")
        context = make_context(
            run_id="run-approval-deadline",
            deadline="2026-10-28T00:10:00Z",
        )
        with pytest.raises(SimulatedProcessStop, match="approval wait committed"):
            await harness.runtime.run(request, context)

        state = await journal.load_run(context.run_id)
        checkpoint = await journal.load_checkpoint(context.run_id)
        assert state is not None and checkpoint is not None
        assert state.status is RunStatus.WAITING_APPROVAL
        assert state.pending_approval_ref is not None
        assert state.pending_invocation_ref is not None
        approval = await journal.load_approval(state.pending_approval_ref)
        assert approval is not None
        clock.now += timedelta(minutes=11)

        outcome = await harness.runtime.resume(request, context)

        assert outcome.state.status is RunStatus.TIMED_OUT
        assert len(model.requests) == 1
        assert harness.tool.invocations == ()
        expired = await journal.load_approval(approval.approval_id)
        assert expired is not None and expired.status.value == "expired"

    asyncio.run(scenario())


def test_recovery_rejects_observation_reference_without_journal_facts() -> None:
    class InvalidReferenceJournal:
        def __init__(self, journal) -> None:
            self._journal = journal

        def __getattr__(self, name: str):
            return getattr(self._journal, name)

        async def load_checkpoint(self, run_id: str) -> RunCheckpoint | None:
            checkpoint = await self._journal.load_checkpoint(run_id)
            if checkpoint is None:
                return None
            control_state = dict(checkpoint.serialized_control_state)
            control_state["observation_refs"] = ["invocation-without-journal-facts"]
            return RunCheckpoint.create(
                run_id=checkpoint.run_id,
                state_version=checkpoint.state_version,
                last_durable_sequence=checkpoint.last_durable_sequence,
                serialized_control_state=control_state,
                budget_snapshot=checkpoint.budget_snapshot,
                strategy_id=checkpoint.strategy_id,
                strategy_version=checkpoint.strategy_version,
                pending_invocation_ref=checkpoint.pending_invocation_ref,
                pending_approval_ref=checkpoint.pending_approval_ref,
                capability_hashes=checkpoint.capability_hashes,
                policy_version=checkpoint.policy_version,
                deadline=checkpoint.deadline,
                timestamp=checkpoint.timestamp,
            )

    async def scenario() -> None:
        harness, request, context, _ = await _stopped_run()
        replacement = make_runtime(
            model=FakeModelB(),
            journal=InvalidReferenceJournal(harness.journal),
        )
        with pytest.raises(RecoveryError, match="has no Journal result"):
            await replacement.runtime.resume(request, context)

    asyncio.run(scenario())


def test_recovery_rejects_observation_reference_from_another_run() -> None:
    class MarkerTool:
        def __init__(self, marker: str) -> None:
            self.marker = marker

        async def invoke(self, invocation, context) -> ToolResult:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.SUCCEEDED,
                attempt=invocation.attempt,
                output={"query": self.marker, "items": []},
            )

    class StopAfterToolCompletedJournal:
        def __init__(self, journal) -> None:
            self._journal = journal

        def __getattr__(self, name: str):
            return getattr(self._journal, name)

        async def load_checkpoint(self, run_id: str) -> RunCheckpoint | None:
            return await self._journal.load_checkpoint(run_id)

        async def commit(self, commit):
            result = await self._journal.commit(commit)
            if any(event.event_type == EventType.TOOL_COMPLETED for event in commit.events):
                raise SimulatedProcessStop("tool result committed")
            return result

    class ForeignObservationCheckpointJournal:
        def __init__(self, journal, *, run_id: str, foreign_invocation_id: str) -> None:
            self._journal = journal
            self._run_id = run_id
            self._foreign_invocation_id = foreign_invocation_id

        def __getattr__(self, name: str):
            return getattr(self._journal, name)

        async def load_checkpoint(self, run_id: str) -> RunCheckpoint | None:
            checkpoint = await self._journal.load_checkpoint(run_id)
            if checkpoint is None or run_id != self._run_id:
                return checkpoint
            control_state = dict(checkpoint.serialized_control_state)
            control_state["observation_refs"] = [self._foreign_invocation_id]
            return RunCheckpoint.create(
                run_id=checkpoint.run_id,
                state_version=checkpoint.state_version,
                last_durable_sequence=checkpoint.last_durable_sequence,
                serialized_control_state=control_state,
                budget_snapshot=checkpoint.budget_snapshot,
                strategy_id=checkpoint.strategy_id,
                strategy_version=checkpoint.strategy_version,
                pending_invocation_ref=checkpoint.pending_invocation_ref,
                pending_approval_ref=checkpoint.pending_approval_ref,
                capability_hashes=checkpoint.capability_hashes,
                policy_version=checkpoint.policy_version,
                deadline=checkpoint.deadline,
                timestamp=checkpoint.timestamp,
            )

    async def scenario() -> None:
        journal = InMemoryRunJournal()
        foreign = make_runtime(
            model=FakeModelA(),
            journal=journal,
            tool=MarkerTool("tenant-b-private-marker"),
        )
        foreign_request = make_run_request(
            session_id="session-b",
            client_request_id="foreign-request",
        )
        foreign_context = make_context(
            run_id="run-foreign",
            principal_id="owner-b",
            tenant_id="tenant-b",
            session_id="session-b",
        )
        foreign_outcome = await foreign.runtime.run(foreign_request, foreign_context)
        foreign_invocation_id = foreign_outcome.observations[0].invocation_id

        victim_request = make_run_request(client_request_id="victim-request")
        victim_context = make_context(run_id="run-victim")
        victim = make_runtime(
            model=FakeModelA(),
            journal=StopAfterToolCompletedJournal(journal),
            tool=MarkerTool("tenant-a-public-marker"),
        )
        with pytest.raises(SimulatedProcessStop):
            await victim.runtime.run(victim_request, victim_context)

        checkpoint_port = ForeignObservationCheckpointJournal(
            journal,
            run_id=victim_context.run_id,
            foreign_invocation_id=foreign_invocation_id,
        )
        resumed = make_runtime(model=FakeModelB(), journal=checkpoint_port)
        with pytest.raises(RecoveryError, match="belongs to another Run"):
            await resumed.runtime.resume(victim_request, victim_context)

    asyncio.run(scenario())


def _identity(principal_id: str = "user-1", tenant_id: str = "tenant-1") -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal_id,
        principal_kind="user",
        tenant_id=tenant_id,
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def test_session_resume_requires_original_owner_and_admitted_request() -> None:
    async def scenario() -> None:
        identity = _identity()
        journal = InMemoryRunJournal()
        admission = InMemoryRunAdmission()
        transcript = InMemoryTranscript()
        ids = iter(("session-1", "run-1", "trace-start", "trace-resume"))
        first = make_runtime(model=StopDuringModel(), journal=journal)
        service = SessionService(
            runtime=first.runtime,
            journal=journal,
            admission=admission,
            transcript=transcript,
            id_factory=lambda prefix: next(ids),
        )
        session = service.create_session(identity)
        request = make_run_request(session_id=session.session_id, client_request_id="admitted")
        with pytest.raises(SimulatedProcessStop):
            await service.run(identity, request)

        run_id = (await admission.list_run_ids(identity.actor(session_id=session.session_id)))[0]
        with pytest.raises(SessionAccessDenied):
            await service.resume_run(_identity("another-user"), run_id, request)
        changed_request = make_run_request(
            session_id=session.session_id,
            client_request_id=request.client_request_id,
            text="different payload",
        )
        with pytest.raises(IdempotencyConflict):
            await service.resume_run(identity, run_id, changed_request)

        resumed_runtime = make_runtime(model=FakeModelB(), journal=journal)
        resumed_service = SessionService(
            runtime=resumed_runtime.runtime,
            journal=journal,
            admission=admission,
            transcript=transcript,
            id_factory=lambda prefix: "trace-resume",
        )
        outcome = await resumed_service.resume_run(
            identity,
            run_id,
            request,
            policy=RecoveryPolicy(retry_unknown_model_call=True),
        )
        assert outcome.state.status is RunStatus.SUCCEEDED

    asyncio.run(scenario())
