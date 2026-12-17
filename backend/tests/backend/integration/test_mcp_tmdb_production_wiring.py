"""Integration wiring for the standalone TMDB MCP sidecar.

There are two production paths:

* the process is configured with ``OTAKUNEKO_MCP_CATALOG=tmdb`` and no composed
  services, so it must build a ``BusinessApiClient`` with the TMDB service
  identity and wrap it in ``RemoteTmdbReads`` (never compose ``BackendServices``);
* the remote reads adapter maps the five tool calls onto the backend's
  ``/internal/v1/tmdb/*`` read API with the caller bearer plus the service token.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest

from otakuneko_backend.internal_api import SERVICE_IDENTITY_HEADER, internal_api_audience
from otakuneko_backend.mcp import server as mcp_server
from otakuneko_backend.mcp.business_client import (
    INTERNAL_READ_SCOPE,
    TMDB_MCP_SERVICE_ID,
    TMDB_READ_TIMEOUT_SECONDS,
    BusinessApiClient,
    RemoteTmdbReads,
)
from otakuneko_backend.mcp.internal_identity import InternalHarnessTokenVerifier
from otakuneko_services.contracts import ServiceError

ISSUER = "https://identity.example.test"
RESOURCE_URL = "http://127.0.0.1:8124/mcp"
INTERNAL_SECRET = "tmdb-internal-secret-with-at-least-32-bytes"
CALLER_TOKEN = "caller-access-token"


class _StopServing(RuntimeError):
    pass


def _business_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTAKUNEKO_MCP_CATALOG", "tmdb")
    monkeypatch.setenv("OTAKUNEKO_MCP_ISSUER_URL", ISSUER)
    monkeypatch.setenv("OTAKUNEKO_MCP_RESOURCE_URL", RESOURCE_URL)
    monkeypatch.setenv("OTAKUNEKO_MCP_INTERNAL_SECRET", INTERNAL_SECRET)
    monkeypatch.setenv("OTAKUNEKO_MCP_INTERNAL_URL", "http://127.0.0.1:18000/mcp")
    monkeypatch.setenv("OTAKUNEKO_HTTP_HOST", "127.0.0.1")
    monkeypatch.setenv("OTAKUNEKO_HTTP_PORT", "18000")
    for name in (
        "OTAKUNEKO_MCP_INTROSPECTION_URL",
        "OTAKUNEKO_MCP_INTROSPECTION_CLIENT_ID",
        "OTAKUNEKO_MCP_INTROSPECTION_CLIENT_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)


def test_tmdb_catalog_builds_remote_reads_without_composing_services(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _business_env(monkeypatch)
    captured: dict[str, Any] = {}

    def fake_create_mcp_app(
        services: Any,
        settings: Any,
        token_verifier: Any,
        **kwargs: Any,
    ) -> Any:
        captured["services"] = services
        captured["settings"] = settings
        captured.update(kwargs)
        raise _StopServing()

    def forbidden_build_services(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the TMDB MCP sidecar must not compose BackendServices")

    monkeypatch.setattr(mcp_server, "create_mcp_app", fake_create_mcp_app)
    monkeypatch.setattr(mcp_server, "build_services", forbidden_build_services)

    with pytest.raises(_StopServing):
        asyncio.run(mcp_server._serve())

    assert captured["services"] is None
    assert captured["settings"].catalog == "tmdb"
    assert captured["reads"] is None
    assert captured["sync"] is None
    assert captured["writes"] is None
    assert captured["calendar_writes"] is None
    tmdb_reads = captured["tmdb_reads"]
    assert isinstance(tmdb_reads, RemoteTmdbReads)
    client = tmdb_reads._client
    assert isinstance(client, BusinessApiClient)
    assert client._base_url == "http://127.0.0.1:18000/internal/v1"
    assert client._service_id == TMDB_MCP_SERVICE_ID
    assert client._audience == internal_api_audience()


def test_remote_tmdb_reads_use_the_internal_tmdb_routes_and_service_identity() -> None:
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, json={"ok": True, "data": {"path": request.url.path}})

    async def exercise() -> None:
        client = BusinessApiClient(
            base_url="http://business.internal/internal/v1",
            service_secret=INTERNAL_SECRET,
            audience=internal_api_audience(),
            service_id=TMDB_MCP_SERVICE_ID,
            client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        )
        try:
            reads = RemoteTmdbReads(client)
            caller = SimpleNamespace(token=CALLER_TOKEN)
            assert await reads.search(
                caller, query="dune", media_type="all", page=1, language="zh-CN"
            ) == {"path": "/internal/v1/tmdb/search"}
            assert await reads.discover(
                caller,
                media_type="tv",
                country="JP",
                category="variety",
                page=1,
                language=None,
            ) == {"path": "/internal/v1/tmdb/discover"}
            assert await reads.work(
                caller, media_type="movie", external_id="11", language=None
            ) == {"path": "/internal/v1/tmdb/works/movie/11"}
            assert await reads.season(
                caller, external_id="1399", season_number=1, language=None
            ) == {"path": "/internal/v1/tmdb/tv/1399/seasons/1"}
            assert await reads.episode(
                caller,
                external_id="1399",
                season_number=1,
                episode_number=2,
                language=None,
            ) == {"path": "/internal/v1/tmdb/tv/1399/seasons/1/episodes/2"}

            assert [request.url.path for request in requests] == [
                "/internal/v1/tmdb/search",
                "/internal/v1/tmdb/discover",
                "/internal/v1/tmdb/works/movie/11",
                "/internal/v1/tmdb/tv/1399/seasons/1",
                "/internal/v1/tmdb/tv/1399/seasons/1/episodes/2",
            ]
            for request in requests:
                assert request.method == "GET"
                assert request.headers["authorization"] == f"Bearer {CALLER_TOKEN}"
                service_token = request.headers[SERVICE_IDENTITY_HEADER]
                verified = await InternalHarnessTokenVerifier(
                    secret=INTERNAL_SECRET, audience=internal_api_audience()
                ).verify_token(service_token)
                assert verified is not None
                assert verified.claims["principal_id"] == TMDB_MCP_SERVICE_ID
                assert verified.claims["principal_kind"] == "internal_user"
                assert INTERNAL_READ_SCOPE in verified.scopes

            assert dict(requests[0].url.params) == {
                "query": "dune",
                "media_type": "all",
                "page": "1",
                "language": "zh-CN",
            }
            assert dict(requests[1].url.params) == {
                "media_type": "tv",
                "country": "JP",
                "category": "variety",
                "page": "1",
            }
        finally:
            await client.aclose()

    assert TMDB_READ_TIMEOUT_SECONDS == 8.0
    asyncio.run(exercise())


def test_remote_tmdb_reads_preserve_business_error_codes() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/discover"):
            return httpx2.Response(
                429,
                json={"ok": False, "error": {"code": "rate_limited"}},
            )
        return httpx2.Response(
            503,
            json={"ok": False, "error": {"code": "upstream_unavailable"}},
        )

    async def exercise() -> None:
        client = BusinessApiClient(
            base_url="http://business.internal/internal/v1",
            service_secret=INTERNAL_SECRET,
            audience=internal_api_audience(),
            service_id=TMDB_MCP_SERVICE_ID,
            client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        )
        try:
            reads = RemoteTmdbReads(client)
            caller = SimpleNamespace(token=CALLER_TOKEN)
            with pytest.raises(ServiceError) as failure:
                await reads.work(caller, media_type="movie", external_id="11", language=None)
            assert failure.value.code == "upstream_unavailable"
            with pytest.raises(ServiceError) as throttled:
                await reads.discover(
                    caller,
                    media_type="movie",
                    country=None,
                    category=None,
                    page=1,
                    language=None,
                )
            assert throttled.value.code == "rate_limited"
        finally:
            await client.aclose()

    asyncio.run(exercise())
