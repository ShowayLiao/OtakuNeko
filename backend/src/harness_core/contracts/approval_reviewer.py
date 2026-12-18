"""Bounded, model-independent contracts for automatic tool approval review."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from .codec import (
    ContractValidationError,
    freeze_json_object,
    parse_utc,
    reject_unknown_fields,
    require_mapping,
    require_non_empty_str,
    validate_digest,
    validate_utc_timestamp,
)
from .events import assert_safe_public_payload
from .identity import PrincipalKind

if TYPE_CHECKING:
    from .models import ModelUsage


class ApprovalReviewDecision(StrEnum):
    APPROVE = "approve"
    ESCALATE = "escalate"


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalReviewRequest:
    context_snapshot: Mapping[str, Any]
    run_id: str
    trace_id: str
    invocation_id: str
    task: str
    capability_id: str
    capability_version: str
    action_id: str
    arguments: Mapping[str, Any]
    risk_class: str
    effect_class: str
    policy_version: str
    impact_summary: str = ""
    authorization_summary: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        # Lazy import avoids the Context -> ToolDefinitionProjection -> reviewer
        # evidence dependency cycle while retaining full snapshot validation.
        from .context import ContextSnapshot

        raw_snapshot = require_mapping(self.context_snapshot, "context_snapshot")
        snapshot = ContextSnapshot.from_dict(raw_snapshot)
        for name in (
            "run_id",
            "trace_id",
            "invocation_id",
            "task",
            "capability_id",
            "capability_version",
            "action_id",
            "risk_class",
            "effect_class",
            "policy_version",
        ):
            require_non_empty_str(getattr(self, name), name)
        if snapshot.run_id != self.run_id or snapshot.projected_tool_definitions:
            raise ContractValidationError("review snapshot must be bound to the Run and tool-free")
        object.__setattr__(
            self,
            "context_snapshot",
            freeze_json_object(snapshot.to_dict(), label="context_snapshot"),
        )
        arguments = require_mapping(self.arguments, "arguments")
        assert_safe_public_payload(arguments, label="review arguments")
        object.__setattr__(
            self,
            "arguments",
            freeze_json_object(arguments, label="review arguments"),
        )
        summary = require_mapping(self.authorization_summary, "authorization_summary")
        assert_safe_public_payload(summary, label="review authorization summary")
        object.__setattr__(
            self,
            "authorization_summary",
            freeze_json_object(summary, label="review authorization summary"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "trace_id": self.trace_id,
            "invocation_id": self.invocation_id,
            "task": self.task,
            "capability_id": self.capability_id,
            "capability_version": self.capability_version,
            "action_id": self.action_id,
            "arguments": dict(self.arguments),
            "risk_class": self.risk_class,
            "effect_class": self.effect_class,
            "policy_version": self.policy_version,
            "impact_summary": self.impact_summary,
            "authorization_summary": dict(self.authorization_summary),
            "context_snapshot": dict(self.context_snapshot),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalReviewResult:
    decision: ApprovalReviewDecision
    reason: str | None = None
    usage: ModelUsage | None = None

    def __post_init__(self) -> None:
        decision: object = self.decision
        if not isinstance(decision, ApprovalReviewDecision):
            if not isinstance(decision, str):
                raise ContractValidationError("review decision must be approve or escalate")
            object.__setattr__(self, "decision", ApprovalReviewDecision(decision))
        if self.reason is not None:
            require_non_empty_str(self.reason, "reason")
            if len(self.reason) > 1000:
                raise ValueError("review reason exceeds maximum length")
        if self.usage is not None:
            from .models import ModelUsage

            if not isinstance(self.usage, ModelUsage):
                raise ContractValidationError("usage must be a ModelUsage")


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalReviewEvidence:
    """Durable proof that a reviewer approved one exact, owned invocation."""

    review_id: str
    run_id: str
    invocation_id: str
    capability_id: str
    capability_version: str
    action_id: str
    arguments_digest: str
    resource_digest: str
    principal_id: str
    principal_kind: PrincipalKind
    authorization_subject_ref: str
    tenant_id: str
    policy_version: str
    reviewer_id: str
    reviewer_version: str
    decided_at: str
    expires_at: str
    delegation_ref: str | None = None
    decision: ApprovalReviewDecision = ApprovalReviewDecision.APPROVE
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        for name in (
            "review_id",
            "run_id",
            "invocation_id",
            "capability_id",
            "capability_version",
            "action_id",
            "principal_id",
            "principal_kind",
            "authorization_subject_ref",
            "tenant_id",
            "policy_version",
            "reviewer_id",
            "reviewer_version",
        ):
            require_non_empty_str(getattr(self, name), name)
        if self.principal_kind not in {"user", "system"}:
            raise ContractValidationError("principal_kind must be user or system")
        validate_digest(self.arguments_digest, "arguments_digest")
        _validate_review_digest(self.resource_digest, "resource_digest")
        validate_utc_timestamp(self.decided_at, "decided_at")
        validate_utc_timestamp(self.expires_at, "expires_at")
        if parse_utc(self.expires_at) <= parse_utc(self.decided_at):
            raise ContractValidationError("review evidence expiry must follow decision time")
        if self.delegation_ref is not None:
            require_non_empty_str(self.delegation_ref, "delegation_ref")
        if self.decision is not ApprovalReviewDecision.APPROVE:
            raise ContractValidationError("only approved reviewer results create evidence")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "review_id": self.review_id,
            "run_id": self.run_id,
            "invocation_id": self.invocation_id,
            "capability_id": self.capability_id,
            "capability_version": self.capability_version,
            "action_id": self.action_id,
            "arguments_digest": self.arguments_digest,
            "resource_digest": self.resource_digest,
            "principal_id": self.principal_id,
            "principal_kind": self.principal_kind,
            "authorization_subject_ref": self.authorization_subject_ref,
            "delegation_ref": self.delegation_ref,
            "tenant_id": self.tenant_id,
            "policy_version": self.policy_version,
            "reviewer_id": self.reviewer_id,
            "reviewer_version": self.reviewer_version,
            "decision": self.decision.value,
            "decided_at": self.decided_at,
            "expires_at": self.expires_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ApprovalReviewEvidence:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "review_id",
                "run_id",
                "invocation_id",
                "capability_id",
                "capability_version",
                "action_id",
                "arguments_digest",
                "resource_digest",
                "principal_id",
                "principal_kind",
                "authorization_subject_ref",
                "delegation_ref",
                "tenant_id",
                "policy_version",
                "reviewer_id",
                "reviewer_version",
                "decision",
                "decided_at",
                "expires_at",
            },
        )
        return cls(
            schema_version=data.get("schema_version", "1.0"),
            review_id=data.get("review_id"),
            run_id=data.get("run_id"),
            invocation_id=data.get("invocation_id"),
            capability_id=data.get("capability_id"),
            capability_version=data.get("capability_version"),
            action_id=data.get("action_id"),
            arguments_digest=data.get("arguments_digest"),
            resource_digest=data.get("resource_digest"),
            principal_id=data.get("principal_id"),
            principal_kind=data.get("principal_kind", "user"),
            authorization_subject_ref=data.get("authorization_subject_ref"),
            delegation_ref=data.get("delegation_ref"),
            tenant_id=data.get("tenant_id"),
            policy_version=data.get("policy_version"),
            reviewer_id=data.get("reviewer_id"),
            reviewer_version=data.get("reviewer_version"),
            decision=ApprovalReviewDecision(data.get("decision", "approve")),
            decided_at=data.get("decided_at"),
            expires_at=data.get("expires_at"),
        )


__all__ = [
    "ApprovalReviewDecision",
    "ApprovalReviewEvidence",
    "ApprovalReviewRequest",
    "ApprovalReviewResult",
]


_REVIEW_DIGEST_PATTERN = re.compile(r"^[a-z0-9-]+:sha256:[0-9a-f]{64}$")


def _validate_review_digest(value: str, label: str) -> None:
    require_non_empty_str(value, label)
    if not _REVIEW_DIGEST_PATTERN.fullmatch(value):
        raise ContractValidationError(f"{label} must use a versioned SHA-256 digest")
