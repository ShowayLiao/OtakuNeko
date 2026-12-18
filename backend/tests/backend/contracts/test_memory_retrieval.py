from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.backend.personal_retrieval_support import (
    FakeSourceAuthority,
    _context,
    _evidence,
    _record,
    _service,
    _source,
    seed_personal_memory,
)

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_personal.retrieval import (
    InvalidRetrievalQuery,
    RetrievalQuery,
)
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_personal_infrastructure.search import PersonalSearchStore


def test_reader_returns_bounded_l0_candidates_with_reverifiable_refs() -> None:
    first = _record()
    second = _record("60000000-0000-4000-8000-000000000002")
    service, reader, _, _, _ = _service((first, second))

    result = asyncio.run(
        service.reader_query(_context(), RetrievalQuery(limit=1, as_of="2026-11-20T00:00:00Z"))
    )

    assert len(result.fragments) == 1
    assert result.fragments[0].ref == f"memory:{first.memory_id}"
    assert result.fragments[0].memory_id == first.memory_id
    assert result.truncated is True
    assert reader.bounded_limits == [2]


def test_reader_filters_expired_revoked_review_required_and_invalid_sources() -> None:
    current = _record()
    expired = replace(
        _record("60000000-0000-4000-8000-000000000002"),
        validity={"valid_until": "2026-11-18T00:00:00Z"},
    )
    revoked = replace(_record("60000000-0000-4000-8000-000000000003"), status="revoked")
    review = replace(
        _record("60000000-0000-4000-8000-000000000004"),
        verification_state="review_required",
    )
    stale_source = _source()
    authority = FakeSourceAuthority((stale_source,))
    authority.versions[stale_source.source_ref_id] = "newer-version"
    service, _, _, _, _ = _service((current, expired, revoked, review), source_authority=authority)

    result = asyncio.run(
        service.reader_query(_context(), RetrievalQuery(as_of="2026-11-20T00:00:00Z"))
    )

    assert result.fragments == ()


def test_cross_user_and_revoked_delegation_are_denied() -> None:
    service, _, _, _, _ = _service((_record(),))
    cross_user = replace(_context(), subject_ref="other-user")
    with pytest.raises(PersonalAccessDenied):
        asyncio.run(service.reader_query(cross_user, RetrievalQuery()))

    delegated = _context(delegated=True)
    with pytest.raises(PersonalAccessDenied, match="no longer current"):
        asyncio.run(service.reader_query(delegated, RetrievalQuery()))


def test_unbounded_query_and_depth_budget_are_rejected() -> None:
    with pytest.raises(InvalidRetrievalQuery):
        RetrievalQuery(limit=51)
    with pytest.raises(InvalidRetrievalQuery):
        RetrievalQuery(limit=True)  # type: ignore[arg-type]
    service, _, _, _, _ = _service((_record(),))
    with pytest.raises(InvalidRetrievalQuery):
        asyncio.run(service.expand(_context(), f"memory:{_record().memory_id}", depth=True))
    with pytest.raises(InvalidRetrievalQuery):
        asyncio.run(service.expand(_context(), f"memory:{_record().memory_id}", token_budget=True))


def test_retrieval_postgresql_read_path_contract(isolated_postgres_repository_set) -> None:
    context, proposal = seed_personal_memory(
        isolated_postgres_repository_set.database,
        operation_key="p4-postgres-retrieval",
    )

    store = PersonalSearchStore(isolated_postgres_repository_set.database)
    records = store.search_l1(
        context.tenant_id,
        context.subject_ref,
        ("concise",),
        limit=1,
    )
    evidence_page = store.search_evidence(
        context.tenant_id,
        context.subject_ref,
        ("sha256",),
        after=None,
        limit=1,
    )

    assert len(records) == 1
    assert records[0].memory_id == proposal.memory_id
    assert store.list_l1_bounded(context.tenant_id, context.subject_ref, limit=1) == records
    assert len(evidence_page.items) == 1
    assert evidence_page.items[0].valid_status == "valid"
    assert (
        store.search_l1(
            context.tenant_id,
            "10000000-0000-4000-8000-000000000099",
            ("concise",),
            limit=1,
        )
        == ()
    )


def test_sqlite_evidence_search_keyset_pages_are_stable(tmp_path) -> None:
    database = SqliteDatabase(tmp_path / "evidence-pages.sqlite3")
    repository = PersonalRepository(database)
    repository.migrate()
    source = _source()
    repository.add_source(source)
    evidence_rows = tuple(
        replace(
            _evidence(),
            evidence_id=f"50000000-0000-4000-8000-{index:012d}",
            source_span_ref=f"entry-{index}",
            registered_at=f"2026-11-{index:02d}T12:00:00Z",
        )
        for index in (1, 2, 3)
    )
    for evidence in evidence_rows:
        repository.add_evidence(evidence)
    store = PersonalSearchStore(database)

    first = store.search_evidence(
        source.tenant_id, source.subject_ref, ("concise",), after=None, limit=1
    )
    second = store.search_evidence(
        source.tenant_id,
        source.subject_ref,
        ("concise",),
        after=first.next_cursor,
        limit=1,
    )
    third = store.search_evidence(
        source.tenant_id,
        source.subject_ref,
        ("concise",),
        after=second.next_cursor,
        limit=1,
    )

    assert [page.items[0].registered_at for page in (first, second, third)] == [
        evidence_rows[2].registered_at,
        evidence_rows[1].registered_at,
        evidence_rows[0].registered_at,
    ]
    assert first.has_more is True
    assert second.has_more is True
    assert third.has_more is False
