from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import (
    Evidence,
    MemoryChangeProposal,
    PersonalEventCursor,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.memory import TemporaryNote
from otakuneko_personal.projection import L0ProjectionService
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.memory_repository import MemoryRepository
from otakuneko_personal_infrastructure.repository import PersonalRepository

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"


class FakeCurrentSourceAuthority:
    def __init__(self) -> None:
        self.versions: dict[str, str | None] = {}

    def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        if (source.tenant_id, source.subject_ref) != (context.tenant_id, context.subject_ref):
            return None
        return self.versions.get(source.source_ref_id)


def _fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _setup(tmp_path: Path):
    fixture = _fixture()
    context = TrustedPersonalContext(
        **{**fixture["context"], "scopes": frozenset(fixture["context"]["scopes"])}
    )
    database = SqliteDatabase(tmp_path / "projection.sqlite3")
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
    projection = L0ProjectionService(MemoryRepository(database), source_authority=authority)
    return fixture, context, repository, authority, service, projection


def _proposal(
    fixture: dict[str, Any], *, memory_id: str, operation_key: str
) -> MemoryChangeProposal:
    memory = fixture["memory"]
    return MemoryChangeProposal(
        schema_version="1.0",
        operation="create",
        memory_id=memory_id,
        type_id=memory["type_id"],
        type_version=memory["type_version"],
        payload={"statement": memory["payload"]["statement"]},
        source_refs=tuple(memory["source_refs"]),
        evidence_refs=tuple(memory["evidence_refs"]),
        applicability=memory["applicability"],
        expected_version=0,
        operation_key=operation_key,
    )


def test_l0_rebuild_filters_expired_memory_at_read_time(tmp_path: Path) -> None:
    fixture, context, _, _, service, projection = _setup(tmp_path)
    current_time = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)
    active = _proposal(
        fixture,
        memory_id="60000000-0000-4000-8000-000000000021",
        operation_key="active-memory",
    )
    expired = _proposal(
        fixture,
        memory_id="60000000-0000-4000-8000-000000000022",
        operation_key="expired-note",
    )
    service.apply(
        context,
        replace(
            active,
            validity={
                "valid_until": (current_time + timedelta(hours=1)).isoformat(),
                "validity_basis": "user",
            },
        ),
    )
    service.apply(
        context,
        replace(
            expired,
            validity={
                "fallback_valid_until": (current_time - timedelta(seconds=1)).isoformat(),
                "validity_basis": "default",
            },
        ),
    )
    expired_record = service.repository.get_memory(
        context.tenant_id, context.subject_ref, expired.memory_id
    )
    assert expired_record is not None
    expired_note = TemporaryNote.from_record(expired_record)
    assert expired_note is not None and expired_note.is_expired(current_time)

    result = projection.rebuild(context, now=current_time)

    assert [entry.memory_id for entry in result.entries] == [active.memory_id]
    assert result.entries[0].assertion_origin == "model_inference"


def test_confirmed_memory_conflict_is_preserved_and_removed_from_l0(
    tmp_path: Path,
) -> None:
    fixture, context, repository, authority, service, projection = _setup(tmp_path)
    proposal = _proposal(
        fixture,
        memory_id="60000000-0000-4000-8000-000000000023",
        operation_key="confirmed-memory",
    )
    first = service.apply(context, proposal)
    authorized_context = replace(context, scopes=context.scopes | {"personal.memory.confirm"})
    service.confirm(
        authorized_context,
        proposal.memory_id,
        expected_version=first.memory_version,
        operation_key="confirm-memory",
    )
    current = repository.get_memory(context.tenant_id, context.subject_ref, proposal.memory_id)
    assert current is not None and current.verification_state == "user_confirmed"

    conflict_source = replace(
        SourceRef(**fixture["source"]),
        source_ref_id="30000000-0000-4000-8000-000000000023",
        source_id="conversation-entry-conflict",
        source_version="2",
    )
    conflict_evidence = replace(
        Evidence(**fixture["evidence"]),
        evidence_id="50000000-0000-4000-8000-000000000023",
        source_ref_id=conflict_source.source_ref_id,
        source_span_ref="span-conflict",
        relation="contradict",
    )
    repository.add_source(conflict_source)
    repository.add_evidence(conflict_evidence)
    authority.versions[conflict_source.source_ref_id] = conflict_source.source_version
    service.apply(
        context,
        replace(
            proposal,
            operation="update",
            expected_version=current.version,
            payload={"statement": "A contradictory model replacement."},
            source_refs=(*proposal.source_refs, conflict_source.source_ref_id),
            evidence_refs=(*proposal.evidence_refs, conflict_evidence.evidence_id),
            operation_key="confirmed-memory-conflict",
        ),
    )

    reviewed = repository.get_memory(context.tenant_id, context.subject_ref, proposal.memory_id)
    result = projection.rebuild(context, now=datetime(2026, 11, 17, 12, 0, tzinfo=UTC))

    assert reviewed is not None
    assert reviewed.payload == proposal.payload
    assert reviewed.verification_state == "review_required"
    assert conflict_evidence.evidence_id in reviewed.evidence_refs
    assert proposal.memory_id not in {entry.memory_id for entry in result.entries}


