from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest

from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import (
    Evidence,
    EvidenceVersionRef,
    PersonalTask,
    SourceRef,
    SourceVersionRef,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_personal.ingestion import (
    EvidenceIngestionService,
    OutOfOrderSourceEvent,
    PersonalSourceEvent,
    PersonalSourceSnapshot,
)
from otakuneko_personal.learning_contracts import EvidenceProgressRecord
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_personal_infrastructure.source_clients import (
    TranscriptOutboxClient,
    TranscriptSourceClient,
)
from otakuneko_personal_infrastructure.task_repository import PersonalLearningRepository

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"
LEARNING_SCOPE = "personal.learning.incremental"
SESSION_SCOPE = "personal.source.session.read"


def _context() -> TrustedPersonalContext:
    import json

    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    values = fixture["context"]
    return TrustedPersonalContext(
        **{
            **values,
            "scopes": frozenset(values["scopes"]) | {LEARNING_SCOPE, SESSION_SCOPE},
        }
    )


def _setup(tmp_path: Path):
    context = _context()
    transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
    transcript.create_session(
        "session-1", owner_ref=context.subject_ref, tenant_id=context.tenant_id
    )
    repository = PersonalRepository(SqliteDatabase(tmp_path / "personal.sqlite3"))
    repository.migrate()
    source_client = TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE)
    service = EvidenceIngestionService(repository, source_client)
    return context, transcript, repository, service


def _user_event(transcript: SQLiteTranscript) -> PersonalSourceEvent:
    event = transcript.append_committed(
        "session-1",
        TranscriptEntry(
            entry_id="run-1:user",
            run_id="run-1",
            role=MessageRole.USER,
            content="I prefer short summaries.",
        ),
        committed_at="2026-11-16T12:00:00Z",
    )
    return PersonalSourceEvent.from_transcript_outbox(event)


def test_user_event_registers_digest_only_evidence_and_persists_progress(tmp_path: Path) -> None:
    context, transcript, repository, service = _setup(tmp_path)
    event = _user_event(transcript)

    result = service.consume(context, event)

    assert result.status == "evidence_registered"
    assert result.evidence is not None
    assert result.evidence.excerpt_or_digest.startswith("sha256:")
    assert "I prefer short summaries." not in result.evidence.excerpt_or_digest
    progress = repository.get_source_event_progress(
        context.tenant_id, context.subject_ref, "session", event.event_id
    )
    cursor = repository.get_source_event_cursor(context.tenant_id, context.subject_ref, "session")
    assert progress is not None
    assert progress.event_status == "consumed"
    assert progress.evidence_status == "registered"
    assert progress.analysis_status == "pending"
    assert progress.evidence_id == result.evidence.evidence_id
    assert cursor is not None
    assert cursor.last_outbox_sequence == event.outbox_sequence
    assert cursor.last_subject_sequence == event.subject_sequence


def test_registered_evidence_remains_discoverable_for_restart_safe_analysis(tmp_path: Path) -> None:
    context, transcript, repository, service = _setup(tmp_path)
    event = _user_event(transcript)
    result = service.consume(context, event)
    assert result.evidence is not None
    source = repository.get_source(
        context.tenant_id, context.subject_ref, result.evidence.source_ref_id
    )
    assert source is not None

    restarted = PersonalLearningRepository(repository.database)

    assert restarted.list_pending_analysis_evidence(
        context.tenant_id, context.subject_ref, limit=20
    ) == ((result.evidence, source),)
    task_id = str(uuid4())
    restarted.add_task(
        PersonalTask(
            schema_version="1.0",
            task_id=task_id,
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            task_kind="analysis",
            workflow_profile_ref="personal.analysis",
            workflow_profile_version=1,
            trigger_source="event",
            source_scope=(SourceVersionRef(source.source_ref_id, source.source_version),),
            exact_evidence_refs=(EvidenceVersionRef(result.evidence.evidence_id, 1),),
            authorization_ref=context.authorization_ref,
            authorization_version=context.authorization_version,
            budget_snapshot={},
            status="queued",
            attempt=1,
            receipt_refs=(),
            linked_query_id=None,
            linked_run_id=None,
            result_ref=None,
            version=1,
            created_at=context.received_at,
            updated_at=context.received_at,
            audit_ref=context.audit_ref,
        )
    )
    restarted.add_evidence_progress(
        EvidenceProgressRecord(
            progress_id=str(uuid4()),
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            task_id=task_id,
            evidence_id=result.evidence.evidence_id,
            evidence_version=result.evidence.version,
            source_ref_id=source.source_ref_id,
            analyzed_at=context.received_at,
            audit_ref=context.audit_ref,
        )
    )
    assert (
        restarted.list_pending_analysis_evidence(context.tenant_id, context.subject_ref, limit=20)
        == ()
    )


