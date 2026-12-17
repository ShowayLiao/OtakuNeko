from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from otakuneko_infrastructure.database import PostgresDatabase, SqliteDatabase
from otakuneko_personal.contracts import (
    Evidence,
    MemoryChangeProposal,
    MemoryRecord,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_personal.retrieval import (
    EvidenceSearchPage,
    PersonalRetrievalService,
    TranscriptMessageHit,
    TranscriptMessageSearchPage,
)
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.repository import PersonalRepository

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "personal_memory_p1_v1.json"


def _fixture() -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(FIXTURE_PATH.read_text(encoding="utf-8")))


def _context(*, delegated: bool = False) -> TrustedPersonalContext:
    value = _fixture()["context"]
    return TrustedPersonalContext(
        **{
            **value,
            "actor_ref": value["subject_ref"] if not delegated else "delegate-1",
            "scopes": frozenset((*value["scopes"], "personal.memory.search", "session:read")),
            "delegation_ref": "grant-1" if delegated else None,
        }
    )


def _record(memory_id: str | None = None) -> MemoryRecord:
    value = _fixture()["memory"]
    if memory_id is not None:
        value = {**value, "memory_id": memory_id}
    return MemoryRecord(**value)


def _source() -> SourceRef:
    return SourceRef(**_fixture()["source"])


def _evidence(*, evidence_id: str | None = None, status: str = "valid") -> Evidence:
    value = _fixture()["evidence"]
    value = {
        **value,
        "excerpt_or_digest": "The user prefers concise summaries.",
        "valid_status": status,
    }
    if evidence_id is not None:
        value["evidence_id"] = evidence_id
    return Evidence(**value)


class FakeAccessAuthority:
    def __init__(self, *, valid_delegations: set[str] | None = None) -> None:
        self.valid_delegations = valid_delegations or set()
        self.checks = 0

    def ensure_current(self, context: TrustedPersonalContext, scope: str) -> None:
        self.checks += 1
        if context.delegation_ref and context.delegation_ref not in self.valid_delegations:
            raise PersonalAccessDenied("delegation is no longer current")


class FakeSourceAuthority:
    def __init__(self, sources: tuple[SourceRef, ...]) -> None:
        self.versions = {source.source_ref_id: source.source_version for source in sources}
        self.checks: list[str] = []

    def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        self.checks.append(source.source_ref_id)
        if (source.tenant_id, source.subject_ref) != (context.tenant_id, context.subject_ref):
            return None
        return self.versions.get(source.source_ref_id)


class FakeReader:
    def __init__(self, records: tuple[MemoryRecord, ...], sources: tuple[SourceRef, ...]) -> None:
        self.records = records
        self.sources = {source.source_ref_id: source for source in sources}
        self.evidence: dict[str, Evidence] = {}
        self.evidence_status: dict[str, str] = {}
        self.bounded_limits: list[int] = []
        self.search_limits: list[int] = []

    def list_l1(self, tenant_id: str, subject_ref: str) -> tuple[MemoryRecord, ...]:
        return tuple(
            row
            for row in self.records
            if (row.tenant_id, row.subject_ref) == (tenant_id, subject_ref)
        )

    def list_l1_bounded(
        self, tenant_id: str, subject_ref: str, *, limit: int
    ) -> tuple[MemoryRecord, ...]:
        self.bounded_limits.append(limit)
        return self.list_l1(tenant_id, subject_ref)[:limit]

    def search_l1(
        self, tenant_id: str, subject_ref: str, keywords: tuple[str, ...], *, limit: int
    ) -> tuple[MemoryRecord, ...]:
        self.search_limits.append(limit)
        rows = self.list_l1(tenant_id, subject_ref)
        return tuple(
            row
            for row in rows
            if all(
                keyword.casefold() in json.dumps(row.payload, ensure_ascii=False).casefold()
                for keyword in keywords
            )
        )[:limit]

    def get_l1(self, tenant_id: str, subject_ref: str, memory_id: str) -> MemoryRecord | None:
        return next(
            (r for r in self.list_l1(tenant_id, subject_ref) if r.memory_id == memory_id), None
        )

    def evidence_statuses(
        self, tenant_id: str, subject_ref: str, evidence_refs: tuple[str, ...]
    ) -> dict[str, str]:
        return {
            evidence_id: status
            for evidence_id, status in self.evidence_status.items()
            if evidence_id in evidence_refs
        }

    def sources_by_ids(
        self, tenant_id: str, subject_ref: str, source_ref_ids: tuple[str, ...]
    ) -> dict[str, SourceRef]:
        return {
            source_id: source
            for source_id, source in self.sources.items()
            if source_id in source_ref_ids
            and (source.tenant_id, source.subject_ref) == (tenant_id, subject_ref)
        }

    def is_forgotten_source_span(
        self, tenant_id: str, subject_ref: str, source_ref_id: str, source_span_ref: str
    ) -> bool:
        return False


