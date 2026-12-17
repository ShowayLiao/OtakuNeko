from __future__ import annotations

from otakuneko_infrastructure.database import PostgresDatabase, SqlExecutor, SqliteDatabase
from otakuneko_personal.contracts import Evidence, MemoryRecord, SourceRef
from otakuneko_personal.retrieval import EvidenceSearchPage
from otakuneko_personal_infrastructure.repository import PersonalRepository


class MemoryRepository:
    """Read current L1 records and evidence validity for deterministic L0 rebuilds."""

    def __init__(self, database: SqliteDatabase | PostgresDatabase) -> None:
        self._database = database
        self._personal = PersonalRepository(database)

    def list_l1(self, tenant_id: str, subject_ref: str) -> tuple[MemoryRecord, ...]:
        return self._personal.list_memories(tenant_id, subject_ref)

    def list_l1_bounded(
        self, tenant_id: str, subject_ref: str, *, limit: int
    ) -> tuple[MemoryRecord, ...]:
        return self._personal.list_memories(tenant_id, subject_ref, limit=limit)

    def search_l1(
        self,
        tenant_id: str,
        subject_ref: str,
        keywords: tuple[str, ...],
        *,
        limit: int,
    ) -> tuple[MemoryRecord, ...]:
        return self._personal.search_memories(tenant_id, subject_ref, keywords, limit=limit)

    def get_l1(self, tenant_id: str, subject_ref: str, memory_id: str) -> MemoryRecord | None:
        return self._personal.get_memory(tenant_id, subject_ref, memory_id)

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

    def evidence_statuses(
        self, tenant_id: str, subject_ref: str, evidence_refs: tuple[str, ...]
    ) -> dict[str, str]:
        if not evidence_refs:
            return {}
        with self._database.transaction() as executor:
            return _evidence_statuses(executor, tenant_id, subject_ref, evidence_refs)

    def sources_by_ids(
        self, tenant_id: str, subject_ref: str, source_ref_ids: tuple[str, ...]
    ) -> dict[str, SourceRef]:
        return {
            source.source_ref_id: source
            for source in self._personal.list_sources(tenant_id, subject_ref, source_ref_ids)
        }

    def is_forgotten_source_span(
        self, tenant_id: str, subject_ref: str, source_ref_id: str, source_span_ref: str
    ) -> bool:
        return self._personal.is_forgotten_source_span(
            tenant_id, subject_ref, source_ref_id, source_span_ref
        )


def _evidence_statuses(
    executor: SqlExecutor,
    tenant_id: str,
    subject_ref: str,
    evidence_refs: tuple[str, ...],
) -> dict[str, str]:
    result: dict[str, str] = {}
    for offset in range(0, len(evidence_refs), 500):
        batch = evidence_refs[offset : offset + 500]
        placeholders = ",".join("?" for _ in batch)
        rows = executor.execute(
            "SELECT evidence_id,valid_status FROM personal_evidence "
            "WHERE tenant_id=? AND subject_ref=? AND evidence_id IN "
            f"({placeholders})",
            (
                executor.id_value(tenant_id),
                executor.id_value(subject_ref),
                *(executor.id_value(evidence_id) for evidence_id in batch),
            ),
        ).fetchall()
        result.update({str(row["evidence_id"]): str(row["valid_status"]) for row in rows})
    return result
