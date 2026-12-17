"""Tests for benchmark.reporting (Deliverables B and C)."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchmark.contracts import (
    SCHEMA_VERSION,
    AggregateMetrics,
    AssertionKind,
    AssertionResult,
    BenchmarkReport,
    BudgetLimits,
    CaseMetrics,
    CaseResult,
    DatasetIdentity,
    EnvironmentSnapshot,
    ErrorCategory,
    ExecutionMode,
    HarnessSnapshot,
    Reachability,
    ResultStatus,
    RunError,
    RunManifest,
    SourceSnapshot,
    SuiteKind,
    SuiteResult,
    report_to_dict,
)
from benchmark.reporting.compare import compare_reports, comparison_to_dict
from benchmark.reporting.json_report import (
    load_json_report,
    report_schema_version,
    write_json_report,
)
from benchmark.reporting.markdown import (
    format_metric,
    render_case_table,
    render_markdown,
    write_markdown_report,
)


def _case(
    case_id: str,
    *,
    status: ResultStatus = ResultStatus.PASS,
    metrics: CaseMetrics | None = None,
    assertions: tuple[AssertionResult, ...] = (),
    errors: tuple[RunError, ...] = (),
    failure_types: tuple[str, ...] = (),
    artifact_dir: str | None = None,
    journal_reference: str | None = None,
) -> CaseResult:
    return CaseResult(
        case_id=case_id,
        suite_id="suite-a",
        execution_mode=ExecutionMode.FAKE,
        entry="scenario",
        assembly="fake-assembly",
        status=status,
        reachability=Reachability.FAKE_VERIFIED,
        task_success=status is ResultStatus.PASS,
        final_disposition="accepted" if status is ResultStatus.PASS else "rejected",
        run_id="run-001",
        session_id="session-001",
        journal_reference=journal_reference,
        repeat_index=0,
        sample_index=0,
        metrics=metrics if metrics is not None else CaseMetrics(),
        assertions=assertions,
        errors=errors,
        failure_types=failure_types,
        artifact_dir=artifact_dir,
    )


def _report(*, pass_status: ResultStatus = ResultStatus.PASS) -> BenchmarkReport:
    passing = pass_status is ResultStatus.PASS
    pass_case = _case(
        "case-pass",
        status=pass_status,
        metrics=CaseMetrics(
            model_calls=3,
            tool_calls=2,
            input_tokens=120,
            output_tokens=30,
            cost_usd=0.25,
            duration_ms=250,
            effects_applied=1,
        ),
        failure_types=() if passing else ("task_failure",),
    )
    fail_case = _case(
        "case-fail",
        status=ResultStatus.FAIL,
        metrics=CaseMetrics(
            model_calls=1,
            tool_calls=0,
            input_tokens=30,
            output_tokens=0,
            cost_usd=None,
            duration_ms=None,
        ),
        assertions=(
            AssertionResult(
                name="effect_applied",
                kind=AssertionKind.EFFECT,
                passed=False,
                detail="expected effect missing",
                evidence={"path": "notes.txt"},
            ),
        ),
        errors=(
            RunError(
                category=ErrorCategory.HARNESS,
                code="E1",
                message="boom",
                retryable=False,
                source="harness",
            ),
        ),
        failure_types=("task_failure",),
        artifact_dir=".artifacts/case-fail",
        journal_reference="journal-9",
    )
    aggregate = AggregateMetrics(
        repeat=2,
        case_count=2,
        executed_cases=2,
        passed_cases=1 if passing else 0,
        failed_cases=1 if passing else 2,
        total_samples=2,
        successful_samples=1 if passing else 0,
        pass_at_1=0.5 if passing else 0.0,
        pass_at_k=0.5,
        total_input_tokens=150,
        total_output_tokens=30,
        total_cached_input_tokens=None,
        total_cost_usd=None,
        tokens_per_success=None,
        cost_per_success=None,
        latency_p50_ms=250.0,
        latency_p95_ms=None,
        recovery_success_rate=None,
        safety_violations=0,
        failure_types={"task_failure": 1 if passing else 2},
    )
    suite = SuiteResult(
        suite_id="suite-a",
        suite_kind=SuiteKind.SCENARIO,
        title="Scenario Suite",
        dataset=None,
        repeat=2,
        execution_mode=ExecutionMode.FAKE,
        cases=(pass_case, fail_case),
        aggregate=aggregate,
        reachability=Reachability.FAKE_VERIFIED,
    )
    run = RunManifest(
        schema_version=SCHEMA_VERSION,
        benchmark_version="2.0.0",
        run_id="run-001",
        created_at="2026-01-02T03:04:05Z",
        execution_mode=ExecutionMode.FAKE,
        repeat=2,
        seed=7,
        suites=("suite-a",),
        source=SourceSnapshot(
            git_commit=None,
            git_branch=None,
            worktree_dirty=True,
            dirty_paths=("backend/a.py", "backend/b.py"),
            source_digest="sha256:abc",
            runner_version="1.0.0",
        ),
        datasets=(
            DatasetIdentity(
                dataset_id="smoke",
                version="1",
                sha256="deadbeef",
                path=None,
                case_count=2,
            ),
        ),
        harness=HarnessSnapshot(
            assembly="core.fake",
            model_provider=None,
            model_id=None,
            model_profile=None,
            policy_version="1.0",
            budget_mode="bounded",
            run_budget={"max_total_tokens": 1000},
            context_limit_tokens=100_000,
            compaction_policy="none",
        ),
        environment=EnvironmentSnapshot(
            python_version="3.12.0",
            platform="win32",
            harness_versions={},
            dependency_versions={},
            isolated_data_dir=None,
            network_policy="offline",
        ),
        budget=BudgetLimits(max_cases=10, max_total_tokens=1000),
    )
    return BenchmarkReport(
        schema_version=SCHEMA_VERSION,
        benchmark_version="2.0.0",
        run=run,
        suites=(suite,),
        aggregate=aggregate,
        overall_status=ResultStatus.FAIL,
        generated_at="2026-01-02T03:05:00Z",
        notes=("note one",),
    )


def test_render_markdown_contains_required_sections() -> None:
    rendered = render_markdown(_report(), extra_notes=("extra note",))

    assert rendered.startswith("# OtakuNeko Agent Benchmark Report — FAIL")
    for section in (
        "## Provenance",
        "## Summary",
        "## Suites",
        "## Failures",
        "## Reachability Legend",
        "## Budget",
        "## Notes",
    ):
        assert section in rendered
    assert "case-pass" in rendered
    assert "case-fail" in rendered
    assert "- **Dirty files:** 2" in rendered
    assert "- **Git commit:** N/A" in rendered
    assert "| Cached input tokens | N/A |" in rendered
    assert "| Latency p95 (ms) | N/A |" in rendered
    assert "| Max total tokens | 1,000 |" in rendered
    assert "A fake PASS never automatically equals a live PASS." in rendered
    assert "note one" in rendered
    assert "- extra note" in rendered
    assert "## Comparison" not in rendered


def test_render_markdown_shows_failures_and_evidence() -> None:
    rendered = render_markdown(_report())

    assert "### case-fail — FAIL" in rendered
    assert "effect_applied" in rendered
    assert "expected effect missing" in rendered
    assert '{"path": "notes.txt"}' in rendered
    assert "E1" in rendered
    assert "boom" in rendered
    assert "journal-9" in rendered
    assert ".artifacts/case-fail" in rendered


def test_render_markdown_with_comparison_section() -> None:
    baseline = report_to_dict(_report())
    current = report_to_dict(_report(pass_status=ResultStatus.FAIL))
    comparison = compare_reports(baseline, current)

    rendered = render_markdown(_report(), comparison=comparison_to_dict(comparison))

    assert rendered.count("## Comparison") == 1
    assert "### Regressions" in rendered
    assert "case-pass" in rendered
    assert comparison.has_regressions


def test_render_case_table_escapes_pipes_and_marks_unknown_values() -> None:
    cases = [
        _case("case-pass", metrics=CaseMetrics(input_tokens=1, cost_usd=None)),
        _case(
            "case-fail",
            status=ResultStatus.FAIL,
            failure_types=("bad|type",),
            metrics=CaseMetrics(input_tokens=None, output_tokens=None, cost_usd=None),
        ),
    ]

    table = render_case_table(cases)

    assert table.startswith("| Case | Status |")
    assert "case-pass" in table
    assert "bad\\|type" in table
    assert "N/A" in table


def test_format_metric() -> None:
    assert format_metric(None) == "N/A"
    assert format_metric(1234) == "1,234"
    assert format_metric(1.23456, kind="float") == "1.23"
    assert format_metric(0.5, kind="pct") == "50.00%"
    assert format_metric(2.5, kind="usd") == "$2.5000"
    assert format_metric(3, kind="custom") == "3"


def test_write_markdown_report(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "dir" / "report.md"

    write_markdown_report(path, _report())

    assert path.parent.is_dir()
    content = path.read_text(encoding="utf-8")
    assert content == render_markdown(_report())
    assert content.endswith("\n")


def test_json_report_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "report.json"

    write_json_report(path, _report())
    payload = load_json_report(path)

    assert payload["schema_version"] == SCHEMA_VERSION
    assert payload["run"]["run_id"] == "run-001"
    assert report_schema_version(payload) == SCHEMA_VERSION


def test_report_schema_version_rejects_missing_or_invalid() -> None:
    with pytest.raises(ValueError):
        report_schema_version({})
    with pytest.raises(ValueError):
        report_schema_version({"schema_version": 2})
    with pytest.raises(ValueError):
        report_schema_version({"schema_version": ""})
