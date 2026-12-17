from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from tests.backend.support.fake_provider import (
    FakeImporter,
    FakeLookup,
    entity,
    fake_registration,
)

from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.catalog import CatalogService
from otakuneko_services.contracts import CoverBackfillResult, ServiceError
from otakuneko_services.library import LibraryService
from otakuneko_services.provider_contracts import ProviderError, ProviderImage


def _run[T](awaitable: Any) -> T:
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def _service(repositories: Any, lookup: FakeLookup, *, capabilities: frozenset[str] | None = None):
    kwargs: dict[str, Any] = {"lookup": lookup, "importer": FakeImporter([])}
    if capabilities is not None:
        kwargs["capabilities"] = capabilities
    registration = fake_registration("fake", **kwargs)
    registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"fake"}))
    return CatalogService(repositories, registry)


def _import_entities(service: CatalogService, context: Any, entities: list[Any]) -> None:
    _run(
        service.import_entities(
            _maintain(context),
            provider_id="fake",
            snapshot_version="covers-v1",
            entities=entities,
        )
    )


def _media_id(repositories: Any, external_id: str) -> str:
    with repositories.transaction() as tx:
        row = tx.execute(
            "SELECT media_id FROM media_external_refs WHERE external_id=?", (external_id,)
        ).fetchone()
    assert row is not None
    return str(row["media_id"])


def _add_to_library(library: LibraryService, context: Any, media_id: str, request_key: str) -> None:
    _run(
        library.add(
            context,
            media_id,
            status="planned",
            expected_revision=0,
            request_key=request_key,
        )
    )


def _cover_images(repositories: Any, media_id: str) -> list[Any]:
    with repositories.transaction() as tx:
        return tx.list_images(media_id)


def test_backfill_adds_cover_for_owned_item_without_cover(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    lookup = FakeLookup(
        details={
            ("fake", "subject", "ext-1"): entity(
                "ext-1",
                title="External One",
                images=(ProviderImage("poster", "https://img.test/ext-1.jpg"),),
            )
        }
    )
    service = _service(sqlite_repositories, lookup)
    _import_entities(service, context, [entity("ext-1", title="External One"), entity("ext-2")])
    media_id = _media_id(sqlite_repositories, "ext-1")
    library = LibraryService(sqlite_repositories)
    _add_to_library(library, context, media_id, "item-ext-1")
    # The second imported media has a ref but no Library item: not a candidate.
    assert _cover_images(sqlite_repositories, media_id) == []

    result = _run(service.backfill_missing_covers(context, limit=5))

    assert result == CoverBackfillResult(checked=1, refreshed=1, failed=0, remaining=0)
    assert [image["url"] for image in _cover_images(sqlite_repositories, media_id)] == [
        "https://img.test/ext-1.jpg"
    ]
    assert _run(library.list_items(context, limit=50)).items[0].cover_url == (
        "https://img.test/ext-1.jpg"
    )


def test_backfill_skips_items_that_already_have_a_cover(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    lookup = FakeLookup(
        details={
            ("fake", "subject", "ext-1"): entity(
                "ext-1",
                images=(ProviderImage("poster", "https://img.test/replacement.jpg"),),
            )
        }
    )
    service = _service(sqlite_repositories, lookup)
    _import_entities(
        service,
        context,
        [
            entity(
                "ext-1",
                images=(ProviderImage("poster", "https://img.test/existing.jpg"),),
            )
        ],
    )
    media_id = _media_id(sqlite_repositories, "ext-1")
    _add_to_library(LibraryService(sqlite_repositories), context, media_id, "item-ext-1")

    result = _run(service.backfill_missing_covers(context, limit=5))

    assert result == CoverBackfillResult(checked=0, refreshed=0, failed=0, remaining=0)
    details = _run(service.get_media(context, media_id))
    assert details.cover_url == "https://img.test/existing.jpg"


def test_backfill_skips_library_items_without_external_refs(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    lookup = FakeLookup()
    service = _service(sqlite_repositories, lookup)
    library = LibraryService(sqlite_repositories)
    media = _run(
        library.create_local_media(
            context,
            title="Local Only",
            media_type="anime",
            entity_kind="work",
            request_key="media-local",
        )
    )
    _add_to_library(library, context, media.media_id, "item-local")

    result = _run(service.backfill_missing_covers(context, limit=5))

    assert result == CoverBackfillResult(checked=0, refreshed=0, failed=0, remaining=0)


def test_backfill_counts_provider_failures_without_writing_rows(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    service = _service(sqlite_repositories, FakeLookup(error=ProviderError("unavailable")))
    _import_entities(service, context, [entity("ext-1")])
    media_id = _media_id(sqlite_repositories, "ext-1")
    _add_to_library(LibraryService(sqlite_repositories), context, media_id, "item-ext-1")

    result = _run(service.backfill_missing_covers(context, limit=5))

    assert result == CoverBackfillResult(checked=1, refreshed=0, failed=1, remaining=1)
    assert _cover_images(sqlite_repositories, media_id) == []


def test_backfill_without_provider_cover_keeps_item_pending(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    lookup = FakeLookup(details={("fake", "subject", "ext-1"): entity("ext-1")})
    service = _service(sqlite_repositories, lookup)
    _import_entities(service, context, [entity("ext-1")])
    media_id = _media_id(sqlite_repositories, "ext-1")
    _add_to_library(LibraryService(sqlite_repositories), context, media_id, "item-ext-1")

    result = _run(service.backfill_missing_covers(context, limit=5))

    assert result == CoverBackfillResult(checked=1, refreshed=0, failed=0, remaining=1)
    assert _cover_images(sqlite_repositories, media_id) == []


def test_backfill_requires_a_lookup_detail_source(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    service = _service(
        sqlite_repositories,
        FakeLookup(),
        capabilities=frozenset({"lookup_search", "catalog_import"}),
    )
    _import_entities(service, context, [entity("ext-1")])
    media_id = _media_id(sqlite_repositories, "ext-1")
    _add_to_library(LibraryService(sqlite_repositories), context, media_id, "item-ext-1")

    result = _run(service.backfill_missing_covers(context, limit=5))

    assert result == CoverBackfillResult(checked=1, refreshed=0, failed=0, remaining=1)


def test_backfill_validates_limit_and_respects_the_batch_boundary(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    lookup = FakeLookup(
        details={
            ("fake", "subject", external_id): entity(
                external_id,
                images=(ProviderImage("poster", f"https://img.test/{external_id}.jpg"),),
            )
            for external_id in ("ext-a", "ext-b")
        }
    )
    service = _service(sqlite_repositories, lookup)
    _import_entities(service, context, [entity("ext-a"), entity("ext-b")])
    library = LibraryService(sqlite_repositories)
    _add_to_library(library, context, _media_id(sqlite_repositories, "ext-a"), "item-a")
    _add_to_library(library, context, _media_id(sqlite_repositories, "ext-b"), "item-b")

    with pytest.raises(ServiceError, match="invalid_arguments"):
        _run(service.backfill_missing_covers(context, limit=0))
    with pytest.raises(ServiceError, match="invalid_arguments"):
        _run(service.backfill_missing_covers(context, limit=21))

    first = _run(service.backfill_missing_covers(context, limit=1))
    assert first == CoverBackfillResult(checked=1, refreshed=1, failed=0, remaining=1)

    second = _run(service.backfill_missing_covers(context, limit=20))
    assert second == CoverBackfillResult(checked=1, refreshed=1, failed=0, remaining=0)
