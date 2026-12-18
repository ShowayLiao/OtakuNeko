"""Personal-P6 integration tests: remember-forget survives restart and hides MCP reads."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from tests.backend.personal_forget_support import (
    FakeIngestionSource,
    ForgetSetup,
    event,
    request,
    retrieval,
    seed,
)
from tests.backend.personal_retrieval_support import FakeSourceAuthority

from otakuneko_backend.mcp.personal_memory import MCPPersonalMemoryTools
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.ingestion import EvidenceIngestionService
from otakuneko_personal.retrieval import RetrievalQuery
from otakuneko_personal_infrastructure.memory_repository import MemoryRepository
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_services.contracts import ServiceRequestContext


class _IdentityMapper:
    """Minimal MCP identity mapper double bound to one trusted service context."""

    def __init__(self, context: ServiceRequestContext) -> None:
        self._context = context

    def context_for(self, token: Any) -> ServiceRequestContext:
        return self._context


class _ActiveUserRepositories:
    """Repository double for ServicePersonalAccessAuthority owner checks."""

    def transaction(self) -> _ActiveUserRepositories:
        return self

    def __enter__(self) -> _ActiveUserRepositories:
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def get_user(self, tenant_id: str, principal_id: str) -> dict[str, str]:
        return {"status": "active"}


def _database(tmp_path: Path) -> SqliteDatabase:
    return SqliteDatabase(tmp_path / "forget-restart.sqlite3")


def _restart(database: SqliteDatabase, setup: ForgetSetup) -> ForgetSetup:
    repository = PersonalRepository(database)
    repository.migrate()
    return ForgetSetup(
        database=database,
        context=setup.context,
        repository=repository,
        source=setup.source,
        evidence=setup.evidence,
        memory=setup.memory,
        forget=setup.forget,
    )


def _search(setup: ForgetSetup, keyword: str) -> tuple:
    result = asyncio.run(
        retrieval(setup).search(setup.context, RetrievalQuery(keywords=(keyword,), limit=20))
    )
    return result.fragments


def _expand(setup: ForgetSetup, ref: str) -> tuple:
    return asyncio.run(retrieval(setup).expand(setup.context, ref, depth=0)).fragments


def _service_context(setup: ForgetSetup) -> ServiceRequestContext:
    return ServiceRequestContext(
        principal_id=setup.context.actor_ref,
        principal_kind="user",
        tenant_id=setup.context.tenant_id,
        scopes=setup.context.scopes,
        auth_method="internal_harness",
        session_ref=None,
        authorization_subject_ref=setup.context.subject_ref,
        request_id="request-forget-restart",
    )


def _mcp_tools(database: SqliteDatabase, setup: ForgetSetup) -> MCPPersonalMemoryTools:
    store = MemoryRepository(database)
    services = SimpleNamespace(
        personal_search=store,
        personal_transcript=None,
        repositories=_ActiveUserRepositories(),
        personal_source_authority=FakeSourceAuthority((setup.source,)),
    )
    return MCPPersonalMemoryTools(services, _IdentityMapper(_service_context(setup)))


def test_forgotten_source_stays_hidden_after_restart(tmp_path: Path) -> None:
    database = _database(tmp_path)
    setup = seed(database)
    assert any(
        fragment.memory_id == setup.memory.memory_id for fragment in _search(setup, "concise")
    )

    setup.forget.forget(
        setup.context,
        request("source", setup.source.source_ref_id, operation_key="forget-restart-source-001"),
    )
    assert _search(setup, "concise") == ()

    restarted = _restart(database, setup)
    tenant_id = setup.context.tenant_id
    subject_ref = setup.context.subject_ref
    assert restarted.repository.get_memory(tenant_id, subject_ref, setup.memory.memory_id) is None
    assert (
        restarted.repository.get_source(tenant_id, subject_ref, setup.source.source_ref_id) is None
    )
    assert (
        restarted.repository.get_evidence(tenant_id, subject_ref, setup.evidence.evidence_id)
        is None
    )
    assert restarted.repository.list_memories(tenant_id, subject_ref) == ()
    constraints = restarted.repository.list_forget_constraints(tenant_id, subject_ref)
    assert [constraint.operation_key for constraint in constraints] == ["forget-restart-source-001"]

    assert _search(restarted, "concise") == ()
    expansion = _expand(restarted, f"source:{setup.source.source_ref_id}#{setup.source.source_id}")
    assert expansion[0].excerpt == ""
    assert expansion[0].verification == "revoked"

    ingestion = FakeIngestionSource()
    resumed = EvidenceIngestionService(restarted.repository, ingestion)
    outcome = resumed.consume(
        setup.context,
        event(
            setup.source,
            event_id="event-forget-restart-001",
            source_id=setup.source.source_id,
        ),
    )
    assert outcome.status == "source_invalidated"
    assert ingestion.reads == 0
    assert (
        restarted.repository.get_evidence(tenant_id, subject_ref, setup.evidence.evidence_id)
        is None
    )


def test_forgotten_memory_stays_revoked_after_sqlite_restart(tmp_path: Path) -> None:
    database = _database(tmp_path)
    setup = seed(database)
    setup.forget.forget(
        setup.context,
        request("memory", setup.memory.memory_id, operation_key="forget-restart-memory-001"),
    )

    restarted = _restart(database, setup)
    hidden = restarted.repository.get_memory(
        setup.context.tenant_id,
        setup.context.subject_ref,
        setup.memory.memory_id,
        include_forgotten=True,
    )
    assert hidden is not None and hidden.status == "revoked"
    assert _search(restarted, "concise") == ()
    assert _expand(restarted, f"memory:{setup.memory.memory_id}")[0].verification == "revoked"


def test_mcp_search_and_expand_hide_forgotten_source_after_restart(tmp_path: Path) -> None:
    database = _database(tmp_path)
    setup = seed(database)
    before = asyncio.run(_mcp_tools(database, setup).search(None, "concise summaries"))
    assert before.structured_content["data"]["fragments"]

    setup.forget.forget(
        setup.context,
        request("source", setup.source.source_ref_id, operation_key="forget-restart-mcp-001"),
    )
    tools = _mcp_tools(database, setup)
    hidden = asyncio.run(tools.search(None, "concise summaries"))
    fragments = hidden.structured_content["data"]["fragments"]
    assert all("concise" not in fragment["excerpt"].casefold() for fragment in fragments)
    assert all(fragment["memory_id"] != setup.memory.memory_id for fragment in fragments)
    assert all(fragment["verification"] != "unverified" for fragment in fragments)

    expanded = asyncio.run(
        tools.expand(None, f"source:{setup.source.source_ref_id}#{setup.source.source_id}")
    )
    expanded_fragments = expanded.structured_content["data"]["fragments"]
    assert expanded_fragments[0]["excerpt"] == ""
    assert expanded_fragments[0]["verification"] == "revoked"
