"""Application-level Run event outbox and result-readable projections.

These tests cover the durable event source that the global (application-level)
event API streams from: the outbox is written in the same SQLite transaction as
the Run state transition, is owner-scoped, and never carries conversation
content.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request
from tests.harness.support import FIXED_NOW, make_run_state

from harness_core.contracts.application_events import (
    FORBIDDEN_PAYLOAD_KEYS,
    RUN_RESULT_READABLE_EVENT,
    RUN_STATE_EVENT,
)
from harness_core.contracts.execution import RunResult, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.models import Disposition, FinalAnswer
from harness_core.contracts.session import CommandActor, CreateRunCommand


def _journal(path: Path):
    from harness_adapters.state.sqlite import SQLiteRunJournal

    return SQLiteRunJournal(path)


def _reserve_command(
    *,
    run_id: str = "run-1",
    session_id: str = "session-1",
    principal_id: str = "user-1",
    tenant_id: str = "tenant-1",
) -> CreateRunCommand:
    from tests.harness.support import make_context

    actor = CommandActor(
        principal_id=principal_id,
        tenant_id=tenant_id,
        session_id=session_id,
    )
    return CreateRunCommand(
        command_id=f"request-{run_id}",
        expected_state_version=0,
        actor=actor,
        request=make_run_request(session_id=session_id, client_request_id=f"request-{run_id}"),
        execution_context=make_context(
            principal_id=principal_id,
            tenant_id=tenant_id,
            run_id=run_id,
            session_id=session_id,
        ),
    )


async def _reserve(journal, **kwargs) -> None:
    run_id = kwargs.get("run_id", "run-1")
    await journal.reserve(_reserve_command(**kwargs), run_id=run_id)


def _running(version: int = 1, *, run_id: str = "run-1"):
    return JournalCommit(
        run_id=run_id,
        expected_state_version=version - 1,
        new_state=make_run_state(
            run_id=run_id,
            state_version=version,
            status=RunStatus.RUNNING,
        ),
    )


def _terminal(
    version: int = 2,
    *,
    run_id: str = "run-1",
    status: RunStatus = RunStatus.SUCCEEDED,
):
    return JournalCommit(
        run_id=run_id,
        expected_state_version=version - 1,
        new_state=make_run_state(
            run_id=run_id,
            state_version=version,
            status=status,
            terminal_error=(None if status is RunStatus.SUCCEEDED else "provider_secret_detail"),
        ),
        run_result=RunResult(
            run_id=run_id,
            status=status,
            finished_at=FIXED_NOW,
            final_output_ref=f"answer:{run_id}",
        ),
        final_answer=FinalAnswer(
            disposition=Disposition.ANSWERED,
            content="private answer body that must never reach the outbox",
        ),
    )


def test_commit_projects_run_state_event_in_same_transaction(tmp_path: Path) -> None:
    journal = _journal(tmp_path / "journal.db")

    async def scenario() -> None:
        await _reserve(journal)
        await journal.commit(_running())

        events = await journal.list_application_events(
            tenant_id="tenant-1", principal_id="user-1", after_sequence=0, limit=10
        )
        assert len(events) == 1
        event = events[0]
        assert event.event_type == RUN_STATE_EVENT
        assert event.source == "journal"
        assert event.subject_id == "run-1"
        assert event.session_id == "session-1"
        assert event.sequence > 0
        assert event.tenant_id == "tenant-1"
        assert event.principal_id == "user-1"
        payload = dict(event.payload)
        assert payload == {
            "run_id": "run-1",
            "status": "running",
            "state_version": 1,
            "last_durable_sequence": 0,
            "updated_at": FIXED_NOW,
            "session_id": "session-1",
        }
        assert not (set(payload) & FORBIDDEN_PAYLOAD_KEYS)

        await journal.commit(_terminal())
        events = await journal.list_application_events(
            tenant_id="tenant-1", principal_id="user-1", after_sequence=0, limit=10
        )
        assert [item.payload["status"] for item in events] == ["running", "succeeded"]
        # The final answer body never appears in the event payload.
        assert "private answer body" not in str([dict(item.payload) for item in events])

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_outbox_write_failure_rolls_back_run_state(tmp_path: Path) -> None:
    journal = _journal(tmp_path / "journal.db")
    journal._connection.execute(
        """CREATE TRIGGER fail_outbox_insert BEFORE INSERT ON run_state_outbox
           BEGIN SELECT RAISE(ABORT, 'injected outbox failure'); END"""
    )

    async def scenario() -> None:
        await _reserve(journal)
        with pytest.raises(sqlite3.IntegrityError, match="injected outbox failure"):
            await journal.commit(_running())

        assert await journal.load_run("run-1") is None
        events = await journal.list_application_events(
            tenant_id="tenant-1", principal_id="user-1", after_sequence=0, limit=10
        )
        assert events == ()
        assert (
            await journal.application_event_position(tenant_id="tenant-1", principal_id="user-1")
            == 0
        )

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_committed_events_survive_reopen(tmp_path: Path) -> None:
    path = tmp_path / "journal.db"
    journal = _journal(path)

    async def write() -> None:
        await _reserve(journal)
        await journal.commit(_running())

    try:
        asyncio.run(write())
    finally:
        journal.close()

    reopened = _journal(path)

    async def read() -> None:
        events = await reopened.list_application_events(
            tenant_id="tenant-1", principal_id="user-1", after_sequence=0, limit=10
        )
        assert [item.payload["status"] for item in events] == ["running"]
        assert (
            await reopened.application_event_position(tenant_id="tenant-1", principal_id="user-1")
            == events[0].sequence
        )

    try:
        asyncio.run(read())
    finally:
        reopened.close()


def test_unattributable_run_commit_is_not_published(tmp_path: Path) -> None:
    journal = _journal(tmp_path / "journal.db")

    async def scenario() -> None:
        await journal.commit(_running())

        assert await journal.load_run("run-1") is not None
        events = await journal.list_application_events(
            tenant_id="tenant-1", principal_id="user-1", after_sequence=0, limit=10
        )
        assert events == ()

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_events_and_positions_are_owner_scoped(tmp_path: Path) -> None:
    journal = _journal(tmp_path / "journal.db")

    async def scenario() -> None:
        await _reserve(journal)
        await journal.commit(_running())

        own = await journal.list_application_events(
            tenant_id="tenant-1", principal_id="user-1", after_sequence=0, limit=10
        )
        assert len(own) == 1
        foreign = await journal.list_application_events(
            tenant_id="tenant-1", principal_id="user-2", after_sequence=0, limit=10
        )
        assert foreign == ()
        assert (
            await journal.application_event_position(tenant_id="tenant-1", principal_id="user-2")
            == 0
        )
        assert (
            await journal.application_event_earliest_position(
                tenant_id="tenant-1", principal_id="user-2"
            )
            == 0
        )
        # Another tenant cannot read the event either.
        other_tenant = await journal.list_application_events(
            tenant_id="tenant-2", principal_id="user-1", after_sequence=0, limit=10
        )
        assert other_tenant == ()

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_result_readable_event_is_idempotent_and_content_free(tmp_path: Path) -> None:
    journal = _journal(tmp_path / "journal.db")

    async def scenario() -> None:
        await _reserve(journal)
        await journal.commit(_running())
        await journal.commit(_terminal())

        first = await journal.record_result_readable(
            tenant_id="tenant-1",
            principal_id="user-1",
            session_id="session-1",
            run_id="run-1",
            position=2,
            state_version=2,
            occurred_at=FIXED_NOW,
        )
        second = await journal.record_result_readable(
            tenant_id="tenant-1",
            principal_id="user-1",
            session_id="session-1",
            run_id="run-1",
            position=2,
            state_version=2,
            occurred_at=FIXED_NOW,
        )
        # The second call is a read-only existence check: the transcript repair
        # path must stay write-free once the event exists.
        assert first is not None and second is None
        assert first.event_type == RUN_RESULT_READABLE_EVENT
        assert dict(first.payload) == {
            "run_id": "run-1",
            "session_id": "session-1",
            "position": 2,
            "state_version": 2,
        }
        events = await journal.list_application_events(
            tenant_id="tenant-1", principal_id="user-1", after_sequence=0, limit=10
        )
        readable = [item for item in events if item.event_type == RUN_RESULT_READABLE_EVENT]
        assert len(readable) == 1

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_latest_runs_for_sessions_uses_newest_commit_per_session(
    tmp_path: Path,
) -> None:
    journal = _journal(tmp_path / "journal.db")

    async def scenario() -> None:
        await _reserve(journal, run_id="run-a", session_id="session-1")
        await journal.commit(_running(run_id="run-a"))
        await _reserve(journal, run_id="run-b", session_id="session-2")
        await journal.commit(_terminal(version=1, run_id="run-b"))

        latest = await journal.latest_runs_for_sessions(
            tenant_id="tenant-1",
            principal_id="user-1",
            session_ids=("session-1", "session-2", "session-missing"),
        )
        assert set(latest) == {"session-1", "session-2"}
        assert latest["session-1"].run_id == "run-a"
        assert latest["session-1"].status == "running"
        assert latest["session-2"].status == "succeeded"

        foreign = await journal.latest_runs_for_sessions(
            tenant_id="tenant-1",
            principal_id="user-2",
            session_ids=("session-1", "session-2"),
        )
        assert foreign == {}

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_repeated_status_commit_does_not_append_duplicate_event(
    tmp_path: Path,
) -> None:
    journal = _journal(tmp_path / "journal.db")

    async def scenario() -> None:
        await _reserve(journal)
        await journal.commit(_running(version=1))
        # A second commit that keeps the same status is a state update, not a
        # lifecycle observation, so it must not append another event.
        await journal.commit(
            JournalCommit(
                run_id="run-1",
                expected_state_version=1,
                new_state=make_run_state(
                    run_id="run-1",
                    state_version=2,
                    status=RunStatus.RUNNING,
                    last_durable_sequence=0,
                ),
            )
        )
        events = await journal.list_application_events(
            tenant_id="tenant-1", principal_id="user-1", after_sequence=0, limit=10
        )
        assert len(events) == 1

    try:
        asyncio.run(scenario())
    finally:
        journal.close()
