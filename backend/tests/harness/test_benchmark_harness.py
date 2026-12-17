"""Offline contract tests for the multi-run concurrency benchmark harness.

These tests do not run measured scenarios; they pin the pure aggregation,
configuration and artifact-immutability behaviour of
``backend/benchmarks/concurrency`` so a later baseline run cannot silently
change meaning.
"""

from __future__ import annotations

from pathlib import Path

from benchmarks.concurrency import aggregate, config, report
from benchmarks.concurrency.instrument import Recorder, TxnRecord
from benchmarks.concurrency.scenarios import (
    CORRECTNESS_KEYS,
    counter_delta,
    counter_snapshot,
)


class _StubSystem:
    def __init__(self, recorder: Recorder) -> None:
        self.recorder = recorder


def test_scenario_catalog_covers_b01_to_b18() -> None:
    ids = list(config.scenario_ids())
    assert [f"B{index:02d}" for index in range(1, 19)] == ids
    b07 = config.SCENARIO_BY_ID["B07"]
    b08 = config.SCENARIO_BY_ID["B08"]
    assert [cell.concurrency for cell in b07.cells] == [1, 2, 4, 8, 16]
    assert {cell.value["history_runs"] for cell in b08.cells} >= {0, 10, 50, 100}
    assert {cell.value["connections"] for cell in b08.cells} == {1, 2, 4}


def test_honest_status_hints_for_unrunnable_scenarios() -> None:
    for scenario_id in ("B13", "B15", "B16"):
        spec = config.SCENARIO_BY_ID[scenario_id]
        assert spec.status_hint == "NOT RUN"
        assert spec.reason
    assert config.SCENARIO_BY_ID["B17"].status_hint == "UNSUPPORTED"
    assert config.SCENARIO_BY_ID["B14"].status_hint == "PARTIAL"


def test_percentile_uses_nearest_rank_and_reports_none_for_empty() -> None:
    assert aggregate.percentile([], 0.5) is None
    assert aggregate.percentile([10.0], 0.99) == 10.0
    values = [float(value) for value in range(1, 101)]
    assert aggregate.percentile(values, 0.50) == 50.0
    assert aggregate.percentile(values, 0.95) == 95.0
    assert aggregate.percentile(values, 0.99) == 99.0


def test_counter_delta_tracks_write_transactions_per_label() -> None:
    recorder = Recorder()
    stub = _StubSystem(recorder)
    start = counter_snapshot(stub)
    recorder.txns.extend(
        [
            TxnRecord(label="journal", duration_ms=1.0, statements=3, rows=2, writes=2),
            TxnRecord(label="journal", duration_ms=1.0, statements=3, rows=1, writes=2),
            TxnRecord(label="transcript", duration_ms=0.5, statements=1, rows=0, writes=1),
        ]
    )
    recorder.begin_immediate = 2
    recorder.txn_commits = 2
    recorder.writes = 6
    recorder.reads = 4
    recorder.statements = 10
    recorder.rows_fetched = 8
    delta = counter_delta(start, counter_snapshot(stub))
    assert delta["write_txns_by_label_delta"]["journal"] == 2
    assert delta["write_txns_by_label_delta"]["transcript"] == 1
    assert delta["txns_added"] == 3
    assert delta["begin_immediate_delta"] == 2
    assert delta["txn_commits_delta"] == 2
    assert delta["write_statements_by_label_delta"]["journal"] > 0


def _sample(**overrides):
    sample = {
        "wall_ms": 10.0,
        "per_run_ms": [1.0, 2.0, 3.0],
        "counts": {"runs": 2, "model_calls": 4, "tool_calls": 1},
        "db": {
            "counters": {
                "statements": 10,
                "reads": 4,
                "writes": 6,
                "rows_fetched": 8,
                "begin_immediate": 2,
                "txn_commits": 2,
                "txn_rollbacks": 0,
            },
            "txns": [
                {"label": "journal", "duration_ms": 1.0, "statements": 3, "rows": 2, "writes": 2},
                {
                    "label": "transcript",
                    "duration_ms": 0.5,
                    "statements": 1,
                    "rows": 0,
                    "writes": 1,
                },
            ],
            "methods": {},
            "file_sizes": {"journal": {"main": 4096}},
            "growth_bytes": {"journal": 4096},
        },
        "loop_lag_ms": [0.5, 1.0, 2.0, 120.0],
        "baseline": {},
        "end_state": {},
        "extra": {},
        "concurrency_proof": {"requested_concurrency": 2, "model_max_in_flight": 2},
    }
    sample.update(overrides)
    return sample


