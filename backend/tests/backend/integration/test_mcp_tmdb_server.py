"""Offline integration tests for the standalone TMDB MCP sidecar.

The TMDB MCP is a read-only, open-world sidecar: these tests prove the tool
directory, the authenticated envelope shape, the liveness endpoint and the
budget fail-closed behaviour with a fake reads adapter (no network).
"""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.provider import AccessToken, TokenVerifier
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from otakuneko_backend.mcp import tmdb_tools
from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE
from otakuneko_backend.mcp.server import (
    MCPHTTPSettings,
    SafeMCPServer,
    create_mcp_app,
)
from otakuneko_backend.mcp.tmdb_tools import register_tmdb_tools

ISSUER = "https://identity.example.test"
ACCESS_TOKEN = "tmdb-sidecar-access-token"


class _TokenVerifier(TokenVerifier):
    def __init__(self, resource_url: str) -> None:
        self.resource_url = resource_url

    async def verify_token(self, token: str) -> AccessToken | None:
        if token != ACCESS_TOKEN:
            return None
        return AccessToken(
            token=token,
            client_id="batch15-tmdb-test-client",
            scopes=[MCP_ACCESS_SCOPE],
            expires_at=int(time.time()) + 600,
            resource=self.resource_url,
            subject="tmdb-subject",
            claims={"iss": ISSUER, "principal_kind": "user", "user_id": "owner-1"},
        )


