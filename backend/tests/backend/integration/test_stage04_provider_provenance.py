from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from tests.backend.support.fake_provider import (
    FakeImporter,
    FakeLookup,
    entity,
    fake_descriptor,
    fake_registration,
    search_item,
)

from otakuneko_infrastructure.account_sync_repository import AccountSyncStore
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.media_merge_repository import MediaMergeStore
from otakuneko_infrastructure.provider_registry import (
    ProviderConfig,
    ProviderRegistry,
    build_registry,
)
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_services.account_sync import (
    AccountConnectorPort,
    AccountSyncService,
    CollectionPageRequest,
    ConnectorDescriptor,
    RemoteCollectionEntry,
    RemoteCollectionPage,
)
from otakuneko_services.catalog import CatalogService
from otakuneko_services.contracts import ServiceError
from otakuneko_services.library import LibraryService
from otakuneko_services.media_merge import MediaMergeService, MergeChoice
from otakuneko_services.provider_contracts import (
    ProviderEntityRef,
    ProviderRegistration,
    ProviderSearchRequest,
)


def _run(awaitable):
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


class _FakeAccountConnector(AccountConnectorPort):
    def __init__(self, provider: str, entries: tuple[RemoteCollectionEntry, ...]) -> None:
        self.provider = provider
        self.page = RemoteCollectionPage(entries)

    def descriptor(self) -> ConnectorDescriptor:
        return ConnectorDescriptor(
            self.provider,
            frozenset({"status", "rating", "notes"}),
            account_scopes=("read:collection",),
        )

    async def verify_credential(self, credential: str) -> str:
        if not credential:
            raise ValueError("credential required")
        return "independent-fake-account"

    async def read_collection_page(self, request: CollectionPageRequest) -> RemoteCollectionPage:
        assert request.credential
        return self.page


def _registration(
    provider: str,
    *,
    lookup: FakeLookup,
    connector: AccountConnectorPort | None = None,
) -> ProviderRegistration:
    capabilities = {"lookup_search", "lookup_detail"}
    scopes: tuple[str, ...] = ()
    if connector is not None:
        capabilities.add("account_connector")
        scopes = ("read:collection",)
    descriptor = replace(
        fake_descriptor(provider, capabilities=frozenset(capabilities)),
        min_account_scopes=scopes,
    )
    return ProviderRegistration(descriptor, lookup=lookup, account_connector=connector)


def test_bangumi_account_connector_is_available_from_the_provider_registry():
    registry = build_registry([ProviderConfig("bangumi", enabled=True, user_agent="test-app")])

    descriptor = registry.descriptor("bangumi")
    connector = registry.account_connector("bangumi")

    assert descriptor is not None
    assert "account_connector" in descriptor.capabilities
    assert descriptor.min_account_scopes == ("read:collection",)
    assert connector is not None
    assert connector.descriptor().provider == "bangumi"


def test_provider_registry_rejects_connector_registered_under_another_provider_id():
    provider = "registered-provider"
    lookup = FakeLookup()
    connector = _FakeAccountConnector("different-provider", ())
    registration = _registration(provider, lookup=lookup, connector=connector)

    with pytest.raises(ValueError, match="mismatched account connector"):
        ProviderRegistry([registration], enabled_provider_ids=frozenset({provider}))


