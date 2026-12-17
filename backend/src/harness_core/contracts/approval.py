"""Versioned contracts for approval requests and trusted approval commands."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

from .codec import (
    CURRENT_SCHEMA_VERSION,
    ContractValidationError,
    freeze_json_object,
    parse_utc,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_supported_version,
    to_jsonable,
    validate_digest,
    validate_utc_timestamp,
)
from .events import assert_safe_public_payload
from .identity import PrincipalKind, normalize_identity_binding
from .session import CommandActor

APPROVAL_DIGEST_VERSION = "approval-json-v1"
APPROVAL_DISPLAY_SENSITIVE_KEY_FRAGMENTS = (
    "reasoning",
    "thinking",
    "api_key",
    "secret",
    "password",
    "credential",
    "authorization",
    "token",
    "private_key",
    "provider_payload",
    "raw_response",
)


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    REVOKED = "revoked"
    CONSUMED = "consumed"


class ApprovalDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    REVOKE = "revoke"


class AutoReviewOutcome(StrEnum):
    """Why an automatic approval reviewer did not silently approve an action."""

    APPROVED = "approved"
    ESCALATED = "escalated"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    BUDGET_EXHAUSTED = "budget_exhausted"


#: Human approvals produced by an auto-review escalation or failure carry the
#: real review outcome; the UI must never invent a reason when this is absent.
_REVIEWED_OUTCOMES = frozenset(
    {
        AutoReviewOutcome.ESCALATED,
        AutoReviewOutcome.UNAVAILABLE,
        AutoReviewOutcome.FAILED,
        AutoReviewOutcome.TIMED_OUT,
        AutoReviewOutcome.BUDGET_EXHAUSTED,
    }
)
REVIEW_REASON_MAX_CHARS = 2_000


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalReviewRecord:
    """Persisted automatic approval review evidence attached to a human approval."""

    outcome: AutoReviewOutcome
    reason: str | None = None
    reviewer_id: str | None = None
    reviewer_version: str | None = None
    reviewed_at: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        if not isinstance(self.outcome, AutoReviewOutcome):
            raise ContractValidationError("review outcome must be an AutoReviewOutcome")
        if self.outcome not in _REVIEWED_OUTCOMES:
            raise ContractValidationError(
                "human approval cannot carry an 'approved' review outcome"
            )
        if self.reason is not None:
            reason = require_non_empty_str(self.reason, "review reason").strip()
            if len(reason) > REVIEW_REASON_MAX_CHARS:
                raise ContractValidationError(
                    f"review reason must be at most {REVIEW_REASON_MAX_CHARS} characters"
                )
            object.__setattr__(self, "reason", reason)
        for name in ("reviewer_id", "reviewer_version", "reviewed_at"):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)
        if (self.reviewer_id is None) != (self.reviewer_version is None):
            raise ContractValidationError("reviewer identity requires both id and version")
        if self.reviewed_at is not None:
            validate_utc_timestamp(self.reviewed_at, "reviewed_at")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "outcome": self.outcome.value,
        }
        for name in ("reason", "reviewer_id", "reviewer_version", "reviewed_at"):
            value = getattr(self, name)
            if value is not None:
                payload[name] = value
        return payload

    @classmethod
    def from_dict(cls, data: Any) -> ApprovalReviewRecord:
        values = require_mapping(data, "approval review")
        reject_unknown_fields(
            values,
            {
                "schema_version",
                "outcome",
                "reason",
                "reviewer_id",
                "reviewer_version",
                "reviewed_at",
            },
        )
        return cls(
            schema_version=values.get("schema_version", CURRENT_SCHEMA_VERSION),
            outcome=AutoReviewOutcome(require_non_empty_str(values.get("outcome"), "outcome")),
            reason=values.get("reason"),
            reviewer_id=values.get("reviewer_id"),
            reviewer_version=values.get("reviewer_version"),
            reviewed_at=values.get("reviewed_at"),
        )


_APPROVAL_TRANSITIONS = {
    ApprovalStatus.PENDING: frozenset(
        {
            ApprovalStatus.APPROVED,
            ApprovalStatus.REJECTED,
            ApprovalStatus.EXPIRED,
            ApprovalStatus.REVOKED,
        }
    ),
    ApprovalStatus.APPROVED: frozenset(
        {ApprovalStatus.CONSUMED, ApprovalStatus.EXPIRED, ApprovalStatus.REVOKED}
    ),
    ApprovalStatus.REJECTED: frozenset(),
    ApprovalStatus.EXPIRED: frozenset(),
    ApprovalStatus.REVOKED: frozenset(),
    ApprovalStatus.CONSUMED: frozenset(),
}


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalRequest:
    """Durable approval binding to one immutable Invocation and trusted Run owner."""

    approval_id: str
    run_id: str
    invocation_id: str
    principal_id: str
    tenant_id: str
    session_id: str | None
    capability_id: str
    capability_version: str
    action_id: str
    arguments_digest: str
    resource_digest: str
    policy_version: str
    requested_at: str
    expires_at: str
    display_arguments: Mapping[str, Any]
    capability_description: str | None = None
    review: ApprovalReviewRecord | None = None
    principal_kind: PrincipalKind = "user"
    run_kind: Literal["conversation", "task", "child"] = "conversation"
    task_query_id: str | None = None
    parent_run_id: str | None = None
    parent_step_id: str | None = None
    authorization_subject_ref: str | None = None
    delegation_ref: str | None = None
    status: ApprovalStatus = ApprovalStatus.PENDING
    resolved_at: str | None = None
    resolved_by: str | None = None
    command_id: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in (
            "approval_id",
            "run_id",
            "invocation_id",
            "principal_id",
            "tenant_id",
            "capability_id",
            "action_id",
            "policy_version",
        ):
            require_non_empty_str(getattr(self, name), name)
        if self.run_kind == "conversation":
            require_non_empty_str(self.session_id, "session_id")
            if self.task_query_id is not None:
                raise ContractValidationError("conversation approval must not carry task_query_id")
        elif self.run_kind == "task":
            if self.session_id is not None:
                raise ContractValidationError("task approval must not carry session_id")
            require_non_empty_str(self.task_query_id, "task_query_id")
            if self.parent_run_id is not None or self.parent_step_id is not None:
                raise ContractValidationError("task approval must not carry parent Run fields")
        elif self.run_kind == "child":
            if self.session_id is not None or self.task_query_id is not None:
                raise ContractValidationError("child approval must not carry Session or Task Query")
            require_non_empty_str(self.parent_run_id, "parent_run_id")
            require_non_empty_str(self.parent_step_id, "parent_step_id")
            if self.parent_run_id == self.run_id:
                raise ContractValidationError("child approval parent must be a different Run")
            if self.schema_version == "1.0":
                object.__setattr__(self, "schema_version", "1.1")
        else:
            raise ContractValidationError("run_kind must be conversation, task, or child")
        if self.run_kind == "conversation" and (
            self.parent_run_id is not None or self.parent_step_id is not None
        ):
            raise ContractValidationError("conversation approval must not carry parent Run fields")
        for name in ("parent_run_id", "parent_step_id"):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)
        subject_ref = normalize_identity_binding(
            principal_id=self.principal_id,
            principal_kind=self.principal_kind,
            authorization_subject_ref=self.authorization_subject_ref,
            delegation_ref=self.delegation_ref,
        )
        object.__setattr__(self, "authorization_subject_ref", subject_ref)
        require_non_empty_str(self.capability_version, "capability_version")
        _validate_approval_digest(self.arguments_digest, "arguments_digest")
        _validate_approval_digest(self.resource_digest, "resource_digest")
        validate_utc_timestamp(self.requested_at, "requested_at")
        validate_utc_timestamp(self.expires_at, "expires_at")
        if parse_utc(self.expires_at) <= parse_utc(self.requested_at):
            raise ContractValidationError("approval expiry must be after its request time")
        if not isinstance(self.status, ApprovalStatus):
            raise ContractValidationError("status must be an ApprovalStatus")
        display = require_mapping(self.display_arguments, "display_arguments")
        assert_safe_public_payload(display, label="approval display arguments")
        if _contains_sensitive_display_key(display):
            raise ContractValidationError(
                "approval display arguments must not contain sensitive key fragments"
            )
        object.__setattr__(
            self,
            "display_arguments",
            freeze_json_object(display, label="display_arguments"),
        )
        if self.capability_description is not None:
            description = require_non_empty_str(
                self.capability_description, "capability_description"
            ).strip()
            if len(description) > 1_000:
                raise ContractValidationError(
                    "capability_description must be at most 1000 characters"
                )
            object.__setattr__(self, "capability_description", description)
        if self.review is not None and not isinstance(self.review, ApprovalReviewRecord):
            raise ContractValidationError("review must be an ApprovalReviewRecord")
        if (
            self.capability_description is not None or self.review is not None
        ) and self.schema_version in {"1.0", "1.1"}:
            object.__setattr__(self, "schema_version", "1.2")
        for name in ("resolved_at", "resolved_by", "command_id"):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)
        if self.resolved_at is not None:
            validate_utc_timestamp(self.resolved_at, "resolved_at")
        if self.status is ApprovalStatus.PENDING:
            if any(
                value is not None for value in (self.resolved_at, self.resolved_by, self.command_id)
            ):
                raise ContractValidationError("pending approval cannot carry a resolution")
        elif self.resolved_at is None or self.resolved_by is None or self.command_id is None:
            raise ContractValidationError("resolved approval requires actor, time, and command id")

    def to_dict(self) -> dict[str, Any]:
        values = {
            "schema_version": self.schema_version,
            "approval_id": self.approval_id,
            "run_id": self.run_id,
            "invocation_id": self.invocation_id,
            "principal_id": self.principal_id,
            "tenant_id": self.tenant_id,
            "session_id": self.session_id,
            "run_kind": self.run_kind,
            "task_query_id": self.task_query_id,
            "capability_id": self.capability_id,
            "capability_version": self.capability_version,
            "action_id": self.action_id,
            "arguments_digest": self.arguments_digest,
            "resource_digest": self.resource_digest,
            "policy_version": self.policy_version,
            "requested_at": self.requested_at,
            "expires_at": self.expires_at,
            "display_arguments": to_jsonable(self.display_arguments),
            "principal_kind": self.principal_kind,
            "authorization_subject_ref": self.authorization_subject_ref,
            "delegation_ref": self.delegation_ref,
            "status": self.status.value,
            "resolved_at": self.resolved_at,
            "resolved_by": self.resolved_by,
            "command_id": self.command_id,
        }
        if self.run_kind == "child":
            values["parent_run_id"] = self.parent_run_id
            values["parent_step_id"] = self.parent_step_id
        if self.capability_description is not None:
            values["capability_description"] = self.capability_description
        if self.review is not None:
            values["review"] = self.review.to_dict()
        return values

    @classmethod
    def from_dict(cls, data: Any) -> ApprovalRequest:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "approval_id",
                "run_id",
                "invocation_id",
                "principal_id",
                "tenant_id",
                "session_id",
                "run_kind",
                "task_query_id",
                "capability_id",
                "capability_version",
                "action_id",
                "arguments_digest",
                "resource_digest",
                "policy_version",
                "requested_at",
                "expires_at",
                "display_arguments",
                "principal_kind",
                "authorization_subject_ref",
                "delegation_ref",
                "status",
                "resolved_at",
                "resolved_by",
                "command_id",
                "parent_run_id",
                "parent_step_id",
                "capability_description",
                "review",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            approval_id=data.get("approval_id"),
            run_id=data.get("run_id"),
            invocation_id=data.get("invocation_id"),
            principal_id=data.get("principal_id"),
            tenant_id=data.get("tenant_id"),
            session_id=data.get("session_id"),
            capability_id=data.get("capability_id"),
            capability_version=data.get("capability_version"),
            action_id=data.get("action_id"),
            arguments_digest=data.get("arguments_digest"),
            resource_digest=data.get("resource_digest"),
            policy_version=data.get("policy_version"),
            requested_at=data.get("requested_at"),
            expires_at=data.get("expires_at"),
            display_arguments=require_mapping(data.get("display_arguments"), "display_arguments"),
            capability_description=data.get("capability_description"),
            review=(
                None
                if data.get("review") is None
                else ApprovalReviewRecord.from_dict(require_mapping(data.get("review"), "review"))
            ),
            principal_kind=data.get("principal_kind", "user"),
            run_kind=data.get("run_kind", "conversation"),
            task_query_id=data.get("task_query_id"),
            parent_run_id=data.get("parent_run_id"),
            parent_step_id=data.get("parent_step_id"),
            authorization_subject_ref=data.get("authorization_subject_ref"),
            delegation_ref=data.get("delegation_ref"),
            status=ApprovalStatus(require_non_empty_str(data.get("status"), "status")),
            resolved_at=data.get("resolved_at"),
            resolved_by=data.get("resolved_by"),
            command_id=data.get("command_id"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class SubmitApprovalCommand:
    command_id: str
    expected_state_version: int
    actor: CommandActor
    run_id: str
    approval_id: str
    decision: ApprovalDecision
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.command_id, "command_id")
        require_int(self.expected_state_version, "expected_state_version", minimum=1)
        if not isinstance(self.actor, CommandActor):
            raise ContractValidationError("actor must be a CommandActor")
        require_non_empty_str(self.run_id, "run_id")
        require_non_empty_str(self.approval_id, "approval_id")
        if not isinstance(self.decision, ApprovalDecision):
            raise ContractValidationError("decision must be an ApprovalDecision")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "kind": "submit_approval",
            "command_id": self.command_id,
            "expected_state_version": self.expected_state_version,
            "actor": self.actor.to_dict(),
            "run_id": self.run_id,
            "approval_id": self.approval_id,
            "decision": self.decision.value,
        }

    @classmethod
    def from_dict(cls, data: Any) -> SubmitApprovalCommand:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "kind",
                "command_id",
                "expected_state_version",
                "actor",
                "run_id",
                "approval_id",
                "decision",
            },
        )
        if data.get("kind") != "submit_approval":
            raise ContractValidationError("kind must be submit_approval")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            command_id=data.get("command_id"),
            expected_state_version=data.get("expected_state_version"),
            actor=CommandActor.from_dict(require_mapping(data.get("actor"), "actor")),
            run_id=data.get("run_id"),
            approval_id=data.get("approval_id"),
            decision=ApprovalDecision(require_non_empty_str(data.get("decision"), "decision")),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalCommandReceipt:
    command_id: str
    command_digest: str
    run_id: str
    approval_id: str
    status: ApprovalStatus
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("command_id", "run_id", "approval_id"):
            require_non_empty_str(getattr(self, name), name)
        validate_digest(self.command_digest, "command_digest")
        if not isinstance(self.status, ApprovalStatus):
            raise ContractValidationError("status must be an ApprovalStatus")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command_id": self.command_id,
            "command_digest": self.command_digest,
            "run_id": self.run_id,
            "approval_id": self.approval_id,
            "status": self.status.value,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ApprovalCommandReceipt:
        reject_unknown_fields(
            data,
            {"schema_version", "command_id", "command_digest", "run_id", "approval_id", "status"},
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            command_id=data.get("command_id"),
            command_digest=data.get("command_digest"),
            run_id=data.get("run_id"),
            approval_id=data.get("approval_id"),
            status=ApprovalStatus(require_non_empty_str(data.get("status"), "status")),
        )


def validate_approval_transition(current: ApprovalStatus, target: ApprovalStatus) -> None:
    if target not in _APPROVAL_TRANSITIONS[current]:
        raise ContractValidationError(
            f"approval status cannot transition {current.value} -> {target.value}"
        )


def validate_approval_update(current: ApprovalRequest, target: ApprovalRequest) -> None:
    immutable_fields = (
        "approval_id",
        "run_id",
        "invocation_id",
        "principal_id",
        "tenant_id",
        "session_id",
        "parent_run_id",
        "parent_step_id",
        "capability_id",
        "capability_version",
        "action_id",
        "arguments_digest",
        "resource_digest",
        "policy_version",
        "requested_at",
        "expires_at",
        "display_arguments",
        "capability_description",
        "review",
        "principal_kind",
        "authorization_subject_ref",
        "delegation_ref",
        "schema_version",
    )
    if any(getattr(current, name) != getattr(target, name) for name in immutable_fields):
        raise ContractValidationError("approval binding cannot be changed")
    validate_approval_transition(current.status, target.status)


def approval_projection(approval: ApprovalRequest) -> dict[str, Any]:
    """Safe public approval detail projection for the authenticated owner.

    Only server-validated, redacted display data is exposed. Raw arguments,
    credentials, digests and principal/session identifiers stay server-side.
    """

    projection: dict[str, Any] = {
        "approval_id": approval.approval_id,
        "run_id": approval.run_id,
        "invocation_id": approval.invocation_id,
        "capability_id": approval.capability_id,
        "capability_version": approval.capability_version,
        "action_id": approval.action_id,
        "status": approval.status.value,
        "requested_at": approval.requested_at,
        "expires_at": approval.expires_at,
        "display_arguments": to_jsonable(approval.display_arguments),
        "available_authorization_scopes": ["once"],
    }
    if approval.capability_description is not None:
        projection["capability_description"] = approval.capability_description
    if approval.review is not None:
        projection["review"] = approval.review.to_dict()
    if approval.resolved_at is not None:
        projection["resolved_at"] = approval.resolved_at
    return projection


def approval_review_projection(record: ApprovalReviewRecord) -> dict[str, Any]:
    """Safe review metadata for events and traces.

    Reviewer free text stays in the authenticated approval detail response;
    event and trace projections carry only the outcome code and reviewer
    identity so replayed or shared events never publish unvalidated reason
    text.
    """

    return {
        "outcome": record.outcome.value,
        "reviewer_id": record.reviewer_id,
        "reviewer_version": record.reviewer_version,
        "reviewed_at": record.reviewed_at,
    }


def _validate_approval_digest(value: str, name: str) -> None:
    require_non_empty_str(value, name)
    prefix = f"{APPROVAL_DIGEST_VERSION}:sha256:"
    if not value.startswith(prefix) or len(value) != len(prefix) + 64:
        raise ContractValidationError(f"{name} must use {APPROVAL_DIGEST_VERSION} SHA-256 format")
    if any(char not in "0123456789abcdef" for char in value[len(prefix) :]):
        raise ContractValidationError(f"{name} must contain a lowercase SHA-256 digest")


def _contains_sensitive_display_key(value: Any) -> bool:
    if isinstance(value, Mapping):
        return any(
            any(fragment in key.lower() for fragment in APPROVAL_DISPLAY_SENSITIVE_KEY_FRAGMENTS)
            or _contains_sensitive_display_key(item)
            for key, item in value.items()
            if isinstance(key, str)
        )
    if isinstance(value, (list, tuple)):
        return any(_contains_sensitive_display_key(item) for item in value)
    return False


__all__ = [
    "APPROVAL_DISPLAY_SENSITIVE_KEY_FRAGMENTS",
    "ApprovalCommandReceipt",
    "ApprovalDecision",
    "ApprovalRequest",
    "ApprovalReviewRecord",
    "ApprovalStatus",
    "AutoReviewOutcome",
    "REVIEW_REASON_MAX_CHARS",
    "SubmitApprovalCommand",
    "approval_projection",
    "approval_review_projection",
    "validate_approval_transition",
    "validate_approval_update",
]
