from __future__ import annotations

import asyncio
from dataclasses import replace

import httpx
import pytest
from tests.backend.support.fake_provider import (
    FakeImporter,
    FakeLookup,
    entity,
    fake_descriptor,
    fake_policy,
    fake_registration,
)

from otakuneko_infrastructure.provider_registry import (
    ProviderConfig,
    ProviderRegistry,
    build_registry,
)
from otakuneko_infrastructure.providers.bangumi.lookup import BangumiLookup
from otakuneko_infrastructure.providers.openlibrary.lookup import OpenLibraryLookup
from otakuneko_infrastructure.providers.tmdb.lookup import TmdbLookup
from otakuneko_infrastructure.providers.tmdb.registration import TMDB_POLICY
from otakuneko_services.catalog import CatalogService
from otakuneko_services.contracts import ServiceError
from otakuneko_services.provider_contracts import (
    ProviderDetailRequest,
    ProviderEntityRef,
    ProviderError,
    ProviderRegistration,
    ProviderSearchRequest,
    StoragePolicy,
)


def _run(awaitable):
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def test_registry_rejects_duplicate_and_missing_capability_implementations():
    registration = fake_registration("fake", capabilities=frozenset({"lookup_search"}))
    with pytest.raises(ValueError):
        ProviderRegistry([registration, registration], enabled_provider_ids=frozenset({"fake"}))
    descriptor = fake_descriptor("broken", capabilities=frozenset({"catalog_import"}))
    with pytest.raises(ValueError, match="catalog_import"):
        ProviderRegistration(descriptor, importer=None)


def test_default_registry_is_inert_and_validates_config():
    registry = build_registry([])
    assert registry.enabled_descriptors() == ()
    assert registry.descriptor("bangumi") is not None
    assert registry.descriptor("tmdb") is not None
    assert registry.descriptor("openlibrary") is not None
    enabled = build_registry(
        [ProviderConfig(provider_id="tmdb", enabled=True, api_key="configured")]
    )
    assert [item.provider_id for item in enabled.enabled_descriptors()] == ["tmdb"]
    with pytest.raises(ValueError):
        build_registry([ProviderConfig(provider_id="unknown", enabled=True)])


def test_registry_selects_by_type_language_and_enabled_state():
    anime = fake_registration("anime-provider", media_types=frozenset({"anime"}))
    books = fake_registration("book-provider", media_types=frozenset({"book"}))
    registry = ProviderRegistry([anime, books], enabled_provider_ids=frozenset({"anime-provider"}))
    assert [item.provider_id for item in registry.enabled_descriptors()] == ["anime-provider"]
    assert [item.provider_id for item in registry.select(media_types=frozenset({"anime"}))] == [
        "anime-provider"
    ]
    assert registry.select(media_types=frozenset({"book"})) == ()
    assert registry.lookup("book-provider") is None


def test_storage_policy_prevents_forbidden_fields_and_ratings(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    policy = fake_policy(persist_fields=False, persist_ratings=False, persist_images=False)
    registration = fake_registration(
        "private-policy",
        policy=policy,
        importer=FakeImporter([]),
    )
    registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"private-policy"}))
    service = CatalogService(sqlite_repositories, registry)
    from otakuneko_services.provider_contracts import ProviderField, ProviderRating

    _run(
        service.import_entities(
            _maintain(context),
            provider_id="private-policy",
            snapshot_version="one",
            entities=[
                entity(
                    "1",
                    provider="private-policy",
                    fields={"summary": ProviderField("text", "string")},
                    ratings=(ProviderRating(8.0),),
                )
            ],
        )
    )
    details = _run(service.get_media(context, _media_id(sqlite_repositories)))
    assert details.source_values == ()
    assert details.ratings == ()


def _media_id(repositories) -> str:
    with repositories.transaction() as tx:
        row = tx.execute("SELECT media_id FROM media_items LIMIT 1").fetchone()
    return str(row["media_id"])


def test_storage_policy_explicit_import_is_opt_in():
    default = StoragePolicy(
        policy_id="default-v1",
        persist_normalized_fields=True,
        allowed_field_names=frozenset({"summary"}),
    )
    assert default.catalog_persistence_allowed is True
    assert default.explicit_import_allowed is False
    assert TMDB_POLICY.catalog_persistence_allowed is False
    assert TMDB_POLICY.explicit_import_allowed is True


