from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.backend.personal_p5_support import FakeSubmitter, learning

from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole
from otakuneko_backend.personal_learning_runtime import PersonalIncrementalCoordinator
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import (
    PersonalEventProgress,
    PersonalHistoryCursor,
    TrustedPersonalContext,
)
from otakuneko_personal.coordinator import AnalysisTaskCoordinator
from otakuneko_personal.errors import OutOfOrderSourceEvent, SourceEventConflict
from otakuneko_personal.ingestion import HISTORY_SCOPE, EvidenceIngestionService
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_personal_infrastructure.source_clients import (
    TranscriptHistoryClient,
    TranscriptOutboxClient,
    TranscriptSourceClient,
)

_FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"
SESSION_SCOPE = "personal.source.session.read"
_SESSION_ID = "session-history"


def _context(*, history: bool = True) -> TrustedPersonalContext:
    values: dict[str, Any] = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))["context"]
    scopes = frozenset(values["scopes"]) | {
        "personal.learning.read",
        "personal.learning.write",
        "personal.task.read",
        "personal.learning.incremental",
        SESSION_SCOPE,
    }
    if history:
        scopes = scopes | {HISTORY_SCOPE}
    return TrustedPersonalContext(**{**values, "scopes": scopes})


class _NoopTerminalOutcomeBridge:
    async def reconcile_terminal(self, context, task_id):  # type: ignore[no-untyped-def]
        return None


class _Harness:
    def __init__(self, tmp_path: Path, *, history: bool = True) -> None:
        self.context = _context(history=history)
        database = SqliteDatabase(tmp_path / "personal-history.sqlite3")
        self.repository = PersonalRepository(database)
        self.repository.migrate()
        self.learning, self.settings, self.planner, _ = learning(database)
        self.transcript = SQLiteTranscript(tmp_path / "history-transcript.sqlite3")
        self.transcript.create_session(
            _SESSION_ID,
            owner_ref=self.context.subject_ref,
            tenant_id=self.context.tenant_id,
        )
        self.ingestion = EvidenceIngestionService(
            self.repository,
            TranscriptSourceClient(self.transcript, access_scope=SESSION_SCOPE),
        )
        self.outbox = TranscriptOutboxClient(self.transcript)
        self.submitter = FakeSubmitter()
        self.coordinator = PersonalIncrementalCoordinator(
            learning=self.learning,
            ingestion=self.ingestion,
            outbox=self.outbox,
            task_coordinator=AnalysisTaskCoordinator(self.learning, self.submitter),
            task_planner=self.planner,
            outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
            history=TranscriptHistoryClient(self.transcript) if history else None,
        )

    def append(self, suffix: str, content: str, *, committed_at: str) -> None:
        run_id = f"history-run-{suffix}"
        self.transcript.append_committed(
            _SESSION_ID,
            TranscriptEntry(
                entry_id=f"{run_id}:user",
                run_id=run_id,
                role=MessageRole.USER,
                content=content,
            ),
            committed_at=committed_at,
        )

    def enable_learning(self) -> int:
        settings = self.settings.get_or_initialize(self.context)
        return self.settings.update(
            self.context,
            expected_version=settings.version,
            changes={"incremental_enabled": True, "historical_lookback_enabled": True},
            operation_key="enable-history-learning",
        ).version

    def initialize_history_cursor(self, anchor: int, settings_version: int) -> None:
        self.repository.initialize_history_cursor(
            PersonalHistoryCursor(
                tenant_id=self.context.tenant_id,
                subject_ref=self.context.subject_ref,
                owner_service="session",
                anchor_outbox_sequence=anchor,
                anchor_settings_version=settings_version,
                last_outbox_sequence=0,
                last_subject_sequence=0,
                last_event_id=None,
                updated_at="2026-11-26T09:02:00Z",
                audit_ref=self.context.audit_ref,
            )
        )

    def progress_for(self, event_id: str) -> PersonalEventProgress | None:
        return self.repository.get_source_event_progress(
            self.context.tenant_id, self.context.subject_ref, "session", event_id
        )

    def history_cursor(self) -> PersonalHistoryCursor:
        cursor = self.repository.get_history_cursor(
            self.context.tenant_id, self.context.subject_ref, "session"
        )
        assert cursor is not None
        return cursor

    def close(self) -> None:
        self.transcript.close()


