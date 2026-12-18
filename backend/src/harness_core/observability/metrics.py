"""Bounded, per-Run counters derived from Runtime facts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from harness_core.runtime.engine import RunOutcome


@dataclass(frozen=True, slots=True)
class RunMetrics:
    run_id: str
    status: str
    model_calls: int
    tool_calls: int
    successful_tool_calls: int
    approval_requests: int
    step_count: int
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    cache_miss_tokens: int | None
    reasoning_tokens: int | None
    cost_usd_micros: int | None
    model_latency_ms_total: int | None
    first_token_latency_ms_total: int | None
    compaction_count: int | None
    duration_ms: int | None
    schema_version: str = "1.0"
    model_completed_calls: int = 0
    model_failed_calls: int = 0
    model_outcome_unknown_calls: int = 0
    usage_reported_model_calls: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "status": self.status,
            "model_calls": self.model_calls,
            "tool_calls": self.tool_calls,
            "successful_tool_calls": self.successful_tool_calls,
            "approval_requests": self.approval_requests,
            "step_count": self.step_count,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cache_miss_tokens": self.cache_miss_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cost_usd_micros": self.cost_usd_micros,
            "model_latency_ms_total": self.model_latency_ms_total,
            "first_token_latency_ms_total": self.first_token_latency_ms_total,
            "compaction_count": self.compaction_count,
            "duration_ms": self.duration_ms,
            "model_completed_calls": self.model_completed_calls,
            "model_failed_calls": self.model_failed_calls,
            "model_outcome_unknown_calls": self.model_outcome_unknown_calls,
            "usage_reported_model_calls": self.usage_reported_model_calls,
        }


@dataclass(frozen=True, slots=True)
class ModelCallMetrics:
    model_calls: int
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    cache_miss_tokens: int | None
    reasoning_tokens: int | None
    cost_usd_micros: int | None
    model_latency_ms_total: int | None
    first_token_latency_ms_total: int | None
    compaction_count: int | None
    # Settlement evidence beyond the legacy totals: a failed call is never
    # counted as a completed call, and an emitted model.started without a
    # terminal model event is surfaced as an unknown outcome instead of
    # silently closing the completeness gap.
    model_completed_calls: int = 0
    model_failed_calls: int = 0
    model_outcome_unknown_calls: int = 0
    usage_reported_model_calls: int = 0

    def to_dict(self) -> dict[str, int | None]:
        return {
            "model_calls": self.model_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cache_miss_tokens": self.cache_miss_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cost_usd_micros": self.cost_usd_micros,
            "model_latency_ms_total": self.model_latency_ms_total,
            "first_token_latency_ms_total": self.first_token_latency_ms_total,
            "compaction_count": self.compaction_count,
            "model_completed_calls": self.model_completed_calls,
            "model_failed_calls": self.model_failed_calls,
            "model_outcome_unknown_calls": self.model_outcome_unknown_calls,
            "usage_reported_model_calls": self.usage_reported_model_calls,
        }


def project_model_call_metrics(events: Sequence[Any]) -> ModelCallMetrics:
    model_events = [event for event in events if event.event_type == "model.completed"]
    model_start_events = [event for event in events if event.event_type == "model.started"]
    model_failed_events = [event for event in events if event.event_type == "model.failed"]
    complete_model_usage = len(model_events) == len(model_start_events)
    usage_reported = sum(
        1
        for event in model_events
        if isinstance(event.payload.get("usage"), Mapping)
        and event.payload["usage"].get("input_tokens") is not None
        and event.payload["usage"].get("output_tokens") is not None
    )
    return ModelCallMetrics(
        model_calls=len(model_start_events),
        input_tokens=(_token_total(model_events, "input_tokens") if complete_model_usage else None),
        output_tokens=(
            _token_total(model_events, "output_tokens") if complete_model_usage else None
        ),
        cache_read_tokens=(
            _token_total(model_events, "cache_read_tokens") if complete_model_usage else None
        ),
        cache_write_tokens=(
            _token_total(model_events, "cache_write_tokens") if complete_model_usage else None
        ),
        cache_miss_tokens=(
            _token_total(model_events, "cache_miss_tokens") if complete_model_usage else None
        ),
        reasoning_tokens=(
            _token_total(model_events, "reasoning_tokens") if complete_model_usage else None
        ),
        cost_usd_micros=(
            _token_total(model_events, "cost_usd_micros") if complete_model_usage else None
        ),
        model_latency_ms_total=(
            _payload_total(model_events, "latency_ms") if complete_model_usage else None
        ),
        first_token_latency_ms_total=(
            _payload_total(model_events, "first_token_latency_ms") if complete_model_usage else None
        ),
        compaction_count=_compaction_total(model_start_events),
        model_completed_calls=len(model_events),
        model_failed_calls=len(model_failed_events),
        model_outcome_unknown_calls=max(
            0, len(model_start_events) - len(model_events) - len(model_failed_events)
        ),
        usage_reported_model_calls=usage_reported,
    )


def project_run_metrics(outcome: RunOutcome) -> RunMetrics:
    events = outcome.events
    model_metrics = project_model_call_metrics(events)

    starts = [
        _timestamp(event.occurred_at) for event in events if event.event_type == "run.started"
    ]
    terminals = [
        _timestamp(event.occurred_at)
        for event in events
        if event.event_type in {"run.completed", "run.failed", "run.cancelled", "run.timed_out"}
    ]
    start = next((value for value in starts if value is not None), None)
    finish = next((value for value in reversed(terminals) if value is not None), None)
    duration_ms = (
        max(0, int((finish - start).total_seconds() * 1000))
        if start is not None and finish is not None
        else None
    )
    return RunMetrics(
        run_id=outcome.state.run_id,
        status=outcome.state.status.value,
        model_calls=model_metrics.model_calls,
        tool_calls=sum(event.event_type == "tool.intent" for event in events),
        successful_tool_calls=sum(event.event_type == "tool.completed" for event in events),
        approval_requests=sum(event.event_type == "approval.requested" for event in events),
        step_count=len(outcome.steps),
        input_tokens=model_metrics.input_tokens,
        output_tokens=model_metrics.output_tokens,
        cache_read_tokens=model_metrics.cache_read_tokens,
        cache_write_tokens=model_metrics.cache_write_tokens,
        cache_miss_tokens=model_metrics.cache_miss_tokens,
        reasoning_tokens=model_metrics.reasoning_tokens,
        cost_usd_micros=model_metrics.cost_usd_micros,
        model_latency_ms_total=model_metrics.model_latency_ms_total,
        first_token_latency_ms_total=model_metrics.first_token_latency_ms_total,
        compaction_count=model_metrics.compaction_count,
        duration_ms=duration_ms,
        model_completed_calls=model_metrics.model_completed_calls,
        model_failed_calls=model_metrics.model_failed_calls,
        model_outcome_unknown_calls=model_metrics.model_outcome_unknown_calls,
        usage_reported_model_calls=model_metrics.usage_reported_model_calls,
    )


def _timestamp(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _token_total(model_events: list[Any], key: str) -> int | None:
    if not model_events:
        return None
    counts: list[int] = []
    for event in model_events:
        usage = event.payload.get("usage")
        if not isinstance(usage, Mapping):
            return None
        value = usage.get(key)
        if type(value) is not int or value < 0:
            return None
        counts.append(value)
    return sum(counts)


def _payload_total(events: list[Any], key: str) -> int | None:
    if not events:
        return None
    values: list[int] = []
    for event in events:
        value = event.payload.get(key)
        if type(value) is not int or value < 0:
            return None
        values.append(value)
    return sum(values)


def _compaction_total(model_start_events: list[Any]) -> int | None:
    if not model_start_events:
        return 0
    return _payload_total(model_start_events, "compaction_count")


__all__ = ["ModelCallMetrics", "RunMetrics", "project_model_call_metrics", "project_run_metrics"]
