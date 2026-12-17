"""Tests for the pytest-JUnit benchmark adapter.

The parser is exercised against a hand-written JUnit fixture; the runner is
exercised against a tiny generated test file outside the repository so the real
contracts/recovery suites are never executed here.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from benchmark.adapters.pytest_suite import (
    PytestSuiteError,
    parse_junit_report,
    run_pytest_suite,
)
from benchmark.contracts import (
    FAILURE_ASSERTION,
    FAILURE_HARNESS,
    FAILURE_SKIPPED,
    AssertionKind,
    BudgetLimits,
    ErrorCategory,
    ExecutionMode,
    Reachability,
    ResultStatus,
    SuiteKind,
)
from benchmark.datasets import SuiteManifest
from benchmark.metrics.aggregate import aggregate_cases

JUNIT_REPORT = """<testsuites>
  <testsuite name="pytest" errors="1" failures="1" skipped="1" tests="4" time="0.9">
    <testcase classname="tests.harness.example" name="test_passes" time="0.25"/>
    <testcase classname="tests.harness.example" name="test_fails" time="0.5">
      <failure>
        assert 1 ==
        2
      </failure>
    </testcase>
    <testcase classname="tests.harness.example" name="test_errors" time="0.1">
      <error message="RuntimeError: boom">Traceback (most recent call last)</error>
    </testcase>
    <testcase classname="tests.harness.example" name="test_skips" time="0.05">
      <skipped message="requires sqlite" type="pytest.skip"/>
    </testcase>
  </testsuite>
</testsuites>
"""

MINI_TESTS = """
def test_passes():
    assert 1 + 1 == 2


def test_fails():
    assert 1 == 2
