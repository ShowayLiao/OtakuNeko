from __future__ import annotations

import asyncio
import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from tests.backend.support.fake_provider import (
    FakeImporter,
    FakeLookup,
    entity,
    fake_registration,
    search_item,
)

from otakuneko_infrastructure.provider_registry import ProviderConfig, ProviderRegistry
from otakuneko_infrastructure.providers.tmdb.registration import (
    TMDB_DESCRIPTOR,
    TMDB_POLICY,
)
from otakuneko_infrastructure.providers.tmdb.registration import (
    register as register_tmdb,
)
from otakuneko_services.catalog import CatalogSearchRequest, CatalogService
from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.library import LibraryService
from otakuneko_services.provider_contracts import ProviderEntityRef


def _run(awaitable):
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def test_search_only_provider_has_no_import_capability(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    registry = ProviderRegistry(
        [
            fake_registration(
                "search-only",
                capabilities=frozenset({"lookup_search"}),
                lookup=FakeLookup(search_items=(search_item("1", provider="search-only"),)),
            )
        ],
        enabled_provider_ids=frozenset({"search-only"}),
    )
    descriptor = registry.descriptor("search-only")
    assert descriptor is not None
    assert "catalog_import" not in descriptor.capabilities
    assert registry.importer("search-only") is None
    with pytest.raises(ServiceError, match="provider_capability_unavailable"):
        _run(
            CatalogService(sqlite_repositories, registry).ensure_external_entity(
                _maintain(context),
                ProviderEntityRef("search-only", "subject", "1"),
            )
        )


def test_disabled_provider_does_not_break_local_library(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Offline Book",
            media_type="book",
            entity_kind="work",
            request_key="offline-1",
        )
    )
    registry = ProviderRegistry([], enabled_provider_ids=frozenset())
    result = _run(
        CatalogService(sqlite_repositories, registry).search_local(
            context,
            CatalogSearchRequest(query="Offline", include_private=True, limit=10),
        )
    )
    assert any(getattr(item, "media_id", None) == media.media_id for item in result.items)


def test_local_media_search_index_supports_normalized_substrings_and_title_updates(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Ｆinal   Fantasy Dawn",
            media_type="game",
            entity_kind="work",
            request_key="indexed-local-media",
        )
    )
    with sqlite_repositories.transaction() as tx:
        indexed = tx.execute(
            "SELECT media_id FROM media_title_search WHERE media_title_search MATCH ?",
            ('"ntasy da"',),
        ).fetchall()
    assert any(str(row["media_id"]) == media.media_id for row in indexed)

    registry = ProviderRegistry([], enabled_provider_ids=frozenset())
    result = _run(
        CatalogService(sqlite_repositories, registry).search_local(
            context,
            CatalogSearchRequest(query="NTASY    DA", include_private=True, limit=10),
        )
    )
    assert any(getattr(item, "media_id", None) == media.media_id for item in result.items)
    short_query = _run(
        CatalogService(sqlite_repositories, registry).search_local(
            context,
            CatalogSearchRequest(query="Fi", include_private=True, limit=10),
        )
    )
    assert any(getattr(item, "media_id", None) == media.media_id for item in short_query.items)
    wildcard_query = _run(
        CatalogService(sqlite_repositories, registry).search_local(
            context,
            CatalogSearchRequest(query="ntasy% da", include_private=True, limit=10),
        )
    )
    assert not any(
        getattr(item, "media_id", None) == media.media_id for item in wildcard_query.items
    )

    with sqlite_repositories.transaction() as tx:
        alias_id = str(uuid4())
        title = "Ｄawn Beyond the Veil"
        tx.upsert_title(
            alias_id,
            media.media_id,
            title=title,
            title_type="alias",
            language="en",
            normalized_title="ｄawn beyond the veil",
            source="local",
            source_updated_at=None,
            is_primary=False,
            now="2026-11-06T00:00:00+00:00",
        )
        tx.upsert_title(
            alias_id,
            media.media_id,
            title=title,
            title_type="alias",
            language="en",
            normalized_title="dawn beyond the veil",
            source="local",
            source_updated_at=None,
            is_primary=False,
            now="2026-11-06T00:00:01+00:00",
        )
        updated = tx.execute(
            "SELECT media_id FROM media_title_search WHERE media_title_search MATCH ?",
            ('"dawn beyond"',),
        ).fetchall()
        stale = tx.execute(
            "SELECT media_id FROM media_title_search WHERE media_title_search MATCH ?",
            ('"ｄawn beyond"',),
        ).fetchall()
    assert any(str(row["media_id"]) == media.media_id for row in updated)
    assert not any(str(row["media_id"]) == media.media_id for row in stale)


