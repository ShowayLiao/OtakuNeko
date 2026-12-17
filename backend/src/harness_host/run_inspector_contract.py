"""Run Inspector v1 wire DTO、安全事件投影与 Health 词汇。

本模块只包含纯函数与不可变数据：不读 Journal、不接触 Runtime、不输出原始
provider payload。任何进入 Trace 的值都必须先通过这里的白名单投影；未知事件
只保留 ``unmapped`` 占位，不得把自由文本、对话、工具参数或异常栈带入 wire。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from harness_core.contracts.application_events import safe_run_error_code
from harness_core.contracts.events import EventEnvelope, EventType
from harness_core.contracts.execution import RunStatus
from harness_core.events.projector import MODEL_CALL_KINDS

SCHEMA_VERSION = "1.0"
DURABILITY_FACT = "durable_fact"
UNMAPPED_EVENT_TYPE = "unmapped"

#: Operation execution-state vocabulary (``TraceOperation.execution_state``).
#: RunSummary.execution_state carries the Journal ``RunStatus`` value instead.
EXECUTION_STATES = frozenset(
    {
        "unknown",
        "intent_recorded",
        "started",
        "waiting",
        "completed",
        "failed",
        "cancelled",
        "timed_out",
        "rejected",
        "resolved",
        "interrupted",
        "unknown_outcome",
    }
)

#: Journal ``RunStatus`` vocabulary returned verbatim in
#: ``RunSummary.execution_state`` and accepted by the runs ``state`` filter.
RUN_EXECUTION_STATES = frozenset(status.value for status in RunStatus)

OPERATION_KINDS = frozenset(
    {
        "run",
        "context",
        "compaction",
        "model",
        "tool",
        "hook",
        "approval_wait",
        "user_input_wait",
        "child_wait",
        "pause_wait",
        "reconciliation_wait",
    }
)

RELATION_KINDS = frozenset(
    {
        "caused",
        "contains",
        "context_input",
        "model_proposed",
        "reviewed",
        "requested_wait",
        "resolved_wait",
        "reconciles",
        "resumes",
        "continues",
        "child_of",
        "exchange",
    }
)

TIMING_BASES = frozenset({"committed_lifecycle", "step_lifecycle", "measured_boundary", "unknown"})

HEALTH_CODES = frozenset(
    {
        "sequence_gap",
        "conflicting_duplicate",
        "missing_terminal",
        "incomplete_operation",
        "unresolved_relation",
        "retained_history_partial",
        "unsupported_event",
        "capture_failed",
        "capture_unavailable",
        "clock_skew",
        "observation_stale",
        "unknown_effect",
    }
)

_ERROR_CODES = frozenset(
    {
        "sequence_gap",
        "conflicting_duplicate",
        "missing_terminal",
        "capture_failed",
    }
)

USAGE_KEYS = frozenset(
    {
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "cache_miss_tokens",
        "reasoning_tokens",
        "cost_usd_micros",
    }
)

# provider 原生 usage 只暴露 token/reasoning 计数。Adapter 已把 provider 的嵌套
# details 展平为 dotted key；投影仍同时接受嵌套写法并再次展平，避免形状差异成为
# 绕过白名单的路径。成本、错误体、请求头、响应文本永远不在这个集合里。
PROVIDER_USAGE_KEYS = frozenset(
    {
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "prompt_tokens_details.cached_tokens",
        "prompt_tokens_details.cache_write_tokens",
        "prompt_tokens_details.cache_miss_tokens",
        "prompt_cache_hit_tokens",
        "prompt_cache_miss_tokens",
        "completion_tokens_details.reasoning_tokens",
    }
)

# 同一 model_call_id 的重试序号有界；越界或非整数一律不投影。
_MAX_MODEL_ATTEMPT = 1_000

# WEB-P4：Inspector 允许出现的 web 事实字段与其边界；检索原文/URL/查询永不投影。
WEB_FACT_KEYS = (
    "source_count",
    "truncated",
    "read_back",
    "artifact_ref",
    "source_ids",
    "domains",
)
_MAX_WEB_FACT_TEXT = 2_048
_MAX_WEB_FACT_LIST = 8
_MAX_WEB_FACT_ENTRY = 128

# 每种事件允许出现在 ``TraceEvent.data`` 的字段。白名单之外一律丢弃：
# final answer、问题正文、工具参数/输出、审批说明、reviewer evidence 等都是
# 明确禁止的自由文本。
_SAFE_EVENT_FIELDS: dict[EventType, frozenset[str]] = {
    EventType.RUN_STARTED: frozenset({"status"}),
    EventType.RUN_COMPLETED: frozenset({"status", "error_code", "final_answer_truncated"}),
    EventType.RUN_FAILED: frozenset({"status", "error_code", "final_answer_truncated"}),
    EventType.RUN_CANCELLED: frozenset({"status", "error_code", "final_answer_truncated"}),
    EventType.RUN_TIMED_OUT: frozenset({"status", "error_code", "final_answer_truncated"}),
    EventType.RUN_INTERRUPTED: frozenset({"status", "reason_code"}),
    EventType.RUN_RECOVERING: frozenset({"status", "reason_code"}),
    EventType.RUN_RESUMED: frozenset({"status", "reason_code"}),
    EventType.RUN_PAUSED: frozenset(
        {"status", "pause_ref", "reason_code", "extension_id", "extension_version"}
    ),
    EventType.RUN_CONTINUED: frozenset(
        {"continuation_index", "extension_id", "extension_version", "reason_code"}
    ),
    EventType.MODEL_STARTED: frozenset(
        {
            "model_call_id",
            "call_kind",
            "attempt",
            "context_snapshot_ref",
            "context_snapshot_hash",
            "compaction_count",
            "context_budget",
            "context_source_versions",
            "provider_id",
            "model_id",
        }
    ),
    EventType.MODEL_COMPLETED: frozenset(
        {
            "model_call_id",
            "call_kind",
            "attempt",
            "decision_kind",
            "finish_reason",
            "usage",
            "provider_usage",
            "latency_ms",
            "first_token_latency_ms",
            "provider_id",
            "model_id",
            "usage_source",
            "usage_complete",
        }
    ),
    EventType.MODEL_FAILED: frozenset(
        {
            "model_call_id",
            "call_kind",
            "attempt",
            "error_code",
            "usage",
            "provider_usage",
            "usage_source",
            "usage_complete",
            "context_snapshot_ref",
        }
    ),
    EventType.TOOL_INTENT: frozenset({"invocation_id", "capability_id", "action_id"}),
    EventType.TOOL_COMPLETED: frozenset(
        {
            "invocation_id",
            "status",
            "latency_ms",
            "output_digest",
            "capability_id",
            "action_id",
            "error_category",
            "error_code",
            "web_facts",
        }
    ),
    EventType.TOOL_FAILED: frozenset(
        {
            "invocation_id",
            "status",
            "latency_ms",
            "output_digest",
            "capability_id",
            "action_id",
            "error_category",
            "error_code",
        }
    ),
    EventType.TOOL_UNKNOWN_OUTCOME: frozenset(
        {
            "invocation_id",
            "status",
            "latency_ms",
            "output_digest",
            "capability_id",
            "action_id",
            "error_category",
            "error_code",
        }
    ),
    EventType.TOOL_RECONCILED: frozenset(
        {
            "invocation_id",
            "outcome",
            "source",
            "command_id",
            "command_digest",
            "actor_principal_id",
            "output_digest",
        }
    ),
    EventType.APPROVAL_REQUESTED: frozenset(
        {"approval_id", "invocation_id", "capability_id", "action_id", "expires_at"}
    ),
    EventType.APPROVAL_RESOLVED: frozenset({"approval_id", "invocation_id", "status"}),
    EventType.APPROVAL_REVIEW_STARTED: frozenset(
        {
            "review_id",
            "invocation_id",
            "reviewer_id",
            "reviewer_version",
            "policy_version",
            "reserved_input_tokens",
            "reserved_output_tokens",
            "estimator_version",
            "model_call_id",
        }
    ),
    EventType.APPROVAL_REVIEW_RESOLVED: frozenset(
        {"review_id", "invocation_id", "reviewer_id", "reviewer_version", "elapsed_ms"}
    ),
    EventType.APPROVAL_REVIEW_APPLIED: frozenset(
        {"review_id", "invocation_id", "decision", "reviewer_id", "reviewer_version"}
    ),
    EventType.USER_INPUT_REQUESTED: frozenset(
        {"question_id", "invocation_id", "expires_at", "kind"}
    ),
    EventType.USER_INPUT_ANSWERED: frozenset({"question_id", "invocation_id", "kind", "status"}),
    EventType.CONTEXT_COMPACTION_STARTED: frozenset(
        {
            "operation_id",
            "strategy",
            "ordinal",
            "phase",
            "estimated_tokens_before",
            "entry_count",
            "summary_version",
        }
    ),
    EventType.CONTEXT_COMPACTION_PROGRESS: frozenset(
        {
            "operation_id",
            "strategy",
            "ordinal",
            "phase",
            "estimated_tokens_before",
            "entry_count",
            "summary_version",
            "model_call_id",
        }
    ),
    EventType.CONTEXT_COMPACTION_COMPLETED: frozenset(
        {
            "operation_id",
            "strategy",
            "ordinal",
            "estimated_tokens_before",
            "estimated_tokens_after",
            "duration_ms",
            "entry_count",
            "summary_version",
            "model_call_id",
        }
    ),
    EventType.CONTEXT_COMPACTION_FAILED: frozenset(
        {
            "operation_id",
            "strategy",
            "ordinal",
            "error_code",
            "duration_ms",
            "entry_count",
            "model_call_id",
        }
    ),
}

_SAFE_TOP_LEVEL_FIELDS = frozenset(
    {
        "status",
        "error_code",
        "reason_code",
        "final_answer_truncated",
        "model_call_id",
        "context_snapshot_ref",
        "context_snapshot_hash",
        "compaction_count",
        "provider_id",
        "model_id",
        "finish_reason",
        "latency_ms",
        "first_token_latency_ms",
        "usage_source",
        "usage_complete",
        "invocation_id",
        "capability_id",
        "action_id",
        "output_digest",
        "error_category",
        "outcome",
        "source",
        "command_id",
        "command_digest",
        "actor_principal_id",
        "approval_id",
        "review_id",
        "reviewer_id",
        "reviewer_version",
        "policy_version",
        "elapsed_ms",
        "reserved_input_tokens",
        "reserved_output_tokens",
        "estimator_version",
        "question_id",
        "kind",
        "expires_at",
        "pause_ref",
        "extension_id",
        "extension_version",
        "continuation_index",
        "operation_id",
        "strategy",
        "ordinal",
        "phase",
        "estimated_tokens_before",
        "estimated_tokens_after",
        "entry_count",
        "summary_version",
        "duration_ms",
    }
)


def _scalar(value: object) -> str | int | bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return value
    return None


def _safe_usage(value: object) -> dict[str, int] | None:
    if not isinstance(value, Mapping):
        return None
    safe = {
        key: value[key]
        for key in USAGE_KEYS
        if isinstance(value.get(key), int)
        and not isinstance(value.get(key), bool)
        and value[key] >= 0
    }
    return safe or None


def safe_model_call_kind(value: object) -> str | None:
    """Only the projector's bounded call-kind enum may reach the wire."""

    if isinstance(value, str) and value in MODEL_CALL_KINDS:
        return value
    return None


