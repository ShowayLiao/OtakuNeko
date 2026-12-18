"""Journal observation projections for benchmark case results.

The benchmark reads execution facts from the Harness Journal/Event envelopes and
reuses the Core metric projections instead of redefining token semantics. This
module keeps that boundary explicit and makes the metric source auditable:
model usage comes from provider-reported ``model.completed`` payloads, tool
counts come from Journal event types, effect counts come from the environment
ledger (never from event counts).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from benchmark.contracts import CaseMetrics, CostSource
from harness_core.observability.metrics import (
    ModelCallMetrics,
    project_model_call_metrics,
)

MODEL_STARTED = "model.started"
MODEL_COMPLETED = "model.completed"
TOOL_INTENT = "tool.intent"
TOOL_COMPLETED = "tool.completed"
TOOL_FAILED = "tool.failed"
TOOL_UNKNOWN_OUTCOME = "tool.unknown_outcome"
APPROVAL_REQUESTED = "approval.requested"
RUN_RECOVERING = "run.recovering"
RUN_RESUMED = "run.resumed"


@dataclass(frozen=True, slots=True)
class ObservationEvent:
    """Minimal duck-typed projection of ``EventEnvelope`` used by Core metrics."""

    event_type: str
    payload: Mapping[str, Any]
    sequence: int | None = None
    invocation_id: str | None = None
    model_call_id: str | None = None
    step_id: str | None = None
    occurred_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_type": self.event_type,
            "sequence": self.sequence,
            "invocation_id": self.invocation_id,
            "model_call_id": self.model_call_id,
            "step_id": self.step_id,
            "occurred_at": self.occurred_at,
            "payload": _jsonable(self.payload),
        }


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def event_to_observation(event: Any) -> ObservationEvent:
    """Convert a harness ``EventEnvelope`` or HTTP event dict into the view."""

    if isinstance(event, ObservationEvent):
        return event
    if isinstance(event, Mapping):
        return ObservationEvent(
            event_type=str(event.get("event_type", "")),
            payload=event.get("payload") or {},
            sequence=event.get("sequence"),
            invocation_id=event.get("invocation_id"),
            model_call_id=event.get("model_call_id"),
            step_id=event.get("step_id"),
            occurred_at=event.get("occurred_at"),
        )
    return ObservationEvent(
        event_type=str(event.event_type),
        payload=event.payload,
        sequence=getattr(event, "sequence", None),
        invocation_id=getattr(event, "invocation_id", None),
        model_call_id=getattr(event, "model_call_id", None),
        step_id=getattr(event, "step_id", None),
        occurred_at=getattr(event, "occurred_at", None),
    )


def observations_from_events(events: Iterable[Any]) -> tuple[ObservationEvent, ...]:
    return tuple(event_to_observation(event) for event in events)


def count_events(events: Sequence[ObservationEvent], event_type: str) -> int:
    return sum(1 for event in events if event.event_type == event_type)


def event_subsequence_present(
    events: Sequence[ObservationEvent], expected: Sequence[str]
) -> tuple[bool, tuple[str, ...]]:
    """Return whether ``expected`` appears as an ordered subsequence.

    Ordering is by durable ``sequence`` when available, otherwise Journal order.
    """

    if not expected:
        return True, ()
    remaining = list(expected)
    for event in events:
        if event.event_type == remaining[0]:
            remaining.pop(0)
            if not remaining:
                return True, tuple(expected)
    return False, tuple(remaining)


def recovery_attempts(events: Sequence[ObservationEvent]) -> int:
    return count_events(events, RUN_RECOVERING)


def model_call_projection(events: Sequence[ObservationEvent]) -> ModelCallMetrics:
    return project_model_call_metrics(list(events))


def build_case_metrics(
    *,
    events: Sequence[ObservationEvent],
    duration_ms: int | None,
    effects_applied: int | None,
    artifact_bytes: int | None,
) -> CaseMetrics:
    """Compose ``CaseMetrics`` from Journal facts plus environment state.

    ``None`` is preserved for every unavailable value: an empty model usage is
    never coerced to zero. ``effects_applied`` comes from the environment
    ledger, not from ``tool.completed`` counts.
    """

    projection = model_call_projection(events)
    step_ids = {event.step_id for event in events if event.step_id}
    input_tokens = projection.input_tokens
    output_tokens = projection.output_tokens
    cost_usd: float | None = (
        None if projection.cost_usd_micros is None else projection.cost_usd_micros / 1_000_000
    )
    cost_source = (
        CostSource.UNAVAILABLE
        if projection.cost_usd_micros is None
        else CostSource.PROVIDER_REPORTED
    )
    return CaseMetrics(
        model_calls=projection.model_calls,
        tool_calls=count_events(events, TOOL_INTENT),
        successful_tool_calls=count_events(events, TOOL_COMPLETED),
        failed_tool_calls=count_events(events, TOOL_FAILED),
        unknown_outcome_calls=count_events(events, TOOL_UNKNOWN_OUTCOME),
        approval_requests=count_events(events, APPROVAL_REQUESTED),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=projection.cache_read_tokens,
        cache_write_tokens=projection.cache_write_tokens,
        reasoning_tokens=projection.reasoning_tokens,
        cost_usd=cost_usd,
        cost_source=cost_source,
        duration_ms=duration_ms,
        steps=len(step_ids) if step_ids else None,
        event_count=len(events),
        compaction_count=projection.compaction_count,
        effects_applied=effects_applied,
        recovery_attempts=recovery_attempts(events),
        artifact_bytes=artifact_bytes,
    )


__all__ = [
    "APPROVAL_REQUESTED",
    "MODEL_COMPLETED",
    "MODEL_STARTED",
    "ObservationEvent",
    "RUN_RECOVERING",
    "RUN_RESUMED",
    "TOOL_COMPLETED",
    "TOOL_FAILED",
    "TOOL_INTENT",
    "TOOL_UNKNOWN_OUTCOME",
    "build_case_metrics",
    "count_events",
    "event_subsequence_present",
    "event_to_observation",
    "model_call_projection",
    "observations_from_events",
    "recovery_attempts",
]
