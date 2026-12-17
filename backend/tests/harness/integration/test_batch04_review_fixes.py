"""Regression checks for issues found in the independent Batch04 review."""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import (
    FakeModelB,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.transcript import InMemoryTranscript
from harness_core.contracts.context import MessageRole
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
)


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _scripted_model(finish_reason: FinishReason, disposition: Disposition) -> ScriptedModel:
    return ScriptedModel(
        provider_id="scripted-review",
        model_id="review-model",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=disposition, content="scripted answer"),
                ),
                finish_reason=finish_reason,
                safe_error=(
                    "provider_unavailable" if finish_reason is FinishReason.ERROR else None
                ),
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


def test_model_error_finish_reason_fails_run_without_exposing_provider_error() -> None:
    model = _scripted_model(FinishReason.ERROR, Disposition.ANSWERED)
    harness = make_runtime(model=model)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))
    event_types = {event.event_type for event in outcome.events}

    assert outcome.state.status is RunStatus.FAILED
    assert outcome.result.safe_error_code == "model_error"
    assert outcome.final_answer is None
    assert outcome.steps[0].status.value == "failed"
    assert EventType.MODEL_FAILED.value in event_types
    assert EventType.MODEL_COMPLETED.value not in event_types
    assert EventType.RUN_FAILED.value in event_types
    assert "provider_unavailable" not in repr(outcome)


@pytest.mark.parametrize(
    ("finish_reason", "disposition"),
    [
        (FinishReason.LENGTH, Disposition.ANSWERED),
        (FinishReason.CONTENT_FILTER, Disposition.REFUSED),
    ],
)
def test_non_error_final_finish_reasons_remain_final(
    finish_reason: FinishReason,
    disposition: Disposition,
) -> None:
    harness = make_runtime(model=_scripted_model(finish_reason, disposition))

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert outcome.final_answer is not None
    assert outcome.final_answer.disposition is disposition


def test_terminal_run_does_not_remain_in_runtime_memory() -> None:
    decision = ModelDecision(
        kind=DecisionKind.FINAL,
        final=FinalAnswer(disposition=Disposition.ANSWERED, content="done"),
    )
    model = ScriptedModel(
        provider_id="scripted-reuse",
        model_id="review-model",
        turns=tuple(
            ScriptedTurn(decision=decision, finish_reason=FinishReason.STOP) for _ in range(8)
        ),
        capabilities=fake_model_capabilities(),
    )
    harness = make_runtime(model=model)

    async def scenario() -> None:
        for index in range(8):
            await harness.runtime.run(
                make_run_request(client_request_id=f"request-{index}"),
                make_context(run_id=f"run-{index}"),
            )

    asyncio.run(scenario())

    assert harness.runtime._tokens == {}
    assert not hasattr(harness.runtime, "_outcomes")


def test_session_preparation_failure_retries_only_the_same_request() -> None:
    class FailFirstUserAppend(InMemoryTranscript):
        def __init__(self) -> None:
            super().__init__()
            self.fail_next_user = True

        def append(self, session_id: str, entry) -> None:
            if entry.role is MessageRole.USER and self.fail_next_user:
                self.fail_next_user = False
                raise RuntimeError("injected user transcript append failure")
            super().append(session_id, entry)

    identity = _identity()
    transcript = FailFirstUserAppend()
    harness = make_runtime(model=FakeModelB(), journal=InMemoryRunJournal())
    run_ids = iter(range(1, 10))
    service = SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        transcript=transcript,
        id_factory=lambda prefix: (
            "session-stable" if prefix == "session" else f"run-{next(run_ids)}"
        ),
    )
    service.create_session(identity)
    request = make_run_request(
        session_id="session-stable",
        client_request_id="request-preparation-retry",
    )

    async def scenario() -> None:
        with pytest.raises(RuntimeError, match="injected user transcript append"):
            await service.run(identity, request)
        assert await harness.journal.load_run("run-1") is None

        outcome = await service.run(
            identity,
            request,
        )
        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.state.run_id == "run-1"
        assert len(model_requests := harness.runtime._model.requests) == 1
        assert model_requests[0].run_id == outcome.state.run_id
        assert [entry.entry_id for entry in transcript.snapshot("session-stable")] == [
            "run-1:user",
            "run-1:assistant",
        ]

    asyncio.run(scenario())


