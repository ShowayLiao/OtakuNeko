from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from tests.backend.personal_p5_support import (
    DEFAULT_SCOPES,
    FakeSubmitter,
    learning,
)
from tests.backend.personal_p5_support import (
    context as personal_context,
)

from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole
from otakuneko_backend.personal_learning_runtime import PersonalIncrementalCoordinator
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.account_snapshot_evidence import (
    AccountSnapshotEvidenceClient,
    AccountSnapshotItem,
    ActiveAccountConnection,
    CompleteAccountSnapshot,
)
from otakuneko_personal.coordinator import AnalysisTaskCoordinator
from otakuneko_personal.ingestion import EvidenceIngestionService
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_personal_infrastructure.source_clients import (
    TranscriptOutboxClient,
    TranscriptSourceClient,
)

_ACCOUNT_SCOPE = "personal.source.bangumi.account.read"
_SESSION_SCOPE = "personal.source.session.read"
_LEARNING_SCOPES = frozenset(
    {
        *DEFAULT_SCOPES,
        "personal.learning.incremental",
        _ACCOUNT_SCOPE,
        _SESSION_SCOPE,
    }
)
_OBSERVED_AT = "2026-11-26T09:00:00Z"
_BINDING_ID = "binding-account-1"


class _FakeSnapshotReader:
    """Synthetic account-snapshot boundary; never reads a real Bangumi account."""

    def __init__(self) -> None:
        self.connection: ActiveAccountConnection | None = ActiveAccountConnection(
            binding_id=_BINDING_ID,
            provider="bangumi",
            external_account_id="external-account-1",
        )
        self.snapshot: CompleteAccountSnapshot | None = CompleteAccountSnapshot(
            snapshot_id="snapshot-1",
            binding_id=_BINDING_ID,
            provider="bangumi",
            content_digest="a" * 64,
            observed_at=_OBSERVED_AT,
        )
        self.items = (
            AccountSnapshotItem(
                snapshot_item_id="item-1",
                entity_type="collection",
                external_id="101",
                remote_item_digest="b" * 64,
                observed_at=_OBSERVED_AT,
            ),
            AccountSnapshotItem(
                snapshot_item_id="item-2",
                entity_type="collection",
                external_id="102",
                remote_item_digest="c" * 64,
                observed_at=_OBSERVED_AT,
            ),
        )

    def active_connection(
        self, tenant_id: str, owner_id: str, provider: str
    ) -> ActiveAccountConnection | None:
        return self.connection

    def latest_complete_snapshot(
        self, connection: ActiveAccountConnection
    ) -> CompleteAccountSnapshot | None:
        return self.snapshot

    def snapshot_items(self, snapshot: CompleteAccountSnapshot) -> tuple[AccountSnapshotItem, ...]:
        return self.items


class _NoopTerminalOutcomeBridge:
    async def reconcile_terminal(self, context, task_id):  # type: ignore[no-untyped-def]
        return None


class _Harness:
    def __init__(self, tmp_path: Path) -> None:
        self.context = personal_context(scopes=_LEARNING_SCOPES)
        self.database = SqliteDatabase(tmp_path / "personal-snapshots.sqlite3")
        self.personal_repository = PersonalRepository(self.database)
        self.personal_repository.migrate()
        (
            self.learning_repository,
            self.settings_service,
            self.planner,
            self.outcomes,
        ) = learning(self.database)
        self.transcript = SQLiteTranscript(tmp_path / "snapshot-transcript.sqlite3")
        self.transcript.create_session(
            "session-snapshot",
            owner_ref=self.context.subject_ref,
            tenant_id=self.context.tenant_id,
        )
        self.ingestion = EvidenceIngestionService(
            self.personal_repository,
            TranscriptSourceClient(self.transcript, access_scope=_SESSION_SCOPE),
        )
        self.outbox = TranscriptOutboxClient(self.transcript)
        self.reader = _FakeSnapshotReader()
        self.client = AccountSnapshotEvidenceClient(self.reader)
        self.submitter = FakeSubmitter()
        self.coordinator = PersonalIncrementalCoordinator(
            learning=self.learning_repository,
            ingestion=self.ingestion,
            outbox=self.outbox,
            task_coordinator=AnalysisTaskCoordinator(self.learning_repository, self.submitter),
            task_planner=self.planner,
            outcome_bridge=_NoopTerminalOutcomeBridge(),  # type: ignore[arg-type]
            snapshot_client=self.client,
        )

    def enable(self, **changes: bool) -> None:
        settings = self.settings_service.get_or_initialize(self.context)
        self.settings_service.update(
            self.context,
            expected_version=settings.version,
            changes=changes,
            operation_key="enable-" + "-".join(sorted(changes)),
        )

    def pending(self):  # type: ignore[no-untyped-def]
        return self.learning_repository.list_pending_analysis_evidence(
            self.context.tenant_id, self.context.subject_ref, limit=10
        )

    def assistant_commit(self) -> None:
        self.transcript.append_committed(
            "session-snapshot",
            TranscriptEntry(
                entry_id="snapshot-run:assistant",
                run_id="snapshot-run",
                role=MessageRole.ASSISTANT,
                content="Noted; this is not user-preference evidence.",
            ),
            committed_at="2026-11-26T08:59:00Z",
        )

    def close(self) -> None:
        self.transcript.close()