def test_confirmation_with_existing_contradiction_moves_memory_to_review(tmp_path: Path) -> None:
    fixture, context, repository, authority, service, projection = _setup(tmp_path)
    base_proposal = _proposal(
        fixture,
        memory_id="60000000-0000-4000-8000-000000000026",
        operation_key="contradiction-confirmation",
    )
    source = replace(
        SourceRef(**fixture["source"]),
        source_ref_id="30000000-0000-4000-8000-000000000026",
        source_id="contradictory-entry",
        source_version="1",
    )
    evidence = replace(
        Evidence(**fixture["evidence"]),
        evidence_id="50000000-0000-4000-8000-000000000026",
        source_ref_id=source.source_ref_id,
        source_span_ref="contradictory-span",
        relation="contradict",
    )
    repository.add_source(source)
    repository.add_evidence(evidence)
    authority.versions[source.source_ref_id] = source.source_version
    proposal = replace(
        base_proposal,
        source_refs=(*base_proposal.source_refs, source.source_ref_id),
        evidence_refs=(*base_proposal.evidence_refs, evidence.evidence_id),
    )
    receipt = service.apply(context, proposal)
    authorized_context = replace(context, scopes=context.scopes | {"personal.memory.confirm"})

    service.confirm(
        authorized_context,
        proposal.memory_id,
        expected_version=receipt.memory_version,
        operation_key="confirm-with-contradiction",
    )

    current = repository.get_memory(context.tenant_id, context.subject_ref, proposal.memory_id)
    result = projection.rebuild(context, now=datetime(2026, 11, 17, 12, 0, tzinfo=UTC))
    assert current is not None and current.verification_state == "review_required"
    assert proposal.memory_id not in {entry.memory_id for entry in result.entries}


def test_l0_rebuild_does_not_advance_evidence_progress(tmp_path: Path) -> None:
    fixture, context, repository, _, service, projection = _setup(tmp_path)
    cursor = PersonalEventCursor(
        tenant_id=context.tenant_id,
        subject_ref=context.subject_ref,
        owner_service="session",
        last_outbox_sequence=1,
        last_subject_sequence=1,
        last_event_id="80000000-0000-4000-8000-000000000021",
        updated_at="2026-11-17T11:00:00Z",
        audit_ref=context.audit_ref,
    )
    repository.initialize_source_event_cursor(cursor)
    service.apply(
        context,
        _proposal(
            fixture,
            memory_id="60000000-0000-4000-8000-000000000024",
            operation_key="projection-progress",
        ),
    )

    before = repository.get_source_event_cursor(context.tenant_id, context.subject_ref, "session")
    projection.rebuild(context, now=datetime(2026, 11, 17, 12, 0, tzinfo=UTC))
    after = repository.get_source_event_cursor(context.tenant_id, context.subject_ref, "session")

    assert before == after == cursor


def test_l0_revalidates_source_owner_access_and_version(tmp_path: Path) -> None:
    fixture, context, _, authority, service, projection = _setup(tmp_path)
    proposal = _proposal(
        fixture,
        memory_id="60000000-0000-4000-8000-000000000025",
        operation_key="source-authority-projection",
    )
    service.apply(context, proposal)
    authority.versions[proposal.source_refs[0]] = "newer-version"

    result = projection.rebuild(context, now=datetime(2026, 11, 17, 12, 0, tzinfo=UTC))

    assert proposal.memory_id not in {entry.memory_id for entry in result.entries}
