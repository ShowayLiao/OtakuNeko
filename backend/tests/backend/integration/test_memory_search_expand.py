from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.backend.personal_retrieval_support import (
    FakeAccessAuthority,
    FakeEvidenceStore,
    FakeReader,
    FakeSourceAuthority,
    FakeTranscript,
    _context,
    _service,
)
from tests.harness.batch02_support import make_runtime

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.memory.personal_client import SessionPersonalTranscriptClient
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.sqlite_transcript import _SCHEMA_VERSION, SQLiteTranscript
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.context import MessageRole
from otakuneko_personal.contracts import Evidence, MemoryRecord, SourceRef, TrustedPersonalContext
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_personal.retrieval import (
    PersonalRetrievalService,
    RetrievalQuery,
    TranscriptMessageHit,
)

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"


def _fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _memory() -> MemoryRecord:
    return MemoryRecord(**_fixture()["memory"])


def _source() -> SourceRef:
    return SourceRef(**_fixture()["source"])


def _evidence() -> Evidence:
    return Evidence(
        **{
            **_fixture()["evidence"],
            "excerpt_or_digest": "The user prefers concise summaries.",
        }
    )


def _retrieval(
    *,
    transcript: FakeTranscript | None = None,
    source: SourceRef | None = None,
    evidence: Evidence | None = None,
) -> tuple[PersonalRetrievalService, FakeReader, FakeEvidenceStore, FakeSourceAuthority]:
    source = source or _source()
    evidence = evidence or _evidence()
    reader = FakeReader((_memory(),), (source,))
    reader.evidence[evidence.evidence_id] = evidence
    reader.evidence_status[evidence.evidence_id] = evidence.valid_status
    evidence_store = FakeEvidenceStore((evidence,))
    source_authority = FakeSourceAuthority((source,))
    service = PersonalRetrievalService(
        reader,
        evidence_store,
        transcript,
        access_authority=FakeAccessAuthority(),
        source_authority=source_authority,
    )
    return service, reader, evidence_store, source_authority


def test_search_finds_l1_l2_and_authorized_old_conversation() -> None:
    old_message = TranscriptMessageHit(
        session_id="older-session",
        entry_id="old-user-entry",
        role="user",
        text="I prefer concise summaries.",
        occurred_at="2026-10-01T12:00:00Z",
        source_version="sha256:" + "a" * 64,
    )
    transcript = FakeTranscript((old_message,))
    service, _, _, _ = _retrieval(transcript=transcript)

    result = asyncio.run(
        service.search(
            _context(),
            RetrievalQuery(keywords=("concise",), as_of="2026-11-20T00:00:00Z"),
        )
    )

    kinds = {fragment.kind for fragment in result.fragments}
    assert {"memory", "evidence", "conversation"} <= kinds
    conversation = next(item for item in result.fragments if item.kind == "conversation")
    assert conversation.ref == "conversation:older-session:old-user-entry"
    assert conversation.verification == "verified"
    assert conversation.role == "user"
    assert conversation.source_version == old_message.source_version


def test_search_propagates_truncated_session_window() -> None:
    transcript = FakeTranscript(
        (
            TranscriptMessageHit(
                session_id="recent-session",
                entry_id="recent-entry",
                role="user",
                text="I prefer concise summaries.",
                occurred_at="2026-11-01T12:00:00Z",
                source_version="sha256:" + "a" * 64,
            ),
        ),
        truncated=True,
    )
    service, _, _, _ = _retrieval(transcript=transcript)

    result = asyncio.run(
        service.search(
            _context(),
            RetrievalQuery(keywords=("concise",), as_of="2026-11-20T00:00:00Z"),
        )
    )

    assert result.fragments
    assert result.truncated is True


