from __future__ import annotations

import asyncio
from typing import Any

import pytest
from tests.backend.support.fake_account_sync import (
    FakeConnector,
    RemoteCollectionPage,
    entry,
    setup_account_sync,
)

from otakuneko_services.account_sync import RemoteCollectionEntry
from otakuneko_services.contracts import ServiceError
from otakuneko_services.provider_contracts import ProviderEntityRef


def _run(awaitable: Any):
    return asyncio.run(awaitable)


def _pages(
    page_count: int,
    per_page: int,
    *,
    first_completeness: str = "complete",
) -> list[RemoteCollectionPage]:
    pages: list[RemoteCollectionPage] = []
    for page_index in range(page_count):
        entries = tuple(
            entry(
                f"subject-{page_index:03d}-{item_index:02d}",
                status="completed",
                rating=7,
                title=f"Title {page_index}-{item_index}",
                media_type="anime",
            )
            for item_index in range(per_page)
        )
        pages.append(
            RemoteCollectionPage(
                entries,
                next_cursor=str(page_index + 1) if page_index + 1 < page_count else None,
                completeness=first_completeness if page_index == 0 else "complete",
            )
        )
    return pages


def _binding(account_sync, context, connector: FakeConnector, *, request_key: str):
    binding = _run(
        account_sync.register_binding(
            context,
            provider="fake",
            credential="user-token",
            request_key=request_key,
        )
    )
    connector.credential_checks.clear()
    return binding


def _snapshot(account_sync, context, binding_id: str, *, request_key: str):
    return _run(
        account_sync.create_remote_snapshot(
            context,
            binding_id=binding_id,
            credential="user-token",
            request_key=request_key,
        )
    )


def _sync_run_row(repositories, binding_id: str, request_key: str):
    with repositories.transaction() as tx:
        return tx.execute(
            "SELECT * FROM sync_runs WHERE binding_id=? AND request_key=?",
            (binding_id, request_key),
        ).fetchone()


def _snapshot_item_rows(repositories, snapshot_id: str):
    with repositories.transaction() as tx:
        return tx.execute(
            "SELECT * FROM remote_snapshot_items WHERE snapshot_id=? ORDER BY external_id",
            (snapshot_id,),
        ).fetchall()


