from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from tests.backend.support.fake_account_sync import (
    FakeConnector,
    RemoteCollectionPage,
    entry,
)
from tests.backend.support.fake_provider import (
    FakeLookup,
    entity,
    fake_policy,
    fake_registration,
)

from otakuneko_infrastructure.account_sync_repository import AccountSyncStore
from otakuneko_infrastructure.media_merge_repository import MediaMergeStore
from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.account_sync import AccountSyncService
from otakuneko_services.business_events import _event
from otakuneko_services.catalog import CatalogService
from otakuneko_services.contracts import ServiceError
from otakuneko_services.library import LibraryService
from otakuneko_services.media_collection import MediaCollectionService
from otakuneko_services.media_merge import MediaMergeService, MergeChoice


def _run(awaitable: Any) -> Any:
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


class _Stack:
    def __init__(self, repositories, *, connector: FakeConnector | None = None) -> None:
        lookup = FakeLookup(
            details={
                ("fake", "subject", "subject-1"): entity("subject-1", title="Title subject-1"),
            }
        )
        registration = fake_registration(
            "fake", lookup=lookup, importer=None, account_connector=connector
        )
        registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"fake"}))
        self.repositories = repositories
        self.catalog = CatalogService(repositories, registry)
        self.library = LibraryService(repositories)
        self.collection = MediaCollectionService(self.catalog, self.library)
        self.merge = MediaMergeService(
            MediaMergeStore(repositories), materializer=self.catalog.materialize_external_ref
        )
        self.account_sync = AccountSyncService(AccountSyncStore(repositories), providers=registry)


def _count(repositories: Any, table: str, where: str = "", params: tuple = ()) -> int:
    with repositories.transaction() as tx:
        row = tx.execute(f"SELECT COUNT(*) AS n FROM {table} {where}", params).fetchone()
    return int(row["n"])


def _events(repositories: Any, context: Any, **filters: Any) -> list[Any]:
    with repositories.transaction() as tx:
        rows = tx.list_business_events(
            context.tenant_id,
            context.authorization_subject_ref,
            **filters,
        )
    return [_event(row) for row in rows]


def test_collect_candidate_materializes_once_and_adds_library(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    stack = _Stack(sqlite_repositories)

    result = _run(
        stack.collection.collect(
            context,
            provider="fake",
            entity_type="subject",
            external_id="subject-1",
            status="completed",
            rating=8,
            tags=("favorite",),
            request_key="collect-1",
        )
    )

    assert result.materialization == "created"
    assert result.reused_media is False
    assert result.item.status == "completed"
    assert result.item.rating == 8
    assert result.item.media_id == result.media_id
    assert _count(sqlite_repositories, "media_items") == 1
    assert _count(sqlite_repositories, "library_items") == 1

    with pytest.raises(ServiceError, match="duplicate_library_item"):
        _run(
            stack.collection.collect(
                context,
                provider="fake",
                entity_type="subject",
                external_id="subject-1",
                request_key="collect-2",
            )
        )
    assert _count(sqlite_repositories, "media_items") == 1
    assert _count(sqlite_repositories, "library_items") == 1
    types = [event.event_type for event in _events(sqlite_repositories, context)]
    assert types.count("library.added") == 1


def _snapshot(context, stack: _Stack, connector: FakeConnector, *, key: str):
    bindings = _run(stack.account_sync.list_bindings(context))
    binding_id = next(
        (binding.binding_id for binding in bindings if binding.provider == "fake"),
        None,
    )
    if binding_id is None:
        binding = _run(
            stack.account_sync.register_binding(
                context,
                provider="fake",
                credential="user-token",
                request_key=f"{key}-binding",
            )
        )
        binding_id = binding.binding_id
    return _run(
        stack.account_sync.create_remote_snapshot(
            context,
            binding_id=binding_id,
            credential="user-token",
            request_key=key,
        )
    )


def _commit(merge, context, preview, choices, *, operation_key: str):
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=choices,
            request_key=f"{operation_key}-selection",
        )
    )
    confirmation_ref = _run(
        merge.issue_confirmation(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            operation_key=operation_key,
        )
    )
    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation_ref,
            request_key=operation_key,
        )
    )
    return receipt, tuple(item.selection_id for item in selections), confirmation_ref


