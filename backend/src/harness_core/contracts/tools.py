"""Capability / ToolInvocation / ToolResult 契约。

不可跳过的事实边界（``CONTRACTS.md`` 1.4）：

- Registry 只发现与投影定义，不是授权机关。
- ``ToolInvocation`` 的可信 principal/tenant/scopes 与模型参数分开存放；
  参数中出现保留身份字段会被拒绝。
- 参数与输出都有载荷上限；摘要与规范参数绑定，模型不能替换稳定键。
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .approval_reviewer import ApprovalReviewEvidence
from .artifacts import MAX_ARTIFACT_PREVIEW_CHARS, is_artifact_ref
from .codec import (
    CURRENT_SCHEMA_VERSION,
    MAX_TOOL_ARGUMENT_BYTES,
    MAX_TOOL_OUTPUT_BYTES,
    ContractValidationError,
    check_payload_limit,
    digest_json,
    freeze_json_object,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_optional_str,
    require_sequence,
    require_supported_version,
    to_jsonable,
    validate_digest,
    validate_utc_timestamp,
)
from .events import assert_safe_public_payload
from .execution import assert_no_authority_fields
from .identity import PrincipalKind, normalize_identity_binding

_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def _require_semver(value: Any, label: str) -> str:
    text = require_non_empty_str(value, label)
    if _SEMVER_RE.match(text) is None:
        raise ContractValidationError(f"{label} must be a semantic version, e.g. 1.0.0")
    return text


class EffectClass(StrEnum):
    READ = "read"
    WRITE = "write"
    EXTERNAL_SIDE_EFFECT = "external_side_effect"
    INTERACTION = "interaction"


class RiskClass(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class RetryClass(StrEnum):
    NO_RETRY = "no_retry"
    READ_ONLY_RETRY = "read_only_retry"
    RECONCILE_ONLY = "reconcile_only"


class IdempotencyRequirement(StrEnum):
    NONE = "none"
    REQUIRED = "required"


class ReconciliationMode(StrEnum):
    MANUAL = "manual"
    QUERY = "query"


class ConcurrencyClass(StrEnum):
    SERIAL = "serial"
    PARALLEL_SAFE = "parallel_safe"


class ToolStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    UNKNOWN_OUTCOME = "unknown_outcome"


OUTPUT_PROJECTION_VERSION_V2 = "observation-projection-v2"


class ToolErrorCategory(StrEnum):
    VALIDATION = "validation"
    AUTHORIZATION = "authorization"
    NOT_FOUND = "not_found"
    TIMEOUT = "timeout"
    PROVIDER_ERROR = "provider_error"
    CANCELLED = "cancelled"
    UNKNOWN_OUTCOME = "unknown_outcome"
    BUDGET = "budget"
    INTERNAL = "internal"


@dataclass(frozen=True, slots=True, kw_only=True)
class CapabilityDefinition:
    """版本化纯数据能力定义；模型可见投影不包含审批/权限内部引用。"""

    capability_id: str
    capability_version: str
    action_id: str
    description: str
    input_schema: Mapping[str, Any]
    output_schema: Mapping[str, Any]
    effect_class: EffectClass
    risk_class: RiskClass
    permission_requirements: tuple[str, ...]
    timeout_seconds: float
    retry_class: RetryClass
    idempotency_requirement: IdempotencyRequirement
    concurrency_class: ConcurrencyClass
    input_bounds: int = MAX_TOOL_ARGUMENT_BYTES
    output_bounds: int = MAX_TOOL_OUTPUT_BYTES
    approval_policy_ref: str | None = None
    reconciliation_mode: ReconciliationMode = ReconciliationMode.MANUAL
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.capability_id, "capability_id")
        _require_semver(self.capability_version, "capability_version")
        require_non_empty_str(self.action_id, "action_id")
        require_non_empty_str(self.description, "description")
        if not isinstance(self.effect_class, EffectClass):
            raise ContractValidationError("effect_class must be an EffectClass")
        if not isinstance(self.risk_class, RiskClass):
            raise ContractValidationError("risk_class must be a RiskClass")
        if not isinstance(self.retry_class, RetryClass):
            raise ContractValidationError("retry_class must be a RetryClass")
        if not isinstance(self.idempotency_requirement, IdempotencyRequirement):
            raise ContractValidationError(
                "idempotency_requirement must be an IdempotencyRequirement"
            )
        if (
            self.effect_class is not EffectClass.READ
            and self.idempotency_requirement is not IdempotencyRequirement.REQUIRED
        ):
            raise ContractValidationError("side-effect capabilities require idempotency")
        if not isinstance(self.concurrency_class, ConcurrencyClass):
            raise ContractValidationError("concurrency_class must be a ConcurrencyClass")
        if not isinstance(self.reconciliation_mode, ReconciliationMode):
            raise ContractValidationError("reconciliation_mode must be a ReconciliationMode")
        for name in ("input_schema", "output_schema"):
            mapping = require_mapping(getattr(self, name), name)
            object.__setattr__(self, name, freeze_json_object(mapping, label=name))
        object.__setattr__(
            self,
            "permission_requirements",
            tuple(
                require_non_empty_str(item, "permission")
                for item in require_sequence(
                    self.permission_requirements, "permission_requirements"
                )
            ),
        )
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise ContractValidationError("timeout_seconds must be a positive number")
        require_int(self.input_bounds, "input_bounds", minimum=1)
        require_int(self.output_bounds, "output_bounds", minimum=1)
        if self.approval_policy_ref is not None:
            require_non_empty_str(self.approval_policy_ref, "approval_policy_ref")

    def to_projection(self) -> ToolDefinitionProjection:
        return ToolDefinitionProjection(
            capability_id=self.capability_id,
            capability_version=self.capability_version,
            action_id=self.action_id,
            description=self.description,
            input_schema=self.input_schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "capability_id": self.capability_id,
            "capability_version": self.capability_version,
            "action_id": self.action_id,
            "description": self.description,
            "input_schema": to_jsonable(self.input_schema),
            "output_schema": to_jsonable(self.output_schema),
            "effect_class": self.effect_class.value,
            "risk_class": self.risk_class.value,
            "permission_requirements": list(self.permission_requirements),
            "approval_policy_ref": self.approval_policy_ref,
            "reconciliation_mode": self.reconciliation_mode.value,
            "timeout_seconds": self.timeout_seconds,
            "retry_class": self.retry_class.value,
            "idempotency_requirement": self.idempotency_requirement.value,
            "concurrency_class": self.concurrency_class.value,
            "input_bounds": self.input_bounds,
            "output_bounds": self.output_bounds,
        }

    @classmethod
    def from_dict(cls, data: Any) -> CapabilityDefinition:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "capability_id",
                "capability_version",
                "action_id",
                "description",
                "input_schema",
                "output_schema",
                "effect_class",
                "risk_class",
                "permission_requirements",
                "approval_policy_ref",
                "reconciliation_mode",
                "timeout_seconds",
                "retry_class",
                "idempotency_requirement",
                "concurrency_class",
                "input_bounds",
                "output_bounds",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            capability_id=data.get("capability_id"),
            capability_version=data.get("capability_version"),
            action_id=data.get("action_id"),
            description=data.get("description"),
            input_schema=require_mapping(data.get("input_schema"), "input_schema"),
            output_schema=require_mapping(data.get("output_schema"), "output_schema"),
            effect_class=EffectClass(
                require_non_empty_str(data.get("effect_class"), "effect_class")
            ),
            risk_class=RiskClass(require_non_empty_str(data.get("risk_class"), "risk_class")),
            permission_requirements=require_sequence(
                data.get("permission_requirements", []), "permission_requirements"
            ),
            approval_policy_ref=data.get("approval_policy_ref"),
            reconciliation_mode=ReconciliationMode(
                data.get("reconciliation_mode", ReconciliationMode.MANUAL.value)
            ),
            timeout_seconds=data.get("timeout_seconds"),
            retry_class=RetryClass(require_non_empty_str(data.get("retry_class"), "retry_class")),
            idempotency_requirement=IdempotencyRequirement(
                require_non_empty_str(
                    data.get("idempotency_requirement"), "idempotency_requirement"
                )
            ),
            concurrency_class=ConcurrencyClass(
                require_non_empty_str(data.get("concurrency_class"), "concurrency_class")
            ),
            input_bounds=data.get("input_bounds", MAX_TOOL_ARGUMENT_BYTES),
            output_bounds=data.get("output_bounds", MAX_TOOL_OUTPUT_BYTES),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolDefinitionProjection:
    """模型可见工具定义：只含描述与 schema，不含权限/审批内部配置。"""

    capability_id: str
    capability_version: str
    action_id: str
    description: str
    input_schema: Mapping[str, Any]
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.capability_id, "capability_id")
        _require_semver(self.capability_version, "capability_version")
        require_non_empty_str(self.action_id, "action_id")
        require_non_empty_str(self.description, "description")
        object.__setattr__(
            self,
            "input_schema",
            freeze_json_object(
                require_mapping(self.input_schema, "input_schema"), label="input_schema"
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "capability_id": self.capability_id,
            "capability_version": self.capability_version,
            "action_id": self.action_id,
            "description": self.description,
            "input_schema": to_jsonable(self.input_schema),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ToolDefinitionProjection:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "capability_id",
                "capability_version",
                "action_id",
                "description",
                "input_schema",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            capability_id=data.get("capability_id"),
            capability_version=data.get("capability_version"),
            action_id=data.get("action_id"),
            description=data.get("description"),
            input_schema=require_mapping(data.get("input_schema"), "input_schema"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolInvocation:
    """已通过 Registry/Schema/Policy 的调用意图；可信身份字段独立存放。"""

    invocation_id: str
    run_id: str
    step_id: str
    model_call_id: str
    capability_id: str
    capability_version: str
    action_id: str
    arguments: Mapping[str, Any]
    trusted_principal_id: str
    trusted_tenant_id: str
    trusted_scopes: frozenset[str]
    idempotency_key: str
    trusted_principal_kind: PrincipalKind = "user"
    trusted_authorization_subject_ref: str | None = None
    trusted_delegation_ref: str | None = None
    attempt: int = 1
    deadline: str | None = None
    approval_ref: str | None = None
    approval_review: ApprovalReviewEvidence | None = None
    arguments_digest: str = ""
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in (
            "invocation_id",
            "run_id",
            "step_id",
            "model_call_id",
            "capability_id",
            "action_id",
            "trusted_principal_id",
            "trusted_tenant_id",
            "idempotency_key",
        ):
            require_non_empty_str(getattr(self, name), name)
        subject_ref = normalize_identity_binding(
            principal_id=self.trusted_principal_id,
            principal_kind=self.trusted_principal_kind,
            authorization_subject_ref=self.trusted_authorization_subject_ref,
            delegation_ref=self.trusted_delegation_ref,
        )
        object.__setattr__(self, "trusted_authorization_subject_ref", subject_ref)
        _require_semver(self.capability_version, "capability_version")
        arguments = require_mapping(self.arguments, "arguments")
        assert_no_authority_fields(arguments, label="tool arguments")
        check_payload_limit(arguments, limit=MAX_TOOL_ARGUMENT_BYTES, label="tool arguments")
        frozen = freeze_json_object(arguments, label="tool arguments")
        expected_digest = digest_json(frozen)
        if self.arguments_digest:
            validate_digest(self.arguments_digest, "arguments_digest")
            if self.arguments_digest != expected_digest:
                raise ContractValidationError(
                    "arguments_digest does not match the canonical arguments"
                )
        else:
            object.__setattr__(self, "arguments_digest", expected_digest)
        object.__setattr__(self, "arguments", frozen)
        raw_scopes: Any = self.trusted_scopes
        if not isinstance(raw_scopes, (set, frozenset)):
            raw_scopes = require_sequence(raw_scopes, "trusted_scopes")
        object.__setattr__(
            self,
            "trusted_scopes",
            frozenset(require_non_empty_str(item, "scope") for item in raw_scopes),
        )
        require_int(self.attempt, "attempt", minimum=1)
        if self.deadline is not None:
            validate_utc_timestamp(self.deadline, "deadline")
        if self.approval_ref is not None:
            require_non_empty_str(self.approval_ref, "approval_ref")
        evidence: object = self.approval_review
        if evidence is not None:
            if not isinstance(evidence, ApprovalReviewEvidence):
                evidence = ApprovalReviewEvidence.from_dict(evidence)
                object.__setattr__(self, "approval_review", evidence)
            if (
                evidence.run_id != self.run_id
                or evidence.invocation_id != self.invocation_id
                or evidence.capability_id != self.capability_id
                or evidence.capability_version != self.capability_version
                or evidence.action_id != self.action_id
                or evidence.arguments_digest != self.arguments_digest
                or evidence.principal_id != self.trusted_principal_id
                or evidence.principal_kind != self.trusted_principal_kind
                or evidence.authorization_subject_ref != self.trusted_authorization_subject_ref
                or evidence.delegation_ref != self.trusted_delegation_ref
                or evidence.tenant_id != self.trusted_tenant_id
            ):
                raise ContractValidationError("review evidence does not match invocation")

    def to_dict(self) -> dict[str, Any]:
        data = {
            "schema_version": self.schema_version,
            "invocation_id": self.invocation_id,
            "run_id": self.run_id,
            "step_id": self.step_id,
            "model_call_id": self.model_call_id,
            "capability_id": self.capability_id,
            "capability_version": self.capability_version,
            "action_id": self.action_id,
            "arguments": to_jsonable(self.arguments),
            "arguments_digest": self.arguments_digest,
            "trusted_principal_id": self.trusted_principal_id,
            "trusted_principal_kind": self.trusted_principal_kind,
            "trusted_authorization_subject_ref": self.trusted_authorization_subject_ref,
            "trusted_delegation_ref": self.trusted_delegation_ref,
            "trusted_tenant_id": self.trusted_tenant_id,
            "trusted_scopes": sorted(self.trusted_scopes),
            "idempotency_key": self.idempotency_key,
            "attempt": self.attempt,
            "deadline": self.deadline,
            "approval_ref": self.approval_ref,
        }
        if self.approval_review is not None:
            data["approval_review"] = self.approval_review.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: Any) -> ToolInvocation:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "invocation_id",
                "run_id",
                "step_id",
                "model_call_id",
                "capability_id",
                "capability_version",
                "action_id",
                "arguments",
                "arguments_digest",
                "trusted_principal_id",
                "trusted_principal_kind",
                "trusted_authorization_subject_ref",
                "trusted_delegation_ref",
                "trusted_tenant_id",
                "trusted_scopes",
                "idempotency_key",
                "attempt",
                "deadline",
                "approval_ref",
                "approval_review",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            invocation_id=data.get("invocation_id"),
            run_id=data.get("run_id"),
            step_id=data.get("step_id"),
            model_call_id=data.get("model_call_id"),
            capability_id=data.get("capability_id"),
            capability_version=data.get("capability_version"),
            action_id=data.get("action_id"),
            arguments=require_mapping(data.get("arguments", {}), "arguments"),
            arguments_digest=data.get("arguments_digest", ""),
            trusted_principal_id=data.get("trusted_principal_id"),
            trusted_principal_kind=data.get("trusted_principal_kind", "user"),
            trusted_authorization_subject_ref=data.get("trusted_authorization_subject_ref"),
            trusted_delegation_ref=data.get("trusted_delegation_ref"),
            trusted_tenant_id=data.get("trusted_tenant_id"),
            trusted_scopes=frozenset(
                require_sequence(data.get("trusted_scopes", []), "trusted_scopes")
            ),
            idempotency_key=data.get("idempotency_key"),
            attempt=data.get("attempt", 1),
            deadline=data.get("deadline"),
            approval_ref=data.get("approval_ref"),
            approval_review=(
                None
                if data.get("approval_review") is None
                else ApprovalReviewEvidence.from_dict(
                    require_mapping(data.get("approval_review"), "approval_review")
                )
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolResult:
    """归一化工具结果；``unknown_outcome`` 不得伪装成失败重试。"""

    invocation_id: str
    status: ToolStatus
    attempt: int = 1
    output: Mapping[str, Any] | None = None
    output_digest: str | None = None
    output_projection_version: str | None = None
    error_category: ToolErrorCategory | None = None
    error_code: str | None = None
    retryable: bool = False
    latency_ms: int | None = None
    provider_correlation: Mapping[str, Any] | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION
    artifact_ref: str | None = None
    artifact_bytes: int | None = None
    artifact_preview: str | None = None
    artifact_error: str | None = None
    effect_started: bool | None = None
    """Trusted adapter evidence: ``False`` proves no external effect was started.

    ``None`` keeps the pre-existing conservative classification. Only a
    ``FAILED``/``REJECTED`` result may declare ``False``; the Executor treats it
    as a definite local failure instead of an unknown outcome.
    """
    explicit_rejection: bool | None = None
    """Trusted adapter evidence that a sent attempt was explicitly refused.

    A provider response such as HTTP 429 rejects the request after it was sent:
    ``effect_started`` stays ``True`` so the attempt consumes external-call
    quota, while this evidence lets the Executor preserve the definite failure
    instead of converting it to ``UNKNOWN_OUTCOME``. It never authorizes a
    retry. ``None`` keeps the conservative classification for side effects.
    """

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.invocation_id, "invocation_id")
        if self.output_projection_version is not None:
            projection_version = require_non_empty_str(
                self.output_projection_version,
                "output_projection_version",
            )
            if projection_version != OUTPUT_PROJECTION_VERSION_V2:
                raise ContractValidationError("unsupported ToolResult output projection version")
        if not isinstance(self.status, ToolStatus):
            raise ContractValidationError("status must be a ToolStatus")
        require_int(self.attempt, "attempt", minimum=1)
        if not isinstance(self.retryable, bool):
            raise ContractValidationError("retryable must be a boolean")
        if self.output is not None:
            output = require_mapping(self.output, "output")
            check_payload_limit(output, limit=MAX_TOOL_OUTPUT_BYTES, label="tool output")
            frozen = freeze_json_object(output, label="tool output")
            expected = digest_json(frozen)
            if self.output_digest is not None:
                validate_digest(self.output_digest, "output_digest")
                if self.output_digest != expected:
                    raise ContractValidationError(
                        "output_digest does not match the canonical output"
                    )
            object.__setattr__(self, "output", frozen)
            object.__setattr__(self, "output_digest", expected)
        elif self.output_digest is not None:
            raise ContractValidationError("output_digest requires output")
        if self.status is ToolStatus.SUCCEEDED:
            if self.output is None:
                raise ContractValidationError("succeeded result must carry output")
            if self.error_category is not None or self.error_code is not None:
                raise ContractValidationError("succeeded result must not carry an error")
        else:
            if self.output is not None:
                raise ContractValidationError("non-success result must not carry output")
            if not isinstance(self.error_category, ToolErrorCategory):
                raise ContractValidationError("non-success result must carry error_category")
        if self.status is ToolStatus.UNKNOWN_OUTCOME and self.retryable:
            raise ContractValidationError("unknown_outcome must not be blindly retryable")
        if self.error_code is not None:
            require_non_empty_str(self.error_code, "error_code")
        if self.latency_ms is not None:
            require_int(self.latency_ms, "latency_ms", minimum=0)
        if self.provider_correlation is not None:
            assert_safe_public_payload(
                self.provider_correlation,
                label="provider correlation",
            )
            object.__setattr__(
                self,
                "provider_correlation",
                freeze_json_object(self.provider_correlation, label="provider_correlation"),
            )
        if self.artifact_ref is not None:
            if not is_artifact_ref(self.artifact_ref):
                raise ContractValidationError("artifact_ref must be artifact:sha256:<64 hex>")
            if self.artifact_bytes is None or self.artifact_preview is None:
                raise ContractValidationError(
                    "artifact_ref requires artifact_bytes and artifact_preview"
                )
            if self.artifact_error is not None:
                raise ContractValidationError(
                    "artifact_ref and artifact_error are mutually exclusive"
                )
        if self.artifact_ref is None and (
            self.artifact_bytes is not None or self.artifact_preview is not None
        ):
            raise ContractValidationError("artifact_bytes/artifact_preview require artifact_ref")
        if self.artifact_bytes is not None:
            require_int(self.artifact_bytes, "artifact_bytes", minimum=0)
        if self.artifact_preview is not None:
            if not isinstance(self.artifact_preview, str) or not self.artifact_preview:
                raise ContractValidationError("artifact_preview must be a non-empty string")
            if len(self.artifact_preview) > MAX_ARTIFACT_PREVIEW_CHARS + 1:
                raise ContractValidationError("artifact_preview is outside its bounded contract")
        if self.artifact_error is not None:
            require_non_empty_str(self.artifact_error, "artifact_error")
        if self.effect_started is not None:
            if not isinstance(self.effect_started, bool):
                raise ContractValidationError("effect_started must be a boolean")
            if self.status is ToolStatus.SUCCEEDED:
                raise ContractValidationError("succeeded result must not declare effect_started")
        if self.explicit_rejection is not None:
            if not isinstance(self.explicit_rejection, bool):
                raise ContractValidationError("explicit_rejection must be a boolean")
            if self.status not in {ToolStatus.FAILED, ToolStatus.REJECTED}:
                raise ContractValidationError(
                    "explicit_rejection requires a failed or rejected result"
                )

    @property
    def succeeded(self) -> bool:
        return self.status is ToolStatus.SUCCEEDED

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "invocation_id": self.invocation_id,
            "status": self.status.value,
            "attempt": self.attempt,
            "output": to_jsonable(self.output),
            "output_digest": self.output_digest,
            **(
                {"output_projection_version": self.output_projection_version}
                if self.output_projection_version is not None
                else {}
            ),
            "error_category": None if self.error_category is None else self.error_category.value,
            "error_code": self.error_code,
            "retryable": self.retryable,
            "latency_ms": self.latency_ms,
            "provider_correlation": to_jsonable(self.provider_correlation),
            **(
                {
                    "artifact_ref": self.artifact_ref,
                    "artifact_bytes": self.artifact_bytes,
                    "artifact_preview": self.artifact_preview,
                }
                if self.artifact_ref is not None
                else {}
            ),
            **({"artifact_error": self.artifact_error} if self.artifact_error is not None else {}),
            **({"effect_started": self.effect_started} if self.effect_started is not None else {}),
            **(
                {"explicit_rejection": self.explicit_rejection}
                if self.explicit_rejection is not None
                else {}
            ),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ToolResult:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "invocation_id",
                "status",
                "attempt",
                "output",
                "output_digest",
                "output_projection_version",
                "error_category",
                "error_code",
                "retryable",
                "latency_ms",
                "provider_correlation",
                "artifact_ref",
                "artifact_bytes",
                "artifact_preview",
                "artifact_error",
                "effect_started",
                "explicit_rejection",
            },
        )
        raw_output = data.get("output")
        raw_category = data.get("error_category")
        raw_correlation = data.get("provider_correlation")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            invocation_id=data.get("invocation_id"),
            status=ToolStatus(require_non_empty_str(data.get("status"), "status")),
            attempt=data.get("attempt", 1),
            output=None if raw_output is None else require_mapping(raw_output, "output"),
            output_digest=require_optional_str(data.get("output_digest"), "output_digest"),
            output_projection_version=require_optional_str(
                data.get("output_projection_version"),
                "output_projection_version",
            ),
            error_category=(
                None
                if raw_category is None
                else ToolErrorCategory(require_non_empty_str(raw_category, "error_category"))
            ),
            error_code=require_optional_str(data.get("error_code"), "error_code"),
            retryable=bool(data.get("retryable", False)),
            latency_ms=data.get("latency_ms"),
            provider_correlation=(
                None
                if raw_correlation is None
                else require_mapping(raw_correlation, "provider_correlation")
            ),
            artifact_ref=require_optional_str(data.get("artifact_ref"), "artifact_ref"),
            artifact_bytes=data.get("artifact_bytes"),
            artifact_preview=require_optional_str(
                data.get("artifact_preview"),
                "artifact_preview",
            ),
            artifact_error=require_optional_str(data.get("artifact_error"), "artifact_error"),
            effect_started=(
                None if data.get("effect_started") is None else bool(data.get("effect_started"))
            ),
            explicit_rejection=(
                None
                if data.get("explicit_rejection") is None
                else bool(data.get("explicit_rejection"))
            ),
        )
