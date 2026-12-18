"""Versioned, business-neutral Task Query admission contracts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

from .codec import (
    MAX_PAYLOAD_BYTES,
    ContractValidationError,
    JsonValue,
    check_payload_limit,
    format_utc,
    freeze_json_object,
    parse_utc,
    reject_unknown_fields,
    require_mapping,
    require_non_empty_str,
    require_optional_str,
    require_sequence,
    require_supported_version,
    to_jsonable,
    validate_digest,
)
from .execution import RunBudget, assert_no_authority_fields
from .identity import normalize_identity_binding
from .reasoning import ReasoningSelection, parse_reasoning_selection

TASK_QUERY_SCHEMA_VERSION = "1.0"
TaskQueryKey = tuple[str, str, str | None, str]


class TaskQueryStatus(StrEnum):
    ACCEPTED = "accepted"
    WAITING_DEPENDENCY = "waiting_dependency"
    READY = "ready"
    RUN_BOUND = "run_bound"
    CLOSED = "closed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class TaskQueryConflictError(ContractValidationError):
    """A scoped submission key or generated query ID conflicts with prior data."""


class TaskQueryQueueFullError(ContractValidationError):
    """The trusted bounded Task Query queue has no admission capacity."""


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskRunStart:
    """Identity-free, versioned task start envelope derived from a trusted Query."""

    query_id: str
    profile_id: str
    profile_version: str
    input_ref: Mapping[str, JsonValue]
    input_version: str
    budget: RunBudget
    deadline: str
    reasoning: ReasoningSelection | None = None
    schema_version: str = TASK_QUERY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("query_id", "profile_id", "profile_version", "input_version"):
            require_non_empty_str(getattr(self, name), name)
        frozen_ref = freeze_json_object(self.input_ref, label="input_ref")
        assert_no_authority_fields(frozen_ref, label="input_ref")
        reject_unknown_fields(frozen_ref, {"kind", "ref"})
        require_non_empty_str(frozen_ref.get("kind"), "input_ref.kind")
        require_non_empty_str(frozen_ref.get("ref"), "input_ref.ref")
        object.__setattr__(self, "input_ref", frozen_ref)
        if not isinstance(self.budget, RunBudget):
            raise ContractValidationError("budget must be a RunBudget")
        object.__setattr__(self, "deadline", format_utc(parse_utc(self.deadline, "deadline")))
        object.__setattr__(self, "reasoning", parse_reasoning_selection(self.reasoning))
        check_payload_limit(self.to_dict(), limit=MAX_PAYLOAD_BYTES, label="TaskRunStart")

    @classmethod
    def from_query(cls, *, query_id: str, request: TaskQueryRequest) -> TaskRunStart:
        return cls(
            query_id=query_id,
            profile_id=request.profile_id,
            profile_version=request.profile_version,
            input_ref=request.input_ref,
            input_version=request.input_version,
            budget=request.budget,
            deadline=request.deadline,
            reasoning=request.reasoning,
        )

    def to_dict(self) -> dict[str, Any]:
        result = {
            "schema_version": self.schema_version,
            "query_id": self.query_id,
            "profile_id": self.profile_id,
            "profile_version": self.profile_version,
            "input_ref": to_jsonable(self.input_ref),
            "input_version": self.input_version,
            "budget": self.budget.to_dict(),
            "deadline": self.deadline,
        }
        if self.reasoning is not None:
            result["reasoning"] = self.reasoning.value
        return result

    @classmethod
    def from_dict(cls, data: Any) -> TaskRunStart:
        data = require_mapping(data, "TaskRunStart")
        assert_no_authority_fields(data, label="TaskRunStart")
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "query_id",
                "profile_id",
                "profile_version",
                "input_ref",
                "input_version",
                "budget",
                "deadline",
                "reasoning",
            },
        )
        return cls(
            schema_version=data.get("schema_version", TASK_QUERY_SCHEMA_VERSION),
            query_id=data.get("query_id"),
            profile_id=data.get("profile_id"),
            profile_version=data.get("profile_version"),
            input_ref=require_mapping(data.get("input_ref"), "input_ref"),
            input_version=data.get("input_version"),
            budget=RunBudget.from_dict(data.get("budget")),
            deadline=data.get("deadline"),
            reasoning=data.get("reasoning"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskQueryAuthority:
    """Server-verified producer and actor binding, supplied outside the request."""

    producer_id: str
    tenant_id: str
    principal_id: str
    principal_kind: Literal["user", "system"]
    authorization_subject_ref: str | None
    delegation_ref: str | None
    authorization_version: str
    schema_version: str = TASK_QUERY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("producer_id", "tenant_id", "principal_id", "authorization_version"):
            require_non_empty_str(getattr(self, name), name)
        subject_ref = normalize_identity_binding(
            principal_id=self.principal_id,
            principal_kind=self.principal_kind,
            authorization_subject_ref=self.authorization_subject_ref,
            delegation_ref=self.delegation_ref,
        )
        object.__setattr__(self, "authorization_subject_ref", subject_ref)

    def scope_key(self, submission_key: str) -> TaskQueryKey:
        return (
            self.tenant_id,
            self.producer_id,
            self.authorization_subject_ref,
            require_non_empty_str(submission_key, "submission_key"),
        )

    def digest_fields(self) -> dict[str, Any]:
        """Identity and authorization version bound to the accepted request digest."""
        return {
            "schema_version": self.schema_version,
            "producer_id": self.producer_id,
            "tenant_id": self.tenant_id,
            "principal_id": self.principal_id,
            "principal_kind": self.principal_kind,
            "authorization_subject_ref": self.authorization_subject_ref,
            "delegation_ref": self.delegation_ref,
            "authorization_version": self.authorization_version,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskQueryRequest:
    """An independent task envelope; it deliberately has no Session or identity fields."""

    submission_key: str
    profile_id: str
    profile_version: str
    input_ref: Mapping[str, JsonValue]
    input_version: str
    budget: RunBudget
    deadline: str
    dependencies: tuple[str, ...] = ()
    mutex_key: str | None = None
    priority: int = 0
    reasoning: ReasoningSelection | None = None
    schema_version: str = TASK_QUERY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("submission_key", "profile_id", "profile_version", "input_version"):
            require_non_empty_str(getattr(self, name), name)
        frozen_ref = freeze_json_object(self.input_ref, label="input_ref")
        assert_no_authority_fields(frozen_ref, label="input_ref")
        reject_unknown_fields(frozen_ref, {"kind", "ref"})
        require_non_empty_str(frozen_ref.get("kind"), "input_ref.kind")
        require_non_empty_str(frozen_ref.get("ref"), "input_ref.ref")
        object.__setattr__(self, "input_ref", frozen_ref)
        if not isinstance(self.budget, RunBudget):
            raise ContractValidationError("budget must be a RunBudget")
        object.__setattr__(self, "deadline", format_utc(parse_utc(self.deadline, "deadline")))
        object.__setattr__(self, "reasoning", parse_reasoning_selection(self.reasoning))

        dependencies = tuple(
            require_non_empty_str(value, "dependencies item")
            for value in require_sequence(self.dependencies, "dependencies")
        )
        if len(dependencies) != len(set(dependencies)):
            raise ContractValidationError("dependencies must not contain duplicates")
        object.__setattr__(self, "dependencies", tuple(sorted(dependencies)))
        if self.mutex_key is not None:
            require_non_empty_str(self.mutex_key, "mutex_key")
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise ContractValidationError("priority must be an integer")
        check_payload_limit(self.to_dict(), limit=MAX_PAYLOAD_BYTES, label="TaskQueryRequest")

    def to_dict(self) -> dict[str, Any]:
        result = {
            "schema_version": self.schema_version,
            "submission_key": self.submission_key,
            "profile_id": self.profile_id,
            "profile_version": self.profile_version,
            "input_ref": self.input_ref,
            "input_version": self.input_version,
            "budget": self.budget.to_dict(),
            "deadline": self.deadline,
            "dependencies": list(self.dependencies),
            "mutex_key": self.mutex_key,
            "priority": self.priority,
        }
        if self.reasoning is not None:
            result["reasoning"] = self.reasoning.value
        return result

    @classmethod
    def from_dict(cls, data: Any) -> TaskQueryRequest:
        data = require_mapping(data, "TaskQueryRequest")
        assert_no_authority_fields(data, label="TaskQueryRequest")
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "submission_key",
                "profile_id",
                "profile_version",
                "input_ref",
                "input_version",
                "budget",
                "deadline",
                "dependencies",
                "mutex_key",
                "priority",
                "reasoning",
            },
        )
        return cls(
            schema_version=data.get("schema_version", TASK_QUERY_SCHEMA_VERSION),
            submission_key=data.get("submission_key"),
            profile_id=data.get("profile_id"),
            profile_version=data.get("profile_version"),
            input_ref=data.get("input_ref"),
            input_version=data.get("input_version"),
            budget=RunBudget.from_dict(data.get("budget")),
            deadline=data.get("deadline"),
            dependencies=require_sequence(data.get("dependencies", ()), "dependencies"),
            mutex_key=data.get("mutex_key"),
            priority=data.get("priority", 0),
            reasoning=data.get("reasoning"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskQueryReceipt:
    """Scoped receipt for reconciling an admission whose response was lost."""

    query_id: str
    producer_id: str
    tenant_id: str
    authorization_subject_ref: str | None
    submission_key: str
    request_digest: str
    status: TaskQueryStatus
    run_id: str | None = None
    result_ref: str | None = None
    schema_version: str = TASK_QUERY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("query_id", "producer_id", "tenant_id", "submission_key"):
            require_non_empty_str(getattr(self, name), name)
        if self.authorization_subject_ref is not None:
            require_non_empty_str(self.authorization_subject_ref, "authorization_subject_ref")
        validate_digest(self.request_digest, "request_digest")
        if self.run_id is not None:
            require_non_empty_str(self.run_id, "run_id")
        if self.result_ref is not None:
            require_non_empty_str(self.result_ref, "result_ref")
        if self.status is TaskQueryStatus.RUN_BOUND:
            if self.run_id is None or self.result_ref is not None:
                raise ContractValidationError("run_bound receipt requires run_id and no result_ref")
        elif self.status is TaskQueryStatus.CLOSED:
            if self.run_id is None or self.result_ref is None:
                raise ContractValidationError("closed receipt requires run_id and result_ref")
        elif self.run_id is not None or self.result_ref is not None:
            raise ContractValidationError("unbound receipt must not carry run_id or result_ref")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "query_id": self.query_id,
            "producer_id": self.producer_id,
            "tenant_id": self.tenant_id,
            "authorization_subject_ref": self.authorization_subject_ref,
            "submission_key": self.submission_key,
            "request_digest": self.request_digest,
            "status": self.status.value,
            "run_id": self.run_id,
            "result_ref": self.result_ref,
        }

    @classmethod
    def from_dict(cls, data: Any) -> TaskQueryReceipt:
        data = require_mapping(data, "TaskQueryReceipt")
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "query_id",
                "producer_id",
                "tenant_id",
                "authorization_subject_ref",
                "submission_key",
                "request_digest",
                "status",
                "run_id",
                "result_ref",
            },
        )
        try:
            status = TaskQueryStatus(data.get("status"))
        except (TypeError, ValueError) as exc:
            raise ContractValidationError("unsupported Task Query status") from exc
        return cls(
            schema_version=data.get("schema_version", TASK_QUERY_SCHEMA_VERSION),
            query_id=data.get("query_id"),
            producer_id=data.get("producer_id"),
            tenant_id=data.get("tenant_id"),
            authorization_subject_ref=data.get("authorization_subject_ref"),
            submission_key=data.get("submission_key"),
            request_digest=data.get("request_digest"),
            status=status,
            run_id=require_optional_str(data.get("run_id"), "run_id"),
            result_ref=require_optional_str(data.get("result_ref"), "result_ref"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskQueryRecord:
    """In-process store record joining the request, trusted binding, and receipt."""

    authority: TaskQueryAuthority
    request: TaskQueryRequest
    receipt: TaskQueryReceipt

    def __post_init__(self) -> None:
        if self.receipt.producer_id != self.authority.producer_id:
            raise ContractValidationError("receipt producer does not match trusted authority")
        if self.receipt.tenant_id != self.authority.tenant_id:
            raise ContractValidationError("receipt tenant does not match trusted authority")
        if self.receipt.authorization_subject_ref != self.authority.authorization_subject_ref:
            raise ContractValidationError("receipt subject does not match trusted authority")
        if self.receipt.submission_key != self.request.submission_key:
            raise ContractValidationError("receipt key does not match Task Query request")

    @property
    def scope_key(self) -> TaskQueryKey:
        return self.authority.scope_key(self.request.submission_key)


__all__ = [
    "TASK_QUERY_SCHEMA_VERSION",
    "TaskQueryAuthority",
    "TaskQueryConflictError",
    "TaskQueryKey",
    "TaskQueryRecord",
    "TaskQueryReceipt",
    "TaskQueryRequest",
    "TaskQueryStatus",
]
