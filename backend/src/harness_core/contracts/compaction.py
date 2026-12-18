"""Versioned contracts for context compaction operations and their public events.

一次 Compaction Operation 的稳定身份由 ``operation_id`` 表达；公开事件只携带
白名单字段（策略、阶段、估算 Token、耗时、错误码），绝不携带摘要正文、
transcript 原文、entry refs 明文或 provider payload。See ADR-0026.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .codec import (
    CURRENT_SCHEMA_VERSION,
    ContractValidationError,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_optional_int,
    require_supported_version,
)
from .events import EventType, assert_safe_public_payload

COMPACTION_OPERATION_ID_PREFIX = "cmp"

COMPACTION_PAYLOAD_FIELDS = frozenset(
    {
        "operation_id",
        "strategy",
        "phase",
        "ordinal",
        "summary_version",
        "estimated_tokens_before",
        "estimated_tokens_after",
        "entry_count",
        "duration_ms",
        "error_code",
        "model_call_id",
    }
)

_COMPACTION_OPERATION_FIELDS = frozenset(
    {
        "schema_version",
        "operation_id",
        "run_id",
        "strategy",
        "ordinal",
        "trigger_ref",
        "summary_version",
    }
)


class CompactionStrategy(StrEnum):
    EXTRACTIVE = "extractive-v1"
    LLM_SUMMARY = "llm-summary-v1"


class CompactionPhase(StrEnum):
    PREPARING = "preparing"
    SUMMARIZING = "summarizing"


def compaction_operation_id(
    *,
    run_id: str,
    strategy: CompactionStrategy,
    trigger_ref: str,
) -> str:
    """Return the stable identity of one compaction operation.

    Identity = Run + strategy + 已提交的触发事实。重放或重复投影同一触发时
    ``operation_id`` 不变；``ordinal`` 只用于排序，不参与身份。
    """

    require_non_empty_str(run_id, "run_id")
    require_non_empty_str(trigger_ref, "trigger_ref")
    if not isinstance(strategy, CompactionStrategy):
        raise ContractValidationError("strategy must be a CompactionStrategy")
    return f"{COMPACTION_OPERATION_ID_PREFIX}:{run_id}:{strategy.value}:{trigger_ref}"


@dataclass(frozen=True, slots=True, kw_only=True)
class CompactionOperation:
    """Stable identity and declared scope of one context compaction."""

    operation_id: str
    run_id: str
    strategy: CompactionStrategy
    ordinal: int
    trigger_ref: str
    summary_version: int | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.operation_id, "operation_id")
        require_non_empty_str(self.run_id, "run_id")
        require_non_empty_str(self.trigger_ref, "trigger_ref")
        if not isinstance(self.strategy, CompactionStrategy):
            raise ContractValidationError("strategy must be a CompactionStrategy")
        require_int(self.ordinal, "ordinal", minimum=1)
        require_optional_int(self.summary_version, "summary_version", minimum=1)
        if self.strategy is CompactionStrategy.LLM_SUMMARY and self.summary_version is None:
            raise ContractValidationError("llm-summary-v1 requires summary_version")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "operation_id": self.operation_id,
            "run_id": self.run_id,
            "strategy": self.strategy.value,
            "ordinal": self.ordinal,
            "trigger_ref": self.trigger_ref,
            "summary_version": self.summary_version,
        }

    @classmethod
    def from_dict(cls, data: Any) -> CompactionOperation:
        values = require_mapping(data, "compaction_operation")
        reject_unknown_fields(values, _COMPACTION_OPERATION_FIELDS)
        operation_id = require_non_empty_str(values.get("operation_id"), "operation_id")
        run_id = require_non_empty_str(values.get("run_id"), "run_id")
        trigger_ref = require_non_empty_str(values.get("trigger_ref"), "trigger_ref")
        ordinal = require_int(values.get("ordinal"), "ordinal", minimum=1)
        strategy = CompactionStrategy(require_non_empty_str(values.get("strategy"), "strategy"))
        return cls(
            schema_version=values.get("schema_version", CURRENT_SCHEMA_VERSION),
            operation_id=operation_id,
            run_id=run_id,
            strategy=strategy,
            ordinal=ordinal,
            trigger_ref=trigger_ref,
            summary_version=require_optional_int(
                values.get("summary_version"), "summary_version", minimum=1
            ),
        )


def compaction_started_payload(
    operation: CompactionOperation,
    *,
    estimated_tokens_before: int | None = None,
    entry_count: int | None = None,
) -> dict[str, Any]:
    return _operation_payload(
        operation,
        phase=CompactionPhase.PREPARING,
        estimated_tokens_before=estimated_tokens_before,
        entry_count=entry_count,
    )


def compaction_progress_payload(
    operation: CompactionOperation,
    *,
    model_call_id: str | None = None,
    estimated_tokens_before: int | None = None,
    entry_count: int | None = None,
) -> dict[str, Any]:
    payload = _operation_payload(
        operation,
        phase=CompactionPhase.SUMMARIZING,
        estimated_tokens_before=estimated_tokens_before,
        entry_count=entry_count,
    )
    if model_call_id is not None:
        payload["model_call_id"] = require_non_empty_str(model_call_id, "model_call_id")
    return payload


def compaction_completed_payload(
    operation: CompactionOperation,
    *,
    estimated_tokens_before: int | None = None,
    estimated_tokens_after: int | None = None,
    duration_ms: int | None = None,
    entry_count: int | None = None,
    model_call_id: str | None = None,
    summary_version: int | None = None,
) -> dict[str, Any]:
    payload = _operation_payload(operation, phase=None)
    _put_optional_int(payload, "estimated_tokens_before", estimated_tokens_before)
    _put_optional_int(payload, "estimated_tokens_after", estimated_tokens_after)
    _put_optional_int(payload, "duration_ms", duration_ms)
    _put_optional_int(payload, "entry_count", entry_count)
    _put_optional_int(payload, "summary_version", summary_version)
    if model_call_id is not None:
        payload["model_call_id"] = require_non_empty_str(model_call_id, "model_call_id")
    return payload


def compaction_failed_payload(
    operation: CompactionOperation,
    *,
    error_code: str,
    duration_ms: int | None = None,
    entry_count: int | None = None,
    model_call_id: str | None = None,
) -> dict[str, Any]:
    payload = _operation_payload(operation, phase=None)
    payload["error_code"] = require_non_empty_str(error_code, "error_code")
    _put_optional_int(payload, "duration_ms", duration_ms)
    _put_optional_int(payload, "entry_count", entry_count)
    if model_call_id is not None:
        payload["model_call_id"] = require_non_empty_str(model_call_id, "model_call_id")
    return payload


def validate_compaction_payload(
    event_type: EventType | str,
    payload: Mapping[str, Any],
) -> None:
    """Enforce the public compaction payload whitelist and per-event shape."""

    if not isinstance(event_type, EventType):
        event_type = EventType(require_non_empty_str(event_type, "event_type"))
    values = require_mapping(payload, "compaction payload")
    reject_unknown_fields(values, COMPACTION_PAYLOAD_FIELDS)
    assert_safe_public_payload(values, label="compaction payload")
    required = _REQUIRED_FIELDS.get(event_type)
    if required is None:
        raise ContractValidationError(f"not a compaction event type: {event_type.value}")
    missing = sorted(set(required) - set(values))
    if missing:
        raise ContractValidationError(f"missing compaction payload fields: {', '.join(missing)}")
    require_non_empty_str(values.get("operation_id"), "operation_id")
    CompactionStrategy(require_non_empty_str(values.get("strategy"), "strategy"))
    require_int(values.get("ordinal"), "ordinal", minimum=1)
    phase = values.get("phase")
    if phase is not None:
        phase = CompactionPhase(require_non_empty_str(phase, "phase"))
        expected = _PHASE_BY_EVENT[event_type]
        if expected is not None and phase is not expected:
            raise ContractValidationError(
                f"{event_type.value} requires phase {expected.value}, got {phase.value}"
            )
    else:
        expected = _PHASE_BY_EVENT[event_type]
        if expected is not None:
            raise ContractValidationError(f"{event_type.value} requires phase {expected.value}")
    for name in ("estimated_tokens_before", "estimated_tokens_after"):
        value = values.get(name)
        if value is not None:
            require_int(value, name, minimum=0)
    summary_version = values.get("summary_version")
    if summary_version is not None:
        require_int(summary_version, "summary_version", minimum=1)
    for name in ("entry_count", "duration_ms"):
        value = values.get(name)
        if value is not None:
            require_int(value, name, minimum=0)
    model_call_id = values.get("model_call_id")
    if model_call_id is not None:
        require_non_empty_str(model_call_id, "model_call_id")
    error_code = values.get("error_code")
    if error_code is not None:
        require_non_empty_str(error_code, "error_code")


def _operation_payload(
    operation: CompactionOperation,
    *,
    phase: CompactionPhase | None,
    estimated_tokens_before: int | None = None,
    entry_count: int | None = None,
) -> dict[str, Any]:
    if not isinstance(operation, CompactionOperation):
        raise ContractValidationError("operation must be a CompactionOperation")
    payload: dict[str, Any] = {
        "operation_id": operation.operation_id,
        "strategy": operation.strategy.value,
        "ordinal": operation.ordinal,
    }
    if phase is not None:
        payload["phase"] = phase.value
    _put_optional_int(payload, "estimated_tokens_before", estimated_tokens_before)
    _put_optional_int(payload, "entry_count", entry_count)
    _put_optional_int(payload, "summary_version", operation.summary_version)
    return payload


def _put_optional_int(payload: dict[str, Any], name: str, value: int | None) -> None:
    if value is not None:
        payload[name] = require_int(value, name, minimum=0)


_REQUIRED_FIELDS: dict[EventType, tuple[str, ...]] = {
    EventType.CONTEXT_COMPACTION_STARTED: ("operation_id", "strategy", "phase", "ordinal"),
    EventType.CONTEXT_COMPACTION_PROGRESS: ("operation_id", "strategy", "phase", "ordinal"),
    EventType.CONTEXT_COMPACTION_COMPLETED: ("operation_id", "strategy", "ordinal"),
    EventType.CONTEXT_COMPACTION_FAILED: (
        "operation_id",
        "strategy",
        "ordinal",
        "error_code",
    ),
}

_PHASE_BY_EVENT: dict[EventType, CompactionPhase | None] = {
    EventType.CONTEXT_COMPACTION_STARTED: CompactionPhase.PREPARING,
    EventType.CONTEXT_COMPACTION_PROGRESS: CompactionPhase.SUMMARIZING,
    EventType.CONTEXT_COMPACTION_COMPLETED: None,
    EventType.CONTEXT_COMPACTION_FAILED: None,
}


__all__ = [
    "COMPACTION_OPERATION_ID_PREFIX",
    "COMPACTION_PAYLOAD_FIELDS",
    "CompactionOperation",
    "CompactionPhase",
    "CompactionStrategy",
    "compaction_completed_payload",
    "compaction_failed_payload",
    "compaction_operation_id",
    "compaction_progress_payload",
    "compaction_started_payload",
    "validate_compaction_payload",
]