def test_session_scope_denial_is_mapped_to_personal_access_denied() -> None:
    class DeniedSessionService:
        async def search_authorized_messages(self, *_args, **_kwargs):  # type: ignore[no-untyped-def]
            raise SessionAccessDenied("synthetic revoked session scope")

    personal = _context()
    identity = AuthenticatedIdentity(
        principal_id=personal.actor_ref,
        principal_kind="user",
        tenant_id=personal.tenant_id,
        roles=frozenset({"user"}),
        scopes=personal.scopes,
        capability_allowlist=frozenset(),
        policy_version="test-policy",
        authorization_subject_ref=personal.subject_ref,
        delegation_ref=personal.delegation_ref,
    )
    adapter = SessionPersonalTranscriptClient(
        DeniedSessionService(),
        lambda _context: identity,  # type: ignore[arg-type]
    )

    with pytest.raises(PersonalAccessDenied):
        asyncio.run(adapter.search_authorized_messages(personal, ("needle",), limit=1))


def test_expand_reverifies_each_owner_and_version() -> None:
    service, _, evidence_store, authority = _retrieval()
    search = asyncio.run(
        service.search(
            _context(), RetrievalQuery(keywords=("concise",), as_of="2026-11-20T00:00:00Z")
        )
    )
    evidence_fragment = next(item for item in search.fragments if item.kind == "evidence")
    authority.versions[_source().source_ref_id] = "changed-version"

    expanded = asyncio.run(service.expand(_context(), evidence_fragment.ref, depth=1))

    assert expanded.fragments[0].verification == "revoked"
    assert expanded.fragments[0].excerpt == ""
    assert evidence_store.writes == 0
    assert authority.checks


def test_expand_root_excerpt_counts_against_token_budget() -> None:
    service, _, _, _ = _retrieval()
    statement = _memory().payload["statement"]

    result = asyncio.run(
        service.expand(_context(), f"memory:{_memory().memory_id}", depth=0, token_budget=1)
    )

    root = result.fragments[0]
    assert root.excerpt == statement[:4]
    assert result.truncated is True

    unbounded = asyncio.run(service.expand(_context(), f"memory:{_memory().memory_id}", depth=0))
    assert unbounded.fragments[0].excerpt == statement
    assert unbounded.truncated is False


def test_search_without_exact_source_reports_unverified() -> None:
    transcript = FakeTranscript(
        (
            TranscriptMessageHit(
                session_id="older-session",
                entry_id="entry-without-version",
                role="user",
                text="I prefer concise summaries.",
                occurred_at="2026-10-01T12:00:00Z",
            ),
        )
    )
    service, _, _, _ = _retrieval(transcript=transcript)
    transcript.current_versions[_source().source_ref_id] = "revoked-version"

    result = asyncio.run(
        service.search(
            _context(), RetrievalQuery(keywords=("concise",), as_of="2026-11-20T00:00:00Z")
        )
    )

    conversation = next(item for item in result.fragments if item.kind == "conversation")
    assert result.unverified is True
    assert "no_exact_source" in result.warnings
    assert conversation.verification == "unverified"


def test_search_skips_invalid_evidence_and_continues_to_valid_page() -> None:
    source = _source()
    stale_rows = (
        replace(_evidence(), evidence_id="01-review", valid_status="review_required"),
        replace(_evidence(), evidence_id="02-invalid", valid_status="invalidated"),
        replace(_evidence(), evidence_id="03-current", valid_status="valid"),
    )
    reader = FakeReader((), (source,))
    authority = FakeSourceAuthority((source,))
    evidence_store = FakeEvidenceStore(stale_rows)
    service = PersonalRetrievalService(
        reader,
        evidence_store,
        access_authority=FakeAccessAuthority(),
        source_authority=authority,
    )

    result = asyncio.run(
        service.search(
            _context(),
            RetrievalQuery(keywords=("concise",), limit=1),
        )
    )

    assert [item.evidence_id for item in result.fragments] == ["03-current"]
    assert result.truncated is False
    assert result.unverified is False
    assert evidence_store.search_calls == 2
    assert evidence_store.scanned_evidence == 3


