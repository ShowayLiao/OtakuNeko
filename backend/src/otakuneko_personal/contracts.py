from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID


def _require_utc(value: str, field: str) -> None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(parsed):
        raise ValueError(f"{field} must be UTC")


def _require_nonempty(value: str, field: str) -> None:
    if not value.strip():
        raise ValueError(f"{field} must not be empty")


def _normalize_json_object(value: Mapping[str, Any], field: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field} must be a JSON object")
    if any(not isinstance(key, str) for key in value):
        raise ValueError(f"{field} keys must be strings")
    return {key: _normalize_json_value(item, field) for key, item in value.items()}


def _normalize_json_value(value: Any, field: str) -> Any:
    if isinstance(value, Mapping):
        return _normalize_json_object(value, field)
    if isinstance(value, list | tuple):
        return [_normalize_json_value(item, field) for item in value]
    if value is None or isinstance(value, str | bool | int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    raise ValueError(f"{field} must contain JSON-compatible values")


@dataclass(frozen=True, slots=True)
class SourceRef:
    schema_version: str
    tenant_id: str
    source_ref_id: str
    subject_ref: str
    owner_service: str
    source_kind: str
    source_id: str
    source_version: str
    access_scope: str
    occurred_at: str | None
    observed_at: str
    source_updated_at: str | None
    audit_ref: str

    def __post_init__(self) -> None:
        if self.schema_version != "1.0":
            raise ValueError("unsupported SourceRef schema_version")
        for field in (
            "source_ref_id",
            "tenant_id",
            "subject_ref",
            "owner_service",
            "source_kind",
            "source_id",
            "source_version",
            "access_scope",
            "audit_ref",
        ):
            _require_nonempty(getattr(self, field), field)
        _require_utc(self.observed_at, "observed_at")
        if self.occurred_at is not None:
            _require_utc(self.occurred_at, "occurred_at")
        if self.source_updated_at is not None:
            _require_utc(self.source_updated_at, "source_updated_at")


@dataclass(frozen=True, slots=True)
class Evidence:
    schema_version: str
    evidence_id: str
    tenant_id: str
    subject_ref: str
    source_ref_id: str
    source_span_ref: str
    relation: Literal["support", "contradict", "context"]
    excerpt_or_digest: str
    valid_status: Literal["valid", "review_required", "invalidated"]
    version: int
    registered_at: str
    audit_ref: str

    def __post_init__(self) -> None:
        if self.schema_version != "1.0" or self.version < 1:
            raise ValueError("invalid Evidence schema or version")
        for field in (
            "evidence_id",
            "tenant_id",
            "subject_ref",
            "source_ref_id",
            "source_span_ref",
            "excerpt_or_digest",
            "audit_ref",
        ):
            _require_nonempty(getattr(self, field), field)
        _require_utc(self.registered_at, "registered_at")


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    schema_version: str
    memory_id: str
    tenant_id: str
    subject_ref: str
    type_id: str
    type_version: int
    payload: Mapping[str, Any]
    applicability: Mapping[str, Any]
    source_refs: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    verification_state: Literal["unverified", "user_confirmed", "review_required", "retracted"]
    status: Literal["active", "revoked", "superseded", "expired"]
    version: int
    created_at: str
    updated_at: str
    audit_ref: str
    assertion_origin: Literal["user_statement", "model_inference", "unclassified"] = "unclassified"
    validity: Mapping[str, Any] = dataclass_field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_refs", tuple(self.source_refs))
        object.__setattr__(self, "evidence_refs", tuple(self.evidence_refs))
        object.__setattr__(self, "validity", dict(self.validity))
        if self.schema_version != "1.0" or self.version < 1 or self.type_version < 1:
            raise ValueError("invalid MemoryRecord schema or version")
        if self.assertion_origin not in {"user_statement", "model_inference", "unclassified"}:
            raise ValueError("invalid MemoryRecord assertion origin")
        for field in ("memory_id", "tenant_id", "subject_ref", "type_id", "audit_ref"):
            _require_nonempty(getattr(self, field), field)
        _require_utc(self.created_at, "created_at")
        _require_utc(self.updated_at, "updated_at")


@dataclass(frozen=True, slots=True)
class MemoryChangeProposal:
    """Proposal data; trusted identity, authorization and audit context are injected separately."""

    schema_version: str
    operation: Literal["create", "update"]
    memory_id: str
    type_id: str
    type_version: int
    payload: Mapping[str, Any]
    source_refs: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    applicability: Mapping[str, Any]
    expected_version: int
    operation_key: str
    assertion_origin: Literal["user_statement", "model_inference"] = "model_inference"
    validity: Mapping[str, Any] = dataclass_field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_refs", tuple(self.source_refs))
        object.__setattr__(self, "evidence_refs", tuple(self.evidence_refs))
        try:
            memory_id = str(UUID(self.memory_id))
        except (AttributeError, TypeError, ValueError) as error:
            raise ValueError("memory_id must be a UUID") from error
        object.__setattr__(self, "memory_id", memory_id)
        object.__setattr__(self, "payload", _normalize_json_object(self.payload, "payload"))
        object.__setattr__(
            self, "applicability", _normalize_json_object(self.applicability, "applicability")
        )
        object.__setattr__(self, "validity", _normalize_json_object(self.validity, "validity"))
        if self.schema_version != "1.0" or self.expected_version < 0 or self.type_version < 1:
            raise ValueError("invalid MemoryChangeProposal schema or version")
        if self.assertion_origin not in {"user_statement", "model_inference"}:
            raise ValueError("invalid MemoryChangeProposal assertion origin")
        if not isinstance(self.validity, Mapping):
            raise ValueError("MemoryChangeProposal validity must be an object")
        for field in (
            "memory_id",
            "type_id",
            "operation_key",
        ):
            _require_nonempty(getattr(self, field), field)
        for field in ("valid_until", "fallback_valid_until"):
            value = self.validity.get(field)
            if value is not None:
                if not isinstance(value, str):
                    raise ValueError(f"{field} must be a UTC timestamp")
                _require_utc(value, field)
        basis = self.validity.get("validity_basis", "default")
        if basis not in {"user", "event", "model_inference", "default"}:
            raise ValueError("invalid MemoryChangeProposal validity basis")
        if basis == "event" and not self.validity.get("fallback_valid_until"):
            raise ValueError("event-based validity requires a fallback deadline")


@dataclass(frozen=True, slots=True)
class SourceVersionRef:
    source_ref_id: str
    source_version: str


@dataclass(frozen=True, slots=True)
class PersonalEventProgress:
    schema_version: str
    tenant_id: str
    subject_ref: str
    owner_service: str
    event_id: str
    source_kind: str
    source_id: str
    source_version: str
    outbox_sequence: int
    subject_sequence: int
    evidence_status: Literal[
        "registered",
        "not_applicable",
        "learning_disabled",
        "source_unavailable",
        "source_version_changed",
        "invalidated",
    ]
    evidence_id: str | None
    analysis_status: Literal["pending", "complete", "not_applicable"]
    consumed_at: str
    audit_ref: str
    event_status: Literal["consumed"] = "consumed"

    def __post_init__(self) -> None:
        if (
            self.schema_version != "1.0"
            or self.outbox_sequence < 1
            or self.subject_sequence < 1
            or self.event_status != "consumed"
        ):
            raise ValueError("invalid PersonalEventProgress schema or sequence")
        for field in (
            "tenant_id",
            "subject_ref",
            "owner_service",
            "event_id",
            "source_kind",
            "source_id",
            "source_version",
            "audit_ref",
        ):
            _require_nonempty(getattr(self, field), field)
        if self.evidence_id is not None:
            _require_nonempty(self.evidence_id, "evidence_id")
        if (self.evidence_status == "registered") != (self.evidence_id is not None):
            raise ValueError("registered evidence progress requires exactly one evidence id")
        if (self.evidence_id is None) != (self.analysis_status == "not_applicable"):
            raise ValueError("analysis progress requires registered evidence")
        _require_utc(self.consumed_at, "consumed_at")


@dataclass(frozen=True, slots=True)
class PersonalEventCursor:
    tenant_id: str
    subject_ref: str
    owner_service: str
    last_outbox_sequence: int
    last_subject_sequence: int
    last_event_id: str | None
    updated_at: str
    audit_ref: str

    def __post_init__(self) -> None:
        for field in ("tenant_id", "subject_ref", "owner_service", "audit_ref"):
            _require_nonempty(getattr(self, field), field)
        if self.last_event_id is not None:
            _require_nonempty(self.last_event_id, "last_event_id")
        if self.last_outbox_sequence < 0 or self.last_subject_sequence < 0:
            raise ValueError("PersonalEventCursor sequences must be non-negative")
        if (self.last_outbox_sequence == 0) != (self.last_subject_sequence == 0):
            raise ValueError("empty PersonalEventCursor must have both sequences at zero")
        if (self.last_event_id is None) != (self.last_outbox_sequence == 0):
            raise ValueError("PersonalEventCursor event id must match its empty position")
        _require_utc(self.updated_at, "updated_at")


@dataclass(frozen=True, slots=True)
class PersonalHistoryCursor:
    """Bounded history backfill position, independent of real-time ingestion.

    ``anchor_outbox_sequence`` freezes the outbox position at the moment history
    learning was authorized; only events at or below it may be backfilled.
    """

    tenant_id: str
    subject_ref: str
    owner_service: str
    anchor_outbox_sequence: int
    anchor_settings_version: int
    last_outbox_sequence: int
    last_subject_sequence: int
    last_event_id: str | None
    updated_at: str
    audit_ref: str

    def __post_init__(self) -> None:
        for field in ("tenant_id", "subject_ref", "owner_service", "audit_ref"):
            _require_nonempty(getattr(self, field), field)
        if self.last_event_id is not None:
            _require_nonempty(self.last_event_id, "last_event_id")
        if self.anchor_outbox_sequence < 0:
            raise ValueError("history anchor sequence must be non-negative")
        if self.anchor_settings_version < 1:
            raise ValueError("history anchor settings version must be positive")
        if self.last_outbox_sequence < 0 or self.last_subject_sequence < 0:
            raise ValueError("PersonalHistoryCursor sequences must be non-negative")
        if self.last_outbox_sequence > self.anchor_outbox_sequence:
            raise ValueError("history cursor cannot pass its anchor")
        if (self.last_outbox_sequence == 0) != (self.last_subject_sequence == 0):
            raise ValueError("empty PersonalHistoryCursor must have both sequences at zero")
        if (self.last_event_id is None) != (self.last_outbox_sequence == 0):
            raise ValueError("PersonalHistoryCursor event id must match its empty position")
        _require_utc(self.updated_at, "updated_at")


@dataclass(frozen=True, slots=True)
class EvidenceVersionRef:
    evidence_id: str
    version: int


@dataclass(frozen=True, slots=True)
class TrustedPersonalContext:
    """Identity and authorization asserted by the authenticated business host."""

    actor_ref: str
    tenant_id: str
    subject_ref: str
    authorization_ref: str
    authorization_version: int
    scopes: frozenset[str]
    audit_ref: str
    received_at: str
    delegation_ref: str | None = None

    def __post_init__(self) -> None:
        if self.authorization_version < 1:
            raise ValueError("authorization_version must be positive")
        for field in (
            "actor_ref",
            "tenant_id",
            "subject_ref",
            "authorization_ref",
            "audit_ref",
        ):
            _require_nonempty(getattr(self, field), field)
        _require_utc(self.received_at, "received_at")


@dataclass(frozen=True, slots=True)
class PersonalTask:
    schema_version: str
    task_id: str
    tenant_id: str
    subject_ref: str
    task_kind: str
    workflow_profile_ref: str
    workflow_profile_version: int
    trigger_source: Literal["user", "event", "schedule"]
    source_scope: tuple[SourceVersionRef, ...]
    exact_evidence_refs: tuple[EvidenceVersionRef, ...]
    authorization_ref: str
    authorization_version: int
    budget_snapshot: Mapping[str, Any]
    status: Literal[
        "queued",
        "waiting_authorization",
        "running",
        "waiting_run",
        "succeeded",
        "failed",
        "cancelled",
        "skipped",
    ]
    attempt: int
    receipt_refs: tuple[str, ...]
    linked_query_id: str | None
    linked_run_id: str | None
    result_ref: str | None
    version: int
    created_at: str
    updated_at: str
    audit_ref: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "source_scope",
            tuple(
                value if isinstance(value, SourceVersionRef) else SourceVersionRef(**value)
                for value in self.source_scope
            ),
        )
        object.__setattr__(
            self,
            "exact_evidence_refs",
            tuple(
                value if isinstance(value, EvidenceVersionRef) else EvidenceVersionRef(**value)
                for value in self.exact_evidence_refs
            ),
        )
        object.__setattr__(self, "receipt_refs", tuple(self.receipt_refs))
        if self.schema_version != "1.0" or self.version < 1 or self.attempt < 1:
            raise ValueError("invalid PersonalTask schema or version")
        if self.workflow_profile_version < 1 or self.authorization_version < 1:
            raise ValueError("workflow and authorization versions must be positive")
        for field in (
            "task_id",
            "tenant_id",
            "subject_ref",
            "task_kind",
            "workflow_profile_ref",
            "authorization_ref",
            "audit_ref",
        ):
            _require_nonempty(getattr(self, field), field)
        _require_utc(self.created_at, "created_at")
        _require_utc(self.updated_at, "updated_at")