def safe_model_attempt(value: object) -> int | None:
    """Retry ordinal of one model call: bounded positive integer or nothing."""

    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= _MAX_MODEL_ATTEMPT:
        return value
    return None


def _flatten_provider_usage(
    value: Mapping[str, object], prefix: str, depth: int, out: dict[str, int]
) -> None:
    if depth > 2:
        return
    for raw_key, item in value.items():
        key = f"{prefix}{raw_key}"
        if isinstance(item, Mapping):
            _flatten_provider_usage(item, f"{key}.", depth + 1, out)
            continue
        if key not in PROVIDER_USAGE_KEYS:
            continue
        if isinstance(item, int) and not isinstance(item, bool) and item >= 0:
            out[key] = item


def safe_provider_usage(value: object) -> dict[str, int] | None:
    """Project provider usage onto the token-only allowlist.

    Returns a flat ``dotted.path -> count`` mapping, or ``None`` when nothing is
    publishable. Non-whitelisted keys, non-integer values, negative counts and
    free text are dropped; cost, payload, headers and error bodies never pass.
    """

    if not isinstance(value, Mapping):
        return None
    safe: dict[str, int] = {}
    _flatten_provider_usage(value, "", 0, safe)
    return dict(sorted(safe.items())) or None


def event_provider_usage(payload: Mapping[str, object]) -> dict[str, int] | None:
    """Read provider usage nested under ``usage`` (or directly on the payload)."""

    candidate = payload.get("provider_usage")
    if not isinstance(candidate, Mapping):
        usage = payload.get("usage")
        candidate = usage.get("provider_usage") if isinstance(usage, Mapping) else None
    return safe_provider_usage(candidate)


