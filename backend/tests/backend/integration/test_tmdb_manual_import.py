"""HTTP acceptance tests for the explicit TMDB manual import path.

The Batch16 contract (``docs/superpowers/plans/2026-12-04-tmdb-manual-import.md``)
keeps TMDB read-only for search and automatic refresh while allowing a trusted
user action to materialize one candidate into the local catalog:

* ``POST /api/v2/library/collect`` resolves the provider identity through the
  trusted server-side lookup and adds the owner's library item;
* the materialization is idempotent on the external identity, and the library
  write is idempotent on the caller's request key;
* a duplicate collect is rejected instead of creating a second library item;
* a disabled/unconfigured source never reaches the network;
* search and preview never persist media rows.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.backend.integration.test_http_media import _client, _config
from tests.backend.integration.test_http_tmdb import (
    SETUP_HEADERS,
    _enable,
    _Upstream,
)

from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app

LIBRARY_ITEMS_PATH = "/api/v2/library/items"
COLLECT_PATH = "/api/v2/library/collect"


def _setup_owner(client: Any) -> None:
    response = client.post(
        "/api/v2/auth/setup",
        headers=SETUP_HEADERS,
        json={"display_name": "TMDB Import Owner"},
    )
    assert response.status_code == 201, response.text


def _services(tmp_path: Path, *, allowed: bool = True, token: str | None = "test-token"):
    from dataclasses import replace

    config = replace(
        _config(tmp_path / "business.sqlite3"),
        tmdb_read_allowed=allowed,
        tmdb_read_access_token=token,
    )
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    return config, upstream, services


def _collect(client: Any, payload: dict[str, Any], key: str) -> Any:
    return client.post(
        COLLECT_PATH,
        headers={"Idempotency-Key": key},
        json=payload,
    )


def _media_count(services: Any) -> int:
    with services.repositories.transaction() as tx:
        row = tx.execute("SELECT COUNT(*) AS total FROM media_items").fetchone()
    return int(row["total"])


def test_collect_tmdb_candidate_materializes_and_adds_library_item(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path)
    app = create_app(config=config, services=services)
    with _client(app) as client:
        _setup_owner(client)
        _enable(client)

        response = _collect(
            client,
            {
                "provider": "tmdb",
                "entity_type": "movie",
                "external_id": "603",
                "status": "planned",
                "tags": ["imported"],
            },
            "collect-dune",
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["reused_media"] is False
        assert body["materialization"] == "created"
        assert body["completeness"] == "complete"
        assert body["item"]["media_id"] == body["media_id"]
        assert body["item"]["status"] == "planned"
        media_id = body["media_id"]
        assert len(upstream.requests_to("/3/movie/603")) == 1

        detail = client.get(f"/api/v2/catalog/media/{media_id}")
        assert detail.status_code == 200, detail.text
        detail_body = detail.json()
        assert detail_body["media"]["media_id"] == media_id
        assert detail_body["media"]["media_type"] == "movie"
        assert detail_body["titles"][0]["title"] == "Dune"
        assert detail_body["titles"][0]["is_primary"] is True
        fields = {item["field"]: item["value"] for item in detail_body["source_values"]}
        assert fields["summary"] == "A synthetic desert epic."
        assert fields["release_date"] == "2021-10-22"
        assert fields["runtime"] == 155
        assert detail_body["ratings"][0]["score"] == 8.1
        assert detail_body["ratings"][0]["scale_max"] == 10.0
        assert detail_body["images"][0]["image_kind"] == "poster"
        assert detail_body["images"][0]["url"] == "https://image.tmdb.org/t/p/w500/dune-poster.jpg"
        refs = {
            (item["provider"], item["entity_type"], item["external_id"])
            for item in detail_body["external_refs"]
        }
        assert ("tmdb", "movie", "603") in refs
        assert detail_body["library_item_id"] == body["library_item_id"]

        items = client.get(LIBRARY_ITEMS_PATH)
        assert items.status_code == 200
        assert len(items.json()["items"]) == 1


def test_collect_tmdb_candidate_replay_is_idempotent(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path)
    app = create_app(config=config, services=services)
    payload = {"provider": "tmdb", "entity_type": "movie", "external_id": "603"}
    with _client(app) as client:
        _setup_owner(client)
        _enable(client)
        first = _collect(client, payload, "collect-once")
        assert first.status_code == 201, first.text
        second = _collect(client, payload, "collect-once")
        assert second.status_code == 201, second.text
        assert second.json()["media_id"] == first.json()["media_id"]
        assert second.json()["library_item_id"] == first.json()["library_item_id"]
        assert second.json()["reused_media"] is True
        assert len(upstream.requests_to("/3/movie/603")) == 1
        assert len(client.get(LIBRARY_ITEMS_PATH).json()["items"]) == 1


def test_collect_tmdb_candidate_duplicate_is_rejected(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path)
    app = create_app(config=config, services=services)
    payload = {"provider": "tmdb", "entity_type": "movie", "external_id": "603"}
    with _client(app) as client:
        _setup_owner(client)
        _enable(client)
        assert _collect(client, payload, "collect-first").status_code == 201
        duplicate = _collect(client, payload, "collect-second")
        assert duplicate.status_code == 409, duplicate.text
        assert duplicate.json()["error"]["code"] == "duplicate_library_item"
        assert len(upstream.requests_to("/3/movie/603")) == 1
        assert len(client.get(LIBRARY_ITEMS_PATH).json()["items"]) == 1


def test_collect_tmdb_candidate_fails_closed_without_source(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path)
    app = create_app(config=config, services=services)
    with _client(app) as client:
        _setup_owner(client)
        response = _collect(
            client,
            {"provider": "tmdb", "entity_type": "movie", "external_id": "603"},
            "collect-disabled",
        )
        assert response.status_code == 503, response.text
        assert response.json()["error"]["code"] == "source_disabled"
        assert upstream.requests == []


def test_tmdb_search_does_not_persist_media(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path)
    app = create_app(config=config, services=services)
    with _client(app) as client:
        _setup_owner(client)
        _enable(client)
        search = client.get(
            "/api/v2/tmdb/search",
            params={"query": "Dune", "media_type": "all"},
        )
        assert search.status_code == 200, search.text
        assert search.json()["items"][0]["external_id"] == "603"
        assert upstream.requests_to("/3/search/multi")
        assert _media_count(services) == 0