def test_import_status_and_previous_snapshot_activation(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    registry = ProviderRegistry(
        [fake_registration("fake", importer=FakeImporter([]))],
        enabled_provider_ids=frozenset({"fake"}),
    )
    service = CatalogService(sqlite_repositories, registry)
    first = _run(
        service.import_entities(
            _maintain(context),
            provider_id="fake",
            snapshot_version="v1",
            entities=[entity("1")],
        )
    )
    second = _run(
        service.import_entities(
            _maintain(context),
            provider_id="fake",
            snapshot_version="v2",
            entities=[entity("1"), entity("2")],
        )
    )
    with sqlite_repositories.transaction() as tx:
        statuses = tx.execute(
            "SELECT import_id,status FROM catalog_imports ORDER BY created_at"
        ).fetchall()
    assert first.status == "active"
    assert second.status == "active"
    assert {str(row["import_id"]): row["status"] for row in statuses}[
        first.import_id
    ] == "superseded"


def test_postgres_catalog_import_and_search(postgres_repository_set):
    owner_id = str(uuid4())
    session_id = str(uuid4())
    now = datetime.now(UTC)
    with postgres_repository_set.transaction() as tx:
        tx.create_user(owner_id, "postgres-catalog", "PG Owner", now.isoformat())
        tx.create_auth_session(
            session_id,
            owner_id,
            hashlib.sha256(session_id.encode()).hexdigest(),
            "test",
            now.isoformat(),
            (now + timedelta(hours=1)).isoformat(),
        )
    context = ServiceRequestContext(
        principal_id=owner_id,
        principal_kind="user",
        tenant_id="postgres-catalog",
        scopes=frozenset({"catalog.read", "catalog.maintain"}),
        auth_method="test",
        session_ref=session_id,
        authorization_subject_ref=owner_id,
        request_id="pg-catalog-request",
    )
    registry = ProviderRegistry(
        [fake_registration("fake", importer=FakeImporter([]))],
        enabled_provider_ids=frozenset({"fake"}),
    )
    service = CatalogService(postgres_repository_set, registry)
    title = f"PG Catalog {uuid4()}"
    _run(
        service.import_entities(
            context,
            provider_id="fake",
            snapshot_version="pg-v1",
            entities=[entity("pg-1", title=title)],
        )
    )
    result = _run(service.search_local(context, CatalogSearchRequest(query=title, limit=10)))
    assert any(getattr(item, "title", None) == title for item in result.items)


def _tmdb_registration(requests: list[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(500)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    registration = register_tmdb(
        ProviderConfig(provider_id="tmdb", enabled=True, api_key="test-key"),
        http_client=client,
    )
    return registration, client


def _public_media(repositories, *, title: str) -> str:
    media_id = str(uuid4())
    with repositories.transaction() as tx:
        tx.create_public_media(
            media_id,
            "movie",
            "work",
            title,
            "unittest",
            original_language=None,
            release_year=None,
            now=datetime.now(UTC).isoformat(),
        )
    return media_id


def test_tmdb_registration_disables_catalog_persistence():
    assert TMDB_POLICY.catalog_persistence_allowed is False
    assert TMDB_POLICY.explicit_import_allowed is True
    assert TMDB_DESCRIPTOR.storage_policy is TMDB_POLICY
    requests: list[httpx.Request] = []
    registration, client = _tmdb_registration(requests)
    registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"tmdb"}))
    try:
        assert registry.is_enabled("tmdb")
        descriptor = registry.descriptor("tmdb")
    finally:
        _run(client.aclose())
    assert descriptor is not None
    assert descriptor.storage_policy.catalog_persistence_allowed is False
    assert requests == []