# The v2 contract names this persisted orchestration object AnalysisTask.
AnalysisTask = PersonalTask


@dataclass(frozen=True, slots=True)
class OperationReceipt:
    schema_version: str
    receipt_id: str
    tenant_id: str
    subject_ref: str
    actor_ref: str
    authorization_ref: str
    authorization_version: int
    operation_key: str
    request_hash: str
    effect_id: str
    memory_id: str
    memory_version: int
    submission_status: Literal["committed"]
    submitted_at: str
    audit_ref: str
    evidence_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_refs", tuple(self.evidence_refs))
        if self.schema_version != "1.0" or self.memory_version < 1:
            raise ValueError("invalid OperationReceipt schema or version")
        for field in (
            "receipt_id",
            "tenant_id",
            "subject_ref",
            "actor_ref",
            "authorization_ref",
            "operation_key",
            "request_hash",
            "effect_id",
            "memory_id",
            "audit_ref",
        ):
            _require_nonempty(getattr(self, field), field)
        _require_utc(self.submitted_at, "submitted_at")


@dataclass(frozen=True, slots=True)
class ForgetConstraint:
    """Forget request value; trusted identity and audit fields are supplied by the host."""

    schema_version: str
    constraint_id: str
    target_kind: Literal["memory", "evidence", "source", "type"]
    target_id: str
    target_version: str
    scope: str
    operation_key: str
    version: int

    def __post_init__(self) -> None:
        if self.schema_version != "1.0" or self.version < 1:
            raise ValueError("invalid ForgetConstraint schema or version")
        for field in (
            "constraint_id",
            "target_id",
            "target_version",
            "scope",
            "operation_key",
        ):
            _require_nonempty(getattr(self, field), field)


