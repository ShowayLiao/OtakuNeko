"""Negative controls for the WEB-R1 ``web-external-v1`` benchmark.

The benchmark is only trustworthy if it actually fails when its fact chain or
its dataset expectations are tampered with.  These tests mutate a temporary
copy (or a module-level scenario constant) and assert the runner reports the
failure instead of silently passing.
"""

from __future__ import annotations

import json
from pathlib import Path

import benchmark.web_external_v1 as web


def _single_w03_dataset(tmp_path: Path, expect_patch: dict[str, object]) -> Path:
    dataset = json.loads(web.DATASET_PATH.read_text(encoding="utf-8"))
    cases = [case for case in dataset["cases"] if case["id"] == "W03"]
    assert len(cases) == 1
    case = cases[0]
    case["expect"] = {**case["expect"], **expect_patch}
    dataset["cases"] = [case]
    path = tmp_path / "dataset-w03.json"
    path.write_text(json.dumps(dataset, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_w03_fails_when_mock_body_omits_the_target_fact(tmp_path: Path, monkeypatch) -> None:
    sanitized = web.W03_FETCH_BODY.replace(web.W03_FACT, "（正文不含该事实）")
    assert web.W03_FACT not in sanitized
    monkeypatch.setattr(web, "W03_FETCH_BODY", sanitized)

    result = web.run_case("W03", tmp_path / "artifacts")

    assert result.passed is False
    assert f"missing_fact:{web.W03_FACT}" in result.failures
    assert result.metrics["provider_requests"] == 2


def test_dataset_expectation_mismatch_reports_expected_and_actual(tmp_path: Path) -> None:
    dataset_path = _single_w03_dataset(tmp_path, {"provider_requests": 42})

    report = web.run_dataset(dataset_path=dataset_path, artifacts_dir=tmp_path / "artifacts")

    assert report["summary"]["failed"] == 1
    case = report["cases"][0]
    assert case["id"] == "W03"
    assert case["passed"] is False
    rendered = [item["rendered"] for item in case["expectation_failures"]]
    assert any("expected=42" in line and "actual=2" in line for line in rendered), rendered


def test_unknown_expectation_key_is_reported_as_missing(tmp_path: Path) -> None:
    dataset_path = _single_w03_dataset(tmp_path, {"citationz": 1})

    report = web.run_dataset(dataset_path=dataset_path, artifacts_dir=tmp_path / "artifacts")

    assert report["summary"]["failed"] == 1
    rendered = [item["rendered"] for item in report["cases"][0]["expectation_failures"]]
    assert any("citationz" in line and "actual=missing" in line for line in rendered), rendered