def test_evidence_and_event_progress_roll_back_together_on_progress_failure(
    tmp_path: Path,
) -> None:
    context, transcript, repository, service = _setup(tmp_path)
    event = _user_event(transcript)
    with repository.database.transaction() as executor:
        executor.execute(
            """CREATE TRIGGER fail_personal_event_progress
               BEFORE INSERT ON personal_source_event_progress
               BEGIN SELECT RAISE(ABORT, 'injected progress failure'); END"""
        )

    with pytest.raises(Exception, match="injected progress failure"):
        service.consume(context, event)

    with repository.database.transaction() as executor:
        assert executor.execute("SELECT count(*) FROM personal_sources").fetchone()[0] == 0
        assert executor.execute("SELECT count(*) FROM personal_evidence").fetchone()[0] == 0
        assert (
            executor.execute("SELECT count(*) FROM personal_source_event_progress").fetchone()[0]
            == 0
        )
    cursor = repository.get_source_event_cursor(context.tenant_id, context.subject_ref, "session")
    assert cursor is None

    with repository.database.transaction() as executor:
        executor.execute("DROP TRIGGER fail_personal_event_progress")
    assert service.consume(context, event).status == "evidence_registered"
    cursor = repository.get_source_event_cursor(context.tenant_id, context.subject_ref, "session")
    assert cursor is not None and cursor.last_outbox_sequence == event.outbox_sequence


def test_duplicate_event_and_explicit_same_source_return_same_evidence(tmp_path: Path) -> None:
    context, transcript, repository, service = _setup(tmp_path)
    event = _user_event(transcript)

    first = service.consume(context, event)
    replay = service.consume(context, event)
    assert first.evidence is not None
    current = TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE).read_current(
        event, context
    )
    assert current is not None and current.content_digest is not None
    duplicate_source = repository.add_source(
        SourceRef(
            schema_version="1.0",
            tenant_id=event.tenant_id,
            source_ref_id=str(uuid4()),
            subject_ref=event.subject_ref,
            owner_service=event.owner_service,
            source_kind=event.source_kind,
            source_id=event.source_id,
            source_version=event.source_version,
            access_scope=current.access_scope,
            occurred_at=current.occurred_at,
            observed_at="2026-11-16T12:00:01Z",
            source_updated_at=current.updated_at,
            audit_ref=context.audit_ref,
        )
    )
    explicit_tool_evidence = repository.add_evidence(
        Evidence(
            schema_version="1.0",
            evidence_id=str(uuid4()),
            tenant_id=event.tenant_id,
            subject_ref=event.subject_ref,
            source_ref_id=duplicate_source.source_ref_id,
            source_span_ref=event.source_id,
            relation="context",
            excerpt_or_digest=current.content_digest,
            valid_status="valid",
            version=1,
            registered_at="2026-11-16T12:00:01Z",
            audit_ref=context.audit_ref,
        )
    )

    assert replay.evidence == first.evidence
    assert explicit_tool_evidence == first.evidence
    progress = repository.get_source_event_progress(
        event.tenant_id, event.subject_ref, event.owner_service, event.event_id
    )
    assert progress is not None
    source = repository.get_source(event.tenant_id, event.subject_ref, first.evidence.source_ref_id)
    assert source is not None
    concurrent_replay = repository.commit_source_event_progress(
        replace(progress, evidence_id=str(uuid4())),
        source=replace(source, source_ref_id=str(uuid4())),
        evidence=replace(first.evidence, evidence_id=str(uuid4())),
    )
    assert concurrent_replay == first.evidence