@dataclass(frozen=True, slots=True)
class PersistedForgetConstraint:
    """Auditable Forget constraint with identity injected from trusted host context."""

    schema_version: str
    constraint_id: str
    tenant_id: str
    subject_ref: str
    target_kind: Literal["memory", "evidence", "source", "type"]
    target_id: str
    target_version: str
    scope: str
    operation_key: str
    version: int
    created_at: str
    actor_ref: str
    authorization_ref: str
    authorization_version: int
    delegation_ref: str | None
    audit_ref: str

    def __post_init__(self) -> None:
        if self.schema_version != "1.0" or self.version < 1 or self.authorization_version < 1:
            raise ValueError("invalid persisted ForgetConstraint schema or version")
        for field in (
            "constraint_id",
            "tenant_id",
            "subject_ref",
            "target_id",
            "target_version",
            "scope",
            "operation_key",
            "actor_ref",
            "authorization_ref",
            "audit_ref",
        ):
            _require_nonempty(getattr(self, field), field)
        if self.delegation_ref is not None:
            _require_nonempty(self.delegation_ref, "delegation_ref")
        _require_utc(self.created_at, "created_at")


FORGET_SCOPE_EXACT = "exact"
FORGET_SCOPE_SOURCE = "source"
FORGET_SCOPE_TYPE = "type"
FORGET_SPAN_SCOPE_PREFIX = "span:"


