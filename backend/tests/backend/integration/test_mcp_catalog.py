from __future__ import annotations

import asyncio
import socket
import time
from dataclasses import replace
from pathlib import Path

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Tool, ToolAnnotations
from scripts.mcp_client_fixture import build_fixture
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from harness_adapters.business.discovery import (
    CachedMcpCatalog,
    McpServerDescriptor,
    McpServerSnapshot,
    McpToolSummary,
    discover_server,
    read_resource_payload,
)
from harness_adapters.business.transport import MCPTransportError

_EXPECTED_TOOL_NAMES = {
    "media_search",
    "media_get_detail",
    "media_get_relations",
    "media_get_broadcasts",
    "library_list",
    "library_query",
    "library_stats",
    "library_history",
    "media_batch_get",
    "progress_get",
}


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


async def _start_fixture(tmp_path: Path):
    port = _free_port()
    fixture = await build_fixture(tmp_path / "fixture.sqlite3", port)
    server = UvicornServer(
        UvicornConfig(
            fixture.app,
            host="127.0.0.1",
            port=port,
            log_config=None,
            access_log=False,
        )
    )
    task = asyncio.create_task(server.serve())
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        if task.done():
            await task
        await asyncio.sleep(0.02)
    assert server.started
    return fixture, server, task


def _connected_snapshot(descriptor: McpServerDescriptor, tool_count: int) -> McpServerSnapshot:
    tools = tuple(
        McpToolSummary(name=f"tool_{index}", title=None, description=None, read_only=True)
        for index in range(tool_count)
    )
    return McpServerSnapshot(
        server_id=descriptor.server_id,
        origin=descriptor.origin,
        status="connected",
        name="Media MCP",
        description="media",
        version="0.1.0",
        icon=None,
        tools=tools,
        tool_count=len(tools),
        sections=(
            {
                "id": "tools",
                "title": "工具",
                "type": "mcp_tools",
            },
        ),
        manifest_invalid=False,
        error_code=None,
        last_success_at="2026-01-01T00:00:00+00:00",
    )


def _failed_snapshot(descriptor: McpServerDescriptor) -> McpServerSnapshot:
    return McpServerSnapshot(
        server_id=descriptor.server_id,
        origin=descriptor.origin,
        status="error",
        name=None,
        description=None,
        version=None,
        icon=None,
        tools=None,
        tool_count=None,
        sections=None,
        manifest_invalid=False,
        error_code="discovery_failed",
        last_success_at=None,
    )


def test_live_media_server_self_describes_tools_and_page_manifest(tmp_path: Path) -> None:
    async def exercise() -> None:
        fixture, server, task = await _start_fixture(tmp_path)
        try:
            descriptor = McpServerDescriptor(server_id="otakuneko-media", url=fixture.resource_url)

            snapshot = await discover_server(descriptor, token_factory=lambda _url: fixture.token)

            assert snapshot.status == "connected"
            assert snapshot.name == "Media MCP"
            assert snapshot.version == "0.2.0"
            assert snapshot.icon == "/icons/media-mcp.svg"
            assert snapshot.manifest_invalid is False
            assert snapshot.tool_count == len(_EXPECTED_TOOL_NAMES)
            assert {tool.name for tool in snapshot.tools or ()} == _EXPECTED_TOOL_NAMES
            assert all(tool.read_only for tool in snapshot.tools or ())
            assert [section["id"] for section in snapshot.sections or ()] == [
                "tools",
                "settings",
            ]

            payload = await read_resource_payload(
                descriptor, "otakuneko://media/providers", fixture.token
            )
            assert payload["schema_version"] == 1
            assert isinstance(payload["items"], list)

            async def resource_read(uri: str) -> dict[str, object]:
                catalog = CachedMcpCatalog((descriptor,), token_factory=lambda _url: fixture.token)
                return await catalog.read_declared_resource("otakuneko-media", uri)

            # The page manifest only advertises the tabs the console renders; the
            # providers resource stays readable for agents through the MCP itself
            # (``read_resource_payload`` above), not as a console page section.
            with pytest.raises(MCPTransportError) as raised:
                await resource_read("otakuneko://media/providers")
            assert raised.value.code == "resource_not_declared"
            with pytest.raises(MCPTransportError) as raised:
                await resource_read("otakuneko://media/undeclared")
            assert raised.value.code == "resource_not_declared"
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=10)

    asyncio.run(exercise())


def test_unreachable_server_reports_unknown_tools_instead_of_a_static_list() -> None:
    descriptor = McpServerDescriptor(server_id="otakuneko-media", url="http://127.0.0.1:1/mcp")

    snapshot = asyncio.run(discover_server(descriptor, token_factory=lambda _url: "token"))

    assert snapshot.status in {"disconnected", "error"}
    assert snapshot.tools is None
    assert snapshot.tool_count is None
    assert snapshot.sections is None
    assert snapshot.error_code is not None


def test_cached_catalog_reuses_a_fresh_snapshot_without_rediscovery() -> None:
    descriptor = McpServerDescriptor(server_id="otakuneko-media", url="http://127.0.0.1:1/mcp")
    now = [100.0]
    calls: list[str] = []

    async def fake_discover(server, *, token_factory):
        calls.append(server.server_id)
        return _connected_snapshot(server, tool_count=2)

    catalog = CachedMcpCatalog(
        (descriptor,),
        token_factory=lambda _url: "token",
        discover=fake_discover,
        clock=lambda: now[0],
        ttl_seconds=30,
    )

    first = asyncio.run(catalog.snapshot("otakuneko-media"))
    now[0] += 10
    second = asyncio.run(catalog.snapshot("otakuneko-media"))

    assert first is second
    assert first.tool_count == 2
    assert calls == ["otakuneko-media"]