def test_active_snapshot_becomes_external_evidence_and_task(tmp_path: Path) -> None:
    harness = _Harness(tmp_path)
    # The assistant message only establishes the real-time checkpoint; it never
    # becomes preference evidence.
    harness.assistant_commit()
    harness.enable(incremental_enabled=True, external_sources_enabled=True)

    asyncio.run(harness.coordinator.process_subject(harness.context))

    pending = harness.pending()
    assert len(pending) == 2
    assert {source.owner_service for _, source in pending} == {"account_sync"}
    assert {source.access_scope for _, source in pending} == {_ACCOUNT_SCOPE}
    tasks, _ = harness.planner.list_tasks(harness.context, limit=10)
    assert len(tasks) == 1
    frozen = dict(tasks[0].budget_snapshot["personal_learning"])
    assert frozen["requires_external_source"] is True
    assert _ACCOUNT_SCOPE in frozen["required_scopes"]
    assert len(harness.submitter.submissions) == 1
    harness.close()


def test_snapshot_ingestion_replays_without_new_evidence(tmp_path: Path) -> None:
    harness = _Harness(tmp_path)
    first = harness.ingestion.ingest_account_snapshot(harness.context, harness.client)
    assert first.status == "evidence_registered"
    assert len(first.registered) == 2
    assert first.replayed_count == 0

    second = harness.ingestion.ingest_account_snapshot(harness.context, harness.client)
    assert second.status == "evidence_replayed"
    assert second.registered == ()
    assert second.replayed_count == 2
    harness.close()


def test_snapshot_ingestion_requires_external_scope(tmp_path: Path) -> None:
    harness = _Harness(tmp_path)
    denied = personal_context(scopes=frozenset(set(DEFAULT_SCOPES)))
    result = harness.ingestion.ingest_account_snapshot(denied, harness.client)
    assert result.status == "learning_disabled"
    assert harness.pending() == ()
    harness.close()


def test_revoked_binding_invalidates_derived_evidence(tmp_path: Path) -> None:
    harness = _Harness(tmp_path)
    first = harness.ingestion.ingest_account_snapshot(harness.context, harness.client)
    assert len(first.registered) == 2

    harness.reader.connection = None
    result = harness.ingestion.ingest_account_snapshot(harness.context, harness.client)
    assert result.status == "external_unavailable"
    assert result.invalidated_count == 2
    for evidence in first.registered:
        stored = harness.personal_repository.get_evidence(
            harness.context.tenant_id, harness.context.subject_ref, evidence.evidence_id
        )
        assert stored is not None
        assert stored.valid_status == "invalidated"
    harness.close()


def test_rotated_snapshot_version_invalidates_previous_evidence(
    tmp_path: Path,
) -> None:
    harness = _Harness(tmp_path)
    first = harness.ingestion.ingest_account_snapshot(harness.context, harness.client)
    assert len(first.registered) == 2

    harness.reader.items = tuple(
        AccountSnapshotItem(
            snapshot_item_id=item.snapshot_item_id,
            entity_type=item.entity_type,
            external_id=item.external_id,
            remote_item_digest="e" * 64,
            observed_at=_OBSERVED_AT,
        )
        for item in harness.reader.items
    )
    rotated = harness.ingestion.ingest_account_snapshot(harness.context, harness.client)
    assert rotated.status == "evidence_registered"
    assert len(rotated.registered) == 2
    for evidence in first.registered:
        stored = harness.personal_repository.get_evidence(
            harness.context.tenant_id, harness.context.subject_ref, evidence.evidence_id
        )
        assert stored is not None
        assert stored.valid_status == "invalidated"
    harness.close()


@pytest.mark.parametrize("limit", [0, 201])
def test_snapshot_read_limit_is_bounded(tmp_path: Path, limit: int) -> None:
    harness = _Harness(tmp_path)
    with pytest.raises(ValueError):
        harness.client.collect(harness.context.tenant_id, harness.context.subject_ref, limit=limit)
    harness.close()