def test_aggregate_cell_reports_sample_counts_and_loop_lag_tail() -> None:
    cell = aggregate.aggregate_cell(
        [_sample(), _sample(wall_ms=20.0)],
        scenario_id="B02",
        cell={"variant": "c=2", "concurrency": 2, "value": {}},
        status="PASS",
        reason="",
    )
    assert cell["samples"] == 2
    assert cell["per_run_latency_ms"]["n"] == 6
    assert cell["wall_ms"]["p50"] == 10.0
    assert cell["loop_lag_ms"]["max"] == 120.0
    assert cell["loop_lag_ms"]["over_100ms"] == 2
    assert cell["throughput_per_s"]["runs"]["p50"] > 0
    assert cell["db"]["counters"]["begin_immediate"] == 4
    assert cell["db"]["begin_immediate_by_label"]["journal"] == 2
    assert cell["correctness"] == {}


def test_correctness_total_and_nonzero_reporting() -> None:
    assert (
        aggregate.correctness_total(
            [aggregate.aggregate_cell([], scenario_id="B02", cell={}, status="NOT RUN", reason="")]
        )
        == {}
    )
    broken = {key: 0 for key in CORRECTNESS_KEYS}
    broken["journal_lost_events"] = 1
    cell = aggregate.aggregate_cell(
        [_sample(extra={"correctness": broken})],
        scenario_id="B02",
        cell={"variant": "c=2", "concurrency": 2, "value": {}},
        status="FAIL",
        reason="lost events",
    )
    totals = aggregate.correctness_total([cell])
    assert totals["journal_lost_events"] == 1
    assert totals["cross_run_message_pollution"] == 0


def test_compare_documents_indexes_cells_by_scenario_and_label() -> None:
    cell_a = {
        "scenario_id": "B01",
        "cell": {"variant": "single", "concurrency": 1, "value": {}},
        "cell_label": "c=1",
        "wall_ms": {"p50": 10.0},
    }
    cell_b = {
        "scenario_id": "B01",
        "cell": {"variant": "single", "concurrency": 1, "value": {}},
        "cell_label": "c=1",
        "wall_ms": {"p50": 20.0},
    }
    doc_a = {"version_tag": "B0", "scenarios": [{"scenario_id": "B01", "cells": [cell_a]}]}
    doc_b = {"version_tag": "B1", "scenarios": [{"scenario_id": "B01", "cells": [cell_b]}]}
    comparison = report.compare_documents(doc_a, doc_b)
    assert comparison["a"] == "B0"
    assert comparison["b"] == "B1"
    metrics = {row["metric"]: row for row in comparison["rows"]}
    wall_rows = [row for row in metrics.values() if "wall p50" in row["metric"]]
    assert wall_rows and wall_rows[0]["delta"] == 10.0
    assert any("B01 c=1" in name for name in metrics)


def test_runner_refuses_to_overwrite_existing_artifact_directory(tmp_path: Path) -> None:
    from benchmarks.concurrency import runner

    version_dir = tmp_path / "B0"
    version_dir.mkdir()
    (version_dir / "manifest.json").write_text("{}", encoding="utf-8")
    before = (version_dir / "manifest.json").read_text(encoding="utf-8")
    args = runner._parse_args(
        [
            "--scenario",
            "B01",
            "--concurrency",
            "1",
            "--artifacts-root",
            str(tmp_path),
            "--version-tag",
            "B0",
        ]
    )
    assert runner.execute_benchmark(args, runner.PROFILE_QUICK) == 3
    assert (version_dir / "manifest.json").read_text(encoding="utf-8") == before


def test_workload_identity_is_pinned() -> None:
    assert config.WORKLOAD_VERSION == "multi-run-concurrency-v1"
    assert config.DEFAULT_SEED == 20_261_028
    assert config.SSE_POLL_INTERVAL_S == 0.25
    assert config.STEADY_STATE_POLLS == 8
    assert config.DEFAULT_BUDGET == {
        "max_model_calls": 4,
        "max_tool_calls": 4,
        "max_steps": 8,
        "max_input_tokens": 4096,
        "max_output_tokens": 1024,
    }
    assert config.PRODUCTION_LIMITS["tool_scheduler_max_active_tools"] == 4
    assert config.PRODUCTION_LIMITS["sse_steady_state_polls"] == 8
