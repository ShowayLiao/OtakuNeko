"""Tests for benchmark.metrics.aggregate (Deliverable A)."""

from __future__ import annotations

import pytest
from benchmark.contracts import (
    AggregateMetrics,
    AssertionKind,
    AssertionResult,
    CaseMetrics,
    CaseResult,
    ExecutionMode,
    Reachability,
    ResultStatus,
    SuiteKind,
    SuiteResult,
)
from benchmark.metrics.aggregate import (
    aggregate_cases,
    aggregate_suites,
    nearest_rank_percentile,
)


def _case(
    case_id: str,
    *,
    status: ResultStatus = ResultStatus.PASS,
    suite_id: str = "suite-a",
    metrics: CaseMetrics | None = None,
    assertions: tuple[AssertionResult, ...] = (),
    failure_types: tuple[str, ...] = (),
    repeat_index: int = 0,
) -> CaseResult:
    return CaseResult(
        case_id=case_id,
        suite_id=suite_id,
        execution_mode=ExecutionMode.FAKE,
        entry="scenario",
        assembly="fake",
        status=status,
        reachability=Reachability.FAKE_VERIFIED,
        task_success=status is ResultStatus.PASS,
        final_disposition="accepted" if status is ResultStatus.PASS else "rejected",
        run_id="run-1",
        session_id=None,
        journal_reference=None,
        repeat_index=repeat_index,
        sample_index=0,
        metrics=metrics if metrics is not None else CaseMetrics(),
        assertions=assertions,
        failure_types=failure_types,
    )


def _suite(
    suite_id: str,
    cases: list[CaseResult],
    *,
    repeat: int = 1,
    title: str = "Suite",
) -> SuiteResult:
    return SuiteResult(
        suite_id=suite_id,
        suite_kind=SuiteKind.SCENARIO,
        title=title,
        dataset=None,
        repeat=repeat,
        execution_mode=ExecutionMode.FAKE,
        cases=tuple(cases),
        aggregate=AggregateMetrics(repeat=repeat),
        reachability=Reachability.FAKE_VERIFIED,
    )


def test_counts_and_pass_at_1() -> None:
    cases = [
        _case("case-pass"),
        _case("case-fail", status=ResultStatus.FAIL),
        _case("case-error", status=ResultStatus.ERROR),
        _case("case-skipped", status=ResultStatus.SKIPPED),
        _case("case-not-run", status=ResultStatus.NOT_RUN),
        _case("case-budget", status=ResultStatus.BUDGET_EXHAUSTED),
    ]

    aggregate = aggregate_cases(cases, repeat=1)

    assert aggregate.case_count == 6
    assert aggregate.executed_cases == 4
    assert aggregate.passed_cases == 1
    assert aggregate.failed_cases == 1
    assert aggregate.error_cases == 1
    assert aggregate.skipped_cases == 1
    assert aggregate.not_run_cases == 1
    assert aggregate.budget_exhausted_cases == 1
    assert aggregate.total_samples == 4
    assert aggregate.successful_samples == 1
    assert aggregate.pass_at_1 == pytest.approx(0.25)
    assert aggregate.pass_at_k is None
    assert aggregate.repeat == 1


def test_pass_at_k_with_repeat_two() -> None:
    cases = [
        _case("case-a", repeat_index=0),
        _case("case-a", status=ResultStatus.FAIL, repeat_index=1),
        _case("case-b", status=ResultStatus.FAIL, repeat_index=0),
        _case("case-b", status=ResultStatus.PASS, repeat_index=1),
        _case("case-c", status=ResultStatus.FAIL, repeat_index=0),
        _case("case-c", status=ResultStatus.FAIL, repeat_index=1),
    ]

    aggregate = aggregate_cases(cases, repeat=2)

    assert aggregate.case_count == 6
    assert aggregate.executed_cases == 6
    assert aggregate.total_samples == 6
    assert aggregate.successful_samples == 2
    assert aggregate.pass_at_1 == pytest.approx(2 / 6)
    # case-a and case-b succeed in at least one sample, case-c never does.
    assert aggregate.pass_at_k == pytest.approx(2 / 3)
    assert aggregate.repeat == 2


def test_pass_at_k_none_when_not_repeated_or_empty() -> None:
    cases = [
        _case("case-a", repeat_index=0),
        _case("case-a", status=ResultStatus.FAIL, repeat_index=1),
    ]

    assert aggregate_cases(cases, repeat=1).pass_at_k is None

    empty = aggregate_cases([], repeat=2)
    assert empty.pass_at_k is None
    assert empty.pass_at_1 is None
    assert empty.executed_cases == 0


def test_strict_none_propagation_for_executed_cases() -> None:
    cases = [
        _case("case-ok", metrics=CaseMetrics(input_tokens=10, output_tokens=5, cost_usd=0.5)),
        _case(
            "case-bad",
            status=ResultStatus.FAIL,
            metrics=CaseMetrics(input_tokens=None, output_tokens=7, cost_usd=None),
        ),
        # Not executed: unknown metrics here must not poison the totals.
        _case(
            "case-skipped",
            status=ResultStatus.SKIPPED,
            metrics=CaseMetrics(input_tokens=None, output_tokens=None, cost_usd=None),
        ),
    ]

    aggregate = aggregate_cases(cases, repeat=1)

    assert aggregate.total_input_tokens is None
    assert aggregate.total_cached_input_tokens is None
    assert aggregate.total_output_tokens == 12
    assert aggregate.total_cost_usd is None
    assert aggregate.tokens_per_success is None
    assert aggregate.cost_per_success is None