def test_search_scans_past_l1_rows_hidden_by_eligibility_filters() -> None:
    blocked = tuple(
        replace(
            _memory(),
            memory_id=f"60000000-0000-4000-8000-{index:012d}",
            verification_state="review_required",
        )
        for index in (10, 11)
    )
    valid = replace(_memory(), memory_id="60000000-0000-4000-8000-000000000012")
    service, reader, _, _, _ = _service((*blocked, valid))

    result = asyncio.run(service.search(_context(), RetrievalQuery(keywords=("concise",), limit=1)))

    assert [fragment.memory_id for fragment in result.fragments] == [valid.memory_id]
    assert result.truncated is True
    assert reader.search_limits == [2, 4]


def test_search_keeps_verified_exact_evidence_reachable_when_l1_saturates_limit() -> None:
    # Policy: L1 candidates and verified exact sources alternate, L1 first, so a
    # saturated L1 quota cannot starve the L2 evidence/conversation results that
    # memory.search must discover (personal-memory-learning-v2.md section 6).
    records = tuple(
        replace(_memory(), memory_id=f"60000000-0000-4000-8000-{index:012d}") for index in (1, 2, 3)
    )
    service, _, _, _, _ = _service(records)

    result = asyncio.run(service.search(_context(), RetrievalQuery(keywords=("concise",), limit=2)))

    assert [fragment.kind for fragment in result.fragments] == ["memory", "evidence"]
    assert result.truncated is True
    assert result.unverified is False
    assert result.warnings == ()


def test_search_marks_truncated_when_evidence_scan_budget_is_exhausted() -> None:
    source = _source()
    rows = tuple(
        replace(_evidence(), evidence_id=f"{index:02d}-invalid", valid_status="invalidated")
        for index in range(1, 6)
    )
    reader = FakeReader((), (source,))
    evidence_store = FakeEvidenceStore(rows)
    service = PersonalRetrievalService(
        reader,
        evidence_store,
        access_authority=FakeAccessAuthority(),
        source_authority=FakeSourceAuthority((source,)),
    )

    result = asyncio.run(
        service.search(
            _context(),
            RetrievalQuery(keywords=("concise",), limit=1),
        )
    )

    assert result.fragments == ()
    assert result.truncated is True
    assert result.unverified is True
    assert evidence_store.scanned_evidence == 4


def test_read_only_search_does_not_create_learning_tasks_or_proposals() -> None:
    transcript = FakeTranscript(
        (
            TranscriptMessageHit(
                session_id="older-session",
                entry_id="entry-1",
                role="user",
                text="I prefer concise summaries.",
                occurred_at="2026-10-01T12:00:00Z",
                source_version="sha256:" + "a" * 64,
            ),
        )
    )
    service, reader, evidence_store, _ = _retrieval(transcript=transcript)

    asyncio.run(
        service.search(
            _context(), RetrievalQuery(keywords=("concise",), as_of="2026-11-20T00:00:00Z")
        )
    )

    assert reader.bounded_limits == []
    assert evidence_store.writes == 0
    assert transcript.writes == 0


def test_session_search_rechecks_owner_delegation_and_source_version() -> None:
    async def scenario() -> None:
        transcript = InMemoryTranscript()
        transcript.create_session("older-session", owner_ref="owner", tenant_id="tenant")
        transcript.create_session("other-session", owner_ref="other", tenant_id="other-tenant")
        user_entry = TranscriptEntry(
            entry_id="old-user-entry",
            run_id="prior-run",
            role=MessageRole.USER,
            content="I prefer concise summaries.",
        )
        transcript.append("older-session", user_entry)
        transcript.append(
            "other-session",
            TranscriptEntry(
                entry_id="private-entry",
                run_id="other-run",
                role=MessageRole.USER,
                content="The private phrase is concise.",
            ),
        )
        runtime = make_runtime(model=FakeModelB())
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )
        identity = AuthenticatedIdentity(
            principal_id="owner",
            principal_kind="user",
            tenant_id="tenant",
            roles=frozenset({"user"}),
            scopes=frozenset({"session:read"}),
            capability_allowlist=frozenset(),
            policy_version="policy-1",
        )

        page = await service.search_authorized_messages(identity, keywords=("concise",), limit=10)

        assert [(hit.session_id, hit.entry_id, hit.role) for hit in page.hits] == [
            ("older-session", "old-user-entry", "user")
        ]
        assert page.hits[0].source_version == user_entry.source_version
        assert page.truncated is False
        assert transcript.load_index("older-session") is None

        stale_source = replace(_source(), source_id="old-user-entry", source_version="stale")
        assert (
            await service.read_authorized_source(
                identity,
                source_id=stale_source.source_id,
                source_version=stale_source.source_version,
                span_ref="old-user-entry",
            )
            is None
        )
        current = await service.read_authorized_source(
            identity,
            source_id=user_entry.entry_id,
            source_version=user_entry.source_version,
            span_ref=user_entry.entry_id,
        )
        assert current is not None and current.source_version == user_entry.source_version

    asyncio.run(scenario())


