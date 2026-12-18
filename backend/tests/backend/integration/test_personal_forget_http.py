"""HTTP surface for Personal forget constraints.

The tests exercise the same SQLite database used by the HTTP application: a
local owner session writes a forget constraint over HTTP, the mutation becomes
durable, and the retrieval read path fails closed afterwards.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _client, _config
from tests.backend.personal_retrieval_support import (
    FakeAccessAuthority,
    FakeSourceAuthority,
    _evidence,
    _fixture,
    _source,
)

from otakuneko_backend.http_api import create_app
from otakuneko_backend.personal_context import personal_context
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import (
    MemoryChangeProposal,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.retrieval import (
    PersonalRetrievalService,
    RetrievalQuery,
    RetrievedFragment,
)
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.memory_repository import MemoryRepository
from otakuneko_personal_infrastructure.repository import PersonalRepository

FORGET_PATH = "/api/v2/personal/forget-constraints"
SETUP_SECRET = "test-only-setup-secret"


def _setup_local_owner(client: TestClient) -> None:
    response = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": SETUP_SECRET},
        json={"display_name": "Local Owner"},
    )
    assert response.status_code == 201, response.text


def _trusted_context(client: TestClient, app: Any) -> TrustedPersonalContext:
    token = client.cookies.get("otakuneko_session")
    assert token is not None
    services = app.state.backend_services
    request_context = services.identity.context_from_session(token)
    return personal_context(request_context)


def _seed_memory(
    database_path: Path,
    context: TrustedPersonalContext,
) -> tuple[str, SourceRef]:
    fixture: dict[str, Any] = _fixture()
    seed_context = replace(
        context,
        scopes=frozenset(
            {
                *context.scopes,
                "personal.memory.write",
                "personal.types.manage",
                "personal.types.read",
            }
        ),
    )
    database = SqliteDatabase(database_path)
    repository = PersonalRepository(database)
    repository.migrate()
    source = replace(_source(), tenant_id=context.tenant_id, subject_ref=context.subject_ref)
    evidence = replace(
        _evidence(),
        tenant_id=context.tenant_id,
        subject_ref=context.subject_ref,
        source_ref_id=source.source_ref_id,
        source_span_ref=source.source_id,
    )
    repository.add_source(source)
    repository.add_evidence(evidence)
    service = PersonalMemoryService(
        repository,
        PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
        source_authority=FakeSourceAuthority((source,)),
    )
    service.register_builtin_types(seed_context)
    value: dict[str, Any] = fixture["memory"]
    memory_id = str(value["memory_id"])
    proposal = MemoryChangeProposal(
        schema_version="1.0",
        operation="create",
        memory_id=memory_id,
        type_id=value["type_id"],
        type_version=value["type_version"],
        payload=value["payload"],
        source_refs=(source.source_ref_id,),
        evidence_refs=(evidence.evidence_id,),
        applicability=value["applicability"],
        expected_version=0,
        operation_key="forget-http-seed-1",
    )
    service.apply(seed_context, proposal)
    return memory_id, source


def _search(
    database_path: Path,
    context: TrustedPersonalContext,
    source: SourceRef,
) -> tuple[RetrievedFragment, ...]:
    store = MemoryRepository(SqliteDatabase(database_path))
    service = PersonalRetrievalService(
        store,
        store,
        access_authority=FakeAccessAuthority(),
        source_authority=FakeSourceAuthority((source,)),
    )
    result = asyncio.run(service.search(context, RetrievalQuery(keywords=("concise",), limit=20)))
    return result.fragments


def test_forget_constraint_http_persists_and_hides_read_paths(tmp_path: Path) -> None:
    database_path = tmp_path / "business.sqlite3"
    app = create_app(config=_config(database_path))
    with _client(app) as client:
        _setup_local_owner(client)
        context = _trusted_context(client, app)
        memory_id, source = _seed_memory(database_path, context)
        visible = _search(database_path, context, source)
        assert any(fragment.memory_id == memory_id for fragment in visible)

        response = client.post(
            FORGET_PATH,
            headers={"Idempotency-Key": "forget-http-1"},
            json={"schema_version": "1.0", "target_kind": "memory", "target_id": memory_id},
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["replayed"] is False
        assert memory_id in body["revoked_memory_ids"]
        receipt = body["receipt"]
        assert receipt["target_id"] == memory_id
        assert receipt["target_version"] == "1"
        constraint_id = receipt["constraint_id"]
        assert constraint_id

        replay = client.post(
            FORGET_PATH,
            headers={"Idempotency-Key": "forget-http-1"},
            json={"schema_version": "1.0", "target_kind": "memory", "target_id": memory_id},
        )
        assert replay.status_code == 201, replay.text
        replayed = replay.json()
        assert replayed["replayed"] is True
        assert replayed["receipt"]["receipt_id"] == receipt["receipt_id"]

        hidden = _search(database_path, context, source)
        assert all(fragment.memory_id != memory_id for fragment in hidden)
        assert all("concise" not in fragment.excerpt.casefold() for fragment in hidden)

        repository = PersonalRepository(SqliteDatabase(database_path))
        memory = repository.get_memory(
            context.tenant_id,
            context.subject_ref,
            memory_id,
            include_forgotten=True,
        )
        assert memory is not None
        assert memory.status == "revoked"

        listed = client.get(FORGET_PATH)
        assert listed.status_code == 200, listed.text
        items = listed.json()["items"]
        assert [item["operation_key"] for item in items] == ["forget-http-1"]
        assert items[0]["constraint_id"] == constraint_id


def test_forget_constraint_http_validates_requests(tmp_path: Path) -> None:
    database_path = tmp_path / "business.sqlite3"
    app = create_app(config=_config(database_path))
    with _client(app) as client:
        unauthenticated = client.post(
            FORGET_PATH,
            headers={"Idempotency-Key": "forget-http-unauth"},
            json={"schema_version": "1.0", "target_kind": "memory", "target_id": "memory-1"},
        )
        assert unauthenticated.status_code == 401, unauthenticated.text

        _setup_local_owner(client)
        context = _trusted_context(client, app)
        memory_id, _source_ref = _seed_memory(database_path, context)

        missing_key = client.post(
            FORGET_PATH,
            json={"schema_version": "1.0", "target_kind": "memory", "target_id": memory_id},
        )
        assert missing_key.status_code == 400, missing_key.text

        unknown_target = client.post(
            FORGET_PATH,
            headers={"Idempotency-Key": "forget-http-unknown"},
            json={
                "schema_version": "1.0",
                "target_kind": "memory",
                "target_id": "00000000-0000-4000-8000-000000000099",
            },
        )
        assert unknown_target.status_code == 404, unknown_target.text

        unsupported_kind = client.post(
            FORGET_PATH,
            headers={"Idempotency-Key": "forget-http-kind"},
            json={"schema_version": "1.0", "target_kind": "topic", "target_id": "anything"},
        )
        assert unsupported_kind.status_code == 400, unsupported_kind.text

        assert client.get(FORGET_PATH).status_code == 200
