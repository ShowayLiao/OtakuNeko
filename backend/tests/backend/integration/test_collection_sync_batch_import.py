"""Acceptance: one batch import plan for an 814-entry Bangumi collection.

The plan is built once by the backend, confirmed once, and applied through the same
``CollectionSyncService`` the public HTTP API and the Media MCP tools share. These
tests exercise the batch semantics directly against SQLite:

* the plan covers every importable entry with an "import only" strategy,
* a repeated submit with the same request key reuses the receipt and imports nothing,
* local data that changed after the preview fails only the affected entry,
* a partial failure is reported per entry and can be queried back by request key,
* the internal business API (Core path) and the public HTTP view (frontend path)
  report identical counts.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient
from tests.backend.support.fake_account_sync import (
    FakeConnector,
    RemoteCollectionPage,
    entry,
)
from tests.backend.support.fake_provider import (
    FakeImporter,
    entity,
    fake_registration,
)

from otakuneko_backend.http_api import _collection_plan_view, _collection_result_view
from otakuneko_backend.internal_api import create_internal_routes
from otakuneko_infrastructure.account_sync_repository import AccountSyncStore
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.media_merge_repository import MediaMergeStore
from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_services.account_sync import AccountSyncService
from otakuneko_services.catalog import CatalogService
from otakuneko_services.collection_sync import (
    IMPORT_ONLY_STRATEGY,
    CollectionSyncService,
)
from otakuneko_services.contracts import ServiceError
from otakuneko_services.identity import IdentityService
from otakuneko_services.library import LibraryService
from otakuneko_services.media_merge import MediaMergeService

BATCH_SIZE = 814
PAGE_SIZE = 50


def _run(awaitable: Any) -> Any:
    return asyncio.run(awaitable)


def _maintain(context: Any) -> Any:
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def _pages(external_ids: list[str]) -> list[RemoteCollectionPage]:
    pages: list[RemoteCollectionPage] = []
    for start in range(0, len(external_ids), PAGE_SIZE):
        chunk = external_ids[start : start + PAGE_SIZE]
        page_index = start // PAGE_SIZE
        has_next = start + PAGE_SIZE < len(external_ids)
        pages.append(
            RemoteCollectionPage(
                tuple(
                    entry(
                        external_id,
                        status="completed",
                        rating=8,
                        notes=f"remote note {external_id}",
                        title=f"Title {external_id}",
                        media_type="anime",
                    )
                    for external_id in chunk
                ),
                next_cursor=str(page_index + 1) if has_next else None,
                completeness="complete",
            )
        )
    return pages


class _MemoryCredentials:
    """In-memory credential vault so a binding keeps a usable stored token."""

    def __init__(self) -> None:
        self._values: dict[str, Any] = {}

    def save(self, credential_id: str | None, credential: Any, *, executor: Any = None) -> str:
        ref = credential_id or f"credential-{len(self._values) + 1}"
        self._values[ref] = credential
        return ref

    def load(self, credential_id: str, *, executor: Any = None) -> Any:
        return self._values[credential_id]

    def delete(self, credential_id: str, *, executor: Any = None) -> None:
        self._values.pop(credential_id, None)


class _Stack:
    def __init__(self, repositories: Any, *, pages: list[RemoteCollectionPage]) -> None:
        self.repositories = repositories
        self.connector = FakeConnector(pages=pages)
        registration = fake_registration(
            "fake",
            importer=FakeImporter([]),
            account_connector=self.connector,
        )
        self.registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"fake"}))
        self.catalog = CatalogService(repositories, self.registry)
        self.library = LibraryService(repositories)
        self.merge = MediaMergeService(MediaMergeStore(repositories))
        self.account_sync = AccountSyncService(
            AccountSyncStore(repositories),
            providers=self.registry,
            credentials=_MemoryCredentials(),
        )
        self.sync = CollectionSyncService(self.account_sync, self.merge)

    def register(self, context: Any, *, request_key: str) -> Any:
        return _run(
            self.account_sync.register_binding(
                context,
                provider="fake",
                credential="user-token",
                request_key=request_key,
            )
        )

    def seed_catalog(self, context: Any, external_ids: list[str]) -> None:
        for start in range(0, len(external_ids), 100):
            chunk = external_ids[start : start + 100]
            _run(
                self.catalog.import_entities(
                    _maintain(context),
                    provider_id="fake",
                    snapshot_version=f"batch-{start}",
                    entities=[
                        entity(external_id, title=f"Title {external_id}") for external_id in chunk
                    ],
                )
            )


def _media_ids(repositories: Any, external_ids: list[str]) -> dict[str, str]:
    with repositories.transaction() as tx:
        rows = tx.execute(
            "SELECT external_id, media_id FROM media_external_refs "
            "WHERE provider='fake' AND entity_type='subject'"
        ).fetchall()
    found = {str(row["external_id"]): str(row["media_id"]) for row in rows}
    return {external_id: found[external_id] for external_id in external_ids}


def _library_count(repositories: Any, context: Any) -> int:
    with repositories.transaction() as tx:
        row = tx.execute(
            "SELECT COUNT(*) AS count FROM library_items WHERE tenant_id=? AND owner_id=?",
            (context.tenant_id, context.authorization_subject_ref),
        ).fetchone()
    assert row is not None
    return int(row["count"])


def _expire_preview(repositories: Any, preview_id: str) -> None:
    expired = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    with repositories.transaction() as tx:
        tx.execute(
            "UPDATE merge_previews SET expires_at=? WHERE preview_id=?",
            (expired, preview_id),
        )


def _plan(stack: _Stack, context: Any, binding_id: str, *, request_key: str) -> Any:
    return _run(
        stack.sync.create_import_plan(context, binding_id=binding_id, request_key=request_key)
    )


def _apply(stack: _Stack, context: Any, plan: Any, *, request_key: str) -> Any:
    return _run(
        stack.sync.apply_import_plan(
            context,
            preview_id=plan.preview_id,
            plan_digest=plan.plan_digest,
            request_key=request_key,
        )
    )


def _batch_ids(prefix: str, size: int = BATCH_SIZE) -> list[str]:
    return [f"{prefix}-{index:04d}" for index in range(size)]


def test_plan_covers_814_new_entries_in_one_import_only_batch(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    external_ids = _batch_ids("subject")
    stack = _Stack(sqlite_repositories, pages=_pages(external_ids))
    stack.seed_catalog(context, external_ids)
    binding = stack.register(context, request_key="register-814")

    plan = _plan(stack, context, binding.binding_id, request_key="plan-814")

    assert plan.strategy == IMPORT_ONLY_STRATEGY
    assert plan.completeness == "complete"
    assert plan.summary.importable_items == BATCH_SIZE
    assert plan.summary.existing_items == 0
    assert plan.summary.manual_items == 0
    assert len(plan.importable) == BATCH_SIZE
    assert {choice.item_id for choice in plan.choices} == {item.item_id for item in plan.importable}
    assert all(choice.choice == "use_remote" for choice in plan.choices)
    # Each new entry is created from ``__library_item__`` plus the remote values
    # it would otherwise lose (the library row starts as a placeholder).
    assert {choice.field for choice in plan.choices} == {
        "__library_item__",
        "notes",
        "rating",
        "status",
    }
    assert all(item.fields[0] == "__library_item__" for item in plan.importable)
    # 17 pages of 50 + a final page of 14 were read exactly once.
    assert len(stack.connector.read_requests) == 17
    assert plan.preview_id
    assert plan.plan_digest


def test_batch_apply_imports_once_and_repeated_submit_reuses_the_receipt(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    external_ids = _batch_ids("subject")
    stack = _Stack(sqlite_repositories, pages=_pages(external_ids))
    stack.seed_catalog(context, external_ids)
    binding = stack.register(context, request_key="register-batch")
    plan = _plan(stack, context, binding.binding_id, request_key="plan-batch")

    result = _apply(stack, context, plan, request_key="apply-batch")

    assert result.status == "completed"
    assert result.imported_items == BATCH_SIZE
    assert result.failed_items == 0
    assert result.skipped_items == 0
    assert result.total_items == BATCH_SIZE
    assert _library_count(sqlite_repositories, context) == BATCH_SIZE
    media_ids = _media_ids(sqlite_repositories, external_ids[:3])
    for media_id in media_ids.values():
        with sqlite_repositories.transaction() as tx:
            row = tx.get_library_item(
                context.tenant_id, context.authorization_subject_ref, media_id
            )
        assert row is not None
        assert row["status"] == "completed"
        assert row["rating"] == 8

    replay = _apply(stack, context, plan, request_key="apply-batch")

    assert replay.operation_id == result.operation_id
    assert replay.imported_items == result.imported_items
    assert replay.failed_items == result.failed_items
    assert _library_count(sqlite_repositories, context) == BATCH_SIZE
    receipt = _run(stack.merge.get_receipt_by_key(context, request_key="apply-batch"))
    assert receipt.status == "completed"
    assert len(receipt.items) == BATCH_SIZE

    # A timed-out apply must stay reconcilable even after the preview expires.
    _expire_preview(sqlite_repositories, plan.preview_id)
    with pytest.raises(ServiceError) as expired:
        _run(stack.sync.get_import_plan(context, preview_id=plan.preview_id))
    assert expired.value.code == "stale_preview"
    recovered = _apply(stack, context, plan, request_key="apply-batch")
    assert recovered.operation_id == result.operation_id
    assert recovered.imported_items == BATCH_SIZE
    reconciled = _run(
        stack.sync.get_import_result(context, preview_id=plan.preview_id, request_key="apply-batch")
    )
    assert reconciled.operation_id == result.operation_id
    assert reconciled.imported_items == BATCH_SIZE
    assert _library_count(sqlite_repositories, context) == BATCH_SIZE


def test_local_change_after_preview_fails_only_the_affected_entry(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    external_ids = _batch_ids("changed", 3)
    stack = _Stack(sqlite_repositories, pages=_pages(external_ids))
    stack.seed_catalog(context, external_ids)
    binding = stack.register(context, request_key="register-changed")
    plan = _plan(stack, context, binding.binding_id, request_key="plan-changed")

    local_media_id = _media_ids(sqlite_repositories, [external_ids[0]])[external_ids[0]]
    _run(
        stack.library.add(
            context,
            local_media_id,
            status="planned",
            rating=2,
            notes="local note",
            expected_revision=0,
            request_key="local-add-after-preview",
        )
    )

    result = _apply(stack, context, plan, request_key="apply-changed")

    assert result.imported_items == 2
    assert result.failed_items == 1
    assert result.skipped_items == 0
    assert result.status == "partial"
    assert _library_count(sqlite_repositories, context) == 3
    receipt = _run(stack.merge.get_receipt_by_key(context, request_key="apply-changed"))
    failed = [item for item in receipt.items if item.status == "failed"]
    assert len(failed) == 1
    assert failed[0].error_code == "stale_preview"


def test_partial_failure_is_reported_per_entry_and_queryable_after_a_timeout(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    external_ids = _batch_ids("partial", 812) + ["missing-1", "missing-2"]
    assert len(external_ids) == BATCH_SIZE
    stack = _Stack(sqlite_repositories, pages=_pages(external_ids))
    stack.seed_catalog(context, external_ids[:812])
    binding = stack.register(context, request_key="register-partial")
    plan = _plan(stack, context, binding.binding_id, request_key="plan-partial")

    assert plan.summary.importable_items == BATCH_SIZE
    result = _apply(stack, context, plan, request_key="apply-partial")

    assert result.status == "partial"
    assert result.imported_items == 812
    assert result.failed_items == 2
    assert result.skipped_items == 0
    assert _library_count(sqlite_repositories, context) == 812

    # A timeout client retries the same request key: it gets the receipt, not a
    # second import.
    retried = _apply(stack, context, plan, request_key="apply-partial")
    assert retried.operation_id == result.operation_id
    assert retried.imported_items == result.imported_items
    assert retried.failed_items == result.failed_items
    assert _library_count(sqlite_repositories, context) == 812

    recovered = _run(
        stack.sync.get_import_result(
            context, preview_id=plan.preview_id, request_key="apply-partial"
        )
    )
    assert recovered.operation_id == result.operation_id
    assert recovered.imported_items == result.imported_items
    assert recovered.failed_items == result.failed_items
    receipt = _run(stack.merge.get_receipt_by_key(context, request_key="apply-partial"))
    assert receipt.status == "partial"
    failed_codes = sorted(item.error_code for item in receipt.items if item.status == "failed")
    assert failed_codes == ["media_materialization_unavailable"] * 2


def _internal_client(stack: _Stack, context: Any) -> TestClient:
    async def resolve(request: Any) -> Any:
        return context

    services = SimpleNamespace(
        collection_sync=stack.sync,
        catalog=None,
        library=None,
        library_query=None,
        business_events=None,
        progress=None,
        provider_manager=None,
    )
    routes = create_internal_routes(
        services=services,  # type: ignore[arg-type]
        context_resolver=resolve,
        provider_manager=None,
    )
    return TestClient(Starlette(routes=routes))


def test_internal_core_path_and_public_frontend_view_report_identical_counts(
    owner_and_context, sqlite_repositories, tmp_path
) -> None:
    _, _, _, context = owner_and_context
    core_ids = _batch_ids("core")
    frontend_ids = _batch_ids("frontend")
    core_stack = _Stack(sqlite_repositories, pages=_pages(core_ids))
    core_stack.seed_catalog(context, core_ids)

    frontend_repositories = SqliteRepositorySet(SqliteDatabase(tmp_path / "frontend.sqlite3"))
    frontend_repositories.migrate()
    # The owner/session rows live in one database; the second stack needs its own,
    # otherwise the session check rejects the context (context.py authentication).
    frontend_identity = IdentityService(
        frontend_repositories, local_setup_secret="one-time-setup-secret"
    )
    frontend_identity.initialize_local_owner("one-time-setup-secret", display_name="Local Owner")
    frontend_context = frontend_identity.context_from_session(
        frontend_identity.issue_local_session()
    )
    frontend_stack = _Stack(frontend_repositories, pages=_pages(frontend_ids))
    frontend_stack.seed_catalog(frontend_context, frontend_ids)

    core_binding = core_stack.register(context, request_key="register-core")
    frontend_binding = frontend_stack.register(frontend_context, request_key="register-frontend")

    with _internal_client(core_stack, context) as client:
        response = client.post(
            "/internal/v1/library/sync/plan",
            json={"binding_id": core_binding.binding_id, "request_key": "plan-core"},
        )
        assert response.status_code == 200, response.text
        core_plan_payload = response.json()["data"]
        response = client.post(
            "/internal/v1/library/sync/apply",
            json={
                "preview_id": core_plan_payload["preview_id"],
                "plan_digest": core_plan_payload["plan_digest"],
                "request_key": "apply-core",
            },
        )
        assert response.status_code == 200, response.text
        core_result_payload = response.json()["data"]

    frontend_plan = _plan(
        frontend_stack,
        frontend_context,
        frontend_binding.binding_id,
        request_key="plan-frontend",
    )
    frontend_result = _apply(
        frontend_stack, frontend_context, frontend_plan, request_key="apply-frontend"
    )
    frontend_plan_payload = _collection_plan_view(frontend_plan)
    frontend_result_payload = _collection_result_view(frontend_result)

    assert core_plan_payload["strategy"] == frontend_plan_payload["strategy"]
    assert core_plan_payload["completeness"] == frontend_plan_payload["completeness"]
    assert core_plan_payload["summary"] == frontend_plan_payload["summary"]
    assert core_plan_payload["summary"]["importable_items"] == BATCH_SIZE
    assert len(core_plan_payload["samples"]["importable"]) == 10
    # Operation/preview ids differ per run; the outcome must not.
    for key in (
        "status",
        "imported_items",
        "skipped_items",
        "failed_items",
        "total_items",
    ):
        assert core_result_payload[key] == frontend_result_payload[key]
    assert core_result_payload["imported_items"] == BATCH_SIZE
    assert core_result_payload["failed_items"] == 0
    assert core_result_payload["skipped_items"] == 0
    assert _library_count(sqlite_repositories, context) == BATCH_SIZE
    assert _library_count(frontend_repositories, frontend_context) == BATCH_SIZE


def test_plan_resolves_the_connected_binding_without_an_identifier(
    owner_and_context, sqlite_repositories
) -> None:
    """The sync tool resolves the signed-in account instead of asking for a binding ID."""

    _, _, _, context = owner_and_context
    external_ids = _batch_ids("subject", 2)
    stack = _Stack(sqlite_repositories, pages=_pages(external_ids))
    stack.seed_catalog(context, external_ids)
    binding = stack.register(context, request_key="register-auto")

    plan = _run(stack.sync.create_import_plan(context, request_key="plan-auto"))

    assert plan.summary.importable_items == len(external_ids)
    with sqlite_repositories.transaction() as tx:
        row = tx.execute(
            "SELECT binding_id FROM sync_runs WHERE request_key=?",
            ("plan-auto:snapshot",),
        ).fetchone()
    assert row is not None
    assert str(row["binding_id"]) == binding.binding_id

    with _internal_client(stack, context) as client:
        response = client.post(
            "/internal/v1/library/sync/plan",
            json={"request_key": "plan-auto-core"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["data"]["summary"]["importable_items"] == len(external_ids)


def test_plan_without_a_connected_account_is_rejected(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    stack = _Stack(sqlite_repositories, pages=[])

    with pytest.raises(ServiceError) as error:
        _run(stack.sync.create_import_plan(context, request_key="plan-none"))

    assert error.value.code == "account_not_connected"