class _BlockingModel:
    def __init__(self) -> None:
        self.delegate = FakeModelB()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    @property
    def capabilities(self):
        return self.delegate.capabilities

    async def infer(self, request):
        self.entered.set()
        await self.release.wait()
        return await self.delegate.infer(request)

    async def stream_control(self, request):
        self.entered.set()
        await self.release.wait()
        async for fact in self.delegate.stream_control(request):
            yield fact


def _sqlite_cancel_service(tmp_path: Path, model: _BlockingModel):
    identity = _identity()
    journal = SQLiteRunJournal(tmp_path / "cancel-review.db")
    service_runtime = make_runtime(model=model, journal=journal)
    service = SessionService(
        runtime=service_runtime.runtime,
        journal=journal,
        id_factory=lambda prefix: f"{prefix}-stable",
    )
    session = service.create_session(identity)
    request = make_run_request(session_id=session.session_id, client_request_id="request-cancel")
    return identity, journal, service_runtime.runtime, service, session, request


def test_cancel_receipt_write_failure_has_no_cancel_effect_and_same_id_can_retry(
    tmp_path: Path,
) -> None:
    class FailOnceReceiptJournal(SQLiteRunJournal):
        def __init__(self, path: Path) -> None:
            super().__init__(path)
            self.fail_next_receipt = True

        async def save_cancel_receipt(self, receipt):
            if self.fail_next_receipt:
                self.fail_next_receipt = False
                raise sqlite3.OperationalError("injected cancel receipt failure")
            return await super().save_cancel_receipt(receipt)

    model = _BlockingModel()
    identity = _identity()
    journal = FailOnceReceiptJournal(tmp_path / "cancel-receipt-failure.db")
    runtime = make_runtime(model=model, journal=journal).runtime
    service = SessionService(
        runtime=runtime,
        journal=journal,
        id_factory=lambda prefix: f"{prefix}-stable",
    )
    session = service.create_session(identity)
    request = make_run_request(session_id=session.session_id, client_request_id="request-cancel")

    async def scenario() -> None:
        running = asyncio.create_task(service.run(identity, request))
        await asyncio.wait_for(model.entered.wait(), timeout=1)
        before = (await service.list_runs(identity, session.session_id))[0].state

        with pytest.raises(sqlite3.OperationalError, match="injected cancel receipt"):
            await service.cancel_run(
                identity,
                before.run_id,
                command_id="cancel-retry",
                expected_state_version=before.state_version,
            )
        assert not runtime._tokens[before.run_id].cancelled
        assert await journal.load_run(before.run_id) == before

        accepted = await service.cancel_run(
            identity,
            before.run_id,
            command_id="cancel-retry",
            expected_state_version=before.state_version,
        )
        assert accepted == before
        model.release.set()
        outcome = await running
        assert outcome.state.status is RunStatus.CANCELLED

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_cancel_receipt_replay_reapplies_runtime_cancel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = _BlockingModel()
    identity, journal, runtime, service, session, request = _sqlite_cancel_service(tmp_path, model)
    original_cancel = runtime.cancel
    fail_once = True

    async def fail_first_cancel(run_id: str):
        nonlocal fail_once
        if fail_once:
            fail_once = False
            raise RuntimeError("injected runtime cancel failure")
        return await original_cancel(run_id)

    monkeypatch.setattr(runtime, "cancel", fail_first_cancel)

    async def scenario() -> None:
        running = asyncio.create_task(service.run(identity, request))
        await asyncio.wait_for(model.entered.wait(), timeout=1)
        before = (await service.list_runs(identity, session.session_id))[0].state

        with pytest.raises(RuntimeError, match="injected runtime cancel failure"):
            await service.cancel_run(
                identity,
                before.run_id,
                command_id="cancel-replay",
                expected_state_version=before.state_version,
            )
        assert await journal.load_cancel_receipt("cancel-replay") is not None

        replayed = await service.cancel_run(
            identity,
            before.run_id,
            command_id="cancel-replay",
            expected_state_version=before.state_version,
        )
        assert replayed == before
        model.release.set()
        outcome = await running
        assert outcome.state.status is RunStatus.CANCELLED

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


