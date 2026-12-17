"""W7 ToolExecutionPort adapter for read-only ToolResult retrieval by reference."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any, Protocol

from harness_application.sessions.service import ArtifactUnavailable
from harness_core.contracts.artifacts import (
    MAX_ARTIFACT_READ_CHARS,
    TOOL_RESULT_READ_CAPABILITY_ID,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)

_MAX_INVOCATION_ID_CHARS = 256


class ToolResultReadService(Protocol):
    async def read_tool_result(
        self,
        context: ExecutionContext,
        *,
        invocation_id: str,
        offset: int,
        limit: int,
    ) -> Mapping[str, object] | None: ...


def tool_result_read_definition() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id=TOOL_RESULT_READ_CAPABILITY_ID,
        capability_version="1.0.0",
        action_id="read",
        description=(
            "Read a bounded slice of an earlier ToolResult in the current authorized "
            "Session by invocation reference. Never re-executes the tool or mutates state."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "invocation_id": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": _MAX_INVOCATION_ID_CHARS,
                },
                "offset": {"type": "integer", "minimum": 0},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_ARTIFACT_READ_CHARS,
                },
            },
            "required": ["invocation_id", "offset", "limit"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {
                "invocation_id": {"type": "string"},
                "capability_id": {"type": "string"},
                "action_id": {"type": "string"},
                "status": {"type": "string"},
                "source": {"type": "string", "enum": ["artifact", "journal"]},
                "artifact_ref": {"type": "string"},
                "total_chars": {"type": "integer", "minimum": 0},
                "total_bytes": {"type": "integer", "minimum": 0},
                "offset": {"type": "integer", "minimum": 0},
                "next_offset": {"type": "integer", "minimum": 0},
                "text": {"type": "string", "maxLength": MAX_ARTIFACT_READ_CHARS},
                "content_digest": {"type": "string"},
            },
            "required": [
                "invocation_id",
                "capability_id",
                "action_id",
                "status",
                "source",
                "total_chars",
                "total_bytes",
                "offset",
                "text",
                "content_digest",
            ],
            "additionalProperties": False,
        },
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=("session:read",),
        timeout_seconds=5.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
        output_bounds=16_384,
    )


class ToolResultReadAdapter:
    """Read-only W7 adapter; artifact contents stay untrusted data for the model."""

    def __init__(self, sessions: ToolResultReadService) -> None:
        self._sessions = sessions

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        started = time.perf_counter()
        if (
            invocation.capability_id != TOOL_RESULT_READ_CAPABILITY_ID
            or invocation.capability_version != "1.0.0"
            or invocation.action_id != "read"
        ):
            return _failed(invocation, "unsupported", ToolErrorCategory.VALIDATION)
        arguments = invocation.arguments
        invocation_id = arguments.get("invocation_id")
        offset = arguments.get("offset")
        limit = arguments.get("limit")
        if (
            set(arguments) != {"invocation_id", "offset", "limit"}
            or not isinstance(invocation_id, str)
            or not invocation_id.strip()
            or len(invocation_id) > _MAX_INVOCATION_ID_CHARS
            or isinstance(offset, bool)
            or not isinstance(offset, int)
            or offset < 0
            or isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_ARTIFACT_READ_CHARS
        ):
            return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
        try:
            result = await self._sessions.read_tool_result(
                context,
                invocation_id=invocation_id,
                offset=offset,
                limit=limit,
            )
        except ArtifactUnavailable:
            return _failed(
                invocation,
                "artifact_unavailable",
                ToolErrorCategory.NOT_FOUND,
            )
        except PermissionError:
            return _failed(invocation, "permission_denied", ToolErrorCategory.AUTHORIZATION)
        except ValueError:
            return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
        except Exception:
            return _failed(invocation, "internal_error", ToolErrorCategory.INTERNAL)
        if result is None:
            return _failed(invocation, "tool_result_not_found", ToolErrorCategory.NOT_FOUND)
        output: dict[str, Any] = {
            "invocation_id": result["invocation_id"],
            "capability_id": result["capability_id"],
            "action_id": result["action_id"],
            "status": result["status"],
            "source": result["source"],
            "total_chars": result["total_chars"],
            "total_bytes": result["total_bytes"],
            "offset": result["offset"],
            "text": result["text"],
            "content_digest": result["content_digest"],
        }
        if result.get("artifact_ref") is not None:
            output["artifact_ref"] = result["artifact_ref"]
        if result.get("next_offset") is not None:
            output["next_offset"] = result["next_offset"]
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=output,
            output_projection_version="observation-projection-v2",
            latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
        )


def _failed(
    invocation: ToolInvocation,
    code: str,
    category: ToolErrorCategory,
) -> ToolResult:
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.FAILED,
        attempt=invocation.attempt,
        error_category=category,
        error_code=code,
        output_projection_version="observation-projection-v2",
    )


__all__ = [
    "TOOL_RESULT_READ_CAPABILITY_ID",
    "ToolResultReadAdapter",
    "tool_result_read_definition",
]
