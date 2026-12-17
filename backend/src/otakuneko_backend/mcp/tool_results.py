"""Shared MCP tool result serialization for independent first-party catalogs."""

from __future__ import annotations

import json
from typing import Any

from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel, ConfigDict

from otakuneko_services.read_errors import ERROR_MESSAGES, safe_error_code


class MCPErrorEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str


class MCPToolEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    data: dict[str, Any] | None = None
    error: MCPErrorEnvelope | None = None


def make_tool_result(envelope: MCPToolEnvelope, *, is_error: bool) -> CallToolResult:
    payload = envelope.model_dump(mode="json")
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content=payload,
        is_error=is_error,
    )


def error_tool_result(code: str) -> CallToolResult:
    safe_code = safe_error_code(code)
    envelope = MCPToolEnvelope(
        ok=False,
        error=MCPErrorEnvelope(code=safe_code, message=ERROR_MESSAGES[safe_code]),
    )
    return make_tool_result(envelope, is_error=True)