def test_assistant_event_is_consumed_without_becoming_evidence(tmp_path: Path) -> None:
    context, transcript, repository, service = _setup(tmp_path)
    transcript.append_committed(
        "session-1",
        TranscriptEntry(
            entry_id="run-1:user",
            run_id="run-1",
            role=MessageRole.USER,
            content="hello",
        ),
        committed_at="2026-11-16T12:00:00Z",
    )
    first = transcript.list_outbox_events(after_sequence=0, limit=1)[0]
    service.consume(context, PersonalSourceEvent.from_transcript_outbox(first))
    outbox = transcript.append_committed(
        "session-1",
        TranscriptEntry(
            entry_id="run-1:assistant",
            run_id="run-1",
            role=MessageRole.ASSISTANT,
            content="I will remember that.",
        ),
        committed_at="2026-11-16T12:00:01Z",
    )

    result = service.consume(context, PersonalSourceEvent.from_transcript_outbox(outbox))

    assert result.status == "assistant_not_evidence"
    assert result.evidence is None
    progress = repository.get_source_event_progress(
        context.tenant_id, context.subject_ref, "session", outbox.event_id
    )
    assert progress is not None and progress.evidence_status == "not_applicable"
    assert progress.analysis_status == "not_applicable"


def test_out_of_order_event_does_not_advance_cursor_and_recovers_in_order(
    tmp_path: Path,
) -> None:
    context, transcript, repository, service = _setup(tmp_path)
    first = _user_event(transcript)
    second_outbox = transcript.append_committed(
        "session-1",
        TranscriptEntry(
            entry_id="run-2:user",
            run_id="run-2",
            role=MessageRole.USER,
            content="I also like mysteries.",
        ),
        committed_at="2026-11-16T12:00:01Z",
    )
    second = PersonalSourceEvent.from_transcript_outbox(second_outbox)

    with pytest.raises(OutOfOrderSourceEvent):
        service.consume(context, second)
    assert (
        repository.get_source_event_cursor(context.tenant_id, context.subject_ref, "session")
        is None
    )

    service.consume(context, first)
    service.consume(context, second)
    cursor = repository.get_source_event_cursor(context.tenant_id, context.subject_ref, "session")
    assert cursor is not None and cursor.last_subject_sequence == 2
    pending = transcript.list_outbox_events(
        after_sequence=cursor.last_outbox_sequence,
        limit=10,
        tenant_id=context.tenant_id,
        subject_ref=context.subject_ref,
    )
    assert pending == ()


def test_outbox_recovery_checkpoints_existing_history_and_resumes_after_restart(
    tmp_path: Path,
) -> None:
    context, transcript, repository, service = _setup(tmp_path)
    _user_event(transcript)
    outbox = TranscriptOutboxClient(transcript)

    assert service.recover(context, outbox) == ()
    checkpoint = repository.get_source_event_cursor(
        context.tenant_id, context.subject_ref, "session"
    )
    assert checkpoint is not None and checkpoint.last_subject_sequence == 1

    transcript.append_committed(
        "session-1",
        TranscriptEntry(
            entry_id="run-2:user",
            run_id="run-2",
            role=MessageRole.USER,
            content="New evidence after the learning checkpoint.",
        ),
        committed_at="2026-11-16T12:00:01Z",
    )
    restarted_repository = PersonalRepository(SqliteDatabase(tmp_path / "personal.sqlite3"))
    restarted_repository.migrate()
    restarted_service = EvidenceIngestionService(
        restarted_repository,
        TranscriptSourceClient(transcript, access_scope=SESSION_SCOPE),
    )
    resumed = restarted_service.recover(context, outbox)

    assert len(resumed) == 1
    assert resumed[0].status == "evidence_registered"
    assert resumed[0].evidence is not None
    assert resumed[0].evidence.source_span_ref == "run-2:user"


