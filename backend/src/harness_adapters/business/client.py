"""Pinned MCP directory and safe SDK client for the business service."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from httpx2 import Timeout
from mcp.types import CallToolResult, TextContent, Tool

from harness_adapters.personal_definitions import PERSONAL_DIRECTORY_ONLY_SCHEMAS
from harness_core.contracts.tools import CapabilityDefinition

from .definitions import WIRE_INPUT_SCHEMAS_BY_CAPABILITY
from .transport import (
    DEFAULT_MCP_TIMEOUT_SECONDS,
    MCPTransportError,
    open_mcp_client,
    valid_mcp_endpoint,
)

MAX_BUSINESS_MCP_RESULT_BYTES = 262_144


class MCPClientError(MCPTransportError):
    """A bounded MCP directory/client failure with a stable error code."""


def _valid_endpoint(url: str) -> bool:
    return valid_mcp_endpoint(url)


@dataclass(frozen=True, slots=True)
class BusinessMCPServer:
    server_id: str
    url: str
    capabilities: tuple[CapabilityDefinition, ...]
    wire_tool_names: Mapping[str, str] = field(default_factory=dict)
    wire_input_schemas: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    unwrap_result_data: bool = False

    def __post_init__(self) -> None:
        if not self.server_id or not _valid_endpoint(self.url):
            raise ValueError("invalid configured Business MCP server")
        names = [definition.capability_id for definition in self.capabilities]
        if len(names) != len(set(names)):
            raise ValueError("Business MCP capability IDs must be unique")


class BusinessMCPDirectory:
    """Only explicitly configured server IDs and capability schemas are usable."""

    def __init__(self, servers: tuple[BusinessMCPServer, ...]) -> None:
        self._servers = {server.server_id: server for server in servers}
        if len(self._servers) != len(servers):
            raise ValueError("Business MCP server IDs must be unique")

    def get(self, server_id: str) -> BusinessMCPServer:
        try:
            return self._servers[server_id]
        except KeyError as exc:
            raise MCPClientError("unknown_server") from exc

    @property
    def servers(self) -> tuple[BusinessMCPServer, ...]:
        """Configured servers in insertion order, for declarative bundle assembly."""

        return tuple(self._servers.values())


def _schema_projection(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _schema_projection(item)
            for key, item in sorted(value.items())
            if key not in {"description", "title"}
        }
    if isinstance(value, list | tuple):
        return [_schema_projection(item) for item in value]
    return value


def _json_arguments(value: Any) -> Any:
    """Thaw the Runtime's immutable JSON containers for MCP SDK serialization."""

    if isinstance(value, Mapping):
        return {key: _json_arguments(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_arguments(item) for item in value]
    return value


def _check_tool_directory(server: BusinessMCPServer, tools: tuple[Tool, ...]) -> None:
    advertised = {tool.name: tool for tool in tools}
    if len(advertised) != len(tools):
        raise MCPClientError("server_directory_invalid")
    # Personal advertises two native memory reads. Pin their schemas without
    # adding them to the capabilities callable through this adapter.
    expected: dict[str, Mapping[str, Any]] = {}
    if server.server_id == "otakuneko-personal":
        expected.update(PERSONAL_DIRECTORY_ONLY_SCHEMAS)
    for definition in server.capabilities:
        name = _tool_name(server, definition.capability_id)
        if name in expected:
            raise MCPClientError("server_directory_invalid")
        expected_schema = server.wire_input_schemas.get(
            definition.capability_id
        ) or WIRE_INPUT_SCHEMAS_BY_CAPABILITY.get(definition.capability_id)
        if expected_schema is None:
            raise MCPClientError("server_schema_changed")
        expected[name] = expected_schema
    if advertised.keys() != expected.keys():
        raise MCPClientError("server_directory_changed")
    for name, tool in advertised.items():
        schema = getattr(tool, "input_schema", getattr(tool, "inputSchema", None))
        if _schema_projection(schema) != _schema_projection(expected[name]):
            raise MCPClientError("server_schema_changed")


def _tool_name(server: BusinessMCPServer, capability_id: str) -> str:
    return server.wire_tool_names.get(capability_id, capability_id.removeprefix("otakuneko."))


def _boundary_error(error: BaseException) -> MCPClientError | None:
    if isinstance(error, MCPClientError):
        return error
    if isinstance(error, BaseExceptionGroup):
        for nested in error.exceptions:
            if (found := _boundary_error(nested)) is not None:
                return found
    return None


async def call_business_tool(
    server: BusinessMCPServer,
    *,
    tool_name: str,
    arguments: Mapping[str, Any],
    bearer_token: str,
    on_directory_validated: Callable[[tuple[Tool, ...]], None] | None = None,
) -> CallToolResult:
    if not _valid_endpoint(server.url):
        raise MCPClientError("unknown_server")
    if not bearer_token or len(bearer_token) > 8192:
        raise MCPClientError("authentication_required")
    definition = next(
        (
            item
            for item in server.capabilities
            if _tool_name(server, item.capability_id) == tool_name
        ),
        None,
    )
    if definition is None:
        raise MCPClientError("unknown_tool")
    timeout: float | Timeout = DEFAULT_MCP_TIMEOUT_SECONDS
    if definition.timeout_seconds > DEFAULT_MCP_TIMEOUT_SECONDS:
        timeout = Timeout(DEFAULT_MCP_TIMEOUT_SECONDS, read=definition.timeout_seconds)
    try:
        async with open_mcp_client(server.url, bearer_token, timeout=timeout) as client:
            directory = await client.list_tools()
            tools = tuple(directory.tools)
            _check_tool_directory(server, tools)
            if on_directory_validated is not None:
                on_directory_validated(tools)
            return await client.call_tool(tool_name, _json_arguments(arguments))
    except MCPTransportError as exc:
        raise MCPClientError(exc.code) from None
    except Exception as exc:
        if (boundary_error := _boundary_error(exc)) is not None:
            raise boundary_error from None
        raise MCPClientError("upstream_unavailable") from None


def decode_tool_envelope(result: CallToolResult) -> dict[str, Any]:
    structured = getattr(result, "structured_content", getattr(result, "structuredContent", None))
    if not isinstance(structured, dict):
        raise MCPClientError("invalid_response")
    if (
        len(json.dumps(structured, separators=(",", ":")).encode("utf-8"))
        > MAX_BUSINESS_MCP_RESULT_BYTES
    ):
        raise MCPClientError("result_too_large")
    text_items = [item.text for item in result.content if isinstance(item, TextContent)]
    if len(text_items) != 1:
        raise MCPClientError("invalid_response")
    try:
        text_payload = json.loads(text_items[0])
    except (TypeError, ValueError):
        raise MCPClientError("invalid_response") from None
    if text_payload != structured:
        raise MCPClientError("invalid_response")
    ok = structured.get("ok")
    data = structured.get("data")
    error = structured.get("error")
    if not isinstance(ok, bool) or (data is not None and not isinstance(data, dict)):
        raise MCPClientError("invalid_response")
    is_error = getattr(result, "is_error", getattr(result, "isError", False))
    if ok:
        if is_error or data is None or error is not None:
            raise MCPClientError("invalid_response")
    elif not is_error or data is not None or not isinstance(error, dict):
        raise MCPClientError("invalid_response")
    return structured


__all__ = [
    "BusinessMCPDirectory",
    "BusinessMCPServer",
    "MCPClientError",
    "call_business_tool",
    "decode_tool_envelope",
]
