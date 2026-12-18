"""P3.9 acceptance: the pure-offline business loop with only the Archive source.

Only ``bangumi.archive`` is enabled; ``bangumi.public`` is disabled. The whole loop must
work from the local Archive index alone — search, detail/materialization,
collection — and must never contact the online provider.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
from tests.backend.integration.test_archive_datasets import (
    _manage_context,
    _service,
    _write_archive,
)

from otakuneko_infrastructure.provider_registry import ProviderConfig, build_registry
from otakuneko_services.bangumi import BangumiService
from otakuneko_services.catalog import CatalogService
from otakuneko_services.library import LibraryService
from otakuneko_services.provider_contracts import (
    ProviderEntityRef,
    ProviderError,
    SourceDescriptor,
    SourceRegistration,
)


def _forbidden_client() -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"offline mode must not call the network: {request.url}")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)


def _archive_registry(lookup: Any) -> Any:
    source = SourceRegistration(
        SourceDescriptor(
            source_id="bangumi.archive",
            provider_id="bangumi",
            kind="offline_archive",
            capabilities=frozenset({"lookup_search", "lookup_detail"}),
            media_types=frozenset({"anime"}),
            entity_kinds=frozenset({"work"}),
            priority=10,
            label="Bangumi Archive",
        ),
        lookup=lookup,
    )
    return build_registry(
        (ProviderConfig(provider_id="bangumi", enabled=True),),
        http_client=_forbidden_client(),
        additional_sources=(source,),
        enabled_source_ids=frozenset({"bangumi.archive"}),
    )


def _fallback_registry(archive_lookup: Any) -> Any:
    public = SourceRegistration(
        SourceDescriptor(
            source_id="bangumi.public",
            provider_id="bangumi",
            kind="online_api",
            capabilities=frozenset({"lookup_search", "lookup_detail"}),
            media_types=frozenset({"anime"}),
            entity_kinds=frozenset({"work"}),
            priority=100,
            label="Bangumi Public API",
        ),
        lookup=_UnavailableLookup(),
    )
    archive = SourceRegistration(
        SourceDescriptor(
            source_id="bangumi.archive",
            provider_id="bangumi",
            kind="offline_archive",
            capabilities=frozenset({"lookup_search", "lookup_detail"}),
            media_types=frozenset({"anime"}),
            entity_kinds=frozenset({"work"}),
            priority=200,
            label="Bangumi Archive",
        ),
        lookup=archive_lookup,
    )
    return build_registry(
        (ProviderConfig(provider_id="bangumi", enabled=True),),
        http_client=_forbidden_client(),
        additional_sources=(public, archive),
        enabled_source_ids=frozenset({"bangumi.public", "bangumi.archive"}),
    )


class _UnavailableLookup:
    async def search(self, request: Any) -> Any:
        raise ProviderError("timeout")

    async def get_entity(self, request: Any) -> Any:
        raise ProviderError("timeout")


def test_materialization_falls_back_to_archive_when_public_source_fails(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    service, _jobs, lookup = _service(sqlite_repositories, tmp_path / "data")
    try:
        installed = asyncio.run(
            service.install_from_path(
                _manage_context(context),
                _write_archive(tmp_path / "v1.zip"),
                version="v1",
                request_key="fallback-1",
            )
        )
        assert installed["status"] == "succeeded", installed

        registry = _fallback_registry(lookup)
        assert registry.source("bangumi.public") is not None
        catalog = CatalogService(sqlite_repositories, registry)
        page = asyncio.run(
            BangumiService(registry, archive_datasets=service).search(
                context, query="Frieren", source_id="bangumi.archive", limit=10
            )
        )
        assert page.items, page.items
        candidate = page.items[0]
        ref = ProviderEntityRef(candidate.provider_id, candidate.entity_type, candidate.external_id)

        materialized = asyncio.run(catalog.materialize_external_ref(context, ref))

        assert materialized.created is True
        assert materialized.source_id == "bangumi.archive"
        assert materialized.media.media_id
    finally:
        asyncio.run(service.aclose())


def test_archive_only_mode_searches_materializes_and_collects_offline(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    service, _jobs, lookup = _service(sqlite_repositories, tmp_path / "data")
    try:
        installed = asyncio.run(
            service.install_from_path(
                _manage_context(context),
                _write_archive(tmp_path / "v1.zip"),
                version="v1",
                request_key="offline-1",
            )
        )
        assert installed["status"] == "succeeded", installed

        registry = _archive_registry(lookup)
        assert registry.source("bangumi.public") is None
        assert registry.source("bangumi.archive") is not None

        catalog = CatalogService(sqlite_repositories, registry)
        page = asyncio.run(
            BangumiService(registry, archive_datasets=service).search(
                context, query="Frieren", source_id="bangumi.archive", limit=10
            )
        )
        assert page.source_id == "bangumi.archive"
        assert page.status == "ok"
        assert page.freshness == "snapshot"
        assert page.partial is False
        assert page.items, page.items
        candidate = page.items[0]
        assert candidate.provider_id == "bangumi"
        assert candidate.source_id == "bangumi.archive"

        ref = ProviderEntityRef(candidate.provider_id, candidate.entity_type, candidate.external_id)
        materialized = asyncio.run(catalog.materialize_external_ref(context, ref))
        assert materialized.created is True
        assert materialized.source_id == "bangumi.archive"
        media_id = materialized.media.media_id

        library = LibraryService(sqlite_repositories)
        item = asyncio.run(
            library.add_item(
                context,
                media_id,
                status="completed",
                rating=8,
                notes="离线闭环验收",
                request_key="offline-collect-1",
            )
        )
        assert item.media_id == media_id
        assert item.status == "completed"
        assert item.rating == 8

        stored = asyncio.run(library.get(context, media_id))
        assert stored.notes == "离线闭环验收"

        details = asyncio.run(catalog.get_media(context, media_id))
        assert details.media.media_id == media_id
    finally:
        asyncio.run(service.aclose())
