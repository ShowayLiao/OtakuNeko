"""W7 ToolExecutionPort adapter for authorized Session Transcript search."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any, Protocol

from harness_core.contracts.artifacts import SESSION_EXPAND_CAPABILITY_ID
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

CONVERSATION_SEARCH_CAPABILITY_ID = "session.conversation.search"
_MAX_SEARCH_RESULTS = 10
_MAX_QUERY_CHARS = 500
_MAX_ENTRY_REF_CHARS = 256
_MAX_EXPAND_CHARS = 4_000


class ConversationSearchService(Protocol):
    async def search_transcript_context(
        self,
        context: ExecutionContext,
        *,
        query: str,
        limit: int,
    ) -> tuple[Mapping[str, str], ...]: ...

    async def expand_transcript_context(
        self,
        context: ExecutionContext,
        *,
        entry_ref: str,
        offset: int,
        limit: int,
    ) -> Mapping[str, object] | None: ...


def conversation_search_definition() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id=CONVERSATION_SEARCH_CAPABILITY_ID,
        capability_version="1.0.0",
        action_id="search",
        description=(
            "Search the current authorized Session's original conversation. "
            "Only query and bounded result count are accepted."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": _MAX_QUERY_CHARS},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_SEARCH_RESULTS},
            },
            "required": ["query", "limit"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {
                "results": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "entry_ref": {"type": "string"},
                            "role": {"type": "string", "enum": ["user", "assistant"]},
                            "snippet": {"type": "string", "maxLength": 600},
                        },
                        "required": ["entry_ref", "role", "snippet"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["results"],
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


class ConversationSearchAdapter:
    def __init__(self, sessions: ConversationSearchService) -> None:
        self._sessions = sessions

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        started = time.perf_counter()
        if (
            invocation.capability_id != CONVERSATION_SEARCH_CAPABILITY_ID
            or invocation.capability_version != "1.0.0"
            or invocation.action_id != "search"
        ):
            return _failed(invocation, "unsupported", ToolErrorCategory.VALIDATION)
        arguments = invocation.arguments
        query = arguments.get("query")
        limit = arguments.get("limit")
        if (
            set(arguments) != {"query", "limit"}
            or not isinstance(query, str)
            or not query.strip()
            or len(query) > _MAX_QUERY_CHARS
            or isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= _MAX_SEARCH_RESULTS
        ):
            return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
        try:
            results = await self._sessions.search_transcript_context(
                context,
                query=query,
                limit=limit,
            )
        except PermissionError:
            return _failed(invocation, "permission_denied", ToolErrorCategory.AUTHORIZATION)
        except ValueError:
            return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
        except Exception:
            return _failed(invocation, "internal_error", ToolErrorCategory.INTERNAL)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={
                "results": [
                    {
                        "entry_ref": item["entry_ref"],
                        "role": item["role"],
                        "snippet": item["snippet"],
                    }
                    for item in results
                ]
            },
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


def session_expand_definition() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id=SESSION_EXPAND_CAPABILITY_ID,
        capability_version="1.0.0",
        action_id="expand",
        description=(
            "Read a bounded raw slice of one authorized original Session entry by "
            "reference. Returns provenance metadata so the slice can be cited."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "entry_ref": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": _MAX_ENTRY_REF_CHARS,
                },
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_EXPAND_CHARS},
            },
            "required": ["entry_ref", "offset", "limit"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {
                "entry_ref": {"type": "string"},
                "role": {"type": "string", "enum": ["user", "assistant"]},
                "text": {"type": "string", "maxLength": _MAX_EXPAND_CHARS},
                "offset": {"type": "integer", "minimum": 0},
                "next_offset": {"type": "integer", "minimum": 0},
                "total_chars": {"type": "integer", "minimum": 0},
                "source_version": {"type": "string"},
                "content_digest": {"type": "string"},
            },
            "required": [
                "entry_ref",
                "role",
                "text",
                "offset",
                "total_chars",
                "source_version",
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


class SessionExpandAdapter:
    """Read-only W7 adapter for authorized raw Transcript entry slices."""

    def __init__(self, sessions: ConversationSearchService) -> None:
        self._sessions = sessions

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        started = time.perf_counter()
        if (
            invocation.capability_id != SESSION_EXPAND_CAPABILITY_ID
            or invocation.capability_version != "1.0.0"
            or invocation.action_id != "expand"
        ):
            return _failed(invocation, "unsupported", ToolErrorCategory.VALIDATION)
        arguments = invocation.arguments
        entry_ref = arguments.get("entry_ref")
        offset = arguments.get("offset")
        limit = arguments.get("limit")
        if (
            set(arguments) != {"entry_ref", "offset", "limit"}
            or not isinstance(entry_ref, str)
            or not entry_ref.strip()
            or len(entry_ref) > _MAX_ENTRY_REF_CHARS
            or isinstance(offset, bool)
            or not isinstance(offset, int)
            or offset < 0
            or isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= _MAX_EXPAND_CHARS
        ):
            return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
        try:
            expansion = await self._sessions.expand_transcript_context(
                context,
                entry_ref=entry_ref,
                offset=offset,
                limit=limit,
            )
        except PermissionError:
            return _failed(invocation, "permission_denied", ToolErrorCategory.AUTHORIZATION)
        except ValueError:
            return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
        except Exception:
            return _failed(invocation, "internal_error", ToolErrorCategory.INTERNAL)
        if expansion is None:
            return _failed(invocation, "source_not_found", ToolErrorCategory.NOT_FOUND)
        output: dict[str, Any] = {
            "entry_ref": expansion["entry_ref"],
            "role": expansion["role"],
            "text": expansion["text"],
            "offset": expansion["offset"],
            "total_chars": expansion["total_chars"],
            "source_version": expansion["source_version"],
            "content_digest": expansion["content_digest"],
        }
        next_offset = expansion.get("next_offset")
        if next_offset is not None:
            output["next_offset"] = next_offset
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=output,
            output_projection_version="observation-projection-v2",
            latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
        )


__all__ = [
    "CONVERSATION_SEARCH_CAPABILITY_ID",
    "ConversationSearchAdapter",
    "SessionExpandAdapter",
    "conversation_search_definition",
    "session_expand_definition",
]
