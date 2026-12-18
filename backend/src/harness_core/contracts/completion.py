"""Completion Hook 契约：成功候选通过既有校验后、终态事务前的类型化接受/受限继续。"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from harness_core.contracts.codec import (
    ContractValidationError,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_supported_version,
    validate_digest,
)
from harness_core.contracts.execution import PermissionMode, RunBudget

CURRENT_SCHEMA_VERSION = "1.0"

_REASON_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_MAX_FINAL_CONTENT_CHARS = 16_000
_MAX_INSTRUCTION_CHARS = 1_000
_RUN_KINDS = frozenset({"conversation", "task", "child"})


def completion_digest(content: str) -> str:
    """成功候选的稳定摘要；用于阻止同一候选被重复续跑。"""

    require_non_empty_str(content, "content")
    return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


def require_completion_reason_code(value: str, label: str = "reason_code") -> str:
    if not isinstance(value, str) or not _REASON_CODE.fullmatch(value):
        raise ContractValidationError(f"{label} must match {_REASON_CODE.pattern}")
    return value


class CompletionDecision(StrEnum):
    ACCEPT = "accept"
    CONTINUE = "continue"


@dataclass(frozen=True, slots=True, kw_only=True)
class CompletionRequest:
    """给 Completion Hook 的只读成功候选投影（不含 reasoning、密钥或 provider payload）。"""

    run_id: str
    run_kind: str
    state_version: int
    final_content: str
    final_digest: str
    permission_mode: PermissionMode
    budget: RunBudget
    model_calls: int
    tool_calls: int
    continuation_count: int
    max_continuations: int
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.run_id, "run_id")
        require_non_empty_str(self.run_kind, "run_kind")
        if self.run_kind not in _RUN_KINDS:
            raise ContractValidationError("run_kind is not supported")
        require_int(self.state_version, "state_version", minimum=1)
        require_non_empty_str(self.final_content, "final_content")
        if len(self.final_content) > _MAX_FINAL_CONTENT_CHARS:
            raise ContractValidationError("final_content is too long")
        validate_digest(self.final_digest, "final_digest")
        if not isinstance(self.permission_mode, PermissionMode):
            raise ContractValidationError("permission_mode must be a PermissionMode")
        if not isinstance(self.budget, RunBudget):
            raise ContractValidationError("budget must be a RunBudget")
        require_int(self.model_calls, "model_calls", minimum=0)
        require_int(self.tool_calls, "tool_calls", minimum=0)
        require_int(self.continuation_count, "continuation_count", minimum=0)
        require_int(self.max_continuations, "max_continuations", minimum=0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "run_kind": self.run_kind,
            "state_version": self.state_version,
            "final_content": self.final_content,
            "final_digest": self.final_digest,
            "permission_mode": self.permission_mode.value,
            "budget": self.budget.to_dict(),
            "model_calls": self.model_calls,
            "tool_calls": self.tool_calls,
            "continuation_count": self.continuation_count,
            "max_continuations": self.max_continuations,
        }

    @classmethod
    def from_dict(cls, data: Any) -> CompletionRequest:
        reject_unknown_fields(
            data,
            set(cls.__dataclass_fields__),
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            run_id=data.get("run_id"),
            run_kind=data.get("run_kind"),
            state_version=data.get("state_version"),
            final_content=data.get("final_content"),
            final_digest=data.get("final_digest"),
            permission_mode=PermissionMode(data.get("permission_mode")),
            budget=RunBudget.from_dict(require_mapping(data.get("budget"), "budget")),
            model_calls=data.get("model_calls"),
            tool_calls=data.get("tool_calls"),
            continuation_count=data.get("continuation_count"),
            max_continuations=data.get("max_continuations"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class CompletionSuggestion:
    """Hook 结果：接受终态，或请求一次受限续跑。"""

    decision: CompletionDecision
    instruction: str | None = None
    reason_code: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.decision, CompletionDecision):
            raise ContractValidationError("decision must be a CompletionDecision")
        if self.reason_code is not None:
            require_completion_reason_code(self.reason_code)
        if self.decision is CompletionDecision.CONTINUE:
            if self.instruction is None:
                raise ContractValidationError("continue requires an instruction")
            require_non_empty_str(self.instruction, "instruction")
            if len(self.instruction) > _MAX_INSTRUCTION_CHARS:
                raise ContractValidationError("instruction is too long")
        elif self.instruction is not None:
            raise ContractValidationError("accept must not carry an instruction")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": CURRENT_SCHEMA_VERSION,
            "decision": self.decision.value,
            "instruction": self.instruction,
            "reason_code": self.reason_code,
        }


__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "CompletionDecision",
    "CompletionRequest",
    "CompletionSuggestion",
    "completion_digest",
    "require_completion_reason_code",
]