def test_personal_session_client_rechecks_old_message_before_returning_it() -> None:
    async def scenario() -> None:
        personal = _context()
        transcript = InMemoryTranscript()
        transcript.create_session(
            "older-session", owner_ref=personal.subject_ref, tenant_id=personal.tenant_id
        )
        entry = TranscriptEntry(
            entry_id="old-user-entry",
            run_id="prior-run",
            role=MessageRole.USER,
            content="I prefer concise summaries.",
        )
        transcript.append("older-session", entry)
        runtime = make_runtime(model=FakeModelB())
        session_service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )

        def identity_factory(context: TrustedPersonalContext) -> AuthenticatedIdentity:
            return AuthenticatedIdentity(
                principal_id=context.actor_ref,
                principal_kind="user",
                authorization_subject_ref=context.subject_ref,
                delegation_ref=context.delegation_ref,
                tenant_id=context.tenant_id,
                roles=frozenset({"user"}),
                scopes=context.scopes,
                capability_allowlist=frozenset(),
                policy_version="policy-1",
            )

        client = SessionPersonalTranscriptClient(session_service, identity_factory)
        page = await client.search_authorized_messages(personal, ("concise",), limit=5)
        assert len(page.hits) == 1
        assert page.hits[0].session_id == "older-session"
        assert page.hits[0].role == "user"
        assert page.hits[0].source_version == entry.source_version
        assert page.truncated is False

        source = replace(
            _source(),
            source_id=entry.entry_id,
            source_version=entry.source_version,
        )
        assert await client.current_source_version(personal, source) == entry.source_version
        expanded = await client.read_authorized_source(personal, source, entry.entry_id)
        assert expanded is not None
        assert expanded.text == entry.content

    asyncio.run(scenario())


def test_session_search_rejects_revoked_delegation() -> None:
    async def scenario() -> None:
        transcript = InMemoryTranscript()
        transcript.create_session("delegated-session", owner_ref="owner", tenant_id="tenant")
        transcript.append(
            "delegated-session",
            TranscriptEntry(
                entry_id="delegated-entry",
                run_id="prior-run",
                role=MessageRole.USER,
                content="delegated phrase",
            ),
        )

        class RevokedVerifier:
            async def is_current(self, context: Any) -> bool:
                return False

        runtime = make_runtime(model=FakeModelB())
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
            delegation_verifier=RevokedVerifier(),
        )
        identity = AuthenticatedIdentity(
            principal_id="agent",
            principal_kind="system",
            authorization_subject_ref="owner",
            delegation_ref="grant-1",
            tenant_id="tenant",
            roles=frozenset({"agent"}),
            scopes=frozenset({"session:read"}),
            capability_allowlist=frozenset(),
            policy_version="policy-1",
        )

        with pytest.raises(SessionAccessDenied):
            await service.search_authorized_messages(identity, keywords=("delegated",), limit=10)

    asyncio.run(scenario())