def source_identity_key(owner_service: str, source_kind: str, source_id: str) -> str:
    """Stable source identity that is independent of the per-version SourceRef id."""
    for name, value in (
        ("owner_service", owner_service),
        ("source_kind", source_kind),
        ("source_id", source_id),
    ):
        _require_nonempty(value, name)
    if ":" in owner_service or ":" in source_kind:
        raise ValueError("source identity owner and kind cannot contain ':'")
    return f"{owner_service}:{source_kind}:{source_id}"


def parse_source_identity(target_id: str) -> tuple[str, str, str]:
    _require_nonempty(target_id, "target_id")
    parts = target_id.split(":", 2)
    if len(parts) != 3:
        raise ValueError("source identity must have owner, kind and source id components")
    owner_service, source_kind, source_id = parts
    for name, value in (
        ("owner_service", owner_service),
        ("source_kind", source_kind),
        ("source_id", source_id),
    ):
        _require_nonempty(value, name)
    if ":" in owner_service or ":" in source_kind:
        raise ValueError("source identity owner and kind cannot contain ':'")
    return owner_service, source_kind, source_id


def source_span_scope(source_span_ref: str) -> str:
    _require_nonempty(source_span_ref, "source_span_ref")
    return f"{FORGET_SPAN_SCOPE_PREFIX}{source_span_ref}"


