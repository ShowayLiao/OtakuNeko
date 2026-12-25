from pathlib import Path

import pytest

from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole


def _entry(entry_id: str, run_id: str, role: MessageRole, content: str) -> TranscriptEntry:
    return TranscriptEntry(entry_id=entry_id, run_id=run_id, role=role, content=content)


def test_sqlite_batched_read_states_matches_individual_projection(tmp_path: Path) -> None:
    store = SQLiteTranscript(tmp_path / "transcript.sqlite3")
    try:
        for session_id in ("session-a", "session-b", "session-empty"):
            store.create_session(
                session_id,
                owner_ref="user-1",
                tenant_id="tenant-1",
                created_at="2026-01-01T00:00:00+00:00",
            )
        store.create_session(
            "session-other",
            owner_ref="user-2",
            tenant_id="tenant-2",
            created_at="2026-01-01T00:00:00+00:00",
        )
        store.append_committed(
            "session-a",
            _entry("a-user", "run-a", MessageRole.USER, "question a"),
            committed_at="2026-01-02T00:00:00+00:00",
        )
        store.append_committed(
            "session-a",
            _entry("a-assistant", "run-b", MessageRole.ASSISTANT, "answer a"),
            committed_at="2026-01-03T00:00:00+00:00",
        )
        store.append_committed(
            "session-b",
            _entry("b-assistant", "run-c", MessageRole.ASSISTANT, "answer b"),
            committed_at="2026-01-03T00:00:00+00:00",
        )
        store.append_committed(
            "session-other",
            _entry("other-assistant", "run-z", MessageRole.ASSISTANT, "other owner"),
            committed_at="2026-01-03T00:00:00+00:00",
        )
        store.mark_read(
            "session-a",
            tenant_id="tenant-1",
            principal_id="user-1",
            position=1,
            updated_at="2026-01-04T00:00:00+00:00",
        )

        ids = ("session-a", "session-b", "session-empty", "session-a")
        batch = store.read_states(ids, tenant_id="tenant-1", principal_id="user-1")
        assert list(batch) == ["session-a", "session-b", "session-empty"]
        for session_id, projected in batch.items():
            assert projected == store.read_state(
                session_id, tenant_id="tenant-1", principal_id="user-1"
            )
        assert batch["session-a"].read_position == 1
        assert batch["session-a"].max_position == 2
        assert batch["session-a"].unread_count == 1
        assert batch["session-a"].unread_run_id == "run-b"
        assert batch["session-b"].read_position == 0
        assert batch["session-b"].unread_run_id == "run-c"
        assert batch["session-empty"].max_position == 0
        assert batch["session-empty"].unread_count == 0
        assert batch["session-empty"].unread_run_id is None
        assert store.read_states((), tenant_id="tenant-1", principal_id="user-1") == {}

        other = store.read_states(("session-other",), tenant_id="tenant-2", principal_id="user-2")
        assert other["session-other"].unread_run_id == "run-z"
        with pytest.raises(KeyError):
            store.read_states(("session-other",), tenant_id="tenant-1", principal_id="user-1")
    finally:
        store.close()


def test_sqlite_batched_read_states_reduces_twenty_session_projection_queries(
    tmp_path: Path,
) -> None:
    store = SQLiteTranscript(tmp_path / "query-count.sqlite3")
    try:
        ids = tuple(f"batch-session-{index:02d}" for index in range(1, 21))
        for session_id in ids:
            store.create_session(
                session_id,
                owner_ref="user-1",
                tenant_id="tenant-1",
                created_at="2026-01-01T00:00:00+00:00",
            )
            store.append_committed(
                session_id,
                _entry(
                    f"{session_id}-assistant", f"run-{session_id}", MessageRole.ASSISTANT, "answer"
                ),
                committed_at="2026-01-02T00:00:00+00:00",
            )

        trace: list[str] = []
        store._connection.set_trace_callback(trace.append)
        batch = store.read_states(ids, tenant_id="tenant-1", principal_id="user-1")
        batch_statements = len(trace)
        trace.clear()
        individual = {
            session_id: store.read_state(session_id, tenant_id="tenant-1", principal_id="user-1")
            for session_id in ids
        }
        per_session_statements = len(trace)
        store._connection.set_trace_callback(None)

        assert batch == individual
        assert len(batch) == 20
        assert batch_statements == 4
        assert per_session_statements == 80
        reduction = 1 - batch_statements / per_session_statements
        assert reduction >= 0.90
    finally:
        store.close()