def test_second_provider_search_detail_snapshot_preview_and_merge_use_shared_services(
    owner_and_context, sqlite_repositories, tmp_path
):
    _, _, _, context = owner_and_context
    provider = "independent-fake"
    ref = ProviderEntityRef(provider, "subject", "work-17")
    provider_entity = entity("work-17", provider=provider, title="A Separate Work")
    lookup = FakeLookup(
        search_items=(search_item("work-17", provider=provider, title="A Separate Work"),),
        details={ref.key(): provider_entity},
    )
    connector = _FakeAccountConnector(
        provider,
        (
            RemoteCollectionEntry(
                ref,
                {"status": "completed"},
                remote_version="revision-2",
                remote_updated_at="2026-11-04T00:00:00Z",
            ),
        ),
    )
    registration = _registration(provider, lookup=lookup, connector=connector)
    registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({provider}))
    catalog = CatalogService(sqlite_repositories, registry)
    accounts = AccountSyncService(AccountSyncStore(sqlite_repositories), providers=registry)

    provider_search = registry.lookup_source(f"{provider}.api")
    assert provider_search is lookup
    search = _run(provider_search.search(ProviderSearchRequest(query="A Separate Work", limit=10)))
    assert len(search.items) == 1
    assert search.items[0].ref.provider == provider

    media = _run(catalog.ensure_external_entity(_maintain(context), ref))
    assert media.title == "A Separate Work"
    assert lookup.calls
    assert lookup.details[ref.key()].ref.provider == provider

    library = LibraryService(sqlite_repositories)
    library_item = _run(
        library.add(context, media.media_id, expected_revision=0, request_key="independent-library")
    )
    library_item = _run(
        library.update_item(
            context,
            library_item.library_item_id,
            {"custom_title": "Owner's Title"},
            expected_revision=library_item.revision,
            request_key="independent-local-title",
        )
    )
    binding = _run(
        accounts.register_binding(
            context,
            provider=provider,
            credential="fake-user-token",
            request_key="f2-test_stage04_provider_provenance-171-register_binding",
        )
    )
    snapshot = _run(
        accounts.create_remote_snapshot(
            context,
            binding_id=binding.binding_id,
            credential="fake-user-token",
            request_key="independent-snapshot",
        )
    )
    assert snapshot.provider == provider
    assert snapshot.items[0].resolved_media_id == media.media_id

    merge = MediaMergeService(MediaMergeStore(sqlite_repositories))
    preview = _run(
        merge.create_preview(
            context,
            snapshot.snapshot_id,
            request_key="f2-test_stage04_provider_provenance-185-create_preview",
        )
    )
    status_field = next(
        field
        for field in preview.fields
        if field.external_id == "work-17" and field.field == "status"
    )
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(MergeChoice(status_field.item_id, "status", "use_remote"),),
            request_key="independent-selection",
        )
    )
    confirmation = _run(
        merge.issue_confirmation(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            operation_key="independent-merge",
        )
    )
    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="independent-merge",
        )
    )

    assert receipt.status == "completed"
    merged_item = _run(library.get_item(context, library_item.library_item_id))
    assert merged_item.status == "completed"
    assert merged_item.media_title == "Owner's Title"
    assert merged_item.media_title_source == "local"

    backup_path = tmp_path / "restored-business.sqlite3"
    source = sqlite3.connect(sqlite_repositories.database.path)
    backup = sqlite3.connect(backup_path)
    try:
        source.backup(backup)
    finally:
        source.close()
        backup.close()
    restored_repositories = SqliteRepositorySet(SqliteDatabase(backup_path))
    restored_repositories.migrate()
    restored_item = _run(
        LibraryService(restored_repositories).get_item(context, library_item.library_item_id)
    )
    restored_receipt = _run(
        MediaMergeService(MediaMergeStore(restored_repositories)).get_receipt_by_key(
            context, "independent-merge"
        )
    )
    assert restored_item == merged_item
    assert restored_receipt == receipt


