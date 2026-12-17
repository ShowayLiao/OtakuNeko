"""Durable Run recovery bookkeeping (CONTRACTS §8.8, ADR-0022).

These contracts describe what the Host supervision surface needs to enumerate
accepted-but-unfinished Runs, explain why a non-terminal Run is waiting, and
record bounded automatic recovery attempts without inventing a second source
of Run truth.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from harness_core.contracts.execution import RunState, RunStatus

__all__ = [
    "RecoveryAttempt",
    "RecoveryTrigger",
    "WaitBinding",
    "WaitingReason",
    "wait_binding",
]


class WaitingReason(StrEnum):
    """Why a durable non-terminal Run has no active executor."""

    APPROVAL = "approval"
    USER_INPUT = "user_input"
    CHILD_RUN = "child_run"
    RECONCILIATION = "reconciliation"
    TASK_DISPATCH = "task_dispatch"
    PARENT_RUN = "parent_run"
    PAUSE = "pause"
    RECOVERY_LIMIT = "recovery_limit"


class RecoveryTrigger(StrEnum):
    """The command or event that may advance a waiting Run."""

    APPROVAL_COMMAND = "approval_command"
    USER_INPUT_COMMAND = "user_input_command"
    CHILD_TERMINAL = "child_terminal"
    RECONCILIATION_COMMAND = "reconciliation_command"
    TASK_DISPATCH = "task_dispatch"
    PARENT_RECOVERY = "parent_recovery"
    RESUME_COMMAND = "resume_command"
    OPERATOR_ATTENTION = "operator_attention"


@dataclass(frozen=True, slots=True)
class WaitBinding:
    """Bound waiting reason, related durable object, and recovery trigger."""

    reason: WaitingReason
    related_ref: str | None
    trigger: RecoveryTrigger

    def to_dict(self) -> dict[str, object]:
        return {
            "reason": self.reason.value,
            "related_ref": self.related_ref,
            "trigger": self.trigger.value,
        }


@dataclass(frozen=True, slots=True)
class RecoveryAttempt:
    """Durable record of automatic recovery activity for one Run.

    ``progress_digest`` captures the durable execution progress observed when
    the attempt was recorded. Repeating a scan or bumping the Run state version
    does not change it, so a crashing recovery cannot reset its own budget.
    """

    run_id: str
    attempts: int
    max_attempts: int
    policy_version: str
    progress_digest: str
    last_error_code: str | None = None
    updated_at: str = ""
    schema_version: int = 1


_WAITING_BINDINGS: dict[RunStatus, tuple[WaitingReason, RecoveryTrigger, str]] = {
    RunStatus.WAITING_APPROVAL: (
        WaitingReason.APPROVAL,
        RecoveryTrigger.APPROVAL_COMMAND,
        "pending_approval_ref",
    ),
    RunStatus.WAITING_INPUT: (
        WaitingReason.USER_INPUT,
        RecoveryTrigger.USER_INPUT_COMMAND,
        "pending_question_ref",
    ),
    RunStatus.WAITING_RECONCILIATION: (
        WaitingReason.RECONCILIATION,
        RecoveryTrigger.RECONCILIATION_COMMAND,
        "pending_invocation_ref",
    ),
    RunStatus.WAITING_CHILD: (
        WaitingReason.CHILD_RUN,
        RecoveryTrigger.CHILD_TERMINAL,
        "pending_child_intent_ref",
    ),
    RunStatus.WAITING_PAUSE: (
        WaitingReason.PAUSE,
        RecoveryTrigger.RESUME_COMMAND,
        "pending_pause_ref",
    ),
}


def wait_binding(state: RunState) -> WaitBinding | None:
    """Return the declared wait binding for a waiting Run state, if any."""

    binding = _WAITING_BINDINGS.get(state.status)
    if binding is None:
        return None
    reason, trigger, attribute = binding
    related_ref = getattr(state, attribute)
    return WaitBinding(reason=reason, related_ref=related_ref, trigger=trigger)
