"""Support helpers for Personal-P6 effective Forget / source revocation tests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

from tests.backend.personal_retrieval_support import (
    FakeAccessAuthority,
    FakeSourceAuthority,
    _context,
    _evidence,
    _fixture,
    _source,
)

from otakuneko_infrastructure.database import PostgresDatabase, SqliteDatabase
from otakuneko_personal.contracts import (
    Evidence,
    ForgetRequest,
    MemoryChangeProposal,
    MemoryRecord,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.forget import PersonalForgetService
from otakuneko_personal.ingestion import PersonalSourceEvent, PersonalSourceSnapshot
from otakuneko_personal.projection import L0ProjectionService
from otakuneko_personal.retrieval import PersonalRetrievalService
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.memory_repository import MemoryRepository
from otakuneko_personal_infrastructure.repository import PersonalRepository

FORGET_SCOPE = "personal.memory.forget"
LEARNING_SCOPE = "personal.learning.incremental"


@dataclass(frozen=True)
class ForgetSetup:
    database: SqliteDatabase | PostgresDatabase
    context: TrustedPersonalContext
    repository: PersonalRepository
    source: SourceRef
    evidence: Evidence
    memory: MemoryRecord
    forget: PersonalForgetService


def seed(
    database: SqliteDatabase | PostgresDatabase,
    *,
    operation_key: str = "forget-seed-001",
) -> ForgetSetup:
    fixture = _fixture()
    context = _context()
    repository = PersonalRepository(database)
    repository.migrate()
    source = _source()
    evidence = _evidence()
    repository.add_source(source)
    repository.add_evidence(evidence)
    service = PersonalMemoryService(
        repository,
        PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
        source_authority=FakeSourceAuthority((source,)),
    )
    service.register_builtin_types(context)
    value: dict[str, Any] = fixture["memory"]
    proposal = MemoryChangeProposal(
        schema_version="1.0",
        operation="create",
        memory_id=value["memory_id"],
        type_id=value["type_id"],
        type_version=value["type_version"],
        payload=value["payload"],
        source_refs=tuple(value["source_refs"]),
        evidence_refs=tuple(value["evidence_refs"]),
        applicability=value["applicability"],
        expected_version=0,
        operation_key=operation_key,
    )
    service.apply(context, proposal)
    memory = repository.get_memory(context.tenant_id, context.subject_ref, str(value["memory_id"]))
    assert memory is not None
    return ForgetSetup(
        database=database,
        context=context,
        repository=repository,
        source=source,
        evidence=evidence,
        memory=memory,
        forget=PersonalForgetService(repository),
    )


def retrieval(
    setup: ForgetSetup,
    *,
    transcript: Any = None,
) -> PersonalRetrievalService:
    store = MemoryRepository(setup.database)
    return PersonalRetrievalService(
        store,
        store,
        transcript,
        access_authority=FakeAccessAuthority(),
        source_authority=FakeSourceAuthority((setup.source,)),
    )


def projection(setup: ForgetSetup) -> L0ProjectionService:
    return L0ProjectionService(
        MemoryRepository(setup.database),
        source_authority=FakeSourceAuthority((setup.source,)),
    )


def request(
    target_kind: str,
    target_id: str,
    *,
    operation_key: str,
    source_span_ref: str | None = None,
    type_version: int | None = None,
    constraint_id: str | None = None,
) -> ForgetRequest:
    return ForgetRequest(
        schema_version="1.0",
        target_kind=target_kind,  # type: ignore[arg-type]
        target_id=target_id,
        operation_key=operation_key,
        source_span_ref=source_span_ref,
        type_version=type_version,
        constraint_id=constraint_id,
    )


def event(
    source: SourceRef,
    *,
    event_id: str,
    outbox_sequence: int = 1,
    subject_sequence: int = 1,
    source_version: str = "2",
    source_id: str | None = None,
) -> PersonalSourceEvent:
    return PersonalSourceEvent(
        event_id=event_id,
        event_type="conversation.message_committed",
        outbox_sequence=outbox_sequence,
        subject_sequence=subject_sequence,
        tenant_id=source.tenant_id,
        subject_ref=source.subject_ref,
        owner_service=source.owner_service,
        source_kind=source.source_kind,
        source_id=source_id or source.source_id,
        source_version=source_version,
        committed_at="2026-11-02T00:00:00Z",
    )


class FakeIngestionSource:
    """Source client for the ingestion no-relearn guard (guard runs before reads)."""

    def __init__(self, *, source_version: str = "2") -> None:
        self.source_version = source_version
        self.reads = 0

    def verify_event(self, event: PersonalSourceEvent, context: TrustedPersonalContext) -> bool:
        return True

    def read_current(
        self, event: PersonalSourceEvent, context: TrustedPersonalContext
    ) -> PersonalSourceSnapshot:
        self.reads += 1
        return PersonalSourceSnapshot(
            tenant_id=event.tenant_id,
            subject_ref=event.subject_ref,
            owner_service=event.owner_service,
            source_kind=event.source_kind,
            source_id=event.source_id,
            source_version=event.source_version,
            access_scope=LEARNING_SCOPE,
            committed=True,
            role="user",
            content_digest="sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            occurred_at="2026-11-02T00:00:00Z",
            updated_at="2026-11-02T00:00:00Z",
            invalidated=False,
        )


def cast_snapshot(value: object) -> PersonalSourceSnapshot:
    return cast(PersonalSourceSnapshot, value)
