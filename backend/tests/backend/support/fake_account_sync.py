from __future__ import annotations

from dataclasses import replace
from typing import Any

from tests.backend.support.fake_provider import (
    FakeImporter,
    entity,
    fake_registration,
)

from otakuneko_infrastructure.account_sync_repository import AccountSyncStore
from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.account_sync import (
    AccountConnectorPort,
    AccountSyncService,
    CollectionPageRequest,
    ConnectorDescriptor,
    RemoteCollectionEntry,
    RemoteCollectionPage,
)
from otakuneko_services.catalog import CatalogSearchRequest, CatalogService
from otakuneko_services.contracts import ServiceRequestContext
from otakuneko_services.provider_contracts import ProviderEntityRef, ProviderError


def maintain(context: ServiceRequestContext) -> ServiceRequestContext:
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


class FakeConnector(AccountConnectorPort):
    def __init__(
        self,
        *,
        pages: list[RemoteCollectionPage] | None = None,
        external_account_id: str = "remote-user",
    ) -> None:
        self.pages = pages or [RemoteCollectionPage(())]
        self.external_account_id = external_account_id
        self.read_requests: list[CollectionPageRequest] = []
        self.credential_checks: list[str] = []
        self.fail_on_page_indexes: set[int] = set()
        self.pushes: list[Any] = []

    def descriptor(self) -> ConnectorDescriptor:
        return ConnectorDescriptor(
            "fake",
            frozenset(
                {
                    "status",
                    "rating",
                    "notes",
                    "episode_progress",
                    "volume_progress",
                    "updated_at",
                    "tags",
                    "collection_created_at",
                    "private",
                    "subject_type",
                }
            ),
            account_scopes=("read:collection",),
        )

    async def verify_credential(self, credential: str) -> str:
        if not credential:
            raise ValueError("invalid credential")
        self.credential_checks.append(credential)
        return self.external_account_id

    async def read_collection_page(self, request: CollectionPageRequest) -> RemoteCollectionPage:
        if not request.credential:
            raise ValueError("missing credential")
        index = int(request.cursor) if request.cursor else 0
        if index in self.fail_on_page_indexes:
            raise ProviderError("timeout")
        self.read_requests.append(request)
        if index >= len(self.pages):
            return RemoteCollectionPage(())
        return self.pages[index]


def setup_account_sync(
    sqlite_repositories: Any,
    connector: FakeConnector,
    *,
    credentials: Any = None,
    refresher: Any = None,
) -> tuple[AccountSyncService, TestCatalog]:
    registry = ProviderRegistry(
        [
            fake_registration(
                "fake",
                importer=FakeImporter([]),
                account_connector=connector,
            )
        ],
        enabled_provider_ids=frozenset({"fake"}),
    )
    catalog = CatalogService(sqlite_repositories, registry)
    service = AccountSyncService(
        AccountSyncStore(sqlite_repositories),
        providers=registry,
        credentials=credentials,
        refresher=refresher,
    )
    return service, TestCatalog(catalog)


class TestCatalog:
    def __init__(self, catalog: CatalogService) -> None:
        self.catalog = catalog

    async def import_public(
        self,
        context: ServiceRequestContext,
        external_id: str,
        *,
        title: str | None = None,
    ) -> Any:
        await self.catalog.import_entities(
            maintain(context),
            provider_id="fake",
            snapshot_version=f"catalog-{external_id}",
            entities=[entity(external_id, title=title or f"Title {external_id}")],
        )
        result = await self.catalog.search_local(
            context,
            CatalogSearchRequest(query=title or f"Title {external_id}"),
        )
        return result.items[0]


def entry(
    external_id: str,
    *,
    deleted: bool = False,
    title: str | None = None,
    media_type: str | None = None,
    **fields: Any,
) -> RemoteCollectionEntry:
    return RemoteCollectionEntry(
        ProviderEntityRef("fake", "subject", external_id),
        fields,
        "remote-v1",
        "2026-11-03T00:00:00Z",
        deleted=deleted,
        title=title,
        media_type=media_type,
    )
