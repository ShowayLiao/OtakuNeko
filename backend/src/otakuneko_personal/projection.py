from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

from otakuneko_personal.contracts import MemoryRecord, SourceRef, TrustedPersonalContext
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_personal.memory import TemporaryNote
from otakuneko_personal.ports import MemoryProjectionReader
from otakuneko_personal.proposals import CurrentSourceAuthority


@dataclass(frozen=True, slots=True)
class L0MemoryEntry:
    memory_id: str
    memory_version: int
    type_id: str
    payload: dict[str, Any]
    assertion_origin: Literal["user_statement", "model_inference"]
    verification_state: Literal["unverified", "user_confirmed"]
    source_refs: tuple[str, ...]
    evidence_refs: tuple[str, ...]

    @classmethod
    def from_record(cls, record: MemoryRecord) -> L0MemoryEntry:
        return cls(
            memory_id=record.memory_id,
            memory_version=record.version,
            type_id=record.type_id,
            payload=dict(record.payload),
            assertion_origin=cast(
                Literal["user_statement", "model_inference"], record.assertion_origin
            ),
            verification_state=cast(
                Literal["unverified", "user_confirmed"], record.verification_state
            ),
            source_refs=record.source_refs,
            evidence_refs=record.evidence_refs,
        )


@dataclass(frozen=True, slots=True)
class L0Projection:
    schema_version: str
    tenant_id: str
    subject_ref: str
    rebuilt_at: str
    entries: tuple[L0MemoryEntry, ...]


class L0ProjectionService:
    """Build a read-only, rebuildable projection from currently valid L1 records."""

    def __init__(
        self,
        repository: MemoryProjectionReader,
        *,
        source_authority: CurrentSourceAuthority | None = None,
    ) -> None:
        self._repository = repository
        self._source_authority = source_authority

    def rebuild(
        self, context: TrustedPersonalContext, *, now: datetime | None = None
    ) -> L0Projection:
        if not isinstance(context, TrustedPersonalContext):
            raise TypeError("L0 projection requires a trusted Personal context")
        if "personal.memory.read" not in context.scopes:
            raise PersonalAccessDenied("missing required scope personal.memory.read")
        current_time = now or datetime.now(UTC)
        if current_time.tzinfo is None or current_time.utcoffset() != UTC.utcoffset(current_time):
            raise ValueError("projection time must be UTC")

        records = self._repository.list_l1(context.tenant_id, context.subject_ref)
        evidence_refs = tuple(
            dict.fromkeys(evidence_id for record in records for evidence_id in record.evidence_refs)
        )
        evidence_statuses = self._repository.evidence_statuses(
            context.tenant_id, context.subject_ref, evidence_refs
        )
        source_refs = tuple(
            dict.fromkeys(source_id for record in records for source_id in record.source_refs)
        )
        sources = self._repository.sources_by_ids(
            context.tenant_id, context.subject_ref, source_refs
        )
        entries = tuple(
            L0MemoryEntry.from_record(record)
            for record in records
            if _eligible(
                record,
                evidence_statuses,
                sources,
                self._source_authority,
                context,
                current_time,
            )
        )
        return L0Projection(
            schema_version="1.0",
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            rebuilt_at=current_time.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            entries=entries,
        )


def _eligible(
    record: MemoryRecord,
    evidence_statuses: dict[str, str],
    sources: dict[str, SourceRef],
    source_authority: CurrentSourceAuthority | None,
    context: TrustedPersonalContext,
    now: datetime,
) -> bool:
    if (
        record.status != "active"
        or record.verification_state not in {"unverified", "user_confirmed"}
        or record.assertion_origin not in {"user_statement", "model_inference"}
    ):
        return False
    temporary_note = TemporaryNote.from_record(record)
    if temporary_note is not None and temporary_note.is_expired(now):
        return False
    if record.source_refs and source_authority is None:
        return False
    for source_ref_id in record.source_refs:
        source = sources.get(source_ref_id)
        if source is None or source_authority is None:
            return False
        current_version = source_authority.current_source_version(context, source)
        if current_version != source.source_version:
            return False
    return all(
        evidence_statuses.get(evidence_id) == "valid" for evidence_id in record.evidence_refs
    )
