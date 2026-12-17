from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tests.backend.personal_p5_support import FakeSubmitter, learning

from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole
from otakuneko_backend.personal_learning_runtime import PersonalIncrementalCoordinator
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import (
    EvidenceVersionRef,
    SourceVersionRef,
    TrustedPersonalContext,
)
from otakuneko_personal.coordinator import AnalysisTaskCoordinator
from otakuneko_personal.ingestion import EvidenceIngestionService
from otakuneko_personal.tasks import MAX_TASK_ATTEMPTS, AnalysisTaskRequest
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_personal_infrastructure.source_clients import (
    TranscriptHistoryClient,
    TranscriptOutboxClient,
    TranscriptSourceClient,
)

_FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"
SESSION_SCOPE = "personal.source.session.read"


def _context() -> TrustedPersonalContext:
    values: dict[str, Any] = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))["context"]
    return TrustedPersonalContext(
        **{
            **values,
            "scopes": frozenset(values["scopes"])
            | {
                "personal.learning.read",
                "personal.learning.write",
                "personal.task.read",
                "personal.learning.incremental",
                SESSION_SCOPE,
            },
        }
    )


class _NoopTerminalOutcomeBridge:
    async def reconcile_terminal(self, context, task_id):  # type: ignore[no-untyped-def]
        return None


def test_incremental_worker_recovers_pending_evidence_after_restart(tmp_path: Path) -> None:
    context = _context()
    database = SqliteDatabase(tmp_path / "personal-incremental.sqlite3")
    personal_repository = PersonalRepository(database)
    personal_repository.migrate()
    learning_repository, settings_service, planner, outcomes = learning(database)
    settings = settings_service.get_or_initialize(context)
    settings_service.update(
        context,
        expected_version=settings.version,
        changes={"incremental_enabled": True},
        operation_key="enable-incremental-worker",
    )
    transcript = SQLiteTranscript(tmp_path / "incremental-transcript.sqlite3")
    transcript.create_session(
        "session-incremental", owner_ref=context.subject_ref, tenant_id=context.tenant_id
    )
    ingestion = EvidenceIngestionService(
        personal_repository,
        TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE),
    )
    outbox = TranscriptOutboxClient(transcript)
    submitter = FakeSubmitter()
    task_coordinator = AnalysisTaskCoordinator(learning_repository, submitter)
    coordinator = PersonalIncrementalCoordinator(
        learning=learning_repository,
        ingestion=ingestion,
        outbox=outbox,
        task_coordinator=task_coordinator,
        task_planner=planner,
        outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
    )

    # The first cursor checkpoint intentionally excludes pre-consent history.
    ingestion.recover(context, outbox)
    transcript.append_committed(
        "session-incremental",
        TranscriptEntry(
            entry_id="incremental-run:user",
            run_id="incremental-run",
            role=MessageRole.USER,
            content="I prefer concise answers.",
        ),
        committed_at="2026-11-26T12:00:00Z",
    )

    asyncio.run(coordinator.process_subject(context))
    tasks, _ = planner.list_tasks(context, limit=10)
    assert len(tasks) == 1
    assert tasks[0].status == "waiting_run"
    assert len(tasks[0].exact_evidence_refs) == 1
    assert len(submitter.submissions) == 1

    # A new coordinator instance sees the same persisted task and stable query key.
    restarted = PersonalIncrementalCoordinator(
        learning=learning_repository,
        ingestion=ingestion,
        outbox=outbox,
        task_coordinator=AnalysisTaskCoordinator(learning_repository, submitter),
        task_planner=planner,
        outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
    )
    asyncio.run(restarted.process_subject(context))
    tasks_after_restart, _ = planner.list_tasks(context, limit=10)
    assert len(tasks_after_restart) == 1
    assert len(submitter.submissions) == 1

    transcript.close()


