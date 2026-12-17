"""HTTP acceptance tests for the read-only TMDB business routes.

The suite exercises the plan contract
``docs/superpowers/plans/2026-12-01-tmdb-source-service.md`` through the real
FastAPI app and a mocked TMDB upstream:

* deployment-owner switches (``OTAKUNEKO_TMDB_READ_ALLOWED``) and the owner
  supplied API Read Access Token gate every upstream call;
* a disabled or unconfigured source never reaches the network;
* the five read routes map upstream failures to stable business error codes
  (``upstream_auth_failed``, ``rate_limited`` + ``Retry-After``, ...) and set
  ``Cache-Control: no-store`` on successful payloads;
* tokens are encrypted at rest, never echoed by provider views and never
  written to the source settings table.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
from tests.backend.integration.test_http_media import _client, _config

from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app

PROVIDERS_PATH = "/api/v2/catalog/providers"
TMDB_SOURCE_ID = "tmdb.api"
SETUP_HEADERS = {"X-Local-Setup-Secret": "test-only-setup-secret"}

MOVIE_RESULT = {
    "id": 603,
    "media_type": "movie",
    "title": "Dune",
    "original_title": "Dune",
    "overview": "A synthetic desert epic.",
    "release_date": "2021-10-22",
    "poster_path": "/dune-poster.jpg",
    "genre_ids": [878, 12],
    "vote_average": 8.1,
    "vote_count": 12000,
}

TV_RESULT = {
    "id": 1399,
    "media_type": "tv",
    "name": "Synthetic Throne",
    "original_name": "Synthetic Throne",
    "overview": "A synthetic court drama.",
    "first_air_date": "2011-04-17",
    "poster_path": "/throne-poster.jpg",
    "genre_ids": [10765],
    "vote_average": 8.4,
    "vote_count": 22000,
}

MOVIE_DETAIL = {
    "id": 603,
    "title": "Dune",
    "original_title": "Dune",
    "overview": "A synthetic desert epic.",
    "release_date": "2021-10-22",
    "poster_path": "/dune-poster.jpg",
    "genres": [{"id": 878, "name": "Science Fiction"}, {"id": 12, "name": "Adventure"}],
    "origin_country": ["US"],
    "runtime": 155,
    "vote_average": 8.1,
    "vote_count": 12000,
}

TV_DETAIL = {
    "id": 1399,
    "name": "Synthetic Throne",
    "original_name": "Synthetic Throne",
    "overview": "A synthetic court drama.",
    "first_air_date": "2011-04-17",
    "poster_path": "/throne-poster.jpg",
    "genres": [{"id": 10765, "name": "Sci-Fi & Fantasy"}],
    "origin_country": ["US"],
    "type": "Scripted",
    "episode_run_time": [57],
    "seasons": [
        {
            "id": 3624,
            "season_number": 0,
            "name": "Specials",
            "overview": "",
            "air_date": "2010-12-05",
            "episode_count": 1,
            "poster_path": None,
        },
        {
            "id": 3625,
            "season_number": 1,
            "name": "Season 1",
            "overview": "The first season.",
            "air_date": "2011-04-17",
            "episode_count": 10,
            "poster_path": "/season-1.jpg",
        },
    ],
    "vote_average": 8.4,
    "vote_count": 22000,
}

SEASON_DETAIL = {
    "id": 3625,
    "name": "Season 1",
    "overview": "The first season.",
    "air_date": "2011-04-17",
    "season_number": 1,
    "poster_path": "/season-1.jpg",
    "episodes": [
        {
            "id": 63056,
            "name": "Winter Is Coming",
            "overview": "The pilot.",
            "air_date": "2011-04-17",
            "season_number": 1,
            "episode_number": 1,
            "runtime": 62,
            "still_path": "/still-1.jpg",
            "vote_average": 8.9,
            "vote_count": 30000,
        }
    ],
}

EPISODE_DETAIL = {
    "id": 63057,
    "name": "The Kingsroad",
    "overview": "The second episode.",
    "air_date": "2011-04-24",
    "season_number": 1,
    "episode_number": 2,
    "runtime": 56,
    "still_path": "/still-2.jpg",
    "vote_average": 8.6,
    "vote_count": 28000,
}

CONFIGURATION_PAYLOAD = {
    "images": {
        "secure_base_url": "https://image.tmdb.org/t/p/",
        "poster_sizes": ["w500", "original"],
    }
}


class _Upstream:
    """Mock TMDB upstream that records every request it receives."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.auth_failed = False
        self.rate_limited = False
        self.retry_after = "12"

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.handle),
            trust_env=False,
            timeout=5.0,
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.rate_limited:
            return httpx.Response(
                429,
                headers={"Retry-After": self.retry_after},
                json={"status_message": "rate limited"},
            )
        if self.auth_failed:
            return httpx.Response(401, json={"status_message": "unauthorized"})
        path = request.url.path
        if path == "/3/search/multi":
            return httpx.Response(
                200,
                json={"page": 1, "total_pages": 2, "results": [MOVIE_RESULT, TV_RESULT]},
            )
        if path == "/3/search/movie":
            return httpx.Response(
                200, json={"page": 1, "total_pages": 1, "results": [MOVIE_RESULT]}
            )
        if path == "/3/discover/tv":
            return httpx.Response(200, json={"page": 1, "total_pages": 1, "results": [TV_RESULT]})
        if path == "/3/movie/603":
            return httpx.Response(200, json=MOVIE_DETAIL)
        if path == "/3/tv/1399":
            return httpx.Response(200, json=TV_DETAIL)
        if path == "/3/tv/1399/season/1":
            return httpx.Response(200, json=SEASON_DETAIL)
        if path == "/3/tv/1399/season/0":
            return httpx.Response(
                200,
                json={
                    "id": 3624,
                    "name": "Specials",
                    "overview": "",
                    "air_date": "2010-12-05",
                    "season_number": 0,
                    "poster_path": None,
                    "episodes": [],
                },
            )
        if path == "/3/tv/1399/season/1/episode/2":
            return httpx.Response(200, json=EPISODE_DETAIL)
        if path == "/3/configuration":
            return httpx.Response(200, json=CONFIGURATION_PAYLOAD)
        return httpx.Response(404, json={"status_message": "not found"})

    def requests_to(self, path: str) -> list[httpx.Request]:
        return [request for request in self.requests if request.url.path == path]