@dataclass(frozen=True, slots=True)
class ForgetRequest:
    """Resolved-target Forget request supplied by the trusted host layer.

    The request only names stable refs. Semantic free-text topics are never
    resolved here; callers must first use ``ForgetClarification``.
    """

    schema_version: str
    target_kind: Literal["memory", "evidence", "source", "type"]
    target_id: str
    operation_key: str
    source_span_ref: str | None = None
    type_version: int | None = None
    expected_target_version: int | None = None
    constraint_id: str | None = None
    version: int = 1

    def __post_init__(self) -> None:
        if self.schema_version != "1.0" or self.version < 1:
            raise ValueError("invalid ForgetRequest schema or version")
        _require_nonempty(self.target_id, "target_id")
        _require_nonempty(self.operation_key, "operation_key")
        if self.expected_target_version is not None and (
            isinstance(self.expected_target_version, bool)
            or not isinstance(self.expected_target_version, int)
            or self.expected_target_version < 1
        ):
            raise ValueError("expected_target_version must be a positive integer")
        if self.expected_target_version is not None and self.target_kind != "memory":
            raise ValueError("expected_target_version only applies to memory targets")
        if self.constraint_id is not None:
            _require_nonempty(self.constraint_id, "constraint_id")
        if self.target_kind == "type":
            if not isinstance(self.type_version, int) or isinstance(self.type_version, bool):
                raise ValueError("type ForgetRequest requires type_version")
            if self.type_version < 1:
                raise ValueError("type ForgetRequest type_version must be positive")
            if self.source_span_ref is not None:
                raise ValueError("only source ForgetRequest accepts source_span_ref")
        else:
            if self.type_version is not None:
                raise ValueError("only type ForgetRequest accepts type_version")
            if self.target_kind == "source":
                if self.source_span_ref is not None:
                    _require_nonempty(self.source_span_ref, "source_span_ref")
            elif self.source_span_ref is not None:
                raise ValueError("only source ForgetRequest accepts source_span_ref")