def test_search_only_provider_is_usable_without_account_capability(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    provider = "search-only"
    lookup = FakeLookup(
        search_items=(search_item("catalog-1", provider=provider, title="Search Result"),),
        details={
            (provider, "subject", "catalog-1"): entity(
                "catalog-1", provider=provider, title="Search Result"
            )
        },
    )
    registry = ProviderRegistry(
        [_registration(provider, lookup=lookup)], enabled_provider_ids=frozenset({provider})
    )
    accounts = AccountSyncService(AccountSyncStore(sqlite_repositories), providers=registry)

    provider_search = registry.lookup_source(f"{provider}.api")
    assert provider_search is lookup
    result = _run(provider_search.search(ProviderSearchRequest(query="Search Result")))

    assert len(result.items) == 1
    assert registry.account_connector(provider) is None
    with pytest.raises(ServiceError, match="unsupported/provider_capability_unavailable"):
        _run(
            accounts.register_binding(
                context,
                provider=provider,
                credential="not-used",
                request_key="f2-test_stage04_provider_provenance-274-register_binding",
            )
        )


def test_catalog_title_provenance_is_stable_and_user_title_override_is_local(
    owner_and_context, sqlite_repositories, monkeypatch
):
    _, _, _, context = owner_and_context
    import otakuneko_services.catalog as catalog_module

    registry = ProviderRegistry(
        [
            fake_registration("provider-a", importer=FakeImporter([])),
            fake_registration("provider-b", importer=FakeImporter([])),
        ],
        enabled_provider_ids=frozenset({"provider-a", "provider-b"}),
    )
    catalog = CatalogService(sqlite_repositories, registry)
    observed_at = {"value": datetime(2026, 11, 1, tzinfo=UTC)}
    monkeypatch.setattr(catalog_module, "utc_now", lambda: observed_at["value"])

    _run(
        catalog.import_entities(
            _maintain(context),
            provider_id="provider-a",
            snapshot_version="a-v1",
            entities=[
                replace(
                    entity("a-1", provider="provider-a", title="Provider A Title"),
                    source_updated_at="2026-10-31T00:00:00Z",
                )
            ],
        )
    )
    with sqlite_repositories.transaction() as tx:
        row = tx.execute(
            "SELECT media_id FROM media_external_refs "
            "WHERE provider='provider-a' AND external_id='a-1'"
        ).fetchone()
    media_id = str(row["media_id"])
    _run(
        catalog.link_external_ref(
            _maintain(context), media_id, ProviderEntityRef("provider-b", "subject", "b-1")
        )
    )

    observed_at["value"] = datetime(2026, 11, 2, tzinfo=UTC)
    _run(
        catalog.import_entities(
            _maintain(context),
            provider_id="provider-b",
            snapshot_version="b-v1",
            entities=[
                replace(
                    entity("b-1", provider="provider-b", title="Provider B Title"),
                    source_updated_at="2026-11-01T00:00:00Z",
                )
            ],
        )
    )
    latest_details = _run(catalog.get_media(context, media_id))
    assert latest_details.media.title == "Provider B Title"
    assert latest_details.media.title_source == "provider-b.archive"
    assert {title.source for title in latest_details.titles} == {
        "provider-a.archive",
        "provider-b.archive",
    }
    title_sources = {title.source: title for title in latest_details.titles}
    assert title_sources["provider-a.archive"].observed_at.startswith("2026-11-01")
    assert title_sources["provider-b.archive"].observed_at.startswith("2026-11-02")
    assert title_sources["provider-b.archive"].source_updated_at == "2026-11-01T00:00:00Z"

    library = LibraryService(sqlite_repositories)
    item = _run(library.add(context, media_id, expected_revision=0, request_key="title-library"))
    customized = _run(
        library.update_item(
            context,
            item.library_item_id,
            {"custom_title": "My Local Title"},
            expected_revision=item.revision,
            request_key="title-customize",
        )
    )
    assert customized.custom_title == "My Local Title"
    assert customized.media_title == "My Local Title"
    assert customized.media_title_source == "local"

    observed_at["value"] = datetime(2026, 11, 3, tzinfo=UTC)
    for provider, external_id, title in (
        ("provider-a", "a-1", "Provider A Refreshed"),
        ("provider-b", "b-1", "Provider B Refreshed"),
    ):
        _run(
            catalog.import_entities(
                _maintain(context),
                provider_id=provider,
                snapshot_version=f"{provider}-tie",
                entities=[entity(external_id, provider=provider, title=title)],
            )
        )

    tied_details = _run(catalog.get_media(context, media_id))
    assert tied_details.media.title == "Provider A Refreshed"
    assert tied_details.media.title_source == "provider-a.archive"
    still_customized = _run(library.get_item(context, item.library_item_id))
    assert still_customized.media_title == "My Local Title"
    assert still_customized.media_title_source == "local"
