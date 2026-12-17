"""安全公开事件契约。

``EventEnvelope`` 是从已提交 Journal 事实产生的公开投影。Batch01 固化两条
不可违反的规则：

1. durable 事件必须携带单 Run 单调 sequence；ephemeral delta 不占用 sequence。
2. payload 白名单之外，任何 reasoning / 凭据 / 原始 provider payload 键名都会
   被拒绝，并给出 JSONPath 路径（便于测试 canary）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

from .codec import (
    CURRENT_SCHEMA_VERSION,
    MAX_EVENT_PAYLOAD_BYTES,
    ContractValidationError,
    check_payload_limit,
    freeze_json_object,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_optional_int,
    require_optional_str,
    require_supported_version,
    to_jsonable,
    validate_utc_timestamp,
)


class SensitivePayloadError(ContractValidationError):
    """payload 含禁止公开的 reasoning/密钥/provider 原文键名。"""


#: 禁止出现在公开事件/安全流中的键名（小写比较）。这里是键名级最后防线，
#: 不是脱敏算法；任何新增输出 sink 仍必须使用白名单投影。
SENSITIVE_PAYLOAD_KEYS: frozenset[str] = frozenset(
    {
        "reasoning",
        "reasoning_content",
        "raw_reasoning",
        "chain_of_thought",
        "chain-of-thought",
        "thinking",
        "api_key",
        "apikey",
        "secret",
        "client_secret",
        "password",
        "credentials",
        "provider_credentials",
        "authorization",
        "access_token",
        "refresh_token",
        "private_key",
        "provider_payload",
        "raw_provider_payload",
        "raw_response",
    }
)


def find_sensitive_payload_keys(value: Any, *, path: str = "$") -> tuple[str, ...]:
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            child = f"{path}.{key}"
            if isinstance(key, str) and key.lower() in SENSITIVE_PAYLOAD_KEYS:
                found.append(child)
            found.extend(find_sensitive_payload_keys(item, path=child))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            found.extend(find_sensitive_payload_keys(item, path=f"{path}[{index}]"))
    return tuple(found)


def assert_safe_public_payload(value: Any, *, label: str = "payload") -> None:
    mapping = require_mapping(value, label)
    sensitive = find_sensitive_payload_keys(mapping, path="$")
    if sensitive:
        raise SensitivePayloadError(
            f"{label} must not expose sensitive fields: {', '.join(sensitive)}"
        )
    check_payload_limit(mapping, limit=MAX_EVENT_PAYLOAD_BYTES, label=label)


def strip_sensitive_payload_fields(value: Any) -> Any:
    """Remove key names reserved for raw reasoning, credentials, and provider payloads."""
    if isinstance(value, Mapping):
        return {
            key: strip_sensitive_payload_fields(item)
            for key, item in value.items()
            if not isinstance(key, str) or key.lower() not in SENSITIVE_PAYLOAD_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [strip_sensitive_payload_fields(item) for item in value]
    return value


class EventDurability(StrEnum):
    DURABLE_FACT = "durable_fact"
    EPHEMERAL_DELTA = "ephemeral_delta"


class EventType(StrEnum):
    RUN_RESERVED = "run.reserved"
    RUN_STARTED = "run.started"
    RUN_COMPLETED = "run.completed"
    RUN_FAILED = "run.failed"
    RUN_CANCELLED = "run.cancelled"
    RUN_TIMED_OUT = "run.timed_out"
    RUN_INTERRUPTED = "run.interrupted"
    RUN_RECOVERING = "run.recovering"
    RUN_RESUMED = "run.resumed"
    RUN_PAUSED = "run.paused"
    RUN_CONTINUED = "run.continued"
    TOOL_INTENT = "tool.intent"
    TOOL_COMPLETED = "tool.completed"
    TOOL_FAILED = "tool.failed"
    TOOL_UNKNOWN_OUTCOME = "tool.unknown_outcome"
    TOOL_RECONCILED = "tool.reconciled"
    MODEL_STARTED = "model.started"
    MODEL_COMPLETED = "model.completed"
    MODEL_FAILED = "model.failed"
    CONTEXT_COMPACTION_STARTED = "context.compaction.started"
    CONTEXT_COMPACTION_PROGRESS = "context.compaction.progress"
    CONTEXT_COMPACTION_COMPLETED = "context.compaction.completed"
    CONTEXT_COMPACTION_FAILED = "context.compaction.failed"
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_RESOLVED = "approval.resolved"
    APPROVAL_REVIEW_STARTED = "approval.review.started"
    APPROVAL_REVIEW_RESOLVED = "approval.review.resolved"
    APPROVAL_REVIEW_APPLIED = "approval.review.applied"
    USER_INPUT_REQUESTED = "user_input.requested"
    USER_INPUT_ANSWERED = "user_input.answered"
    CHILD_RUN_REQUESTED = "child.run.requested"
    CHILD_RUN_COMPLETED = "child.run.completed"
    MESSAGE_DELTA = "message.delta"
    PROGRESS_DELTA = "progress.delta"


@dataclass(frozen=True, slots=True, kw_only=True)
class EventEnvelope:
    event_id: str
    run_id: str
    occurred_at: str
    event_type: str
    payload_type: str
    durability: EventDurability
    payload: Mapping[str, Any] = field(default_factory=dict)
    sequence: int | None = None
    step_id: str | None = None
    model_call_id: str | None = None
    invocation_id: str | None = None
    causation_id: str | None = None
    correlation_id: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.event_id, "event_id")
        require_non_empty_str(self.run_id, "run_id")
        validate_utc_timestamp(self.occurred_at, "occurred_at")
        require_non_empty_str(self.event_type, "event_type")
        require_non_empty_str(self.payload_type, "payload_type")
        if not isinstance(self.durability, EventDurability):
            raise ContractValidationError("durability must be an EventDurability")
        if self.durability is EventDurability.DURABLE_FACT:
            require_int(self.sequence, "sequence", minimum=1)
        elif self.sequence is not None:
            raise ContractValidationError("ephemeral events must not carry a sequence")
        for name in (
            "step_id",
            "model_call_id",
            "invocation_id",
            "causation_id",
            "correlation_id",
        ):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)
        payload = require_mapping(self.payload, "payload")
        assert_safe_public_payload(payload, label="event payload")
        object.__setattr__(self, "payload", freeze_json_object(payload, label="event payload"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "event_id": self.event_id,
            "run_id": self.run_id,
            "sequence": self.sequence,
            "occurred_at": self.occurred_at,
            "event_type": self.event_type,
            "payload_type": self.payload_type,
            "durability": self.durability.value,
            "step_id": self.step_id,
            "model_call_id": self.model_call_id,
            "invocation_id": self.invocation_id,
            "causation_id": self.causation_id,
            "correlation_id": self.correlation_id,
            "payload": to_jsonable(self.payload),
        }

    @classmethod
    def from_dict(cls, data: Any) -> EventEnvelope:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "event_id",
                "run_id",
                "sequence",
                "occurred_at",
                "event_type",
                "payload_type",
                "durability",
                "step_id",
                "model_call_id",
                "invocation_id",
                "causation_id",
                "correlation_id",
                "payload",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            event_id=data.get("event_id"),
            run_id=data.get("run_id"),
            sequence=require_optional_int(data.get("sequence"), "sequence", minimum=1),
            occurred_at=data.get("occurred_at"),
            event_type=data.get("event_type"),
            payload_type=data.get("payload_type"),
            durability=EventDurability(require_non_empty_str(data.get("durability"), "durability")),
            step_id=require_optional_str(data.get("step_id"), "step_id"),
            model_call_id=require_optional_str(data.get("model_call_id"), "model_call_id"),
            invocation_id=require_optional_str(data.get("invocation_id"), "invocation_id"),
            causation_id=require_optional_str(data.get("causation_id"), "causation_id"),
            correlation_id=require_optional_str(data.get("correlation_id"), "correlation_id"),
            payload=require_mapping(data.get("payload", {}), "payload"),
        )


#: Public projection of ``approval.review.*`` payload fields. The Journal keeps the
#: internal durable facts (evidence / review record) so recovery can reuse them; the
#: projected envelope only carries safe identifiers, versions and result codes.
_PUBLIC_REVIEW_EVENT_FIELDS: Mapping[str, frozenset[str]] = {
    EventType.APPROVAL_REVIEW_STARTED.value: frozenset(
        {
            "review_id",
            "invocation_id",
            "reviewer_id",
            "reviewer_version",
            "model_call_id",
            "policy_version",
            "reserved_input_tokens",
            "reserved_output_tokens",
            "estimator_version",
        }
    ),
    EventType.APPROVAL_REVIEW_RESOLVED.value: frozenset(
        {
            "review_id",
            "invocation_id",
            "reviewer_id",
            "reviewer_version",
            "elapsed_ms",
        }
    ),
    EventType.APPROVAL_REVIEW_APPLIED.value: frozenset(
        {
            "review_id",
            "invocation_id",
            "reviewer_id",
            "reviewer_version",
            "model_call_id",
            "decision",
        }
    ),
}

#: Safe fields of an ``approval.requested`` review summary (never the free-text reason).
_PUBLIC_APPROVAL_REVIEW_FIELDS: frozenset[str] = frozenset(
    {"outcome", "reviewer_id", "reviewer_version", "reviewed_at"}
)

#: Public projection of ``model.*`` payload fields. Internal evidence (request /
#: message hashes, cache keys, snapshot hashes, context budget, source versions),
#: provider-reported raw usage, cost and reasoning counters stay in the Journal.
_PUBLIC_MODEL_EVENT_FIELDS: Mapping[str, frozenset[str]] = {
    EventType.MODEL_STARTED.value: frozenset({"model_call_id", "call_kind", "attempt"}),
    EventType.MODEL_COMPLETED.value: frozenset(
        {
            "model_call_id",
            "call_kind",
            "attempt",
            "decision",
            "finish_reason",
            "latency_ms",
            "first_token_latency_ms",
            "usage_source",
            "usage_complete",
            "usage",
        }
    ),
    EventType.MODEL_FAILED.value: frozenset(
        {
            "model_call_id",
            "call_kind",
            "attempt",
            "error_code",
            "usage_source",
            "usage_complete",
            "usage",
        }
    ),
}

#: Public usage counters (``ModelUsage.to_public_dict`` shape); no provider payload
#: names, cost or reasoning token counts. Only actually reported counters are kept,
#: matching ``ModelUsage.to_public_dict`` (unknown values are omitted, not null).
_PUBLIC_MODEL_USAGE_FIELDS: tuple[str, ...] = (
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "cache_miss_tokens",
)

_PUBLIC_EVENT_FIELDS: Mapping[str, frozenset[str]] = {
    **_PUBLIC_REVIEW_EVENT_FIELDS,
    **_PUBLIC_MODEL_EVENT_FIELDS,
}


def public_event(event: EventEnvelope) -> EventEnvelope:
    """Return the public projection of one committed fact.

    Legacy and internal facts may carry reviewer free text or full evidence objects.
    Every outbound event surface (SSE, event pages, application events) must project
    through this function; authorized approval-detail reads use
    ``approval_projection`` instead.
    """

    if event.event_type == EventType.APPROVAL_REQUESTED.value:
        payload = dict(event.payload)
        review = payload.get("review")
        if isinstance(review, Mapping):
            payload["review"] = {
                key: review[key] for key in _PUBLIC_APPROVAL_REVIEW_FIELDS if key in review
            }
            return replace(event, payload=payload)
        return event
    allowed = _PUBLIC_EVENT_FIELDS.get(event.event_type)
    if allowed is None:
        return event
    payload = {key: value for key, value in event.payload.items() if key in allowed}
    if "usage" in payload and isinstance(payload["usage"], Mapping):
        usage = payload["usage"]
        payload["usage"] = {
            key: usage[key]
            for key in _PUBLIC_MODEL_USAGE_FIELDS
            if key in usage and usage[key] is not None
        }
    return replace(event, payload=payload)