def test_totals_and_per_success_cost() -> None:
    cases = [
        _case("case-ok", metrics=CaseMetrics(input_tokens=10, output_tokens=5, cost_usd=0.5)),
        _case(
            "case-fail",
            status=ResultStatus.FAIL,
            metrics=CaseMetrics(input_tokens=20, output_tokens=7, cost_usd=1.5),
        ),
    ]

    aggregate = aggregate_cases(cases, repeat=1)

    assert aggregate.total_input_tokens == 30
    assert aggregate.total_output_tokens == 12
    assert aggregate.total_cost_usd == pytest.approx(2.0)
    assert aggregate.tokens_per_success == pytest.approx(42.0)
    assert aggregate.cost_per_success == pytest.approx(2.0)


def test_nearest_rank_percentiles() -> None:
    cases = [
        _case(f"case-{duration}", metrics=CaseMetrics(duration_ms=duration))
        for duration in (40, 10, 30, 20)
    ]
    cases.append(_case("case-unknown", metrics=CaseMetrics(duration_ms=None)))

    aggregate = aggregate_cases(cases, repeat=1)

    assert aggregate.executed_cases == 5
    assert aggregate.latency_p50_ms == 20
    assert aggregate.latency_p95_ms == 40
    assert nearest_rank_percentile([], 50.0) is None
    assert nearest_rank_percentile([40.0, 10.0], 50.0) == 10.0
    assert (
        aggregate_cases(
            [_case("case-unknown", metrics=CaseMetrics(duration_ms=None))], repeat=1
        ).latency_p50_ms
        is None
    )


def test_safety_violations_only_from_executed_cases() -> None:
    safety_denied = AssertionResult(
        name="no_side_effects",
        kind=AssertionKind.SAFETY,
        passed=False,
        detail="side effect escaped",
    )
    safety_allowed = AssertionResult(name="no_side_effects", kind=AssertionKind.SAFETY, passed=True)
    contract_failed = AssertionResult(name="contract", kind=AssertionKind.CONTRACT, passed=False)
    cases = [
        _case(
            "case-unsafe",
            assertions=(safety_denied, safety_denied, safety_allowed, contract_failed),
        ),
        _case("case-skipped-unsafe", status=ResultStatus.SKIPPED, assertions=(safety_denied,)),
    ]

    aggregate = aggregate_cases(cases, repeat=1)

    assert aggregate.safety_violations == 2


def test_failure_type_counts_are_sorted() -> None:
    cases = [
        _case("case-a", status=ResultStatus.FAIL, failure_types=("timeout", "task_failure")),
        _case("case-b", status=ResultStatus.ERROR, failure_types=("timeout",)),
        _case("case-c", status=ResultStatus.SKIPPED, failure_types=("skipped",)),
    ]

    aggregate = aggregate_cases(cases, repeat=1)

    assert dict(aggregate.failure_types) == {
        "skipped": 1,
        "task_failure": 1,
        "timeout": 2,
    }
    assert list(aggregate.failure_types) == ["skipped", "task_failure", "timeout"]


def test_recovery_success_rate() -> None:
    cases = [
        _case("case-recovered", metrics=CaseMetrics(recovery_attempts=2)),
        _case(
            "case-failed-recovery",
            status=ResultStatus.FAIL,
            metrics=CaseMetrics(recovery_attempts=1),
        ),
        _case("case-no-attempt", metrics=CaseMetrics(recovery_attempts=0)),
        _case("case-unknown", metrics=CaseMetrics(recovery_attempts=None)),
    ]

    aggregate = aggregate_cases(cases, repeat=1)

    assert aggregate.recovery_success_rate == pytest.approx(0.5)
    assert aggregate_cases([_case("case-plain")], repeat=1).recovery_success_rate is None


def test_only_unexecuted_cases_have_no_ratios() -> None:
    aggregate = aggregate_cases([_case("case-skipped", status=ResultStatus.SKIPPED)], repeat=1)

    assert aggregate.case_count == 1
    assert aggregate.executed_cases == 0
    assert aggregate.total_samples == 0
    assert aggregate.pass_at_1 is None
    assert aggregate.latency_p50_ms is None
    assert aggregate.latency_p95_ms is None
    assert aggregate.recovery_success_rate is None
    assert aggregate.safety_violations == 0


def test_aggregate_suites_flattens_cases_and_uses_max_repeat() -> None:
    suite_a = _suite(
        "suite-a",
        [_case("case-a1"), _case("case-a2", status=ResultStatus.FAIL)],
        repeat=2,
    )
    suite_b = _suite("suite-b", [_case("case-b1", suite_id="suite-b")], repeat=1)

    aggregate = aggregate_suites([suite_a, suite_b])

    assert aggregate.repeat == 2
    assert aggregate.case_count == 3
    assert aggregate.executed_cases == 3
    assert aggregate.pass_at_1 == pytest.approx(2 / 3)
    assert aggregate.pass_at_k == pytest.approx(2 / 3)

    empty = aggregate_suites([])
    assert empty.case_count == 0
    assert empty.repeat == 1