def test_search_only_provider_cannot_create_unbound_entity(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    registration = fake_registration(
        "search-only", capabilities=frozenset({"lookup_search"}), lookup=FakeLookup()
    )
    registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"search-only"}))
    service = CatalogService(sqlite_repositories, registry)
    with pytest.raises(ServiceError, match="provider_capability_unavailable"):
        _run(
            service.ensure_external_entity(
                _maintain(context),
                ProviderEntityRef("search-only", "subject", "missing"),
            )
        )


def test_bangumi_lookup_maps_search_and_detail_without_network():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["User-Agent"].startswith("OtakuNeko")
        if request.url.path == "/v0/search/subjects":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": 42,
                            "type": 2,
                            "name": "化物語",
                            "name_cn": "化物语",
                            "date": "2009-07-03",
                            "rating": {"score": 8.6},
                        }
                    ]
                },
            )
        if request.url.path == "/v0/subjects/42":
            return httpx.Response(
                200,
                json={
                    "id": 42,
                    "type": 2,
                    "name": "化物語",
                    "name_cn": "化物语",
                    "summary": "summary",
                    "eps": 15,
                    "rating": {"score": 8.6, "total": 100},
                },
            )
        return httpx.Response(404)

    async def scenario() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        lookup = BangumiLookup(
            base_url="https://api.bgm.tv",
            user_agent="OtakuNeko/0.1 (test)",
            http_client=client,
        )
        page = await lookup.search(ProviderSearchRequest(query="化物语"))
        assert page.items[0].media_type == "anime"
        detail = await lookup.get_entity(ProviderDetailRequest(page.items[0].ref))
        assert detail.titles[1].title == "化物语"
        assert detail.ratings[0].score == 8.6
        await client.aclose()

    _run(scenario())


def test_tmdb_and_openlibrary_clients_map_without_network():
    def tmdb_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/3/search/movie":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 11,
                            "title": "Star Wars",
                            "original_title": "Star Wars",
                            "release_date": "1977-05-25",
                            "vote_average": 8.2,
                            "poster_path": "/poster.jpg",
                        }
                    ]
                },
            )
        if request.url.path == "/3/movie/11":
            return httpx.Response(
                200,
                json={
                    "id": 11,
                    "title": "Star Wars",
                    "runtime": 121,
                    "vote_average": 8.2,
                    "vote_count": 10,
                    "overview": "space",
                },
            )
        return httpx.Response(404)

    def openlibrary_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search.json":
            return httpx.Response(
                200,
                json={
                    "docs": [{"key": "/works/OL1W", "title": "A Book", "first_publish_year": 2001}]
                },
            )
        if request.url.path == "/works/OL1W.json":
            return httpx.Response(200, json={"title": "A Book"})
        return httpx.Response(404)

    async def scenario() -> None:
        tmdb_client = httpx.AsyncClient(transport=httpx.MockTransport(tmdb_handler))
        tmdb = TmdbLookup(
            base_url="https://api.themoviedb.org/3",
            api_key="key",
            access_token=None,
            language="en-US",
            http_client=tmdb_client,
        )
        page = await tmdb.search(
            ProviderSearchRequest(query="star", media_types=frozenset({"movie"}))
        )
        assert page.items[0].titles[0].title == "Star Wars"
        detail = await tmdb.get_entity(ProviderDetailRequest(page.items[0].ref))
        assert detail.fields["runtime"].value == 121
        await tmdb_client.aclose()

        ol_client = httpx.AsyncClient(transport=httpx.MockTransport(openlibrary_handler))
        openlibrary = OpenLibraryLookup(
            base_url="https://openlibrary.org",
            user_agent="OtakuNeko/0.1 (test)",
            http_client=ol_client,
        )
        book_page = await openlibrary.search(ProviderSearchRequest(query="book"))
        assert book_page.items[0].entity_kind == "work"
        assert book_page.items[0].ref.external_id == "OL1W"
        await ol_client.aclose()

    _run(scenario())


