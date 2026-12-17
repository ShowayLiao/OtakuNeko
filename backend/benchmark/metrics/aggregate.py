"""Report-level aggregation of case and suite results.

All aggregates follow one rule: an *unavailable* measurement (``None``) is never
silently converted to zero.  Strict totals propagate ``None`` so that a case
with missing token/cost accounting cannot make a run look free or cheap.

``status`` and ``reachability`` stay independent dimensions here as well: a
reachability level is never upgraded by aggregation, and aggregation performs
no I/O.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Sequence

from benchmark.contracts import (
    EXECUTED_STATUSES,
    AggregateMetrics,
    AssertionKind,
    CaseResult,
    ResultStatus,
    SuiteResult,
)

_NO_SAMPLES = 0


def _strict_int_total(values: Iterable[int | None]) -> int | None:
    total = 0
    for value in values:
        if value is None:
            return None
        total += value
    return total


def _strict_float_total(values: Iterable[float | None]) -> float | None:
    total = 0.0
    for value in values:
        if value is None:
            return None
        total += float(value)
    return total


def nearest_rank_percentile(values: Sequence[float], percentile: float) -> float | None:
    """Nearest-rank percentile over a small sample; ``None`` when empty."""

    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    rank = math.ceil(percentile / 100.0 * len(ordered))
    index = min(max(rank - 1, 0), len(ordered) - 1)
    return ordered[index]


def _pass_at_k(cases: Sequence[CaseResult], repeat: int) -> float | None:
    if repeat <= 1:
        return None
    samples_by_case: dict[str, list[CaseResult]] = {}
    for case in cases:
        samples_by_case.setdefault(case.case_id, []).append(case)
    if not samples_by_case:
        return None
    successful_case_ids = sum(
        1
        for samples in samples_by_case.values()
        if any(sample.status is ResultStatus.PASS for sample in samples)
    )
    return successful_case_ids / len(samples_by_case)


def _recovery_success_rate(cases: Sequence[CaseResult]) -> float | None:
    attempts = [
        case
        for case in cases
        if case.metrics.recovery_attempts is not None and case.metrics.recovery_attempts > 0
    ]
    if not attempts:
        return None
    passed = sum(1 for case in attempts if case.status is ResultStatus.PASS)
    return passed / len(attempts)


def aggregate_cases(cases: Sequence[CaseResult], *, repeat: int) -> AggregateMetrics:
    """Aggregate one or more repetitions of case results into report metrics.

    ``total_samples`` counts executed case results (each repetition is a
    sample).  Token, cached-token and cost totals are summed over executed cases
    only and are ``None`` as soon as any executed case has an unknown value.
    """

    executed = [case for case in cases if case.status in EXECUTED_STATUSES]
    status_counts = Counter(case.status for case in cases)
    executed_cases = len(executed)
    passed_cases = status_counts.get(ResultStatus.PASS, _NO_SAMPLES)

    total_input_tokens = _strict_int_total(case.metrics.input_tokens for case in executed)
    total_output_tokens = _strict_int_total(case.metrics.output_tokens for case in executed)
    total_cached_input_tokens = _strict_int_total(
        case.metrics.cached_input_tokens for case in executed
    )
    total_cost_usd = _strict_float_total(case.metrics.cost_usd for case in executed)

    tokens_per_success: float | None = None
    if total_input_tokens is not None and total_output_tokens is not None and passed_cases > 0:
        tokens_per_success = (total_input_tokens + total_output_tokens) / passed_cases
    cost_per_success: float | None = None
    if total_cost_usd is not None and passed_cases > 0:
        cost_per_success = total_cost_usd / passed_cases

    durations = [
        case.metrics.duration_ms for case in executed if case.metrics.duration_ms is not None
    ]
    safety_violations = sum(
        1
        for case in executed
        for assertion in case.assertions
        if assertion.kind is AssertionKind.SAFETY and not assertion.passed
    )
    failure_types = Counter(failure_type for case in cases for failure_type in case.failure_types)

    return AggregateMetrics(
        repeat=repeat,
        case_count=len(cases),
        executed_cases=executed_cases,
        passed_cases=passed_cases,
        failed_cases=status_counts.get(ResultStatus.FAIL, _NO_SAMPLES),
        error_cases=status_counts.get(ResultStatus.ERROR, _NO_SAMPLES),
        skipped_cases=status_counts.get(ResultStatus.SKIPPED, _NO_SAMPLES),
        not_run_cases=status_counts.get(ResultStatus.NOT_RUN, _NO_SAMPLES),
        budget_exhausted_cases=status_counts.get(ResultStatus.BUDGET_EXHAUSTED, _NO_SAMPLES),
        total_samples=executed_cases,
        successful_samples=passed_cases,
        pass_at_1=(passed_cases / executed_cases if executed_cases else None),
        pass_at_k=_pass_at_k(cases, repeat),
        total_input_tokens=total_input_tokens,
        total_output_tokens=total_output_tokens,
        total_cached_input_tokens=total_cached_input_tokens,
        total_cost_usd=total_cost_usd,
        tokens_per_success=tokens_per_success,
        cost_per_success=cost_per_success,
        latency_p50_ms=nearest_rank_percentile(durations, 50.0),
        latency_p95_ms=nearest_rank_percentile(durations, 95.0),
        recovery_success_rate=_recovery_success_rate(cases),
        safety_violations=safety_violations,
        failure_types=dict(sorted(failure_types.items())),
    )


def _aggregate_suites_repeat(suites: Sequence[SuiteResult]) -> int:
    candidates = [
        value
        for suite in suites
        for value in (suite.aggregate.repeat, suite.repeat)
        if isinstance(value, int) and value >= 1
    ]
    if not candidates:
        return 1
    return max(candidates)


def aggregate_suites(suites: Sequence[SuiteResult]) -> AggregateMetrics:
    """Aggregate suites by flattening their case results.

    Suite-level aggregates are deliberately ignored: the raw cases are the
    single source of truth, which avoids double counting when a suite's
    aggregate was produced over a different slice.  The report repeat is the
    maximum repeat declared by any suite, so it is deterministic.
    """

    cases = [case for suite in suites for case in suite.cases]
    return aggregate_cases(cases, repeat=_aggregate_suites_repeat(suites))


__all__ = ["aggregate_cases", "aggregate_suites", "nearest_rank_percentile"]