def safe_web_facts(value: object) -> dict[str, object]:
    """Whitelist the bounded web facts one tool event may expose (``WEB-P4``).

    The Inspector may know how many sources one web call committed and their
    domains, truncation/read-back flags and artifact ref — never the query, the
    full URL, the page body or any model-authored text.
    """

    if not isinstance(value, Mapping):
        return {}
    facts: dict[str, object] = {}
    for key in WEB_FACT_KEYS:
        item = value.get(key)
        is_small_int = isinstance(item, int) and not isinstance(item, bool) and item >= 0
        is_short_text = isinstance(item, str) and bool(item) and len(item) <= _MAX_WEB_FACT_TEXT
        if isinstance(item, bool) or is_small_int or is_short_text:
            facts[key] = item
        elif (
            isinstance(item, Sequence)
            and not isinstance(item, (str, bytes))
            and 0 < len(item) <= _MAX_WEB_FACT_LIST
        ):
            entries = [
                entry
                for entry in item
                if isinstance(entry, str) and 0 < len(entry) <= _MAX_WEB_FACT_ENTRY
            ]
            if len(entries) == len(item):
                facts[key] = entries
    return facts


def safe_event_data(envelope: EventEnvelope) -> dict[str, object]:
    """Return the wire-safe subset of one durable event's payload."""

    payload = envelope.payload
    try:
        event_type = EventType(envelope.event_type)
    except ValueError:
        return {}
    keys = _SAFE_EVENT_FIELDS.get(event_type)
    if keys is None:
        return {}
    data: dict[str, object] = {}
    for key in sorted(keys, key=str):
        if key == "decision_kind":
            decision = payload.get("decision")
            scalar: object = None
            if isinstance(decision, str):
                scalar = decision or None
            elif isinstance(decision, Mapping):
                scalar = _scalar(decision.get("kind"))
            if isinstance(scalar, str) and scalar:
                data["decision_kind"] = scalar
            continue
        if key == "usage":
            usage = _safe_usage(payload.get("usage"))
            if usage is not None:
                data["usage"] = usage
            continue
        if key == "provider_usage":
            provider_usage = event_provider_usage(payload)
            if provider_usage is not None:
                data["provider_usage"] = provider_usage
            continue
        if key == "call_kind":
            call_kind = safe_model_call_kind(payload.get("call_kind"))
            if call_kind is not None:
                data["call_kind"] = call_kind
            continue
        if key == "attempt":
            attempt = safe_model_attempt(payload.get("attempt"))
            if attempt is not None:
                data["attempt"] = attempt
            continue
        if key == "web_facts":
            facts = safe_web_facts(payload.get("web_facts"))
            if facts:
                data["web_facts"] = facts
            continue
        if key not in _SAFE_TOP_LEVEL_FIELDS or key not in payload:
            continue
        if key in ("error_code", "reason_code"):
            raw_code = payload[key]
            safe_code = safe_run_error_code(raw_code) if isinstance(raw_code, str) else None
            if safe_code is not None:
                data[key] = safe_code
            continue
        scalar = _scalar(payload[key])
        if scalar is not None:
            data[key] = scalar
    return data


