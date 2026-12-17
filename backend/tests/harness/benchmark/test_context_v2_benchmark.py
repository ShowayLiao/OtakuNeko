"""Ctx-P7：context-v2 benchmark 数据集、套件清单与离线执行。"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from benchmark.baselines import compare_baseline, resolve_baseline
from benchmark.context_cli import main_context
from benchmark.context_scenario import CONTEXT_FIXTURE_CATALOG
from benchmark.contracts import ExecutionMode, SuiteKind
from benchmark.datasets import (
    CONTEXT_SCHEMA_VERSION,
    canonical_digest,
    load_context_dataset_by_id,
    load_suite_manifest,
)
from benchmark.runner import RunOptions, run_benchmark

BACKEND_ROOT = Path(__file__).resolve().parents[3]
CONTEXT_V2_CASES = (
    "D01",
    "D02",
    "D03",
    "D04",
    "D05",
    "D06",
    "D07",
    "D08",
    "D09",
    "D10",
    "D11",
    "D12",
)


def _status(value: object) -> str:
    return str(getattr(value, "value", value))


def _run(
    artifacts_dir: Path,
    *,
    suite: str = "context-v2",
    profile: str | None = "full",
    mode: str = "offline",
) -> Any:
    options = RunOptions(
        suites=(suite,),
        mode=ExecutionMode.LIVE if mode == "live" else ExecutionMode.FAKE,
        repeat=1,
        seed=0,
        artifacts_dir=artifacts_dir,
        profile=profile,
        case_ids=(),
        replay=mode == "replay",
    )
    return asyncio.run(run_benchmark(options))


def _context_report(artifacts_dir: Path, report: Any, suite: str = "context-v2") -> dict[str, Any]:
    path = artifacts_dir / report.run.run_id / suite / "context-report.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "context-benchmark/1.0"
    return payload


def _copy_candidate(
    source: Path,
    target: Path,
    mutate: Any | None = None,
) -> Path:
    copied = shutil.copytree(source, target)
    report_path = copied / "context-report.json"
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    if mutate is not None:
        mutate(payload)
    report_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return copied


def _assertion_names(case_payload: dict[str, Any]) -> set[str]:
    return {str(assertion["name"]) for assertion in case_payload["assertions"]}


def test_context_v2_dataset_and_suite_manifest_are_complete() -> None:
    dataset = load_context_dataset_by_id("context-v2")

    assert dataset.schema_version == CONTEXT_SCHEMA_VERSION == "2.1"
    assert dataset.dataset_id == "context-v2"
    assert tuple(case.case_id for case in dataset.cases) == CONTEXT_V2_CASES
    assert set(dataset.fixtures) == set(CONTEXT_FIXTURE_CATALOG)
    expected_digests = {key: canonical_digest(value) for key, value in dataset.fixtures.items()}
    assert dataset.fixture_digests() == expected_digests
    assert dataset.fixture_sha256 == expected_digests
    assert set(dataset.profiles["full"]) == set(CONTEXT_V2_CASES)
    assert set(dataset.profiles["standard"]) <= set(CONTEXT_V2_CASES)

    by_id = {case.case_id: case for case in dataset.cases}
    assert by_id["D01"].context is not None
    assert by_id["D03"].context.expect_instruction_components is True
    assert by_id["D03"].context.expect_memory_source is True
    assert by_id["D04"].context.expect_runtime_control is True
    assert by_id["D04"].context.expect_budget_notice_change is True
    assert by_id["D05"].context.expect_mailbox_source is True
    assert by_id["D05"].context.mailbox_present_refs == ("mailbox-active-1",)
    assert set(by_id["D05"].context.mailbox_absent_refs) == {
        "mailbox-superseded-1",
        "mailbox-deprecated-1",
        "mailbox-removed-1",
    }
    assert by_id["D06"].context.expect_dedupe is True
    assert by_id["D07"].context.expect_compaction_strategies == ("extractive-v1",)
    assert by_id["D08"].context.expect_compaction_strategies == ("extractive-v1",)
    assert by_id["D09"].context is not None
    assert by_id["D10"].context.expect_tool_rejection is True
    assert by_id["D11"].context.expect_usage_recorded is True
    assert by_id["D12"].context.expect_stable_identity is True

    manifest = load_suite_manifest(BACKEND_ROOT / "evals/harness/suites/context-v2/suite.json")
    assert manifest.kind is SuiteKind.CONTEXT
    assert manifest.suite_id == "context-v2"
    assert manifest.version == "1.0.0"
    assert manifest.mode is ExecutionMode.FAKE
    assert manifest.assembly == "host.control_api"
    assert manifest.replaces == "context-v1"
    assert manifest.context_dataset is not None
    assert manifest.context_dataset.dataset_id == "context-v2"
    assert manifest.case_count == len(CONTEXT_V2_CASES)


def test_context_v2_full_profile_offline_run_passes_with_v2_assertions(
    tmp_path: Path,
) -> None:
    artifacts = tmp_path / "artifacts"
    report = _run(artifacts)
    assert _status(report.overall_status) == "PASS"
    payload = _context_report(artifacts, report)

    statuses = [_status(case.status) for case in report.suites[0].cases]
    # D11 与 D12 各 repeat 两次，其余每个 case 一次。
    assert statuses.count("PASS") == len(CONTEXT_V2_CASES) + 2
    assert payload["manifest"]["dataset"]["schema_version"] == "2.1"
    assert payload["manifest"]["dataset"]["fixture_sha256"]

    by_id = {case["case_id"]: case for case in payload["cases"]}
    assert set(by_id) == set(CONTEXT_V2_CASES)
    assert "context.turn_ids" in _assertion_names(by_id["D01"])
    assert "context.instruction_components" in _assertion_names(by_id["D03"])
    assert "context.memory_source_present" in _assertion_names(by_id["D03"])
    assert "context.runtime_control_components" in _assertion_names(by_id["D04"])
    assert "context.budget_notice_changed" in _assertion_names(by_id["D04"])
    assert {
        "context.mailbox_source_present",
        "context.mailbox_absent_refs",
    } <= _assertion_names(by_id["D05"])
    assert "context.contributions_deduplicated" in _assertion_names(by_id["D06"])
    assert {
        "context.compaction_observed",
        "context.compaction_strategies",
    } <= _assertion_names(by_id["D07"])
    assert {
        "context.compaction_observed",
        "context.compaction_strategies",
    } <= _assertion_names(by_id["D08"])
    assert "context.stable_request_identity" in _assertion_names(by_id["D12"])

    # 断言全部通过（PASS 状态已隐含，这里显式区分 NOT RUN / SKIP）。
    for case_payload in payload["cases"]:
        assert case_payload["status"] == "PASS"


def test_context_list_and_doctor_commands_report_v2_suite(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main_context(["list", "--suite", "context-v2"]) == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing["suite"]["suite_id"] == "context-v2"
    assert listing["dataset"]["dataset_id"] == "context-v2"
    assert listing["dataset"]["schema_version"] == "2.1"
    assert [case["case_id"] for case in listing["cases"]] == list(CONTEXT_V2_CASES)

    assert main_context(["doctor", "--suite", "context-v2"]) == 0
    doctor = json.loads(capsys.readouterr().out)
    checks = {check["check"]: check["status"] for check in doctor["checks"]}
    assert checks["dataset.fixture_digests"] == "PASS"
    assert checks["dataset.profiles"] == "PASS"
    assert checks["assembly.host_control_api"] == "PASS"
    assert checks["capture.request_evidence"] == "NOT RUN"
    assert doctor["suite"] == "context-v2"
    assert doctor["exit"] == 0


def test_context_v1_dataset_and_suite_remain_the_historical_baseline() -> None:
    dataset = load_context_dataset_by_id("context-v1")
    assert dataset.dataset_id == "context-v1"
    assert dataset.fixture_sha256
    manifest = load_suite_manifest(BACKEND_ROOT / "evals/harness/suites/context-v1/suite.json")
    assert manifest.suite_id == "context-v1"
    assert manifest.replaces is None
    assert manifest.mode is ExecutionMode.FAKE


def test_context_v2_published_baseline_resolves_and_compares_reproducibly(
    tmp_path: Path,
) -> None:
    """重跑 context-v2 并对照仓库内 content-addressed 基线，比较可复现且无漂移。"""

    artifacts = tmp_path / "artifacts"
    report = _run(artifacts)
    candidate = artifacts / report.run.run_id / "context-v2"
    assert candidate.is_dir()
    baselines_root = BACKEND_ROOT / "evals/harness/baselines/context-v2"
    record = resolve_baseline(
        "3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde",
        baselines_root=baselines_root,
    )
    assert record.suite_id == "context-v2"
    assert record.mode == "offline"
    assert record.profile == "full"
    assert record.baseline_id == (
        "3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde"
    )
    assert record.manifest["comparison"]["dataset"]["sha256"] == (
        "9baf311c87aeb1540ba64b65ca8ae86fcecc567901498771beb9c053bf964e5f"
    )
    report_files = {
        str(entry.get("path")): str(entry.get("sha256"))
        for entry in record.manifest["result_files"]
        if isinstance(entry, dict)
    }
    assert report_files["context-report.json"] == (
        "8a37f41b9f0b9d34ff9ce653d4c7fb7545ce59d4a056cf3e9def1a3919b63fc6"
    )
    assert record.report["aggregates"]["passed_cases"] == 14
    assert record.report["aggregates"]["attempts"] == 38
    # The published baseline records the original authoring worktree path;
    # a clean checkout/validation tree has a different dataset.path. Treat
    # only that environment path as varied, as the context-v1 CI workflow does.
    result = compare_baseline(record, candidate, vary=("dataset.path",))
    payload = result.to_dict()
    assert payload["compatible"] is True
    assert all(
        difference["field"] == "dataset.path" and difference["allowed"] is True
        for difference in payload["differences"]
    )
    assert {difference["field"] for difference in payload["differences"]} <= {"dataset.path"}
    assert payload["regressions"] == []


def test_context_v2_dataset_path_variation_requires_trusted_content_proof(
    tmp_path: Path,
) -> None:
    artifacts = tmp_path / "artifacts"
    report = _run(artifacts)
    candidate = artifacts / report.run.run_id / "context-v2"
    record = resolve_baseline(
        "3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde",
        baselines_root=BACKEND_ROOT / "evals/harness/baselines/context-v2",
    )
    dataset_file = BACKEND_ROOT / "evals/harness/datasets/context-v2.json"
    original_dataset = json.loads(dataset_file.read_text(encoding="utf-8"))

    moved_dataset = tmp_path / "moved" / "context-v2.json"
    moved_dataset.parent.mkdir()
    shutil.copyfile(dataset_file, moved_dataset)

    def set_path(path: Path) -> Any:
        return lambda payload: payload["manifest"]["dataset"].__setitem__("path", str(path))

    relocated = _copy_candidate(
        candidate,
        tmp_path / "relocated",
        mutate=lambda payload: (
            payload["manifest"]["dataset"].__setitem__("path", str(moved_dataset)),
            payload["manifest"]["suite"]["dataset_identity"].__setitem__(
                "path",
                payload["manifest"]["suite"]["dataset_identity"]["path"].replace("\\", "/"),
            ),
        ),
    )
    same_content = compare_baseline(record, relocated, vary=("dataset.path",))
    assert same_content.compatible is True
    assert same_content.verdict == "compatible"
    assert same_content.regressions == ()
    fields = {item["field"]: item for item in same_content.differences}
    assert set(fields) == {"dataset.path"}
    assert fields["dataset.path"]["allowed"] is True

    changed_dataset = tmp_path / "changed" / "context-v2.json"
    changed_dataset.parent.mkdir()
    changed_payload = json.loads(json.dumps(original_dataset))
    changed_payload["description"] = f"{changed_payload['description']} (drifted)"
    changed_dataset.write_text(
        json.dumps(changed_payload, ensure_ascii=False),
        encoding="utf-8",
    )
    changed = _copy_candidate(
        candidate,
        tmp_path / "changed-run",
        mutate=set_path(changed_dataset),
    )
    changed_result = compare_baseline(record, changed, vary=("dataset.path",))
    assert changed_result.compatible is False
    assert changed_result.verdict == "incompatible"
    changed_fields = {item["field"]: item for item in changed_result.differences}
    assert changed_fields["dataset.path"]["allowed"] is False
    assert any("dataset.path variation not accepted" in note for note in changed_result.notes)

    unprovable = _copy_candidate(
        candidate,
        tmp_path / "unprovable",
        mutate=set_path(tmp_path / "missing" / "context-v2.json"),
    )
    unprovable_result = compare_baseline(record, unprovable, vary=("dataset.path",))
    assert unprovable_result.compatible is False
    assert {item["field"]: item for item in unprovable_result.differences}["dataset.path"][
        "allowed"
    ] is False

    other_drift = _copy_candidate(
        candidate,
        tmp_path / "other-drift",
        mutate=lambda payload: payload["manifest"]["dataset"].__setitem__("version", "9.9.9"),
    )
    other_result = compare_baseline(record, other_drift, vary=("dataset.path",))
    assert other_result.compatible is False
    other_fields = {item["field"]: item for item in other_result.differences}
    assert other_fields["dataset.version"]["allowed"] is False

    def relocate_and_drift_fixture(payload: dict[str, Any]) -> None:
        payload["manifest"]["dataset"]["path"] = str(moved_dataset)
        payload["manifest"]["dataset"]["fixture_sha256"]["fixture.answer"] = "0" * 64

    both_drift = _copy_candidate(
        candidate,
        tmp_path / "both-drift",
        mutate=relocate_and_drift_fixture,
    )
    both_result = compare_baseline(record, both_drift, vary=("dataset.path",))
    assert both_result.compatible is False
    both_fields = {item["field"]: item for item in both_result.differences}
    assert both_fields["dataset.path"]["allowed"] is False
    assert both_fields["dataset.fixture_sha256.fixture.answer"]["allowed"] is False

    def relocate_and_drift_suite(payload: dict[str, Any]) -> None:
        payload["manifest"]["dataset"]["path"] = str(moved_dataset)
        payload["manifest"]["suite"]["title"] = "Drifted suite title"

    suite_drift = _copy_candidate(
        candidate,
        tmp_path / "suite-drift",
        mutate=relocate_and_drift_suite,
    )
    suite_result = compare_baseline(record, suite_drift, vary=("dataset.path",))
    assert suite_result.compatible is False
    suite_fields = {item["field"]: item for item in suite_result.differences}
    assert suite_fields["dataset.path"]["allowed"] is False
