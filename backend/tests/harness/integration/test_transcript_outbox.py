import asyncio
import sqlite3
from dataclasses import asdict, replace

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime

from harness_adapters.fakes.models import FakeModelA
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.context import MessageRole


def test_committed_user_message_writes_metadata_only_outbox_event_atomically(tmp_path) -> None:
    transcript = SQLiteTranscript(tmp_path / "transcript.db")
    transcript.create_session("session-1", owner_ref="subject-1", tenant_id="tenant-1")
    entry = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="I prefer science fiction.",
    )

    event = transcript.append_committed(
        "session-1", entry, committed_at="2026-11-16T08:00:00+00:00"
    )

    assert transcript.snapshot("session-1") == (replace(entry, position=1),)
    assert transcript.list_outbox_events(after_sequence=0, limit=10) == (event,)
    assert event.event_type == "conversation.message_committed"
    assert event.session_id == "session-1"
    assert event.tenant_id == "tenant-1"
    assert event.subject_ref == "subject-1"
    assert event.source_id == entry.entry_id
    assert event.source_kind == "conversation.user_message"
    assert event.source_version
    assert event.committed_at == "2026-11-16T08:00:00+00:00"
    assert "content" not in asdict(event)
    transcript.close()


def test_committed_message_replay_is_idempotent_and_conflicting_replay_is_rejected(
    tmp_path,
) -> None:
    transcript = SQLiteTranscript(tmp_path / "transcript.db")
    transcript.create_session("session-1", owner_ref="subject-1", tenant_id="tenant-1")
    entry = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="I prefer science fiction.",
    )

    first = transcript.append_committed(
        "session-1", entry, committed_at="2026-11-16T08:00:00+00:00"
    )
    replay = transcript.append_committed(
        "session-1", entry, committed_at="2026-11-16T08:01:00+00:00"
    )

    assert replay == first
    assert len(transcript.list_outbox_events(after_sequence=0, limit=10)) == 1
    with pytest.raises(ValueError, match="transcript entry"):
        transcript.append_committed(
            "session-1",
            TranscriptEntry(
                entry_id=entry.entry_id,
                run_id=entry.run_id,
                role=entry.role,
                content="A different message.",
            ),
            committed_at="2026-11-16T08:02:00+00:00",
        )
    assert transcript.snapshot("session-1") == (replace(entry, position=1),)
    assert len(transcript.list_outbox_events(after_sequence=0, limit=10)) == 1
    transcript.close()


def test_failed_outbox_insert_rolls_back_transcript_entry(tmp_path) -> None:
    transcript = SQLiteTranscript(tmp_path / "transcript.db")
    transcript.create_session("session-1", owner_ref="subject-1", tenant_id="tenant-1")
    transcript._connection.execute(
        """CREATE TRIGGER reject_outbox_insert BEFORE INSERT ON transcript_outbox
           BEGIN SELECT RAISE(ABORT, 'injected outbox failure'); END"""
    )
    entry = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="This entry must roll back.",
    )

    with pytest.raises(sqlite3.IntegrityError, match="injected outbox failure"):
        transcript.append_committed("session-1", entry, committed_at="2026-11-16T08:00:00+00:00")

    assert transcript.snapshot("session-1") == ()
    assert transcript.list_outbox_events(after_sequence=0, limit=10) == ()
    transcript.close()


def test_transcript_schema_v2_migrates_without_losing_existing_entries(tmp_path) -> None:
    path = tmp_path / "transcript.db"
    transcript = SQLiteTranscript(path)
    transcript.create_session("session-1", owner_ref="subject-1", tenant_id="tenant-1")
    entry = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="Existing transcript entry.",
    )
    transcript.append("session-1", entry)
    transcript.close()

    connection = sqlite3.connect(path)
    connection.execute("DROP TABLE transcript_outbox")
    connection.execute("PRAGMA user_version = 2")
    connection.commit()
    connection.close()

    upgraded = SQLiteTranscript(path)
    assert upgraded.snapshot("session-1") == (replace(entry, position=1),)
    assert upgraded.list_outbox_events(after_sequence=0, limit=10) == ()
    upgraded.close()


def test_deleted_session_retains_source_invalidation_until_consumer_catches_up(tmp_path) -> None:
    path = tmp_path / "transcript-delete.db"
    transcript = SQLiteTranscript(path)
    transcript.create_session("session-1", owner_ref="subject-1", tenant_id="tenant-1")
    entry = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="Delete after commit.",
    )
    transcript.append_committed("session-1", entry, committed_at="2026-11-16T08:00:00+00:00")

    transcript.delete_session("session-1")

    events = transcript.list_outbox_events(after_sequence=0, limit=10)
    assert [event.event_type for event in events] == ["source.invalidated"]
    assert events[0].source_id == entry.entry_id
    assert transcript.owner("session-1") is None
    transcript.close()

    reopened = SQLiteTranscript(path)
    replayed = reopened.list_outbox_events(after_sequence=0, limit=10)
    assert replayed == events
    foreign_keys = reopened._connection.execute(
        "PRAGMA foreign_key_list(transcript_outbox)"
    ).fetchall()
    assert foreign_keys == []
    reopened.close()


def test_session_service_emits_final_answer_event_after_durable_answer_commit() -> None:
    identity = AuthenticatedIdentity(
        principal_id="subject-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset(),
        capability_allowlist=frozenset(),
        policy_version="policy-1",
    )
    runtime = make_runtime(model=FakeModelA())
    transcript = InMemoryTranscript()
    service = SessionService(
        runtime=runtime.runtime, journal=runtime.journal, transcript=transcript
    )
    session = service.create_session(identity)

    async def run_and_read_answer():
        result = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="request-1",
                text="hello",
            ),
        )
        answer = await runtime.journal.load_final_answer(result.state.run_id)
        return result, answer

    outcome, durable_answer = asyncio.run(run_and_read_answer())

    events = transcript.list_outbox_events(after_sequence=0, limit=10)
    assert outcome.final_answer is not None
    assert durable_answer == outcome.final_answer
    assert [event.source_kind for event in events] == [
        "conversation.user_message",
        "conversation.assistant_message",
    ]
    assert [event.source_id for event in events] == [
        f"{outcome.state.run_id}:user",
        f"{outcome.state.run_id}:assistant",
    ]
    assert all("content" not in asdict(event) for event in events)
