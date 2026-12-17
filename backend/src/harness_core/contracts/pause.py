"""P6 安全暂停 Hook 的契约：只读状态快照与类型化暂停建议。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from harness_core.contracts.codec import (
    CURRENT_SCHEMA_VERSION,
    require_int,
    require_non_empty_str,
    require_supported_version,
)
from harness_core.contracts.execution import PermissionMode, RunBudget, RunStatus

_REASON_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_MAX_PAUSE_REF_CHARS = 128


def require_pause_reason_code(value: Any, label: str = "reason_code") -> str:
    text = require_non_empty_str(value, label)
    if not _REASON_CODE.match(text):
        raise ValueError(f"{label} must match [a-z][a-z0-9_]{{0,63}}")
    return text


class PauseSuggestionDecision(StrEnum):
    ABSTAIN = "abstain"
    PAUSE = "pause"


@dataclass(frozen=True, slots=True, kw_only=True)
class PauseHookRequest:
    """Runtime 在安全点交给 `run.pause` Hook 的只读状态快照。"""

    run_id: str
    run_kind: str
    state_version: int
    status: RunStatus
    permission_mode: PermissionMode
    budget: RunBudget
    current_step_id: str | None = None
    pending_invocation_ref: str | None = None
    pending_approval_ref: str | None = None
    pending_question_ref: str | None = None
    pending_child_intent_ref: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.run_id, "run_id")
        if self.run_kind not in {"conversation", "task", "child"}:
            raise ValueError("invalid run_kind")
        require_int(self.state_version, "state_version", minimum=0)
        if not isinstance(self.status, RunStatus):
            raise ValueError("status must be a RunStatus")
        if not isinstance(self.permission_mode, PermissionMode):
            raise ValueError("permission_mode must be a PermissionMode")
        if not isinstance(self.budget, RunBudget):
            raise ValueError("budget must be a RunBudget")
        for name in (
            "current_step_id",
            "pending_invocation_ref",
            "pending_approval_ref",
            "pending_question_ref",
            "pending_child_intent_ref",
        ):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "run_kind": self.run_kind,
            "state_version": self.state_version,
            "status": self.status.value,
            "permission_mode": self.permission_mode.value,
            "budget": self.budget.to_dict(),
            "current_step_id": self.current_step_id,
            "pending_invocation_ref": self.pending_invocation_ref,
            "pending_approval_ref": self.pending_approval_ref,
            "pending_question_ref": self.pending_question_ref,
            "pending_child_intent_ref": self.pending_child_intent_ref,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class PauseSuggestion:
    """Hook 的类型化建议；只有 `pause` 才能触发 Runtime 的暂停判断。"""

    decision: PauseSuggestionDecision
    reason_code: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        if not isinstance(self.decision, PauseSuggestionDecision):
            raise ValueError("decision must be a PauseSuggestionDecision")
        if self.reason_code is not None:
            require_pause_reason_code(self.reason_code)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "schema_version": self.schema_version,
            "decision": self.decision.value,
        }
        if self.reason_code is not None:
            data["reason_code"] = self.reason_code
        return data

    @classmethod
    def from_dict(cls, data: Any) -> PauseSuggestion:
        if not isinstance(data, dict):
            raise ValueError("pause suggestion must be a mapping")
        decision = data.get("decision")
        if not isinstance(decision, str):
            raise ValueError("pause suggestion decision must be a string")
        return cls(
            decision=PauseSuggestionDecision(decision),
            reason_code=data.get("reason_code"),
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
        )


def pause_ref(extension_id: str) -> str:
    """Hook 驱动的暂停等待引用；有界且只含安全标识符。"""

    text = f"hook:{require_non_empty_str(extension_id, 'extension_id')}"
    if len(text) > _MAX_PAUSE_REF_CHARS:
        raise ValueError("pause ref too long")
    return text


__all__ = [
    "PauseHookRequest",
    "PauseSuggestion",
    "PauseSuggestionDecision",
    "pause_ref",
    "require_pause_reason_code",
]
