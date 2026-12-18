"""Tool-list change watchers for user-registered MCP servers (P6).

The MCP SDK supports two notification mechanisms depending on the negotiated protocol
version:

* legacy handshake versions deliver ``notifications/tools/list_changed`` through the
  session ``message_handler``;
* the ``2026-07-28`` protocol exposes ``subscriptions/listen`` streams, which is what
  ``Client.listen(tools_list_changed=True)`` opens.

``McpNotificationManager`` keeps one long-lived watcher per enabled/available server,
debounces bursts of notifications and asks the registration layer to re-discover the
server. Watchers reconnect with bounded exponential backoff and are only maintained for
servers the backend currently considers usable. Servers that never send notifications
are handled by the TTL refresh path instead; nothing here assumes a notification is
delivered.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from mcp.client.session import MessageHandlerFnT
from mcp.client.subscriptions import ListenNotSupportedError
from mcp.shared.subscriptions import ToolsListChanged
from mcp_types import ToolListChangedNotification
from mcp_types.version import MODERN_PROTOCOL_VERSIONS

from harness_adapters.business.remote_discovery import McpAuthMaterial
from harness_adapters.business.transport import open_mcp_client

__all__ = [
    "DEFAULT_NOTIFICATION_DEBOUNCE_SECONDS",
    "DEFAULT_NOTIFICATION_RETRY_MAX_SECONDS",
    "DEFAULT_NOTIFICATION_RETRY_MIN_SECONDS",
    "McpNotificationManager",
    "McpWatchTarget",
]

_LOGGER = logging.getLogger(__name__)

DEFAULT_NOTIFICATION_DEBOUNCE_SECONDS = 0.5
DEFAULT_NOTIFICATION_RETRY_MIN_SECONDS = 1.0
DEFAULT_NOTIFICATION_RETRY_MAX_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class McpWatchTarget:
    """Everything needed to open a read-only watch connection to one MCP server."""

    server_id: str
    endpoint: str
    auth: McpAuthMaterial
    timeout_seconds: float = 10.0
    allow_private_network: bool = False
    mode: str = "auto"


WatchTargetSource = Callable[[str], Awaitable["McpWatchTarget | None"]]
ToolsChangedCallback = Callable[[str], Awaitable[None]]


class McpNotificationManager:
    """Maintain one debounced ``tools/list_changed`` watcher per usable MCP server."""

    def __init__(
        self,
        *,
        watch_target: WatchTargetSource,
        on_tools_changed: ToolsChangedCallback,
        debounce_seconds: float = DEFAULT_NOTIFICATION_DEBOUNCE_SECONDS,
        retry_min_seconds: float = DEFAULT_NOTIFICATION_RETRY_MIN_SECONDS,
        retry_max_seconds: float = DEFAULT_NOTIFICATION_RETRY_MAX_SECONDS,
    ) -> None:
        self._watch_target = watch_target
        self._on_tools_changed = on_tools_changed
        self._debounce_seconds = debounce_seconds
        self._retry_min_seconds = retry_min_seconds
        self._retry_max_seconds = retry_max_seconds
        self._tasks: dict[str, asyncio.Task[None]] = {}

    # ------------------------------------------------------------------ lifecycle

    async def sync(self, server_ids: Iterable[str]) -> None:
        """Start watchers for ``server_ids`` and stop any watcher no longer listed."""

        self._prune()
        desired = tuple(dict.fromkeys(server_ids))
        wanted = set(desired)
        for server_id in tuple(self._tasks):
            if server_id not in wanted:
                await self.stop(server_id)
        for server_id in desired:
            if server_id in self._tasks:
                continue
            self._tasks[server_id] = asyncio.create_task(
                self._run(server_id), name=f"mcp-watch-{server_id}"
            )

    def watched(self) -> tuple[str, ...]:
        """Server ids with a currently scheduled watcher (diagnostics/tests)."""

        self._prune()
        return tuple(sorted(self._tasks))

    async def stop(self, server_id: str) -> None:
        task = self._tasks.pop(server_id, None)
        if task is None:
            return
        task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await task

    async def aclose(self) -> None:
        tasks = tuple(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError, Exception):
                await task

    # ------------------------------------------------------------------ internals

    def _prune(self) -> None:
        for server_id, task in tuple(self._tasks.items()):
            if task.done():
                self._tasks.pop(server_id, None)

    async def _run(self, server_id: str) -> None:
        delay = self._retry_min_seconds
        while True:
            target = await self._watch_target(server_id)
            if target is None:
                return
            try:
                await self._watch_once(target)
                delay = self._retry_min_seconds
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - a watcher failure must never break the app
                _LOGGER.debug("mcp notification watcher failed for %s", server_id)
            await asyncio.sleep(delay)
            delay = min(delay * 2, self._retry_max_seconds)

    async def _watch_once(self, target: McpWatchTarget) -> None:
        changed = asyncio.Event()

        async def _handler(message: Any) -> None:
            if isinstance(message, ToolListChangedNotification):
                changed.set()

        handler: MessageHandlerFnT = _handler
        async with open_mcp_client(
            target.endpoint,
            target.auth.bearer_token,
            headers=target.auth.headers,
            timeout=target.timeout_seconds,
            mode=target.mode,
            allow_private_network=target.allow_private_network,
            message_handler=handler,
        ) as client:
            # Ask for the directory once: it proves the session is usable and lets
            # servers (and test fixtures) associate the notification stream with this
            # client. It is not a poll loop.
            await client.list_tools()
            if target.mode != "legacy" and client.protocol_version in MODERN_PROTOCOL_VERSIONS:
                try:
                    async with client.listen(tools_list_changed=True) as subscription:
                        async for event in subscription:
                            if isinstance(event, ToolsListChanged):
                                await self._notify(target.server_id)
                    return
                except ListenNotSupportedError:
                    # The server negotiated a modern version without subscription
                    # support; fall back to whatever arrives on the message handler.
                    pass
            while True:
                await changed.wait()
                changed.clear()
                await self._notify(target.server_id)

    async def _notify(self, server_id: str) -> None:
        await asyncio.sleep(self._debounce_seconds)
        try:
            await self._on_tools_changed(server_id)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - discovery failures are handled by registration
            _LOGGER.debug("mcp tools/list_changed refresh failed for %s", server_id)