def test_history_backfill_restores_pre_consent_evidence_without_moving_realtime_cursor(
    tmp_path: Path,
) -> None:
    harness = _Harness(tmp_path)
    settings_version = harness.enable_learning()
    harness.append("one", "I prefer concise answers.", committed_at="2026-11-26T09:00:00Z")
    harness.append("two", "I like examples.", committed_at="2026-11-26T09:01:00Z")
    harness.ingestion.recover(harness.context, harness.outbox)
    realtime = harness.repository.get_source_event_cursor(
        harness.context.tenant_id, harness.context.subject_ref, "session"
    )
    assert realtime is not None
    assert realtime.last_outbox_sequence == 2
    harness.initialize_history_cursor(realtime.last_outbox_sequence, settings_version)

    asyncio.run(harness.coordinator.process_subject(harness.context))

    events = harness.outbox.list_after(harness.context, after_sequence=0, limit=10)
    assert len(events) == 2
    progress = [harness.progress_for(event.event_id) for event in events]
    assert [item.evidence_status for item in progress if item is not None] == [
        "registered",
        "registered",
    ]
    assert all(item is not None and item.evidence_id for item in progress)
    assert harness.history_cursor().last_outbox_sequence == realtime.last_outbox_sequence
    unchanged = harness.repository.get_source_event_cursor(
        harness.context.tenant_id, harness.context.subject_ref, "session"
    )
    assert unchanged is not None
    assert unchanged.last_outbox_sequence == realtime.last_outbox_sequence

    tasks, _ = harness.planner.list_tasks(harness.context, limit=10)
    assert len(tasks) == 1
    assert len(harness.submitter.submissions) == 1
    pending_evidence = harness.learning.list_pending_analysis_evidence(
        harness.context.tenant_id, harness.context.subject_ref, limit=10
    )
    assert len(pending_evidence) == 2

    # A repeat pass reuses the same frozen evidence and never duplicates the task.
    asyncio.run(harness.coordinator.process_subject(harness.context))
    tasks_after_repeat, _ = harness.planner.list_tasks(harness.context, limit=10)
    assert len(tasks_after_repeat) == 1
    assert len(harness.submitter.submissions) == 1

    # Real-time ingestion continues from its own cursor after the backfill.
    harness.append("three", "A new message after consent.", committed_at="2026-11-26T09:03:00Z")
    asyncio.run(harness.coordinator.process_subject(harness.context))
    advanced = harness.repository.get_source_event_cursor(
        harness.context.tenant_id, harness.context.subject_ref, "session"
    )
    assert advanced is not None
    assert advanced.last_outbox_sequence == 3
    harness.close()


def test_history_backfill_is_bounded_by_its_anchor(tmp_path: Path) -> None:
    harness = _Harness(tmp_path, history=True)
    settings_version = harness.enable_learning()
    for index in range(3):
        harness.append(
            f"bounded-{index}",
            f"Message {index}.",
            committed_at=f"2026-11-26T09:0{index}:00Z",
        )
    harness.initialize_history_cursor(1, settings_version)
    history = TranscriptHistoryClient(harness.transcript)

    results = harness.ingestion.backfill(harness.context, history, limit=10)

    events = harness.outbox.list_after(harness.context, after_sequence=0, limit=10)
    assert len(results) == 1
    assert harness.progress_for(events[0].event_id) is not None
    assert harness.progress_for(events[1].event_id) is None
    assert harness.progress_for(events[2].event_id) is None
    assert harness.history_cursor().last_outbox_sequence == 1

    # At the anchor the backfill is exhausted and performs no further reads.
    assert harness.ingestion.backfill(harness.context, history, limit=10) == ()
    harness.close()


def test_history_backfill_requires_history_scope(tmp_path: Path) -> None:
    harness = _Harness(tmp_path, history=False)
    settings_version = harness.enable_learning()
    harness.append(
        "scoped", "A message that must stay outside history.", committed_at="2026-11-26T09:00:00Z"
    )
    harness.initialize_history_cursor(1, settings_version)

    results = harness.ingestion.backfill(
        harness.context, TranscriptHistoryClient(harness.transcript), limit=10
    )

    events = harness.outbox.list_after(harness.context, after_sequence=0, limit=10)
    assert results == ()
    assert harness.progress_for(events[0].event_id) is None
    assert harness.history_cursor().last_outbox_sequence == 0
    harness.close()


def _progress(harness: _Harness, *, outbox_sequence: int) -> PersonalEventProgress:
    return PersonalEventProgress(
        schema_version="1.0",
        tenant_id=harness.context.tenant_id,
        subject_ref=harness.context.subject_ref,
        owner_service="session",
        event_id=f"history-progress-{outbox_sequence}",
        source_kind="conversation.user_message",
        source_id=f"source-{outbox_sequence}",
        source_version="1",
        outbox_sequence=outbox_sequence,
        subject_sequence=outbox_sequence,
        evidence_status="learning_disabled",
        evidence_id=None,
        analysis_status="not_applicable",
        consumed_at="2026-11-26T09:05:00Z",
        audit_ref=harness.context.audit_ref,
    )


def test_history_cursor_bounds_and_replay_are_enforced(tmp_path: Path) -> None:
    harness = _Harness(tmp_path)
    settings_version = harness.enable_learning()
    harness.initialize_history_cursor(2, settings_version)
    progress = _progress(harness, outbox_sequence=1)

    with pytest.raises(SourceEventConflict):
        harness.repository.commit_history_event_progress(progress, anchor_outbox_sequence=3)
    with pytest.raises(OutOfOrderSourceEvent):
        harness.repository.commit_history_event_progress(
            replace(progress, outbox_sequence=3, subject_sequence=3),
            anchor_outbox_sequence=2,
        )

    assert (
        harness.repository.commit_history_event_progress(progress, anchor_outbox_sequence=2) is None
    )
    assert harness.history_cursor().last_outbox_sequence == 1
    # Replaying the same event is idempotent and never rewrites the stored progress.
    assert (
        harness.repository.commit_history_event_progress(progress, anchor_outbox_sequence=2) is None
    )
    stored = harness.progress_for(progress.event_id)
    assert stored is not None
    assert stored.evidence_status == "learning_disabled"
    assert harness.history_cursor().last_outbox_sequence == 1
    harness.close()