def test_dreaming_creates_one_due_bounded_schedule_task(tmp_path: Path) -> None:
    context = _context()
    context = replace(context, scopes=context.scopes | {"personal.learning.dreaming"})
    database = SqliteDatabase(tmp_path / "personal-dreaming.sqlite3")
    personal_repository = PersonalRepository(database)
    personal_repository.migrate()
    learning_repository, settings_service, planner, _ = learning(database)
    settings = settings_service.get_or_initialize(context)
    settings_service.update(
        context,
        expected_version=settings.version,
        changes={"incremental_enabled": True, "dreaming_enabled": True},
        operation_key="enable-dreaming-worker",
        informed=True,
    )
    transcript = SQLiteTranscript(tmp_path / "dreaming-transcript.sqlite3")
    transcript.create_session(
        "session-dreaming", owner_ref=context.subject_ref, tenant_id=context.tenant_id
    )
    ingestion = EvidenceIngestionService(
        personal_repository,
        TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE),
    )
    outbox = TranscriptOutboxClient(transcript)
    ingestion.recover(context, outbox)
    transcript.append_committed(
        "session-dreaming",
        TranscriptEntry(
            entry_id="dreaming-run:user",
            run_id="dreaming-run",
            role=MessageRole.USER,
            content="I prefer concise answers.",
        ),
        committed_at="2026-11-26T12:00:00Z",
    )
    transcript.append_committed(
        "session-dreaming",
        TranscriptEntry(
            entry_id="dreaming-run-2:user",
            run_id="dreaming-run-2",
            role=MessageRole.USER,
            content="I prefer examples with explanations.",
        ),
        committed_at="2026-11-26T12:01:00Z",
    )
    submitter = FakeSubmitter()
    coordinator = PersonalIncrementalCoordinator(
        learning=learning_repository,
        ingestion=ingestion,
        outbox=outbox,
        task_coordinator=AnalysisTaskCoordinator(learning_repository, submitter),
        task_planner=planner,
        outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
        clock=lambda: datetime(2026, 11, 26, 3, 0, tzinfo=UTC),
    )

    asyncio.run(coordinator.process_subject(context))
    tasks, _ = planner.list_tasks(context, limit=10)

    incremental_task = next(
        task for task in tasks if task.workflow_profile_ref == "personal.analysis"
    )
    dreaming_task = next(task for task in tasks if task.workflow_profile_ref == "personal.dreaming")
    assert len(tasks) == 2
    assert incremental_task.trigger_source == "event"
    assert dreaming_task.task_kind == "dreaming_consolidation"
    assert dreaming_task.trigger_source == "schedule"
    assert len(dreaming_task.exact_evidence_refs) <= 20
    assert {ref.evidence_id for ref in incremental_task.exact_evidence_refs}.isdisjoint(
        {ref.evidence_id for ref in dreaming_task.exact_evidence_refs}
    )
    assert all(task.status == "waiting_run" for task in tasks)
    assert len(submitter.submissions) == 2
    asyncio.run(coordinator.process_subject(context))
    tasks_after_repeat, _ = planner.list_tasks(context, limit=10)
    assert len(tasks_after_repeat) == 2
    assert len(submitter.submissions) == 2
    transcript.close()


