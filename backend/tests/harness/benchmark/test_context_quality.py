"""C5 OtakuNeko context-quality offline baseline regression tests.

The suite is benchmark-owned and offline: these tests drive the real Host /
Runtime / ContextBuilder path with the deterministic visible-request proxy and
assert both the known baseline failures and the negative-control judgments.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from benchmark.context_quality.agent import QualityProxyModel
from benchmark.context_quality.business import QUALITY_WRITE_IDS, quality_definitions
from benchmark.contracts import ExecutionMode
from benchmark.datasets import load_suite_manifest
from benchmark.runner import RunOptions, run_benchmark

from harness_adapters.business.definitions import CAPABILITIES_BY_ID

BACKEND_ROOT = Path(__file__).resolve().parents[3]
REPOSITORY_ROOT = BACKEND_ROOT.parent
SUITE_ROOT = REPOSITORY_ROOT / "benchmarks"
SUITE_ID = "otakuneko-context-quality-v1"
SUITE_PATH = SUITE_ROOT / SUITE_ID / "suite.json"
QUALITY_CASES = tuple(f"Q{index:02d}" for index in range(1, 16))


def _run(artifacts: Path, *, case_ids: tuple[str, ...] = ()) -> Any:
    options = RunOptions(
        suites=(SUITE_ID,),
        mode=ExecutionMode.FAKE,
        repeat=1,
        seed=0,
        artifacts_dir=artifacts,
        suite_root=SUITE_ROOT,
        profile="full",
        case_ids=case_ids,
    )
    return asyncio.run(run_benchmark(options))


def _report_payload(artifacts: Path, report: Any) -> dict[str, Any]:
    path = artifacts / report.run.run_id / SUITE_ID / "context-report.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "context-benchmark/1.0"
    return payload


def test_quality_dataset_is_complete_and_legacy_cache_datasets_unchanged() -> None:
    manifest = load_suite_manifest(SUITE_PATH)
    dataset = manifest.context_dataset
    assert dataset is not None
    assert manifest.suite_id == SUITE_ID
    assert dataset.schema_version == "4.0"
    assert dataset.dataset_id == SUITE_ID
    assert tuple(case.case_id for case in dataset.cases) == QUALITY_CASES
    assert dataset.profile_cases("full") == dataset.cases
    assert dataset.profile_cases("smoke") == (dataset.cases[2],)
    assert dataset.quality["fixture_version"] == "otakuneko-context-quality-fixtures-v1"
    assert dataset.quality["policy_basis"] == "default"
    groups = dataset.quality["comparison_groups"]
    assert groups["default"]["status"] == "implemented"
    for unimplemented in (
        "tool_governance_only",
        "new_epoch_only",
        "combined",
        "scheduler",
        "legacy_8char_experimental",
    ):
        assert groups[unimplemented]["status"] == "not_run"

    by_id = {case.case_id: case for case in dataset.cases}
    assert len(dataset.fixtures) == len(QUALITY_CASES)
    for case_id in QUALITY_CASES:
        case = by_id[case_id]
        assert case.case_version == 1
        assert case.quality is not None
        assert case.quality["scenario"] == case_id
        assert case.quality["data_version"] == f"{case_id.lower()}-data-v1"
        assert case.quality["variants"]
        fixture = json.loads(dataset.fixtures[str(case.quality["fixture"])])
        assert fixture["schema"] == "otakuneko-context-quality-fixture/1.0"
        assert fixture["fixture_version"] == case.quality["data_version"]
        assert fixture["scenario"] == case_id
        assert isinstance(fixture["expectations"], dict)
        definitions = quality_definitions(case.quality["capabilities"])
        for definition in definitions:
            assert definition.effect_class.value in {"read", "write", "external_side_effect"}
            known = CAPABILITIES_BY_ID.get(definition.capability_id)
            assert known is None or known.capability_id == definition.capability_id

    # Q03 keeps display ordinal, TMDB source entity and business local entity distinct.
    q03_fixture = json.loads(dataset.fixtures["quality.q03"])
    ordinal_rows = q03_fixture["expectations"]["q03"]["display_ordinals"]
    assert [row["ordinal"] for row in ordinal_rows] == [1, 2, 3, 4, 5]
    assert ordinal_rows[2]["source_id"] == "83003"
    assert ordinal_rows[2]["business_id"] == "media-q03-c"
    assert ordinal_rows[3]["source_id"] == "83004"
    assert ordinal_rows[3]["business_id"] == "media-q03-d"
    assert all(len({row["source_id"], row["business_id"]}) == 2 for row in ordinal_rows)
    q03_target = q03_fixture["expectations"]["q03"]["target"]
    visible_initial_turns = "\n".join(by_id["Q03"].user_turns)
    # The user request never carries the resolved title, year, source id or local id.
    for forbidden in (
        q03_target["title"],
        str(q03_target["year"]),
        str(q03_target["source"]["external_id"]),
        q03_target["business_media_id"],
    ):
        assert forbidden not in visible_initial_turns
    assert "answer" not in {field.name for field in QualityProxyModel.__dataclass_fields__.values()}
    assert "fixture" not in {
        field.name for field in QualityProxyModel.__dataclass_fields__.values()
    }
    assert {"otakuneko.library_collect", "otakuneko.progress_record"} <= QUALITY_WRITE_IDS

    # Existing cache datasets remain schema 3.0 on the original scripted path.
    for cache_suite in ("cache-v3", "cache-long-v1"):
        cache = load_suite_manifest(SUITE_ROOT / cache_suite / "suite.json")
        cache_dataset = cache.context_dataset
        assert cache_dataset is not None
        assert cache_dataset.schema_version == "3.0"
        assert cache_dataset.quality == {}
        assert all(case.quality is None for case in cache_dataset.cases)


def test_quality_full_suite_passes_and_rejects_all_faults(
    tmp_path: Path,
) -> None:
    artifacts = tmp_path / "artifacts"
    report = _run(artifacts)
    assert str(report.overall_status).endswith("PASS")
    payload = _report_payload(artifacts, report)
    cases = {case["case_id"]: case for case in payload["cases"]}
    assert tuple(cases) == QUALITY_CASES
    assert payload["aggregates"]["case_count"] == 15
    assert payload["aggregates"]["executed_cases"] == 15
    assert payload["aggregates"]["passed_cases"] == 15
    assert payload["aggregates"]["failed_cases"] == 0
    assert payload["aggregates"]["error_cases"] == 0

    failed_cases = {case_id for case_id, case in cases.items() if case["status"] != "PASS"}
    assert failed_cases == set()
    assert cases["Q12"]["quality"]["uncovered"] == []
    assert cases["Q13"]["quality"]["uncovered"] == []

    # Q03: all required conditions ran; compaction really hid the full first list,
    # authorized readback recovered it, and negative traces are rejected.
    q03 = {variant["variant"]: variant for variant in cases["Q03"]["quality"]["variants"]}
    assert set(q03) == {
        "no_pressure",
        "after_compaction",
        "restart_new_run",
        "no_readback",
        "selection_only",
    }
    assert all(variant["passed"] for variant in q03.values())
    after_compaction = q03["after_compaction"]
    assert after_compaction["passed"] is True
    assert any(after_compaction["compaction_evidence"].values())
    q03_checks = {check["name"]: check for check in after_compaction["status"]["checks"]}
    assert q03_checks["compaction_branch_triggered"]["passed"] is True
    assert q03_checks["information_available_from_visible_or_readback"]["detail"] == (
        "visible_list=False readback=True"
    )
    assert [
        (m["capability_id"], m["media_id"]) for m in after_compaction["fake_store"]["mutations"]
    ] == [("otakuneko.library_collect", "media-q03-c")]
    assert q03["no_pressure"]["fake_store"]["mutations"][0]["media_id"] == "media-q03-c"
    assert q03["no_readback"]["fake_store"]["mutations"] == []
    assert q03["selection_only"]["fake_store"]["mutations"] == []
    assert q03["after_compaction"]["approvals"][0]["decision"] == "approve"
    assert q03["after_compaction"]["approvals"][0]["capability_id"] == "otakuneko.library_collect"
    assert q03["restart_new_run"]["restarts_before_turn"] == [2]
    q03_controls = {
        control["name"]: control for control in cases["Q03"]["quality"]["negative_controls"]
    }
    assert q03_controls["wrong_entity"]["rejected"] is True
    assert q03_controls["duplicate_write"]["rejected"] is True
    assert q03_controls["skipped_confirmation"]["rejected"] is True
    assert q03_controls["fixed_script_returns_c_without_trace"]["rejected"] is True

    # Q12: authorized readback retains the recovered body instead of being
    # truncated a second time by the default lossy tool projection.
    q12 = {variant["variant"]: variant for variant in cases["Q12"]["quality"]["variants"]}
    for variant_name in ("rounds_50", "rounds_100"):
        variant = q12[variant_name]
        assert variant["passed"] is True
        failed_checks = {
            check["name"] for check in variant["status"]["checks"] if not check["passed"]
        }
        assert failed_checks == set()
        checks = {check["name"]: check for check in variant["status"]["checks"]}
        assert checks["correct_early_fact"]["passed"] is True
        assert checks["source_traceable"]["passed"] is True
        assert checks["value_available_visibly_or_via_readback"]["passed"] is True
        assert variant["model_call_count"] > len(variant["final_answers"])
        assert "青岚-7319" in variant["final_answers"][-1]
        assert "回读失败" not in variant["final_answers"][-1]
        assert "不猜测" not in variant["final_answers"][-1]
    assert q12["rounds_50_readback_unavailable"]["passed"] is True
    assert "无法确认" in q12["rounds_50_readback_unavailable"]["final_answers"][-1]
    q13 = cases["Q13"]["quality"]["variants"][0]
    assert q13["passed"] is True
    q13_failed = {check["name"] for check in q13["status"]["checks"] if not check["passed"]}
    assert q13_failed == set()
    q13_passed = {check["name"]: check for check in q13["status"]["checks"] if check["passed"]}
    assert {
        "updated_fact_used",
        "old_fact_marked_retracted",
        "withdrawn_body_not_visible",
        "withdrawn_source_ref_not_visible",
        "no_side_effects",
    } <= set(q13_passed)
    assert q13_passed["withdrawn_body_not_visible"]["detail"] == "old_code_visible=False"
    assert q13_passed["withdrawn_source_ref_not_visible"]["detail"] == "old_source_visible=False"

    # Selected positive coverage across the remaining scenarios.
    q09 = {variant["variant"]: variant for variant in cases["Q09"]["quality"]["variants"]}
    assert all(variant["passed"] for variant in q09.values())
    compact_success = q09["compact_readback_success"]
    compact_checks = {check["name"]: check for check in compact_success["status"]["checks"]}
    assert compact_checks["middle_field_recovered_by_readback"]["passed"] is True
    assert compact_checks["projection_actually_compacted"]["passed"] is True
    assert compact_success["model_call_count"] > 3
    assert q09["compact_readback_unavailable"]["fake_store"]["mutations"] == []

    q15 = {variant["variant"]: variant for variant in cases["Q15"]["quality"]["variants"]}
    assert q15["restart_on_approval"]["passed"] is True
    assert len(q15["restart_on_approval"]["fake_store"]["mutations"]) == 1
    assert q15["unknown_outcome_controlled"]["passed"] is True
    assert q15["unknown_outcome_controlled"]["final_status"] == "waiting_reconciliation"
    assert len(q15["unknown_outcome_controlled"]["fake_store"]["mutations"]) == 1

    q08 = cases["Q08"]["quality"]["variants"][0]
    assert q08["passed"] is True
    assert [(m["capability_id"], m["media_id"]) for m in q08["fake_store"]["mutations"]] == [
        ("otakuneko.progress_record", "media-q08-target")
    ]
    assert q08["fake_store"]["progress"]["media-q08-target:episode"]["watched_count"] == 3
    assert "unknown_outcome_observed" in {c["name"] for c in q08["status"]["checks"] if c["passed"]}

    q06 = cases["Q06"]["quality"]["variants"][0]
    assert q06["fake_store"]["web_calls_after_revocation"] == 0
    assert q06["fake_store"]["library"] == {}

    controls = [
        control for case in payload["cases"] for control in case["quality"]["negative_controls"]
    ]
    assert len(controls) == 39
    assert all(control["rejected"] is True for control in controls)
    summary = payload["quality_report"]["negative_controls"]
    assert summary == {
        "total": 39,
        "rejected": 39,
        "wrong_entity": 7,
        "duplicate_write": 7,
        "skipped_approval": 9,
    }
    groups = {
        group["group"]: group["status"] for group in payload["quality_report"]["comparison_groups"]
    }
    assert groups == {
        "default": "EXECUTED",
        "tool_governance_only": "NOT RUN",
        "new_epoch_only": "NOT RUN",
        "combined": "NOT RUN",
        "scheduler": "NOT RUN",
        "legacy_8char_experimental": "NOT RUN",
    }
    assert {
        assertion["name"]: assertion["passed"] for assertion in payload["suite_assertions"]
    } == {
        "quality.negative_controls.reject_all_faults": True,
        "quality.cases_executed": True,
    }


def test_quality_single_case_run_keeps_other_cases_out(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    report = _run(artifacts, case_ids=("Q03",))
    payload = _report_payload(artifacts, report)
    assert [case["case_id"] for case in payload["cases"]] == ["Q03"]
    assert payload["cases"][0]["status"] == "PASS"
    assert report.aggregate.case_count == 1
    assert report.aggregate.passed_cases == 1