@dataclass(frozen=True, slots=True)
class ForgetReceipt:
    """Deterministic receipt bound to the persisted constraint and target scope."""

    schema_version: str
    receipt_id: str
    tenant_id: str
    subject_ref: str
    actor_ref: str
    authorization_ref: str
    authorization_version: int
    operation_key: str
    request_hash: str
    constraint_id: str
    target_kind: Literal["memory", "evidence", "source", "type"]
    target_id: str
    target_version: str
    scope: str
    version: int
    created_at: str
    audit_ref: str
    delegation_ref: str | None = None

    def __post_init__(self) -> None:
        if self.schema_version != "1.0" or self.version < 1 or self.authorization_version < 1:
            raise ValueError("invalid ForgetReceipt schema or version")
        for field in (
            "receipt_id",
            "tenant_id",
            "subject_ref",
            "actor_ref",
            "authorization_ref",
            "operation_key",
            "request_hash",
            "constraint_id",
            "target_id",
            "target_version",
            "scope",
            "audit_ref",
        ):
            _require_nonempty(getattr(self, field), field)
        if self.delegation_ref is not None:
            _require_nonempty(self.delegation_ref, "delegation_ref")
        _require_utc(self.created_at, "created_at")


@dataclass(frozen=True, slots=True)
class ForgetOutcome:
    """Result of an effective Forget operation; never claims physical erasure."""

    receipt: ForgetReceipt
    replayed: bool
    revoked_memory_ids: tuple[str, ...] = ()
    invalidated_evidence_ids: tuple[str, ...] = ()
    cancelled_task_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "revoked_memory_ids", tuple(self.revoked_memory_ids))
        object.__setattr__(self, "invalidated_evidence_ids", tuple(self.invalidated_evidence_ids))
        object.__setattr__(self, "cancelled_task_ids", tuple(self.cancelled_task_ids))


@dataclass(frozen=True, slots=True)
class ForgetApplication:
    """Transactional repository result for applying one persisted constraint."""

    constraint: PersistedForgetConstraint
    applied: bool
    revoked_memory_ids: tuple[str, ...] = ()
    invalidated_evidence_ids: tuple[str, ...] = ()
    cancelled_task_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "revoked_memory_ids", tuple(self.revoked_memory_ids))
        object.__setattr__(self, "invalidated_evidence_ids", tuple(self.invalidated_evidence_ids))
        object.__setattr__(self, "cancelled_task_ids", tuple(self.cancelled_task_ids))


@dataclass(frozen=True, slots=True)
class ForgetCandidate:
    """Model-visible candidate used to disambiguate a free-text Forget topic."""

    target_kind: Literal["memory", "evidence"]
    target_id: str
    target_version: str
    excerpt: str | None = None

    def __post_init__(self) -> None:
        _require_nonempty(self.target_id, "target_id")
        _require_nonempty(self.target_version, "target_version")
        if self.excerpt is not None and len(self.excerpt) > 256:
            raise ValueError("forget candidate excerpt must be bounded")


@dataclass(frozen=True, slots=True)
class ForgetClarification:
    """Bounded clarification result; never a global-erasure guarantee."""

    schema_version: str
    topic: str
    candidates: tuple[ForgetCandidate, ...]
    requires_explicit_request: bool = True

    def __post_init__(self) -> None:
        if self.schema_version != "1.0":
            raise ValueError("invalid ForgetClarification schema")
        _require_nonempty(self.topic, "topic")
        if len(self.topic) > 500:
            raise ValueError("forget topic must be bounded")
        object.__setattr__(self, "candidates", tuple(self.candidates))
