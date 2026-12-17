from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from otakuneko_services.provider_contracts import (
    ProviderDescriptor,
    ProviderDetailRequest,
    ProviderEntity,
    ProviderEntityRef,
    ProviderError,
    ProviderImportManifest,
    ProviderRegistration,
    ProviderSearchItem,
    ProviderSearchPage,
    ProviderSearchRequest,
    ProviderTitle,
    StoragePolicy,
)


class FakeImporter:
    def __init__(self, entities: list[ProviderEntity]) -> None:
        self.entities = entities

    def manifest(self) -> ProviderImportManifest:
        return ProviderImportManifest("fake", "fixture-v1", checksum="0" * 64)

    async def read(self) -> AsyncIterator[ProviderEntity]:
        for entity in self.entities:
            yield entity


class FakeLookup:
    def __init__(
        self,
        *,
        search_items: tuple[ProviderSearchItem, ...] = (),
        details: dict[tuple[str, str, str], ProviderEntity] | None = None,
        error: ProviderError | None = None,
        delay: float = 0.0,
    ) -> None:
        self.search_items = search_items
        self.details = details or {}
        self.error = error
        self.delay = delay
        self.calls: list[ProviderSearchRequest] = []

    async def search(self, request: ProviderSearchRequest) -> ProviderSearchPage:
        self.calls.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return ProviderSearchPage(self.search_items[: request.limit])

    async def get_entity(self, request: ProviderDetailRequest) -> ProviderEntity:
        if self.error is not None:
            raise self.error
        try:
            return self.details[request.ref.key()]
        except KeyError as error:
            raise ProviderError("not_found") from error


def fake_policy(
    *, persist_fields: bool = True, persist_ratings: bool = True, persist_images: bool = True
) -> StoragePolicy:
    return StoragePolicy(
        policy_id="fake-v1",
        persist_normalized_fields=persist_fields,
        allowed_field_names=frozenset({"summary", "release_year", "tags"}),
        persist_ratings=persist_ratings,
        persist_images=persist_images,
        cache_ttl_seconds=60,
        attribution_text="Fake",
    )


def fake_descriptor(
    provider_id: str = "fake",
    *,
    capabilities: frozenset[str] = frozenset({"lookup_search", "lookup_detail", "catalog_import"}),
    media_types: frozenset[str] = frozenset({"anime", "book", "movie", "tv"}),
    entity_kinds: frozenset[str] = frozenset({"work", "series", "season", "episode", "edition"}),
    policy: StoragePolicy | None = None,
) -> ProviderDescriptor:
    return ProviderDescriptor(
        provider_id=provider_id,
        provider_version="fixture",
        media_types=media_types,
        entity_kinds=entity_kinds,
        languages=frozenset(),
        capabilities=capabilities,
        auth_kind="none",
        storage_policy=policy or fake_policy(),
        default_timeout_ms=50,
        max_results_per_page=20,
    )


def fake_registration(
    provider_id: str = "fake",
    *,
    capabilities: frozenset[str] = frozenset({"lookup_search", "lookup_detail", "catalog_import"}),
    lookup: FakeLookup | None = None,
    importer: FakeImporter | None = None,
    account_connector: object | None = None,
    media_types: frozenset[str] = frozenset({"anime", "book", "movie", "tv"}),
    entity_kinds: frozenset[str] = frozenset({"work", "series", "season", "episode", "edition"}),
    policy: StoragePolicy | None = None,
) -> ProviderRegistration:
    effective_capabilities = set(capabilities)
    if importer is None:
        effective_capabilities.discard("catalog_import")
    if account_connector is None:
        effective_capabilities.discard("account_connector")
    else:
        effective_capabilities.add("account_connector")
    descriptor = fake_descriptor(
        provider_id,
        capabilities=frozenset(effective_capabilities),
        media_types=media_types,
        entity_kinds=entity_kinds,
        policy=policy,
    )
    return ProviderRegistration(
        descriptor,
        lookup=lookup or FakeLookup(),
        importer=importer,
        account_connector=account_connector,
    )


def entity(
    external_id: str,
    *,
    provider: str = "fake",
    media_type: str = "anime",
    entity_kind: str = "work",
    title: str | None = None,
    titles: tuple[ProviderTitle, ...] | None = None,
    fields: dict | None = None,
    relations: tuple | None = None,
    ratings: tuple = (),
    images: tuple = (),
    airings: tuple = (),
) -> ProviderEntity:

    return ProviderEntity(
        ref=ProviderEntityRef(provider, "subject", external_id),
        media_type=media_type,
        entity_kind=entity_kind,
        titles=titles or (ProviderTitle(title or f"Title {external_id}", None, "primary", True),),
        fields=fields or {},
        relations=relations or (),
        ratings=ratings,
        images=images,
        airings=airings,
    )


def search_item(
    external_id: str,
    *,
    provider: str = "fake",
    media_type: str = "anime",
    entity_kind: str = "work",
    title: str | None = None,
    cover_url: str | None = None,
) -> ProviderSearchItem:
    return ProviderSearchItem(
        ref=ProviderEntityRef(provider, "subject", external_id),
        media_type=media_type,
        entity_kind=entity_kind,
        titles=(ProviderTitle(title or f"Title {external_id}", None, "primary", True),),
        cover_url=cover_url,
    )