def event_ids(envelope: EventEnvelope) -> dict[str, str]:
    """Stable ID projection: only domain IDs and explicit correlations."""

    ids: dict[str, str] = {}
    for name in ("causation_id", "correlation_id", "step_id", "model_call_id", "invocation_id"):
        value = getattr(envelope, name)
        if value:
            ids[name] = str(value)
    payload = envelope.payload
    for key in (
        "approval_id",
        "question_id",
        "review_id",
        "operation_id",
        "pause_ref",
        "child_run_id",
    ):
        value = payload.get(key)
        if isinstance(value, str) and value:
            ids[key] = value
    return ids


def event_type_for_wire(envelope: EventEnvelope) -> str:
    try:
        event_type = EventType(envelope.event_type)
    except ValueError:
        return UNMAPPED_EVENT_TYPE
    if event_type not in _SAFE_EVENT_FIELDS:
        return UNMAPPED_EVENT_TYPE
    return event_type.value


def operation_id(run_id: str, kind: str, domain_id: str) -> str:
    """Deterministic operation ID: Run + kind + stable domain ID."""

    return f"{kind}:{run_id}:{domain_id}"


@dataclass(frozen=True, slots=True)
class RunSummary:
    run_id: str
    session_id: str
    run_kind: str | None
    state_version: int
    execution_state: str
    created_at: str
    updated_at: str
    started_at: str | None
    ended_at: str | None
    last_durable_sequence: int
    safe_error_code: str | None
    usage: dict[str, object] | None
    evidence: tuple[dict[str, object], ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "session_id": self.session_id,
            "run_kind": self.run_kind,
            "state_version": self.state_version,
            "execution_state": self.execution_state,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "last_durable_sequence": self.last_durable_sequence,
            "safe_error_code": self.safe_error_code,
            "usage": self.usage,
            "evidence": [dict(item) for item in self.evidence],
        }