class _FakeTmdbReads:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def search(
        self,
        _token: Any,
        *,
        query: str,
        media_type: str,
        page: int,
        language: str | None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "search",
                {
                    "query": query,
                    "media_type": media_type,
                    "page": page,
                    "language": language,
                },
            )
        )
        return {
            "source_id": "tmdb.api",
            "language": language or "zh-CN",
            "page": page,
            "next_page": 3,
            "items": [
                {
                    "provider_id": "tmdb",
                    "entity_type": "work",
                    "external_id": "693134",
                    "media_type": "movie",
                    "title": "Dune: Part Two",
                    "original_title": "Dune: Part Two",
                    "overview": "Paul Atreides unites with the Fremen.",
                    "release_date": "2024-02-27",
                    "poster_url": "https://image.tmdb.org/t/p/w500/poster.jpg",
                    "genre_ids": [878, 12],
                    "rating": 8.2,
                    "vote_count": 6000,
                }
            ],
        }

    async def discover(
        self,
        _token: Any,
        *,
        media_type: str,
        country: str | None,
        category: str | None,
        page: int,
        language: str | None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "discover",
                {
                    "media_type": media_type,
                    "country": country,
                    "category": category,
                    "page": page,
                    "language": language,
                },
            )
        )
        return {
            "source_id": "tmdb.api",
            "language": language or "zh-CN",
            "page": page,
            "next_page": None,
            "items": [],
        }

    async def work(
        self,
        _token: Any,
        *,
        media_type: str,
        external_id: str,
        language: str | None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "work",
                {
                    "media_type": media_type,
                    "external_id": external_id,
                    "language": language,
                },
            )
        )
        return {
            "provider_id": "tmdb",
            "entity_type": "work",
            "external_id": external_id,
            "media_type": media_type,
            "title": "Dune: Part Two",
            "original_title": "Dune: Part Two",
            "overview": "Paul Atreides unites with the Fremen.",
            "release_date": "2024-02-27",
            "poster_url": "https://image.tmdb.org/t/p/w500/poster.jpg",
            "genre_ids": [878, 12],
            "genre_names": ["Science Fiction", "Adventure"],
            "origin_countries": ["US"],
            "show_type": None,
            "runtime_minutes": 167,
            "seasons": [],
        }

    async def season(
        self,
        _token: Any,
        *,
        external_id: str,
        season_number: int,
        language: str | None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "season",
                {
                    "external_id": external_id,
                    "season_number": season_number,
                    "language": language,
                },
            )
        )
        return {
            "provider_id": "tmdb",
            "entity_type": "season",
            "external_id": "3624",
            "parent_external_id": external_id,
            "season_number": season_number,
            "name": "Season 1",
            "overview": "",
            "air_date": "2011-04-17",
            "poster_url": "https://image.tmdb.org/t/p/w500/season.jpg",
            "episodes": [
                {
                    "provider_id": "tmdb",
                    "entity_type": "episode",
                    "external_id": "63056",
                    "parent_external_id": external_id,
                    "season_number": season_number,
                    "episode_number": 1,
                    "name": "Winter Is Coming",
                    "overview": "The North remembers.",
                    "air_date": "2011-04-17",
                    "runtime_minutes": 62,
                    "still_url": "https://image.tmdb.org/t/p/w500/still.jpg",
                    "rating": 8.4,
                    "vote_count": 120,
                }
            ],
        }

    async def episode(
        self,
        _token: Any,
        *,
        external_id: str,
        season_number: int,
        episode_number: int,
        language: str | None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "episode",
                {
                    "external_id": external_id,
                    "season_number": season_number,
                    "episode_number": episode_number,
                    "language": language,
                },
            )
        )
        return {
            "provider_id": "tmdb",
            "entity_type": "episode",
            "external_id": "63057",
            "parent_external_id": external_id,
            "season_number": season_number,
            "episode_number": episode_number,
            "name": "The Kingsroad",
            "overview": "The journey south begins.",
            "air_date": "2011-04-24",
            "runtime_minutes": 56,
            "still_url": "https://image.tmdb.org/t/p/w500/still.jpg",
            "rating": 8.1,
            "vote_count": 110,
        }


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _start_tmdb_mcp(url: str, reads: _FakeTmdbReads) -> tuple[UvicornServer, threading.Thread]:
    port = url.rsplit(":", 1)[1].split("/")[0]
    parsed_port = int(port)
    settings = MCPHTTPSettings(
        issuer_url=ISSUER,
        resource_server_url=url,
        port=parsed_port,
        catalog="tmdb",
    )
    app = create_mcp_app(
        None,
        settings,
        _TokenVerifier(url),
        tmdb_reads=reads,
    )
    server = UvicornServer(
        UvicornConfig(
            app,
            host="127.0.0.1",
            port=parsed_port,
            log_config=None,
            access_log=False,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        if not thread.is_alive():
            raise AssertionError("TMDB MCP server exited before starting")
        time.sleep(0.02)
    assert server.started, "TMDB MCP server failed to start"
    return server, thread


def test_tmdb_mcp_directory_and_tool_calls() -> None:
    async def exercise() -> None:
        port = _free_port()
        resource_url = f"http://127.0.0.1:{port}/mcp"
        reads = _FakeTmdbReads()
        server, thread = _start_tmdb_mcp(resource_url, reads)
        try:
            async with httpx2.AsyncClient(timeout=5) as http_client:
                unauthenticated = await http_client.post(
                    resource_url,
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-11-25",
                            "capabilities": {},
                            "clientInfo": {"name": "test", "version": "1.0"},
                        },
                    },
                    headers={
                        "Accept": "application/json, text/event-stream",
                        "Content-Type": "application/json",
                    },
                )
                assert unauthenticated.status_code == 401

                health = await http_client.get(f"http://127.0.0.1:{port}/healthz")
                assert health.status_code == 200
                assert health.json() == {"status": "ok", "service": "tmdb-mcp"}

            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {ACCESS_TOKEN}"}, timeout=5
            ) as http_client:
                transport = streamable_http_client(resource_url, http_client=http_client)
                async with Client(transport, mode="legacy") as client:
                    directory = await client.list_tools()
                    tools = {tool.name: tool for tool in directory.tools}
                    assert set(tools) == {
                        "tmdb_search",
                        "tmdb_discover",
                        "tmdb_get_work",
                        "tmdb_get_season",
                        "tmdb_get_episode",
                    }
                    for tool in tools.values():
                        assert tool.annotations is not None
                        assert tool.annotations.read_only_hint is True
                        assert tool.annotations.destructive_hint is False
                        assert tool.annotations.idempotent_hint is True
                        assert tool.annotations.open_world_hint is True
                    assert "query" in tools["tmdb_search"].input_schema["required"]
                    assert set(tools["tmdb_get_work"].input_schema["required"]) == {
                        "media_type",
                        "external_id",
                    }
                    assert not any(
                        field in tools["tmdb_search"].input_schema["properties"]
                        for field in ("principal_id", "tenant_id", "scopes", "approval")
                    )

                    search = await client.call_tool(
                        "tmdb_search",
                        {"query": "dune", "media_type": "all", "page": 2, "language": "zh-CN"},
                    )
                    assert search.is_error is False
                    search_data = search.structured_content["data"]
                    assert search_data["source_id"] == "tmdb.api"
                    assert search_data["next_page"] == 3
                    assert search_data["items"][0]["title"] == "Dune: Part Two"
                    assert search_data["items"][0]["genre_ids"] == [878, 12]

                    discover = await client.call_tool(
                        "tmdb_discover",
                        {
                            "media_type": "tv",
                            "country": "JP",
                            "category": "variety",
                            "page": 1,
                        },
                    )
                    assert discover.is_error is False
                    assert discover.structured_content["data"]["items"] == []

                    work = await client.call_tool(
                        "tmdb_get_work",
                        {"media_type": "movie", "external_id": "693134", "language": "en-US"},
                    )
                    assert work.is_error is False
                    assert work.structured_content["data"]["runtime_minutes"] == 167
                    assert work.structured_content["data"]["genre_names"] == [
                        "Science Fiction",
                        "Adventure",
                    ]

                    season = await client.call_tool(
                        "tmdb_get_season", {"external_id": "1399", "season_number": 1}
                    )
                    assert season.is_error is False
                    assert season.structured_content["data"]["parent_external_id"] == "1399"
                    assert season.structured_content["data"]["episodes"][0]["name"] == (
                        "Winter Is Coming"
                    )

                    episode = await client.call_tool(
                        "tmdb_get_episode",
                        {"external_id": "1399", "season_number": 1, "episode_number": 2},
                    )
                    assert episode.is_error is False
                    assert episode.structured_content["data"]["episode_number"] == 2
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive(), "TMDB MCP server failed to stop"

        assert reads.calls == [
            (
                "search",
                {
                    "query": "dune",
                    "media_type": "all",
                    "page": 2,
                    "language": "zh-CN",
                },
            ),
            (
                "discover",
                {
                    "media_type": "tv",
                    "country": "JP",
                    "category": "variety",
                    "page": 1,
                    "language": None,
                },
            ),
            (
                "work",
                {
                    "media_type": "movie",
                    "external_id": "693134",
                    "language": "en-US",
                },
            ),
            (
                "season",
                {"external_id": "1399", "season_number": 1, "language": None},
            ),
            (
                "episode",
                {
                    "external_id": "1399",
                    "season_number": 1,
                    "episode_number": 2,
                    "language": None,
                },
            ),
        ]

    asyncio.run(exercise())


def test_tmdb_tools_fail_closed_without_a_caller_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tmdb_tools, "get_access_token", lambda: None)
    reads = _FakeTmdbReads()
    server = SafeMCPServer("test-tmdb")
    register_tmdb_tools(server, reads)

    result = asyncio.run(server.call_tool("tmdb_search", {"query": "dune"}))

    assert result.is_error
    assert result.structured_content["error"]["code"] == "authentication_required"
    assert reads.calls == []


def test_tmdb_tools_reject_results_over_the_capability_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tmdb_tools, "get_access_token", lambda: SimpleNamespace(token="caller-token")
    )

    class _HugeReads(_FakeTmdbReads):
        async def work(self, _token: Any, **_kwargs: Any) -> dict[str, Any]:
            return {"provider_id": "tmdb", "entity_type": "work", "overview": "x" * 70_000}

    reads = _HugeReads()
    server = SafeMCPServer("test-tmdb")
    register_tmdb_tools(server, reads)

    result = asyncio.run(
        server.call_tool("tmdb_get_work", {"media_type": "movie", "external_id": "1"})
    )

    assert result.is_error
    assert result.structured_content["error"]["code"] == "result_too_large"
