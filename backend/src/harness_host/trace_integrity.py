"""Read-only Trace Integrity checks over committed facts (P8).

The checker consumes already-committed Journal events, terminal Run facts and
opt-in capture records. It reports gaps, duplicates, missing terminal facts,
dangling causation edges and capture inconsistencies; it never writes to the
Journal, Runtime state or the capture store.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from harness_core.contracts.debug_capture import DebugCaptureFact
from harness_core.contracts.events import EventEnvelope, EventType

_TERMINAL_EVENT_TYPES = frozenset(
    {
        EventType.RUN_COMPLETED.value,
        EventType.RUN_FAILED.value,
        EventType.RUN_CANCELLED.value,
        EventType.RUN_TIMED_OUT.value,
    }
)


@dataclass(frozen=True, slots=True)
class TraceIssue:
    rule: str
    severity: str
    detail: str

    def __post_init__(self) -> None:
        if not self.rule:
            raise ValueError("rule must not be empty")
        if self.severity not in {"error", "warning"}:
            raise ValueError("severity must be error or warning")

    def to_dict(self) -> dict[str, str]:
        return {"rule": self.rule, "severity": self.severity, "detail": self.detail}


@dataclass(frozen=True, slots=True)
class TraceIntegrityReport:
    checked_events: int
    checked_captures: int
    issues: tuple[TraceIssue, ...]

    @property
    def ok(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "checked_events": self.checked_events,
            "checked_captures": self.checked_captures,
            "issues": [issue.to_dict() for issue in self.issues],
        }


def check_trace_integrity(
    events: Sequence[EventEnvelope],
    *,
    captures: Sequence[DebugCaptureFact] = (),
    capture_ttl: timedelta | None = None,
    now: datetime | None = None,
    expect_terminal: bool = True,
) -> TraceIntegrityReport:
    """Validate the committed trace; pure function, no state mutation."""

    issues: list[TraceIssue] = []
    ordered = sorted(events, key=lambda event: event.sequence or 0)
    known_ids = {event.event_id for event in ordered}
    runs: dict[str, list[EventEnvelope]] = {}
    seen_sequences: set[int] = set()
    seen_event_ids: set[str] = set()
    previous_sequence: int | None = None

    for event in ordered:
        runs.setdefault(event.run_id, []).append(event)
        if event.event_id in seen_event_ids:
            issues.append(
                TraceIssue("duplicate_event", "error", f"event_id {event.event_id!r} repeats")
            )
        seen_event_ids.add(event.event_id)
        sequence = event.sequence
        if sequence is not None:
            if sequence in seen_sequences:
                issues.append(
                    TraceIssue(
                        "duplicate_event_sequence",
                        "error",
                        f"sequence {sequence} repeats for run {event.run_id!r}",
                    )
                )
            elif previous_sequence is not None and sequence != previous_sequence + 1:
                issues.append(
                    TraceIssue(
                        "sequence_gap",
                        "error",
                        f"sequence jumps from {previous_sequence} to {sequence} "
                        f"for run {event.run_id!r}",
                    )
                )
            seen_sequences.add(sequence)
            previous_sequence = sequence
        if event.causation_id is not None and event.causation_id not in known_ids:
            issues.append(
                TraceIssue(
                    "unknown_causation",
                    "warning",
                    f"event {event.event_id!r} references missing causation {event.causation_id!r}",
                )
            )

    if expect_terminal:
        for run_id, run_events in runs.items():
            types = {event.event_type for event in run_events}
            if not types.intersection(_TERMINAL_EVENT_TYPES):
                issues.append(
                    TraceIssue(
                        "missing_terminal_fact",
                        "error",
                        f"run {run_id!r} has no terminal fact",
                    )
                )

    event_model_calls = {
        event.model_call_id for event in ordered if event.model_call_id is not None
    }
    event_invocations = {
        event.invocation_id for event in ordered if event.invocation_id is not None
    }
    known_runs = set(runs)
    current = now or datetime.now(UTC)
    for capture in captures:
        if capture.run_id not in known_runs:
            issues.append(
                TraceIssue(
                    "capture_unknown_run",
                    "warning",
                    f"capture {capture.capture_id!r} references unknown run {capture.run_id!r}",
                )
            )
        if (
            capture.model_call_id is not None and capture.model_call_id not in event_model_calls
        ) or (capture.invocation_id is not None and capture.invocation_id not in event_invocations):
            issues.append(
                TraceIssue(
                    "capture_without_fact",
                    "warning",
                    f"capture {capture.capture_id!r} has no matching committed fact",
                )
            )
        if capture_ttl is not None:
            occurred = datetime.fromisoformat(capture.occurred_at.replace("Z", "+00:00"))
            if current >= occurred + capture_ttl:
                issues.append(
                    TraceIssue(
                        "capture_expired",
                        "warning",
                        f"capture {capture.capture_id!r} is past its retention window",
                    )
                )

    return TraceIntegrityReport(
        checked_events=len(ordered),
        checked_captures=len(captures),
        issues=tuple(issues),
    )


__all__ = ["TraceIntegrityReport", "TraceIssue", "check_trace_integrity"]