def test_full_pagination_reads_every_page(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    connector = FakeConnector(pages=_pages(120, 50))
    account_sync, _catalog = setup_account_sync(sqlite_repositories, connector)
    binding = _binding(account_sync, context, connector, request_key="f2-resume-1-register")

    snapshot = _snapshot(account_sync, context, binding.binding_id, request_key="snapshot-long")

    assert snapshot.completeness == "complete"
    assert snapshot.entry_count == 6000
    assert len(snapshot.items) == 6000
    assert len(connector.read_requests) == 120
    assert [request.cursor for request in connector.read_requests] == [
        None,
        *(str(index) for index in range(1, 120)),
    ]
    assert len(connector.credential_checks) == 1

    run = _sync_run_row(sqlite_repositories, binding.binding_id, "snapshot-long")
    assert run is not None
    assert run["status"] == "completed"
    assert run["phase"] == "snapshot_created"
    assert run["page_count"] == 120
    assert run["entry_count"] == 6000
    assert run["completeness"] == "complete"
    assert str(run["snapshot_id"]) == snapshot.snapshot_id
    assert run["completed_at"] is not None
    assert run["error_code"] is None


def test_interrupted_run_resumes_from_persisted_cursor(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    connector = FakeConnector(
        pages=[
            RemoteCollectionPage(
                (entry(f"subject-{index}", title=f"Title {index}", media_type="anime"),),
                next_cursor=str(index + 1) if index + 1 < 6 else None,
            )
            for index in range(6)
        ]
    )
    connector.fail_on_page_indexes = {2}
    account_sync, _catalog = setup_account_sync(sqlite_repositories, connector)
    binding = _binding(account_sync, context, connector, request_key="f2-resume-2-register")

    with pytest.raises(ServiceError, match="provider_timeout"):
        _snapshot(account_sync, context, binding.binding_id, request_key="snapshot-resume")

    failed_run = _sync_run_row(sqlite_repositories, binding.binding_id, "snapshot-resume")
    assert failed_run is not None
    assert failed_run["status"] == "failed"
    assert failed_run["error_code"] == "provider_timeout"
    assert failed_run["phase"] == "fetching"
    assert failed_run["cursor"] == "2"
    assert failed_run["page_count"] == 2
    assert failed_run["entry_count"] == 2
    staged_snapshot_id = str(failed_run["snapshot_id"])
    assert staged_snapshot_id
    partial_rows = _snapshot_item_rows(sqlite_repositories, staged_snapshot_id)
    assert len(partial_rows) == 2
    assert [request.cursor for request in connector.read_requests] == [None, "1"]
    assert len(connector.credential_checks) == 1

    connector.fail_on_page_indexes = set()
    snapshot = _snapshot(account_sync, context, binding.binding_id, request_key="snapshot-resume")

    assert snapshot.snapshot_id == staged_snapshot_id
    assert snapshot.completeness == "complete"
    assert snapshot.entry_count == 6
    assert len(snapshot.items) == 6
    assert [request.cursor for request in connector.read_requests[2:]] == ["2", "3", "4", "5"]
    assert len(connector.credential_checks) == 2

    completed_run = _sync_run_row(sqlite_repositories, binding.binding_id, "snapshot-resume")
    assert completed_run is not None
    assert completed_run["status"] == "completed"
    assert completed_run["phase"] == "snapshot_created"
    assert completed_run["completeness"] == "complete"
    assert completed_run["cursor"] is None
    assert completed_run["entry_count"] == 6

    request_count = len(connector.read_requests)
    replay = _snapshot(account_sync, context, binding.binding_id, request_key="snapshot-resume")
    assert replay.snapshot_id == snapshot.snapshot_id
    assert len(connector.read_requests) == request_count
    assert len(connector.credential_checks) == 2


def test_snapshot_items_capture_remote_title_media_type_and_optional_fields(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    rich = RemoteCollectionEntry(
        ProviderEntityRef("fake", "subject", "subject-rich"),
        {
            "status": "completed",
            "rating": 8,
            "notes": "great",
            "episode_progress": 12,
            "volume_progress": 3,
            "updated_at": "2026-11-01T00:00:00Z",
            "tags": ["科幻", "动画"],
            "collection_created_at": "2020-01-02T03:04:05Z",
            "private": True,
            "subject_type": 2,
        },
        "remote-v1",
        "2026-11-01T00:00:00Z",
        title="星际牛仔",
        media_type="anime",
    )
    sparse = entry("subject-sparse")
    connector = FakeConnector(pages=[RemoteCollectionPage((rich, sparse))])
    account_sync, _catalog = setup_account_sync(sqlite_repositories, connector)
    binding = _binding(account_sync, context, connector, request_key="f2-resume-3-register")

    snapshot = _snapshot(account_sync, context, binding.binding_id, request_key="snapshot-fields")

    items = {item.external_id: item for item in snapshot.items}
    assert items["subject-rich"].fields == rich.fields
    assert items["subject-rich"].remote_title == "星际牛仔"
    assert items["subject-rich"].remote_media_type == "anime"
    assert items["subject-sparse"].fields == {}
    assert items["subject-sparse"].remote_title is None
    assert items["subject-sparse"].remote_media_type is None

    rows = {
        str(row["external_id"]): row
        for row in _snapshot_item_rows(sqlite_repositories, snapshot.snapshot_id)
    }
    assert rows["subject-rich"]["remote_title"] == "星际牛仔"
    assert rows["subject-rich"]["remote_media_type"] == "anime"
    assert rows["subject-sparse"]["remote_title"] is None
    assert rows["subject-sparse"]["remote_media_type"] is None


def test_partial_page_keeps_partial_completeness(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    pages = [
        RemoteCollectionPage(
            (entry("subject-1"), entry("subject-2")),
            next_cursor="1",
            completeness="partial",
        ),
        RemoteCollectionPage((entry("subject-3"),)),
    ]
    connector = FakeConnector(pages=pages)
    account_sync, _catalog = setup_account_sync(sqlite_repositories, connector)
    binding = _binding(account_sync, context, connector, request_key="f2-resume-4-register")

    snapshot = _snapshot(account_sync, context, binding.binding_id, request_key="snapshot-partial")

    assert snapshot.completeness == "partial"
    assert snapshot.entry_count == 3
    assert [item.external_id for item in snapshot.items] == [
        "subject-1",
        "subject-2",
        "subject-3",
    ]
    run = _sync_run_row(sqlite_repositories, binding.binding_id, "snapshot-partial")
    assert run is not None
    assert run["status"] == "partial"
    assert run["phase"] == "snapshot_created"
    assert run["completeness"] == "partial"


def test_invalid_optional_field_types_are_rejected(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    connector = FakeConnector(pages=[RemoteCollectionPage((entry("subject-bad", tags=[1, 2]),))])
    account_sync, _catalog = setup_account_sync(sqlite_repositories, connector)
    binding = _binding(account_sync, context, connector, request_key="f2-resume-6-register")

    with pytest.raises(ServiceError, match="provider_invalid_response"):
        _snapshot(account_sync, context, binding.binding_id, request_key="snapshot-invalid")

    run = _sync_run_row(sqlite_repositories, binding.binding_id, "snapshot-invalid")
    assert run is not None
    assert run["status"] == "failed"
    assert run["error_code"] == "provider_invalid_response"


def test_page_budget_is_persisted_and_resumable(owner_and_context, sqlite_repositories):
    import otakuneko_services.account_sync as account_sync_module

    _, _, _, context = owner_and_context
    connector = FakeConnector(pages=_pages(3, 1))
    account_sync, _catalog = setup_account_sync(sqlite_repositories, connector)
    binding = _binding(account_sync, context, connector, request_key="f2-resume-5-register")

    original_max_pages = account_sync_module.MAX_PAGES
    account_sync_module.MAX_PAGES = 1
    try:
        first = _snapshot(account_sync, context, binding.binding_id, request_key="snapshot-budget")
        assert first.completeness == "partial"
        assert first.entry_count == 1
        run = _sync_run_row(sqlite_repositories, binding.binding_id, "snapshot-budget")
        assert run is not None
        assert run["status"] == "running"
        assert run["phase"] == "fetching"
        assert run["cursor"] == "1"
        assert run["page_count"] == 1
        assert run["entry_count"] == 1

        account_sync_module.MAX_PAGES = original_max_pages
        resumed = _snapshot(
            account_sync, context, binding.binding_id, request_key="snapshot-budget"
        )
        assert resumed.snapshot_id == first.snapshot_id
        assert resumed.completeness == "complete"
        assert resumed.entry_count == 3
        completed_run = _sync_run_row(sqlite_repositories, binding.binding_id, "snapshot-budget")
        assert completed_run is not None
        assert completed_run["status"] == "completed"
        assert completed_run["phase"] == "snapshot_created"
    finally:
        account_sync_module.MAX_PAGES = original_max_pages
