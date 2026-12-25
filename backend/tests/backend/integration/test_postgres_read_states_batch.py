from __future__ import annotations

import os

import pytest

from harness_adapters.state.postgres_pool import HarnessPostgresPool
from harness_application.sessions.postgres_transcript import PostgresTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole


@pytest.mark.skipif(
    not os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"),
    reason="OTAKUNEKO_TEST_POSTGRES_DSN is not configured; real PostgreSQL is unavailable",
)
def test_postgres_batched_read_states_matches_individual_projection(
    isolated_postgres_dsn: str,
) -> None:
    pool = HarnessPostgresPool(
        isolated_postgres_dsn, min_connections=1, max_connections=4, pool_name="verify-read-states"
    )
    store = PostgresTranscript(pool)
    try:
        for session_id in ("pg-a", "pg-b", "pg-empty"):
            store.create_session(
                session_id,
                owner_ref="user-1",
                tenant_id="tenant-1",
                created_at="2026-01-01T00:00:00+00:00",
            )
        store.create_session(
            "pg-other",
            owner_ref="user-2",
            tenant_id="tenant-2",
            created_at="2026-01-01T00:00:00+00:00",
        )
        store.append_committed(
            "pg-a",
            TranscriptEntry(
                entry_id="pg-a-user", run_id="run-a", role=MessageRole.USER, content="question a"
            ),
            committed_at="2026-01-02T00:00:00+00:00",
        )
        store.append_committed(
            "pg-a",
            TranscriptEntry(
                entry_id="pg-a-assistant",
                run_id="run-a2",
                role=MessageRole.ASSISTANT,
                content="answer a",
            ),
            committed_at="2026-01-03T00:00:00+00:00",
        )
        store.append_committed(
            "pg-b",
            TranscriptEntry(
                entry_id="pg-b-assistant",
                run_id="run-b",
                role=MessageRole.ASSISTANT,
                content="answer b",
            ),
            committed_at="2026-01-03T00:00:00+00:00",
        )
        store.append_committed(
            "pg-other",
            TranscriptEntry(
                entry_id="pg-other-assistant",
                run_id="run-z",
                role=MessageRole.ASSISTANT,
                content="other owner",
            ),
            committed_at="2026-01-03T00:00:00+00:00",
        )
        store.mark_read(
            "pg-a",
            tenant_id="tenant-1",
            principal_id="user-1",
            position=1,
            updated_at="2026-01-04T00:00:00+00:00",
        )
        ids = ("pg-a", "pg-b", "pg-empty", "pg-a")
        batch = store.read_states(ids, tenant_id="tenant-1", principal_id="user-1")
        assert list(batch) == ["pg-a", "pg-b", "pg-empty"]
        for session_id, projected in batch.items():
            assert projected == store.read_state(
                session_id, tenant_id="tenant-1", principal_id="user-1"
            )
        assert batch["pg-a"].read_position == 1
        assert batch["pg-a"].max_position == 2
        assert batch["pg-a"].unread_count == 1
        assert batch["pg-a"].unread_run_id == "run-a2"
        assert batch["pg-a"].updated_at == "2026-01-04T00:00:00+00:00"
        assert batch["pg-b"].read_position == 0
        assert batch["pg-b"].unread_count == 1
        assert batch["pg-b"].unread_run_id == "run-b"
        assert batch["pg-empty"].max_position == 0
        assert batch["pg-empty"].unread_count == 0
        assert batch["pg-empty"].unread_run_id is None
        assert store.read_states((), tenant_id="tenant-1", principal_id="user-1") == {}
        with pytest.raises(KeyError):
            store.read_states(("pg-other",), tenant_id="tenant-1", principal_id="user-1")
    finally:
        pool.close()


@pytest.mark.skipif(
    not os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"),
    reason="OTAKUNEKO_TEST_POSTGRES_DSN is not configured; real PostgreSQL is unavailable",
)
def test_postgres_snapshot_page_and_run_id_lookups(
    isolated_postgres_dsn: str,
) -> None:
    pool = HarnessPostgresPool(
        isolated_postgres_dsn, min_connections=1, max_connections=4, pool_name="verify-page"
    )
    store = PostgresTranscript(pool)
    try:
        store.create_session(
            "pg-paged",
            owner_ref="user-1",
            tenant_id="tenant-1",
            created_at="2026-01-01T00:00:00+00:00",
        )
        for idx in range(5):
            run_id = f"pg-run-{idx}"
            store.append_committed(
                "pg-paged",
                TranscriptEntry(
                    entry_id=f"{run_id}:user",
                    run_id=run_id,
                    role=MessageRole.USER,
                    content=f"q{idx}",
                ),
                committed_at=f"2026-01-02T00:{idx:02d}:00+00:00",
            )
            store.append_committed(
                "pg-paged",
                TranscriptEntry(
                    entry_id=f"{run_id}:assistant",
                    run_id=run_id,
                    role=MessageRole.ASSISTANT,
                    content=f"a{idx}",
                ),
                committed_at=f"2026-01-02T00:{idx:02d}:01+00:00",
            )
        page1, more1 = store.snapshot_page("pg-paged", offset=0, limit=4)
        page2, more2 = store.snapshot_page("pg-paged", offset=4, limit=4)
        page3, more3 = store.snapshot_page("pg-paged", offset=8, limit=4)
        assert (len(page1), more1) == (4, True)
        assert (len(page2), more2) == (4, True)
        assert (len(page3), more3) == (2, False)
        full = store.snapshot("pg-paged")
        assert (*page1, *page2, *page3) == full
        assert store.user_run_ids("pg-paged", ("pg-run-0", "pg-run-4", "missing")) == frozenset(
            {"pg-run-0", "pg-run-4"}
        )
        assert store.assistant_run_ids("pg-paged") == frozenset(f"pg-run-{idx}" for idx in range(5))
        with pytest.raises(KeyError):
            store.snapshot_page("pg-missing", offset=0, limit=4)
    finally:
        pool.close()
