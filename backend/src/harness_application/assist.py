"""Independent Agent entry points: one-shot inference and background tool tasks.

Two entry points are registered here as versioned use cases:

* ``infer`` runs exactly one provider inference without a Session or a Runtime Run.
  A purpose-specific source loader reads authorized business data through the
  existing business service, the Context Engine assembles a tool-free Snapshot,
  and the model only sees the assembled context.
* ``tasks`` admits one durable Task Query whose Run Journal and Committed Result
  are the only execution ledger. The browser declares the desired tool scope; the
  server decides the effective scope from the frozen task input, the purpose, the
  Profile and the caller's current permissions.

Business purposes (instructions, schemas, source assembly, task identities) are
registered by the application that owns them (``otakuneko_backend.assist_purposes``);
this module only carries the generic engine and registry.  It imports Core
contracts/ports and never adapters, web frameworks or business packages.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, cast

from harness_application.identity import AuthenticatedIdentity
from harness_core.context.budget import ContextBudgetExceeded
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.context import ContextFragment
from harness_core.contracts.execution import RunBudget
from harness_core.contracts.identity import normalize_identity_binding
from harness_core.contracts.models import (
    DecisionKind,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelUsage,
    ProviderCapabilities,
)
from harness_core.contracts.reasoning import ReasoningSelection
from harness_core.contracts.tools import ToolErrorCategory, ToolResult, ToolStatus

ASSIST_SCHEMA_VERSION = "1.0"
ASSIST_PURPOSE_VERSION = "1.0"

ASSIST_ENTRY_INFER = "infer"
ASSIST_ENTRY_TASKS = "tasks"

ASSIST_MAX_BODY_BYTES = 8 * 1024
ASSIST_MAX_STYLE_CHARS = 200
ASSIST_MAX_MEDIA_ID_CHARS = 128
ASSIST_MAX_OUTPUT_CHARS = 20_000
ASSIST_MAX_IDEMPOTENCY_KEY_CHARS = 128
ASSIST_MAX_MODEL_ENDPOINT_CHARS = 512
ASSIST_MAX_MODEL_NAME_CHARS = 120
ASSIST_MAX_TOOL_CAPABILITIES = 8
ASSIST_MAX_TOOL_ID_CHARS = 128

# Purpose budgets are declared by the application, but the system hard caps are
# enforced here so a bad registration cannot exceed the product's model envelope.
ASSIST_MAX_DEADLINE_SECONDS = 120
ASSIST_MAX_OUTPUT_TOKENS_PER_CALL = 2048
ASSIST_MIN_OUTPUT_TOKENS = 256
ASSIST_MIN_CONTEXT_LIMIT = 1024
# Reasoning-capable providers report hidden reasoning tokens inside the same
# output token budget as the visible answer, so dynamic reserves keep headroom.
ASSIST_OUTPUT_REASONING_HEADROOM_TOKENS = 512

ASSIST_INFERENCE_OUTPUT_TOKENS = 512
ASSIST_INFERENCE_DEADLINE_SECONDS = 30
ASSIST_TASK_OUTPUT_TOKENS = 512
ASSIST_TASK_DEADLINE_SECONDS = 60

_INVOCATION_STATUS_DISPATCHING = "dispatching"
_INVOCATION_STATUS_SUCCEEDED = "succeeded"
_INVOCATION_STATUS_FAILED = "failed"
_INVOCATION_STATUS_INTERRUPTED = "interrupted"

_TASK_STATUS_QUEUED = "queued"
_TASK_STATUS_RUNNING = "running"
_TASK_STATUS_SUCCEEDED = "succeeded"
_TASK_STATUS_FAILED = "failed"
_TASK_STATUS_CANCELLED = "cancelled"
_TASK_STATUS_TIMED_OUT = "timed_out"
_TASK_STATUS_INTERRUPTED = "interrupted"

_FALLBACK_CONTEXT_LIMIT = 65_536
_MAX_SAFE_ERROR_CHARS = 64


class AssistError(Exception):
    """One entry point failed with a safe, machine-readable reason."""

    def __init__(
        self,
        code: str,
        status_code: int,
        *,
        invocation_id: str | None = None,
        task_id: str | None = None,
        task_status: str | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.invocation_id = invocation_id
        self.task_id = task_id
        self.task_status = task_status


def _safe_error_code(value: str | None) -> str | None:
    """Only expose short machine-readable codes, never provider payload text."""

    if not value:
        return None
    candidate = "".join(
        character if character.isalnum() or character in {"_", "."} else "_" for character in value
    )
    return candidate[:_MAX_SAFE_ERROR_CHARS] or "error"


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistPurpose:
    """A server-registered use case fixed at one version."""

    purpose_id: str
    version: str
    entry: str
    instruction: str
    output_key: str
    max_model_calls: int
    max_tool_calls: int
    max_output_tokens: int
    deadline_seconds: int
    tool_capabilities: frozenset[str] = frozenset()
    default_user_text: str = ""
    allows_style: bool = False
    response_schema: Mapping[str, Any] | None = None
    output_validator: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None
    dynamic_output_tokens: bool = False
    flag_source_truncation: bool = False
    run_budget: RunBudget | None = None
    # A purpose may pin the reasoning tier; JSON-output purposes pin it off so
    # hidden reasoning tokens cannot consume the visible output budget.
    reasoning_default: ReasoningSelection | None = None

    def __post_init__(self) -> None:
        for name in ("purpose_id", "version", "entry", "instruction", "output_key"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        if self.entry not in {ASSIST_ENTRY_INFER, ASSIST_ENTRY_TASKS}:
            raise ValueError("entry must be 'infer' or 'tasks'")
        if self.max_model_calls < 1 or self.max_tool_calls < 0:
            raise ValueError("purpose budgets must be non-negative")
        if self.max_output_tokens < 1 or self.deadline_seconds < 1:
            raise ValueError("purpose limits must be positive")
        if self.deadline_seconds > ASSIST_MAX_DEADLINE_SECONDS:
            raise ValueError("purpose deadline exceeds the system hard cap")
        if self.max_output_tokens > ASSIST_MAX_OUTPUT_TOKENS_PER_CALL:
            raise ValueError("purpose output budget exceeds the system hard cap")
        object.__setattr__(self, "tool_capabilities", frozenset(self.tool_capabilities))
        if self.entry == ASSIST_ENTRY_INFER and (self.max_tool_calls or self.tool_capabilities):
            raise ValueError("a one-shot inference purpose cannot use tools")
        if self.entry == ASSIST_ENTRY_TASKS and self.run_budget is None:
            raise ValueError("a tool task purpose must declare its Run budget")
        if self.entry == ASSIST_ENTRY_INFER and self.run_budget is not None:
            raise ValueError("a one-shot inference purpose has no Run budget")
        if self.response_schema is not None and not isinstance(self.response_schema, Mapping):
            raise ValueError("response_schema must be a mapping")
        if self.output_validator is not None and not callable(self.output_validator):
            raise ValueError("output_validator must be callable")
        if self.reasoning_default is not None and not isinstance(
            self.reasoning_default, ReasoningSelection
        ):
            raise ValueError("reasoning_default must be a ReasoningSelection")

    def to_dict(self) -> dict[str, Any]:
        return {
            "purpose_id": self.purpose_id,
            "version": self.version,
            "entry": self.entry,
            "max_model_calls": self.max_model_calls,
            "max_tool_calls": self.max_tool_calls,
            "max_output_tokens": self.max_output_tokens,
            "deadline_seconds": self.deadline_seconds,
            "tool_capabilities": sorted(self.tool_capabilities),
            "allows_style": self.allows_style,
            "reasoning_default": (
                None if self.reasoning_default is None else self.reasoning_default.value
            ),
        }


class AssistPurposeRegistry:
    """Append-only registry of versioned server purposes."""

    def __init__(self, purposes: Sequence[AssistPurpose]) -> None:
        mapping: dict[str, AssistPurpose] = {}
        for purpose in purposes:
            if purpose.purpose_id in mapping:
                raise ValueError(f"duplicate assist purpose: {purpose.purpose_id}")
            mapping[purpose.purpose_id] = purpose
        self._purposes = mapping

    def resolve(self, purpose_id: object, entry: str) -> AssistPurpose | None:
        """An unknown id or a wrong entry point is never dispatched."""

        if not isinstance(purpose_id, str):
            return None
        purpose = self._purposes.get(purpose_id)
        if purpose is None or purpose.entry != entry:
            return None
        return purpose

    def get(self, purpose_id: str) -> AssistPurpose | None:
        return self._purposes.get(purpose_id)

    def values(self) -> tuple[AssistPurpose, ...]:
        return tuple(self._purposes.values())

    def __contains__(self, purpose_id: object) -> bool:
        return purpose_id in self._purposes


# ----------------------------------------------------------------------------- limits


def require_media_id(value: object) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise AssistError("invalid_request", 400)
    if len(value) > ASSIST_MAX_MEDIA_ID_CHARS:
        raise AssistError("invalid_request", 400)
    return value


def optional_style(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AssistError("invalid_request", 400)
    style = value.strip()
    if not style:
        return None
    if len(style) > ASSIST_MAX_STYLE_CHARS:
        raise AssistError("invalid_request", 400)
    return style


def require_model_target_fields(name: object, endpoint: object) -> tuple[str, str]:
    if not isinstance(name, str) or not name or len(name) > ASSIST_MAX_MODEL_NAME_CHARS:
        raise AssistError("invalid_request", 400)
    if (
        not isinstance(endpoint, str)
        or not endpoint
        or len(endpoint) > ASSIST_MAX_MODEL_ENDPOINT_CHARS
    ):
        raise AssistError("invalid_request", 400)
    return name, endpoint


def require_idempotency_key(value: object) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= ASSIST_MAX_IDEMPOTENCY_KEY_CHARS:
        raise AssistError("invalid_request", 400)
    if value != value.strip():
        raise AssistError("invalid_request", 400)
    return value


def require_tool_capabilities(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise AssistError("invalid_request", 400)
    if len(value) > ASSIST_MAX_TOOL_CAPABILITIES:
        raise AssistError("invalid_request", 400)
    capabilities: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item or len(item) > ASSIST_MAX_TOOL_ID_CHARS:
            raise AssistError("invalid_request", 400)
        if item != item.strip():
            raise AssistError("invalid_request", 400)
        capabilities.append(item)
    if len(set(capabilities)) != len(capabilities):
        raise AssistError("invalid_request", 400)
    return tuple(sorted(capabilities))


def effective_tool_capabilities(
    purpose: AssistPurpose,
    requested: Sequence[str],
    identity: AuthenticatedIdentity,
) -> frozenset[str]:
    """The server decides the effective tool scope; the browser only declares intent."""

    requested_set = frozenset(requested)
    allowed = requested_set & purpose.tool_capabilities & identity.capability_allowlist
    if allowed != requested_set:
        raise AssistError("tool_scope_invalid", 400)
    return allowed


# ----------------------------------------------------------------------------- digests


def _digest(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def idempotency_scope_key(
    *,
    tenant_id: str,
    principal_id: str,
    entry: str,
    idempotency_key: str,
) -> str:
    """Idempotency is scoped by tenant, authenticated principal and entry point."""

    return _digest(
        {
            "tenant_id": tenant_id,
            "principal_id": principal_id,
            "entry": entry,
            "idempotency_key": idempotency_key,
        }
    )


def inference_request_digest(
    *,
    purpose: AssistPurpose,
    media_id: str,
    style: str | None,
    model_name: str,
    model_endpoint: str,
    reasoning: str | None,
) -> str:
    """Credentials are deliberately excluded from the replay digest."""

    return _digest(
        {
            "entry": ASSIST_ENTRY_INFER,
            "purpose": purpose.purpose_id,
            "purpose_version": purpose.version,
            "input": {"media_id": media_id, "style": style},
            "model": {"name": model_name, "endpoint": model_endpoint},
            "reasoning": reasoning,
        }
    )


def task_request_digest(
    *,
    purpose: AssistPurpose,
    media_id: str,
    tool_capability_ids: Sequence[str],
    model_name: str,
    model_endpoint: str,
    reasoning: str | None,
) -> str:
    return _digest(
        {
            "entry": ASSIST_ENTRY_TASKS,
            "purpose": purpose.purpose_id,
            "purpose_version": purpose.version,
            "input": {"media_id": media_id},
            "model": {"name": model_name, "endpoint": model_endpoint},
            "reasoning": reasoning,
            "tool_capability_ids": sorted(tool_capability_ids),
        }
    )


# ----------------------------------------------------------------------------- inference records


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistInvocationRecord:
    """Metadata-only record of one one-shot inference (never the raw prompt)."""

    invocation_id: str
    scope_key: str
    purpose_id: str
    purpose_version: str
    request_digest: str
    model_name: str
    model_endpoint: str
    status: str
    safe_error_code: str | None = None
    output: Mapping[str, Any] | None = None
    usage: Mapping[str, Any] | None = None
    latency_ms: int | None = None
    created_at: str = ""
    updated_at: str = ""


class AssistInvocationStore(Protocol):
    async def reserve(
        self,
        *,
        invocation_id: str,
        scope_key: str,
        purpose_id: str,
        purpose_version: str,
        request_digest: str,
        model_name: str,
        model_endpoint: str,
        now: str,
    ) -> tuple[AssistInvocationRecord, bool]:
        """Insert dispatching facts before any provider request; idempotent by scope key."""

    async def complete(
        self,
        invocation_id: str,
        *,
        status: str,
        safe_error_code: str | None = None,
        output: Mapping[str, Any] | None = None,
        usage: Mapping[str, Any] | None = None,
        latency_ms: int | None = None,
        now: str,
    ) -> AssistInvocationRecord: ...

    async def get(self, invocation_id: str) -> AssistInvocationRecord | None: ...

    async def get_by_scope(self, scope_key: str) -> AssistInvocationRecord | None: ...

    async def mark_unfinished_interrupted(self, *, now: str) -> int:
        """Startup repair: a request interrupted before completion is never resumed."""


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistInferenceOutcome:
    invocation_id: str
    status: str
    output: Mapping[str, Any] | None
    usage: Mapping[str, Any] | None
    safe_error_code: str | None = None
    # Telemetry linkage back to the single model call this Assist invocation
    # makes. It is derived from the invocation id, never a raw prompt.
    model_call_id: str | None = None
    context_snapshot_ref: str | None = None


def assist_model_call_id(invocation_id: str) -> str:
    return f"assist-call:{invocation_id}"


def invocation_outcome(record: AssistInvocationRecord) -> AssistInferenceOutcome:
    return AssistInferenceOutcome(
        invocation_id=record.invocation_id,
        status=record.status,
        output=record.output,
        usage=record.usage,
        safe_error_code=record.safe_error_code,
        model_call_id=assist_model_call_id(record.invocation_id),
    )


def _replayed_invocation(record: AssistInvocationRecord) -> AssistInferenceOutcome:
    """A replayed key never re-dispatches: reuse the recorded outcome instead.

    A committed success is returned as-is, so a lost response is recovered without
    a second provider call.  An unfinished or interrupted attempt is reported as a
    retryable conflict; a recorded failure is reported with its safe error code.
    """

    if record.status == _INVOCATION_STATUS_SUCCEEDED:
        return invocation_outcome(record)
    if record.status == _INVOCATION_STATUS_DISPATCHING:
        raise AssistError(
            "idempotency_in_progress",
            409,
            invocation_id=record.invocation_id,
            task_status=record.status,
        )
    if record.status == _INVOCATION_STATUS_INTERRUPTED:
        raise AssistError(
            "invocation_interrupted",
            409,
            invocation_id=record.invocation_id,
            task_status=record.status,
        )
    raise AssistError(
        record.safe_error_code or "model_error",
        502,
        invocation_id=record.invocation_id,
        task_status=record.status,
    )


# ----------------------------------------------------------------------------- usage


def _usage_payload(usage: ModelUsage | None) -> Mapping[str, Any] | None:
    if usage is None:
        return None
    payload: dict[str, Any] = {}
    for name in (
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "cache_miss_tokens",
        "reasoning_tokens",
        "cost_usd_micros",
    ):
        value = getattr(usage, name)
        if value is not None:
            payload[name] = value
    return payload or None


def _utc_now(now: str | None) -> str:
    if now is not None:
        return now
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _deadline(now: str, seconds: int) -> str:
    instant = datetime.fromisoformat(now.replace("Z", "+00:00"))
    return (instant + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


SourceLoader = Callable[[AssistPurpose, str], Awaitable[Sequence[ContextFragment] | None]]


# ----------------------------------------------------------------------------- inference service


class AssistInferenceService:
    """Run one tool-free purpose inference and persist metadata-only facts."""

    def __init__(
        self,
        *,
        model: Any,
        store: AssistInvocationStore,
        fallback_context_limit: int = _FALLBACK_CONTEXT_LIMIT,
    ) -> None:
        self._model = model
        self._store = store
        self._fallback_context_limit = fallback_context_limit

    async def infer(
        self,
        *,
        identity: AuthenticatedIdentity,
        purpose: AssistPurpose,
        media_id: str,
        style: str | None,
        model_name: str,
        model_endpoint: str,
        reasoning: ReasoningSelection | None,
        idempotency_key: str,
        source_loader: SourceLoader,
        now: str | None = None,
    ) -> AssistInferenceOutcome:
        if purpose.entry != ASSIST_ENTRY_INFER or purpose.max_model_calls != 1:
            raise AssistError("purpose_unavailable", 503)
        timestamp = _utc_now(now)
        effective_style = style if purpose.allows_style else None
        reasoning_value = None if reasoning is None else reasoning.value
        digest = inference_request_digest(
            purpose=purpose,
            media_id=media_id,
            style=effective_style,
            model_name=model_name,
            model_endpoint=model_endpoint,
            reasoning=reasoning_value,
        )
        scope_key = idempotency_scope_key(
            tenant_id=identity.tenant_id,
            principal_id=identity.principal_id,
            entry=ASSIST_ENTRY_INFER,
            idempotency_key=idempotency_key,
        )
        from uuid import uuid4

        invocation_id = f"assist-{uuid4().hex}"
        record, created = await self._store.reserve(
            invocation_id=invocation_id,
            scope_key=scope_key,
            purpose_id=purpose.purpose_id,
            purpose_version=purpose.version,
            request_digest=digest,
            model_name=model_name,
            model_endpoint=model_endpoint,
            now=timestamp,
        )
        if not created:
            if record.request_digest != digest:
                raise AssistError(
                    "idempotency_conflict",
                    409,
                    invocation_id=record.invocation_id,
                )
            return _replayed_invocation(record)

        try:
            fragments = await source_loader(purpose, media_id)
        except AssistError:
            await self._fail(record.invocation_id, "source_unavailable", timestamp)
            raise
        except Exception:  # noqa: BLE001 - business reader errors must stay safe
            await self._fail(record.invocation_id, "source_unavailable", timestamp)
            raise AssistError(
                "source_unavailable", 503, invocation_id=record.invocation_id
            ) from None
        if not fragments:
            await self._fail(record.invocation_id, "media_not_found", timestamp)
            raise AssistError("media_not_found", 404, invocation_id=record.invocation_id)

        fragment_tuple = tuple(fragments)
        source_chars = sum(len(fragment.content) for fragment in fragment_tuple)
        output_reserve = self._output_reserve(purpose, source_chars)
        model_call_id = assist_model_call_id(record.invocation_id)
        user_text = (
            effective_style
            if effective_style
            else purpose.default_user_text or "只根据提供的资料完成请求。"
        )
        try:
            capabilities = self._model.capabilities
            builder = ContextBuilder(
                system_instruction=purpose.instruction,
                model_context_limit=self._context_limit(capabilities),
                reserved_output_tokens=output_reserve,
            )
            snapshot = builder.build_inference(
                invocation_id=record.invocation_id,
                model_call_id=model_call_id,
                user_text=user_text,
                user_ref=(
                    f"assist-style:{record.invocation_id}"
                    if effective_style
                    else f"assist-request:{record.invocation_id}"
                ),
                fragments=fragment_tuple,
            )
        except ContextBudgetExceeded:
            await self._fail(record.invocation_id, "context_budget_exceeded", timestamp)
            raise AssistError(
                "context_budget_exceeded", 400, invocation_id=record.invocation_id
            ) from None
        except AssistError:
            raise
        except Exception:  # noqa: BLE001 - assembly errors are safe request failures
            await self._fail(record.invocation_id, "context_assembly_failed", timestamp)
            raise AssistError(
                "context_assembly_failed", 400, invocation_id=record.invocation_id
            ) from None

        response_schema: Mapping[str, Any] | None = None
        features: set[str] = set()
        if getattr(capabilities, "supports_structured_output", False):
            features.add("structured_output")
            # Generic JSON mode cannot carry a schema; the purpose output
            # validator still enforces the response structure locally.
            if getattr(capabilities, "structured_output_mode", None) != "json_object":
                response_schema = purpose.response_schema or {
                    "type": "object",
                    "properties": {purpose.output_key: {"type": "string"}},
                    "required": [purpose.output_key],
                    "additionalProperties": False,
                }
        request = ModelRequest(
            model_call_id=model_call_id,
            run_id=f"assist:{record.invocation_id}",
            trace_id=f"assist:{record.invocation_id}",
            context_snapshot_ref=snapshot.snapshot_id,
            messages=ContextBuilder.messages_from_snapshot(snapshot),
            tool_definitions=(),
            required_provider_features=frozenset(features),
            output_reserve_tokens=output_reserve,
            deadline=_deadline(timestamp, purpose.deadline_seconds),
            response_schema=response_schema,
            stream=False,
            reasoning=(
                purpose.reasoning_default
                if purpose.reasoning_default is not None
                else (ReasoningSelection.AUTO if reasoning is None else reasoning)
            ).to_config(),
        )
        started = time.monotonic()
        try:
            # The purpose deadline is part of the assist contract, and providers
            # may not honour ``ModelRequest.deadline`` themselves; enforce it here
            # so one slow call cannot outlive the documented budget.
            response = await asyncio.wait_for(
                self._model.infer(request),
                timeout=float(purpose.deadline_seconds),
            )
        except TimeoutError:
            await self._fail(
                record.invocation_id,
                "model_timeout",
                timestamp,
                latency_ms=_elapsed_ms(started),
            )
            raise AssistError("model_timeout", 504, invocation_id=record.invocation_id) from None
        except Exception as error:  # noqa: BLE001 - provider failures map to safe codes
            code = _provider_safe_code(error)
            await self._fail(
                record.invocation_id,
                code,
                timestamp,
                latency_ms=_elapsed_ms(started),
            )
            raise AssistError(code, 502, invocation_id=record.invocation_id) from None
        latency_ms = _elapsed_ms(started)

        try:
            output = _validated_output(
                purpose,
                response,
                request.model_call_id,
                source_truncated=any(fragment.truncated for fragment in fragment_tuple),
            )
        except AssistError as error:
            await self._fail(
                record.invocation_id,
                error.code,
                timestamp,
                latency_ms=latency_ms,
            )
            raise AssistError(
                error.code, error.status_code, invocation_id=record.invocation_id
            ) from None
        usage = _usage_payload(response.usage)
        await self._store.complete(
            record.invocation_id,
            status=_INVOCATION_STATUS_SUCCEEDED,
            output=output,
            usage=usage,
            latency_ms=latency_ms,
            now=_utc_now(None),
        )
        return AssistInferenceOutcome(
            invocation_id=record.invocation_id,
            status=_INVOCATION_STATUS_SUCCEEDED,
            output=output,
            usage=usage,
            model_call_id=model_call_id,
            context_snapshot_ref=snapshot.snapshot_id,
        )

    def _context_limit(self, capabilities: ProviderCapabilities) -> int:
        declared = capabilities.max_context_tokens
        if declared is not None and declared > ASSIST_MIN_CONTEXT_LIMIT:
            return declared
        return self._fallback_context_limit

    @staticmethod
    def _output_reserve(purpose: AssistPurpose, source_chars: int) -> int:
        if not purpose.dynamic_output_tokens:
            return purpose.max_output_tokens
        estimated = max(
            ASSIST_MIN_OUTPUT_TOKENS,
            int(source_chars * 1.2) + ASSIST_OUTPUT_REASONING_HEADROOM_TOKENS,
        )
        return min(purpose.max_output_tokens, estimated)

    async def _fail(
        self,
        invocation_id: str,
        code: str,
        now: str,
        *,
        latency_ms: int | None = None,
    ) -> None:
        await self._store.complete(
            invocation_id,
            status=_INVOCATION_STATUS_FAILED,
            safe_error_code=_safe_error_code(code),
            latency_ms=latency_ms,
            now=_utc_now(None),
        )


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1000))


_SAFE_PROVIDER_CODES = {
    "provider_timeout": "model_timeout",
    "provider_context_length_exceeded": "context_budget_exceeded",
    "provider_authentication_failed": "model_credential_rejected",
    "provider_rate_limited": "model_rate_limited",
    "provider_unavailable": "model_unavailable",
    "provider_configuration_error": "model_configuration_error",
}


def _provider_safe_code(error: Exception) -> str:
    safe_error_code = getattr(error, "safe_error_code", None)
    if isinstance(safe_error_code, str) and safe_error_code:
        return safe_error_code
    safe_code = getattr(error, "safe_code", None)
    if isinstance(safe_code, str):
        return _SAFE_PROVIDER_CODES.get(safe_code, "model_error")
    return "model_error"


def _validated_output(
    purpose: AssistPurpose,
    response: ModelResponse,
    model_call_id: str,
    *,
    source_truncated: bool = False,
) -> Mapping[str, Any]:
    if not isinstance(response, ModelResponse) or response.model_call_id != model_call_id:
        raise AssistError("model_output_invalid", 502)
    if response.safe_error is not None:
        raise AssistError("model_error", 502)
    if response.finish_reason is FinishReason.LENGTH:
        raise AssistError("model_output_truncated", 502)
    if response.finish_reason is FinishReason.TOOL_PROPOSALS or (
        response.decision.kind is DecisionKind.INVOKE
    ):
        raise AssistError("unexpected_tool_proposal", 502)
    if response.finish_reason is not FinishReason.STOP:
        raise AssistError("model_output_invalid", 502)
    decision = response.decision
    if not isinstance(decision, ModelDecision) or decision.final is None:
        raise AssistError("model_output_invalid", 502)
    content = decision.final.content.strip()
    if not content:
        raise AssistError("model_output_invalid", 502)
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        raise AssistError("model_output_invalid", 502) from None
    if not isinstance(parsed, dict):
        raise AssistError("model_output_invalid", 502)
    output: Mapping[str, Any]
    if purpose.output_validator is not None:
        try:
            output = purpose.output_validator(parsed)
        except (ValueError, TypeError):
            raise AssistError("model_output_invalid", 502) from None
    else:
        value = parsed.get(purpose.output_key)
        if not isinstance(value, str) or not value.strip():
            raise AssistError("model_output_invalid", 502)
        if len(value) > ASSIST_MAX_OUTPUT_CHARS:
            raise AssistError("model_output_too_large", 502)
        output = {purpose.output_key: value}
    if purpose.flag_source_truncation and source_truncated:
        output = {**output, "truncated": True}
    return output


# ----------------------------------------------------------------------------- task records


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistTaskInput:
    """Immutable frozen input of one background tool task."""

    task_id: str
    scope_key: str
    tenant_id: str
    principal_id: str
    subject_ref: str
    delegation_ref: str | None
    scopes: tuple[str, ...]
    purpose_id: str
    purpose_version: str
    media_id: str
    tool_capability_ids: tuple[str, ...]
    model_name: str
    model_endpoint: str
    reasoning: str | None
    budget: RunBudget
    deadline: str
    input_version: str
    request_digest: str = ""
    created_at: str = ""
    query_id: str | None = None
    run_id: str | None = None


class AssistTaskStore(Protocol):
    async def reserve_task(self, task: AssistTaskInput) -> tuple[AssistTaskInput, bool]: ...

    async def get_task(self, task_id: str) -> AssistTaskInput | None: ...

    async def task_for_run(self, run_id: str) -> AssistTaskInput | None: ...

    async def attach_query(self, task_id: str, *, query_id: str) -> AssistTaskInput: ...

    async def attach_run(self, task_id: str, *, run_id: str) -> None: ...


def build_task_input(
    *,
    identity: AuthenticatedIdentity,
    purpose: AssistPurpose,
    task_id: str,
    scope_key: str,
    request_digest: str,
    media_id: str,
    tool_capability_ids: Sequence[str],
    model_name: str,
    model_endpoint: str,
    reasoning: ReasoningSelection | None,
    input_version: str,
    now: str,
) -> AssistTaskInput:
    if purpose.entry != ASSIST_ENTRY_TASKS or purpose.run_budget is None:
        raise AssistError("purpose_unavailable", 503)
    subject_ref = normalize_identity_binding(
        principal_id=identity.principal_id,
        principal_kind=identity.principal_kind,
        authorization_subject_ref=identity.authorization_subject_ref,
        delegation_ref=identity.delegation_ref,
    )
    if subject_ref is None:
        raise AssistError("invalid_request", 400)
    return AssistTaskInput(
        task_id=task_id,
        scope_key=scope_key,
        tenant_id=identity.tenant_id,
        principal_id=identity.principal_id,
        subject_ref=subject_ref,
        delegation_ref=identity.delegation_ref,
        scopes=tuple(sorted(identity.scopes)),
        purpose_id=purpose.purpose_id,
        purpose_version=purpose.version,
        media_id=media_id,
        tool_capability_ids=tuple(sorted(tool_capability_ids)),
        model_name=model_name,
        model_endpoint=model_endpoint,
        reasoning=None if reasoning is None else reasoning.value,
        budget=purpose.run_budget,
        deadline=_deadline(now, purpose.deadline_seconds),
        input_version=input_version,
        request_digest=request_digest,
        created_at=now,
    )


# ----------------------------------------------------------------------------- task run guards


class AssistMediaDetailGuard:
    """Re-verify a task's frozen resource argument at actual tool delivery.

    Tool Policy has no access to invocation arguments, so the argument-level
    resource check belongs at the Executor entry, before the business read runs.
    """

    def __init__(
        self,
        inner: Any,
        store: AssistTaskStore,
        *,
        capability_ids: frozenset[str],
    ) -> None:
        self._inner = inner
        self._store = store
        self._capability_ids = frozenset(capability_ids)

    async def invoke(self, invocation: Any, context: Any) -> ToolResult:
        if invocation.capability_id in self._capability_ids:
            task = await self._store.task_for_run(invocation.run_id)
            if task is not None:
                # Only assist task runs freeze a media argument at admission; a regular
                # chat Run has no task row and the business tool's own ACL still applies.
                if task.tenant_id != invocation.trusted_tenant_id:
                    return _scope_mismatch_result(invocation)
                if task.media_id != invocation.arguments.get("media_id"):
                    return _scope_mismatch_result(invocation)
        return cast(ToolResult, await self._inner.invoke(invocation, context))


def _scope_mismatch_result(invocation: Any) -> ToolResult:
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.REJECTED,
        attempt=invocation.attempt,
        error_category=ToolErrorCategory.AUTHORIZATION,
        error_code="media_scope_mismatch",
        retryable=False,
        latency_ms=0,
    )


def task_status_from_query(status: str, run_status: str | None) -> str:
    """Map the committed Task Query / Run status to the browser-visible status."""

    if status in {"accepted", "waiting_dependency", "ready"}:
        return _TASK_STATUS_QUEUED
    if status == "rejected":
        return _TASK_STATUS_FAILED
    if status == "cancelled":
        return _TASK_STATUS_CANCELLED
    if status == "closed":
        if run_status is None:
            return _TASK_STATUS_FAILED
        return _task_status_from_run(run_status)
    return _task_status_from_run(run_status) if run_status is not None else _TASK_STATUS_QUEUED


def _task_status_from_run(run_status: str) -> str:
    if run_status in {"queued"}:
        return _TASK_STATUS_QUEUED
    if run_status in {"running", "recovering", "waiting_approval", "waiting_input"}:
        return _TASK_STATUS_RUNNING
    if run_status in {"waiting_reconciliation", "waiting_child"}:
        return _TASK_STATUS_RUNNING
    if run_status == "succeeded":
        return _TASK_STATUS_SUCCEEDED
    if run_status == "failed":
        return _TASK_STATUS_FAILED
    if run_status == "cancelled":
        return _TASK_STATUS_CANCELLED
    if run_status == "timed_out":
        return _TASK_STATUS_TIMED_OUT
    if run_status in {"interrupted"}:
        return _TASK_STATUS_INTERRUPTED
    return _TASK_STATUS_RUNNING


__all__ = [
    "ASSIST_ENTRY_INFER",
    "ASSIST_ENTRY_TASKS",
    "ASSIST_INFERENCE_DEADLINE_SECONDS",
    "ASSIST_INFERENCE_OUTPUT_TOKENS",
    "ASSIST_MAX_BODY_BYTES",
    "ASSIST_MAX_DEADLINE_SECONDS",
    "ASSIST_MAX_IDEMPOTENCY_KEY_CHARS",
    "ASSIST_MAX_MEDIA_ID_CHARS",
    "ASSIST_MAX_OUTPUT_TOKENS_PER_CALL",
    "ASSIST_MAX_STYLE_CHARS",
    "ASSIST_MIN_CONTEXT_LIMIT",
    "ASSIST_PURPOSE_VERSION",
    "ASSIST_SCHEMA_VERSION",
    "ASSIST_TASK_DEADLINE_SECONDS",
    "ASSIST_TASK_OUTPUT_TOKENS",
    "AssistError",
    "AssistInferenceOutcome",
    "AssistInferenceService",
    "AssistInvocationRecord",
    "AssistInvocationStore",
    "AssistMediaDetailGuard",
    "AssistPurpose",
    "AssistPurposeRegistry",
    "AssistTaskInput",
    "AssistTaskStore",
    "SourceLoader",
    "assist_model_call_id",
    "build_task_input",
    "effective_tool_capabilities",
    "idempotency_scope_key",
    "inference_request_digest",
    "invocation_outcome",
    "optional_style",
    "require_idempotency_key",
    "require_media_id",
    "require_model_target_fields",
    "require_tool_capabilities",
    "task_request_digest",
    "task_status_from_query",
]