def test_dreaming_skips_before_due_time_and_without_pending_evidence(tmp_path: Path) -> None:
    context = _context()
    context = replace(
        context,
        scopes=(context.scopes - {"personal.learning.incremental"})
        | {"personal.learning.dreaming"},
    )
    database = SqliteDatabase(tmp_path / "personal-dreaming-skip.sqlite3")
    personal_repository = PersonalRepository(database)
    personal_repository.migrate()
    learning_repository, settings_service, planner, _ = learning(database)
    settings = settings_service.get_or_initialize(context)
    settings_service.update(
        context,
        expected_version=settings.version,
        changes={"dreaming_enabled": True},
        operation_key="enable-dreaming-skip-worker",
        informed=True,
    )
    transcript = SQLiteTranscript(tmp_path / "dreaming-skip-transcript.sqlite3")
    transcript.create_session(
        "session-dreaming-skip", owner_ref=context.subject_ref, tenant_id=context.tenant_id
    )
    ingestion = EvidenceIngestionService(
        personal_repository,
        TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE),
    )
    outbox = TranscriptOutboxClient(transcript)
    submitter = FakeSubmitter()
    current_time = [datetime(2026, 11, 26, 2, 59, tzinfo=UTC)]
    coordinator = PersonalIncrementalCoordinator(
        learning=learning_repository,
        ingestion=ingestion,
        outbox=outbox,
        task_coordinator=AnalysisTaskCoordinator(learning_repository, submitter),
        task_planner=planner,
        outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
        clock=lambda: current_time[0],
    )

    asyncio.run(coordinator.process_subject(context))
    current_time[0] = datetime(2026, 11, 26, 3, 0, tzinfo=UTC)
    asyncio.run(coordinator.process_subject(context))

    tasks, _ = planner.list_tasks(context, limit=10)
    assert tasks == ()
    assert submitter.submissions == []
    transcript.close()


def test_deleted_session_invalidation_unblocks_realtime_ingestion(tmp_path: Path) -> None:
    context = _context()
    database = SqliteDatabase(tmp_path / "personal-invalidation.sqlite3")
    personal_repository = PersonalRepository(database)
    personal_repository.migrate()
    learning_repository, settings_service, planner, _ = learning(database)
    settings = settings_service.get_or_initialize(context)
    settings_service.update(
        context,
        expected_version=settings.version,
        changes={"incremental_enabled": True},
        operation_key="enable-invalidation-worker",
    )
    transcript = SQLiteTranscript(tmp_path / "invalidation-transcript.sqlite3")
    transcript.create_session(
        "session-invalidation", owner_ref=context.subject_ref, tenant_id=context.tenant_id
    )
    ingestion = EvidenceIngestionService(
        personal_repository,
        TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE),
    )
    outbox = TranscriptOutboxClient(transcript)
    # Checkpoint the empty stream so the deletion arrives as a real-time event.
    ingestion.recover(context, outbox)
    transcript.append_committed(
        "session-invalidation",
        TranscriptEntry(
            entry_id="invalidation-run:user",
            run_id="invalidation-run",
            role=MessageRole.USER,
            content="Delete this conversation.",
        ),
        committed_at="2026-11-26T12:00:00Z",
    )
    transcript.delete_session("session-invalidation")
    coordinator = PersonalIncrementalCoordinator(
        learning=learning_repository,
        ingestion=ingestion,
        outbox=outbox,
        task_coordinator=AnalysisTaskCoordinator(learning_repository, FakeSubmitter()),
        task_planner=planner,
        outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
    )

    asyncio.run(coordinator.process_subject(context))

    cursor = personal_repository.get_source_event_cursor(
        context.tenant_id, context.subject_ref, "session"
    )
    assert cursor is not None
    position = outbox.position(context)
    assert cursor.last_outbox_sequence == position.outbox_sequence
    invalidations = [
        event
        for event in outbox.list_after(context, after_sequence=1, limit=10)
        if event.event_type == "source.invalidated"
    ]
    assert len(invalidations) == 1
    progress = personal_repository.get_source_event_progress(
        context.tenant_id,
        context.subject_ref,
        "session",
        invalidations[0].event_id,
    )
    assert progress is not None
    assert progress.evidence_status == "invalidated"
    transcript.close()