def test_session_search_rejects_revoked_delegation_without_matching_hits() -> None:
    async def scenario() -> None:
        transcript = InMemoryTranscript()
        for index in range(51):
            transcript.create_session(
                f"delegated-session-{index:02d}",
                owner_ref="owner",
                tenant_id="tenant",
                created_at=f"2026-11-{(index % 28) + 1:02d}T00:00:00Z",
            )

        class RevokedVerifier:
            async def is_current(self, context: Any) -> bool:
                return False

        runtime = make_runtime(model=FakeModelB())
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
            delegation_verifier=RevokedVerifier(),
        )
        identity = AuthenticatedIdentity(
            principal_id="agent",
            principal_kind="system",
            authorization_subject_ref="owner",
            delegation_ref="grant-1",
            tenant_id="tenant",
            roles=frozenset({"agent"}),
            scopes=frozenset({"session:read"}),
            capability_allowlist=frozenset(),
            policy_version="policy-1",
        )

        with pytest.raises(SessionAccessDenied):
            await service.search_authorized_messages(identity, keywords=("no-match",), limit=10)

    asyncio.run(scenario())


def test_sqlite_transcript_search_is_owner_scoped_and_bounded(tmp_path: Path) -> None:
    with SQLiteTranscript(tmp_path / "transcript.sqlite3") as transcript:
        index_names = {
            str(row["name"])
            for row in transcript._connection.execute("PRAGMA index_list(transcript_entries)")
        }
        assert "transcript_entries_entry_id_session" in index_names
        transcript.create_session(
            "owner-session",
            owner_ref="owner",
            tenant_id="tenant",
            created_at="2026-11-01T00:00:00Z",
        )
        transcript.create_session(
            "other-session",
            owner_ref="other",
            tenant_id="other-tenant",
            created_at="2026-11-02T00:00:00Z",
        )
        owned = TranscriptEntry(
            entry_id="owned-entry",
            run_id="run-1",
            role=MessageRole.USER,
            content="owner's concise note",
        )
        transcript.append("owner-session", owned)
        transcript.append(
            "other-session",
            TranscriptEntry(
                entry_id="private-entry",
                run_id="run-2",
                role=MessageRole.USER,
                content="other user's concise note",
            ),
        )

        page = transcript.search_messages(
            owner_ref="owner",
            tenant_id="tenant",
            keywords=("concise",),
            limit=1,
            max_sessions=5,
            max_entries_per_session=10,
        )

        assert [(session_id, entry.entry_id) for session_id, entry in page.entries] == [
            ("owner-session", "owned-entry")
        ]
        assert page.truncated is False
        assert transcript.get_owned_entry(
            owner_ref="owner",
            tenant_id="tenant",
            session_id="owner-session",
            entry_id="owned-entry",
        ) == replace(owned, position=1)
        assert transcript.find_owned_entry(
            owner_ref="owner", tenant_id="tenant", entry_id="owned-entry"
        ) == ("owner-session", replace(owned, position=1))
        transcript.create_session("duplicate-session", owner_ref="owner", tenant_id="tenant")
        transcript.append(
            "duplicate-session",
            TranscriptEntry(
                entry_id="owned-entry",
                run_id="run-duplicate",
                role=MessageRole.USER,
                content="same ID in another owned session",
            ),
        )
        assert (
            transcript.find_owned_entry(
                owner_ref="owner", tenant_id="tenant", entry_id="owned-entry"
            )
            is None
        )


def test_sqlite_transcript_v6_migration_adds_entry_lookup_index(tmp_path: Path) -> None:
    database_path = tmp_path / "transcript-v6.sqlite3"
    with SQLiteTranscript(database_path):
        pass
    with sqlite3.connect(database_path) as connection:
        connection.execute("DROP INDEX transcript_entries_entry_id_session")
        connection.execute("PRAGMA user_version = 6")

    with SQLiteTranscript(database_path) as transcript:
        indexes = {
            str(row["name"])
            for row in transcript._connection.execute("PRAGMA index_list(transcript_entries)")
        }
        version = int(transcript._connection.execute("PRAGMA user_version").fetchone()[0])

    assert version == _SCHEMA_VERSION
    assert "transcript_entries_entry_id_session" in indexes


