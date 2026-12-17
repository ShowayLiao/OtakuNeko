"""Personal-P6 effective Forget contract tests (SQLite + PostgreSQL)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import tests.backend.personal_p5_support as p5
from tests.backend.personal_forget_support import (
    FakeIngestionSource,
    event,
    projection,
    request,
    retrieval,
    seed,
)
from tests.backend.personal_retrieval_support import FakeSourceAuthority, _fixture

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import MemoryChangeProposal, SourceRef
from otakuneko_personal.errors import (
    EvidenceConflict,
    ForgetBlocked,
    ForgetClarificationRequired,
    ForgetConflict,
    PersonalAccessDenied,
    PersonalNotFound,
)
from otakuneko_personal.retrieval import RetrievalQuery
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_personal_infrastructure.search import PersonalSearchStore


def _database(tmp_path: Path) -> SqliteDatabase:
    return SqliteDatabase(tmp_path / "forget.sqlite3")


def test_memory_forget_revokes_and_hides_read_paths(tmp_path: Path) -> None:
    setup = seed(_database(tmp_path))
    before = _search(setup, "concise")
    assert any(fragment.memory_id == setup.memory.memory_id for fragment in before)

    outcome = setup.forget.forget(
        setup.context,
        request("memory", setup.memory.memory_id, operation_key="forget-memory-001"),
    )

    assert outcome.replayed is False
    assert outcome.revoked_memory_ids == (setup.memory.memory_id,)
    assert outcome.receipt.constraint_id
    assert (
        setup.repository.get_memory(
            setup.context.tenant_id, setup.context.subject_ref, setup.memory.memory_id
        )
        is None
    )
    hidden = setup.repository.get_memory(
        setup.context.tenant_id,
        setup.context.subject_ref,
        setup.memory.memory_id,
        include_forgotten=True,
    )
    assert hidden is not None and hidden.status == "revoked"
    assert setup.repository.list_memories(setup.context.tenant_id, setup.context.subject_ref) == ()
    assert projection(setup).rebuild(setup.context).entries == ()

    after = _search(setup, "concise")
    assert all("concise" not in fragment.excerpt.casefold() for fragment in after)
    assert all(fragment.memory_id != setup.memory.memory_id for fragment in after)
    expanded = setup.forget  # keep the service bound to the same repository
    del expanded
    memory_expansion = _expand(setup, f"memory:{setup.memory.memory_id}")
    assert memory_expansion[0].excerpt == ""
    assert memory_expansion[0].verification == "revoked"
    span_expansion = _expand(
        setup, f"source:{setup.source.source_ref_id}#{setup.evidence.source_span_ref}"
    )
    assert span_expansion[0].excerpt == ""
    assert span_expansion[0].verification == "revoked"


def test_evidence_forget_hides_evidence_and_blocks_reuse(tmp_path: Path) -> None:
    setup = seed(_database(tmp_path))
    outcome = setup.forget.forget(
        setup.context,
        request("evidence", setup.evidence.evidence_id, operation_key="forget-evidence-001"),
    )

    assert outcome.replayed is False
    assert outcome.invalidated_evidence_ids == (setup.evidence.evidence_id,)
    assert (
        setup.repository.get_evidence(
            setup.context.tenant_id, setup.context.subject_ref, setup.evidence.evidence_id
        )
        is None
    )
    hidden = setup.repository.get_evidence(
        setup.context.tenant_id,
        setup.context.subject_ref,
        setup.evidence.evidence_id,
        include_forgotten=True,
    )
    assert hidden is not None and hidden.valid_status == "invalidated"
    page = setup.repository.search_evidence(
        setup.context.tenant_id, setup.context.subject_ref, ("concise",), after=None, limit=10
    )
    assert page.items == ()
    assert setup.repository.is_forgotten_source_span(
        setup.context.tenant_id,
        setup.context.subject_ref,
        setup.source.source_ref_id,
        str(setup.evidence.source_span_ref),
    )
    assert not setup.repository.is_forgotten_source_span(
        setup.context.tenant_id,
        setup.context.subject_ref,
        setup.source.source_ref_id,
        "entry-999",
    )
    # A span-scoped source constraint does not hide the source identity itself.
    assert (
        setup.repository.get_source(
            setup.context.tenant_id, setup.context.subject_ref, setup.source.source_ref_id
        )
        is not None
    )
    with pytest.raises(EvidenceConflict):
        _apply_new_memory(setup, evidence_refs=(setup.evidence.evidence_id,))


def test_source_forget_hides_all_versions_and_blocks_tasks(tmp_path: Path) -> None:
    setup = seed(_database(tmp_path))
    second_version = SourceRef(
        schema_version="1.0",
        tenant_id=setup.source.tenant_id,
        source_ref_id="30000000-0000-4000-8000-000000000002",
        subject_ref=setup.source.subject_ref,
        owner_service=setup.source.owner_service,
        source_kind=setup.source.source_kind,
        source_id=setup.source.source_id,
        source_version="2",
        access_scope=setup.source.access_scope,
        occurred_at="2026-11-02T00:00:00Z",
        observed_at="2026-11-02T00:00:01Z",
        source_updated_at=None,
        audit_ref=setup.context.audit_ref,
    )
    setup.repository.add_source(second_version)
    learning = p5.learning(setup.database)
    task = p5.make_task(learning[2], p5.context(), setup.source, (setup.evidence,))

    outcome = setup.forget.forget(
        setup.context,
        request("source", setup.source.source_ref_id, operation_key="forget-source-001"),
    )

    assert outcome.replayed is False
    assert outcome.cancelled_task_ids == (task.task_id,)
    cancelled = setup.repository.get_task(
        setup.context.tenant_id, setup.context.subject_ref, task.task_id
    )
    assert cancelled is not None and cancelled.status == "cancelled"
    for source_ref_id in (setup.source.source_ref_id, second_version.source_ref_id):
        assert (
            setup.repository.get_source(
                setup.context.tenant_id, setup.context.subject_ref, source_ref_id
            )
            is None
        )
    assert (
        setup.repository.get_evidence(
            setup.context.tenant_id, setup.context.subject_ref, setup.evidence.evidence_id
        )
        is None
    )
    assert setup.repository.is_forgotten_source(
        setup.context.tenant_id,
        setup.context.subject_ref,
        owner_service=setup.source.owner_service,
        source_kind=setup.source.source_kind,
        source_id=setup.source.source_id,
        source_span_ref=None,
    )
    with pytest.raises((EvidenceConflict, ForgetBlocked)):
        p5.make_task(learning[2], p5.context(), setup.source, (setup.evidence,))


def test_type_forget_revokes_memories_and_blocks_creation(tmp_path: Path) -> None:
    setup = seed(_database(tmp_path))
    outcome = setup.forget.forget(
        setup.context,
        request(
            "type",
            setup.memory.type_id,
            type_version=setup.memory.type_version,
            operation_key="forget-type-001",
        ),
    )

    assert outcome.replayed is False
    assert outcome.revoked_memory_ids == (setup.memory.memory_id,)
    assert (
        setup.repository.get_memory(
            setup.context.tenant_id, setup.context.subject_ref, setup.memory.memory_id
        )
        is None
    )
    with pytest.raises(ForgetBlocked):
        _apply_new_memory(setup)


def test_forget_replay_is_idempotent_and_rejects_different_content(tmp_path: Path) -> None:
    setup = seed(_database(tmp_path))
    first = setup.forget.forget(
        setup.context,
        request("evidence", setup.evidence.evidence_id, operation_key="forget-replay-001"),
    )
    replay = setup.forget.forget(
        setup.context,
        request("evidence", setup.evidence.evidence_id, operation_key="forget-replay-001"),
    )

    assert first.replayed is False
    assert replay.replayed is True
    assert replay.receipt.receipt_id == first.receipt.receipt_id
    assert replay.receipt.request_hash == first.receipt.request_hash
    with pytest.raises(ForgetConflict):
        setup.forget.forget(
            setup.context,
            request("memory", setup.memory.memory_id, operation_key="forget-replay-001"),
        )


def test_clarify_returns_bounded_candidates_without_persisting(tmp_path: Path) -> None:
    setup = seed(_database(tmp_path))
    clarification = setup.forget.clarify(setup.context, "concise summaries")

    assert clarification.requires_explicit_request is True
    assert any(
        candidate.target_kind == "memory" and candidate.target_id == setup.memory.memory_id
        for candidate in clarification.candidates
    )
    assert (
        setup.repository.list_forget_constraints(setup.context.tenant_id, setup.context.subject_ref)
        == ()
    )
    current = setup.repository.get_memory(
        setup.context.tenant_id, setup.context.subject_ref, setup.memory.memory_id
    )
    assert current is not None and current.status == "active"
    with pytest.raises(ForgetClarificationRequired):
        setup.forget.clarify(setup.context, "unresolvable-topic-zzz")


def test_unknown_target_and_missing_scope_are_rejected(tmp_path: Path) -> None:
    setup = seed(_database(tmp_path))
    with pytest.raises(PersonalNotFound):
        setup.forget.forget(
            setup.context,
            request("memory", "99999999-0000-4000-8000-000000000001", operation_key="missing-1"),
        )
    scoped_out = replace(
        setup.context,
        scopes=setup.context.scopes - {"personal.memory.forget"},
    )
    with pytest.raises(PersonalAccessDenied):
        setup.forget.forget(
            scoped_out,
            request("memory", setup.memory.memory_id, operation_key="missing-scope-1"),
        )


def test_forgotten_content_is_hidden_from_search_store_and_ingestion(tmp_path: Path) -> None:
    setup = seed(_database(tmp_path))
    setup.forget.forget(
        setup.context,
        request(
            "source",
            setup.source.source_ref_id,
            source_span_ref=setup.source.source_id,
            operation_key="forget-span-001",
        ),
    )
    store = PersonalSearchStore(setup.database)
    assert (
        store.search_l1(setup.context.tenant_id, setup.context.subject_ref, ("concise",), limit=10)
        == ()
    )
    assert (
        store.search_evidence(
            setup.context.tenant_id, setup.context.subject_ref, ("concise",), after=None, limit=10
        ).items
        == ()
    )
    assert store.is_forgotten_source_span(
        setup.context.tenant_id,
        setup.context.subject_ref,
        setup.source.source_ref_id,
        setup.source.source_id,
    )

    source_client = FakeIngestionSource()
    from otakuneko_personal.ingestion import EvidenceIngestionService

    ingestion = EvidenceIngestionService(setup.repository, source_client)
    result = ingestion.consume(
        setup.context,
        event(setup.source, event_id="event-forgotten-1", source_id=setup.source.source_id),
    )
    assert result.status == "source_invalidated"
    assert source_client.reads == 0
    assert (
        setup.repository.get_evidence(
            setup.context.tenant_id, setup.context.subject_ref, setup.evidence.evidence_id
        )
        is None
    )


def test_forget_round_trip_postgres(isolated_postgres_repository_set) -> None:
    database = isolated_postgres_repository_set.database
    setup = seed(database)
    outcome = setup.forget.forget(
        setup.context,
        request("memory", setup.memory.memory_id, operation_key="forget-pg-001"),
    )

    assert outcome.replayed is False
    restarted = PersonalRepository(database)
    assert (
        restarted.get_memory(
            setup.context.tenant_id, setup.context.subject_ref, setup.memory.memory_id
        )
        is None
    )
    assert restarted.list_memories(setup.context.tenant_id, setup.context.subject_ref) == ()
    assert (
        restarted.list_forget_constraints(setup.context.tenant_id, setup.context.subject_ref)[
            0
        ].operation_key
        == "forget-pg-001"
    )


def _search(setup, keyword: str) -> tuple:
    import asyncio

    service = retrieval(setup)
    result = asyncio.run(
        service.search(setup.context, RetrievalQuery(keywords=(keyword,), limit=20))
    )
    return result.fragments


def _expand(setup, ref: str) -> tuple:
    import asyncio

    service = retrieval(setup)
    result = asyncio.run(service.expand(setup.context, ref, depth=0))
    return result.fragments


def _apply_new_memory(setup, *, evidence_refs: tuple[str, ...] | None = None) -> None:
    value = _fixture()["memory"]
    proposal = MemoryChangeProposal(
        schema_version="1.0",
        operation="create",
        memory_id="60000000-0000-4000-8000-000000000099",
        type_id=value["type_id"],
        type_version=value["type_version"],
        payload={"statement": "Needs to be re-learned."},
        source_refs=tuple(value["source_refs"]),
        evidence_refs=evidence_refs or tuple(value["evidence_refs"]),
        applicability={},
        expected_version=0,
        operation_key="forget-relearn-001",
    )
    service = PersonalMemoryService(
        setup.repository,
        PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
        source_authority=FakeSourceAuthority((setup.source,)),
    )
    service.register_builtin_types(setup.context)
    service.apply(setup.context, proposal)