def test_history_backfill_recovers_missing_cursor_and_collects_pre_consent_messages(
    tmp_path: Path,
) -> None:
    context = _context()
    context = replace(context, scopes=context.scopes | {"personal.learning.history"})
    database = SqliteDatabase(tmp_path / "personal-history.sqlite3")
    personal_repository = PersonalRepository(database)
    personal_repository.migrate()
    learning_repository, settings_service, planner, _ = learning(database)
    settings = settings_service.get_or_initialize(context)
    settings_service.update(
        context,
        expected_version=settings.version,
        changes={"incremental_enabled": True, "historical_lookback_enabled": True},
        operation_key="enable-history-worker",
        informed=True,
    )
    transcript = SQLiteTranscript(tmp_path / "history-transcript.sqlite3")
    transcript.create_session(
        "session-history", owner_ref=context.subject_ref, tenant_id=context.tenant_id
    )
    ingestion = EvidenceIngestionService(
        personal_repository,
        TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE),
    )
    outbox = TranscriptOutboxClient(transcript)
    # The message predates the real-time checkpoint, so only history can collect it.
    transcript.append_committed(
        "session-history",
        TranscriptEntry(
            entry_id="history-run:user",
            run_id="history-run",
            role=MessageRole.USER,
            content="I like healing anime.",
        ),
        committed_at="2026-11-26T12:00:00Z",
    )
    ingestion.recover(context, outbox)
    coordinator = PersonalIncrementalCoordinator(
        learning=learning_repository,
        ingestion=ingestion,
        outbox=outbox,
        task_coordinator=AnalysisTaskCoordinator(learning_repository, FakeSubmitter()),
        task_planner=planner,
        outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
        history=TranscriptHistoryClient(transcript),
    )

    asyncio.run(coordinator.process_subject(context))

    history_cursor = personal_repository.get_history_cursor(
        context.tenant_id, context.subject_ref, "session"
    )
    assert history_cursor is not None
    assert history_cursor.anchor_outbox_sequence == 1
    assert history_cursor.last_outbox_sequence == 1
    tasks, _ = planner.list_tasks(context, limit=10)
    assert len(tasks) == 1
    assert tasks[0].trigger_source == "event"
    assert len(tasks[0].exact_evidence_refs) == 1
    transcript.close()


def test_queued_task_with_invalidated_evidence_is_skipped_on_scan(tmp_path: Path) -> None:
    context = _context()
    database = SqliteDatabase(tmp_path / "personal-stale-queued.sqlite3")
    personal_repository = PersonalRepository(database)
    personal_repository.migrate()
    learning_repository, settings_service, planner, _ = learning(database)
    settings = settings_service.get_or_initialize(context)
    settings_service.update(
        context,
        expected_version=settings.version,
        changes={"incremental_enabled": True},
        operation_key="enable-stale-queued-worker",
    )
    transcript = SQLiteTranscript(tmp_path / "stale-queued-transcript.sqlite3")
    transcript.create_session(
        "session-stale-queued", owner_ref=context.subject_ref, tenant_id=context.tenant_id
    )
    ingestion = EvidenceIngestionService(
        personal_repository,
        TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE),
    )
    outbox = TranscriptOutboxClient(transcript)
    ingestion.recover(context, outbox)
    transcript.append_committed(
        "session-stale-queued",
        TranscriptEntry(
            entry_id="stale-queued-run:user",
            run_id="stale-queued-run",
            role=MessageRole.USER,
            content="This conversation is deleted before analysis.",
        ),
        committed_at="2026-11-26T12:00:00Z",
    )
    ingestion.recover(context, outbox)

    pending = learning_repository.list_pending_analysis_evidence(
        context.tenant_id, context.subject_ref, limit=1
    )
    assert len(pending) == 1
    evidence, source = pending[0]
    task = planner.plan(
        context,
        AnalysisTaskRequest(
            task_kind="incremental_analysis",
            trigger_source="event",
            source_scope=(SourceVersionRef(source.source_ref_id, source.source_version),),
            evidence_refs=(EvidenceVersionRef(evidence.evidence_id, evidence.version),),
            authorization_ref=context.authorization_ref,
            authorization_version=context.authorization_version,
            budget={"max_evidence_items_per_run": 20},
            required_scopes=frozenset({"personal.learning.incremental"}),
            learning_lane="incremental",
            task_id="stale-queued-task",
            audit_ref=context.audit_ref,
        ),
    )
    assert task.status == "queued"
    personal_repository.invalidate_source_version_evidence(
        context.tenant_id,
        context.subject_ref,
        source.owner_service,
        source.source_kind,
        source.source_id,
        source.source_version,
        audit_ref="test-queued-invalidation",
    )
    submitter = FakeSubmitter()
    coordinator = PersonalIncrementalCoordinator(
        learning=learning_repository,
        ingestion=ingestion,
        outbox=outbox,
        task_coordinator=AnalysisTaskCoordinator(learning_repository, submitter),
        task_planner=planner,
        outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
    )

    asyncio.run(coordinator.process_subject(context))

    persisted = learning_repository.get_task(context.tenant_id, context.subject_ref, task.task_id)
    assert persisted is not None
    assert persisted.status == "skipped"
    assert persisted.result_ref == "evidence_unavailable"
    assert submitter.submissions == []
    transcript.close()


