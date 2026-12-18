"""Context-engineering benchmark: dataset 2.1, CLI, offline/replay execution, diffs."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from benchmark.context_cli import main_context
from benchmark.context_scenario import CONTEXT_FIXTURE_CATALOG, CONTEXT_READ_CAPABILITY_IDS
from benchmark.contracts import ExecutionMode, ResultStatus, SuiteKind
from benchmark.datasets import (
    CONTEXT_SCHEMA_VERSION,
    canonical_digest,
    load_context_dataset_by_id,
    load_suite_manifest,
)
from benchmark.runner import RunOptions, run_benchmark

BACKEND_ROOT = Path(__file__).resolve().parents[3]
CONTEXT_CASES = (
    "C01",
    "C02",
    "C03",
    "C04a",
    "C04b",
    "C05a",
    "C05b",
    "C06a",
    "C06b",
    "C07",
)


def _status(value: object) -> str:
    return str(getattr(value, "value", value))


def _run(
    artifacts_dir: Path,
    *,
    profile: str | None = "standard",
    case_ids: tuple[str, ...] = (),
    repeat: int = 1,
    mode: str = "offline",
) -> Any:
    options = RunOptions(
        suites=("context-v1",),
        mode=ExecutionMode.LIVE if mode == "live" else ExecutionMode.FAKE,
        repeat=repeat,
        seed=0,
        artifacts_dir=artifacts_dir,
        profile=profile,
        case_ids=case_ids,
        replay=mode == "replay",
    )
    return asyncio.run(run_benchmark(options))


def _context_report(artifacts_dir: Path, report: Any) -> dict[str, Any]:
    path = artifacts_dir / report.run.run_id / "context-v1" / "context-report.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "context-benchmark/1.0"
    return payload


def _case_payload(report_payload: dict[str, Any], case_id: str) -> dict[str, Any]:
    matches = [case for case in report_payload["cases"] if case["case_id"] == case_id]
    assert matches, case_id
    return matches[0]


def _read_calls(case_payload: dict[str, Any]) -> list[dict[str, Any]]:
    path = Path(case_payload["artifact_dir"]) / "calls.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line]


def test_context_dataset_schema_fixtures_and_profiles() -> None:
    dataset = load_context_dataset_by_id("context-v1")

    assert dataset.schema_version == CONTEXT_SCHEMA_VERSION == "2.1"
    assert dataset.dataset_id == "context-v1"
    assert tuple(case.case_id for case in dataset.cases) == CONTEXT_CASES
    # context-v2 新增的 mailbox fixture 是 catalog 的加法扩展，context-v1
    # 数据集本身保持不变，这里按 v1 引用集合做严格等值断言。
    assert set(dataset.fixtures) == set(CONTEXT_FIXTURE_CATALOG) - {"fixture.mailbox_v1"}
    expected_digests = {key: canonical_digest(value) for key, value in dataset.fixtures.items()}
    assert dataset.fixture_digests() == expected_digests
    assert dataset.fixture_sha256 == expected_digests
    assert set(dataset.profiles["standard"]) == set(CONTEXT_CASES[:9])
    assert set(dataset.profiles["full"]) == set(CONTEXT_CASES)
    assert {case.case_id for case in dataset.profile_cases("standard")} == set(CONTEXT_CASES[:9])

    single_turn = dataset.cases[0]
    assert single_turn.context is not None
    assert single_turn.context.repeat == 2
    assert single_turn.turn_specs and all(spec.turn_id for spec in single_turn.turn_specs)
    assert CONTEXT_READ_CAPABILITY_IDS == (
        "memory_search",
        "media_search",
        "library_query",
        "media_catalog",
        "media_detail",
        "source_bangumi",
        "source_tmdb",
    )


def test_context_list_and_doctor_commands(capsys: pytest.CaptureFixture[str]) -> None:
    assert main_context(["list", "--suite", "context-v1"]) == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing["suite"]["suite_id"] == "context-v1"
    assert listing["dataset"]["schema_version"] == "2.1"
    assert listing["dataset"]["fixture_catalog_version"] == "fixture-v1"
    assert [case["case_id"] for case in listing["cases"]] == list(CONTEXT_CASES)
    assert set(listing["dataset"]["profiles"]) == {"standard", "full"}

    assert main_context(["doctor", "--suite", "context-v1"]) == 0
    doctor = json.loads(capsys.readouterr().out)
    checks = {check["check"]: check["status"] for check in doctor["checks"]}
    assert checks["dataset.fixture_digests"] == "PASS"
    assert checks["dataset.profiles"] == "PASS"
    assert checks["assembly.host_control_api"] == "PASS"
    assert checks["capture.request_evidence"] == "NOT RUN"
    assert doctor["exit"] == 0


def test_context_full_profile_offline_run_produces_reports_and_diffs(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    manifest = load_suite_manifest(BACKEND_ROOT / "evals/harness/suites/context-v1/suite.json")
    assert manifest.kind is SuiteKind.CONTEXT

    report = _run(artifacts, profile="full")
    payload = _context_report(artifacts, report)

    assert _status(report.overall_status) == "PASS"
    assert len(report.suites) == 1
    statuses = [_status(case.status) for case in report.suites[0].cases]
    assert statuses.count("PASS") == 11  # C01 repeats twice, the other nine run once.
    assert payload["manifest"]["dataset"]["schema_version"] == "2.1"
    assert payload["manifest"]["dataset"]["fixture_sha256"]
    assert payload["manifest"]["harness"]["profile"] == "full"
    assert payload["manifest"]["request_params"]["warmup"] == 0
    assert payload["manifest"]["request_params"]["request_interval_ms"] == 0
    attempts = sum(len(case["calls"]) for case in payload["cases"])
    assert payload["aggregates"]["attempts"] == attempts
    assert payload["aggregates"]["usage_complete_calls"] == attempts
    assert payload["aggregates"]["coverage"]["with_request_evidence"] == 0
    uncovered = payload["uncovered"]
    assert any("llm-summary" in item for item in uncovered)
    assert any("live mode" in item for item in uncovered)

    calls = _read_calls(_case_payload(payload, "C01"))
    assert calls[0]["call_kind"] == "conversation"
    assert calls[0]["request_sha256"]
    assert calls[0]["messages_sha256"] and calls[0]["tools_sha256"]
    assert calls[0]["system_sha256"]
    assert calls[0]["components"]
    assert calls[0]["journal_usage_simulated"] is True
    assert calls[0]["usage_source"] == "provider"
    assert calls[0]["usage_complete"] is True

    multi_turn = _case_payload(payload, "C02")
    diff = multi_turn["context_diffs"]["diffs"]
    assert len(diff) == 2
    assert diff[0]["identical"] is False
    assert diff[0]["first_divergence_index"] == 1
    assert diff[0]["stable_prefix_length"] == 1
    assert diff[1]["first_divergence_index"] == 3
    assert diff[1]["stable_prefix_length"] == 3
    assert diff[0]["counts"]["added"] == 3
    assert diff[0]["counts"]["moved"] >= 1
    assert multi_turn["context_diff"]["to_turn"] == 2
    assert multi_turn["context_diff"]["stable_prefix_length"] == 3

    compaction = _read_calls(_case_payload(payload, "C07"))
    events = [event for call in compaction for event in call["compaction_events"]]
    assert events and {event["strategy"] for event in events} == {"extractive-v1"}
    assert all(
        event["estimated_tokens_after"] < event["estimated_tokens_before"] for event in events
    )

    notice = _read_calls(_case_payload(payload, "C05a"))
    assert len(notice) == 2
    assert len({call["budget_notice_sha256"] for call in notice}) == 2
    assert {assertion["name"] for assertion in _case_payload(payload, "C05a")["assertions"]} >= {
        "context.budget_notice_changed",
        "context.user_input_stable",
    }

    rejection = _case_payload(payload, "C06a")
    assert rejection["task_success"] is True
    assert {assertion["name"] for assertion in rejection["assertions"]} >= {
        "context.hidden_tool_rejected"
    }


def test_context_repeat_determinism_and_replay_parity(tmp_path: Path) -> None:
    artifacts = tmp_path / "repeat-replay"
    report = _run(
        artifacts,
        profile=None,
        case_ids=("C01", "C02"),
        repeat=2,
        mode="replay",
    )
    payload = _context_report(artifacts, report)

    assert _status(report.overall_status) == "PASS"
    assertions = {item["name"]: item["passed"] for item in payload["suite_assertions"]}
    assert assertions["repeat.determinism.C01"] is True
    assert assertions["repeat.determinism.C02"] is True

    for case_id in ("C01", "C02"):
        case_payload = _case_payload(payload, case_id)
        replay = case_payload["replay"]
        assert replay["request_fingerprints_identical"] is True, replay["differences"]
        assert replay["differences"] == []
        assert replay["replay_status"] == "PASS"
        assert replay["journal_usage_simulated"] is True
        assert replay["recorded_exchanges"] == len(_read_calls(case_payload))


def test_live_mode_is_gated_and_reports_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HARNESS_MODEL_BASE_URL", raising=False)
    monkeypatch.delenv("HARNESS_MODEL_API_KEY", raising=False)

    assert main_context(["run", "--suite", "context-v1", "--mode", "live"]) == 2
    assert (
        main_context(
            [
                "run",
                "--suite",
                "context-v1",
                "--case",
                "C01",
                "--mode",
                "live",
                "--allow-live",
                "--allow-paid",
                "--max-model-calls",
                "4",
                "--max-output-tokens",
                "256",
                "--max-total-tokens",
                "4096",
                "--max-cost-usd",
                "0.01",
                "--output-dir",
                str(tmp_path / "cli-live"),
            ]
        )
        == 0
    )

    report = _run(tmp_path / "live", case_ids=("C01",), mode="live")
    assert _status(report.overall_status) == "NOT_RUN"
    suite = report.suites[0]
    assert suite.cases
    assert all(case.status is ResultStatus.NOT_RUN for case in suite.cases)
    assert any("live_opt_in_required" in case.failure_types for case in suite.cases)


def test_context_cli_dry_run_and_budget_rejection(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HARNESS_MODEL_BASE_URL", raising=False)
    monkeypatch.delenv("HARNESS_MODEL_API_KEY", raising=False)

    assert main_context(["run", "--suite", "context-v1", "--profile", "standard", "--dry-run"]) == 0
    dry_run = json.loads(capsys.readouterr().out)
    assert dry_run["provider_calls_issued"] is False
    assert len(dry_run["case_ids"]) == 9
    assert dry_run["estimated"]["estimated_model_calls"] >= len(dry_run["case_ids"])
    assert dry_run["upper_bound"]["model_calls"] >= dry_run["estimated"]["estimated_model_calls"]

    exit_code = main_context(
        [
            "run",
            "--suite",
            "context-v1",
            "--case",
            "C01",
            "--mode",
            "live",
            "--allow-live",
            "--allow-paid",
            "--max-model-calls",
            "0",
            "--max-output-tokens",
            "256",
            "--max-total-tokens",
            "4096",
            "--max-cost-usd",
            "0.01",
        ]
    )
    assert exit_code == 2
    error = json.loads(capsys.readouterr().out)
    assert "exceed --max-model-calls" in error["error"]
