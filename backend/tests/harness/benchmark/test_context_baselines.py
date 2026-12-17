"""Contract tests for content-addressed context baselines and comparison (P3)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from benchmark.baselines import (
    BaselineCollisionError,
    BaselineError,
    baseline_identifier,
    build_baseline_manifest,
    collect_metrics,
    compare_baseline,
    list_baselines,
    load_baseline,
    publish_baseline,
    render_comparison_markdown,
    resolve_report_path,
)
from benchmark.context_cli import main_context

from benchmark import baselines

SUITE_DIR = "context-v1"


def _manifest(**overrides: Any) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "benchmark_version": "2.0.0",
        "report_schema_version": "context-report/1.0",
        "mode": "offline",
        "execution_mode": "fake",
        "source": {
            "git_commit": "a" * 40,
            "git_branch": "main",
            "worktree_dirty": False,
            "dirty_paths": [],
            "source_digest": "b" * 64,
        },
        "environment": {"python": "3.13.5"},
        "dataset": {
            "dataset_id": "context-v1",
            "version": "1.0.0",
            "sha256": "c" * 64,
            "schema_version": "2.1",
            "path": "evals/harness/datasets/context-v1.json",
            "fixture_catalog_version": "context-fixtures/1.0",
            "fixture_sha256": {"memory": "d" * 64},
            "case_count": 2,
        },
        "harness": {
            "assembly": "host-control-api",
            "provider_id": "benchmark.scripted",
            "model_id": "scripted-v2",
            "model_profile": "fake-a",
            "context_limit_tokens": 4096,
            "reserved_output_tokens": 256,
            "compaction_policy": "deterministic-context-builder-v1",
        },
        "request_params": {
            "seed": 0,
            "streaming": False,
            "response_format": None,
            "max_output_tokens": None,
            "warmup": 0,
            "request_interval_ms": 0,
        },
        "cache_config": {
            "prompt_cache_key_supported": False,
            "prompt_cache_key_scope": "run",
            "provider_cache_observable": False,
        },
        "repeat": 1,
        "seed": 0,
        "budget": {"max_model_calls": 10, "max_cost_usd": None},
        "generated_at": "2026-12-05T07:00:00Z",
    }
    manifest.update(overrides)
    return manifest


def _call(
    case_id: str,
    *,
    call_index: int = 0,
    input_tokens: int | None = 100,
    output_tokens: int | None = 20,
    cache_read_tokens: int | None = 40,
    latency_ms: int | float | None = 10,
    first_token_latency_ms: int | float | None = 2,
    status: str = "PASS",
    asserted: bool = True,
    tools_hash: str = "e" * 64,
    components: tuple[str, ...] = ("instruction:core#1", "user_input:input#1"),
    request_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "call_index": call_index,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cache_write_tokens": None,
        "latency_ms": latency_ms,
        "first_token_latency_ms": first_token_latency_ms,
        "tools_sha256": tools_hash,
        "request_evidence": request_evidence,
        "usage_complete": input_tokens is not None,
        "components": [
            {"component_id": component, "content_sha256": "f" * 64} for component in components
        ],
        "status": status,
        "asserted": asserted,
    }


def _case(
    case_id: str,
    *,
    status: str = "PASS",
    calls: list[dict[str, Any]] | None = None,
    assertions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "status": status,
        "calls": calls if calls is not None else [_call(case_id)],
        "assertions": assertions if assertions is not None else [],
    }


def _aggregates(cases: list[dict[str, Any]]) -> dict[str, Any]:
    calls = [call for case in cases for call in case["calls"]]
    inputs = [call["input_tokens"] for call in calls if call["input_tokens"] is not None]
    return {
        "case_count": len(cases),
        "executed_cases": len(cases),
        "passed_cases": sum(1 for case in cases if case["status"] == "PASS"),
        "failed_cases": sum(1 for case in cases if case["status"] == "FAIL"),
        "error_cases": 0,
        "not_run_cases": 0,
        "attempts": len(calls),
        "total_input_tokens": sum(inputs) if inputs else None,
        "usage_complete_calls": len(inputs),
    }


def _report(
    manifest: dict[str, Any] | None = None,
    *,
    cases: list[dict[str, Any]] | None = None,
    suite_assertions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    case_list = cases if cases is not None else [_case("C01"), _case("C02")]
    return {
        "schema_version": "context-report/1.0",
        "suite_id": SUITE_DIR,
        "title": "Context v1",
        "profile": "standard",
        "mode": (manifest or _manifest()).get("mode"),
        "manifest": manifest or _manifest(),
        "cases": case_list,
        "aggregates": _aggregates(case_list),
        "suite_assertions": suite_assertions
        if suite_assertions is not None
        else [{"name": "fixture.catalog_digest_matches", "passed": True}],
        "uncovered": [],
        "notes": [],
    }


def _write_archive(root: Path, report: dict[str, Any]) -> Path:
    suite = root / SUITE_DIR
    suite.mkdir(parents=True, exist_ok=True)
    (suite / baselines.REPORT_JSON).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (suite / baselines.REPORT_MARKDOWN).write_text("# report\n", encoding="utf-8")
    for case in report["cases"]:
        case_dir = suite / case["case_id"]
        case_dir.mkdir()
        lines = "\n".join(json.dumps(call) for call in case["calls"])
        (case_dir / baselines.CALLS_FILENAME).write_text(lines + "\n", encoding="utf-8")
        (case_dir / baselines.CONTEXT_DIFF_FILENAME).write_text(
            json.dumps({"schema_version": "context-diff/1.0", "diffs": []}),
            encoding="utf-8",
        )
    return suite


def _publish(tmp_path: Path, report: dict[str, Any], **kwargs: Any):
    suite = _write_archive(tmp_path / "archive", report)
    return publish_baseline(suite, baselines_root=tmp_path / "baselines", **kwargs)


def test_publish_is_content_addressed_and_idempotent(tmp_path: Path) -> None:
    report = _report()
    record = _publish(tmp_path, report)
    assert len(record.baseline_id) == 64
    assert record.path.name == record.baseline_id
    assert (record.path / baselines.MANIFEST_FILENAME).is_file()
    assert (record.path / baselines.REPORT_JSON).is_file()
    assert (record.path / baselines.CHECKSUMS_FILENAME).is_file()

    again = publish_baseline(record.path, baselines_root=tmp_path / "baselines")
    assert again.baseline_id == record.baseline_id
    assert len(list_baselines(tmp_path / "baselines")) == 1


def test_publish_never_overwrites_existing_baseline(tmp_path: Path) -> None:
    record = _publish(tmp_path, _report())
    original = (record.path / baselines.REPORT_JSON).read_bytes()

    changed = _report()
    changed["generated_at"] = "2026-12-05T08:00:00Z"
    changed["cases"][0]["status"] = "FAIL"
    changed["cases"][0]["calls"] = [_call("C01", input_tokens=999)]
    suite = _write_archive(tmp_path / "archive-2", changed)
    second = publish_baseline(suite, baselines_root=tmp_path / "baselines")
    assert second.baseline_id != record.baseline_id
    assert len(list_baselines(tmp_path / "baselines")) == 2
    assert (record.path / baselines.REPORT_JSON).read_bytes() == original


def test_publish_refuses_colliding_invalid_baseline_dir(tmp_path: Path) -> None:
    record = _publish(tmp_path, _report())
    manifest_path = record.path / baselines.MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["baseline_id"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(BaselineCollisionError):
        publish_baseline(
            tmp_path / "archive" / SUITE_DIR,
            baselines_root=tmp_path / "baselines",
        )


def test_baseline_manifest_captures_sampling_cache_and_results(tmp_path: Path) -> None:
    manifest = _manifest(
        request_params={
            "seed": 7,
            "streaming": True,
            "response_format": "json_object",
            "max_output_tokens": 128,
            "warmup": 1,
            "request_interval_ms": 250,
        },
        repeat=2,
        seed=7,
    )
    record = _publish(tmp_path, _report(manifest=manifest, cases=[_case("C01")]))

    payload = record.manifest
    assert payload["comparison"]["sampling"] == {
        "repeat": 2,
        "seed": 7,
        "warmup": 1,
        "request_interval_ms": 250,
    }
    assert payload["comparison"]["cache_config"]["prompt_cache_key_scope"] == "run"
    assert payload["sample_state"]["complete"] is True
    assert payload["sample_state"]["warmup_calls_excluded"] is True
    paths = [entry["path"] for entry in payload["result_files"]]
    assert paths == [
        "C01/calls.jsonl",
        "C01/context-diff.json",
        baselines.REPORT_JSON,
        baselines.REPORT_MARKDOWN,
    ]
    assert all(len(entry["sha256"]) == 64 for entry in payload["result_files"])


def test_load_baseline_rejects_tampered_result_file(tmp_path: Path) -> None:
    record = _publish(tmp_path, _report())
    calls_file = record.path / "C01" / baselines.CALLS_FILENAME
    calls_file.write_text(calls_file.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(BaselineError, match="digest mismatch"):
        load_baseline(record.path)


def test_load_baseline_rejects_tampered_manifest(tmp_path: Path) -> None:
    record = _publish(tmp_path, _report())
    manifest_path = record.path / baselines.MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["comparison"]["harness"]["model_profile"] = "tampered"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(BaselineError, match="digest mismatch"):
        load_baseline(record.path)


def test_comparison_is_compatible_for_matching_manifests(tmp_path: Path) -> None:
    record = _publish(tmp_path, _report())
    current = _write_archive(tmp_path / "current", _report())
    result = compare_baseline(record, current)
    assert result.compatible is True
    assert result.verdict == "compatible"
    assert result.regressions == ()
    assert result.differences == ()
    payload = result.to_dict()
    assert payload["schema_version"] == baselines.COMPARISON_SCHEMA_VERSION
    assert payload["baseline_metrics"]["weighted_cache_hit_ratio"] == pytest.approx(0.4)


def test_comparison_rejects_manifest_mismatch_unless_varied(tmp_path: Path) -> None:
    record = _publish(tmp_path, _report())
    changed_manifest = _manifest()
    changed_manifest["harness"]["model_profile"] = "fake-b"
    changed_manifest["generated_at"] = "2026-12-06T00:00:00Z"
    current = _write_archive(tmp_path / "current", _report(changed_manifest))

    strict = compare_baseline(record, current)
    assert strict.compatible is False
    assert strict.verdict == "incompatible"
    fields = {item["field"]: item for item in strict.differences}
    assert fields["harness.model_profile"]["allowed"] is False
    assert fields["harness.model_profile"]["baseline"] == "fake-a"

    varied = compare_baseline(record, current, vary=("harness.model_profile",))
    assert varied.compatible is True
    assert varied.verdict == "compatible"
    assert varied.differences[0]["allowed"] is True


def test_comparison_detects_case_and_assertion_regressions(tmp_path: Path) -> None:
    record = _publish(tmp_path, _report())
    failing = _report(
        cases=[_case("C01", status="FAIL"), _case("C02")],
        suite_assertions=[
            {"name": "fixture.catalog_digest_matches", "passed": False},
            {"name": "repeat.determinism.C01", "passed": False},
        ],
    )
    current = _write_archive(tmp_path / "current", failing)
    result = compare_baseline(record, current)
    assert result.compatible is True
    assert result.verdict == "regression"
    assert any("case C01" in item for item in result.regressions)
    assert any("fixture.catalog_digest_matches" in item for item in result.regressions)
    assert result.cases[0]["change"] == "modified"
    assert result.cases[0]["status"] == {"baseline": "PASS", "current": "FAIL"}
    markdown = render_comparison_markdown(result)
    assert "verdict: **regression**" in markdown
    assert "| pass_rate | 1.0 | 0.5 |" in markdown


def test_comparison_reports_added_and_removed_cases(tmp_path: Path) -> None:
    record = _publish(tmp_path, _report(cases=[_case("C01"), _case("C02")]))
    current = _write_archive(tmp_path / "current", _report(cases=[_case("C01"), _case("C03")]))
    result = compare_baseline(record, current)
    changes = {case["case_id"]: case["change"] for case in result.cases}
    assert changes == {"C02": "removed", "C03": "added"}
    assert any("C02 disappeared" in item for item in result.regressions)


def test_metrics_weight_cache_ratio_and_coverage(tmp_path: Path) -> None:
    report = _report(
        cases=[
            _case(
                "C01",
                calls=[
                    _call("C01", call_index=0, input_tokens=100, cache_read_tokens=40),
                    _call("C01", call_index=1, input_tokens=100, cache_read_tokens=10),
                    _call("C01", call_index=2, input_tokens=None, cache_read_tokens=None),
                ],
            )
        ]
    )
    metrics = collect_metrics(report)
    assert metrics["weighted_cache_hit_ratio"] == pytest.approx(50 / 200)
    # ``cache_hit_drop`` consumes ``cache_read_ratio``; legacy reports without the
    # aggregate key must fall back to the call-weighted ratio instead of staying None.
    assert metrics["cache_read_ratio"] == pytest.approx(50 / 200)
    report["aggregates"]["cache_read_ratio"] = 0.125
    assert collect_metrics(report)["cache_read_ratio"] == pytest.approx(0.125)
    assert metrics["cache_observed_calls"] == 2
    assert metrics["coverage"] == {
        "attempts": 3,
        "with_request_evidence": 0,
        "with_usage": 2,
        "usage_complete": 2,
    }
    assert metrics["attempts"] == 3
    assert metrics["total_input_tokens"] == 200


def test_metrics_latency_percentiles() -> None:
    report = _report(
        cases=[
            _case(
                "C01",
                calls=[
                    _call(
                        "C01",
                        call_index=index,
                        latency_ms=value,
                        first_token_latency_ms=value / 2,
                    )
                    for index, value in enumerate((10, 20, 30))
                ],
            )
        ]
    )
    metrics = collect_metrics(report)
    assert metrics["latency_p50_ms"] == 20
    assert metrics["latency_p95_ms"] == 30
    assert metrics["ttft_p50_ms"] == 10


def test_build_baseline_manifest_requires_complete_report() -> None:
    with pytest.raises(BaselineError):
        build_baseline_manifest({"manifest": {}, "aggregates": {}}, result_files=[])


def test_resolve_report_path_accepts_run_directory(tmp_path: Path) -> None:
    suite = _write_archive(tmp_path / "archive", _report())
    resolved = resolve_report_path(tmp_path / "archive")
    assert resolved == suite / baselines.REPORT_JSON
    assert resolve_report_path(resolved) == resolved


def test_baseline_identifier_changes_with_result_digests() -> None:
    first = build_baseline_manifest(
        _report(),
        [{"path": "context-report.json", "sha256": "1" * 64, "bytes": 10}],
    )
    second = build_baseline_manifest(
        _report(),
        [{"path": "context-report.json", "sha256": "2" * 64, "bytes": 10}],
    )
    assert baseline_identifier(first) != baseline_identifier(second)
    assert baseline_identifier(first) == baseline_identifier(dict(first))


# ---------------------------------------------------------------------------
# CLI: baseline / compare / evaluate
# ---------------------------------------------------------------------------


def _cli_json(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert lines, "CLI produced no output"
    return json.loads(lines[-1])


def test_cli_baseline_publishes_and_is_idempotent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _write_archive(tmp_path / "archive", _report())
    root = tmp_path / "baselines"
    code = main_context(
        [
            "baseline",
            "--report",
            str(suite),
            "--baselines-root",
            str(root),
            "--label",
            "sample=offline",
        ]
    )
    assert code == 0
    payload = _cli_json(capsys)
    assert payload["published"] is True
    baseline = payload["baseline"]
    assert len(baseline["baseline_id"]) == 64
    assert Path(baseline["path"]).is_dir()
    record = load_baseline(Path(baseline["path"]))
    assert record.manifest["labels"] == {"sample": "offline"}
    assert record.manifest["sample_state"]["complete"] is True

    again = main_context(
        [
            "baseline",
            "--report",
            str(suite),
            "--baselines-root",
            str(root),
            "--label",
            "sample=offline",
        ]
    )
    assert again == 0
    second = _cli_json(capsys)
    assert second["baseline"]["baseline_id"] == baseline["baseline_id"]
    assert len(list_baselines(root)) == 1


def test_cli_baseline_refuses_incomplete_archive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    failing = _report(cases=[_case("C01", status="FAIL"), _case("C02")])
    suite = _write_archive(tmp_path / "archive", failing)
    root = tmp_path / "baselines"
    code = main_context(["baseline", "--report", str(suite), "--baselines-root", str(root)])
    assert code == 2
    assert "refusing to publish" in _cli_json(capsys)["error"]
    assert list_baselines(root) == []


def test_cli_compare_exit_codes_and_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record = _publish(tmp_path, _report())
    root = tmp_path / "baselines"
    current = _write_archive(tmp_path / "current", _report())
    output = tmp_path / "comparison"

    code = main_context(
        [
            "compare",
            "--baseline",
            record.baseline_id,
            "--candidate",
            str(current),
            "--baselines-root",
            str(root),
            "--output-dir",
            str(output),
        ]
    )
    assert code == 0
    payload = _cli_json(capsys)
    assert payload["verdict"] == "compatible"
    assert payload["compatible"] is True
    assert (output / "comparison.json").is_file()
    assert "verdict: **compatible**" in (output / "comparison.md").read_text(encoding="utf-8")

    changed = _manifest()
    changed["harness"]["model_profile"] = "fake-b"
    incompatible_suite = _write_archive(tmp_path / "changed", _report(changed))
    code = main_context(
        [
            "compare",
            "--baseline",
            str(record.path),
            "--candidate",
            str(incompatible_suite),
            "--baselines-root",
            str(root),
        ]
    )
    assert code == 1
    assert _cli_json(capsys)["verdict"] == "incompatible"

    code = main_context(
        [
            "compare",
            "--baseline",
            str(record.path),
            "--candidate",
            str(incompatible_suite),
            "--baselines-root",
            str(root),
            "--vary",
            "harness.model_profile",
        ]
    )
    assert code == 0
    assert _cli_json(capsys)["verdict"] == "compatible"


def test_cli_compare_reports_regression(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    record = _publish(tmp_path, _report())
    failing = _report(cases=[_case("C01", status="FAIL"), _case("C02")])
    current = _write_archive(tmp_path / "current", failing)
    code = main_context(
        [
            "compare",
            "--baseline",
            record.baseline_id,
            "--candidate",
            str(current),
            "--baselines-root",
            str(tmp_path / "baselines"),
        ]
    )
    assert code == 1
    payload = _cli_json(capsys)
    assert payload["verdict"] == "regression"
    assert any("case C01" in item for item in payload["regressions"])


def test_cli_evaluate_enforces_thresholds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    passing = _write_archive(tmp_path / "passing", _report()) / baselines.REPORT_JSON
    assert main_context(["evaluate", "--report", str(passing)]) == 0
    payload = _cli_json(capsys)
    assert payload["passed"] is True
    assert payload["metrics"]["pass_rate"] == 1.0

    failing = (
        _write_archive(
            tmp_path / "failing",
            _report(cases=[_case("C01", status="FAIL"), _case("C02")]),
        )
        / baselines.REPORT_JSON
    )
    assert main_context(["evaluate", "--report", str(failing)]) == 1
    payload = _cli_json(capsys)
    assert payload["passed"] is False
    statuses = {check["check"]: check["status"] for check in payload["checks"]}
    assert statuses["correctness.pass_rate"] == "FAIL"
    assert statuses["completion.executed"] == "PASS"

    assert main_context(["evaluate", "--report", str(passing), "--require-request-evidence"]) == 1
    assert _cli_json(capsys)["passed"] is False


def _gate_payload() -> dict[str, Any]:
    return {
        "schema": "cache-benchmark-gate/1.0",
        "gates": {
            "offline_deterministic": {
                "min_pass_rate": 1.0,
                "min_completion": 1.0,
                "max_failing_cases": 0,
                "min_usage_coverage": 1.0,
            },
            "live_paid": {
                "min_pass_rate": 1.0,
                "min_completion": 1.0,
                "max_failing_cases": 0,
                "min_usage_coverage": 1.0,
                "require_provider_request_evidence": True,
            },
            "baseline_compare": {
                "incompatible_metrics": True,
                "max_cache_hit_drop": 0.05,
                "max_input_token_growth": 0.25,
            },
        },
    }


def test_cli_evaluate_reports_three_gate_categories(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = _report()
    suite = _write_archive(tmp_path / "archive", report)
    gate = tmp_path / "gate.json"
    gate.write_text(json.dumps(_gate_payload()), encoding="utf-8")

    assert (
        main_context(
            ["evaluate", "--report", str(suite / baselines.REPORT_JSON), "--gate", str(gate)]
        )
        == 0
    )
    payload = _cli_json(capsys)
    assert payload["mode"] == "offline"
    assert payload["gates"]["offline_deterministic"]["status"] == "PASS"
    assert payload["gates"]["live_paid"]["status"] == "NOT RUN"
    assert payload["gates"]["baseline_compare"]["status"] == "NOT RUN"
    assert {check["gate"] for check in payload["checks"]} == {"offline_deterministic"}


def test_cli_evaluate_baseline_compare_gate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record = _publish(tmp_path, _report())
    candidate = _write_archive(tmp_path / "candidate", _report()) / baselines.REPORT_JSON
    gate = tmp_path / "gate.json"
    gate.write_text(json.dumps(_gate_payload()), encoding="utf-8")

    code = main_context(
        [
            "evaluate",
            "--report",
            str(candidate),
            "--gate",
            str(gate),
            "--baseline",
            record.baseline_id,
            "--baselines-root",
            str(tmp_path / "baselines"),
        ]
    )
    assert code == 0
    payload = _cli_json(capsys)
    assert payload["gates"]["baseline_compare"]["status"] == "PASS"
    checks = {
        check["check"]: check["status"] for check in payload["gates"]["baseline_compare"]["checks"]
    }
    assert checks["compatibility"] == "PASS"
    assert checks["regressions"] == "PASS"


def test_cli_evaluate_fails_on_cache_hit_drop(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A cache-hit regression beyond ``max_cache_hit_drop`` must FAIL the baseline gate."""

    def _cache_report(cache_read_tokens: int) -> dict[str, Any]:
        calls = [_call("C01", cache_read_tokens=cache_read_tokens)]
        return _report(cases=[_case("C01", calls=calls)])

    baseline_report = _cache_report(60)
    record = _publish(tmp_path, baseline_report)
    gate = tmp_path / "gate.json"
    gate.write_text(json.dumps(_gate_payload()), encoding="utf-8")

    def _evaluate(archive_name: str, report: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        candidate = _write_archive(tmp_path / archive_name, report) / baselines.REPORT_JSON
        code = main_context(
            [
                "evaluate",
                "--report",
                str(candidate),
                "--gate",
                str(gate),
                "--baseline",
                record.baseline_id,
                "--baselines-root",
                str(tmp_path / "baselines"),
            ]
        )
        return code, _cli_json(capsys)

    healthy_code, healthy = _evaluate("healthy", baseline_report)
    assert healthy_code == 0
    assert healthy["metrics"]["cache_read_ratio"] == pytest.approx(0.6)
    healthy_checks = {
        check["check"]: check["status"] for check in healthy["gates"]["baseline_compare"]["checks"]
    }
    assert healthy_checks["cache_hit_drop"] == "PASS"

    degraded_code, degraded = _evaluate("degraded", _cache_report(10))
    assert degraded_code == 1
    assert degraded["passed"] is False
    assert degraded["gates"]["baseline_compare"]["status"] == "FAIL"
    degraded_checks = {
        check["check"]: check["status"] for check in degraded["gates"]["baseline_compare"]["checks"]
    }
    assert degraded_checks["cache_hit_drop"] == "FAIL"
    assert "cache_hit_drop=0.5" in next(
        check["detail"]
        for check in degraded["gates"]["baseline_compare"]["checks"]
        if check["check"] == "cache_hit_drop"
    )
