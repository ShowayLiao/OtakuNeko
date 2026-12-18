"""Regression: the 814-entry Bangumi import that timed out on 2026-11-28.

The earlier acceptance test seeded local media first, so every entry was created from
``__library_item__`` and never exercised the mapping-missing path. The real import had
no local Bangumi media at all: each entry needed a local media row built from the
remote snapshot, and the old implementation resolved every one of them through an
online provider detail lookup, which blew the 120 s MCP timeout.

These tests cover the path that actually failed, against SQLite:

* 814 entries with no local media mapping import from the verified snapshot without a
  single provider detail lookup,
* an import interrupted mid-way keeps its pending item receipts and resumes under the
  original request key without importing anything twice,
* the reconciliation query reports the receipt of the original request key so a
  timed-out Run can distinguish "already imported" from "not applied".
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from tests.backend.support.fake_account_sync import (
    FakeConnector,
    RemoteCollectionPage,
    entry,
)
from tests.backend.support.fake_provider import (
    FakeImporter,
    FakeLookup,
    fake_registration,
)

from harness_adapters.business.definitions import LIBRARY_SYNC_APPLY_CAPABILITY_ID
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import ReconciliationOutcome
from harness_core.contracts.tools import ToolInvocation
from otakuneko_backend.library_sync_reconciliation import LibrarySyncReconciler
from otakuneko_infrastructure.account_sync_repository import AccountSyncStore
from otakuneko_infrastructure.media_merge_repository import MediaMergeStore
from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.account_sync import AccountSyncService
from otakuneko_services.catalog import CatalogService
from otakuneko_services.collection_sync import IMPORT_ONLY_STRATEGY, CollectionSyncService
from otakuneko_services.library import LibraryService
from otakuneko_services.media_merge import MediaMergeService

BATCH_SIZE = 814
PAGE_SIZE = 50
INTERRUPT_AFTER = 20


def _run(awaitable: Any) -> Any:
    return asyncio.run(awaitable)


class _MemoryCredentials:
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


class _CountingLookup(FakeLookup):
    """Fails the test if the batch import queries provider details for an entry."""

    def __init__(self) -> None:
        super().__init__()
        self.detail_requests: list[Any] = []

    async def get_entity(self, request: Any) -> Any:
        self.detail_requests.append(request)
        raise AssertionError("an import from a verified snapshot must not look up provider details")


class _UnmappedStack:
    """The production wiring: catalog-backed materializer, no pre-seeded media rows."""

    def __init__(self, repositories: Any, *, pages: list[RemoteCollectionPage]) -> None:
        self.repositories = repositories
        self.connector = FakeConnector(pages=pages)
        self.lookup = _CountingLookup()
        registration = fake_registration(
            "fake",
            importer=FakeImporter([]),
            lookup=self.lookup,
            account_connector=self.connector,
        )
        self.registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"fake"}))
        self.catalog = CatalogService(repositories, self.registry)
        self.library = LibraryService(repositories)
        self.merge = MediaMergeService(
            MediaMergeStore(repositories),
            materializer=self.catalog.materialize_external_ref,
        )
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

    def plan(self, context: Any, binding_id: str, *, request_key: str) -> Any:
        return _run(
            self.sync.create_import_plan(context, binding_id=binding_id, request_key=request_key)
        )

    def apply(self, context: Any, plan: Any, *, request_key: str) -> Any:
        return _run(
            self.sync.apply_import_plan(
                context,
                preview_id=plan.preview_id,
                plan_digest=plan.plan_digest,
                request_key=request_key,
            )
        )


def _pages(external_ids: list[str]) -> list[RemoteCollectionPage]:
    pages: list[RemoteCollectionPage] = []
    for start in range(0, len(external_ids), PAGE_SIZE):
        chunk = external_ids[start : start + PAGE_SIZE]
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
                next_cursor=str(start // PAGE_SIZE + 1) if has_next else None,
                completeness="complete",
            )
        )
    return pages


def _batch_ids(prefix: str, size: int = BATCH_SIZE) -> list[str]:
    return [f"{prefix}-{index:04d}" for index in range(size)]


def _media_count(repositories: Any) -> int:
    with repositories.transaction() as tx:
        row = tx.execute(
            "SELECT COUNT(*) AS count FROM media_external_refs "
            "WHERE provider='fake' AND entity_type='subject'"
        ).fetchone()
    assert row is not None
    return int(row["count"])


def _library_count(repositories: Any, context: Any) -> int:
    with repositories.transaction() as tx:
        row = tx.execute(
            "SELECT COUNT(*) AS count FROM library_items WHERE tenant_id=? AND owner_id=?",
            (context.tenant_id, context.authorization_subject_ref),
        ).fetchone()
    assert row is not None
    return int(row["count"])


def _execution_context(context: Any) -> ExecutionContext:
    return ExecutionContext(
        principal_id=context.principal_id,
        principal_kind="user",
        tenant_id=context.tenant_id,
        roles=frozenset(),
        scopes=frozenset({"library.sync.apply"}),
        run_id="run-reconcile",
        trace_id="trace-reconcile",
        session_id="session-reconcile",
        capability_allowlist=frozenset({LIBRARY_SYNC_APPLY_CAPABILITY_ID}),
        policy_version="policy-reconcile",
        authorization_subject_ref=context.authorization_subject_ref,
        delegation_ref=context.delegation_ref,
    )


def _invocation(context: Any, *, preview_id: str, plan_digest: str, request_key: str) -> Any:
    return ToolInvocation(
        invocation_id="invocation-reconcile",
        run_id="run-reconcile",
        step_id="step-reconcile",
        model_call_id="call-reconcile",
        capability_id=LIBRARY_SYNC_APPLY_CAPABILITY_ID,
        capability_version="1.0.0",
        action_id="apply",
        arguments={
            "preview_id": preview_id,
            "plan_digest": plan_digest,
            "request_key": request_key,
        },
        trusted_principal_id=context.principal_id,
        trusted_tenant_id=context.tenant_id,
        trusted_scopes=frozenset({"library.sync.apply"}),
        idempotency_key="idempotency-reconcile",
        trusted_authorization_subject_ref=context.authorization_subject_ref,
        trusted_delegation_ref=context.delegation_ref,
    )


def _stack(
    owner_and_context: Any, sqlite_repositories: Any, *, prefix: str
) -> tuple[Any, Any, Any]:
    _, _, _, context = owner_and_context
    external_ids = _batch_ids(prefix)
    stack = _UnmappedStack(sqlite_repositories, pages=_pages(external_ids))
    binding = stack.register(context, request_key=f"register-{prefix}")
    plan = stack.plan(context, binding.binding_id, request_key=f"plan-{prefix}")
    return stack, context, plan


def test_814_entries_without_local_media_import_from_the_snapshot_without_lookups(
    owner_and_context, sqlite_repositories
) -> None:
    stack, context, plan = _stack(owner_and_context, sqlite_repositories, prefix="unmapped")

    # Every entry has no local media, so the plan imports from the remote snapshot.
    assert plan.strategy == IMPORT_ONLY_STRATEGY
    assert plan.completeness == "complete"
    assert plan.summary.importable_items == BATCH_SIZE
    assert plan.summary.existing_items == 0
    assert plan.summary.manual_items == 0
    assert all(choice.field == "__mapping__" for choice in plan.choices)
    assert all(choice.choice == "use_remote" for choice in plan.choices)
    assert _media_count(sqlite_repositories) == 0

    result = stack.apply(context, plan, request_key="apply-unmapped")

    assert result.status == "completed"
    assert result.imported_items == BATCH_SIZE
    assert result.failed_items == 0
    assert result.skipped_items == 0
    assert result.pending_items == 0
    assert result.total_items == BATCH_SIZE
    # The snapshot's Bangumi id/title/type were enough; no entry needed a detail call.
    assert stack.lookup.detail_requests == []
    assert _media_count(sqlite_repositories) == BATCH_SIZE
    assert _library_count(sqlite_repositories, context) == BATCH_SIZE


def test_interrupted_import_resumes_pending_entries_under_the_same_request_key(
    owner_and_context, sqlite_repositories, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack, context, plan = _stack(owner_and_context, sqlite_repositories, prefix="resume")
    original = MediaMergeService._apply_item
    state = {"completed": 0, "interrupt_at": INTERRUPT_AFTER}

    def _interrupting_apply_item(
        self: MediaMergeService,
        tx: Any,
        context: Any,
        operation: Any,
        preview: Any,
        binding: Any,
        receipt: Any,
        valid_fields: Any,
        item_selections: Any,
        *,
        resolved_media_id: str | None = None,
    ) -> Any:
        if state["interrupt_at"] is not None and state["completed"] >= state["interrupt_at"]:
            # Stand-in for the 120 s budget cancelling the run mid-import.
            raise asyncio.CancelledError()
        state["completed"] += 1
        return original(
            self,
            tx,
            context,
            operation,
            preview,
            binding,
            receipt,
            valid_fields,
            item_selections,
            resolved_media_id=resolved_media_id,
        )

    monkeypatch.setattr(MediaMergeService, "_apply_item", _interrupting_apply_item)
    with pytest.raises(asyncio.CancelledError):
        stack.apply(context, plan, request_key="apply-resume")

    # The interrupted run left the operation and its item receipts pending.
    interrupted = _run(stack.merge.get_receipt_by_key(context, request_key="apply-resume"))
    assert interrupted.status == "pending"
    assert sum(item.status == "completed" for item in interrupted.items) == INTERRUPT_AFTER
    pending = sum(item.status == "pending" for item in interrupted.items)
    assert pending == BATCH_SIZE - INTERRUPT_AFTER
    assert _library_count(sqlite_repositories, context) == INTERRUPT_AFTER

    # The reconciler must not claim success for a receipt that is still pending.
    reconciler = LibrarySyncReconciler(stack.sync)
    invocation = _invocation(
        context,
        preview_id=plan.preview_id,
        plan_digest=plan.plan_digest,
        request_key="apply-resume",
    )
    observation = _run(reconciler.query_outcome(invocation, _execution_context(context)))
    assert observation.outcome is ReconciliationOutcome.CONFIRMED_NOT_APPLIED

    # Confirming the original execution stopped, the same request key resumes only
    # the pending entries instead of importing the batch a second time.
    state["interrupt_at"] = None
    resumed = stack.apply(context, plan, request_key="apply-resume")

    assert resumed.status == "completed"
    assert resumed.imported_items == BATCH_SIZE
    assert resumed.failed_items == 0
    assert resumed.pending_items == 0
    assert _media_count(sqlite_repositories) == BATCH_SIZE
    assert _library_count(sqlite_repositories, context) == BATCH_SIZE
    receipt = _run(stack.merge.get_receipt_by_key(context, request_key="apply-resume"))
    assert receipt.status == "completed"
    assert {item.status for item in receipt.items} == {"completed"}
    assert len(receipt.items) == BATCH_SIZE


def test_reconciliation_query_reports_the_receipt_of_the_original_request_key(
    owner_and_context, sqlite_repositories
) -> None:
    stack, context, plan = _stack(owner_and_context, sqlite_repositories, prefix="query")
    reconciler = LibrarySyncReconciler(stack.sync)
    execution_context = _execution_context(context)

    # Nothing was submitted for this key yet, so the import was not applied.
    not_applied = _run(
        reconciler.query_outcome(
            _invocation(
                context,
                preview_id=plan.preview_id,
                plan_digest=plan.plan_digest,
                request_key="apply-query",
            ),
            execution_context,
        )
    )
    assert not_applied.outcome is ReconciliationOutcome.CONFIRMED_NOT_APPLIED

    stack.apply(context, plan, request_key="apply-query")

    # After a timeout the receipt proves the import already ran; the envelope matches
    # what the media MCP server returns on success (unwrap_result_data is off).
    succeeded = _run(
        reconciler.query_outcome(
            _invocation(
                context,
                preview_id=plan.preview_id,
                plan_digest=plan.plan_digest,
                request_key="apply-query",
            ),
            execution_context,
        )
    )
    assert succeeded.outcome is ReconciliationOutcome.CONFIRMED_SUCCEEDED
    assert succeeded.output is not None
    assert succeeded.output["ok"] is True
    assert succeeded.output["error"] is None
    data = succeeded.output["data"]
    assert data["status"] == "completed"
    assert data["imported_items"] == BATCH_SIZE
    assert data["pending_items"] == 0
    assert data["total_items"] == BATCH_SIZE


def test_reconciliation_stays_unknown_while_the_original_import_is_running(
    owner_and_context, sqlite_repositories, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack, context, plan = _stack(owner_and_context, sqlite_repositories, prefix="running")
    reconciler = LibrarySyncReconciler(stack.sync)
    monkeypatch.setattr(stack.sync, "is_import_active", lambda request_key: True)

    observation = _run(
        reconciler.query_outcome(
            _invocation(
                context,
                preview_id=plan.preview_id,
                plan_digest=plan.plan_digest,
                request_key="apply-running",
            ),
            _execution_context(context),
        )
    )

    assert observation.outcome is ReconciliationOutcome.UNKNOWN


def test_concurrent_apply_for_the_same_request_key_is_rejected(
    owner_and_context, sqlite_repositories
) -> None:
    stack, context, plan = _stack(owner_and_context, sqlite_repositories, prefix="concurrent")
    stack.sync._active_imports.add("apply-concurrent")

    with pytest.raises(Exception) as error:
        stack.apply(context, plan, request_key="apply-concurrent")

    assert getattr(error.value, "code", None) == "import_in_progress"
