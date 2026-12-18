"""Notification watcher tests against the real loopback MCP fixture (P6)."""

from __future__ import annotations

import asyncio
import threading
import time

from scripts.mcp_dynamic_fixture import (
    DynamicMcpFixture,
    FixtureToolSpec,
    build_dynamic_fixture,
)
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from harness_adapters.business.remote_discovery import McpAuthMaterial
from otakuneko_backend.mcp.notifications import McpNotificationManager, McpWatchTarget

_SERVER_ID = "srv-watch"


def _serve(fixture: DynamicMcpFixture) -> tuple[UvicornServer, threading.Thread]:
    server = UvicornServer(
        UvicornConfig(
            fixture.app,
            host="127.0.0.1",
            port=fixture.port,
            log_config=None,
            access_log=False,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started:
        assert thread.is_alive(), "dynamic MCP fixture exited before startup"
        if time.monotonic() > deadline:
            raise AssertionError("dynamic MCP fixture did not start in time")
        time.sleep(0.01)
    return server, thread


def test_watcher_refreshes_after_tools_list_changed() -> None:
    fixture = build_dynamic_fixture(tools=[FixtureToolSpec("echo")])
    server, thread = _serve(fixture)
    try:
        refreshed: list[str] = []

        async def watch_target(server_id: str) -> McpWatchTarget | None:
            if server_id != _SERVER_ID:
                return None
            return McpWatchTarget(
                server_id=server_id,
                endpoint=fixture.url,
                auth=McpAuthMaterial(auth_type="none"),
                mode="legacy",
            )

        async def scenario() -> None:
            async def on_changed(server_id: str) -> None:
                refreshed.append(server_id)

            manager = McpNotificationManager(
                watch_target=watch_target,
                on_tools_changed=on_changed,
                debounce_seconds=0.05,
            )
            await manager.sync([_SERVER_ID])
            assert manager.watched() == (_SERVER_ID,)
            await _wait_until(lambda: bool(fixture.state.sessions))
            fixture.state.add_tool(FixtureToolSpec("added"))
            await fixture.state.notify_tools_changed()
            await _wait_until(lambda: refreshed == [_SERVER_ID])
            await manager.sync([])
            assert manager.watched() == ()
            await manager.aclose()

        asyncio.run(scenario())
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_watcher_stops_without_events() -> None:
    fixture = build_dynamic_fixture(tools=[FixtureToolSpec("echo")])
    server, thread = _serve(fixture)
    try:

        async def scenario() -> None:
            async def watch_target(server_id: str) -> McpWatchTarget | None:
                return McpWatchTarget(
                    server_id=server_id,
                    endpoint=fixture.url,
                    auth=McpAuthMaterial(auth_type="none"),
                    mode="legacy",
                )

            manager = McpNotificationManager(
                watch_target=watch_target,
                on_tools_changed=_fail,
                debounce_seconds=0.05,
            )
            await manager.sync([_SERVER_ID])
            await _wait_until(lambda: bool(fixture.state.sessions))
            await manager.aclose()
            assert manager.watched() == ()

        asyncio.run(scenario())
    finally:
        server.should_exit = True
        thread.join(timeout=10)


async def _fail(server_id: str) -> None:
    raise AssertionError(f"unexpected notification for {server_id}")


def test_watcher_uses_modern_subscription_stream(monkeypatch) -> None:
    from contextlib import asynccontextmanager

    from mcp.shared.subscriptions import ToolsListChanged

    from otakuneko_backend.mcp import notifications as module

    class _FakeClient:
        protocol_version = "2026-07-28"

        async def list_tools(self) -> tuple[()]:
            return ()

        def listen(self, *, tools_list_changed: bool = False):
            assert tools_list_changed is True
            return _FakeSubscription()

    class _FakeSubscription:
        def __aiter__(self):
            return self

        async def __anext__(self):
            if getattr(self, "_done", False):
                raise StopAsyncIteration
            self._done = True
            return ToolsListChanged()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc) -> None:
            return None

    @asynccontextmanager
    async def fake_open(*args, **kwargs):
        yield _FakeClient()

    monkeypatch.setattr(module, "open_mcp_client", fake_open)
    refreshed: list[str] = []

    async def scenario() -> None:
        async def watch_target(server_id: str) -> McpWatchTarget | None:
            return McpWatchTarget(
                server_id=server_id,
                endpoint="http://127.0.0.1:9/mcp",
                auth=McpAuthMaterial(auth_type="none"),
            )

        async def on_changed(server_id: str) -> None:
            refreshed.append(server_id)

        manager = McpNotificationManager(
            watch_target=watch_target,
            on_tools_changed=on_changed,
            debounce_seconds=0.01,
        )
        await manager.sync([_SERVER_ID])
        await _wait_until(lambda: refreshed == [_SERVER_ID])
        await manager.aclose()

    asyncio.run(scenario())


async def _wait_until(predicate, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition was not reached in time")
        await asyncio.sleep(0.02)