def _tmdb_payloads() -> dict[str, dict]:
    return {
        "/3/configuration": {
            "images": {
                "secure_base_url": "https://image.tmdb.org/t/p/",
                "poster_sizes": ["w92", "w500", "original"],
            }
        },
        "/3/search/multi": {
            "page": 1,
            "total_pages": 2,
            "results": [
                {
                    "id": 11,
                    "media_type": "movie",
                    "title": "Star Wars",
                    "original_title": "Star Wars",
                    "release_date": "1977-05-25",
                    "vote_average": 8.2,
                    "poster_path": "/poster.jpg",
                },
                {
                    "id": 1399,
                    "media_type": "tv",
                    "name": "Iron Throne",
                    "original_name": "Iron Throne",
                    "first_air_date": "2011-04-17",
                    "vote_average": 8.4,
                    "poster_path": "/tv.jpg",
                },
                {
                    "id": 287,
                    "media_type": "person",
                    "name": "A Person",
                },
            ],
        },
        "/3/search/movie": {
            "page": 2,
            "total_pages": 2,
            "results": [
                {
                    "id": 11,
                    "title": "Star Wars",
                    "original_title": "Star Wars",
                    "release_date": "1977-05-25",
                    "poster_path": "/poster.jpg",
                }
            ],
        },
        "/3/discover/tv": {
            "page": 2,
            "total_pages": 2,
            "results": [
                {
                    "id": 1399,
                    "name": "Iron Throne",
                    "original_name": "Iron Throne",
                    "first_air_date": "2011-04-17",
                    "poster_path": "/tv.jpg",
                }
            ],
        },
        "/3/movie/11": {
            "id": 11,
            "title": "Star Wars",
            "original_title": "Star Wars",
            "overview": "space",
            "release_date": "1977-05-25",
            "runtime": 121,
            "poster_path": "/poster.jpg",
            "genres": [{"id": 12, "name": "Adventure"}],
            "origin_country": ["US"],
        },
        "/3/tv/1399": {
            "id": 1399,
            "name": "Iron Throne",
            "original_name": "Iron Throne",
            "overview": "thrones",
            "first_air_date": "2011-04-17",
            "poster_path": "/tv.jpg",
            "genres": [{"id": 18, "name": "Drama"}],
            "origin_country": ["US"],
            "type": "Scripted",
            "episode_run_time": [57],
            "seasons": [
                {
                    "id": 3624,
                    "season_number": 1,
                    "name": "Season 1",
                    "overview": "first",
                    "air_date": "2011-04-17",
                    "episode_count": 10,
                    "poster_path": "/season.jpg",
                }
            ],
        },
        "/3/tv/1399/season/1": {
            "id": 3624,
            "season_number": 1,
            "name": "Season 1",
            "overview": "first",
            "air_date": "2011-04-17",
            "poster_path": "/season.jpg",
            "episodes": [
                {
                    "id": 63056,
                    "season_number": 1,
                    "episode_number": 1,
                    "name": "Winter",
                    "overview": "winter",
                    "air_date": "2011-04-17",
                    "runtime": 62,
                    "still_path": "/ep1.jpg",
                    "vote_average": 8.6,
                    "vote_count": 20,
                }
            ],
        },
        "/3/tv/1399/season/1/episode/2": {
            "id": 63057,
            "season_number": 1,
            "episode_number": 2,
            "name": "The Kingsroad",
            "overview": "road",
            "air_date": "2011-04-24",
            "runtime": 55,
            "still_path": "/ep2.jpg",
            "vote_average": 8.0,
            "vote_count": 10,
        },
    }