def test_cached_catalog_never_serves_cached_tools_after_a_failure() -> None:
    descriptor = McpServerDescriptor(server_id="otakuneko-media", url="http://127.0.0.1:1/mcp")
    now = [100.0]
    calls: list[int] = []

    async def fake_discover(server, *, token_factory):
        calls.append(1)
        if len(calls) == 1:
            return _connected_snapshot(server, tool_count=2)
        return _failed_snapshot(server)

    catalog = CachedMcpCatalog(
        (descriptor,),
        token_factory=lambda _url: "token",
        discover=fake_discover,
        clock=lambda: now[0],
        ttl_seconds=30,
        failure_backoff_seconds=5,
    )

    asyncio.run(catalog.snapshot("otakuneko-media"))
    now[0] += 31
    failed = asyncio.run(catalog.snapshot("otakuneko-media"))

    assert len(calls) == 2
    assert failed.status == "error"
    assert failed.tools is None
    assert failed.tool_count is None
    assert failed.name == "Media MCP"
    assert failed.last_success_at is not None
    assert failed.error_code == "discovery_failed"

    now[0] += 1
    backed_off = asyncio.run(catalog.snapshot("otakuneko-media"))
    assert backed_off is failed
    assert len(calls) == 2


def test_cached_catalog_reports_connecting_while_a_discovery_is_in_flight() -> None:
    descriptor = McpServerDescriptor(server_id="otakuneko-media", url="http://127.0.0.1:1/mcp")
    release = asyncio.Event()

    async def slow_discover(server, *, token_factory):
        await release.wait()
        return _connected_snapshot(server, tool_count=1)

    catalog = CachedMcpCatalog(
        (descriptor,),
        token_factory=lambda _url: "token",
        discover=slow_discover,
    )

    async def exercise() -> tuple[McpServerSnapshot, McpServerSnapshot]:
        first = asyncio.create_task(catalog.snapshot("otakuneko-media"))
        await asyncio.sleep(0.01)
        in_flight = await catalog.snapshot("otakuneko-media")
        release.set()
        return await first, in_flight

    resolved, in_flight = asyncio.run(exercise())

    assert in_flight.status == "connecting"
    assert in_flight.tools is None
    assert in_flight.tool_count is None
    assert resolved.status == "connected"


def test_agent_validated_tool_listing_refreshes_the_shared_catalog() -> None:
    descriptor = McpServerDescriptor(server_id="otakuneko-media", url="http://127.0.0.1:1/mcp")
    now = [100.0]

    async def never_discover(server, *, token_factory):  # pragma: no cover - must not run
        raise AssertionError("discovery must reuse the Agent-validated listing")

    catalog = CachedMcpCatalog(
        (descriptor,),
        token_factory=lambda _url: "token",
        discover=never_discover,
        clock=lambda: now[0],
    )
    tool = Tool(
        name="media_search",
        description="search",
        input_schema={"type": "object", "additionalProperties": False},
        annotations=ToolAnnotations(read_only_hint=True),
    )

    catalog.record_validated_tools("otakuneko-media", (tool,))
    snapshot = asyncio.run(catalog.snapshot("otakuneko-media"))

    assert snapshot.status == "connected"
    assert snapshot.tool_count == 1
    assert snapshot.tools is not None and snapshot.tools[0].name == "media_search"
    assert snapshot.error_code is None


def test_catalog_unknown_server_is_rejected() -> None:
    descriptor = McpServerDescriptor(server_id="otakuneko-media", url="http://127.0.0.1:1/mcp")
    catalog = CachedMcpCatalog((descriptor,), token_factory=lambda _url: "token")

    with pytest.raises(MCPTransportError) as raised:
        catalog.descriptor("other-server")
    assert raised.value.code == "unknown_server"


def test_unconfigured_catalog_has_no_servers() -> None:
    catalog = CachedMcpCatalog((), token_factory=lambda _url: "token")

    assert catalog.configured is False
    assert catalog.server_ids == ()
    assert asyncio.run(catalog.snapshots()) == ()


def test_snapshot_payload_keeps_unknown_tools_as_null(tmp_path: Path) -> None:
    async def exercise() -> None:
        fixture, server, task = await _start_fixture(tmp_path)
        try:
            descriptor = McpServerDescriptor(server_id="otakuneko-media", url=fixture.resource_url)
            snapshot = await discover_server(descriptor, token_factory=lambda _url: fixture.token)
            payload = snapshot.as_payload()
            assert payload["tool_count"] == len(_EXPECTED_TOOL_NAMES)
            assert isinstance(payload["tools"], list)

            failed = replace(
                snapshot,
                status="disconnected",
                tools=None,
                tool_count=None,
                sections=None,
                error_code="upstream_unavailable",
            ).as_payload()
            assert failed["tools"] is None
            assert failed["tool_count"] is None
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=10)

    asyncio.run(exercise())


def test_live_client_listing_matches_discovery(tmp_path: Path) -> None:
    async def exercise() -> None:
        fixture, server, task = await _start_fixture(tmp_path)
        try:
            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {fixture.token}"}, timeout=5
            ) as http_client:
                transport = streamable_http_client(fixture.resource_url, http_client=http_client)
                async with Client(transport, mode="legacy") as client:
                    listed = await client.list_tools()
                    resources = await client.list_resources()
            assert {tool.name for tool in listed.tools} == _EXPECTED_TOOL_NAMES
            resource_uris = {str(resource.uri) for resource in resources.resources}
            assert "otakuneko://ui/manifest" in resource_uris
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=10)

    asyncio.run(exercise())
