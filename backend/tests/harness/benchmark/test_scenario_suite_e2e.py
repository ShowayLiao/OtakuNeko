"""End-to-end scenario suite runs through the Host control-API assembly."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from benchmark.contracts import (
    BudgetLimits,
    ExecutionMode,
    Reachability,
    ResultStatus,
    case_success,
    report_to_dict,
)
from benchmark.reporting.compare import compare_reports
from benchmark.runner import RunOptions, _overall_status, run_benchmark


def _run(artifacts_dir: Path, *, budget: BudgetLimits | None = None):
    options = RunOptions(
        suites=("scenarios-v2",),
        mode=ExecutionMode.FAKE,
        repeat=1,
        seed=0,
        budget=budget or BudgetLimits(),
        artifacts_dir=artifacts_dir,
    )
    return asyncio.run(run_benchmark(options))


def _status(value: object) -> str:
    return str(getattr(value, "value", value))


def test_scenario_suite_passes_through_the_host_entry(tmp_path: Path) -> None:
    report = _run(tmp_path / "run")

    assert _status(report.overall_status) == "PASS"
    assert len(report.suites) == 1
    suite = report.suites[0]
    assert suite.suite_id == "scenarios-v2"
    assert suite.reachability is Reachability.INTEGRATION_VERIFIED
    assert len(suite.cases) == 10

    by_id = {case.case_id: case for case in suite.cases}
    for case in suite.cases:
        assert case.status is ResultStatus.PASS, case.case_id
        assert case.reachability is Reachability.INTEGRATION_VERIFIED
        assert case.journal_reference and "run-journal.sqlite3" in case.journal_reference
        assert case.artifact_dir is not None
        evidence = Path(case.artifact_dir)
        assert (evidence / "events.jsonl").is_file()
        assert (evidence / "case-summary.json").is_file()

    # Environment state is the primary signal: the write case commits one effect,
    # the rejected approval commits none.
    assert by_id["scenario-approval-write-004"].metrics.effects_applied == 1
    assert by_id["scenario-approval-rejection-005"].metrics.effects_applied == 0
    # The cancellation case never completes its model call, so token totals stay unknown.
    assert by_id["scenario-cancel-007"].metrics.input_tokens is None
    assert case_success(by_id["scenario-cancel-007"]) is False


def test_repeated_runs_with_the_same_config_produce_identical_judgments(
    tmp_path: Path,
) -> None:
    first = _run(tmp_path / "first")
    second = _run(tmp_path / "second")

    def judgments(report) -> tuple[tuple[str, str, bool | None], ...]:
        return tuple(
            (case.case_id, _status(case.status), case.task_success)
            for suite in report.suites
            for case in suite.cases
        )

    assert judgments(first) == judgments(second)
    assert first.run.seed == second.run.seed == 0
    assert first.run.datasets == second.run.datasets

    comparison = compare_reports(report_to_dict(first), report_to_dict(second))
    assert comparison.regressions == ()
    assert comparison.reachability_downgrades == ()
    assert comparison.has_regressions is False


def test_case_budget_stops_scheduling_and_preserves_partial_results(tmp_path: Path) -> None:
    report = _run(tmp_path / "budget", budget=BudgetLimits(max_cases=3))

    assert _status(report.overall_status) == "BUDGET_EXHAUSTED"
    suite = report.suites[0]
    statuses = [_status(case.status) for case in suite.cases]
    assert statuses.count("PASS") == 3
    assert statuses.count("BUDGET_EXHAUSTED") == 7
    blocked = [case for case in suite.cases if case.status is ResultStatus.BUDGET_EXHAUSTED]
    assert all(case.failure_types for case in blocked)
    assert report.run.budget.max_cases == 3


def test_external_suite_is_not_run_without_opt_in(tmp_path: Path) -> None:
    options = RunOptions(
        suites=("external-tau2",),
        mode=ExecutionMode.FAKE,
        artifacts_dir=tmp_path / "external",
        allow_external=False,
    )

    report = asyncio.run(run_benchmark(options))

    assert _status(report.overall_status) == "NOT_RUN"
    suite = report.suites[0]
    assert suite.suite_id == "external-tau2"
    assert suite.reachability is Reachability.NOT_REACHABLE
    assert len(suite.cases) == 1
    case = suite.cases[0]
    assert case.status is ResultStatus.NOT_RUN
    assert case.reachability is Reachability.NOT_REACHABLE
    assert "not_reachable" in case.failure_types
    assert case.artifact_dir is None
    assert case.metrics.model_calls is None


def test_overall_status_fails_a_suite_that_reports_no_cases() -> None:
    empty = SimpleNamespace(cases=())
    passing = SimpleNamespace(cases=(SimpleNamespace(status=ResultStatus.PASS),))
    errored = SimpleNamespace(cases=(SimpleNamespace(status=ResultStatus.ERROR),))

    assert _overall_status([empty]) is ResultStatus.FAIL
    assert _overall_status([passing, empty]) is ResultStatus.FAIL
    assert _overall_status([passing]) is ResultStatus.PASS
    assert _overall_status([empty, errored]) is ResultStatus.ERROR
