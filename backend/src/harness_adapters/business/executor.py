"""Core-external ToolExecutionPort implementation over MCP Streamable HTTP."""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Protocol

from mcp.types import Tool

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)

from .client import (
    BusinessMCPDirectory,
    MCPClientError,
    call_business_tool,
    decode_tool_envelope,
)
from .identity_mapping import (
    MCPIdentityBinding,
    MCPIdentityMappingError,
    map_invocation_identity,
)


class MCPBearerTokenProvider(Protocol):
    async def token_for(self, identity: MCPIdentityBinding) -> str: ...


class ToolDirectoryRecorder(Protocol):
    """Shared-catalog hook fed with the tool listing the Agent just validated."""

    def record_validated_tools(self, server_id: str, tools: Sequence[Tool]) -> None: ...


class BusinessMCPExecutor:
    def __init__(
        self,
        *,
        directory: BusinessMCPDirectory,
        token_provider: MCPBearerTokenProvider,
        server_id: str,
        directory_recorder: ToolDirectoryRecorder | None = None,
    ) -> None:
        self._directory = directory
        self._token_provider = token_provider
        self._server_id = server_id
        self._recorder = directory_recorder

    def _record(self, tools: tuple[Tool, ...]) -> None:
        if self._recorder is not None:
            self._recorder.record_validated_tools(self._server_id, tools)

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        started = time.perf_counter()
        try:
            identity = map_invocation_identity(invocation, context)
            server = self._directory.get(self._server_id)
            definition = next(
                (
                    item
                    for item in server.capabilities
                    if item.capability_id == invocation.capability_id
                ),
                None,
            )
            if (
                definition is None
                or invocation.capability_version != definition.capability_version
                or invocation.action_id != definition.action_id
                or not set(definition.permission_requirements) <= identity.scopes
            ):
                return _failed(invocation, "permission_denied", ToolErrorCategory.AUTHORIZATION)
            token = await self._token_provider.token_for(identity)
            tool_name = server.wire_tool_names.get(
                invocation.capability_id,
                invocation.capability_id.removeprefix("otakuneko."),
            )
            response = await call_business_tool(
                server,
                tool_name=tool_name,
                arguments=invocation.arguments,
                bearer_token=token,
                on_directory_validated=self._record,
            )
            envelope = decode_tool_envelope(response)
            latency = max(0, int((time.perf_counter() - started) * 1000))
            if not envelope["ok"]:
                error = envelope["error"]
                return _failed(
                    invocation,
                    _safe_error_code(error.get("code")),
                    _error_category(error.get("code")),
                    latency_ms=latency,
                )
            output = envelope["data"] if server.unwrap_result_data else envelope
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.SUCCEEDED,
                attempt=invocation.attempt,
                output=output,
                output_projection_version="observation-projection-v2",
                latency_ms=latency,
            )
        except MCPIdentityMappingError:
            return _failed(invocation, "identity_mismatch", ToolErrorCategory.AUTHORIZATION)
        except MCPClientError as exc:
            category = (
                ToolErrorCategory.AUTHORIZATION
                if exc.code in {"authentication_required", "permission_denied"}
                else ToolErrorCategory.NOT_FOUND
                if exc.code == "not_found"
                else ToolErrorCategory.VALIDATION
                if exc.code in {"invalid_response", "result_too_large", "server_schema_changed"}
                else ToolErrorCategory.PROVIDER_ERROR
            )
            return _failed(invocation, exc.code, category)
        except Exception:
            return _failed(invocation, "internal_error", ToolErrorCategory.INTERNAL)


def _safe_error_code(value: object) -> str:
    allowed = {
        "authentication_required",
        "reauth_required",
        "approval_required",
        "permission_denied",
        "not_found",
        "invalid_arguments",
        "conflict",
        "unsupported",
        "upstream_unavailable",
        "result_too_large",
        "internal_error",
    }
    return value if isinstance(value, str) and value in allowed else "internal_error"


def _error_category(code: object) -> ToolErrorCategory:
    authorization_codes = {
        "authentication_required",
        "reauth_required",
        "approval_required",
        "permission_denied",
    }
    if code in authorization_codes:
        return ToolErrorCategory.AUTHORIZATION
    if code == "not_found":
        return ToolErrorCategory.NOT_FOUND
    if code in {"invalid_arguments", "conflict", "result_too_large"}:
        return ToolErrorCategory.VALIDATION
    if code == "upstream_unavailable":
        return ToolErrorCategory.PROVIDER_ERROR
    return ToolErrorCategory.INTERNAL


def _failed(
    invocation: ToolInvocation,
    code: str,
    category: ToolErrorCategory,
    *,
    latency_ms: int | None = None,
) -> ToolResult:
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.FAILED,
        attempt=invocation.attempt,
        error_category=category,
        error_code=code,
        latency_ms=latency_ms,
    )


__all__ = ["BusinessMCPExecutor", "MCPBearerTokenProvider", "ToolDirectoryRecorder"]
