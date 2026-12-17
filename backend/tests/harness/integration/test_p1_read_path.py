"""P1 read-path regressions: polling is write-free, event cursors are incremental.

These tests guard the P1 contract:
- normal Run status / event polling performs no business write transaction;
- history length no longer adds write amplification;
- transcript repair is idempotent and never duplicates assistant messages;
- the durable event cursor is server-side and page-bounded;
- the normal journal commit no longer re-reads the whole event history.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.execution import TERMINAL_RUN_STATUSES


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


class SQLiteStatementLog:
    """Records every statement executed on a sqlite connection."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    def __call__(self, statement: str) -> None:
        self.statements.append(statement)

    def clear(self) -> None:
        self.statements.clear()

    @property
    def writes(self) -> list[str]:
        return [statement for statement in self.statements if _is_write(statement)]


def _is_write(statement: str) -> bool:
    normalized = statement.lstrip().upper()
    return normalized.startswith(
        (
            "BEGIN",
            "INSERT",
            "UPDATE",
            "DELETE",
            "REPLACE",
        )
    )


class SQLiteTestHarness:
    def __init__(self, tmp_path: Path) -> None:
        self.journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
        self.transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
        self.runtime_harness = make_runtime(model=FakeModelB(), journal=self.journal)
        self.service = SessionService(
            runtime=self.runtime_harness.runtime,
            journal=self.journal,
            transcript=self.transcript,
        )
        self.journal_log = SQLiteStatementLog()
        self.transcript_log = SQLiteStatementLog()
        self.logs = [self.journal_log, self.transcript_log]
        self.journal._connection.set_trace_callback(self.journal_log)
        # Reads run on the dedicated WAL reader connection (P2 hybrid path), so
        # the statement log has to cover both journal connections.
        self.journal._read_connection.set_trace_callback(self.journal_log)
        self.transcript._connection.set_trace_callback(self.transcript_log)
        title_jobs = getattr(self.transcript, "title_jobs", None)
        title_connection = getattr(title_jobs, "_connection", None)
        self.title_log: SQLiteStatementLog | None = None
        if isinstance(title_connection, sqlite3.Connection):
            self.title_log = SQLiteStatementLog()
            self.logs.append(self.title_log)
            title_connection.set_trace_callback(self.title_log)

    def clear(self) -> None:
        for log in self.logs:
            log.clear()

    @property
    def statements(self) -> list[str]:
        return [statement for log in self.logs for statement in log.statements]

    @property
    def writes(self) -> list[str]:
        return [statement for log in self.logs for statement in log.writes]

    def close(self) -> None:
        self.journal._connection.set_trace_callback(None)
        self.journal._read_connection.set_trace_callback(None)
        self.transcript._connection.set_trace_callback(None)
        if self.title_log is not None:
            title_jobs = getattr(self.transcript, "title_jobs", None)
            title_connection = getattr(title_jobs, "_connection", None)
            if isinstance(title_connection, sqlite3.Connection):
                title_connection.set_trace_callback(None)
        self.transcript.close()
        self.journal.close()


@pytest.fixture
def sqlite_harness(tmp_path: Path):
    harness = SQLiteTestHarness(tmp_path)
    try:
        yield harness
    finally:
        harness.close()


async def _create_session(harness: SQLiteTestHarness, identity: AuthenticatedIdentity) -> str:
    return harness.service.create_session(identity).session_id


async def _run_to_terminal(
    harness: SQLiteTestHarness,
    identity: AuthenticatedIdentity,
    *,
    session_id: str,
    client_request_id: str,
) -> str:
    request = make_run_request(
        text=f"p1 probe {client_request_id}",
        session_id=session_id,
        client_request_id=client_request_id,
    )
    outcome = await harness.service.run(identity, request)
    assert outcome.state.status in TERMINAL_RUN_STATUSES
    return outcome.state.run_id


def test_normal_poll_path_after_terminal_run_performs_no_write(
    sqlite_harness: SQLiteTestHarness,
) -> None:
    identity = _identity()

    async def scenario() -> None:
        session_id = await _create_session(sqlite_harness, identity)
        run_id = await _run_to_terminal(
            sqlite_harness,
            identity,
            session_id=session_id,
            client_request_id="poll-1",
        )
        sqlite_harness.clear()
        for _ in range(8):
            await sqlite_harness.service.list_events(
                identity, session_id, run_id, after=0, limit=200
            )
            await sqlite_harness.service.list_progress(identity, session_id, run_id)
            view = await sqlite_harness.service.get_run_view(identity, session_id, run_id)
            assert view.state is not None
        assert sqlite_harness.writes == []
        assert any(
            "SELECT" in statement.upper() and "runtime_events" in statement
            for statement in sqlite_harness.statements
        )

    asyncio.run(scenario())


