"""Bounded, side-effect-free discovery of the tools exposed by one remote MCP server.

Discovery only performs the MCP handshake and ``tools/list`` pagination. It never
issues ``tools/call`` or any other side-effecting request, so a probe or a registration
refresh can never mutate remote state.

Every failure is normalized to a :class:`DiscoveryError` carrying a stable ``code`` and
a redacted message/detail pair. Tokens and custom header values must never appear in
messages, details, or exception chains surfaced to the UI or logs.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from httpx2 import ConnectTimeout, TimeoutException
from mcp.shared.exceptions import MCPError

from otakuneko_backend.mcp.ids import (
    MCP_DESCRIPTION_MAX_LENGTH,
    MCP_TITLE_MAX_LENGTH,
    MCP_TOOL_NAME_MAX_LENGTH,
    canonical_tool_descriptor,
    descriptor_digest,
)

from .transport import (
    McpEndpointError,
    McpHttpObservation,
    McpHttpObservations,
    MCPTransportError,
    open_mcp_client,
)

MCP_DISCOVERY_TIMEOUT_SECONDS = 10.0
MCP_DISCOVERY_MAX_TOOLS = 200
# A page-size-1 server at the tool limit needs one request per tool; the ceiling
# exists only to stop a server whose cursor never terminates.
MCP_DISCOVERY_MAX_PAGES = 256
MAX_TOOL_NAME_LENGTH = MCP_TOOL_NAME_MAX_LENGTH
MAX_TOOL_DESCRIPTION_LENGTH = MCP_DESCRIPTION_MAX_LENGTH
MAX_TOOL_TITLE_LENGTH = MCP_TITLE_MAX_LENGTH
MAX_TOOL_SCHEMA_BYTES = 65_536
MAX_DESCRIPTOR_SET_BYTES = 512_000

type AuthType = Literal["none", "bearer", "headers", "oauth"]
type DiscoveryErrorCode = Literal[
    "network_error",
    "timeout",
    "authentication_required",
    "protocol_error",
    "schema_invalid",
    "too_many_tools",
    "response_too_large",
    "internal_error",
]

_AUTH_TYPES = frozenset({"none", "bearer", "headers", "oauth"})
_AUTHENTICATION_STATUSES = frozenset({401, 403})


@dataclass(frozen=True, slots=True)
class McpAuthMaterial:
    """The trusted backend-side credentials for one registered MCP server.

    ``bearer_token`` is excluded from ``repr`` so accidental logging cannot leak it.
    ``headers`` is used only in the ``"headers"`` mode and is validated by the
    transport right before a connection is opened.
    """

    auth_type: AuthType
    bearer_token: str | None = field(default=None, repr=False)
    headers: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if self.auth_type not in _AUTH_TYPES:
            raise ValueError(f"unsupported MCP auth type: {self.auth_type!r}")
        if self.bearer_token is not None:
            if not isinstance(self.bearer_token, str) or not self.bearer_token:
                raise ValueError("bearer token must be a non-empty string")
            if self.auth_type not in {"bearer", "headers"}:
                raise ValueError("bearer token requires auth_type='bearer'")
        elif self.auth_type == "bearer":
            raise ValueError("auth_type='bearer' requires a bearer token")
        if not isinstance(self.headers, tuple) or any(
            not isinstance(entry, tuple) or len(entry) != 2 for entry in self.headers
        ):
            raise ValueError("headers must be a tuple of (name, value) pairs")
        if self.headers and self.auth_type not in {"headers", "bearer"}:
            raise ValueError("custom headers require auth_type='headers'")


@dataclass(frozen=True, slots=True)
class DiscoveredTool:
    """One tool from ``tools/list``, normalized into the descriptor contract."""

    name: str
    title: str | None
    description: str
    input_schema: Mapping[str, Any]
    read_only_hint: bool | None
    descriptor: Mapping[str, Any]
    descriptor_hash: str


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    """The bounded tool catalog exposed by one MCP server."""

    server_name: str | None
    server_version: str | None
    protocol_version: str | None
    tools: tuple[DiscoveredTool, ...]


class DiscoveryError(RuntimeError):
    """A bounded, code-carrying discovery failure with a redacted message."""

    def __init__(
        self,
        code: DiscoveryErrorCode,
        message: str,
        *,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.detail: Mapping[str, Any] = dict(detail or {})
        super().__init__(message)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def _schema_bytes(schema: Mapping[str, Any]) -> int:
    try:
        return len(_canonical_json(schema).encode("utf-8"))
    except (TypeError, ValueError):
        raise DiscoveryError("schema_invalid", "MCP tool input schema is not valid JSON") from None


def _build_discovered_tool(tool: Any) -> DiscoveredTool:
    name = getattr(tool, "name", None)
    if not isinstance(name, str) or not name.strip():
        raise DiscoveryError("schema_invalid", "MCP tool name must be a non-empty string")
    if len(name) > MAX_TOOL_NAME_LENGTH:
        raise DiscoveryError(
            "schema_invalid",
            f"MCP tool name is longer than {MAX_TOOL_NAME_LENGTH} characters",
            detail={"max_name_length": MAX_TOOL_NAME_LENGTH},
        )
    schema = getattr(tool, "input_schema", None)
    if not isinstance(schema, Mapping):
        raise DiscoveryError(
            "schema_invalid", f"MCP tool {name!r} does not expose a JSON object input schema"
        )
    schema_type = schema.get("type")
    if schema_type is not None and schema_type != "object":
        raise DiscoveryError(
            "schema_invalid", f"MCP tool {name!r} input schema must be an object schema"
        )
    if _schema_bytes(schema) > MAX_TOOL_SCHEMA_BYTES:
        raise DiscoveryError(
            "schema_invalid",
            f"MCP tool {name!r} input schema exceeds the per-tool budget",
            detail={"max_schema_bytes": MAX_TOOL_SCHEMA_BYTES},
        )
    title = getattr(tool, "title", None)
    description = getattr(tool, "description", None)
    annotations = getattr(tool, "annotations", None)
    read_only_hint = getattr(annotations, "read_only_hint", None) if annotations else None
    try:
        descriptor = canonical_tool_descriptor(
            name=name,
            title=title if isinstance(title, str) else None,
            description=description if isinstance(description, str) else None,
            input_schema=schema,
            read_only_hint=read_only_hint if isinstance(read_only_hint, bool) else None,
        )
    except (TypeError, ValueError):
        raise DiscoveryError(
            "schema_invalid", f"MCP tool {name!r} descriptor is not valid JSON"
        ) from None
    try:
        descriptor_hash = descriptor_digest(descriptor)
    except (TypeError, ValueError):
        raise DiscoveryError(
            "schema_invalid", f"MCP tool {name!r} descriptor is not valid JSON"
        ) from None
    normalized_title = descriptor.get("title")
    normalized_description = descriptor.get("description")
    return DiscoveredTool(
        name=name,
        title=normalized_title if isinstance(normalized_title, str) else None,
        description=normalized_description if isinstance(normalized_description, str) else "",
        input_schema=descriptor["input_schema"],
        read_only_hint=(
            descriptor.get("read_only_hint")
            if isinstance(descriptor.get("read_only_hint"), bool)
            else None
        ),
        descriptor=descriptor,
        descriptor_hash=descriptor_hash,
    )


async def _list_all_tools(client: Any) -> tuple[DiscoveredTool, ...]:
    tools: list[DiscoveredTool] = []
    seen_names: set[str] = set()
    seen_cursors: set[str] = set()
    descriptor_set_bytes = 0
    cursor: str | None = None
    pages = 0
    while True:
        pages += 1
        if pages > MCP_DISCOVERY_MAX_PAGES:
            raise DiscoveryError("protocol_error", "MCP tool listing pagination did not terminate")
        result = await client.list_tools(cursor=cursor)
        for raw_tool in result.tools:
            tool = _build_discovered_tool(raw_tool)
            if tool.name in seen_names:
                continue
            seen_names.add(tool.name)
            tools.append(tool)
            if len(tools) > MCP_DISCOVERY_MAX_TOOLS:
                raise DiscoveryError(
                    "too_many_tools",
                    f"MCP server exposes more than {MCP_DISCOVERY_MAX_TOOLS} tools",
                    detail={"max_tools": MCP_DISCOVERY_MAX_TOOLS},
                )
            descriptor_set_bytes += len(_canonical_json(tool.descriptor).encode("utf-8"))
            if descriptor_set_bytes > MAX_DESCRIPTOR_SET_BYTES:
                raise DiscoveryError(
                    "response_too_large",
                    "MCP tool descriptors exceed the bounded response budget",
                    detail={"max_descriptor_set_bytes": MAX_DESCRIPTOR_SET_BYTES},
                )
        next_cursor = getattr(result, "next_cursor", None)
        if not isinstance(next_cursor, str) or not next_cursor:
            return tuple(tools)
        if next_cursor in seen_cursors:
            raise DiscoveryError("protocol_error", "MCP tool listing pagination repeated a cursor")
        seen_cursors.add(next_cursor)
        cursor = next_cursor


def _auth_observation(observations: McpHttpObservations) -> McpHttpObservation | None:
    for observation in reversed(observations.responses):
        if observation.status_code in _AUTHENTICATION_STATUSES:
            return observation
    return None


def _authentication_error(observation: McpHttpObservation) -> DiscoveryError:
    detail: dict[str, Any] = {"http_status": observation.status_code}
    if observation.www_authenticate:
        detail["www_authenticate"] = observation.www_authenticate
    return DiscoveryError(
        "authentication_required", "MCP server rejected the provided credentials", detail=detail
    )


def _protocol_error(exc: MCPError) -> DiscoveryError:
    code = getattr(exc, "code", None)
    if code in _AUTHENTICATION_STATUSES:
        return DiscoveryError(
            "authentication_required",
            "MCP server rejected the provided credentials",
            detail={"http_status": code},
        )
    detail: dict[str, Any] = {"rpc_code": code} if isinstance(code, int) else {}
    return DiscoveryError(
        "protocol_error", "MCP server returned an invalid protocol response", detail=detail
    )


def _endpoint_error(exc: McpEndpointError) -> DiscoveryError:
    return DiscoveryError(
        "network_error",
        "MCP endpoint is not allowed by the outbound policy",
        detail={"endpoint_code": exc.code},
    )


def _exception_tree(root: BaseException) -> tuple[BaseException, ...]:
    """Return ``root`` and all wrapped causes/exceptions in a bounded walk."""

    pending: list[BaseException] = [root]
    seen: set[int] = set()
    found: list[BaseException] = []
    while pending:
        current = pending.pop()
        identity = id(current)
        if identity in seen:
            continue
        seen.add(identity)
        found.append(current)
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)
        for nested in (
            current.__cause__,
            current.__context__,
            getattr(current, "cause", None),
        ):
            if isinstance(nested, BaseException):
                pending.append(nested)
    return tuple(found)


def _timeout_kind(root: BaseException) -> Literal["connect", "timeout"] | None:
    """Classify timeout failures by protocol phase from the exception tree."""

    has_timeout = False
    for current in _exception_tree(root):
        if isinstance(current, ConnectTimeout):
            return "connect"
        if isinstance(current, (TimeoutError, TimeoutException)):
            has_timeout = True
    return "timeout" if has_timeout else None


def _timed_out_before_connection(observations: McpHttpObservations) -> bool:
    """Prove the deadline expired while opening the connection, not after it."""

    return (
        observations.connect_attempted
        and not observations.connection_established
        and not observations.responses
    )


def _transport_error(exc: MCPTransportError, observations: McpHttpObservations) -> DiscoveryError:
    observation = _auth_observation(observations)
    if observation is not None:
        return _authentication_error(observation)
    cause = exc.cause
    if isinstance(cause, MCPError):
        return _protocol_error(cause)
    if cause is not None:
        timeout_kind = _timeout_kind(cause)
        if timeout_kind == "connect":
            return DiscoveryError(
                "network_error",
                "MCP server connection timed out",
                detail={"transport_code": exc.code},
            )
        if timeout_kind == "timeout":
            return DiscoveryError("timeout", "MCP server handshake timed out")
    return DiscoveryError(
        "network_error",
        "MCP server could not be reached",
        detail={"transport_code": exc.code},
    )


async def discover_server_tools(
    endpoint: str,
    auth: McpAuthMaterial,
    *,
    timeout_seconds: float = MCP_DISCOVERY_TIMEOUT_SECONDS,
    allow_private_network: bool = False,
) -> DiscoveryResult:
    """Discover every tool exposed by ``endpoint`` without invoking any of them.

    The bounded session is opened for the handshake plus ``tools/list`` only and is
    closed before this function returns. Tool names must be unique; pagination stops at
    the empty cursor, a repeated cursor, or the page ceiling.
    """

    if not isinstance(auth, McpAuthMaterial):
        raise DiscoveryError("internal_error", "MCP auth material is invalid")
    if auth.auth_type == "oauth":
        raise DiscoveryError("authentication_required", "OAuth MCP servers are not supported yet")
    if auth.auth_type == "bearer" and not auth.bearer_token:
        raise DiscoveryError("authentication_required", "MCP bearer credentials are unavailable")
    bearer_token = auth.bearer_token
    headers = auth.headers
    observations = McpHttpObservations()
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    try:
        async with asyncio.timeout(timeout_seconds):
            async with open_mcp_client(
                endpoint,
                bearer_token,
                headers=headers,
                timeout=timeout_seconds,
                mode="auto",
                allow_private_network=allow_private_network,
                observations=observations,
            ) as client:
                tools = await _list_all_tools(client)
                server_info = client.server_info
                server_name = getattr(server_info, "name", None) if server_info else None
                server_version = getattr(server_info, "version", None) if server_info else None
                protocol_version = client.protocol_version
    except DiscoveryError:
        raise
    except TimeoutError:
        if _timed_out_before_connection(observations):
            raise DiscoveryError(
                "network_error",
                "MCP server connection timed out",
                detail={"transport_code": "connect_timeout"},
            ) from None
        raise DiscoveryError(
            "timeout",
            f"MCP discovery timed out after {timeout_seconds:g} seconds",
            detail={"timeout_seconds": timeout_seconds},
        ) from None
    except McpEndpointError as exc:
        raise _endpoint_error(exc) from None
    except MCPTransportError as exc:
        raise _transport_error(exc, observations) from None
    except MCPError as exc:
        raise _protocol_error(exc) from None
    except BaseExceptionGroup as group:
        # The MCP SDK unwinds anyio task groups; on cancellation the group may wrap the
        # cancellation instead of surfacing as TimeoutError from asyncio.timeout.
        timeout_kind = _timeout_kind(group)
        if timeout_kind == "connect" or (
            timeout_kind is None and _timed_out_before_connection(observations)
        ):
            raise DiscoveryError(
                "network_error",
                "MCP server connection timed out",
                detail={"transport_code": "connect_timeout"},
            ) from None
        if timeout_kind == "timeout" or (timeout_kind is None and time.monotonic() >= deadline):
            raise DiscoveryError(
                "timeout",
                f"MCP discovery timed out after {timeout_seconds:g} seconds",
                detail={"timeout_seconds": timeout_seconds},
            ) from None
        raise DiscoveryError(
            "network_error",
            "MCP server connection failed",
            detail={"exception": type(group).__name__},
        ) from None
    except Exception as exc:
        raise DiscoveryError(
            "internal_error",
            "MCP discovery failed unexpectedly",
            detail={"exception": type(exc).__name__},
        ) from None
    return DiscoveryResult(
        server_name=server_name,
        server_version=server_version,
        protocol_version=protocol_version,
        tools=tools,
    )


__all__ = [
    "MAX_DESCRIPTOR_SET_BYTES",
    "MAX_TOOL_DESCRIPTION_LENGTH",
    "MAX_TOOL_NAME_LENGTH",
    "MAX_TOOL_SCHEMA_BYTES",
    "MAX_TOOL_TITLE_LENGTH",
    "MCP_DISCOVERY_MAX_PAGES",
    "MCP_DISCOVERY_MAX_TOOLS",
    "MCP_DISCOVERY_TIMEOUT_SECONDS",
    "DiscoveredTool",
    "DiscoveryError",
    "DiscoveryResult",
    "McpAuthMaterial",
    "discover_server_tools",
]