def test_first_import_materializes_missing_media_and_keeps_history(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    connector = FakeConnector(
        pages=[
            RemoteCollectionPage(
                (
                    entry(
                        "subject-1",
                        status="completed",
                        rating=9,
                        episode_progress=3,
                        title="Imported Title",
                        media_type="anime",
                    ),
                )
            )
        ]
    )
    stack = _Stack(sqlite_repositories, connector=connector)
    snapshot = _snapshot(context, stack, connector, key="snap-1")
    preview = _run(stack.merge.create_preview(context, snapshot.snapshot_id, request_key="prev-1"))

    mapping = next(row for row in preview.fields if row.field == "__mapping__")
    assert mapping.classification == "mapping_missing"
    assert mapping.media_id is None
    assert "use_remote" in mapping.permitted_choices
    assert mapping.remote_value["title"] == "Imported Title"
    assert _count(sqlite_repositories, "media_items") == 0

    receipt, selection_ids, confirmation_ref = _commit(
        stack.merge,
        context,
        preview,
        (MergeChoice(mapping.item_id, "__mapping__", "use_remote"),),
        operation_key="merge-1",
    )

    assert receipt.status == "completed"
    assert receipt.items[0].media_id is not None
    assert _count(sqlite_repositories, "media_items") == 1
    with sqlite_repositories.transaction() as tx:
        item = tx.get_library_item(
            context.tenant_id,
            context.authorization_subject_ref,
            receipt.items[0].media_id,
        )
        progress = tx.get_progress(
            context.tenant_id,
            context.authorization_subject_ref,
            receipt.items[0].media_id,
            "episodic",
            "episode",
        )
    assert item is not None
    assert item["status"] == "completed"
    assert item["rating"] == 9
    assert progress is not None
    assert progress["payload"]["watched_count"] == 3

    events = _events(sqlite_repositories, context)
    imported = [event for event in events if event.event_type == "library.imported"]
    assert imported
    assert imported[0].occurred_at is None
    assert imported[0].source == "sync"
    assert imported[0].new_value["rating"] == 9
    assert any(event.event_type == "progress.updated" for event in events)

    replay = _run(
        stack.merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=selection_ids,
            confirmation_ref=confirmation_ref,
            request_key="merge-1",
        )
    )
    assert replay.operation_id == receipt.operation_id
    assert _count(sqlite_repositories, "media_items") == 1
    assert _count(sqlite_repositories, "library_items") == 1
    assert len(_events(sqlite_repositories, context, event_types=("library.imported",))) == 1


def test_remote_missing_remove_local_keeps_media(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    connector = FakeConnector(
        pages=[
            RemoteCollectionPage((entry("subject-1", status="completed", rating=8),)),
            RemoteCollectionPage(()),
        ]
    )
    stack = _Stack(sqlite_repositories, connector=connector)
    collected = _run(
        stack.collection.collect(
            context,
            provider="fake",
            entity_type="subject",
            external_id="subject-1",
            status="completed",
            request_key="collect-1",
        )
    )
    first = _snapshot(context, stack, connector, key="snap-1")
    connector.pages = [RemoteCollectionPage(())]
    second = _snapshot(context, stack, connector, key="snap-2")
    preview = _run(stack.merge.create_preview(context, second.snapshot_id, request_key="prev-2"))

    presence = next(row for row in preview.fields if row.field == "__remote_presence__")
    assert presence.classification == "remote_missing"
    assert presence.permitted_choices == ("keep_local", "remove_local", "skip")
    assert first.snapshot_id != second.snapshot_id

    receipt, _selection_ids, _confirmation_ref = _commit(
        stack.merge,
        context,
        preview,
        (MergeChoice(presence.item_id, "__remote_presence__", "remove_local"),),
        operation_key="merge-remove",
    )

    assert receipt.status == "completed"
    assert _count(sqlite_repositories, "library_items") == 0
    assert _count(sqlite_repositories, "media_items") == 1
    removed = _events(sqlite_repositories, context, event_types=("library.removed",))
    assert len(removed) == 1
    assert removed[0].media_id == collected.media_id


def test_collect_with_internal_scope_replays_for_a_sessionless_identity(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    stack = _Stack(sqlite_repositories)
    internal = replace(
        context,
        session_ref=None,
        auth_method="internal_harness",
        scopes=context.scopes | {"library.collect"},
    )

    first = _run(
        stack.collection.collect(
            internal,
            provider="fake",
            entity_type="subject",
            external_id="subject-1",
            status="completed",
            rating=8,
            request_key="collect-internal-1",
            internal_scope="library.collect",
        )
    )
    replay = _run(
        stack.collection.collect(
            internal,
            provider="fake",
            entity_type="subject",
            external_id="subject-1",
            status="completed",
            rating=8,
            request_key="collect-internal-1",
            internal_scope="library.collect",
        )
    )

    assert first.library_item_id == replay.library_item_id
    assert first.materialization == "created"
    assert replay.materialization == "existing"
    assert _count(sqlite_repositories, "media_items") == 1
    assert _count(sqlite_repositories, "library_items") == 1


def test_collect_requires_an_explicit_import_policy_for_read_only_providers(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    policy = replace(
        fake_policy(),
        catalog_persistence_allowed=False,
        explicit_import_allowed=False,
    )
    registration = fake_registration(
        "read-only",
        lookup=FakeLookup(),
        importer=None,
        policy=policy,
    )
    registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"read-only"}))
    collection = MediaCollectionService(
        CatalogService(sqlite_repositories, registry),
        LibraryService(sqlite_repositories),
    )

    with pytest.raises(ServiceError, match="storage_policy_blocked"):
        _run(
            collection.collect(
                context,
                provider="read-only",
                entity_type="subject",
                external_id="subject-1",
                request_key="collect-blocked",
            )
        )

    assert _count(sqlite_repositories, "media_items") == 0
    assert _count(sqlite_repositories, "library_items") == 0