def test_history_growth_does_not_add_poll_writes(sqlite_harness: SQLiteTestHarness) -> None:
    identity = _identity()

    async def scenario() -> None:
        session_id = await _create_session(sqlite_harness, identity)
        run_ids = [
            await _run_to_terminal(
                sqlite_harness,
                identity,
                session_id=session_id,
                client_request_id=f"history-{index}",
            )
            for index in range(3)
        ]
        sqlite_harness.clear()
        for _ in range(3):
            for run_id in run_ids:
                await sqlite_harness.service.list_events(identity, session_id, run_id)
                await sqlite_harness.service.get_run_view(identity, session_id, run_id)
            await sqlite_harness.service.get_transcript(identity, session_id)
        assert sqlite_harness.writes == []

    asyncio.run(scenario())


def test_repair_is_idempotent_and_keeps_one_assistant_entry(
    sqlite_harness: SQLiteTestHarness,
) -> None:
    identity = _identity()

    async def scenario() -> None:
        session_id = await _create_session(sqlite_harness, identity)
        run_id = await _run_to_terminal(
            sqlite_harness,
            identity,
            session_id=session_id,
            client_request_id="repair-1",
        )
        await sqlite_harness.service.repair_all_transcripts()
        sqlite_harness.clear()
        await sqlite_harness.service.repair_all_transcripts()
        assert sqlite_harness.writes == []
        assistant_entries = [
            entry
            for entry in sqlite_harness.transcript.snapshot(session_id)
            if entry.run_id == run_id and entry.role.value == "assistant"
        ]
        assert len(assistant_entries) == 1

    asyncio.run(scenario())


def test_event_cursor_is_page_bounded_and_incremental(sqlite_harness: SQLiteTestHarness) -> None:
    identity = _identity()

    async def scenario() -> None:
        session_id = await _create_session(sqlite_harness, identity)
        run_id = await _run_to_terminal(
            sqlite_harness,
            identity,
            session_id=session_id,
            client_request_id="cursor-1",
        )
        all_events = await sqlite_harness.journal.list_events(run_id)
        sequences = [event.sequence for event in all_events]
        assert len(sequences) >= 3

        sqlite_harness.clear()
        first_page = await sqlite_harness.journal.list_events(run_id, after_sequence=0, limit=2)
        second_page = await sqlite_harness.journal.list_events(run_id, after_sequence=2, limit=2)
        after_second = second_page[-1].sequence if second_page else 2
        assert after_second is not None
        drained = await sqlite_harness.journal.list_events(
            run_id, after_sequence=after_second, limit=2
        )
        assert [event.sequence for event in first_page] == sequences[:2]
        assert [event.sequence for event in second_page] == sequences[2:4]
        assert [event.sequence for event in drained] == sequences[4:6]
        assert any("LIMIT" in statement.upper() for statement in sqlite_harness.statements)
        assert not any(
            "ORDER BY sequence" in statement
            and "SELECT event_json FROM runtime_events" in statement
            and "sequence >" not in statement
            for statement in sqlite_harness.statements
        )

    asyncio.run(scenario())


def test_normal_commit_does_not_rescan_event_history(sqlite_harness: SQLiteTestHarness) -> None:
    identity = _identity()

    async def scenario() -> None:
        session_id = await _create_session(sqlite_harness, identity)
        await _run_to_terminal(
            sqlite_harness,
            identity,
            session_id=session_id,
            client_request_id="commit-warmup",
        )
        sqlite_harness.clear()
        await _run_to_terminal(
            sqlite_harness,
            identity,
            session_id=session_id,
            client_request_id="commit-1",
        )
        journal_statements = sqlite_harness.journal_log.statements
        full_scans = [
            statement
            for statement in journal_statements
            if "SELECT event_json FROM runtime_events" in statement
            and "ORDER BY sequence" in statement
            and "sequence >" not in statement
        ]
        assert full_scans == []
        assert any("event_id IN" in statement for statement in journal_statements)

    asyncio.run(scenario())