def test_tmdb_lookup_port_maps_native_pages_and_details_without_network():
    payloads = _tmdb_payloads()
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        payload = payloads.get(request.url.path)
        if payload is None:
            return httpx.Response(404)
        if request.url.path == "/3/search/multi" and request.url.params.get("query") == "empty":
            return httpx.Response(200, json={"page": 1, "total_pages": 1, "results": []})
        return httpx.Response(200, json=payload)

    async def scenario() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        lookup = TmdbLookup(
            base_url="https://api.themoviedb.org/3",
            access_token=None,
            language="zh-CN",
            http_client=client,
            token_provider=lambda: "read-token",
            source_gate=lambda: True,
        )

        image_base = await lookup.connection_probe()
        assert image_base == "https://image.tmdb.org/t/p/w500"
        assert requests[0].url.path == "/3/configuration"

        page = await lookup.search_works(query="star", media_type="all", page=1, language="zh-CN")
        multi_call = requests[-1]
        assert multi_call.url.path == "/3/search/multi"
        assert multi_call.headers.get("authorization") == "Bearer read-token"
        assert multi_call.url.params.get("language") == "zh-CN"
        assert multi_call.url.params.get("include_adult") == "false"
        assert "api_key" not in multi_call.url.params
        assert page.source_id == "tmdb.api"
        assert page.language == "zh-CN"
        assert page.page == 1
        assert page.next_page == 2
        assert [item.media_type for item in page.items] == ["movie", "tv"]
        movie, show = page.items
        assert movie.provider_id == "tmdb"
        assert movie.entity_type == "work"
        assert movie.external_id == "11"
        assert movie.title == "Star Wars"
        assert movie.poster_url == "https://image.tmdb.org/t/p/w500/poster.jpg"
        assert movie.rating == 8.2
        assert show.external_id == "1399"

        last_page = await lookup.search_works(
            query="star", media_type="movie", page=2, language="zh-CN"
        )
        assert requests[-1].url.path == "/3/search/movie"
        assert last_page.next_page is None

        discovered = await lookup.discover_works(
            media_type="tv", country="JP", category="variety", page=2, language="zh-CN"
        )
        discover_call = requests[-1]
        assert discover_call.url.path == "/3/discover/tv"
        assert discover_call.url.params.get("with_origin_country") == "JP"
        assert discover_call.url.params.get("with_genres") == "10764"
        assert discovered.page == 2
        assert discovered.next_page is None
        assert discovered.items[0].media_type == "tv"

        movie_detail = await lookup.work(media_type="movie", external_id="11", language="zh-CN")
        assert movie_detail.provider_id == "tmdb"
        assert movie_detail.entity_type == "work"
        assert movie_detail.external_id == "11"
        assert movie_detail.media_type == "movie"
        assert movie_detail.title == "Star Wars"
        assert movie_detail.overview == "space"
        assert movie_detail.release_date == "1977-05-25"
        assert movie_detail.genre_ids == (12,)
        assert movie_detail.genre_names == ("Adventure",)
        assert movie_detail.origin_countries == ("US",)
        assert movie_detail.show_type is None
        assert movie_detail.runtime_minutes == 121
        assert movie_detail.seasons == ()

        show_detail = await lookup.work(media_type="tv", external_id="1399", language="zh-CN")
        assert show_detail.show_type == "Scripted"
        assert show_detail.runtime_minutes == 57
        assert show_detail.seasons[0].season_number == 1
        assert show_detail.seasons[0].episode_count == 10
        assert show_detail.seasons[0].poster_url == "https://image.tmdb.org/t/p/w500/season.jpg"

        season = await lookup.season(external_id="1399", season_number=1, language="zh-CN")
        assert season.provider_id == "tmdb"
        assert season.entity_type == "season"
        assert season.parent_external_id == "1399"
        assert season.season_number == 1
        assert season.episodes[0].entity_type == "episode"
        assert season.episodes[0].parent_external_id == "1399"

        episode = await lookup.episode(
            external_id="1399", season_number=1, episode_number=2, language="zh-CN"
        )
        assert episode.entity_type == "episode"
        assert episode.parent_external_id == "1399"
        assert episode.season_number == 1
        assert episode.episode_number == 2
        assert episode.runtime_minutes == 55
        assert episode.still_url == "https://image.tmdb.org/t/p/w500/ep2.jpg"

        await client.aclose()

    _run(scenario())


def test_tmdb_lookup_port_fails_closed_without_source_access():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(500)

    async def scenario() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        gated = TmdbLookup(
            base_url="https://api.themoviedb.org/3",
            http_client=client,
            token_provider=lambda: "read-token",
            source_gate=lambda: False,
        )
        with pytest.raises(ProviderError) as disabled:
            await gated.search_works(query="star", media_type="movie", page=1, language="zh-CN")
        assert disabled.value.kind == "source_disabled"

        unauthenticated = TmdbLookup(
            base_url="https://api.themoviedb.org/3",
            http_client=client,
            token_provider=None,
        )
        with pytest.raises(ProviderError) as unavailable:
            await unauthenticated.connection_probe()
        assert unavailable.value.kind == "source_disabled"

        authenticated = TmdbLookup(
            base_url="https://api.themoviedb.org/3",
            http_client=client,
            token_provider=lambda: "read-token",
            source_gate=lambda: True,
        )
        with pytest.raises(ProviderError) as invalid:
            await authenticated.work(media_type="movie", external_id="../evil", language="zh-CN")
        assert invalid.value.kind == "unsupported"

        assert requests == []
        await client.aclose()

    _run(scenario())
