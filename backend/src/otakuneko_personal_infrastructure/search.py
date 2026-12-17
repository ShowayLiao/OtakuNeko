"""Bounded database-backed reads for Personal retrieval and evidence search."""

from __future__ import annotations

from otakuneko_infrastructure.database import PostgresDatabase, SqliteDatabase
from otakuneko_personal.contracts import Evidence, MemoryRecord, SourceRef
from otakuneko_personal.retrieval import EvidenceSearchPage
from otakuneko_personal_infrastructure.memory_repository import MemoryRepository
from otakuneko_personal_infrastructure.repository import PersonalRepository


class PersonalSearchStore:
    """Expose tenant-scoped, SQL-limited search and reference reads."""

    def __init__(self, database: SqliteDatabase | PostgresDatabase) -> None:
        self._memory = MemoryRepository(database)
        self._personal = PersonalRepository(database)

    def list_l1(self, tenant_id: str, subject_ref: str) -> tuple[MemoryRecord, ...]:
        return self._memory.list_l1(tenant_id, subject_ref)

    def list_l1_bounded(
        self, tenant_id: str, subject_ref: str, *, limit: int
    ) -> tuple[MemoryRecord, ...]:
        return self._memory.list_l1_bounded(tenant_id, subject_ref, limit=limit)

    def search_l1(
        self,
        tenant_id: str,
        subject_ref: str,
        keywords: tuple[str, ...],
        *,
        limit: int,
    ) -> tuple[MemoryRecord, ...]:
        return self._memory.search_l1(tenant_id, subject_ref, keywords, limit=limit)

    def get_l1(self, tenant_id: str, subject_ref: str, memory_id: str) -> MemoryRecord | None:
        return self._memory.get_l1(tenant_id, subject_ref, memory_id)

    def evidence_statuses(
        self, tenant_id: str, subject_ref: str, evidence_refs: tuple[str, ...]
    ) -> dict[str, str]:
        return self._memory.evidence_statuses(tenant_id, subject_ref, evidence_refs)

    def sources_by_ids(
        self, tenant_id: str, subject_ref: str, source_ref_ids: tuple[str, ...]
    ) -> dict[str, SourceRef]:
        return self._memory.sources_by_ids(tenant_id, subject_ref, source_ref_ids)

    def search_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        keywords: tuple[str, ...],
        *,
        after: tuple[str, str] | None,
        limit: int,
    ) -> EvidenceSearchPage:
        return self._personal.search_evidence(
            tenant_id, subject_ref, keywords, after=after, limit=limit
        )

    def get_evidence(self, tenant_id: str, subject_ref: str, evidence_id: str) -> Evidence | None:
        return self._personal.get_evidence(tenant_id, subject_ref, evidence_id)

    def is_forgotten_source_span(
        self, tenant_id: str, subject_ref: str, source_ref_id: str, source_span_ref: str
    ) -> bool:
        return self._personal.is_forgotten_source_span(
            tenant_id, subject_ref, source_ref_id, source_span_ref
        )


__all__ = ["PersonalSearchStore"]
