"""Tests for benchmark.reporting.compare (Deliverable D)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from benchmark.reporting.compare import (
    compare_report_files,
    compare_reports,
    comparison_from_dict,
    comparison_to_dict,
    render_comparison_markdown,
)


def _metrics(**overrides: float | int) -> dict[str, float | int]:
    metrics: dict[str, float | int] = {
        "model_calls": 2,
        "tool_calls": 1,
        "input_tokens": 100,
        "output_tokens": 10,
        "cost_usd": 0.01,
        "duration_ms": 100,
        "effects_applied": 1,
        "approval_requests": 0,
    }
    metrics.update(overrides)
    return metrics


def _case(
    case_id: str,
    *,
    status: str = "PASS",
    reachability: str = "FAKE_VERIFIED",
    task_success: bool | None = None,
    metrics: dict[str, float | int] | None = None,
) -> dict[str, object]:
    return {
        "case_id": case_id,
        "status": status,
        "reachability": reachability,
        "task_success": status == "PASS" if task_success is None else task_success,
        "metrics": metrics if metrics is not None else {},
    }


def _suite(suite_id: str, cases: list[dict[str, object]]) -> dict[str, object]:
    return {"suite_id": suite_id, "cases": cases}


def _report(
    run_id: str,
    suites: list[dict[str, object]],
    aggregate: dict[str, float | int] | None = None,
) -> dict[str, object]:
    return {
        "schema_version": "2.0",
        "run": {"run_id": run_id},
        "suites": suites,
        "aggregate": aggregate if aggregate is not None else {},
    }


def _baseline_report() -> dict[str, object]:
    return _report(
        "run-base",
        [
            _suite(
                "suite-a",
                [
                    _case("regressed", metrics=_metrics()),
                    _case(
                        "fixed",
                        status="ERROR",
                        task_success=False,
                        metrics=_metrics(model_calls=5),
                    ),
                    _case("downgraded", reachability="INTEGRATION_VERIFIED"),
                    _case("unchanged", metrics=_metrics()),
                    _case("vanished"),
                    _case("skipped-now"),
                ],
            )
        ],
        {
            "model_calls": 10,
            "tool_calls": 5,
            "input_tokens": 500,
            "output_tokens": 50,
            "cost_usd": 0.5,
            "duration_ms": 1000,
            "effects_applied": 2,
            "approval_requests": 0,
        },
    )


def _current_report() -> dict[str, object]:
    return _report(
        "run-curr",
        [
            _suite(
                "suite-a",
                [
                    _case(
                        "regressed",
                        status="FAIL",
                        task_success=False,
                        metrics=_metrics(model_calls=4, input_tokens=200),
                    ),
                    _case("fixed", metrics=_metrics(model_calls=3)),
                    _case("downgraded", reachability="FAKE_VERIFIED"),
                    _case("unchanged", metrics=_metrics()),
                    _case("skipped-now", status="SKIPPED", task_success=None),
                ],
            ),
            _suite("suite-b", [_case("brand-new")]),
        ],
        {
            "model_calls": 12,
            "tool_calls": 5,
            "input_tokens": 600,
            "output_tokens": 60,
            "cost_usd": 1.0,
            "duration_ms": 1000,
            "effects_applied": 2,
        },
    )


def test_compare_reports_classifies_cases() -> None:
    comparison = compare_reports(_baseline_report(), _current_report())

    assert comparison.schema_version == "1.0"
    assert comparison.baseline_run_id == "run-base"
    assert comparison.current_run_id == "run-curr"
    assert [delta.case_id for delta in comparison.regressions] == [
        "regressed",
        "skipped-now",
        "vanished",
    ]
    assert [delta.case_id for delta in comparison.fixes] == ["fixed"]
    assert [delta.case_id for delta in comparison.new_cases] == ["brand-new"]
    assert [delta.case_id for delta in comparison.missing_cases] == ["vanished"]
    assert [delta.case_id for delta in comparison.reachability_downgrades] == ["downgraded"]
    assert comparison.has_regressions is True

    regressed = comparison.regressions[0]
    assert regressed.change == "regression"
    assert regressed.baseline_status == "PASS"
    assert regressed.current_status == "FAIL"
    assert regressed.baseline_task_success is True
    assert regressed.current_task_success is False
    assert regressed.metric_deltas["model_calls"] == {
        "baseline": 2,
        "current": 4,
        "delta": 2,
    }
    assert regressed.metric_deltas["input_tokens"]["delta"] == 100
    assert regressed.reachability_baseline == "FAKE_VERIFIED"
    assert regressed.reachability_current == "FAKE_VERIFIED"

    vanished = comparison.regressions[-1]
    assert vanished.change == "missing"
    assert vanished.current_status is None
    assert vanished.metric_deltas == {}

    fixed = comparison.fixes[0]
    assert fixed.change == "fix"
    assert fixed.baseline_status == "ERROR"
    assert fixed.current_status == "PASS"

    new_case = comparison.new_cases[0]
    assert new_case.change == "new"
    assert new_case.baseline_status is None
    assert new_case.current_status == "PASS"

    downgrade = comparison.reachability_downgrades[0]
    assert downgrade.change == "changed"
    assert downgrade.reachability_baseline == "INTEGRATION_VERIFIED"
    assert downgrade.reachability_current == "FAKE_VERIFIED"


def test_compare_reports_metric_deltas_and_aggregate_delta() -> None:
    comparison = compare_reports(_baseline_report(), _current_report())

    unchanged = comparison.metric_deltas["suite-a"]["unchanged"]
    assert unchanged["model_calls"] == {"baseline": 2, "current": 2, "delta": 0}
    assert "approval_requests" not in comparison.aggregate_delta
    assert comparison.aggregate_delta["model_calls"] == {
        "baseline": 10,
        "current": 12,
        "delta": 2,
    }
    assert comparison.aggregate_delta["cost_usd"]["delta"] == pytest.approx(0.5)
    assert comparison.aggregate_delta["duration_ms"]["delta"] == 0.0


def test_reachability_downgrade_alone_is_not_a_status_regression() -> None:
    baseline = _report(
        "run-base", [_suite("suite-a", [_case("case-a", reachability="LIVE_VERIFIED")])]
    )
    current = _report(
        "run-curr", [_suite("suite-a", [_case("case-a", reachability="FAKE_VERIFIED")])]
    )

    comparison = compare_reports(baseline, current)

    assert comparison.has_regressions is False
    assert comparison.regressions == ()
    assert [delta.case_id for delta in comparison.reachability_downgrades] == ["case-a"]
    assert comparison.reachability_downgrades[0].change == "changed"


def test_compare_reports_tolerates_missing_or_malformed_input() -> None:
    empty = compare_reports({}, {})

    assert empty.schema_version == "1.0"
    assert empty.baseline_run_id is None
    assert empty.current_run_id is None
    assert empty.regressions == ()
    assert empty.has_regressions is False
    assert empty.aggregate_delta == {}
    assert empty.metric_deltas == {}

    tolerant = compare_reports(
        {"suites": [None, {"suite_id": "suite-a", "cases": [{"case_id": "only-baseline"}]}]},
        {"suites": "invalid"},
    )

    assert [delta.case_id for delta in tolerant.missing_cases] == ["only-baseline"]
    assert tolerant.regressions == ()
    assert tolerant.has_regressions is False


def test_comparison_dict_roundtrip_is_json_safe() -> None:
    comparison = compare_reports(_baseline_report(), _current_report())
    payload = comparison_to_dict(comparison)

    encoded = json.dumps(payload)  # must not raise
    assert '"schema_version": "1.0"' in encoded
    assert payload["regressions"][0]["change"] == "regression"

    parsed = comparison_from_dict(payload)

    assert parsed.schema_version == "1.0"
    assert parsed.baseline_run_id == "run-base"
    assert parsed.current_run_id == "run-curr"
    assert len(parsed.regressions) == len(comparison.regressions)
    assert [delta.case_id for delta in parsed.fixes] == ["fixed"]
    assert parsed.metric_deltas["suite-a"]["unchanged"]["model_calls"]["delta"] == 0
    assert parsed.aggregate_delta["model_calls"]["delta"] == 2
    assert parsed.has_regressions is True


def test_compare_report_files_roundtrip(tmp_path: Path) -> None:
    baseline_path = tmp_path / "baseline.json"
    current_path = tmp_path / "current.json"
    baseline_path.write_text(json.dumps(_baseline_report()), encoding="utf-8")
    current_path.write_text(json.dumps(_current_report()), encoding="utf-8")

    comparison = compare_report_files(baseline_path, current_path)

    assert comparison.baseline_run_id == "run-base"
    assert comparison.current_run_id == "run-curr"
    assert [delta.case_id for delta in comparison.regressions] == [
        "regressed",
        "skipped-now",
        "vanished",
    ]
    assert comparison.has_regressions is True


def test_render_comparison_markdown() -> None:
    comparison = compare_reports(_baseline_report(), _current_report())

    rendered = render_comparison_markdown(comparison)

    assert rendered.startswith("## Comparison")
    assert rendered.endswith("\n")
    assert "REGRESSIONS DETECTED" in rendered
    assert "### Regressions" in rendered
    assert "regressed" in rendered
    assert "skipped-now" in rendered
    assert "vanished" in rendered
    assert "### Fixes" in rendered
    assert "fixed" in rendered
    assert "brand-new" in rendered
    assert "### Reachability Downgrades" in rendered
    assert "downgraded" in rendered
    assert "### Aggregate Deltas" in rendered
    assert "model_calls" in rendered


def test_render_comparison_markdown_for_empty_comparison() -> None:
    rendered = render_comparison_markdown(compare_reports({}, {}))

    assert "no regressions" in rendered
    assert rendered.count("None.") == 5
    assert "No comparable aggregate metrics." in rendered
