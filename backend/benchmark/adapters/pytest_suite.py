"""P2 pytest-subprocess benchmark adapter (L0 contracts, L2 recovery).

Runs an explicit, manifest-pinned pytest subset in a child process and
normalizes the JUnit XML report into benchmark ``CaseResult`` objects.  Only the
node ids listed in the suite manifest are executed, so a contract or recovery
suite can never drift into live-model or network tests.

Repetitions are honest: one pytest process runs per declared repetition, and
each repetition gets its own artifact directory.  Case results are never copied
to fake extra samples.

``artifact_dir`` is set to the absolute host path of the per-run directory; a
report writer may relativize it later.  The parser itself leaves
``artifact_dir`` empty and only the runner fills it in.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from benchmark.contracts import (
    FAILURE_ASSERTION,
    FAILURE_HARNESS,
    FAILURE_SKIPPED,
    AggregateMetrics,
    AssertionKind,
    AssertionResult,
    CaseMetrics,
    CaseResult,
    CostSource,
    ErrorCategory,
    ExecutionMode,
    Reachability,
    ResultStatus,
    RunError,
    SuiteResult,
)
from benchmark.datasets import BACKEND_ROOT, SuiteManifest

_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ENTRY = "pytest"
_DEFAULT_ASSEMBLY = "pytest.subprocess"
_ASSERTION_DETAIL_LIMIT = 500
_ERROR_MESSAGE_LIMIT = 800
_LOG_TAIL_LIMIT = 400


class PytestSuiteError(RuntimeError):
    """A pinned pytest suite could not be executed or its report was unreadable."""


@dataclass(frozen=True, slots=True)
class PytestRunArtifacts:
    """Files and normalized results produced by one pytest subprocess run."""

    junit_path: Path
    log_path: Path
    returncode: int
    case_results: tuple[CaseResult, ...]


def _sanitize(text: str) -> str:
    """Strip ANSI escapes and collapse whitespace for compact result fields."""

    return " ".join(_ANSI_ESCAPE.sub("", text).split())


def _node_text(node: ET.Element) -> str:
    message = node.get("message")
    if message:
        return message
    return node.text or ""


def _outcome(element: ET.Element) -> tuple[ResultStatus, str]:
    for tag, status in (
        ("failure", ResultStatus.FAIL),
        ("error", ResultStatus.ERROR),
        ("skipped", ResultStatus.SKIPPED),
    ):
        node = element.find(tag)
        if node is not None:
            return status, _sanitize(_node_text(node))
    return ResultStatus.PASS, ""


def _duration_ms(element: ET.Element) -> int | None:
    raw = element.get("time")
    if not raw:
        return None
    try:
        return round(float(raw) * 1000)
    except ValueError:
        return None


def _case_id(classname: str, name: str) -> str:
    return f"{classname}::{name}" if classname else name


def parse_junit_report(
    junit_path: Path,
    *,
    suite_id: str,
    execution_mode: ExecutionMode,
    reachability: Reachability,
    assembly: str = _DEFAULT_ASSEMBLY,
    repeat_index: int = 0,
) -> tuple[CaseResult, ...]:
    """Normalize one pytest JUnit XML report into benchmark case results.

    The report may have either ``<testsuites>`` or ``<testsuite>`` as its root.
    A testcase with no ``failure``/``error``/``skipped`` child is a PASS; a test
    that pytest collected but did not run is a SKIPPED case with no error.
    """

    try:
        root = ET.parse(junit_path).getroot()
    except (OSError, ET.ParseError) as error:
        raise PytestSuiteError(f"cannot read JUnit XML report {junit_path}: {error}") from error
    if root.tag not in {"testsuites", "testsuite"}:
        raise PytestSuiteError(
            f"unsupported JUnit root element {root.tag!r} in report {junit_path}"
        )

    results: list[CaseResult] = []
    for element in root.iter("testcase"):
        classname = (element.get("classname") or "").strip()
        name = (element.get("name") or "").strip()
        if not name:
            raise PytestSuiteError(f"JUnit testcase without a name in report {junit_path}")
        status, message = _outcome(element)
        failure_types: tuple[str, ...]
        if status is ResultStatus.FAIL:
            failure_types = (FAILURE_ASSERTION,)
        elif status is ResultStatus.ERROR:
            failure_types = (FAILURE_HARNESS,)
        elif status is ResultStatus.SKIPPED:
            failure_types = (FAILURE_SKIPPED,)
        else:
            failure_types = ()

        assertions = (
            AssertionResult(
                name="pytest.outcome",
                kind=AssertionKind.CONTRACT,
                passed=status is ResultStatus.PASS,
                detail=message[:_ASSERTION_DETAIL_LIMIT] or None,
            ),
        )
        errors: tuple[RunError, ...] = ()
        if status is ResultStatus.FAIL:
            errors = (
                RunError(
                    category=ErrorCategory.SCORER,
                    code="pytest_failure",
                    message=message[:_ERROR_MESSAGE_LIMIT],
                ),
            )
        elif status is ResultStatus.ERROR:
            errors = (
                RunError(
                    category=ErrorCategory.HARNESS,
                    code="pytest_error",
                    message=message[:_ERROR_MESSAGE_LIMIT],
                ),
            )

        results.append(
            CaseResult(
                case_id=_case_id(classname, name),
                suite_id=suite_id,
                execution_mode=execution_mode,
                entry=_ENTRY,
                assembly=assembly,
                status=status,
                reachability=reachability,
                task_success=None
                if status is ResultStatus.SKIPPED
                else status is ResultStatus.PASS,
                final_disposition=None,
                run_id=None,
                session_id=None,
                journal_reference=None,
                repeat_index=repeat_index,
                sample_index=0,
                metrics=CaseMetrics(
                    duration_ms=_duration_ms(element),
                    cost_source=CostSource.UNAVAILABLE.value,
                ),
                assertions=assertions,
                errors=errors,
                failure_types=failure_types,
                artifact_dir=None,
            )
        )
    return tuple(results)


def _aggregate(cases: Sequence[CaseResult], *, repeat: int) -> AggregateMetrics:
    try:
        from benchmark.metrics.aggregate import aggregate_cases
    except ImportError as error:  # pragma: no cover - only before reporting-dev wires it
        raise RuntimeError(
            "benchmark.metrics.aggregate.aggregate_cases is required to build a SuiteResult; "
            "wire the metrics aggregation module before running pytest suites"
        ) from error
    return aggregate_cases(cases, repeat=repeat)


def _run_once(
    *,
    manifest: SuiteManifest,
    execution_mode: ExecutionMode,
    run_dir: Path,
    assembly: str,
    reachability: Reachability,
    repeat_index: int,
    timeout_seconds: float | None,
    extra_env: Mapping[str, str] | None,
) -> PytestRunArtifacts:
    run_dir.mkdir(parents=True, exist_ok=True)
    junit_path = run_dir / "junit.xml"
    log_path = run_dir / "pytest-output.txt"
    command = [
        sys.executable,
        "-m",
        "pytest",
        *manifest.tests,
        "-q",
        "-p",
        "no:cacheprovider",
        f"--junitxml={junit_path}",
        f"--basetemp={run_dir / 'pytest-tmp'}",
    ]
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)

    try:
        completed = subprocess.run(
            command,
            cwd=BACKEND_ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise PytestSuiteError(
            f"pytest run for suite {manifest.suite_id!r} exceeded {timeout_seconds}s"
        ) from error

    log_text = completed.stdout or ""
    if completed.stderr:
        log_text = f"{log_text}\n{completed.stderr}"
    log_path.write_text(log_text, encoding="utf-8")
    tail = _sanitize(log_text[-_LOG_TAIL_LIMIT:]) or "(empty pytest output)"

    if not junit_path.is_file():
        raise PytestSuiteError(
            f"pytest did not write a JUnit report for suite {manifest.suite_id!r} "
            f"(return code {completed.returncode}): {tail}"
        )

    try:
        case_results = parse_junit_report(
            junit_path,
            suite_id=manifest.suite_id,
            execution_mode=execution_mode,
            reachability=reachability,
            assembly=assembly,
            repeat_index=repeat_index,
        )
    except PytestSuiteError as error:
        raise PytestSuiteError(
            f"pytest wrote an unreadable JUnit report for suite {manifest.suite_id!r} "
            f"(return code {completed.returncode}): {tail}"
        ) from error

    if not case_results:
        raise PytestSuiteError(
            f"pytest suite {manifest.suite_id!r} produced no case results "
            f"(return code {completed.returncode}): {tail}"
        )
    failing = any(case.status in (ResultStatus.FAIL, ResultStatus.ERROR) for case in case_results)
    if completed.returncode != 0 and not failing:
        raise PytestSuiteError(
            f"pytest exited with return code {completed.returncode} for suite "
            f"{manifest.suite_id!r} without reporting a failing case: {tail}"
        )

    return PytestRunArtifacts(
        junit_path=junit_path,
        log_path=log_path,
        returncode=completed.returncode,
        case_results=case_results,
    )


def run_pytest_suite(
    manifest: SuiteManifest,
    *,
    execution_mode: ExecutionMode,
    workdir: Path,
    timeout_seconds: float | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> SuiteResult:
    """Execute a manifest-pinned pytest subset and return a benchmark suite result.

    One pytest process runs per declared repetition.  A non-zero pytest return
    code is expected whenever a selected test fails and is not an adapter error;
    only a missing or unreadable JUnit report raises ``PytestSuiteError``.
    """

    if not manifest.tests:
        raise PytestSuiteError(f"suite {manifest.suite_id!r} has no pinned pytest node ids")

    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    assembly = manifest.assembly or _DEFAULT_ASSEMBLY
    reachability = manifest.default_reachability(execution_mode)

    all_cases: list[CaseResult] = []
    for repeat_index in range(manifest.repeat):
        run_dir = workdir if manifest.repeat == 1 else workdir / f"run-{repeat_index}"
        artifacts = _run_once(
            manifest=manifest,
            execution_mode=execution_mode,
            run_dir=run_dir,
            assembly=assembly,
            reachability=reachability,
            repeat_index=repeat_index,
            timeout_seconds=timeout_seconds,
            extra_env=extra_env,
        )
        all_cases.extend(
            replace(case, artifact_dir=str(run_dir)) for case in artifacts.case_results
        )

    cases = tuple(all_cases)
    return SuiteResult(
        suite_id=manifest.suite_id,
        suite_kind=manifest.kind,
        title=manifest.title,
        dataset=manifest.dataset_identity(),
        repeat=manifest.repeat,
        execution_mode=execution_mode,
        cases=cases,
        aggregate=_aggregate(cases, repeat=manifest.repeat),
        reachability=reachability,
        skipped_reason=None,
    )


__all__ = [
    "PytestRunArtifacts",
    "PytestSuiteError",
    "parse_junit_report",
    "run_pytest_suite",
]