def _setup_owner(client: Any) -> None:
    response = client.post(
        "/api/v2/auth/setup",
        headers=SETUP_HEADERS,
        json={"display_name": "TMDB Owner"},
    )
    assert response.status_code == 201, response.text


def _view(client: Any) -> dict[str, Any]:
    response = client.get(f"{PROVIDERS_PATH}/{TMDB_SOURCE_ID}")
    assert response.status_code == 200, response.text
    return response.json()


def _enable(client: Any) -> dict[str, Any]:
    response = client.post(
        f"{PROVIDERS_PATH}/{TMDB_SOURCE_ID}/actions/enable",
        json={"expected_revision": _view(client)["revision"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _error(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


def _services(tmp_path: Path, *, allowed: bool, token: str | None):
    config = replace(
        _config(tmp_path / "business.sqlite3"),
        tmdb_read_allowed=allowed,
        tmdb_read_access_token=token,
    )
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    return config, upstream, services


def test_tmdb_routes_require_authentication(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path, allowed=True, token="test-token")
    app = create_app(config=config, services=services)
    with _client(app) as client:
        for path in (
            "/api/v2/tmdb/search?query=Dune&media_type=all",
            "/api/v2/tmdb/discover?media_type=tv&country=CN",
            "/api/v2/tmdb/works/movie/603",
            "/api/v2/tmdb/tv/1399/seasons/1",
            "/api/v2/tmdb/tv/1399/seasons/1/episodes/2",
        ):
            response = client.get(path)
            assert response.status_code == 401, path
            assert _error(response) == "authentication_required"
    assert upstream.requests == []


def test_tmdb_source_stays_deployment_locked_without_permission(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path, allowed=False, token=None)
    app = create_app(config=config, services=services)
    with _client(app) as client:
        _setup_owner(client)
        view = _view(client)
        assert view["enabled"] is False
        assert view["credential_configured"] is False

        response = client.get("/api/v2/tmdb/search?query=Dune&media_type=all")
        assert response.status_code == 503
        assert _error(response) == "source_deployment_locked"

        locked = client.post(
            f"{PROVIDERS_PATH}/{TMDB_SOURCE_ID}/actions/enable",
            json={"expected_revision": view["revision"]},
        )
        assert locked.status_code == 409
        assert _error(locked) == "deployment_locked"
    assert upstream.requests == []


def test_tmdb_disabled_and_unconfigured_sources_never_call_upstream(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path, allowed=True, token=None)
    app = create_app(config=config, services=services)
    with _client(app) as client:
        _setup_owner(client)

        disabled = client.get("/api/v2/tmdb/search?query=Dune&media_type=all")
        assert disabled.status_code == 503
        assert _error(disabled) == "source_disabled"

        enabled = _enable(client)
        assert enabled["enabled"] is True
        assert enabled["credential_configured"] is False

        needs_configuration = client.get("/api/v2/tmdb/search?query=Dune&media_type=all")
        assert needs_configuration.status_code == 503
        assert _error(needs_configuration) == "source_needs_configuration"
    assert upstream.requests == []


def test_tmdb_search_discover_and_detail_routes(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path, allowed=True, token="test-token")
    app = create_app(config=config, services=services)
    with _client(app) as client:
        _setup_owner(client)
        _enable(client)

        search = client.get(
            "/api/v2/tmdb/search",
            params={"query": "  Dune  ", "media_type": "all", "language": "zh-CN"},
        )
        assert search.status_code == 200, search.text
        assert search.headers["cache-control"] == "no-store"
        payload = search.json()
        assert payload["source_id"] == TMDB_SOURCE_ID
        assert payload["language"] == "zh-CN"
        assert payload["page"] == 1
        assert payload["next_page"] == 2
        assert payload["items"][0]["external_id"] == "603"
        assert (
            payload["items"][0]["poster_url"] == "https://image.tmdb.org/t/p/w500/dune-poster.jpg"
        )
        request = upstream.requests_to("/3/search/multi")[-1]
        assert request.headers["authorization"] == "Bearer test-token"
        assert request.url.params["query"] == "Dune"
        assert request.url.params["include_adult"] == "false"
        assert request.url.params["language"] == "zh-CN"

        movie_only = client.get(
            "/api/v2/tmdb/search", params={"query": "Dune", "media_type": "movie", "page": 2}
        )
        assert movie_only.status_code == 200, movie_only.text
        assert movie_only.json()["items"][0]["media_type"] == "movie"
        assert upstream.requests_to("/3/search/movie")[-1].url.params["page"] == "2"

        discover = client.get(
            "/api/v2/tmdb/discover",
            params={"media_type": "tv", "country": "CN", "category": "variety"},
        )
        assert discover.status_code == 200, discover.text
        discover_request = upstream.requests_to("/3/discover/tv")[-1]
        assert discover_request.url.params["with_origin_country"] == "CN"
        assert discover_request.url.params["with_genres"] == "10764"

        work = client.get("/api/v2/tmdb/works/movie/603", params={"language": "zh-CN"})
        assert work.status_code == 200, work.text
        work_payload = work.json()
        assert work_payload["title"] == "Dune"
        assert work_payload["genre_names"] == ["Science Fiction", "Adventure"]
        assert work_payload["runtime_minutes"] == 155
        assert work_payload["origin_countries"] == ["US"]

        tv_work = client.get("/api/v2/tmdb/works/tv/1399")
        assert tv_work.status_code == 200, tv_work.text
        tv_payload = tv_work.json()
        assert tv_payload["seasons"][0]["season_number"] == 0
        assert tv_payload["show_type"] == "Scripted"

        season = client.get("/api/v2/tmdb/tv/1399/seasons/1")
        assert season.status_code == 200, season.text
        assert season.json()["season_number"] == 1
        assert season.json()["episodes"][0]["episode_number"] == 1

        specials = client.get("/api/v2/tmdb/tv/1399/seasons/0")
        assert specials.status_code == 200, specials.text
        assert specials.json()["season_number"] == 0
        assert specials.json()["episodes"] == []

        episode = client.get("/api/v2/tmdb/tv/1399/seasons/1/episodes/2")
        assert episode.status_code == 200, episode.text
        assert episode.json()["episode_number"] == 2
        assert episode.json()["parent_external_id"] == "1399"

        probe = client.post(f"{PROVIDERS_PATH}/{TMDB_SOURCE_ID}/actions/test_connection", json={})
        assert probe.status_code == 200, probe.text
        assert probe.json()["state"] == "success"
        assert upstream.requests_to("/3/configuration")


def test_tmdb_validates_query_parameters(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path, allowed=True, token="test-token")
    app = create_app(config=config, services=services)
    with _client(app) as client:
        _setup_owner(client)
        _enable(client)

        cases = (
            ("/api/v2/tmdb/search", {"query": "   ", "media_type": "all"}, "invalid_query"),
            (
                "/api/v2/tmdb/search",
                {"query": "Dune", "media_type": "anime"},
                "invalid_media_type",
            ),
            (
                "/api/v2/tmdb/search",
                {"query": "Dune", "media_type": "all", "page": 0},
                "invalid_page",
            ),
            ("/api/v2/tmdb/search", {"query": "Dune", "language": "xx-YY"}, "invalid_language"),
            (
                "/api/v2/tmdb/discover",
                {"media_type": "movie", "country": "china"},
                "invalid_country",
            ),
            (
                "/api/v2/tmdb/discover",
                {"media_type": "movie", "category": "variety"},
                "invalid_category",
            ),
            ("/api/v2/tmdb/works/movie/abc", {}, "invalid_external_id"),
            ("/api/v2/tmdb/tv/1399/seasons/1001", {}, "invalid_season_number"),
            ("/api/v2/tmdb/tv/1399/seasons/1/episodes/0", {}, "invalid_episode_number"),
        )
        for path, params, code in cases:
            response = client.get(path, params=params)
            assert response.status_code == 400, (path, params, response.text)
            assert _error(response) == code, (path, params)
        assert upstream.requests_to("/3/search/multi") == []
        assert upstream.requests_to("/3/search/movie") == []


def test_tmdb_upstream_failures_map_to_business_errors(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path, allowed=True, token="test-token")
    app = create_app(config=config, services=services)
    with _client(app) as client:
        _setup_owner(client)
        _enable(client)

        upstream.auth_failed = True
        unauthorized = client.get("/api/v2/tmdb/search?query=Dune&media_type=all")
        assert unauthorized.status_code == 502, unauthorized.text
        assert _error(unauthorized) == "upstream_auth_failed"
        assert "test-token" not in unauthorized.text

        upstream.auth_failed = False
        upstream.rate_limited = True
        limited = client.get("/api/v2/tmdb/search?query=Dune&media_type=all")
        assert limited.status_code == 429, limited.text
        assert _error(limited) == "rate_limited"
        assert limited.headers["retry-after"] == upstream.retry_after

        upstream.rate_limited = False
        missing = client.get("/api/v2/tmdb/works/movie/999999")
        assert missing.status_code == 404, missing.text
        assert _error(missing) == "not_found"


def test_tmdb_disable_stops_upstream_calls_from_published_snapshot(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path, allowed=True, token="test-token")
    app = create_app(config=config, services=services)
    with _client(app) as client:
        _setup_owner(client)
        _enable(client)

        first = client.get("/api/v2/tmdb/search?query=Dune&media_type=all")
        assert first.status_code == 200, first.text
        calls = len(upstream.requests)

        disabled = client.post(
            f"{PROVIDERS_PATH}/{TMDB_SOURCE_ID}/actions/disable",
            json={"expected_revision": _view(client)["revision"]},
        )
        assert disabled.status_code == 200, disabled.text
        assert disabled.json()["enabled"] is False

        after = client.get("/api/v2/tmdb/search?query=Dune&media_type=all")
        assert after.status_code == 503
        assert _error(after) == "source_disabled"
        assert len(upstream.requests) == calls


def test_tmdb_owner_token_is_encrypted_and_never_echoed(tmp_path: Path) -> None:
    config, upstream, services = _services(tmp_path, allowed=True, token=None)
    app = create_app(config=config, services=services)
    database_path = tmp_path / "business.sqlite3"
    with _client(app) as client:
        _setup_owner(client)
        enabled = _enable(client)

        applied = client.post(
            f"{PROVIDERS_PATH}/{TMDB_SOURCE_ID}/actions/apply",
            json={
                "configuration": {"language": "zh-CN", "access_token": "owner-supplied-token"},
                "expected_revision": enabled["revision"],
            },
        )
        assert applied.status_code == 200, applied.text
        assert "owner-supplied-token" not in applied.text

        configured = _view(client)
        assert configured["credential_configured"] is True
        combined = str(configured)
        # The schema still advertises the write-only field, but never its value.
        secret_field = next(
            field for field in configured["configuration_schema"] if field["key"] == "access_token"
        )
        assert secret_field["secret"] is True
        assert "value" not in secret_field
        assert configured["configuration"] == {"language": "zh-CN"}
        assert "owner-supplied-token" not in combined

        search = client.get("/api/v2/tmdb/search?query=Dune&media_type=all")
        assert search.status_code == 200, search.text
        assert "owner-supplied-token" not in search.text
        assert upstream.requests_to("/3/search/multi")[-1].headers["authorization"] == (
            "Bearer owner-supplied-token"
        )

    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            "SELECT configuration FROM source_settings WHERE source_id=?",
            (TMDB_SOURCE_ID,),
        ).fetchone()
    assert row is not None
    stored_settings = str(row[0])
    assert "access_token" not in stored_settings
    assert "owner-supplied-token" not in stored_settings
    raw_database = database_path.read_bytes()
    assert b"owner-supplied-token" not in raw_database