def test_failed_incremental_task_is_retried_on_the_next_scan(tmp_path: Path) -> None:
    context = _context()
    database = SqliteDatabase(tmp_path / "personal-incremental-retry.sqlite3")
    personal_repository = PersonalRepository(database)
    personal_repository.migrate()
    learning_repository, settings_service, planner, _ = learning(database)
    settings = settings_service.get_or_initialize(context)
    settings_service.update(
        context,
        expected_version=settings.version,
        changes={"incremental_enabled": True},
        operation_key="enable-incremental-retry-worker",
    )
    transcript = SQLiteTranscript(tmp_path / "incremental-retry-transcript.sqlite3")
    transcript.create_session(
        "session-incremental-retry",
        owner_ref=context.subject_ref,
        tenant_id=context.tenant_id,
    )
    ingestion = EvidenceIngestionService(
        personal_repository,
        TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE),
    )
    outbox = TranscriptOutboxClient(transcript)
    ingestion.recover(context, outbox)
    transcript.append_committed(
        "session-incremental-retry",
        TranscriptEntry(
            entry_id="incremental-retry-run:user",
            run_id="incremental-retry-run",
            role=MessageRole.USER,
            content="I prefer concise answers.",
        ),
        committed_at="2026-11-26T12:00:00Z",
    )
    submitter = FakeSubmitter()
    coordinator = PersonalIncrementalCoordinator(
        learning=learning_repository,
        ingestion=ingestion,
        outbox=outbox,
        task_coordinator=AnalysisTaskCoordinator(learning_repository, submitter),
        task_planner=planner,
        outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
    )

    asyncio.run(coordinator.process_subject(context))
    tasks, _ = planner.list_tasks(context, limit=10)
    assert len(tasks) == 1
    # Mirror a failed run: the task is terminal, its evidence has no progress row.
    failed = replace(
        tasks[0],
        status="failed",
        linked_query_id=None,
        linked_run_id=None,
        result_ref=None,
        receipt_refs=(),
        version=tasks[0].version + 1,
    )
    learning_repository.update_task(failed, expected_version=tasks[0].version)

    asyncio.run(coordinator.process_subject(context))

    retried, _ = planner.list_tasks(context, limit=10)
    assert len(retried) == 1
    assert retried[0].task_id == tasks[0].task_id
    assert retried[0].status == "waiting_run"
    assert retried[0].attempt == 2
    assert len(submitter.submissions) == 2
    assert submitter.query_ids[0] != submitter.query_ids[1]
    # A retry must not reuse the terminal query key of the failed attempt.
    assert submitter.submissions[0].query_key != submitter.submissions[1].query_key
    transcript.close()