def test_tmdb_catalog_writes_are_blocked_without_provider_calls(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    requests: list[httpx.Request] = []
    tmdb_registration, client = _tmdb_registration(requests)
    registry = ProviderRegistry(
        [
            tmdb_registration,
            fake_registration(
                "fake",
                lookup=FakeLookup(
                    details={("fake", "subject", "fake-1"): entity("fake-1", provider="fake")}
                ),
                importer=FakeImporter([]),
            ),
        ],
        enabled_provider_ids=frozenset({"tmdb", "fake"}),
    )
    service = CatalogService(sqlite_repositories, registry)
    tmdb_ref = ProviderEntityRef("tmdb", "movie", "550")
    legacy_media = _public_media(sqlite_repositories, title="Legacy Reference Target")
    try:
        with pytest.raises(ServiceError, match="storage_policy_blocked"):
            _run(service.ensure_external_entity(_maintain(context), tmdb_ref))
        with pytest.raises(ServiceError, match="storage_policy_blocked"):
            _run(service.link_external_ref(_maintain(context), legacy_media, tmdb_ref))
        with pytest.raises(ServiceError, match="storage_policy_blocked"):
            _run(
                service.import_entities(
                    _maintain(context),
                    provider_id="tmdb",
                    snapshot_version="tmdb-v1",
                    entities=[entity("550", provider="tmdb", media_type="movie")],
                )
            )
        materialized = _run(
            service.materialize_external_ref(
                context, ProviderEntityRef("fake", "subject", "fake-1")
            )
        )
    finally:
        _run(client.aclose())
    assert materialized.created is True
    assert requests == []
    with sqlite_repositories.transaction() as tx:
        assert tx.find_by_external_ref("tmdb", "movie", "550") is None
        tmdb_refs = tx.execute(
            "SELECT COUNT(*) AS total FROM media_external_refs WHERE provider='tmdb'"
        ).fetchone()
        tmdb_imports = tx.execute(
            "SELECT COUNT(*) AS total FROM catalog_imports WHERE provider='tmdb'"
        ).fetchone()
    assert tmdb_refs["total"] == 0
    assert tmdb_imports["total"] == 0


def test_tmdb_explicit_import_materializes_once(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    requests: list[httpx.Request] = []
    movie = {
        "id": 11,
        "title": "Star Wars",
        "original_title": "Star Wars",
        "overview": "space",
        "release_date": "1977-05-25",
        "runtime": 121,
        "poster_path": "/poster.jpg",
        "vote_average": 8.2,
        "vote_count": 10,
        "genres": [{"id": 12, "name": "Adventure"}],
        "origin_country": ["US"],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/3/movie/11":
            return httpx.Response(200, json=movie)
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    registration = register_tmdb(
        ProviderConfig(
            provider_id="tmdb",
            enabled=True,
            api_key="test-key",
            language="en-US",
        ),
        http_client=client,
    )
    service = CatalogService(
        sqlite_repositories,
        ProviderRegistry([registration], enabled_provider_ids=frozenset({"tmdb"})),
    )
    ref = ProviderEntityRef("tmdb", "movie", "11")
    try:
        first = _run(service.materialize_external_ref(context, ref))
        second = _run(service.materialize_external_ref(context, ref))
    finally:
        _run(client.aclose())
    assert first.created is True
    assert first.completeness == "complete"
    assert second.created is False
    assert second.media.media_id == first.media.media_id
    assert len(requests) == 1
    with sqlite_repositories.transaction() as tx:
        assert tx.find_by_external_ref("tmdb", "movie", "11") is not None
        fields = {
            row["field_name"]: row["value"] for row in tx.list_source_values(first.media.media_id)
        }
        assert fields["summary"] == "space"
        assert fields["release_date"] == "1977-05-25"
        assert fields["runtime"] == 121
        ratings = tx.list_ratings(first.media.media_id)
        assert ratings[0]["score"] == 8.2
        image_urls = [row["url"] for row in tx.list_images(first.media.media_id)]
    assert image_urls == ["https://image.tmdb.org/t/p/w500/poster.jpg"]


def test_tmdb_refresh_paths_keep_stored_data(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    requests: list[httpx.Request] = []
    registration, client = _tmdb_registration(requests)
    service = CatalogService(
        sqlite_repositories,
        ProviderRegistry([registration], enabled_provider_ids=frozenset({"tmdb"})),
    )
    media_id = _public_media(sqlite_repositories, title="Legacy TMDB")
    with sqlite_repositories.transaction() as tx:
        tx.attach_external_ref(
            "tmdb",
            "movie",
            "550",
            media_id,
            url=None,
            observed_at="2026-01-01T00:00:00+00:00",
            source_updated_at=None,
        )
    try:
        with pytest.raises(ServiceError, match="storage_policy_blocked"):
            _run(service.refresh_media(_maintain(context), media_id))
        details = _run(service.refresh_media_if_stale(context, media_id, max_age_seconds=1))
    finally:
        _run(client.aclose())
    assert requests == []
    assert details.media.title == "Legacy TMDB"
    with sqlite_repositories.transaction() as tx:
        assert tx.list_source_values(media_id) == []
        assert tx.list_ratings(media_id) == []
        assert tx.list_images(media_id) == []


def test_tmdb_cover_backfill_does_not_write(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    requests: list[httpx.Request] = []
    registration, client = _tmdb_registration(requests)
    service = CatalogService(
        sqlite_repositories,
        ProviderRegistry([registration], enabled_provider_ids=frozenset({"tmdb"})),
    )
    media_id = _public_media(sqlite_repositories, title="Coverless TMDB")
    with sqlite_repositories.transaction() as tx:
        tx.attach_external_ref(
            "tmdb",
            "movie",
            "550",
            media_id,
            url=None,
            observed_at="2026-01-01T00:00:00+00:00",
            source_updated_at=None,
        )
    _run(
        LibraryService(sqlite_repositories).add(
            context,
            media_id,
            status="planned",
            expected_revision=0,
            request_key="tmdb-cover-item",
        )
    )
    try:
        result = _run(service.backfill_missing_covers(context, limit=5))
    finally:
        _run(client.aclose())
    assert requests == []
    assert result.checked == 1
    assert result.refreshed == 0
    assert result.remaining == 1
    with sqlite_repositories.transaction() as tx:
        assert tx.list_images(media_id) == []


def test_local_search_does_not_call_tmdb(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    requests: list[httpx.Request] = []
    registration, client = _tmdb_registration(requests)
    service = CatalogService(
        sqlite_repositories,
        ProviderRegistry([registration], enabled_provider_ids=frozenset({"tmdb"})),
    )
    _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Local Only Item",
            media_type="movie",
            entity_kind="work",
            request_key="local-search-tmdb",
        )
    )
    try:
        result = _run(
            service.search_local(
                context,
                CatalogSearchRequest(query="Local Only", include_private=True, limit=10),
            )
        )
    finally:
        _run(client.aclose())
    assert any(getattr(item, "title", None) == "Local Only Item" for item in result.items)
    assert requests == []
