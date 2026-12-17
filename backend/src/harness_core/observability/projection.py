"""将 Runtime 已提交事实投影为不含对话和 Provider 内容的安全 Trace。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from harness_core.runtime.engine import RunOutcome


@dataclass(frozen=True, slots=True)
class SafeRunTrace:
    run_id: str
    status: str
    event_ids: tuple[str, ...]
    event_types: tuple[str, ...]
    step_ids: tuple[str, ...]
    model_call_ids: tuple[str, ...]
    invocation_ids: tuple[str, ...]
    approval_ids: tuple[str, ...]
    correlation_ids: tuple[str, ...]
    started_at: str | None
    finished_at: str | None
    schema_version: str = "1.0"

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "status": self.status,
            "event_ids": list(self.event_ids),
            "event_types": list(self.event_types),
            "step_ids": list(self.step_ids),
            "model_call_ids": list(self.model_call_ids),
            "invocation_ids": list(self.invocation_ids),
            "approval_ids": list(self.approval_ids),
            "correlation_ids": list(self.correlation_ids),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


def project_run_trace(outcome: RunOutcome) -> SafeRunTrace:
    """Allowlist only stable IDs and lifecycle facts; never copy event payloads."""

    events = outcome.events
    starts = [event.occurred_at for event in events if event.event_type == "run.started"]
    terminal_types = {
        "run.completed",
        "run.failed",
        "run.cancelled",
        "run.timed_out",
    }
    finishes = [event.occurred_at for event in events if event.event_type in terminal_types]
    return SafeRunTrace(
        run_id=outcome.state.run_id,
        status=outcome.state.status.value,
        event_ids=_unique(event.event_id for event in events),
        event_types=_unique(event.event_type for event in events),
        step_ids=_unique(step.step_id for step in outcome.steps),
        model_call_ids=_unique(
            event.model_call_id for event in events if event.model_call_id is not None
        ),
        invocation_ids=_unique(
            event.invocation_id for event in events if event.invocation_id is not None
        ),
        approval_ids=_unique(
            event.payload["approval_id"]
            for event in events
            if event.event_type == "approval.requested"
            and isinstance(event.payload.get("approval_id"), str)
        ),
        correlation_ids=_unique(
            event.correlation_id for event in events if event.correlation_id is not None
        ),
        started_at=starts[0] if starts else None,
        finished_at=finishes[-1] if finishes else None,
    )


def _unique(values: Iterable[object]) -> tuple[str, ...]:
    # Accept an iterable while keeping the result deterministic and ordered.
    return tuple(dict.fromkeys(value for value in values if isinstance(value, str)))


__all__ = ["SafeRunTrace", "project_run_trace"]