def test_skipped_incremental_task_is_retried_on_the_next_scan(tmp_path: Path) -> None:
    context = _context()
    database = SqliteDatabase(tmp_path / "personal-incremental-skip.sqlite3")
    personal_repository = PersonalRepository(database)
    personal_repository.migrate()
    learning_repository, settings_service, planner, _ = learning(database)
    settings = settings_service.get_or_initialize(context)
    settings_service.update(
        context,
        expected_version=settings.version,
        changes={"incremental_enabled": True},
        operation_key="enable-incremental-skip-worker",
    )
    transcript = SQLiteTranscript(tmp_path / "incremental-skip-transcript.sqlite3")
    transcript.create_session(
        "session-incremental-skip",
        owner_ref=context.subject_ref,
        tenant_id=context.tenant_id,
    )
    ingestion = EvidenceIngestionService(
        personal_repository,
        TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE),
    )
    outbox = TranscriptOutboxClient(transcript)
    ingestion.recover(context, outbox)
    transcript.append_committed(
        "session-incremental-skip",
        TranscriptEntry(
            entry_id="incremental-skip-run:user",
            run_id="incremental-skip-run",
            role=MessageRole.USER,
            content="I prefer concise answers.",
        ),
        committed_at="2026-11-26T12:00:00Z",
    )
    submitter = FakeSubmitter()
    coordinator = PersonalIncrementalCoordinator(
        learning=learning_repository,
        ingestion=ingestion,
        outbox=outbox,
        task_coordinator=AnalysisTaskCoordinator(learning_repository, submitter),
        task_planner=planner,
        outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
    )

    asyncio.run(coordinator.process_subject(context))
    tasks, _ = planner.list_tasks(context, limit=10)
    assert len(tasks) == 1
    # Mirror a run that ended with task_input_unavailable: the task was skipped
    # because its evidence could not be read, so the evidence stays pending.
    skipped = replace(
        tasks[0],
        status="skipped",
        result_ref="evidence_unavailable",
        linked_query_id=None,
        linked_run_id=None,
        receipt_refs=(),
        version=tasks[0].version + 1,
    )
    learning_repository.update_task(skipped, expected_version=tasks[0].version)

    asyncio.run(coordinator.process_subject(context))

    retried, _ = planner.list_tasks(context, limit=10)
    assert len(retried) == 1
    assert retried[0].task_id == tasks[0].task_id
    assert retried[0].status == "waiting_run"
    assert retried[0].attempt == 2
    assert retried[0].result_ref is None
    assert len(submitter.submissions) == 2
    transcript.close()


def test_spent_daily_budget_does_not_plan_a_new_dead_task(tmp_path: Path) -> None:
    context = _context()
    database = SqliteDatabase(tmp_path / "personal-incremental-budget.sqlite3")
    personal_repository = PersonalRepository(database)
    personal_repository.migrate()
    learning_repository, settings_service, planner, _ = learning(database)
    settings = settings_service.get_or_initialize(context)
    settings_service.update(
        context,
        expected_version=settings.version,
        changes={"incremental_enabled": True},
        operation_key="enable-incremental-budget-worker",
        background_budget={"max_evidence_items_per_run": 20, "max_runs_per_day": 1},
    )
    transcript = SQLiteTranscript(tmp_path / "incremental-budget-transcript.sqlite3")
    transcript.create_session(
        "session-incremental-budget",
        owner_ref=context.subject_ref,
        tenant_id=context.tenant_id,
    )
    ingestion = EvidenceIngestionService(
        personal_repository,
        TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE),
    )
    outbox = TranscriptOutboxClient(transcript)
    ingestion.recover(context, outbox)
    transcript.append_committed(
        "session-incremental-budget",
        TranscriptEntry(
            entry_id="incremental-budget-run:user",
            run_id="incremental-budget-run",
            role=MessageRole.USER,
            content="I prefer concise answers.",
        ),
        committed_at="2026-11-26T12:00:00Z",
    )
    submitter = FakeSubmitter()
    coordinator = PersonalIncrementalCoordinator(
        learning=learning_repository,
        ingestion=ingestion,
        outbox=outbox,
        task_coordinator=AnalysisTaskCoordinator(learning_repository, submitter),
        task_planner=planner,
        outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
    )

    asyncio.run(coordinator.process_subject(context))
    tasks, _ = planner.list_tasks(context, limit=10)
    assert len(tasks) == 1
    transcript.append_committed(
        "session-incremental-budget",
        TranscriptEntry(
            entry_id="incremental-budget-run-2:user",
            run_id="incremental-budget-run-2",
            role=MessageRole.USER,
            content="I also like short examples.",
        ),
        committed_at="2026-11-26T12:01:00Z",
    )
    # The first task stays terminal-but-unread, holding the day's single slot.
    cancelled = replace(
        tasks[0],
        status="cancelled",
        result_ref="authorization_revoked",
        version=tasks[0].version + 1,
    )
    learning_repository.update_task(cancelled, expected_version=tasks[0].version)

    asyncio.run(coordinator.process_subject(context))

    after, _ = planner.list_tasks(context, limit=10)
    assert len(after) == 1
    assert after[0].task_id == tasks[0].task_id
    assert len(submitter.submissions) == 1
    transcript.close()


