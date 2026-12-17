"""Offline integration tests for the internal TMDB read API.

The standalone TMDB MCP sidecar calls this API with a backend-minted service
identity plus the caller's own bearer token; these tests exercise that boundary
against a real Uvicorn instance and a mock TMDB upstream.
"""

from __future__ import annotations

import asyncio
import socket
import time
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from otakuneko_backend.composition import build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app
from otakuneko_backend.internal_api import (
    SERVICE_IDENTITY_HEADER,
    internal_api_audience,
    internal_api_base_url,
)
from otakuneko_backend.mcp.business_client import (
    BANGUMI_MCP_SERVICE_ID,
    TMDB_MCP_SERVICE_ID,
    BusinessApiClient,
    RemoteTmdbReads,
)
from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE
from otakuneko_backend.mcp.internal_identity import mint_internal_token
from otakuneko_services.contracts import ServiceError

INTERNAL_SECRET = "tmdb-internal-secret-with-at-least-32-bytes"
TMDB_TOKEN = "owner-supplied-tmdb-token"


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _config(tmp_path: Path, port: int) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=tmp_path / "tmdb-internal.sqlite3",
        postgres_dsn=None,
        local_setup_secret="tmdb-internal-setup-secret",
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        http_cursor_secret="tmdb-internal-cursor-secret-with-32-bytes",
        http_host="127.0.0.1",
        http_port=port,
        bangumi_enabled=False,
        agent_data_dir=tmp_path / "agent",
        mcp_internal_secret=INTERNAL_SECRET,
        mcp_internal_url=f"http://127.0.0.1:{_free_port()}/mcp",
        mcp_tmdb_url=f"http://127.0.0.1:{_free_port()}/mcp",
        tmdb_read_allowed=True,
        tmdb_read_access_token=TMDB_TOKEN,
        tmdb_agent_allowed=True,
    )


