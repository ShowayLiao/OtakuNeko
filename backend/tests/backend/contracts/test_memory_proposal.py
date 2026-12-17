from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from otakuneko_infrastructure.database import PostgresDatabase, SqliteDatabase
from otakuneko_personal.contracts import (
    Evidence,
    MemoryChangeProposal,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import (
    IdempotencyConflict,
    InvalidPersonalPayload,
    PersonalAccessDenied,
    SourceConflict,
    VersionConflict,
)
from otakuneko_personal.memory import InterestHypothesis
from otakuneko_personal.projection import L0ProjectionService
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.memory_repository import MemoryRepository
from otakuneko_personal_infrastructure.repository import PersonalRepository

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"


class FakeCurrentSourceAuthority:
    def __init__(self) -> None:
        self.versions: dict[str, str] = {}
        self.denied: set[str] = set()

    def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        del context
        if source.source_ref_id in self.denied:
            return None
        return self.versions.get(source.source_ref_id)


def _fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _context(fixture: dict[str, Any]) -> TrustedPersonalContext:
    return TrustedPersonalContext(
        **{**fixture["context"], "scopes": frozenset(fixture["context"]["scopes"])}
    )


def _proposal(fixture: dict[str, Any], **changes: Any) -> MemoryChangeProposal:
    memory = fixture["memory"]
    values = {
        "schema_version": "1.0",
        "operation": "create",
        "memory_id": memory["memory_id"],
        "type_id": memory["type_id"],
        "type_version": memory["type_version"],
        "payload": memory["payload"],
        "source_refs": tuple(memory["source_refs"]),
        "evidence_refs": tuple(memory["evidence_refs"]),
        "applicability": memory["applicability"],
        "expected_version": 0,
        "operation_key": "p3-memory-create",
    }
    return MemoryChangeProposal(**(values | changes))


def _setup(database: SqliteDatabase | PostgresDatabase):
    fixture = _fixture()
    context = _context(fixture)
    repository = PersonalRepository(database)
    repository.migrate()
    source = SourceRef(**fixture["source"])
    evidence = Evidence(**fixture["evidence"])
    repository.add_source(source)
    repository.add_evidence(evidence)
    authority = FakeCurrentSourceAuthority()
    authority.versions[source.source_ref_id] = source.source_version
    service = PersonalMemoryService(
        repository,
        PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
        source_authority=authority,
    )
    service.register_builtin_types(context)
    return fixture, context, repository, authority, service


def test_receipt_binds_accepted_evidence_and_replays_idempotently(tmp_path: Path) -> None:
    fixture = _fixture()
    _, context, repository, _, service = _setup(SqliteDatabase(tmp_path / "memory.sqlite3"))
    proposal = _proposal(fixture)

    receipt = service.apply(context, proposal)
    replay = service.apply(context, proposal)

    assert replay == receipt
    assert receipt.evidence_refs == proposal.evidence_refs
    assert receipt.memory_version == 1
    with pytest.raises(IdempotencyConflict):
        service.apply(context, replace(proposal, payload={"statement": "Different claim."}))


def test_memory_id_must_be_valid_for_both_business_databases() -> None:
    with pytest.raises(ValueError, match="memory_id"):
        _proposal(_fixture(), memory_id="not-a-uuid")


def test_memory_write_replays_receipt_after_source_access_is_revoked(tmp_path: Path) -> None:
    fixture = _fixture()
    _, context, _, authority, service = _setup(SqliteDatabase(tmp_path / "revoked-replay.sqlite3"))
    proposal = _proposal(fixture)

    receipt = service.apply(context, proposal)
    authority.denied.add(fixture["source"]["source_ref_id"])

    assert service.apply(context, proposal) == receipt
    with pytest.raises(IdempotencyConflict):
        service.apply(context, replace(proposal, payload={"statement": "Different claim."}))


def test_confirm_replays_receipt_after_cas_advances(tmp_path: Path) -> None:
    fixture = _fixture()
    _, context, _, _, service = _setup(SqliteDatabase(tmp_path / "confirm-replay.sqlite3"))
    proposal = _proposal(fixture)
    created = service.apply(context, proposal)
    confirmer = replace(
        context,
        scopes=context.scopes | {"personal.memory.confirm"},
    )

    receipt = service.confirm(
        confirmer,
        proposal.memory_id,
        expected_version=created.memory_version,
        operation_key="confirm-replay",
    )

    assert (
        service.confirm(
            confirmer,
            proposal.memory_id,
            expected_version=created.memory_version,
            operation_key="confirm-replay",
        )
        == receipt
    )
    with pytest.raises(IdempotencyConflict):
        service.confirm(
            confirmer,
            proposal.memory_id,
            expected_version=receipt.memory_version,
            operation_key="confirm-replay",
        )


def test_interest_confidence_only_changes_with_a_new_evidence_set(
    tmp_path: Path,
) -> None:
    fixture, context, repository, authority, service = _setup(
        SqliteDatabase(tmp_path / "interest.sqlite3")
    )
    original = _proposal(
        fixture,
        memory_id="60000000-0000-4000-8000-000000000011",
        type_id="interest_hypothesis",
        payload={"topic": "space", "confidence_level": "低", "evidence_set_version": 1},
        operation_key="interest-create",
    )
    created = service.apply(context, original)

    with pytest.raises(InvalidPersonalPayload, match="evidence set"):
        service.apply(
            context,
            replace(
                original,
                operation="update",
                expected_version=created.memory_version,
                payload={"topic": "space", "confidence_level": "中", "evidence_set_version": 1},
                operation_key="interest-confidence-without-evidence",
            ),
        )

    other_source = replace(
        SourceRef(**fixture["source"]),
        source_ref_id="30000000-0000-4000-8000-000000000011",
        source_id="conversation-entry-2",
        source_version="2",
    )
    other_evidence = replace(
        Evidence(**fixture["evidence"]),
        evidence_id="50000000-0000-4000-8000-000000000011",
        source_ref_id=other_source.source_ref_id,
        source_span_ref="span-2",
    )
    repository.add_source(other_source)
    repository.add_evidence(other_evidence)
    authority.versions[other_source.source_ref_id] = other_source.source_version

    updated = service.apply(
        context,
        replace(
            original,
            operation="update",
            expected_version=created.memory_version,
            source_refs=(*original.source_refs, other_source.source_ref_id),
            evidence_refs=(*original.evidence_refs, other_evidence.evidence_id),
            payload={"topic": "space", "confidence_level": "中", "evidence_set_version": 2},
            operation_key="interest-confidence-with-new-evidence",
        ),
    )
    stored = repository.get_memory(context.tenant_id, context.subject_ref, original.memory_id)

    assert updated.memory_version == 2
    assert stored is not None
    assert stored.payload["confidence_level"] == "中"
    assert stored.payload["evidence_set_version"] == 2
    assert InterestHypothesis.from_record(stored).user_confirmation_state == "unverified"


def test_personal_memory_migrations_add_matching_p3_state() -> None:
    backend_root = Path(__file__).parents[3]
    sqlite = (
        backend_root / "migrations" / "sqlite" / "0010_personal_memory_proposals.sql"
    ).read_text(encoding="utf-8")
    postgres = (
        backend_root / "migrations" / "postgresql" / "0009_personal_memory_proposals.sql"
    ).read_text(encoding="utf-8")

    for column in ("assertion_origin", "validity_json", "evidence_refs_json"):
        assert column in sqlite
        assert column in postgres


def test_personal_p3_postgresql_contract(isolated_postgres_repository_set) -> None:
    fixture, context, repository, authority, service = _setup(
        isolated_postgres_repository_set.database
    )
    proposal = _proposal(fixture, operation_key="p3-postgres-memory")

    receipt = service.apply(context, proposal)
    assert service.apply(context, proposal) == receipt
    assert receipt.evidence_refs == proposal.evidence_refs
    with pytest.raises(IdempotencyConflict):
        service.apply(context, replace(proposal, payload={"statement": "Conflicting claim."}))
    with pytest.raises(VersionConflict):
        service.apply(
            context,
            replace(
                proposal,
                operation="update",
                expected_version=0,
                operation_key="p3-postgres-stale-cas",
            ),
        )
    stored = repository.get_memory(context.tenant_id, context.subject_ref, proposal.memory_id)
    assert stored is not None and stored.version == 1

    now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
    expired_proposal = replace(
        _proposal(
            fixture,
            memory_id="60000000-0000-4000-8000-000000000052",
            operation_key="p3-postgres-expired-note",
        ),
        validity={
            "valid_until": "2026-11-18T11:59:59Z",
            "validity_basis": "user",
        },
    )
    service.apply(context, expired_proposal)
    projection = L0ProjectionService(
        MemoryRepository(repository.database), source_authority=authority
    )
    projected_ids = {entry.memory_id for entry in projection.rebuild(context, now=now).entries}

    assert proposal.memory_id in projected_ids
    assert expired_proposal.memory_id not in projected_ids


def test_current_source_owner_must_authorize_the_exact_source_version(
    tmp_path: Path,
) -> None:
    fixture, context, _, authority, service = _setup(SqliteDatabase(tmp_path / "authority.sqlite3"))
    proposal = _proposal(fixture)
    source = SourceRef(**fixture["source"])

    authority.denied.add(source.source_ref_id)
    with pytest.raises(PersonalAccessDenied, match="source owner"):
        service.apply(context, proposal)

    authority.denied.clear()
    authority.versions[source.source_ref_id] = "newer-version"
    with pytest.raises(SourceConflict, match="source version"):
        service.apply(context, proposal)


def test_projection_repository_uses_the_selected_business_database(tmp_path: Path) -> None:
    database = SqliteDatabase(tmp_path / "projection.sqlite3")
    _, context, repository, _, service = _setup(database)
    service.apply(context, _proposal(_fixture()))

    records = MemoryRepository(database).list_l1(context.tenant_id, context.subject_ref)

    assert len(records) == 1
    assert records[0].assertion_origin == "model_inference"