class FakeEvidenceStore:
    def __init__(self, rows: tuple[Evidence, ...]) -> None:
        self.rows = {row.evidence_id: row for row in rows}
        self.writes = 0
        self.search_calls = 0
        self.scanned_evidence = 0

    def search_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        keywords: tuple[str, ...],
        *,
        after: tuple[str, str] | None,
        limit: int,
    ) -> EvidenceSearchPage:
        self.search_calls += 1
        rows = [
            row
            for row in self.rows.values()
            if (row.tenant_id, row.subject_ref) == (tenant_id, subject_ref)
            and all(term.casefold() in row.excerpt_or_digest.casefold() for term in keywords)
        ]
        rows.sort(key=lambda row: row.evidence_id)
        rows.sort(key=lambda row: row.registered_at, reverse=True)
        if after is not None:
            rows = [
                row
                for row in rows
                if row.registered_at < after[0]
                or (row.registered_at == after[0] and row.evidence_id > after[1])
            ]
        has_more = len(rows) > limit
        items = tuple(rows[:limit])
        self.scanned_evidence += len(items)
        cursor = (items[-1].registered_at, items[-1].evidence_id) if has_more else None
        return EvidenceSearchPage(items, cursor)

    def get_evidence(self, tenant_id: str, subject_ref: str, evidence_id: str) -> Evidence | None:
        row = self.rows.get(evidence_id)
        return row if row and (row.tenant_id, row.subject_ref) == (tenant_id, subject_ref) else None


class FakeTranscript:
    def __init__(
        self, hits: tuple[TranscriptMessageHit, ...] = (), *, truncated: bool = False
    ) -> None:
        self.hits = hits
        self.truncated = truncated
        self.writes = 0
        self.current_versions: dict[str, str] = {}

    async def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        return self.current_versions.get(source.source_ref_id, source.source_version)

    async def search_authorized_messages(
        self,
        context: TrustedPersonalContext,
        keywords: tuple[str, ...],
        *,
        limit: int,
    ) -> TranscriptMessageSearchPage:
        hits = tuple(
            hit
            for hit in self.hits
            if all(term.casefold() in hit.text.casefold() for term in keywords)
        )
        return TranscriptMessageSearchPage(
            hits[:limit], truncated=self.truncated or len(hits) > limit
        )

    async def read_authorized_message(
        self, context: TrustedPersonalContext, session_id: str, entry_id: str
    ) -> TranscriptMessageHit | None:
        return next(
            (hit for hit in self.hits if (hit.session_id, hit.entry_id) == (session_id, entry_id)),
            None,
        )

    async def read_authorized_source(
        self, context: TrustedPersonalContext, source: SourceRef, span_ref: str
    ) -> TranscriptMessageHit | None:
        return next(
            (
                hit
                for hit in self.hits
                if hit.entry_id == span_ref and hit.source_version == source.source_version
            ),
            None,
        )


def _service(
    records: tuple[MemoryRecord, ...] = (),
    *,
    sources: tuple[SourceRef, ...] | None = None,
    evidence: tuple[Evidence, ...] | None = None,
    transcript: FakeTranscript | None = None,
    access: FakeAccessAuthority | None = None,
    source_authority: FakeSourceAuthority | None = None,
) -> tuple[
    PersonalRetrievalService,
    FakeReader,
    FakeEvidenceStore,
    FakeAccessAuthority,
    FakeSourceAuthority,
]:
    actual_sources = sources if sources is not None else ((_source(),) if records else ())
    actual_evidence = evidence if evidence is not None else ((_evidence(),) if records else ())
    reader = FakeReader(records, actual_sources)
    for row in actual_evidence:
        reader.evidence[row.evidence_id] = row
        reader.evidence_status[row.evidence_id] = row.valid_status
    evidence_store = FakeEvidenceStore(actual_evidence)
    actual_access = access or FakeAccessAuthority()
    actual_source_authority = source_authority or FakeSourceAuthority(actual_sources)
    service = PersonalRetrievalService(
        reader,
        evidence_store,
        transcript,
        access_authority=actual_access,
        source_authority=actual_source_authority,
    )
    return service, reader, evidence_store, actual_access, actual_source_authority


def seed_personal_memory(
    database: PostgresDatabase | SqliteDatabase,
    *,
    operation_key: str,
) -> tuple[TrustedPersonalContext, MemoryChangeProposal]:
    fixture = _fixture()
    context = _context()
    repository = PersonalRepository(database)
    repository.migrate()
    source = SourceRef(**fixture["source"])
    repository.add_source(source)
    repository.add_evidence(Evidence(**fixture["evidence"]))
    service = PersonalMemoryService(
        repository,
        PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
        source_authority=FakeSourceAuthority((source,)),
    )
    service.register_builtin_types(context)
    memory = fixture["memory"]
    proposal = MemoryChangeProposal(
        schema_version="1.0",
        operation="create",
        memory_id=memory["memory_id"],
        type_id=memory["type_id"],
        type_version=memory["type_version"],
        payload=memory["payload"],
        source_refs=tuple(memory["source_refs"]),
        evidence_refs=tuple(memory["evidence_refs"]),
        applicability=memory["applicability"],
        expected_version=0,
        operation_key=operation_key,
    )
    service.apply(context, proposal)
    return context, proposal