"""


def _parse_fixture(tmp_path: Path):
    junit_path = tmp_path / "junit.xml"
    junit_path.write_text(JUNIT_REPORT, encoding="utf-8")
    return parse_junit_report(
        junit_path,
        suite_id="fixture-suite",
        execution_mode=ExecutionMode.FAKE,
        reachability=Reachability.FAKE_VERIFIED,
    )


def _by_id(cases):
    return {case.case_id: case for case in cases}


def _manifest(
    tmp_path: Path,
    tests: tuple[str, ...],
    *,
    repeat: int = 1,
) -> SuiteManifest:
    return SuiteManifest(
        suite_id="mini-suite",
        kind=SuiteKind.CONTRACTS,
        title="Mini adapter suite",
        description="Generated adapter fixture; not a repository suite.",
        version="1.0.0",
        mode=ExecutionMode.FAKE,
        requires_live=False,
        repeat=repeat,
        assembly="pytest.suite",
        reachability=None,
        budget=BudgetLimits(),
        tests=tests,
        external=None,
        tags=(),
        dataset=None,
        sha256="sha256:fixture",
        path=tmp_path / "suite.json",
    )


def test_parse_junit_report_maps_every_pytest_outcome(tmp_path: Path) -> None:
    cases = _parse_fixture(tmp_path)

    assert len(cases) == 4
    by_id = _by_id(cases)
    assert set(by_id) == {
        "tests.harness.example::test_passes",
        "tests.harness.example::test_fails",
        "tests.harness.example::test_errors",
        "tests.harness.example::test_skips",
    }

    passed = by_id["tests.harness.example::test_passes"]
    failed = by_id["tests.harness.example::test_fails"]
    errored = by_id["tests.harness.example::test_errors"]
    skipped = by_id["tests.harness.example::test_skips"]

    assert passed.status is ResultStatus.PASS
    assert failed.status is ResultStatus.FAIL
    assert errored.status is ResultStatus.ERROR
    assert skipped.status is ResultStatus.SKIPPED

    assert passed.task_success is True
    assert failed.task_success is False
    assert errored.task_success is False
    assert skipped.task_success is None

    assert passed.metrics.duration_ms == 250
    assert failed.metrics.duration_ms == 500
    assert errored.metrics.duration_ms == 100
    assert skipped.metrics.duration_ms == 50
    for case in cases:
        assert case.metrics.cost_source == "unavailable"

    assert failed.failure_types == (FAILURE_ASSERTION,)
    assert errored.failure_types == (FAILURE_HARNESS,)
    assert skipped.failure_types == (FAILURE_SKIPPED,)
    assert passed.failure_types == ()

    assert len(failed.errors) == 1
    assert failed.errors[0].category is ErrorCategory.SCORER
    assert failed.errors[0].code == "pytest_failure"
    assert failed.errors[0].message == "assert 1 == 2"
    assert len(errored.errors) == 1
    assert errored.errors[0].category is ErrorCategory.HARNESS
    assert errored.errors[0].code == "pytest_error"
    assert errored.errors[0].message == "RuntimeError: boom"
    assert passed.errors == ()
    assert skipped.errors == ()

    assertion = failed.assertions[0]
    assert assertion.name == "pytest.outcome"
    assert assertion.kind is AssertionKind.CONTRACT
    assert assertion.passed is False
    assert assertion.detail == "assert 1 == 2"
    assert skipped.assertions[0].detail == "requires sqlite"
    assert passed.assertions[0].detail is None
    assert passed.assertions[0].passed is True

    for case in cases:
        assert case.entry == "pytest"
        assert case.assembly == "pytest.subprocess"
        assert case.execution_mode is ExecutionMode.FAKE
        assert case.reachability is Reachability.FAKE_VERIFIED
        assert case.repeat_index == 0
        assert case.sample_index == 0
        assert case.artifact_dir is None
        assert case.run_id is None
        assert case.session_id is None
        assert case.journal_reference is None
        assert case.final_disposition is None


def test_parse_junit_report_accepts_a_single_testsuite_root(tmp_path: Path) -> None:
    junit_path = tmp_path / "single.xml"
    junit_path.write_text(
        '<testsuite name="pytest">'
        '<testcase classname="mod" name="test_one" time="0.001"/>'
        "</testsuite>",
        encoding="utf-8",
    )

    cases = parse_junit_report(
        junit_path,
        suite_id="single-suite",
        execution_mode=ExecutionMode.FAKE,
        reachability=Reachability.FAKE_VERIFIED,
        assembly="pytest.suite",
        repeat_index=3,
    )

    assert len(cases) == 1
    assert cases[0].case_id == "mod::test_one"
    assert cases[0].assembly == "pytest.suite"
    assert cases[0].repeat_index == 3


def test_parse_junit_report_rejects_missing_or_invalid_reports(tmp_path: Path) -> None:
    with pytest.raises(PytestSuiteError, match="cannot read JUnit XML report"):
        parse_junit_report(
            tmp_path / "missing.xml",
            suite_id="broken-suite",
            execution_mode=ExecutionMode.FAKE,
            reachability=Reachability.FAKE_VERIFIED,
        )

    invalid = tmp_path / "invalid.xml"
    invalid.write_text("<testsuites>", encoding="utf-8")
    with pytest.raises(PytestSuiteError, match="cannot read JUnit XML report"):
        parse_junit_report(
            invalid,
            suite_id="broken-suite",
            execution_mode=ExecutionMode.FAKE,
            reachability=Reachability.FAKE_VERIFIED,
        )

    unsupported = tmp_path / "unsupported.xml"
    unsupported.write_text("<root/>", encoding="utf-8")
    with pytest.raises(PytestSuiteError, match="unsupported JUnit root element"):
        parse_junit_report(
            unsupported,
            suite_id="broken-suite",
            execution_mode=ExecutionMode.FAKE,
            reachability=Reachability.FAKE_VERIFIED,
        )


def test_run_pytest_suite_normalizes_a_generated_test_file(tmp_path: Path) -> None:
    test_file = tmp_path / "test_mini.py"
    test_file.write_text(MINI_TESTS, encoding="utf-8")
    manifest = _manifest(tmp_path, (str(test_file),))
    workdir = tmp_path / "artifacts"

    result = run_pytest_suite(
        manifest,
        execution_mode=ExecutionMode.FAKE,
        workdir=workdir,
    )

    assert result.suite_id == "mini-suite"
    assert result.suite_kind is SuiteKind.CONTRACTS
    assert result.repeat == 1
    assert result.execution_mode is ExecutionMode.FAKE
    assert result.reachability is Reachability.FAKE_VERIFIED
    assert result.skipped_reason is None
    assert result.dataset is not None
    assert result.dataset.case_count == 1

    assert len(result.cases) == 2
    by_name = {case.case_id.rsplit("::", 1)[-1]: case for case in result.cases}
    assert by_name["test_passes"].status is ResultStatus.PASS
    assert by_name["test_fails"].status is ResultStatus.FAIL
    for case in result.cases:
        assert case.artifact_dir == str(workdir)
        assert case.repeat_index == 0
        assert case.suite_id == "mini-suite"

    assert (workdir / "junit.xml").is_file()
    assert (workdir / "pytest-output.txt").is_file()

    aggregate = aggregate_cases(result.cases, repeat=1)
    assert aggregate.case_count == 2
    assert aggregate.passed_cases == 1
    assert aggregate.failed_cases == 1
    assert aggregate.repeat == 1


def test_run_pytest_suite_repeats_honestly_in_separate_directories(tmp_path: Path) -> None:
    test_file = tmp_path / "test_mini.py"
    test_file.write_text(MINI_TESTS, encoding="utf-8")
    manifest = _manifest(tmp_path, (str(test_file),), repeat=2)
    workdir = tmp_path / "artifacts-repeat"

    result = run_pytest_suite(
        manifest,
        execution_mode=ExecutionMode.FAKE,
        workdir=workdir,
    )

    assert len(result.cases) == 4
    assert {case.repeat_index for case in result.cases} == {0, 1}
    assert {case.artifact_dir for case in result.cases} == {
        str(workdir / "run-0"),
        str(workdir / "run-1"),
    }
    for index in (0, 1):
        assert (workdir / f"run-{index}" / "junit.xml").is_file()
    assert result.aggregate.repeat == 2
    assert result.aggregate.case_count == 4
    assert result.aggregate.passed_cases == 2
    assert result.aggregate.failed_cases == 2


def test_run_pytest_suite_rejects_an_empty_node_id_list(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path, ())

    with pytest.raises(PytestSuiteError, match="has no pinned pytest node ids"):
        run_pytest_suite(
            manifest,
            execution_mode=ExecutionMode.FAKE,
            workdir=tmp_path / "empty-artifacts",
        )


def test_run_pytest_suite_rejects_a_process_that_collected_no_cases(
    tmp_path: Path,
) -> None:
    test_file = tmp_path / "test_empty.py"
    test_file.write_text("VALUE = 1\n", encoding="utf-8")
    manifest = _manifest(tmp_path, (str(test_file),))

    with pytest.raises(PytestSuiteError, match="produced no case results"):
        run_pytest_suite(
            manifest,
            execution_mode=ExecutionMode.FAKE,
            workdir=tmp_path / "no-cases-artifacts",
        )


def test_run_pytest_suite_rejects_a_nonzero_process_without_a_failing_case(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    junit_payload = (
        '<testsuites><testsuite name="pytest" errors="0" failures="0" skipped="0" '
        'tests="1" time="0.1"><testcase classname="tests.harness.example" '
        'name="test_passes" time="0.1"/></testsuite></testsuites>'
    )

    def fake_run(command, **kwargs):
        junit_arg = next(item for item in command if item.startswith("--junitxml="))
        Path(junit_arg.split("=", 1)[1]).write_text(junit_payload, encoding="utf-8")
        return subprocess.CompletedProcess(command, 3, stdout="internal error\n", stderr="")

    monkeypatch.setattr("benchmark.adapters.pytest_suite.subprocess.run", fake_run)
    test_file = tmp_path / "test_mini.py"
    test_file.write_text(MINI_TESTS, encoding="utf-8")
    manifest = _manifest(tmp_path, (str(test_file),))

    with pytest.raises(PytestSuiteError, match="without reporting a failing case"):
        run_pytest_suite(
            manifest,
            execution_mode=ExecutionMode.FAKE,
            workdir=tmp_path / "nonzero-artifacts",
        )
