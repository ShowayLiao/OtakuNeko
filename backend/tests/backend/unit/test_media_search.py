from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.backend.support.fake_provider import (
    FakeImporter,
    FakeLookup,
    entity,
    fake_registration,
)

from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.catalog import (
    CatalogSearchRequest,
    CatalogService,
    MediaSummary,
)
from otakuneko_services.contracts import ServiceError
from otakuneko_services.provider_contracts import (
    ProviderEntityRef,
    ProviderImage,
    ProviderRating,
    ProviderTitle,
)


def _run(awaitable):
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def _empty_service(sqlite_repositories):
    return CatalogService(
        sqlite_repositories, ProviderRegistry([], enabled_provider_ids=frozenset())
    )


def _import(service, context, entities, provider="fake", version="v1"):
    _run(
        service.import_entities(
            _maintain(context),
            provider_id=provider,
            snapshot_version=version,
            entities=entities,
        )
    )


def test_local_search_supports_chinese_japanese_alias_and_nfkc(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    service = CatalogService(
        sqlite_repositories,
        ProviderRegistry(
            [fake_registration("fake", importer=FakeImporter([]))],
            enabled_provider_ids=frozenset({"fake"}),
        ),
    )
    _import(
        service,
        context,
        [
            entity(
                "1",
                titles=(
                    ProviderTitle("化物語", "ja", "original", True),
                    ProviderTitle("化物语", "zh", "translated", False),
                    ProviderTitle("Bakemonogatari", None, "alias", False),
                ),
            )
        ],
    )
    for query in ("化物", "物语", "bakemono", "ＢＡＫＥＭＯＮＯ"):
        result = _run(service.search_local(context, CatalogSearchRequest(query=query, limit=10)))
        assert any(isinstance(item, MediaSummary) for item in result.items), query


def test_local_search_paginates_with_query_bound_cursor(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    service = CatalogService(
        sqlite_repositories,
        ProviderRegistry(
            [fake_registration("fake", importer=FakeImporter([]))],
            enabled_provider_ids=frozenset({"fake"}),
        ),
    )
    _import(
        service,
        context,
        [entity(str(index), title=f"Series {index}") for index in range(3)],
        provider="fake",
    )
    first = _run(service.search_local(context, CatalogSearchRequest(query="Series", limit=2)))
    assert first.next_cursor is not None
    second = _run(
        service.search_local(
            context,
            CatalogSearchRequest(query="Series", limit=2, cursor=first.next_cursor),
        )
    )
    assert len(second.items) == 1
    with pytest.raises(ServiceError, match="invalid_cursor"):
        _run(
            service.search_local(
                context,
                CatalogSearchRequest(query="Different", limit=2, cursor=first.next_cursor),
            )
        )


def test_media_read_search_is_local_only_and_uses_a_local_cursor(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    lookup = FakeLookup()
    service = CatalogService(
        sqlite_repositories,
        ProviderRegistry(
            [fake_registration("fake", lookup=lookup, importer=FakeImporter([]))],
            enabled_provider_ids=frozenset({"fake"}),
        ),
    )
    _import(
        service,
        context,
        [entity(str(index), title=f"Series {index}") for index in range(3)],
        provider="fake",
    )

    first = _run(
        service.search_local(
            context,
            CatalogSearchRequest(query="Series", limit=2),
        )
    )
    second = _run(
        service.search_local(
            context,
            CatalogSearchRequest(query="Series", limit=2, cursor=first.next_cursor),
        )
    )

    assert len(first.items) == 2
    assert all(isinstance(item, MediaSummary) for item in first.items)
    assert len(second.items) == 1
    assert isinstance(second.items[0], MediaSummary)
    assert first.policy == "local_only"
    assert first.freshness == "local"
    assert first.providers == ()
    assert lookup.calls == []


def test_local_search_projects_cover_rating_translated_title_and_bangumi_id(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    service = CatalogService(
        sqlite_repositories,
        ProviderRegistry(
            [fake_registration("fake", importer=FakeImporter([]))],
            enabled_provider_ids=frozenset({"fake"}),
        ),
    )
    _import(
        service,
        context,
        [
            entity(
                "7",
                titles=(
                    ProviderTitle("進撃の巨人", "ja", "original", True),
                    ProviderTitle("进击的巨人", "zh", "translated", False),
                ),
                ratings=(ProviderRating(8.6, vote_count=1200),),
                images=(ProviderImage("poster", "https://img.example.test/poster.jpg"),),
            )
        ],
    )

    result = _run(service.search_local(context, CatalogSearchRequest(query="进击", limit=10)))
    assert len(result.items) == 1
    item = result.items[0]
    assert item.title == "進撃の巨人"
    assert item.display_title == "进击的巨人"
    assert item.cover_url == "https://img.example.test/poster.jpg"
    assert item.community_rating is not None
    assert item.community_rating.score == pytest.approx(8.6)
    assert item.community_rating.provider == "fake"
    assert item.bangumi_id is None

    with sqlite_repositories.transaction() as tx:
        tx.attach_external_ref(
            "bangumi",
            "subject",
            "bgm-7",
            item.media_id,
            url=None,
            observed_at="2026-01-01T00:00:00+00:00",
            source_updated_at=None,
        )
    refreshed = _run(service.search_local(context, CatalogSearchRequest(query="进击", limit=10)))
    assert refreshed.items[0].bangumi_id == "bgm-7"


def test_local_search_rejects_an_invalid_cursor(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    service = _empty_service(sqlite_repositories)
    with pytest.raises(ServiceError, match="invalid_cursor"):
        _run(
            service.search_local(
                context,
                CatalogSearchRequest(query="Series", limit=2, cursor="federated-cursor"),
            )
        )


def test_offline_only_refresh_does_not_call_the_provider(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    lookup = FakeLookup()
    service = CatalogService(
        sqlite_repositories,
        ProviderRegistry(
            [fake_registration("fake", lookup=lookup, importer=FakeImporter([]))],
            enabled_provider_ids=frozenset({"fake"}),
        ),
    )
    _import(service, context, [entity("1", title="Cached Title")])
    media = _run(service.resolve_external_ref(context, ProviderEntityRef("fake", "subject", "1")))
    assert media is not None
    details = _run(service.refresh_media_if_stale(context, media.media_id, policy="offline_only"))
    assert details.media.title == "Cached Title"
    assert lookup.calls == []