def _upstream() -> tuple[httpx.AsyncClient, list[str]]:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        path = request.url.path
        if path.endswith("/search/multi") or path.endswith("/search/movie"):
            return httpx.Response(
                200,
                json={
                    "page": 1,
                    "total_pages": 2,
                    "results": [
                        {
                            "id": 550,
                            "media_type": "movie",
                            "title": "Fight Club",
                            "original_title": "Fight Club",
                            "overview": "An insomniac office worker.",
                            "release_date": "1999-10-15",
                            "poster_path": "/poster.jpg",
                            "genre_ids": [18],
                            "vote_average": 8.4,
                            "vote_count": 100,
                        }
                    ],
                },
            )
        if path.endswith("/discover/tv"):
            return httpx.Response(
                200,
                json={
                    "page": 1,
                    "total_pages": 1,
                    "results": [
                        {
                            "id": 1399,
                            "name": "Game of Thrones",
                            "original_name": "Game of Thrones",
                            "overview": "Noble families vie for control.",
                            "first_air_date": "2011-04-17",
                            "poster_path": "/tv.jpg",
                            "genre_ids": [10765],
                            "vote_average": 8.4,
                            "vote_count": 100,
                        }
                    ],
                },
            )
        if path.endswith("/movie/550"):
            return httpx.Response(
                200,
                json={
                    "id": 550,
                    "title": "Fight Club",
                    "original_title": "Fight Club",
                    "overview": "An insomniac office worker.",
                    "release_date": "1999-10-15",
                    "poster_path": "/poster.jpg",
                    "genres": [{"id": 18, "name": "Drama"}],
                    "origin_country": ["US"],
                    "runtime": 139,
                    "vote_average": 8.4,
                    "vote_count": 100,
                },
            )
        if path.endswith("/tv/1399"):
            return httpx.Response(
                200,
                json={
                    "id": 1399,
                    "name": "Game of Thrones",
                    "original_name": "Game of Thrones",
                    "overview": "Noble families vie for control.",
                    "first_air_date": "2011-04-17",
                    "poster_path": "/tv.jpg",
                    "genres": [{"id": 10765, "name": "Sci-Fi & Fantasy"}],
                    "origin_country": ["US"],
                    "episode_run_time": [60],
                    "seasons": [
                        {
                            "id": 3624,
                            "season_number": 0,
                            "name": "Specials",
                            "overview": "",
                            "air_date": None,
                            "episode_count": 1,
                            "poster_path": None,
                        }
                    ],
                },
            )
        if path.endswith("/tv/1399/season/1"):
            return httpx.Response(
                200,
                json={
                    "id": 3625,
                    "season_number": 1,
                    "name": "Season 1",
                    "overview": "",
                    "air_date": "2011-04-17",
                    "poster_path": None,
                    "episodes": [
                        {
                            "id": 63056,
                            "season_number": 1,
                            "episode_number": 1,
                            "name": "Winter Is Coming",
                            "overview": "Northern lords prepare.",
                            "air_date": "2011-04-17",
                            "runtime": 62,
                            "still_path": None,
                            "vote_average": 8.0,
                            "vote_count": 10,
                        }
                    ],
                },
            )
        if path.endswith("/tv/1399/season/1/episode/2"):
            return httpx.Response(
                200,
                json={
                    "id": 63057,
                    "season_number": 1,
                    "episode_number": 2,
                    "name": "The Kingsroad",
                    "overview": "The journey begins.",
                    "air_date": "2011-04-24",
                    "runtime": 56,
                    "still_path": None,
                    "vote_average": 8.1,
                    "vote_count": 12,
                },
            )
        if path.endswith("/configuration"):
            return httpx.Response(
                200,
                json={
                    "images": {
                        "secure_base_url": "https://image.tmdb.org/t/p/",
                        "poster_sizes": ["w92", "w500", "original"],
                    }
                },
            )
        return httpx.Response(404, json={"status_message": "not found"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), paths


def _caller_token(*, owner_id: str, tenant_id: str, audience: str) -> str:
    return mint_internal_token(
        secret=INTERNAL_SECRET,
        audience=audience,
        principal_id=owner_id,
        principal_kind="internal_user",
        tenant_id=tenant_id,
        authorization_subject_ref=owner_id,
        delegation_ref=None,
        run_id="tmdb-mcp-test",
        scopes={"catalog.read", MCP_ACCESS_SCOPE},
        ttl_seconds=60,
    )


def _service_token(principal_id: str = TMDB_MCP_SERVICE_ID) -> str:
    return mint_internal_token(
        secret=INTERNAL_SECRET,
        audience=internal_api_audience(),
        principal_id=principal_id,
        principal_kind="internal_user",
        tenant_id="otakuneko",
        authorization_subject_ref=principal_id,
        delegation_ref=None,
        run_id="tmdb-mcp-test",
        scopes={"internal.business.read"},
        ttl_seconds=60,
    )


def test_internal_tmdb_routes_serve_reads_for_the_tmdb_service_identity(
    tmp_path: Path, fake_identity_verifier
) -> None:
    async def exercise() -> None:
        port = _free_port()
        config = _config(tmp_path, port)
        upstream, upstream_paths = _upstream()
        services = build_services(
            config,
            identity_verifier=fake_identity_verifier,
            provider_http_client=upstream,
        )
        owner = services.identity.initialize_local_owner(
            "tmdb-internal-setup-secret", display_name="TMDB Owner"
        )
        context = services.identity.context_from_session(services.identity.issue_local_session())
        manage_context = replace(context, scopes=context.scopes | {"catalog.manage"})
        settings = services.source_settings.update(
            context=manage_context,
            source_id="tmdb.api",
            enabled=True,
            configuration={"language": "zh-CN", "access_token": TMDB_TOKEN},
            expected_revision=0,
        )
        assert settings.enabled is True

        app = create_app(config=config, services=services)
        uvicorn = UvicornServer(
            UvicornConfig(
                app,
                host="127.0.0.1",
                port=port,
                log_config=None,
                access_log=False,
            )
        )
        server_task = asyncio.create_task(uvicorn.serve())
        caller = httpx.AsyncClient(
            base_url=internal_api_base_url(config),
            timeout=10.0,
            trust_env=False,
        )
        client = BusinessApiClient(
            base_url=internal_api_base_url(config),
            service_secret=INTERNAL_SECRET,
            audience=internal_api_audience(),
            service_id=TMDB_MCP_SERVICE_ID,
            client=caller,
        )
        reads = RemoteTmdbReads(client)
        caller_token = _caller_token(
            owner_id=owner.user_id,
            tenant_id=owner.tenant_id,
            audience=config.mcp_tmdb_url or "",
        )
        caller_identity = type("Token", (), {"token": caller_token})()
        try:
            deadline = time.monotonic() + 10
            while not uvicorn.started and time.monotonic() < deadline:
                if server_task.done():
                    await server_task
                await asyncio.sleep(0.02)
            assert uvicorn.started, "internal TMDB API server failed to start"

            page = await reads.search(
                caller_identity, query="fight", media_type="all", page=1, language="zh-CN"
            )
            assert page["page"] == 1
            assert page["next_page"] == 2
            assert page["source_id"] == "tmdb.api"
            assert page["items"][0]["external_id"] == "550"
            assert page["items"][0]["title"] == "Fight Club"

            discovered = await reads.discover(
                caller_identity,
                media_type="tv",
                country="US",
                category=None,
                page=1,
                language=None,
            )
            assert discovered["items"][0]["media_type"] == "tv"

            work = await reads.work(
                caller_identity, media_type="movie", external_id="550", language=None
            )
            assert work["title"] == "Fight Club"
            assert work["genre_names"] == ["Drama"]

            season = await reads.season(
                caller_identity, external_id="1399", season_number=1, language=None
            )
            assert season["season_number"] == 1
            assert season["episodes"][0]["episode_number"] == 1

            episode = await reads.episode(
                caller_identity,
                external_id="1399",
                season_number=1,
                episode_number=2,
                language=None,
            )
            assert episode["name"] == "The Kingsroad"

            # The sidecar identity must stay inside the TMDB read namespace.
            foreign = await caller.get(
                "tmdb/search",
                params={"query": "fight"},
                headers={
                    "authorization": f"Bearer {caller_token}",
                    SERVICE_IDENTITY_HEADER: _service_token("some-other-service"),
                },
            )
            assert foreign.status_code in {401, 403}

            bangumi_namespace = await caller.get(
                "tmdb/search",
                params={"query": "fight"},
                headers={
                    "authorization": f"Bearer {caller_token}",
                    SERVICE_IDENTITY_HEADER: _service_token(BANGUMI_MCP_SERVICE_ID),
                },
            )
            assert bangumi_namespace.status_code == 403
            assert bangumi_namespace.json()["error"]["code"] == "permission_denied"

            missing_service = await caller.get(
                "tmdb/search",
                params={"query": "fight"},
                headers={"authorization": f"Bearer {caller_token}"},
            )
            assert missing_service.status_code == 401

            # Disabling the Source makes the very next call fail closed.
            calls_before_disable = len(upstream_paths)
            services.source_settings.update(
                context=manage_context,
                source_id="tmdb.api",
                enabled=False,
                expected_revision=settings.revision,
            )
            with pytest.raises(ServiceError) as failure:
                await reads.search(
                    caller_identity, query="fight", media_type="all", page=1, language=None
                )
            assert failure.value.code == "source_disabled"
            assert len(upstream_paths) == calls_before_disable
            assert "/3/search/multi" in upstream_paths
        finally:
            uvicorn.should_exit = True
            await server_task
            await caller.aclose()
            await upstream.aclose()
            await services.archive_datasets.aclose()

    asyncio.run(exercise())