@pytest.mark.parametrize("suspend_before_cancel", [False, True])
def test_cancel_after_restart_prevents_model_decision_from_dispatching_tool(
    tmp_path: Path, suspend_before_cancel: bool
) -> None:
    from harness_adapters.fakes.models import FakeModelA, FakeModelB
    from harness_application.sessions.sqlite_transcript import SQLiteTranscript

    class InferOnlyFakeModelA:
        def __init__(self) -> None:
            self._inner = FakeModelA()
            self.capabilities = replace(self._inner.capabilities, supports_stream=False)

        async def infer(self, request):
            return await self._inner.infer(request)

    class SimulatedProcessCrash(BaseException):
        pass

    class CrashAfterModelDecisionJournal(SQLiteRunJournal):
        async def commit(self, commit):
            result = await super().commit(commit)
            if any(event.event_type == EventType.MODEL_COMPLETED.value for event in commit.events):
                raise SimulatedProcessCrash
            return result

    journal_path = tmp_path / "cancel-after-model.sqlite3"
    transcript_path = tmp_path / "cancel-after-model-transcript.sqlite3"
    journal = CrashAfterModelDecisionJournal(journal_path)
    transcript = SQLiteTranscript(transcript_path)
    harness = make_runtime(model=InferOnlyFakeModelA(), journal=journal)
    service = SessionService(
        runtime=harness.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=lambda prefix: {
            "session": "session-cancel",
            "run": "run-cancel",
            "trace": "trace-cancel",
        }[prefix],
    )
    session = service.create_session(_identity())
    request = make_run_request(
        session_id=session.session_id,
        client_request_id="cancel-after-restart",
    )

    with pytest.raises(SimulatedProcessCrash):
        asyncio.run(service.run(_identity(), request))
    journal.close()
    transcript.close()

    with (
        SQLiteRunJournal(journal_path) as reopened,
        SQLiteTranscript(transcript_path) as reopened_transcript,
    ):
        before = asyncio.run(reopened.load_run("run-cancel"))
        assert before is not None and before.status is RunStatus.RUNNING

        restarted_model = FakeModelB()
        restarted = make_runtime(model=restarted_model, journal=reopened)
        restarted_service = SessionService(
            runtime=restarted.runtime,
            journal=reopened,
            transcript=reopened_transcript,
        )
        if suspend_before_cancel:
            before = asyncio.run(
                restarted.runtime.suspend(before.run_id, reason_code="model_credential_unavailable")
            )
            assert before is not None and before.status is RunStatus.INTERRUPTED
        asyncio.run(
            restarted_service.cancel_run(
                _identity(),
                "run-cancel",
                command_id="cancel-command-after-restart",
                expected_state_version=before.state_version,
            )
        )
        cancelled = asyncio.run(reopened.load_run("run-cancel"))
        assert cancelled is not None and cancelled.status is RunStatus.CANCELLED
        checkpoint = asyncio.run(reopened.load_checkpoint("run-cancel"))
        assert checkpoint is not None and checkpoint.state_version == cancelled.state_version
        events = asyncio.run(reopened.list_events("run-cancel"))
        assert events[-1].event_type == EventType.RUN_CANCELLED.value
        outcome = asyncio.run(restarted_service.resume_run(_identity(), "run-cancel", request))

        assert outcome.state.status is RunStatus.CANCELLED
        assert restarted_model.requests == ()
        assert restarted.tool.invocations == ()
        result = asyncio.run(reopened.load_run_result("run-cancel"))
        assert result is not None and result.status is RunStatus.CANCELLED
        next_request = replace(request, client_request_id="after-cancelled-run")
        next_outcome = asyncio.run(restarted_service.run(_identity(), next_request))
        assert next_outcome.state.status is RunStatus.SUCCEEDED
