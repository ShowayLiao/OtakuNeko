"""SQLite Journal transaction and concurrency checks for Batch04."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request
from tests.harness.support import FIXED_NOW, make_invocation, make_run_state

from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import (
    ExecutionContext,
    RunResult,
    RunStatus,
    StepKind,
    StepRecord,
    StepStatus,
)
from harness_core.contracts.journal import JournalCommit, JournalConflict
from harness_core.contracts.models import Disposition, FinalAnswer
from harness_core.contracts.session import (
    CancelCommandReceipt,
    CommandActor,
    CreateRunCommand,
)
from harness_core.contracts.tools import ToolResult, ToolStatus


def _event(sequence: int, event_id: str) -> EventEnvelope:
    return EventEnvelope(
        event_id=event_id,
        run_id="run-1",
        sequence=sequence,
        occurred_at=FIXED_NOW,
        event_type=EventType.RUN_STARTED.value,
        payload_type="RunStarted",
        durability=EventDurability.DURABLE_FACT,
        payload={"status": "running"},
    )


def _journal_type():
    from harness_adapters.state.sqlite import SQLiteRunJournal

    return SQLiteRunJournal


@pytest.mark.parametrize(
    "table",
    [
        "runs",
        "runtime_events",
        "steps",
        "invocation_intents",
        "invocation_results",
        "run_results",
    ],
)
def test_sqlite_failure_rolls_back_all_commit_facts(tmp_path: Path, table: str) -> None:
    journal_type = _journal_type()
    path = tmp_path / "journal.db"
    journal = journal_type(path)
    journal._connection.execute(
        f"""CREATE TRIGGER fail_commit_insert BEFORE INSERT ON {table}
            BEGIN SELECT RAISE(ABORT, 'injected write failure'); END"""
    )
    step = StepRecord(
        step_id="step-1",
        run_id="run-1",
        kind=StepKind.MODEL,
        status=StepStatus.SUCCEEDED,
        started_at=FIXED_NOW,
        ended_at=FIXED_NOW,
    )

    async def scenario() -> None:
        with pytest.raises(sqlite3.IntegrityError, match="injected write failure"):
            await journal.commit(
                JournalCommit(
                    run_id="run-1",
                    expected_state_version=0,
                    new_state=make_run_state(
                        state_version=1,
                        status=RunStatus.SUCCEEDED,
                        last_durable_sequence=1,
                    ),
                    events=(_event(1, "evt-1"),),
                    steps=(step,),
                    invocation_intents=(make_invocation(),),
                    invocation_results=(
                        ToolResult(
                            invocation_id="inv-1",
                            status=ToolStatus.SUCCEEDED,
                            output={"items": []},
                        ),
                    ),
                    run_result=RunResult(
                        run_id="run-1",
                        status=RunStatus.SUCCEEDED,
                        finished_at=FIXED_NOW,
                        final_output_ref="answer:run-1",
                    ),
                    final_answer=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="done",
                    ),
                )
            )
        assert await journal.load_run("run-1") is None
        assert await journal.list_events("run-1") == ()
        assert await journal.list_steps("run-1") == ()
        assert await journal.load_invocation("inv-1") is None
        assert await journal.load_result("inv-1") is None
        assert await journal.load_run_result("run-1") is None
        assert await journal.load_final_answer("run-1") is None

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


@pytest.mark.parametrize("table", ["run_owners", "run_admissions", "session_slots"])
def test_admission_failure_rolls_back_owner_key_and_active_slot(
    tmp_path: Path,
    table: str,
) -> None:
    from harness_adapters.state.sqlite import SQLiteRunJournal

    journal = SQLiteRunJournal(tmp_path / "admission.db")
    journal._connection.execute(
        f"""CREATE TRIGGER fail_admission_insert BEFORE INSERT ON {table}
            BEGIN SELECT RAISE(ABORT, 'injected admission failure'); END"""
    )
    request = make_run_request(session_id="session-1", client_request_id="request-1")
    context = ExecutionContext(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset(),
        run_id="run-1",
        trace_id="trace-1",
        session_id="session-1",
        capability_allowlist=frozenset(),
        policy_version="policy-1",
    )
    actor = CommandActor(
        principal_id="user-1",
        tenant_id="tenant-1",
        session_id="session-1",
    )
    command = CreateRunCommand(
        command_id="request-1",
        expected_state_version=0,
        actor=actor,
        request=request,
        execution_context=context,
    )

    async def scenario() -> None:
        with pytest.raises(sqlite3.IntegrityError, match="injected admission failure"):
            await journal.reserve(command, run_id="run-1")
        assert await journal.owner_for_run("run-1") is None
        assert await journal.list_run_ids(actor) == ()
        journal._connection.execute("DROP TRIGGER fail_admission_insert")
        retry = await journal.reserve(command, run_id="run-1")
        assert retry.created and retry.run_id == "run-1"

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_cancel_receipt_write_failure_does_not_leave_a_partial_receipt(
    tmp_path: Path,
) -> None:
    from harness_adapters.state.sqlite import SQLiteRunJournal

    journal = SQLiteRunJournal(tmp_path / "cancel.db")
    state = make_run_state(run_id="run-1", state_version=1, status=RunStatus.RUNNING)
    journal._connection.execute(
        """CREATE TRIGGER fail_cancel_insert BEFORE INSERT ON cancel_receipts
           BEGIN SELECT RAISE(ABORT, 'injected cancel failure'); END"""
    )
    receipt = CancelCommandReceipt(
        command_id="cancel-1",
        command_digest="sha256:0000000000000000000000000000000000000000000000000000000000000000",
        run_id="run-1",
        state=state,
    )

    async def scenario() -> None:
        await journal.commit(
            JournalCommit(
                run_id="run-1",
                expected_state_version=0,
                new_state=state,
            )
        )
        with pytest.raises(sqlite3.IntegrityError, match="injected cancel failure"):
            await journal.save_cancel_receipt(receipt)
        assert await journal.load_cancel_receipt("cancel-1") is None
        journal._connection.execute("DROP TRIGGER fail_cancel_insert")
        assert await journal.save_cancel_receipt(receipt) == receipt

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_sqlite_cas_is_serialized_across_connections(tmp_path: Path) -> None:
    journal_type = _journal_type()
    first = journal_type(tmp_path / "journal.db")
    second = journal_type(tmp_path / "journal.db")

    async def commit(journal, event_id: str):
        return await journal.commit(
            JournalCommit(
                run_id="run-1",
                expected_state_version=0,
                new_state=make_run_state(
                    state_version=1,
                    status=RunStatus.RUNNING,
                    last_durable_sequence=1,
                ),
                events=(_event(1, event_id),),
            )
        )

    async def scenario() -> None:
        results = await asyncio.gather(
            commit(first, "evt-a"), commit(second, "evt-b"), return_exceptions=True
        )
        assert sum(not isinstance(value, BaseException) for value in results) == 1
        conflicts = [value for value in results if isinstance(value, JournalConflict)]
        assert len(conflicts) == 1
        state = await first.load_run("run-1")
        assert state is not None and state.state_version == 1
        assert len(await first.list_events("run-1")) == 1

    try:
        asyncio.run(scenario())
    finally:
        first.close()
        second.close()


def test_sqlite_requires_supported_schema_and_durability_pragmas(tmp_path: Path) -> None:
    journal_type = _journal_type()
    path = tmp_path / "journal.db"
    journal = journal_type(path)
    try:
        assert journal._connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert journal._connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert journal._connection.execute("PRAGMA synchronous").fetchone()[0] == 2
    finally:
        journal.close()

    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version = 999")
    connection.close()
    with pytest.raises(ValueError, match="schema version"):
        journal_type(path)


@pytest.mark.parametrize("backend", ["inmemory", "sqlite"])
def test_missing_run_admission_keeps_slot_for_same_key_retry_only(
    backend: str,
    tmp_path: Path,
) -> None:
    from harness_core.runtime.admission import InMemoryRunAdmission, SessionBusy

    if backend == "inmemory":
        admission = InMemoryRunAdmission()
    else:
        from harness_adapters.state.sqlite import SQLiteRunJournal

        admission = SQLiteRunJournal(tmp_path / "admission-retry.db")

    actor = CommandActor(
        principal_id="user-1",
        tenant_id="tenant-1",
        session_id="session-1",
    )
    original_request = make_run_request(session_id="session-1", client_request_id="request-1")
    original_context = ExecutionContext(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset(),
        run_id="run-1",
        trace_id="trace-1",
        session_id="session-1",
        capability_allowlist=frozenset(),
        policy_version="policy-1",
    )
    original = CreateRunCommand(
        command_id="request-1",
        expected_state_version=0,
        actor=actor,
        request=original_request,
        execution_context=original_context,
    )
    other_request = make_run_request(session_id="session-1", client_request_id="request-2")
    other = CreateRunCommand(
        command_id="request-2",
        expected_state_version=0,
        actor=actor,
        request=other_request,
        execution_context=ExecutionContext(
            principal_id="user-1",
            principal_kind="user",
            tenant_id="tenant-1",
            roles=frozenset({"user"}),
            scopes=frozenset(),
            run_id="run-2",
            trace_id="trace-2",
            session_id="session-1",
            capability_allowlist=frozenset(),
            policy_version="policy-1",
        ),
    )

    async def scenario() -> None:
        first = await admission.reserve(original, run_id="run-1")
        assert first.created
        await admission.complete(
            original.actor,
            run_id="run-1",
            terminal=False,
            run_missing=True,
        )

        with pytest.raises(SessionBusy):
            await admission.reserve(other, run_id="run-2")
        retry = await admission.reserve(original, run_id="candidate-run")
        assert not retry.created and retry.run_id == "run-1"
        with pytest.raises(SessionBusy):
            await admission.reserve(other, run_id="run-2")

    try:
        asyncio.run(scenario())
    finally:
        if backend == "sqlite":
            admission.close()