@dataclass(frozen=True, slots=True)
class TraceOperation:
    operation_id: str
    run_id: str
    kind: str
    role: str | None
    ids: dict[str, str]
    execution_state: str
    evidence: tuple[dict[str, object], ...]
    timing: dict[str, object]
    extension: dict[str, object] | None
    safe_code: str | None
    facts: dict[str, object] | None
    payload_slots: tuple[str | PayloadDescriptor, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "operation_id": self.operation_id,
            "run_id": self.run_id,
            "kind": self.kind,
            "role": self.role,
            "ids": dict(self.ids),
            "execution_state": self.execution_state,
            "evidence": [dict(item) for item in self.evidence],
            "timing": dict(self.timing),
            "extension": None if self.extension is None else dict(self.extension),
            "safe_code": self.safe_code,
            "facts": None if self.facts is None else dict(self.facts),
            "payload_slots": [
                slot.to_dict() if isinstance(slot, PayloadDescriptor) else slot
                for slot in self.payload_slots
            ],
        }


@dataclass(frozen=True, slots=True)
class TraceRelation:
    relation_id: str
    run_id: str
    from_operation_id: str
    to_operation_id: str
    kind: str
    evidence: tuple[dict[str, object], ...]
    occurred_at: str | None = None
    message_phase: str | None = None
    boundary: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "relation_id": self.relation_id,
            "run_id": self.run_id,
            "from_operation_id": self.from_operation_id,
            "to_operation_id": self.to_operation_id,
            "kind": self.kind,
            "evidence": [dict(item) for item in self.evidence],
            "occurred_at": self.occurred_at,
            "message_phase": self.message_phase,
            "boundary": self.boundary,
        }


