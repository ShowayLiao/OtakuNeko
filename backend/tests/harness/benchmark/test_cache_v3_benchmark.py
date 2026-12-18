"""CCO-P1 integration tests: fixed-trajectory capture, stability and baselines.

These tests execute the cache-v3 suite through the production context assembly +
agent path with the offline scripted model and the wire probe enabled.  They
prove the P1 acceptance properties: identical replays produce an identical call
set and trajectory fingerprint, an artificial prompt insertion is detected by
trajectory comparison, cache-v2 keeps its naive (uncaptured) path, and published
baselines gate trajectory drift.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

from benchmark.baselines import (
    compare_baseline,
    list_baselines,
    publish_baseline,
    render_comparison_markdown,
)
from benchmark.contracts import ExecutionMode
from benchmark.datasets import load_suite_manifest
from benchmark.reporting.call_records import read_call_records
from benchmark.runner import RunOptions, run_benchmark
from benchmark.trajectory import TrajectoryStore, compare_trajectories

REPO_ROOT = Path(__file__).resolve().parents[4]
CACHE_V3_SUITE = REPO_ROOT / "benchmarks" / "cache-v3" / "suite.json"
CACHE_V2_SUITE = REPO_ROOT / "benchmarks" / "cache-v2" / "suite.json"


def _run(
    artifacts_dir: Path,
    *,
    suite_path: Path = CACHE_V3_SUITE,
    profile: str = "full",
    case_ids: tuple[str, ...] = (),
    repeat: int = 1,
) -> tuple[Any, dict[str, Any]]:
    manifest = load_suite_manifest(suite_path)
    options = RunOptions(
        suites=(manifest.suite_id,),
        suite_root=suite_path.parent.parent,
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


def _trajectory(case_payload: dict[str, Any]) -> TrajectoryStore:
    path = Path(case_payload["artifact_dir"]) / "trajectory.jsonl"
    assert path.is_file(), path
    return TrajectoryStore.from_jsonl(path)


def _suite_dir(case_payload: dict[str, Any]) -> Path:
    return Path(case_payload["artifact_dir"]).parent


def test_cache_v3_records_fixed_trajectories(tmp_path: Path) -> None:
    report, payload = _run(tmp_path, profile="smoke")

    aggregate = payload["trajectory"]
    assert aggregate is not None
    assert aggregate["totals"]["cases"] == 2
    assert aggregate["totals"]["trajectories"] >= 2
    assert aggregate["totals"]["records"] > 0
    identical = next(item for item in aggregate["cases"] if item["case_id"] == "CACHE-IDENTICAL")
    assert len(identical["repeats"]) == 2
    assert identical["repeat_consistent"] is True

    case = _case(payload, "CACHE-IDENTICAL")
    summary = case["trajectory"]
    assert summary["schema_version"] == "trajectory/1.0"
    assert summary["records"] > 0
    assert summary["status"].get("captured") == summary["records"]

    store = _trajectory(case)
    assert len(store) == summary["records"]
    assert store.fingerprint() == summary["fingerprint"]
    assert all(record.status == "captured" for record in store.records)
    assert all("secret" not in json.dumps(record.to_dict()) for record in store.records)

    assertions = {item["name"]: item["passed"] for item in payload["suite_assertions"]}
    assert assertions["trajectory.captured"] is True
    assert assertions["trajectory.stability.CACHE-IDENTICAL"] is True
    assert report is not None


def test_identical_replays_share_call_set_and_fingerprint(tmp_path: Path) -> None:
    _, first = _run(tmp_path / "first", profile="full", case_ids=("CACHE-IDENTICAL",))
    _, second = _run(tmp_path / "second", profile="full", case_ids=("CACHE-IDENTICAL",))

    first_aggregate = first["trajectory"]["cases"]
    second_aggregate = second["trajectory"]["cases"]
    assert len(first_aggregate) == len(second_aggregate) == 1
    first_case = first_aggregate[0]
    second_case = second_aggregate[0]
    assert first_case["repeat_consistent"] is True
    assert first_case["repeats"] == second_case["repeats"]

    first_store = _trajectory(_case(first, "CACHE-IDENTICAL"))
    second_store = _trajectory(_case(second, "CACHE-IDENTICAL"))
    comparison = compare_trajectories(first_store, second_store)
    assert comparison.equal is True
    assert comparison.first_divergence is None
    assert first_store.fingerprint() == second_store.fingerprint()
    # model_call_id is a per-run volatile identifier; everything else in the
    # fixed trajectory must be byte-identical across runs.
    stable = lambda store: [  # noqa: E731 - compact test helper
        (
            record.attempt.key(),
            record.status,
            record.view.tools,
            record.view.messages,
            record.request_sha256,
        )
        for record in store.records
    ]
    assert stable(first_store) == stable(second_store)

    first_calls = read_call_records(
        Path(_case(first, "CACHE-IDENTICAL")["artifact_dir"]) / "calls.jsonl"
    )
    second_calls = read_call_records(
        Path(_case(second, "CACHE-IDENTICAL")["artifact_dir"]) / "calls.jsonl"
    )
    assert len(first_calls) == len(second_calls) > 0


def test_artificial_prompt_insertion_is_detected(tmp_path: Path) -> None:
    baseline_dir = tmp_path / "baseline"
    _, baseline_payload = _run(baseline_dir, profile="full", case_ids=("CACHE-APPEND",))
    baseline_store = _trajectory(_case(baseline_payload, "CACHE-APPEND"))

    insertion_root = tmp_path / "benchmarks"
    fixtures = insertion_root / "cache-v1" / "fixtures"
    fixtures.parent.mkdir(parents=True)
    shutil.copytree(REPO_ROOT / "benchmarks" / "cache-v1" / "fixtures", fixtures)
    dataset = json.loads(
        (REPO_ROOT / "benchmarks" / "cache-v3" / "dataset.json").read_text(encoding="utf-8")
    )
    for case in dataset["cases"]:
        if case["id"] == "CACHE-APPEND":
            case["turns"].insert(
                0,
                {
                    "turn_id": "ca-t0-inserted",
                    "role": "user",
                    "content": "人工插入的一次缓存基准轨迹变更。",
                },
            )
    suite_dir = insertion_root / "cache-v3-insertion"
    suite_dir.mkdir()
    (suite_dir / "dataset.json").write_text(
        json.dumps(dataset, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    suite = json.loads(CACHE_V3_SUITE.read_text(encoding="utf-8"))
    suite["suite_id"] = "cache-v3-insertion"
    suite["title"] = "cache-v3 insertion probe"
    (suite_dir / "suite.json").write_text(
        json.dumps(suite, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    _, modified_payload = _run(
        tmp_path / "modified",
        suite_path=suite_dir / "suite.json",
        profile="full",
        case_ids=("CACHE-APPEND",),
    )
    modified_store = _trajectory(_case(modified_payload, "CACHE-APPEND"))

    comparison = compare_trajectories(baseline_store, modified_store)
    assert comparison.equal is False
    assert comparison.fingerprint_equal is False
    divergence = comparison.first_divergence
    assert divergence is not None
    assert divergence.attempt.case == "CACHE-APPEND"
    # An inserted turn changes the call set; message-level drift is covered by
    # the same comparison machinery for aligned attempts.
    assert divergence.field in {"extra", "missing", "messages"}


def test_cache_v2_keeps_naive_path(tmp_path: Path) -> None:
    _, payload = _run(tmp_path, suite_path=CACHE_V2_SUITE, profile="smoke")

    assert payload.get("trajectory") is None
    case = _case(payload, "CACHE-IDENTICAL")
    assert not (Path(case["artifact_dir"]) / "trajectory.jsonl").exists()
    assert not any(item["name"].startswith("trajectory.") for item in payload["suite_assertions"])


def test_published_baseline_gates_trajectory_drift(tmp_path: Path) -> None:
    _, payload = _run(tmp_path / "run", profile="smoke")
    suite_dir = _suite_dir(_case(payload, "CACHE-IDENTICAL"))

    record = publish_baseline(
        suite_dir,
        baselines_root=tmp_path / "baselines",
        labels={"phase": "pre-optimization"},
    )
    assert record.path.is_dir()
    assert record.report
    result = compare_baseline(record, suite_dir)
    assert result.compatible is True
    assert result.verdict == "compatible"
    assert result.regressions == ()
    assert any(
        str(entry["path"]).endswith("trajectory.jsonl") for entry in record.manifest["result_files"]
    )
    assert [baseline.baseline_id for baseline in list_baselines(tmp_path / "baselines")] == [
        record.baseline_id
    ]

    tampered = tmp_path / "tampered"
    tampered.mkdir()
    tampered_report = json.loads(json.dumps(record.report))
    for case in tampered_report["cases"]:
        if case["case_id"] == "CACHE-IDENTICAL":
            case["trajectory"]["fingerprint"] = "0" * 64
    (tampered / "context-report.json").write_text(
        json.dumps(tampered_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    drifted = compare_baseline(record, tampered)
    assert drifted.verdict == "regression"
    assert any("fixed trajectory changed" in item for item in drifted.regressions)
    markdown = render_comparison_markdown(drifted)
    assert "fixed trajectory changed" in markdown
