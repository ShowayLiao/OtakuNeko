from __future__ import annotations

import asyncio
import socket
import sys
import time
from collections.abc import Coroutine
from pathlib import Path

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from scripts.mcp_client_fixture import build_fixture, main
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def test_manual_client_fixture_exposes_only_synthetic_authenticated_reads(tmp_path: Path) -> None:
    async def exercise() -> None:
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
        try:
            deadline = time.monotonic() + 10
            while not server.started and time.monotonic() < deadline:
                if task.done():
                    await task
                await asyncio.sleep(0.02)
            assert server.started

            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {fixture.token}"}, timeout=5
            ) as http_client:
                transport = streamable_http_client(fixture.resource_url, http_client=http_client)
                async with Client(transport, mode="legacy") as client:
                    directory = await client.list_tools()
                    assert {tool.name for tool in directory.tools} == {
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
                    result = await client.call_tool("library_list", {"limit": 5})
                    assert result.is_error is False
                    assert result.structured_content["ok"] is True
                    items = result.structured_content["data"]["items"]
                    assert len(items) == 1
                    assert items[0]["media_title"] == "Batch12 Synthetic Book"

            async with httpx2.AsyncClient(timeout=5) as http_client:
                response = await http_client.post(
                    fixture.resource_url,
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    headers={"Accept": "application/json, text/event-stream"},
                )
                assert response.status_code == 401
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=10)

    asyncio.run(exercise())


def test_manual_client_fixture_stops_cleanly_on_keyboard_interrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "argv", ["mcp_client_fixture.py"])

    def interrupt(coroutine: Coroutine[object, object, None]) -> None:
        coroutine.close()
        raise KeyboardInterrupt

    monkeypatch.setattr(asyncio, "run", interrupt)
    try:
        result = main()
    except KeyboardInterrupt:
        pytest.fail("normal Ctrl+C stop must not escape from the fixture CLI")
    assert result == 0