def test_exhausted_incremental_task_does_not_block_later_evidence(tmp_path: Path) -> None:
    context = _context()
    database = SqliteDatabase(tmp_path / "personal-incremental-exhausted.sqlite3")
    personal_repository = PersonalRepository(database)
    personal_repository.migrate()
    learning_repository, settings_service, planner, _ = learning(database)
    settings = settings_service.get_or_initialize(context)
    settings_service.update(
        context,
        expected_version=settings.version,
        changes={"incremental_enabled": True},
        operation_key="enable-incremental-exhausted-worker",
    )
    transcript = SQLiteTranscript(tmp_path / "incremental-exhausted-transcript.sqlite3")
    transcript.create_session(
        "session-incremental-exhausted",
        owner_ref=context.subject_ref,
        tenant_id=context.tenant_id,
    )
    ingestion = EvidenceIngestionService(
        personal_repository,
        TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE),
    )
    outbox = TranscriptOutboxClient(transcript)
    ingestion.recover(context, outbox)
    transcript.append_committed(
        "session-incremental-exhausted",
        TranscriptEntry(
            entry_id="incremental-exhausted-run:user",
            run_id="incremental-exhausted-run",
            role=MessageRole.USER,
            content="I prefer concise answers.",
        ),
        committed_at="2026-11-26T12:00:00Z",
    )
    transcript.append_committed(
        "session-incremental-exhausted",
        TranscriptEntry(
            entry_id="incremental-exhausted-run-2:user",
            run_id="incremental-exhausted-run-2",
            role=MessageRole.USER,
            content="I prefer examples with explanations.",
        ),
        committed_at="2026-11-26T12:01:00Z",
    )
    submitter = FakeSubmitter()
    coordinator = PersonalIncrementalCoordinator(
        learning=learning_repository,
        ingestion=ingestion,
        outbox=outbox,
        task_coordinator=AnalysisTaskCoordinator(learning_repository, submitter),
        task_planner=planner,
        outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
    )

    asyncio.run(coordinator.process_subject(context))
    tasks, _ = planner.list_tasks(context, limit=10)
    assert len(tasks) == 1
    blocked_evidence = tasks[0].exact_evidence_refs[0].evidence_id
    exhausted = replace(
        tasks[0],
        status="failed",
        attempt=MAX_TASK_ATTEMPTS,
        linked_query_id=None,
        linked_run_id=None,
        result_ref=None,
        receipt_refs=(),
        version=tasks[0].version + 1,
    )
    learning_repository.update_task(exhausted, expected_version=tasks[0].version)

    asyncio.run(coordinator.process_subject(context))

    after, _ = planner.list_tasks(context, limit=10)
    assert len(after) == 2
    blocked = next(task for task in after if task.task_id == tasks[0].task_id)
    assert blocked.status == "failed"
    assert blocked.attempt == MAX_TASK_ATTEMPTS
    unblocked = next(task for task in after if task.task_id != tasks[0].task_id)
    assert unblocked.status == "waiting_run"
    assert unblocked.attempt == 1
    assert unblocked.exact_evidence_refs[0].evidence_id != blocked_evidence
    assert len(submitter.submissions) == 2
    transcript.close()