def test_revoked_learning_scope_and_changed_source_version_do_not_learn(
    tmp_path: Path,
) -> None:
    context, transcript, repository, service = _setup(tmp_path)
    event = _user_event(transcript)
    first = service.consume(context, event)
    assert first.evidence is not None

    no_learning = replace(context, scopes=context.scopes - {LEARNING_SCOPE})
    denied_replay = service.consume(no_learning, event)
    assert denied_replay.status == "learning_disabled"
    assert denied_replay.evidence is None
    no_source_scope = replace(context, scopes=context.scopes - {SESSION_SCOPE})
    inaccessible_replay = service.consume(no_source_scope, event)
    assert inaccessible_replay.status == "source_unavailable"
    assert inaccessible_replay.evidence is None

    changed = PersonalSourceSnapshot(
        tenant_id=event.tenant_id,
        subject_ref=event.subject_ref,
        owner_service=event.owner_service,
        source_kind=event.source_kind,
        source_id=event.source_id,
        source_version="sha256:" + "f" * 64,
        access_scope=SESSION_SCOPE,
        role="user",
        content_digest="sha256:" + "e" * 64,
        committed=True,
        invalidated=False,
        occurred_at=event.committed_at,
        updated_at=None,
    )
    service = EvidenceIngestionService(repository, _StaticSourceClient(changed))
    stale = service.consume(context, event)

    assert stale.status == "source_version_changed"
    assert stale.evidence is None
    persisted = repository.get_evidence(
        context.tenant_id, context.subject_ref, first.evidence.evidence_id
    )
    assert persisted is not None and persisted.valid_status == "invalidated"


def test_source_invalidation_event_invalidates_existing_evidence(tmp_path: Path) -> None:
    context, transcript, repository, service = _setup(tmp_path)
    source_event = _user_event(transcript)
    evidence_result = service.consume(context, source_event)
    assert evidence_result.evidence is not None

    invalidation = transcript.invalidate_source(
        "session-1",
        source_id=source_event.source_id,
        source_version=source_event.source_version,
        invalidated_at="2026-11-16T12:00:02Z",
    )
    result = service.consume(context, PersonalSourceEvent.from_transcript_outbox(invalidation))

    assert result.status == "source_invalidated"
    evidence = repository.get_evidence(
        context.tenant_id, context.subject_ref, evidence_result.evidence.evidence_id
    )
    assert evidence is not None and evidence.valid_status == "invalidated"


def test_uncommitted_invalidation_event_cannot_invalidate_source_evidence(tmp_path: Path) -> None:
    context, transcript, repository, service = _setup(tmp_path)
    source_event = _user_event(transcript)
    evidence_result = service.consume(context, source_event)
    assert evidence_result.evidence is not None
    forged = replace(
        source_event,
        event_id=str(uuid4()),
        event_type="source.invalidated",
        outbox_sequence=source_event.outbox_sequence + 1,
        subject_sequence=source_event.subject_sequence + 1,
    )

    with pytest.raises(PersonalAccessDenied):
        service.consume(context, forged)

    evidence = repository.get_evidence(
        context.tenant_id, context.subject_ref, evidence_result.evidence.evidence_id
    )
    assert evidence is not None and evidence.valid_status == "valid"


def test_business_event_without_committed_owner_state_cannot_register_evidence(
    tmp_path: Path,
) -> None:
    context, _, _, _ = _setup(tmp_path)
    with pytest.raises(ValueError, match="unsupported source event type"):
        PersonalSourceEvent(
            event_id=str(uuid4()),
            event_type="business.source_committed",  # type: ignore[arg-type]
            outbox_sequence=1,
            subject_sequence=1,
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            owner_service="goal",
            source_kind="goal.record",
            source_id="goal-1",
            source_version="v1",
            committed_at="2026-11-16T12:00:00Z",
        )


class _StaticSourceClient:
    def __init__(self, snapshot: PersonalSourceSnapshot) -> None:
        self.snapshot = snapshot

    def verify_event(self, event: PersonalSourceEvent, context: TrustedPersonalContext) -> bool:
        return True

    def read_current(
        self, event: PersonalSourceEvent, context: TrustedPersonalContext
    ) -> PersonalSourceSnapshot | None:
        return self.snapshot
