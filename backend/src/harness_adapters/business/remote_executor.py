"""Execution adapter for one resolved remote MCP tool call (contract §8.3).

The catalog resolves a trusted :class:`ResolvedMcpCall` first; this adapter then opens a
short-lived MCP session, issues exactly one ``tools/call``, and maps every outcome into
the Core ``ToolResult`` contract:

- success -> ``SUCCEEDED`` with a bounded ``{"content", "structured_content"}`` output,
- remote tool failure (``is_error``) -> ``FAILED`` / ``upstream_tool_error``,
- an unavailable registration -> ``FAILED`` / resolver code,
- connect or handshake failure -> ``FAILED`` / ``upstream_unavailable``,
- a timeout or transport error **after** the call was sent -> ``UNKNOWN_OUTCOME``.

Unknown outcomes are never reported as retryable, and error messages never carry
endpoint userinfo, tokens, or custom header values.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from mcp.shared.exceptions import MCPError

from harness_core.contracts.codec import (
    MAX_TOOL_OUTPUT_BYTES,
    canonical_json_bytes,
    to_jsonable,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    OUTPUT_PROJECTION_VERSION_V2,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)

from .remote_discovery import McpAuthMaterial
from .transport import (
    McpEndpointError,
    MCPTransportError,
    open_mcp_client,
)

type McpInvocationUnavailableCode = Literal[
    "tool_definition_changed",
    "tool_removed",
    "tool_server_disabled",
    "tool_server_deleted",
    "tool_auth_required",
    "tool_registration_unknown",
]

_UNKNOWN_OUTCOME_CODE = "mcp_call_outcome_unknown"
_UPSTREAM_UNAVAILABLE_CODE = "upstream_unavailable"
_UPSTREAM_TOOL_ERROR_CODE = "upstream_tool_error"
_INTERNAL_ERROR_CODE = "internal_error"


class McpInvocationUnavailable(RuntimeError):
    """The resolved invocation can no longer be dispatched to its MCP server."""

    def __init__(
        self,
        code: McpInvocationUnavailableCode,
        message: str | None = None,
    ) -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)


@dataclass(frozen=True, slots=True)
class ResolvedMcpCall:
    """The trusted, pre-validated target of one MCP tool invocation."""

    server_id: str
    tool_name: str
    endpoint: str
    auth: McpAuthMaterial
    timeout_seconds: float
    expected_descriptor_hash: str


class McpCallResolver(Protocol):
    """Resolves an invocation into the exact remote call it authorized."""

    async def resolve_mcp_call(
        self, invocation: ToolInvocation, context: ExecutionContext
    ) -> ResolvedMcpCall: ...


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _failed(
    invocation: ToolInvocation,
    code: str,
    category: ToolErrorCategory,
    started: float,
) -> ToolResult:
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.FAILED,
        attempt=invocation.attempt,
        error_category=category,
        error_code=code,
        retryable=False,
        latency_ms=_elapsed_ms(started),
    )


def _unknown_outcome(invocation: ToolInvocation, started: float) -> ToolResult:
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.UNKNOWN_OUTCOME,
        attempt=invocation.attempt,
        error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
        error_code=_UNKNOWN_OUTCOME_CODE,
        retryable=False,
        latency_ms=_elapsed_ms(started),
    )


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json", by_alias=True, exclude_none=True)
    return to_jsonable(value)


def _tool_output(result: Any) -> dict[str, Any]:
    content = [_jsonable(block) for block in (getattr(result, "content", None) or ())]
    structured = getattr(result, "structured_content", None)
    return {"content": content, "structured_content": _jsonable(structured)}


class RemoteMcpToolExecutor:
    """Single-call execution port over the dynamic MCP server registry."""

    def __init__(self, resolver: McpCallResolver) -> None:
        self._resolver = resolver

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        started = time.perf_counter()
        try:
            call = await self._resolver.resolve_mcp_call(invocation, context)
        except McpInvocationUnavailable as exc:
            # The availability policy normally blocks this before dispatch; arriving here
            # means the catalog changed underneath the run, so the call is not attempted.
            return _failed(invocation, exc.code, ToolErrorCategory.NOT_FOUND, started)
        except asyncio.CancelledError:
            raise
        except Exception:
            return _failed(invocation, _INTERNAL_ERROR_CODE, ToolErrorCategory.INTERNAL, started)

        bearer_token = call.auth.bearer_token
        headers = call.auth.headers
        sent = False
        try:
            async with asyncio.timeout(call.timeout_seconds):
                async with open_mcp_client(
                    call.endpoint,
                    bearer_token,
                    headers=headers,
                    timeout=call.timeout_seconds,
                    mode="auto",
                ) as client:
                    sent = True
                    result = await client.call_tool(
                        call.tool_name, _jsonable(dict(invocation.arguments))
                    )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            if sent:
                return _unknown_outcome(invocation, started)
            return _failed(
                invocation, _UPSTREAM_UNAVAILABLE_CODE, ToolErrorCategory.PROVIDER_ERROR, started
            )
        except McpEndpointError:
            return _failed(
                invocation, _UPSTREAM_UNAVAILABLE_CODE, ToolErrorCategory.PROVIDER_ERROR, started
            )
        except MCPTransportError:
            if sent:
                return _unknown_outcome(invocation, started)
            return _failed(
                invocation, _UPSTREAM_UNAVAILABLE_CODE, ToolErrorCategory.PROVIDER_ERROR, started
            )
        except MCPError:
            if sent:
                return _failed(
                    invocation,
                    _UPSTREAM_TOOL_ERROR_CODE,
                    ToolErrorCategory.PROVIDER_ERROR,
                    started,
                )
            return _failed(
                invocation, _UPSTREAM_UNAVAILABLE_CODE, ToolErrorCategory.PROVIDER_ERROR, started
            )
        except BaseExceptionGroup:
            if sent:
                return _unknown_outcome(invocation, started)
            return _failed(
                invocation, _UPSTREAM_UNAVAILABLE_CODE, ToolErrorCategory.PROVIDER_ERROR, started
            )
        except Exception:
            if sent:
                return _unknown_outcome(invocation, started)
            return _failed(
                invocation, _UPSTREAM_UNAVAILABLE_CODE, ToolErrorCategory.PROVIDER_ERROR, started
            )

        if getattr(result, "is_error", False):
            return _failed(
                invocation,
                _UPSTREAM_TOOL_ERROR_CODE,
                ToolErrorCategory.PROVIDER_ERROR,
                started,
            )

        try:
            output = _tool_output(result)
            payload = canonical_json_bytes(output)
        except Exception:
            return _failed(invocation, _INTERNAL_ERROR_CODE, ToolErrorCategory.INTERNAL, started)
        if len(payload) > MAX_TOOL_OUTPUT_BYTES:
            return _failed(invocation, "output_too_large", ToolErrorCategory.VALIDATION, started)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=output,
            output_projection_version=OUTPUT_PROJECTION_VERSION_V2,
            latency_ms=_elapsed_ms(started),
        )


__all__ = [
    "McpCallResolver",
    "McpInvocationUnavailable",
    "McpInvocationUnavailableCode",
    "RemoteMcpToolExecutor",
    "ResolvedMcpCall",
]
