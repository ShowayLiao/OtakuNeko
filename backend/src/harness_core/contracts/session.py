"""Session 边界与服务端 Runtime 命令契约。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from .codec import (
    CURRENT_SCHEMA_VERSION,
    ContractValidationError,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_supported_version,
    validate_digest,
)
from .context import ContextMessage, MessageRole, SourceKind, TrustLabel
from .execution import ExecutionContext, RunRequest, RunState
from .identity import PrincipalKind, normalize_identity_binding


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandActor:
    """由认证边界提供的命令主体；不从 RunRequest 或模型输出推导。"""

    principal_id: str
    tenant_id: str
    session_id: str | None
    run_kind: Literal["conversation", "task", "child"] = "conversation"
    task_query_id: str | None = None
    parent_run_id: str | None = None
    parent_step_id: str | None = None
    principal_kind: PrincipalKind = "user"
    authorization_subject_ref: str | None = None
    delegation_ref: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.principal_id, "actor.principal_id")
        require_non_empty_str(self.tenant_id, "actor.tenant_id")
        if self.run_kind == "conversation":
            require_non_empty_str(self.session_id, "actor.session_id")
            if self.task_query_id is not None:
                raise ContractValidationError("conversation actor must not carry task_query_id")
        elif self.run_kind == "task":
            if self.session_id is not None:
                raise ContractValidationError("task actor must not carry session_id")
            require_non_empty_str(self.task_query_id, "actor.task_query_id")
            if self.parent_run_id is not None or self.parent_step_id is not None:
                raise ContractValidationError("task actor must not carry parent Run fields")
        elif self.run_kind == "child":
            if self.session_id is not None or self.task_query_id is not None:
                raise ContractValidationError("child actor must not carry Session or Task Query")
            require_non_empty_str(self.parent_run_id, "actor.parent_run_id")
            require_non_empty_str(self.parent_step_id, "actor.parent_step_id")
            if self.schema_version == "1.0":
                object.__setattr__(self, "schema_version", "1.1")
        else:
            raise ContractValidationError("run_kind must be conversation, task, or child")
        if self.run_kind == "conversation" and (
            self.parent_run_id is not None or self.parent_step_id is not None
        ):
            raise ContractValidationError("conversation actor must not carry parent Run fields")
        for name in ("parent_run_id", "parent_step_id"):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, f"actor.{name}")
        subject_ref = normalize_identity_binding(
            principal_id=self.principal_id,
            principal_kind=self.principal_kind,
            authorization_subject_ref=self.authorization_subject_ref,
            delegation_ref=self.delegation_ref,
        )
        object.__setattr__(self, "authorization_subject_ref", subject_ref)

    @property
    def owner_ref(self) -> str:
        return self.authorization_subject_ref or self.principal_id

    def require_session_id(self) -> str:
        if self.run_kind != "conversation" or self.session_id is None:
            raise ContractValidationError("this command requires a Conversation Session")
        return self.session_id

    def same_execution_identity(self, other: CommandActor) -> bool:
        return (
            self.principal_id,
            self.principal_kind,
            self.authorization_subject_ref,
            self.delegation_ref,
            self.tenant_id,
            self.run_kind,
            self.session_id,
            self.task_query_id,
            self.parent_run_id,
            self.parent_step_id,
        ) == (
            other.principal_id,
            other.principal_kind,
            other.authorization_subject_ref,
            other.delegation_ref,
            other.tenant_id,
            other.run_kind,
            other.session_id,
            other.task_query_id,
            other.parent_run_id,
            other.parent_step_id,
        )

    def to_dict(self) -> dict[str, Any]:
        values = {
            "schema_version": self.schema_version,
            "principal_id": self.principal_id,
            "tenant_id": self.tenant_id,
            "session_id": self.session_id,
            "run_kind": self.run_kind,
            "task_query_id": self.task_query_id,
            "principal_kind": self.principal_kind,
            "authorization_subject_ref": self.authorization_subject_ref,
            "delegation_ref": self.delegation_ref,
        }
        if self.run_kind == "child":
            values["parent_run_id"] = self.parent_run_id
            values["parent_step_id"] = self.parent_step_id
        return values

    @classmethod
    def from_dict(cls, data: Any) -> CommandActor:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "principal_id",
                "tenant_id",
                "session_id",
                "run_kind",
                "task_query_id",
                "principal_kind",
                "authorization_subject_ref",
                "delegation_ref",
                "parent_run_id",
                "parent_step_id",
            },
        )
        return cls(**dict(data))


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateRunCommand:
    command_id: str
    expected_state_version: int
    actor: CommandActor
    request: RunRequest
    execution_context: ExecutionContext
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.command_id, "command_id")
        require_int(self.expected_state_version, "expected_state_version", minimum=0)
        if self.expected_state_version != 0:
            raise ContractValidationError("create_run expected_state_version must be 0")
        if not isinstance(self.actor, CommandActor):
            raise ContractValidationError("actor must be a CommandActor")
        if not isinstance(self.request, RunRequest):
            raise ContractValidationError("request must be a RunRequest")
        if not isinstance(self.execution_context, ExecutionContext):
            raise ContractValidationError("execution_context must be an ExecutionContext")
        context = self.execution_context
        if (
            context.run_kind != "conversation"
            or context.session_id is None
            or self.actor.run_kind != "conversation"
            or self.actor.session_id is None
            or self.actor.principal_id != context.principal_id
            or self.actor.principal_kind != context.principal_kind
            or self.actor.authorization_subject_ref != context.authorization_subject_ref
            or self.actor.delegation_ref != context.delegation_ref
            or self.actor.tenant_id != context.tenant_id
            or self.actor.session_id != context.session_id
            or self.request.session_id != context.session_id
        ):
            raise ContractValidationError("actor, request, and execution_context must agree")
        if self.command_id != self.request.client_request_id:
            raise ContractValidationError("create_run command_id must equal client_request_id")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "kind": "create_run",
            "command_id": self.command_id,
            "expected_state_version": self.expected_state_version,
            "actor": self.actor.to_dict(),
            "request": self.request.to_dict(),
            "execution_context": self.execution_context.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> CreateRunCommand:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "kind",
                "command_id",
                "expected_state_version",
                "actor",
                "request",
                "execution_context",
            },
        )
        if data.get("kind") != "create_run":
            raise ContractValidationError("kind must be create_run")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            command_id=data.get("command_id"),
            expected_state_version=data.get("expected_state_version"),
            actor=CommandActor.from_dict(require_mapping(data.get("actor"), "actor")),
            request=RunRequest.from_dict(require_mapping(data.get("request"), "request")),
            execution_context=ExecutionContext.from_dict(
                require_mapping(data.get("execution_context"), "execution_context")
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class CancelRunCommand:
    command_id: str
    expected_state_version: int
    actor: CommandActor
    run_id: str
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.command_id, "command_id")
        require_int(self.expected_state_version, "expected_state_version", minimum=1)
        if not isinstance(self.actor, CommandActor):
            raise ContractValidationError("actor must be a CommandActor")
        require_non_empty_str(self.run_id, "run_id")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "kind": "request_cancel",
            "command_id": self.command_id,
            "expected_state_version": self.expected_state_version,
            "actor": self.actor.to_dict(),
            "run_id": self.run_id,
        }

    @classmethod
    def from_dict(cls, data: Any) -> CancelRunCommand:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "kind",
                "command_id",
                "expected_state_version",
                "actor",
                "run_id",
            },
        )
        if data.get("kind") != "request_cancel":
            raise ContractValidationError("kind must be request_cancel")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            command_id=data.get("command_id"),
            expected_state_version=data.get("expected_state_version"),
            actor=CommandActor.from_dict(require_mapping(data.get("actor"), "actor")),
            run_id=data.get("run_id"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class CancelCommandReceipt:
    """Durable idempotency receipt for a cancel command; stores no request payload."""

    command_id: str
    command_digest: str
    run_id: str
    state: RunState
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.command_id, "command_id")
        validate_digest(self.command_digest, "command_digest")
        require_non_empty_str(self.run_id, "run_id")
        if not isinstance(self.state, RunState) or self.state.run_id != self.run_id:
            raise ContractValidationError("receipt state must match run_id")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command_id": self.command_id,
            "command_digest": self.command_digest,
            "run_id": self.run_id,
            "state": self.state.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> CancelCommandReceipt:
        reject_unknown_fields(
            data,
            {"schema_version", "command_id", "command_digest", "run_id", "state"},
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            command_id=data.get("command_id"),
            command_digest=data.get("command_digest"),
            run_id=data.get("run_id"),
            state=RunState.from_dict(require_mapping(data.get("state"), "state")),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class PauseRunCommand:
    """已鉴权的主动暂停命令；命令只请求 Runtime 在安全点提交暂停等待。"""

    command_id: str
    expected_state_version: int
    actor: CommandActor
    run_id: str
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.command_id, "command_id")
        require_int(self.expected_state_version, "expected_state_version", minimum=1)
        if not isinstance(self.actor, CommandActor):
            raise ContractValidationError("actor must be a CommandActor")
        require_non_empty_str(self.run_id, "run_id")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "kind": "request_pause",
            "command_id": self.command_id,
            "expected_state_version": self.expected_state_version,
            "actor": self.actor.to_dict(),
            "run_id": self.run_id,
        }

    @classmethod
    def from_dict(cls, data: Any) -> PauseRunCommand:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "kind",
                "command_id",
                "expected_state_version",
                "actor",
                "run_id",
            },
        )
        if data.get("kind") != "request_pause":
            raise ContractValidationError("kind must be request_pause")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            command_id=data.get("command_id"),
            expected_state_version=data.get("expected_state_version"),
            actor=CommandActor.from_dict(require_mapping(data.get("actor"), "actor")),
            run_id=data.get("run_id"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class PauseCommandReceipt:
    """暂停命令的持久幂等 receipt；保存请求时的 Run 状态。"""

    command_id: str
    command_digest: str
    run_id: str
    state: RunState
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.command_id, "command_id")
        validate_digest(self.command_digest, "command_digest")
        require_non_empty_str(self.run_id, "run_id")
        if not isinstance(self.state, RunState) or self.state.run_id != self.run_id:
            raise ContractValidationError("receipt state must match run_id")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command_id": self.command_id,
            "command_digest": self.command_digest,
            "run_id": self.run_id,
            "state": self.state.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> PauseCommandReceipt:
        reject_unknown_fields(
            data,
            {"schema_version", "command_id", "command_digest", "run_id", "state"},
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            command_id=data.get("command_id"),
            command_digest=data.get("command_digest"),
            run_id=data.get("run_id"),
            state=RunState.from_dict(require_mapping(data.get("state"), "state")),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ResumeCommandReceipt:
    """Durable idempotency receipt for a browser Resume command."""

    command_id: str
    command_digest: str
    run_id: str
    state: RunState
    phase: Literal["claimed", "completed"] = "claimed"
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.command_id, "command_id")
        validate_digest(self.command_digest, "command_digest")
        require_non_empty_str(self.run_id, "run_id")
        if not isinstance(self.state, RunState) or self.state.run_id != self.run_id:
            raise ContractValidationError("receipt state must match run_id")
        if self.phase not in {"claimed", "completed"}:
            raise ContractValidationError("resume receipt phase must be claimed or completed")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command_id": self.command_id,
            "command_digest": self.command_digest,
            "run_id": self.run_id,
            "state": self.state.to_dict(),
            "phase": self.phase,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ResumeCommandReceipt:
        reject_unknown_fields(
            data,
            {"schema_version", "command_id", "command_digest", "run_id", "state", "phase"},
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            command_id=data.get("command_id"),
            command_digest=data.get("command_digest"),
            run_id=data.get("run_id"),
            state=RunState.from_dict(require_mapping(data.get("state"), "state")),
            phase=data.get("phase", "completed"),
        )


def validate_history_projection(history: tuple[ContextMessage, ...]) -> None:
    """历史投影只允许不可信的 user/assistant 数据，不接纳工具或系统指令。"""
    allowed_sources = {
        SourceKind.SESSION_HISTORY,
        SourceKind.SESSION_SUMMARY,
        SourceKind.SESSION_INDEX,
    }
    for message in history:
        if (
            message.role not in {MessageRole.USER, MessageRole.ASSISTANT}
            or message.source.kind not in allowed_sources
            or message.trust is not TrustLabel.UNTRUSTED_DATA
        ):
            raise ContractValidationError("history must contain untrusted session messages")


__all__ = [
    "CancelCommandReceipt",
    "CancelRunCommand",
    "CommandActor",
    "CreateRunCommand",
    "PauseCommandReceipt",
    "PauseRunCommand",
    "ResumeCommandReceipt",
    "validate_history_projection",
]