@dataclass(frozen=True, slots=True)
class TraceEvent:
    event_id: str
    run_id: str
    sequence: str
    occurred_at: str
    event_type: str
    source_schema_version: str
    ids: dict[str, str]
    data: dict[str, object]
    durability: str = DURABILITY_FACT

    def to_dict(self) -> dict[str, object]:
        return {
            "event_id": self.event_id,
            "run_id": self.run_id,
            "sequence": self.sequence,
            "occurred_at": self.occurred_at,
            "event_type": self.event_type,
            "source_schema_version": self.source_schema_version,
            "ids": dict(self.ids),
            "data": dict(self.data),
            "durability": self.durability,
        }


@dataclass(frozen=True, slots=True)
class PayloadDescriptor:
    slot_id: str
    run_id: str
    operation_id: str
    kind: str
    boundary: str
    capture_state: str
    quality: Mapping[str, bool | None]
    captured_at: str | None = None
    expires_at: str | None = None
    safe_code: str | None = None
    byte_count: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "slot_id": self.slot_id,
            "run_id": self.run_id,
            "operation_id": self.operation_id,
            "kind": self.kind,
            "boundary": self.boundary,
            "capture_state": self.capture_state,
            "quality": dict(self.quality),
            "captured_at": self.captured_at,
            "expires_at": self.expires_at,
            "safe_code": self.safe_code,
            "byte_count": self.byte_count,
        }


@dataclass(frozen=True, slots=True)
class TraceIssue:
    code: str
    severity: str
    evidence: tuple[dict[str, object], ...]
    range: dict[str, object] | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity,
            "range": None if self.range is None else dict(self.range),
            "evidence": [dict(item) for item in self.evidence],
        }


@dataclass(frozen=True, slots=True)
class TraceHealth:
    run_id: str
    through_sequence: int
    checked_at: str
    phase: str
    coverage: str
    checked_range: dict[str, object]
    issues: tuple[TraceIssue, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "through_sequence": self.through_sequence,
            "checked_at": self.checked_at,
            "phase": self.phase,
            "coverage": self.coverage,
            "checked_range": dict(self.checked_range),
            "issues": [issue.to_dict() for issue in self.issues],
        }


@dataclass(frozen=True, slots=True)
class ReplayCursor:
    token: str
    run_id: str
    after_sequence: int
    schema_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict[str, object]:
        return {
            "token": self.token,
            "run_id": self.run_id,
            "after_sequence": self.after_sequence,
            "schema_version": self.schema_version,
        }


def health_phase(issues: tuple[TraceIssue, ...]) -> str:
    if any(issue.code in _ERROR_CODES for issue in issues):
        return "incomplete"
    if any(issue.severity == "warning" for issue in issues):
        return "degraded"
    return "ok"


def safe_error(value: str | None) -> str | None:
    return safe_run_error_code(value)


__all__ = [
    "DURABILITY_FACT",
    "EXECUTION_STATES",
    "HEALTH_CODES",
    "OPERATION_KINDS",
    "PROVIDER_USAGE_KEYS",
    "RELATION_KINDS",
    "RUN_EXECUTION_STATES",
    "ReplayCursor",
    "RunSummary",
    "TIMING_BASES",
    "TraceEvent",
    "TraceHealth",
    "TraceIssue",
    "TraceOperation",
    "TraceRelation",
    "UNMAPPED_EVENT_TYPE",
    "event_ids",
    "event_provider_usage",
    "event_type_for_wire",
    "health_phase",
    "operation_id",
    "safe_error",
    "safe_event_data",
    "safe_model_attempt",
    "safe_model_call_kind",
    "safe_provider_usage",
    "PayloadDescriptor",
    "SCHEMA_VERSION",
    "USAGE_KEYS",
]
