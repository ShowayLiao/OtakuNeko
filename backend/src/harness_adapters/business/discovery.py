"""Live MCP capability discovery and the shared, bounded catalog cache.

This module is the single discovery implementation behind both the UI catalog
and the Agent's Media MCP surface. It only ever reports what the MCP server
actually advertises via ``initialize`` (server identity), ``tools/list``
(paginated) and the optional ``resources/list`` + ``resources/read`` page
extension manifest. A failed or stale discovery never reuses older tools as if
they were currently callable: the snapshot degrades to ``tools=None`` and
``tool_count=None`` and only keeps diagnostic metadata.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, Protocol

from mcp import Client
from mcp.types import ReadResourceResult, Tool

from .manifest import (
    PAGE_MANIFEST_URI,
    PageManifest,
    PageManifestError,
    parse_page_manifest,
    parse_resource_list,
    valid_icon_src,
)
from .transport import MCPTransportError, open_mcp_client, valid_mcp_endpoint

McpOrigin = Literal["builtin", "third_party"]
McpStatus = Literal["connected", "connecting", "disconnected", "error"]

# A registry-supplied credential for one server URL; ``None`` means "no auth header".
TokenFactory = Callable[[str], str | None]

DISCOVERY_TIMEOUT_SECONDS = 5.0
CATALOG_TTL_SECONDS = 30.0
FAILURE_BACKOFF_SECONDS = 5.0
RESOURCE_TTL_SECONDS = 30.0
TOOL_PAGE_LIMIT = 20
TOOL_LIMIT = 200
RESOURCE_PAGE_LIMIT = 3
_MAX_NAME_LENGTH = 120
_MAX_DESCRIPTION_LENGTH = 400


class _DiscoveryError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class McpServerDescriptor:
    """Trusted registry entry: identity, connection and origin only."""

    server_id: str
    url: str
    origin: McpOrigin = "builtin"
    display_name: str | None = None

    def __post_init__(self) -> None:
        if not self.server_id or len(self.server_id) > 64:
            raise ValueError("MCP server id must be 1..64 characters")
        if self.origin not in {"builtin", "third_party"}:
            raise ValueError("MCP server origin must be builtin or third_party")
        if not valid_mcp_endpoint(self.url):
            raise ValueError("MCP server URL must be a pinned HTTP(S) /mcp endpoint")


@dataclass(frozen=True, slots=True)
class McpToolSummary:
    """One tool as the MCP server advertised it; never a static capability list."""

    name: str
    title: str | None
    description: str | None
    read_only: bool


@dataclass(frozen=True, slots=True)
class McpServerSnapshot:
    server_id: str
    origin: McpOrigin
    status: McpStatus
    name: str | None
    description: str | None
    version: str | None
    icon: str | None
    tools: tuple[McpToolSummary, ...] | None
    tool_count: int | None
    sections: tuple[dict[str, object], ...] | None
    manifest_invalid: bool
    error_code: str | None
    last_success_at: str | None

    def as_payload(self) -> dict[str, object]:
        return {
            "server_id": self.server_id,
            "origin": self.origin,
            "status": self.status,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "icon": self.icon,
            "tools": (
                None
                if self.tools is None
                else [
                    {
                        "name": tool.name,
                        "title": tool.title,
                        "description": tool.description,
                        "read_only": tool.read_only,
                    }
                    for tool in self.tools
                ]
            ),
            "tool_count": self.tool_count,
            "sections": None if self.sections is None else list(self.sections),
            "manifest_invalid": self.manifest_invalid,
            "error_code": self.error_code,
            "last_success_at": self.last_success_at,
        }


class ServerDiscovery(Protocol):
    def __call__(
        self,
        descriptor: McpServerDescriptor,
        *,
        token_factory: TokenFactory,
    ) -> Awaitable[McpServerSnapshot]: ...


class ResourceReader(Protocol):
    def __call__(
        self,
        descriptor: McpServerDescriptor,
        uri: str,
        token: str | None,
    ) -> Awaitable[dict[str, object]]: ...


def _display_name(name: str | None, fallback: str | None) -> str | None:
    candidate = (name or "").strip() or fallback
    if not candidate:
        return None
    return candidate[:_MAX_NAME_LENGTH]


def _description(description: str | None) -> str | None:
    if not description:
        return None
    cleaned = description.strip()
    return cleaned[:_MAX_DESCRIPTION_LENGTH] or None


def _icon(src: str | None) -> str | None:
    if src is None or not valid_icon_src(src):
        return None
    return src


def _tool_summary(tool: Tool) -> McpToolSummary:
    annotations = tool.annotations
    return McpToolSummary(
        name=tool.name,
        title=tool.title,
        description=_description(tool.description),
        read_only=bool(annotations is not None and annotations.read_only_hint),
    )


async def _list_all_tools(client: Client) -> tuple[McpToolSummary, ...]:
    summary: list[McpToolSummary] = []
    seen: set[str] = set()
    cursor: str | None = None
    for _ in range(TOOL_PAGE_LIMIT):
        page = await client.list_tools(cursor=cursor)
        for tool in page.tools:
            if tool.name in seen:
                raise _DiscoveryError("server_directory_invalid")
            seen.add(tool.name)
            summary.append(_tool_summary(tool))
            if len(summary) > TOOL_LIMIT:
                raise _DiscoveryError("server_directory_too_large")
        cursor = page.next_cursor
        if cursor is None:
            return tuple(summary)
    raise _DiscoveryError("server_directory_too_large")


async def _manifest_uri(client: Client) -> str | None:
    cursor: str | None = None
    for _ in range(RESOURCE_PAGE_LIMIT):
        try:
            page = await client.list_resources(cursor=cursor)
        except Exception:
            # A server without the resources capability simply has no page extension.
            return None
        for resource in page.resources:
            if str(resource.uri) == PAGE_MANIFEST_URI:
                return PAGE_MANIFEST_URI
        cursor = page.next_cursor
        if cursor is None:
            return None
    return None


def _text_payload(result: ReadResourceResult) -> str:
    for item in result.contents:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            return text
    raise PageManifestError("manifest_invalid")


async def _read_manifest(client: Client) -> tuple[PageManifest | None, bool]:
    uri = await _manifest_uri(client)
    if uri is None:
        return None, False
    try:
        result = await client.read_resource(uri)
        return parse_page_manifest(_text_payload(result)), False
    except Exception:
        # An invalid manifest degrades to the generic page; tools stay usable.
        return None, True


async def _discover(
    descriptor: McpServerDescriptor,
    token: str | None,
) -> McpServerSnapshot:
    async with open_mcp_client(
        descriptor.url,
        token,
        timeout=DISCOVERY_TIMEOUT_SECONDS,
    ) as client:
        info = client.server_info
        tools = await _list_all_tools(client)
        manifest, manifest_invalid = await _read_manifest(client)
    sections = (
        None
        if manifest is None
        else tuple(
            section.model_dump(mode="json", exclude_none=True) for section in manifest.sections
        )
    )
    info_icon = None if info is None or not info.icons else info.icons[0].src
    manifest_icon = None if manifest is None else manifest.icon
    return McpServerSnapshot(
        server_id=descriptor.server_id,
        origin=descriptor.origin,
        status="connected",
        name=_display_name(
            None if info is None else (info.title or info.name),
            descriptor.display_name,
        ),
        description=_description(None if info is None else info.description),
        version=None if info is None else (info.version or None),
        icon=_icon(manifest_icon) or _icon(info_icon),
        tools=tools,
        tool_count=len(tools),
        sections=sections,
        manifest_invalid=manifest_invalid,
        error_code=None,
        last_success_at=_now_iso(),
    )


def _failed(descriptor: McpServerDescriptor, status: McpStatus, code: str) -> McpServerSnapshot:
    return McpServerSnapshot(
        server_id=descriptor.server_id,
        origin=descriptor.origin,
        status=status,
        name=_display_name(None, descriptor.display_name),
        description=None,
        version=None,
        icon=None,
        tools=None,
        tool_count=None,
        sections=None,
        manifest_invalid=False,
        error_code=code,
        last_success_at=None,
    )


def _status_for(code: str) -> McpStatus:
    if code in {"upstream_unavailable", "unknown_server"}:
        return "disconnected"
    return "error"


async def discover_server(
    descriptor: McpServerDescriptor,
    *,
    token_factory: TokenFactory,
) -> McpServerSnapshot:
    """Discover one MCP server, folding every failure into a truthful snapshot."""

    try:
        token = token_factory(descriptor.url)
        return await asyncio.wait_for(
            _discover(descriptor, token),
            timeout=DISCOVERY_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        return _failed(descriptor, "disconnected", "discovery_timeout")
    except MCPTransportError as exc:
        return _failed(descriptor, _status_for(exc.code), exc.code)
    except _DiscoveryError as exc:
        return _failed(descriptor, "error", exc.code)
    except Exception:
        return _failed(descriptor, "error", "discovery_failed")


async def read_resource_payload(
    descriptor: McpServerDescriptor,
    uri: str,
    token: str | None,
) -> dict[str, object]:
    """Read one manifest-declared resource and validate its page payload."""

    async with open_mcp_client(
        descriptor.url,
        token,
        timeout=DISCOVERY_TIMEOUT_SECONDS,
    ) as client:
        result = await client.read_resource(uri)
    parsed = parse_resource_list(_text_payload(result))
    payload = parsed.model_dump(mode="json")
    return dict(payload)


class CachedMcpCatalog:
    """Concurrent-safe, TTL-cached view over the registry's MCP servers."""

    def __init__(
        self,
        descriptors: Sequence[McpServerDescriptor],
        *,
        token_factory: TokenFactory,
        ttl_seconds: float = CATALOG_TTL_SECONDS,
        failure_backoff_seconds: float = FAILURE_BACKOFF_SECONDS,
        resource_ttl_seconds: float = RESOURCE_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        discover: ServerDiscovery = discover_server,
        read_resource: ResourceReader = read_resource_payload,
    ) -> None:
        self._descriptors = tuple(descriptors)
        self._by_id = {descriptor.server_id: descriptor for descriptor in self._descriptors}
        if len(self._by_id) != len(self._descriptors):
            raise ValueError("MCP server ids must be unique")
        self._token_factory = token_factory
        self._ttl = ttl_seconds
        self._failure_backoff = failure_backoff_seconds
        self._resource_ttl = resource_ttl_seconds
        self._clock = clock
        self._discover = discover
        self._read_resource = read_resource
        self._snapshots: dict[str, McpServerSnapshot] = {}
        self._fresh_until: dict[str, float] = {}
        self._locks = {descriptor.server_id: asyncio.Lock() for descriptor in self._descriptors}
        self._resource_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._resources: dict[tuple[str, str], dict[str, object]] = {}
        self._resource_fresh_until: dict[tuple[str, str], float] = {}

    @property
    def configured(self) -> bool:
        return bool(self._descriptors)

    @property
    def server_ids(self) -> tuple[str, ...]:
        return tuple(self._by_id)

    def descriptor(self, server_id: str) -> McpServerDescriptor:
        try:
            return self._by_id[server_id]
        except KeyError:
            raise MCPTransportError("unknown_server") from None

    async def snapshots(self) -> tuple[McpServerSnapshot, ...]:
        if not self._descriptors:
            return ()
        results = await asyncio.gather(
            *(self.snapshot(descriptor.server_id) for descriptor in self._descriptors)
        )
        return tuple(results)

    async def snapshot(self, server_id: str) -> McpServerSnapshot:
        descriptor = self.descriptor(server_id)
        cached = self._snapshots.get(server_id)
        if cached is not None and self._clock() < self._fresh_until.get(server_id, 0.0):
            return cached
        lock = self._locks[server_id]
        if lock.locked():
            return self._connecting(descriptor, cached)
        async with lock:
            current = self._snapshots.get(server_id)
            if current is not None and self._clock() < self._fresh_until.get(server_id, 0.0):
                return current
            return await self._refresh(descriptor)

    async def _refresh(self, descriptor: McpServerDescriptor) -> McpServerSnapshot:
        snapshot = await self._discover(descriptor, token_factory=self._token_factory)
        previous = self._snapshots.get(descriptor.server_id)
        if snapshot.status == "connected":
            self._fresh_until[descriptor.server_id] = self._clock() + self._ttl
        else:
            snapshot = self._merge_failure(snapshot, previous)
            self._fresh_until[descriptor.server_id] = self._clock() + self._failure_backoff
        self._snapshots[descriptor.server_id] = snapshot
        return snapshot

    @staticmethod
    def _merge_failure(
        snapshot: McpServerSnapshot,
        previous: McpServerSnapshot | None,
    ) -> McpServerSnapshot:
        if previous is None:
            return snapshot
        return replace(
            snapshot,
            name=snapshot.name or previous.name,
            last_success_at=previous.last_success_at,
        )

    @staticmethod
    def _connecting(
        descriptor: McpServerDescriptor,
        previous: McpServerSnapshot | None,
    ) -> McpServerSnapshot:
        return McpServerSnapshot(
            server_id=descriptor.server_id,
            origin=descriptor.origin,
            status="connecting",
            name=None if previous is None else previous.name,
            description=None,
            version=None,
            icon=None,
            tools=None,
            tool_count=None,
            sections=None,
            manifest_invalid=False,
            error_code=None,
            last_success_at=None if previous is None else previous.last_success_at,
        )

    def record_validated_tools(self, server_id: str, tools: Sequence[Tool]) -> None:
        """Keep the UI catalog in step with a tool listing the Agent just validated.

        The Agent still validates every call fail-closed; this only refreshes the
        shared cache from that same live listing instead of keeping a second,
        independently discovered tool directory.
        """

        descriptor = self._by_id.get(server_id)
        if descriptor is None:
            return
        summaries = tuple(_tool_summary(tool) for tool in tools)
        previous = self._snapshots.get(server_id)
        self._snapshots[server_id] = McpServerSnapshot(
            server_id=server_id,
            origin=descriptor.origin,
            status="connected",
            name=(
                (None if previous is None else previous.name)
                or _display_name(None, descriptor.display_name)
            ),
            description=None if previous is None else previous.description,
            version=None if previous is None else previous.version,
            icon=None if previous is None else previous.icon,
            tools=summaries,
            tool_count=len(summaries),
            sections=None if previous is None else previous.sections,
            manifest_invalid=False if previous is None else previous.manifest_invalid,
            error_code=None,
            last_success_at=_now_iso(),
        )
        self._fresh_until[server_id] = self._clock() + self._ttl

    async def read_declared_resource(self, server_id: str, uri: str) -> dict[str, object]:
        """Read one resource declared by the server's own manifest."""

        descriptor = self.descriptor(server_id)
        snapshot = await self.snapshot(server_id)
        if snapshot.status != "connected":
            raise MCPTransportError(snapshot.error_code or "upstream_unavailable")
        declared = {
            str(section.get("resource_uri"))
            for section in (snapshot.sections or ())
            if section.get("resource_uri") is not None
        }
        if uri not in declared:
            raise MCPTransportError("resource_not_declared")
        key = (server_id, uri)
        if key in self._resources and self._clock() < self._resource_fresh_until.get(key, 0.0):
            return self._resources[key]
        lock = self._resource_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if key in self._resources and self._clock() < self._resource_fresh_until.get(key, 0.0):
                return self._resources[key]
            try:
                token = self._token_factory(descriptor.url)
                payload = await asyncio.wait_for(
                    self._read_resource(descriptor, uri, token),
                    timeout=DISCOVERY_TIMEOUT_SECONDS,
                )
            except TimeoutError:
                raise MCPTransportError("upstream_unavailable") from None
            except MCPTransportError:
                raise
            except PageManifestError as exc:
                raise MCPTransportError(exc.code) from None
            except Exception:
                raise MCPTransportError("upstream_unavailable") from None
            self._resources[key] = payload
            self._resource_fresh_until[key] = self._clock() + self._resource_ttl
            return payload


__all__ = [
    "CATALOG_TTL_SECONDS",
    "DISCOVERY_TIMEOUT_SECONDS",
    "CachedMcpCatalog",
    "McpOrigin",
    "McpServerDescriptor",
    "McpServerSnapshot",
    "McpStatus",
    "McpToolSummary",
    "TokenFactory",
    "discover_server",
    "read_resource_payload",
]