@pytest.mark.parametrize("store_type", (InMemoryTranscript, SQLiteTranscript))
def test_transcript_search_reports_entry_window_truncation(
    store_type: type[InMemoryTranscript] | type[SQLiteTranscript], tmp_path: Path
) -> None:
    if store_type is InMemoryTranscript:
        transcript = InMemoryTranscript()
    else:
        transcript = SQLiteTranscript(tmp_path / "entry-window.sqlite3")
    try:
        transcript.create_session(
            "recent-session",
            owner_ref="owner",
            tenant_id="tenant",
            created_at="2026-11-01T00:00:00Z",
        )
        transcript.append(
            "recent-session",
            TranscriptEntry(
                entry_id="old-match",
                run_id="run-1",
                role=MessageRole.USER,
                content="bounded needle",
            ),
        )
        for index in range(2, 4):
            transcript.append(
                "recent-session",
                TranscriptEntry(
                    entry_id=f"entry-{index}",
                    run_id=f"run-{index}",
                    role=MessageRole.USER,
                    content="recent unrelated message",
                ),
            )

        page = transcript.search_messages(
            owner_ref="owner",
            tenant_id="tenant",
            keywords=("needle",),
            limit=5,
            max_sessions=1,
            max_entries_per_session=2,
        )

        assert page.entries == ()
        assert page.truncated is True
    finally:
        if isinstance(transcript, SQLiteTranscript):
            transcript.close()


@pytest.mark.parametrize("store_type", (InMemoryTranscript, SQLiteTranscript))
def test_transcript_search_reports_session_window_truncation(
    store_type: type[InMemoryTranscript] | type[SQLiteTranscript], tmp_path: Path
) -> None:
    if store_type is InMemoryTranscript:
        transcript = InMemoryTranscript()
    else:
        transcript = SQLiteTranscript(tmp_path / "session-window.sqlite3")
    try:
        transcript.create_session(
            "recent-session",
            owner_ref="owner",
            tenant_id="tenant",
            created_at="2026-11-01T00:00:00Z",
        )
        transcript.create_session(
            "older-session",
            owner_ref="owner",
            tenant_id="tenant",
            created_at="2026-10-01T00:00:00Z",
        )
        transcript.append(
            "older-session",
            TranscriptEntry(
                entry_id="old-match",
                run_id="run-1",
                role=MessageRole.USER,
                content="bounded needle",
            ),
        )

        page = transcript.search_messages(
            owner_ref="owner",
            tenant_id="tenant",
            keywords=("needle",),
            limit=5,
            max_sessions=1,
            max_entries_per_session=10,
        )

        assert page.entries == ()
        assert page.truncated is True
    finally:
        if isinstance(transcript, SQLiteTranscript):
            transcript.close()


@pytest.mark.parametrize("store_type", (InMemoryTranscript, SQLiteTranscript))
def test_transcript_search_orders_legacy_sessions_after_dated_sessions(
    store_type: type[InMemoryTranscript] | type[SQLiteTranscript], tmp_path: Path
) -> None:
    if store_type is InMemoryTranscript:
        transcript = InMemoryTranscript()
    else:
        transcript = SQLiteTranscript(tmp_path / "legacy-session-order.sqlite3")
    try:
        transcript.create_session("legacy-session", owner_ref="owner", tenant_id="tenant")
        transcript.create_session(
            "dated-session",
            owner_ref="owner",
            tenant_id="tenant",
            created_at="2026-11-01T00:00:00Z",
        )
        transcript.append(
            "legacy-session",
            TranscriptEntry(
                entry_id="legacy-match",
                run_id="run-1",
                role=MessageRole.USER,
                content="bounded needle",
            ),
        )

        page = transcript.search_messages(
            owner_ref="owner",
            tenant_id="tenant",
            keywords=("needle",),
            limit=5,
            max_sessions=1,
            max_entries_per_session=10,
        )

        assert page.entries == ()
        assert page.truncated is True
    finally:
        if isinstance(transcript, SQLiteTranscript):
            transcript.close()
