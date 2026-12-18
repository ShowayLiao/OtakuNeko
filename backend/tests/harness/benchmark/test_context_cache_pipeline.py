"""P1 cache-pipeline tests: warmup stages, intervals, prefix diagnostics, fixtures."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from benchmark.context_runner import _cache_plan, _sleep_interval, _warmup_case_for
from benchmark.contracts import ExecutionMode, ResultStatus
from benchmark.datasets import load_context_dataset, load_suite_manifest
from benchmark.runner import RunOptions, run_benchmark

REPO_ROOT = Path(__file__).resolve().parents[4]
SUITE_PATH = REPO_ROOT / "benchmarks" / "cache-v2" / "suite.json"


def _run(
    artifacts_dir: Path,
    *,
    profile: str | None = "standard",
    case_ids: tuple[str, ...] = (),
    repeat: int = 1,
) -> tuple[Any, dict[str, Any]]:
    manifest = load_suite_manifest(SUITE_PATH)
    options = RunOptions(
        suites=(manifest.suite_id,),
        suite_root=SUITE_PATH.parent.parent,
        mode=ExecutionMode.FAKE,
        repeat=repeat,
        seed=0,
        artifacts_dir=artifacts_dir,
        profile=profile,
        case_ids=case_ids,
    )
    report = asyncio.run(run_benchmark(options))
    payload = json.loads(
        (artifacts_dir / report.run.run_id / manifest.suite_id / "context-report.json").read_text(
            encoding="utf-8"
        )
    )
    return report, payload


def _case(payload: dict[str, Any], case_id: str) -> dict[str, Any]:
    matches = [case for case in payload["cases"] if case["case_id"] == case_id]
    assert matches, case_id
    return matches[0]


def _calls(case_payload: dict[str, Any]) -> list[dict[str, Any]]:
    path = Path(case_payload["artifact_dir"]) / "calls.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_dataset_loads_fixture_files_and_profile_budgets() -> None:
    dataset = load_context_dataset(SUITE_PATH.parent / "dataset.json")

    assert dataset.dataset_id == "cache-v2"
    assert len(dataset.cases) == 23
    for key in (
        "fixture_data.media_catalog",
        "fixture_data.collections",
        "fixture_data.memories",
        "fixture_data.source_bangumi",
        "fixture_data.source_tmdb",
    ):
        assert key in dataset.fixture_sources
        assert key in dataset.fixtures
        assert len(dataset.fixtures[key]) > 100
    assert dataset.profile_budget("smoke") == {
        "max_cases": 2,
        "max_total_tokens": 10000,
    }
    assert dataset.profile_budget("full") == {
        "max_cases": 23,
        "max_total_tokens": 400000,
    }
    for profile in ("smoke", "standard", "business", "full", "stress"):
        selected = [case.case_id for case in dataset.profile_cases(profile)]
        budget = dataset.profile_budget(profile) or {}
        assert selected, profile
        assert len(selected) <= int(budget.get("max_cases") or len(selected))


def test_warmup_runs_isolated_measurement_stage(tmp_path: Path) -> None:
    report, payload = _run(tmp_path, profile="smoke", case_ids=("CACHE-IDENTICAL",))

    assert str(report.overall_status) == "PASS"
    stages = payload["aggregates_by_stage"]
    assert stages["warmup"]["attempts"] == 1
    assert stages["measurement"]["attempts"] == 1
    assert stages["total"]["attempts"] == 2
    assert payload["manifest"]["request_params"]["stages"]["warmup_calls"] == 1

    measured = _case(payload, "CACHE-IDENTICAL")
    assert measured["experiment"]["kind"] == "identical"
    assert measured["experiment"]["warmup_requested"] is True
    assert measured["warmup"]["executed"] is True
    assert measured["warmup"]["call_count"] == 1
    warmup_calls = [
        json.loads(line)
        for line in (Path(measured["artifact_dir"]) / "warmup" / "calls.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line
    ]
    assert [call["stage"] for call in warmup_calls] == ["warmup"]
    assert [call["stage"] for call in _calls(measured)] == ["measurement"]
    # Warmup must be isolated from the measured environment.
    assert measured["warmup"]["call_count"] == 1


def test_multi_turn_call_prefix_diagnostics(tmp_path: Path) -> None:
    _, payload = _run(tmp_path, profile="standard", case_ids=("CACHE-APPEND",))
    case = _case(payload, "CACHE-APPEND")

    calls = _calls(case)
    assert len(calls) == 3
    first, second = calls[0], calls[1]
    assert first["stage"] == "measurement"
    assert second["comparison_reference_call_id"] == first["model_call_id"]
    assert second["common_prefix_bytes"] and second["common_prefix_bytes"] > 0
    assert second["common_prefix_tokens_estimate"] == second["common_prefix_bytes"] // 4
    assert second["first_changed_message_index"] == 2
    assert second["first_changed_segment"] == "messages"
    assert second["context_segment_hashes"]["messages"] != first["context_segment_hashes"].get(
        "messages", ""
    )
    assert len(set(second["message_digests"])) == len(second["message_digests"])


def test_fixture_backed_read_tools_are_executed(tmp_path: Path) -> None:
    _, payload = _run(
        tmp_path,
        profile="business",
        case_ids=("MEDIA-01", "MEMORY-01", "COLLECTION-01"),
    )
    media = _case(payload, "MEDIA-01")
    assert media["status"] == "PASS"
    assert media["business_domain"] == "media"
    tools = [tool for call in _calls(media) for tool in call["tool_capability_ids"]]
    assert tools == ["media_search", "media_detail"]
    assertions = {item["name"]: item for item in media["assertions"]}
    assert assertions["context.expected_tools_visible"]["passed"] is True

    memory = _case(payload, "MEMORY-01")
    assert [tool for call in _calls(memory) for tool in call["tool_capability_ids"]] == [
        "memory_search"
    ]
    collection = _case(payload, "COLLECTION-01")
    assert [tool for call in _calls(collection) for tool in call["tool_capability_ids"]] == [
        "library_query"
    ]


def test_aggregates_separate_measurement_and_warmup(tmp_path: Path) -> None:
    _, payload = _run(
        tmp_path,
        profile="standard",
        case_ids=("CACHE-IDENTICAL", "MEDIA-01", "MEMORY-01"),
    )

    aggregates = payload["aggregates"]
    measured_calls = sum(len(_calls(case)) for case in payload["cases"])
    warmup_calls = sum(
        (case.get("warmup") or {}).get("call_count") or 0 for case in payload["cases"]
    )
    assert aggregates["case_count"] == len(payload["cases"]) == 3
    assert aggregates["attempts"] == aggregates["call_count"] == measured_calls
    assert payload["aggregates_by_stage"]["warmup"]["attempts"] == warmup_calls
    assert payload["aggregates_by_stage"]["total"]["attempts"] == measured_calls + warmup_calls
    assert aggregates["total_input_tokens"] is not None
    assert aggregates["total_cache_read_tokens"] is not None
    assert aggregates["total_uncached_input_tokens"] == (
        aggregates["total_input_tokens"] - aggregates["total_cache_read_tokens"]
    )
    assert (
        abs(
            aggregates["cache_hit_ratio"]
            - aggregates["total_cache_read_tokens"] / aggregates["total_input_tokens"]
        )
        < 1e-9
    )
    assert aggregates["cache_hit_ratio"] == aggregates["cache_read_ratio"]


def test_cache_plan_resolves_case_level_config() -> None:
    dataset = load_context_dataset(SUITE_PATH.parent / "dataset.json")
    cases = {case.case_id: case for case in dataset.cases}
    options = type("Options", (), {"warmup": 0, "request_interval_ms": 0})()

    identical = _cache_plan(cases["CACHE-IDENTICAL"], options)
    assert identical["kind"] == "identical"
    assert identical["warmup_turns"] == cases["CACHE-IDENTICAL"].user_turns
    assert identical["warmup_repeat"] == 1

    media = _cache_plan(cases["MEDIA-01"], options)
    assert media["kind"] == "none"
    assert media["warmup_turns"] == ()
    assert media["warmup_repeat"] == 0


def test_warmup_case_keeps_environment_but_single_turn() -> None:
    dataset = load_context_dataset(SUITE_PATH.parent / "dataset.json")
    case = next(case for case in dataset.cases if case.case_id == "MEDIA-01")
    warmup = _warmup_case_for(case, ("first",))
    assert warmup.user_turns == ("first",)
    assert warmup.flow == "single_turn"
    assert warmup.cache is None
    assert warmup.environment.read_tools == case.environment.read_tools
    assert case.cache is None


def test_request_interval_is_awaited_and_measured() -> None:
    measured = asyncio.run(_sleep_interval(30))
    assert measured >= 25
    assert asyncio.run(_sleep_interval(0)) == 0


def test_context_window_limit_is_passed_to_host() -> None:
    from benchmark.context_scenario import fixture_host_kwargs
    from benchmark.datasets import ContextCaseSpec

    dataset = load_context_dataset(SUITE_PATH.parent / "dataset.json")
    case = dataset.cases[0]
    assert case.context is not None
    case = replace(case, context=replace(case.context, context_window_limit=1200))
    kwargs = fixture_host_kwargs(case, dataset.fixtures)
    assert kwargs["context_window_limit"] == 1200
    assert kwargs["context_reserved_output_tokens"] == 64
    case = replace(case, context=ContextCaseSpec(context_window_limit=8192))
    kwargs = fixture_host_kwargs(case, dataset.fixtures)
    assert kwargs["context_reserved_output_tokens"] == 256


def test_call_record_stage_and_business_domain_round_trip(tmp_path: Path) -> None:
    _, payload = _run(tmp_path, profile="standard", case_ids=("MEDIA-01",))
    calls = _calls(_case(payload, "MEDIA-01"))
    assert {call["stage"] for call in calls} == {"measurement"}
    assert {call["business_domain"] for call in calls} == {"media"}

    from benchmark.reporting.call_records import CallRecord

    record = CallRecord.from_dict(calls[0])
    assert record.stage == "measurement"
    assert record.business_domain == "media"
    assert record.to_dict()["stage"] == "measurement"


def test_profile_budget_limits_cases(tmp_path: Path) -> None:
    report, payload = _run(tmp_path, profile="smoke")

    dataset = load_context_dataset(SUITE_PATH.parent / "dataset.json")
    expected = [case.case_id for case in dataset.profile_cases("smoke")]
    assert [case["case_id"] for case in payload["cases"]] == expected
    assert payload["manifest"]["budget"]["max_cases"] == 2
    assert str(report.overall_status) == "PASS"
    executed = [
        case["status"]
        for case in payload["cases"]
        if case["status"] in {ResultStatus.PASS.value, ResultStatus.FAIL.value}
    ]
    assert executed == [ResultStatus.PASS.value] * len(expected)


def test_report_exposes_provider_observed_and_estimated_dimensions(tmp_path: Path) -> None:
    _, payload = _run(tmp_path, profile="standard", case_ids=("CACHE-IDENTICAL", "MEDIA-01"))

    aggregates = payload["aggregates"]
    assert aggregates["estimated_input_tokens"] > 0
    assert aggregates["prefix_diagnostic_calls"] > 0
    assert aggregates["compaction_observed_calls"] >= 0
    # Scripted offline models report neither provider usage nor wall-clock timing.
    assert aggregates["provider_reported_calls"] == 0
    assert aggregates["provider_cache_hit_tokens"] is None
    assert aggregates["provider_cache_hit_ratio"] is None
    assert aggregates["latency_p50_ms"] is None
    assert aggregates["first_token_latency_p50_ms"] is None
    assert any("never 0" in note for note in payload["notes"])

    calls = [call for case in payload["cases"] for call in case["calls"]]
    assert all(call["usage"]["estimated_input_tokens"] > 0 for call in calls)


def test_profiles_payload_contains_scripted_estimates() -> None:
    from benchmark.context_cli import _profiles_payload

    dataset = load_context_dataset(SUITE_PATH.parent / "dataset.json")
    profiles = _profiles_payload(dataset)
    smoke = profiles["smoke"]
    assert smoke["estimate_source"] == "scripted_usage"
    assert smoke["estimated_model_calls"] == sum(
        len(case.model.turns) for case in dataset.profile_cases("smoke")
    )
    assert smoke["estimated_input_tokens"] is not None
    assert smoke["estimated_output_tokens"] is not None
    assert [case for case in smoke["case_ids"]] == [
        case.case_id for case in dataset.profile_cases("smoke")
    ]
