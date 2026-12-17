"""CLI contract tests for ``scripts/evaluate.py`` (legacy path + benchmark mode)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[3]
EVALUATE = BACKEND_ROOT / "scripts" / "evaluate.py"
BASELINE = BACKEND_ROOT / "evals" / "harness" / "baselines" / "offline-v1.json"


def _run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(BACKEND_ROOT)
    environment.pop("HARNESS_MODEL_ENDPOINT", None)
    environment.pop("HARNESS_MODEL_API_KEY", None)
    environment.pop("HARNESS_MODEL_NAME", None)
    return subprocess.run(
        [sys.executable, str(EVALUATE), *args],
        cwd=cwd or BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )


def _payload(result: subprocess.CompletedProcess[str]) -> dict:
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert lines, f"expected JSON output, got stderr: {result.stderr[-2000:]}"
    return json.loads(lines[-1])


def test_legacy_offline_suite_still_runs_through_the_cli(tmp_path: Path) -> None:
    result = _run(
        "--suite",
        "offline",
        "--baseline",
        str(BASELINE),
        "--output",
        str(tmp_path / "result.json"),
        "--diff",
        str(tmp_path / "diff.json"),
        "--fail-on-regression",
    )

    assert result.returncode == 0, result.stderr[-2000:]
    legacy = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    assert legacy["overall"] == "PASS"
    assert legacy["case_count"] == 10
    assert legacy["passed_count"] == 10


def test_legacy_cli_rejects_benchmark_only_flags(tmp_path: Path) -> None:
    result = _run(
        "--suite",
        "offline",
        "--output",
        str(tmp_path / "result.json"),
        "--diff",
        str(tmp_path / "diff.json"),
        "--report-json",
        str(tmp_path / "report.json"),
    )

    assert result.returncode == 2
    assert "does not accept" in result.stderr


def test_benchmark_cli_writes_json_and_markdown_reports(tmp_path: Path) -> None:
    report_json = tmp_path / "report.json"
    report_md = tmp_path / "report.md"
    result = _run(
        "--suite",
        "scenarios-v2",
        "--artifacts-dir",
        str(tmp_path / "artifacts"),
        "--report-json",
        str(report_json),
        "--report-md",
        str(report_md),
    )

    assert result.returncode == 0, result.stderr[-2000:]
    summary = _payload(result)
    assert summary["overall"] == "PASS"
    assert summary["cases"] == 10
    assert summary["suites"] == ["scenarios-v2"]

    report = json.loads(report_json.read_text(encoding="utf-8"))
    assert report["schema_version"] == "2.0"
    assert report["overall_status"] == "PASS"
    git_commit = report["run"]["source"]["git_commit"]
    git_branch = report["run"]["source"]["git_branch"]
    worktree_dirty = report["run"]["source"]["worktree_dirty"]
    dirty_paths = report["run"]["source"]["dirty_paths"]
    assert git_commit is None or (isinstance(git_commit, str) and len(git_commit) == 40)
    if git_commit is None:
        assert git_branch is None
        assert worktree_dirty is None
        assert dirty_paths == []
    else:
        assert git_branch
        assert isinstance(worktree_dirty, bool)
        if worktree_dirty:
            assert dirty_paths
        else:
            assert dirty_paths == []
    assert report["run"]["datasets"][0]["dataset_id"] == "scenarios-v2"
    assert report["run"]["harness"]["assembly"] == "host.control_api"
    markdown = report_md.read_text(encoding="utf-8")
    assert "Provenance" in markdown
    assert "scenarios-v2" in markdown


def test_benchmark_cli_compares_against_a_previous_report(tmp_path: Path) -> None:
    report_json = tmp_path / "report.json"
    first = _run(
        "--suite",
        "scenarios-v2",
        "--artifacts-dir",
        str(tmp_path / "artifacts"),
        "--report-json",
        str(report_json),
        "--report-md",
        str(tmp_path / "report.md"),
    )
    assert first.returncode == 0, first.stderr[-2000:]

    second = _run(
        "--suite",
        "scenarios-v2",
        "--artifacts-dir",
        str(tmp_path / "artifacts"),
        "--report-json",
        str(tmp_path / "report-2.json"),
        "--report-md",
        str(tmp_path / "report-2.md"),
        "--compare",
        str(report_json),
        "--fail-on-regression",
    )

    assert second.returncode == 0, second.stderr[-2000:]
    summary = _payload(second)
    assert summary["comparison_regressions"] == 0
    comparison = json.loads(Path(summary["comparison_json"]).read_text(encoding="utf-8"))
    assert comparison["has_regressions"] is False


def test_live_mode_requires_explicit_opt_in_and_budget(tmp_path: Path) -> None:
    result = _run(
        "--suite",
        "quality-v1",
        "--mode",
        "live",
        "--artifacts-dir",
        str(tmp_path / "artifacts"),
    )

    assert result.returncode == 2
    assert "opt-in" in result.stderr


def test_fake_mode_never_executes_live_quality_suite(tmp_path: Path) -> None:
    result = _run(
        "--suite",
        "quality-v1",
        "--artifacts-dir",
        str(tmp_path / "artifacts"),
        "--report-json",
        str(tmp_path / "report.json"),
        "--report-md",
        str(tmp_path / "report.md"),
    )

    assert result.returncode == 0, result.stderr[-2000:]
    summary = _payload(result)
    assert summary["overall"] == "NOT_RUN"
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert all(case["status"] == "NOT_RUN" for case in report["suites"][0]["cases"])


def test_multiple_suites_may_be_selected_by_repeating_or_grouping() -> None:
    from scripts import evaluate

    parser = evaluate._build_parser()
    repeated = parser.parse_args(["--suite", "scenarios-v2", "--suite", "contracts-v1"])
    grouped = parser.parse_args(["--suite", "scenarios-v2", "contracts-v1"])
    defaulted = parser.parse_args([])

    assert evaluate._requested_suites(repeated) == ["scenarios-v2", "contracts-v1"]
    assert evaluate._requested_suites(grouped) == ["scenarios-v2", "contracts-v1"]
    assert evaluate._requested_suites(defaulted) == ["offline"]


def test_unknown_suite_is_reported_without_execution(tmp_path: Path) -> None:
    result = _run(
        "--suite",
        "does-not-exist",
        "--artifacts-dir",
        str(tmp_path / "artifacts"),
    )

    assert result.returncode == 2
    assert "unknown suite" in result.stdout


def test_required_suite_that_collects_no_cases_fails_the_gated_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import evaluate

    suite_root = tmp_path / "suites"
    suite_dir = suite_root / "empty-suite"
    suite_dir.mkdir(parents=True)
    empty_test = tmp_path / "test_empty.py"
    empty_test.write_text("VALUE = 1\n", encoding="utf-8")
    (suite_dir / "suite.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "suite_id": "empty-suite",
                "kind": "contracts",
                "title": "Empty required suite",
                "description": "A required suite whose pinned node ids collect no cases.",
                "version": "1.0.0",
                "mode": "fake",
                "requires_live": False,
                "repeat": 1,
                "assembly": "pytest.suite",
                "reachability": "FAKE_VERIFIED",
                "tags": [],
                "tests": [str(empty_test)],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("benchmark.runner.SUITES_ROOT", suite_root)

    parser = evaluate._build_parser()
    args = parser.parse_args(
        [
            "--suite",
            "empty-suite",
            "--artifacts-dir",
            str(tmp_path / "artifacts"),
            "--report-json",
            str(tmp_path / "report.json"),
            "--report-md",
            str(tmp_path / "report.md"),
            "--fail-on-regression",
        ]
    )

    returncode = evaluate._run_benchmark(args, parser)

    assert returncode == 1
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["overall_status"] in {"FAIL", "ERROR"}
