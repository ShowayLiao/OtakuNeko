from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, Protocol
from uuid import uuid4

from otakuneko_personal.account_snapshot_evidence import (
    ACCOUNT_SNAPSHOT_OWNER_SERVICE,
    AccountSnapshotEvidenceClient,
)
from otakuneko_personal.contracts import (
    Evidence,
    PersonalEventCursor,
    PersonalEventProgress,
    PersonalHistoryCursor,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import (
    EvidenceConflict,
    OutOfOrderSourceEvent,
    PersonalAccessDenied,
    SourceEventConflict,
)
from otakuneko_personal.ports import PersonalRepository

IngestionStatus = Literal[
    "evidence_registered",
    "evidence_replayed",
    "assistant_not_evidence",
    "source_uncommitted",
    "learning_disabled",
    "source_unavailable",
    "source_version_changed",
    "source_invalidated",
]
EvidenceStatus = Literal[
    "registered",
    "not_applicable",
    "learning_disabled",
    "source_unavailable",
    "source_version_changed",
    "invalidated",
]
AnalysisStatus = Literal["pending", "complete", "not_applicable"]
LEARNING_MODE_SCOPES: frozenset[str] = frozenset(
    {"personal.learning.incremental", "personal.learning.dreaming"}
)
HISTORY_SCOPE = "personal.learning.history"


@dataclass(frozen=True, slots=True)
class PersonalSourceEvent:
    event_id: str
    event_type: Literal["conversation.message_committed", "source.invalidated"]
    outbox_sequence: int
    subject_sequence: int
    tenant_id: str
    subject_ref: str
    owner_service: str
    source_kind: str
    source_id: str
    source_version: str
    committed_at: str
    source_container_ref: str | None = None

    @classmethod
    def from_transcript_outbox(cls, event: TranscriptOutboxEventView) -> PersonalSourceEvent:
        return cls(
            event_id=event.event_id,
            event_type=event.event_type,
            outbox_sequence=event.sequence,
            subject_sequence=event.subject_sequence,
            tenant_id=event.tenant_id,
            subject_ref=event.subject_ref,
            owner_service="session",
            source_kind=event.source_kind,
            source_id=event.source_id,
            source_version=event.source_version,
            committed_at=event.committed_at,
            source_container_ref=event.session_id,
        )

    def __post_init__(self) -> None:
        if self.event_type not in {"conversation.message_committed", "source.invalidated"}:
            raise ValueError("unsupported source event type")
        fields = (
            ("event_id", self.event_id),
            ("tenant_id", self.tenant_id),
            ("subject_ref", self.subject_ref),
            ("owner_service", self.owner_service),
            ("source_kind", self.source_kind),
            ("source_id", self.source_id),
            ("source_version", self.source_version),
        )
        for field, value in fields:
            if not value.strip():
                raise ValueError(f"{field} must not be empty")
        if self.outbox_sequence < 1 or self.subject_sequence < 1:
            raise ValueError("source event sequence must be positive")
        if self.source_container_ref is not None and not self.source_container_ref.strip():
            raise ValueError("source_container_ref must not be empty")
        _require_utc(self.committed_at, "committed_at")


@dataclass(frozen=True, slots=True)
class PersonalSourceSnapshot:
    tenant_id: str
    subject_ref: str
    owner_service: str
    source_kind: str
    source_id: str
    source_version: str
    access_scope: str
    committed: bool
    role: Literal["user", "assistant"] | None
    content_digest: str | None
    occurred_at: str | None
    updated_at: str | None
    invalidated: bool = False

    def __post_init__(self) -> None:
        fields = (
            ("tenant_id", self.tenant_id),
            ("subject_ref", self.subject_ref),
            ("owner_service", self.owner_service),
            ("source_kind", self.source_kind),
            ("source_id", self.source_id),
            ("source_version", self.source_version),
            ("access_scope", self.access_scope),
        )
        for field, value in fields:
            if not value.strip():
                raise ValueError(f"{field} must not be empty")
        if self.content_digest is not None and not self.content_digest.startswith("sha256:"):
            raise ValueError("content_digest must be a sha256 digest")
        for field, timestamp in (
            ("occurred_at", self.occurred_at),
            ("updated_at", self.updated_at),
        ):
            if timestamp is not None:
                _require_utc(timestamp, field)


@dataclass(frozen=True, slots=True)
class PersonalOutboxPosition:
    owner_service: str
    outbox_sequence: int
    subject_sequence: int
    event_id: str | None

    def __post_init__(self) -> None:
        if not self.owner_service.strip():
            raise ValueError("owner_service must not be empty")
        if self.outbox_sequence < 0 or self.subject_sequence < 0:
            raise ValueError("outbox position sequences must be non-negative")
        if (self.outbox_sequence == 0) != (self.subject_sequence == 0):
            raise ValueError("empty outbox position must have both sequences at zero")
        if (self.event_id is None) != (self.outbox_sequence == 0):
            raise ValueError("outbox position event id must match its empty position")


class TranscriptOutboxEventView(Protocol):
    event_id: str
    event_type: Literal["conversation.message_committed", "source.invalidated"]
    sequence: int
    subject_sequence: int
    session_id: str
    tenant_id: str
    subject_ref: str
    source_kind: str
    source_id: str
    source_version: str
    committed_at: str


class TranscriptOutboxPositionView(Protocol):
    sequence: int
    subject_sequence: int
    event_id: str | None


@dataclass(frozen=True, slots=True)
class EvidenceIngestionResult:
    status: IngestionStatus
    evidence: Evidence | None


ExternalSnapshotIngestionStatus = Literal[
    "evidence_registered",
    "evidence_replayed",
    "external_unavailable",
    "learning_disabled",
    "snapshot_empty",
]


@dataclass(frozen=True, slots=True)
class ExternalSnapshotIngestionResult:
    status: ExternalSnapshotIngestionStatus
    registered: tuple[Evidence, ...]
    replayed_count: int
    invalidated_count: int


class PersonalSourceClient(Protocol):
    def verify_event(self, event: PersonalSourceEvent, context: TrustedPersonalContext) -> bool: ...

    def read_current(
        self, event: PersonalSourceEvent, context: TrustedPersonalContext
    ) -> PersonalSourceSnapshot | None: ...


class PersonalOutboxClient(Protocol):
    def position(self, context: TrustedPersonalContext) -> PersonalOutboxPosition: ...

    def list_after(
        self, context: TrustedPersonalContext, *, after_sequence: int, limit: int
    ) -> tuple[PersonalSourceEvent, ...]: ...


class PersonalHistoryClient(Protocol):
    """Bounded read of already-committed transcript events below an anchor."""

    def list_history(
        self,
        context: TrustedPersonalContext,
        *,
        after_sequence: int,
        before_sequence: int,
        limit: int,
    ) -> tuple[PersonalSourceEvent, ...]: ...


class EvidenceIngestionService:
    """Register bounded evidence from owner-verified source events without model calls."""

    def __init__(
        self,
        repository: PersonalRepository,
        source_client: PersonalSourceClient,
        *,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self._repository = repository
        self._source_client = source_client
        self._clock = clock or _utc_now

    def recover(
        self,
        context: TrustedPersonalContext,
        outbox: PersonalOutboxClient,
        *,
        limit: int = 100,
    ) -> tuple[EvidenceIngestionResult, ...]:
        """Checkpoint old history on first poll, then consume only later outbox events."""
        if not 1 <= limit <= 1000:
            raise ValueError("outbox batch limit is outside supported bounds")
        cursor = self._repository.get_source_event_cursor(
            context.tenant_id, context.subject_ref, "session"
        )
        if cursor is None:
            position = outbox.position(context)
            if position.owner_service != "session":
                raise SourceEventConflict("outbox position belongs to a different source owner")
            self._repository.initialize_source_event_cursor(
                PersonalEventCursor(
                    tenant_id=context.tenant_id,
                    subject_ref=context.subject_ref,
                    owner_service=position.owner_service,
                    last_outbox_sequence=position.outbox_sequence,
                    last_subject_sequence=position.subject_sequence,
                    last_event_id=position.event_id,
                    updated_at=self._clock(),
                    audit_ref=context.audit_ref,
                )
            )
            cursor = self._repository.get_source_event_cursor(
                context.tenant_id, context.subject_ref, "session"
            )
        if cursor is None:
            raise RuntimeError("source event cursor initialization did not persist")
        events = outbox.list_after(context, after_sequence=cursor.last_outbox_sequence, limit=limit)
        return tuple(self.consume(context, event) for event in events)

    def consume(
        self, context: TrustedPersonalContext, event: PersonalSourceEvent
    ) -> EvidenceIngestionResult:
        return self._consume(context, event, history_anchor=None)

    def backfill(
        self,
        context: TrustedPersonalContext,
        history: PersonalHistoryClient,
        *,
        limit: int = 50,
        anchor_settings_version: int | None = None,
    ) -> tuple[EvidenceIngestionResult, ...]:
        """Backfill pre-consent commits below an authorized anchor, bounded per call."""
        if HISTORY_SCOPE not in context.scopes:
            return ()
        if not 1 <= limit <= 1000:
            raise ValueError("history batch limit is outside supported bounds")
        cursor = self._repository.get_history_cursor(
            context.tenant_id, context.subject_ref, "session"
        )
        if cursor is None and anchor_settings_version is not None:
            cursor = self._initialize_history_cursor(context, anchor_settings_version)
        if cursor is None or cursor.last_outbox_sequence >= cursor.anchor_outbox_sequence:
            return ()
        events = history.list_history(
            context,
            after_sequence=cursor.last_outbox_sequence,
            before_sequence=cursor.anchor_outbox_sequence + 1,
            limit=limit,
        )
        results: list[EvidenceIngestionResult] = []
        for event in events:
            if cursor.last_outbox_sequence >= cursor.anchor_outbox_sequence:
                break
            if (context.tenant_id, context.subject_ref) != (event.tenant_id, event.subject_ref):
                raise PersonalAccessDenied("source event is outside the trusted Personal subject")
            if event.owner_service != cursor.owner_service:
                raise PersonalAccessDenied("source event belongs to a different source owner")
            if not self._source_client.verify_event(event, context):
                raise PersonalAccessDenied("source event was not committed by its owner")
            progress = self._repository.get_source_event_progress(
                event.tenant_id, event.subject_ref, event.owner_service, event.event_id
            )
            if progress is not None:
                evidence = self._repository.commit_history_event_progress(
                    replace(progress, consumed_at=self._clock(), audit_ref=context.audit_ref),
                    anchor_outbox_sequence=cursor.anchor_outbox_sequence,
                )
                results.append(
                    EvidenceIngestionResult(
                        status=_result_status(progress.evidence_status), evidence=evidence
                    )
                )
            else:
                results.append(
                    self._consume(context, event, history_anchor=cursor.anchor_outbox_sequence)
                )
            updated = self._repository.get_history_cursor(
                context.tenant_id, context.subject_ref, "session"
            )
            if updated is not None:
                cursor = updated
        return tuple(results)

    def _initialize_history_cursor(
        self, context: TrustedPersonalContext, anchor_settings_version: int
    ) -> PersonalHistoryCursor | None:
        """Recover a history cursor that was never persisted when consent was recorded.

        The consent-time anchor is unavailable, so bound backfill at the real-time
        position instead: events the real-time consumer has not passed stay real-time,
        and nothing newer than the current stream is ever treated as history.
        """
        realtime = self._repository.get_source_event_cursor(
            context.tenant_id, context.subject_ref, "session"
        )
        if realtime is None or realtime.last_outbox_sequence < 1:
            return None
        self._repository.initialize_history_cursor(
            PersonalHistoryCursor(
                tenant_id=context.tenant_id,
                subject_ref=context.subject_ref,
                owner_service="session",
                anchor_outbox_sequence=realtime.last_outbox_sequence,
                anchor_settings_version=anchor_settings_version,
                last_outbox_sequence=0,
                last_subject_sequence=0,
                last_event_id=None,
                updated_at=self._clock(),
                audit_ref=context.audit_ref,
            )
        )
        return self._repository.get_history_cursor(
            context.tenant_id, context.subject_ref, "session"
        )

    def ingest_account_snapshot(
        self,
        context: TrustedPersonalContext,
        client: AccountSnapshotEvidenceClient,
        *,
        limit: int = 50,
    ) -> ExternalSnapshotIngestionResult:
        """Register bounded evidence from the subject's authorized account snapshot."""

        if client.scope not in context.scopes:
            return ExternalSnapshotIngestionResult(
                status="learning_disabled",
                registered=(),
                replayed_count=0,
                invalidated_count=0,
            )
        connection = client.active_connection(context.tenant_id, context.subject_ref)
        invalidated = self._repository.invalidate_account_snapshot_evidence(
            context.tenant_id,
            context.subject_ref,
            owner_service=ACCOUNT_SNAPSHOT_OWNER_SERVICE,
            active_binding_ids=(connection.binding_id,) if connection is not None else (),
            audit_ref=context.audit_ref,
        )
        collection = client.collect(context.tenant_id, context.subject_ref, limit=limit)
        if collection.status != "evidence_available":
            return ExternalSnapshotIngestionResult(
                status="external_unavailable",
                registered=(),
                replayed_count=0,
                invalidated_count=invalidated,
            )

        registered: list[Evidence] = []
        replayed_count = 0
        for candidate in collection.candidates:
            source = SourceRef(
                schema_version="1.0",
                tenant_id=context.tenant_id,
                source_ref_id=str(uuid4()),
                subject_ref=context.subject_ref,
                owner_service=ACCOUNT_SNAPSHOT_OWNER_SERVICE,
                source_kind=candidate.source_kind,
                source_id=candidate.source_id,
                source_version=candidate.source_version,
                access_scope=client.scope,
                occurred_at=None,
                observed_at=candidate.observed_at,
                source_updated_at=None,
                audit_ref=context.audit_ref,
            )
            persisted_source = self._repository.add_source(source)
            self._repository.invalidate_stale_source_evidence(
                context.tenant_id,
                context.subject_ref,
                ACCOUNT_SNAPSHOT_OWNER_SERVICE,
                persisted_source.source_kind,
                persisted_source.source_id,
                persisted_source.source_version,
                audit_ref=context.audit_ref,
            )
            evidence = Evidence(
                schema_version="1.0",
                evidence_id=str(uuid4()),
                tenant_id=context.tenant_id,
                subject_ref=context.subject_ref,
                source_ref_id=persisted_source.source_ref_id,
                source_span_ref=candidate.source_span_ref,
                relation="context",
                excerpt_or_digest=candidate.excerpt_or_digest,
                valid_status="valid",
                version=1,
                registered_at=context.received_at,
                audit_ref=context.audit_ref,
            )
            try:
                persisted_evidence = self._repository.add_evidence(evidence)
            except EvidenceConflict:
                replayed_count += 1
                continue
            if persisted_evidence.evidence_id == evidence.evidence_id:
                registered.append(persisted_evidence)
            else:
                replayed_count += 1

        if registered:
            status: ExternalSnapshotIngestionStatus = "evidence_registered"
        elif collection.candidates:
            status = "evidence_replayed"
        else:
            status = "snapshot_empty"
        return ExternalSnapshotIngestionResult(
            status=status,
            registered=tuple(registered),
            replayed_count=replayed_count,
            invalidated_count=invalidated,
        )

    def _consume(
        self,
        context: TrustedPersonalContext,
        event: PersonalSourceEvent,
        *,
        history_anchor: int | None,
    ) -> EvidenceIngestionResult:
        if (context.tenant_id, context.subject_ref) != (event.tenant_id, event.subject_ref):
            raise PersonalAccessDenied("source event is outside the trusted Personal subject")
        if not self._source_client.verify_event(event, context):
            raise PersonalAccessDenied("source event was not committed by its owner")

        progress = self._repository.get_source_event_progress(
            event.tenant_id, event.subject_ref, event.owner_service, event.event_id
        )
        if progress is not None:
            return self._replay(context, event, progress)

        if history_anchor is None:
            cursor = self._repository.get_source_event_cursor(
                event.tenant_id, event.subject_ref, event.owner_service
            )
            expected = 1 if cursor is None else cursor.last_subject_sequence + 1
            # Deleting a Session drops its committed message events and leaves an
            # invalidation tombstone behind. The tombstone carries no content, so a
            # forward gap before an invalidation is expected: skip the removed
            # messages instead of replaying them. Other event types stay contiguous.
            skipped_deleted_messages = (
                event.event_type == "source.invalidated" and event.subject_sequence > expected
            )
            if (not skipped_deleted_messages and event.subject_sequence != expected) or (
                cursor is not None and event.outbox_sequence <= cursor.last_outbox_sequence
            ):
                raise OutOfOrderSourceEvent(
                    f"expected subject sequence {expected}, received {event.subject_sequence}"
                )

        if self._repository.is_forgotten_source(
            event.tenant_id,
            event.subject_ref,
            owner_service=event.owner_service,
            source_kind=event.source_kind,
            source_id=event.source_id,
            source_span_ref=event.source_id,
        ):
            return self._record(
                context,
                event,
                history_anchor=history_anchor,
                evidence_status="invalidated",
                analysis_status="not_applicable",
                status="source_invalidated",
                invalidate_source_version=event.source_version,
            )

        if event.event_type == "source.invalidated":
            return self._record(
                context,
                event,
                history_anchor=history_anchor,
                evidence_status="invalidated",
                analysis_status="not_applicable",
                status="source_invalidated",
                invalidate_source_version=event.source_version,
            )

        if not context.scopes.intersection(LEARNING_MODE_SCOPES):
            return self._record(
                context,
                event,
                history_anchor=history_anchor,
                evidence_status="learning_disabled",
                analysis_status="not_applicable",
                status="learning_disabled",
            )

        snapshot = self._source_client.read_current(event, context)
        if snapshot is None:
            return self._record(
                context,
                event,
                history_anchor=history_anchor,
                evidence_status="source_unavailable",
                analysis_status="not_applicable",
                status="source_unavailable",
            )
        self._validate_snapshot_identity(event, snapshot)
        if not snapshot.committed:
            return self._record(
                context,
                event,
                history_anchor=history_anchor,
                evidence_status="source_unavailable",
                analysis_status="not_applicable",
                status="source_uncommitted",
            )
        if snapshot.access_scope not in context.scopes:
            return self._record(
                context,
                event,
                history_anchor=history_anchor,
                evidence_status="source_unavailable",
                analysis_status="not_applicable",
                status="source_unavailable",
            )
        if snapshot.invalidated:
            return self._record(
                context,
                event,
                history_anchor=history_anchor,
                evidence_status="invalidated",
                analysis_status="not_applicable",
                status="source_invalidated",
                invalidate_source_version=event.source_version,
            )
        if snapshot.source_version != event.source_version:
            return self._record(
                context,
                event,
                history_anchor=history_anchor,
                evidence_status="source_version_changed",
                analysis_status="not_applicable",
                status="source_version_changed",
                invalidate_source_version=event.source_version,
                invalidate_stale_source_version=snapshot.source_version,
            )

        if event.event_type == "conversation.message_committed":
            if snapshot.role != "user":
                return self._record(
                    context,
                    event,
                    history_anchor=history_anchor,
                    evidence_status="not_applicable",
                    analysis_status="not_applicable",
                    status="assistant_not_evidence",
                )
        else:
            raise SourceEventConflict("unsupported Personal source event type")

        if snapshot.content_digest is None:
            return self._record(
                context,
                event,
                history_anchor=history_anchor,
                evidence_status="source_unavailable",
                analysis_status="not_applicable",
                status="source_unavailable",
            )

        source_candidate_id = str(uuid4())
        source = SourceRef(
            schema_version="1.0",
            tenant_id=event.tenant_id,
            source_ref_id=source_candidate_id,
            subject_ref=event.subject_ref,
            owner_service=event.owner_service,
            source_kind=event.source_kind,
            source_id=event.source_id,
            source_version=event.source_version,
            access_scope=snapshot.access_scope,
            occurred_at=snapshot.occurred_at,
            observed_at=context.received_at,
            source_updated_at=snapshot.updated_at,
            audit_ref=context.audit_ref,
        )
        evidence = Evidence(
            schema_version="1.0",
            evidence_id=str(uuid4()),
            tenant_id=event.tenant_id,
            subject_ref=event.subject_ref,
            source_ref_id=source.source_ref_id,
            source_span_ref=event.source_id,
            relation="context",
            excerpt_or_digest=snapshot.content_digest,
            valid_status="valid",
            version=1,
            registered_at=context.received_at,
            audit_ref=context.audit_ref,
        )
        return self._record(
            context,
            event,
            history_anchor=history_anchor,
            evidence_status="registered",
            analysis_status="pending",
            evidence_id=evidence.evidence_id,
            status="evidence_registered",
            source=source,
            evidence=evidence,
        )

    def _replay(
        self,
        context: TrustedPersonalContext,
        event: PersonalSourceEvent,
        progress: PersonalEventProgress,
    ) -> EvidenceIngestionResult:
        if progress.evidence_id is None:
            return EvidenceIngestionResult(
                status=_result_status(progress.evidence_status), evidence=None
            )
        if self._repository.is_forgotten_source(
            event.tenant_id,
            event.subject_ref,
            owner_service=event.owner_service,
            source_kind=event.source_kind,
            source_id=event.source_id,
            source_span_ref=event.source_id,
        ):
            return EvidenceIngestionResult(status="source_invalidated", evidence=None)
        if not context.scopes.intersection(LEARNING_MODE_SCOPES):
            return EvidenceIngestionResult(status="learning_disabled", evidence=None)
        snapshot = self._source_client.read_current(event, context)
        if snapshot is None or snapshot.access_scope not in context.scopes:
            return EvidenceIngestionResult(status="source_unavailable", evidence=None)
        self._validate_snapshot_identity(event, snapshot)
        if not snapshot.committed or snapshot.invalidated:
            self._repository.invalidate_source_version_evidence(
                event.tenant_id,
                event.subject_ref,
                event.owner_service,
                event.source_kind,
                event.source_id,
                event.source_version,
                audit_ref=context.audit_ref,
            )
            return EvidenceIngestionResult(status="source_invalidated", evidence=None)
        if snapshot.source_version != event.source_version:
            self._repository.invalidate_source_version_evidence(
                event.tenant_id,
                event.subject_ref,
                event.owner_service,
                event.source_kind,
                event.source_id,
                event.source_version,
                audit_ref=context.audit_ref,
            )
            return EvidenceIngestionResult(status="source_version_changed", evidence=None)
        evidence = self._repository.get_evidence(
            event.tenant_id, event.subject_ref, progress.evidence_id
        )
        if evidence is None or evidence.valid_status != "valid":
            return EvidenceIngestionResult(status="source_invalidated", evidence=None)
        return EvidenceIngestionResult(status="evidence_replayed", evidence=evidence)

    def _record(
        self,
        context: TrustedPersonalContext,
        event: PersonalSourceEvent,
        *,
        history_anchor: int | None = None,
        evidence_status: EvidenceStatus,
        analysis_status: AnalysisStatus,
        status: IngestionStatus,
        evidence_id: str | None = None,
        source: SourceRef | None = None,
        evidence: Evidence | None = None,
        invalidate_source_version: str | None = None,
        invalidate_stale_source_version: str | None = None,
    ) -> EvidenceIngestionResult:
        progress = PersonalEventProgress(
            schema_version="1.0",
            tenant_id=event.tenant_id,
            subject_ref=event.subject_ref,
            owner_service=event.owner_service,
            event_id=event.event_id,
            source_kind=event.source_kind,
            source_id=event.source_id,
            source_version=event.source_version,
            outbox_sequence=event.outbox_sequence,
            subject_sequence=event.subject_sequence,
            evidence_status=evidence_status,
            evidence_id=evidence_id,
            analysis_status=analysis_status,
            consumed_at=self._clock(),
            audit_ref=context.audit_ref,
        )
        if history_anchor is None:
            persisted_evidence = self._repository.commit_source_event_progress(
                progress,
                source=source,
                evidence=evidence,
                invalidate_source_version=invalidate_source_version,
                invalidate_stale_source_version=invalidate_stale_source_version,
            )
        else:
            persisted_evidence = self._repository.commit_history_event_progress(
                progress,
                anchor_outbox_sequence=history_anchor,
                source=source,
                evidence=evidence,
                invalidate_source_version=invalidate_source_version,
                invalidate_stale_source_version=invalidate_stale_source_version,
            )
        return EvidenceIngestionResult(status=status, evidence=persisted_evidence)

    @staticmethod
    def _validate_snapshot_identity(
        event: PersonalSourceEvent, snapshot: PersonalSourceSnapshot
    ) -> None:
        actual = (
            snapshot.tenant_id,
            snapshot.subject_ref,
            snapshot.owner_service,
            snapshot.source_kind,
            snapshot.source_id,
        )
        expected = (
            event.tenant_id,
            event.subject_ref,
            event.owner_service,
            event.source_kind,
            event.source_id,
        )
        if actual != expected:
            raise PersonalAccessDenied("source owner returned a different source identity")


def _result_status(
    evidence_status: str,
) -> IngestionStatus:
    if evidence_status == "registered":
        return "evidence_replayed"
    if evidence_status == "not_applicable":
        return "assistant_not_evidence"
    if evidence_status == "invalidated":
        return "source_invalidated"
    if evidence_status == "source_version_changed":
        return "source_version_changed"
    if evidence_status == "learning_disabled":
        return "learning_disabled"
    return "source_unavailable"


def _require_utc(value: str, field: str) -> None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(parsed):
        raise ValueError(f"{field} must be UTC")


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "EvidenceIngestionResult",
    "EvidenceIngestionService",
    "ExternalSnapshotIngestionResult",
    "ExternalSnapshotIngestionStatus",
    "HISTORY_SCOPE",
    "LEARNING_MODE_SCOPES",
    "OutOfOrderSourceEvent",
    "PersonalHistoryClient",
    "PersonalOutboxClient",
    "PersonalOutboxPosition",
    "PersonalSourceClient",
    "PersonalSourceEvent",
    "PersonalSourceSnapshot",
    "TranscriptOutboxEventView",
    "TranscriptOutboxPositionView",
]
