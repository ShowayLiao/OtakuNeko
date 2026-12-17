"""Archive ergonomics for root-level context suites and the local run index."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from benchmark.context_cli import _load_context_suite, _write_run_index
from benchmark.datasets import DatasetError

_DATASET = {
    "schema_version": "2.1",
    "dataset_id": "cache-v1",
    "version": "0.1.0",
    "title": "Prompt Cache Benchmark (placeholder)",
    "description": "Placeholder cache suite used by the archive ergonomics tests.",
    "fixtures": {},
    "profiles": {"standard": ["CACHE-HIT"]},
    "cases": [
        {
            "id": "CACHE-HIT",
            "case_version": 1,
            "title": "Repeated fixed prefix",
            "tags": ["cache", "placeholder"],
            "environment": {"fixture": "empty"},
            "flow": "single_turn",
            "model": {
                "provider_id": "benchmark.scripted",
                "model_id": "scripted-v2",
                "behavior": "scripted",
                "turns": [
                    {
                        "decision": {
                            "kind": "final",
                            "final": {"disposition": "answered", "content": "cache placeholder"},
                        },
                        "usage": {
                            "input_tokens": 600,
                            "output_tokens": 20,
                            "cache_read_tokens": 512,
                        },
                    }
                ],
            },
            "turns": [
                {
                    "turn_id": "cache-hit-t1",
                    "role": "user",
                    "content": "fixed persistent prefix for the prompt cache placeholder",
                }
            ],
            "assertions": {
                "task_success": True,
                "run_status": "succeeded",
                "final_disposition": "answered",
                "final_answer_contains": ["cache placeholder"],
            },
            "context": {"repeat": 2},
        }
    ],
}

_SUITE = {
    "schema_version": "1.0",
    "suite_id": "cache-v1",
    "kind": "context",
    "title": "Prompt Cache Benchmark V1",
    "description": "Root-level placeholder suite kept next to its dataset.",
    "version": "0.1.0",
    "mode": "fake",
    "requires_live": False,
    "repeat": 1,
    "assembly": "host.control_api",
    "reachability": "INTEGRATION_VERIFIED",
    "dataset": "dataset.json",
    "tags": ["cache", "placeholder"],
    "budget": {"max_cases": 2},
}


def _write_suite(root: Path) -> Path:
    suite_dir = root / "benchmarks" / "cache-v1"
    suite_dir.mkdir(parents=True)
    (suite_dir / "dataset.json").write_text(
        json.dumps(_DATASET, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    suite_path = suite_dir / "suite.json"
    suite_path.write_text(json.dumps(_SUITE, ensure_ascii=False, indent=2), encoding="utf-8")
    return suite_path


def _write_run(
    runs: Path,
    run_id: str,
    *,
    case_count: int,
    passed: int,
    failed: int,
    cache_ratio: float | None,
) -> None:
    suite_dir = runs / run_id / "cache-v1"
    suite_dir.mkdir(parents=True)
    (runs / run_id / "report.md").write_text("# report", encoding="utf-8")
    payload = {
        "schema_version": "context-report/1.0",
        "suite_id": "cache-v1",
        "profile": "standard",
        "mode": "offline",
        "manifest": {"mode": "offline", "harness": {"profile": "standard"}},
        "aggregates": {
            "case_count": case_count,
            "passed_cases": passed,
            "failed_cases": failed,
            "error_cases": 0,
            "not_run_cases": 0,
            "total_input_tokens": 1200,
            "total_cache_read_tokens": 1024,
            "cache_read_ratio": cache_ratio,
        },
        "cases": [],
    }
    (suite_dir / "context-report.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def test_root_suite_resolves_dataset_next_to_itself(tmp_path: Path) -> None:
    suite_path = _write_suite(tmp_path)

    manifest = _load_context_suite(str(suite_path))

    assert manifest.context_dataset is not None
    assert manifest.context_dataset.path == suite_path.parent / "dataset.json"
    assert manifest.context_dataset.case_count == 1


def test_root_suite_without_local_dataset_still_fails(tmp_path: Path) -> None:
    suite_path = _write_suite(tmp_path)
    (suite_path.parent / "dataset.json").unlink()

    with pytest.raises(DatasetError):
        _load_context_suite(str(suite_path))


def test_run_index_lists_newest_first_and_summarizes(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    _write_run(
        runs,
        "20260101T000000Z-aaaaaaaa",
        case_count=2,
        passed=2,
        failed=0,
        cache_ratio=0.853333,
    )
    _write_run(
        runs,
        "20260102T000000Z-bbbbbbbb",
        case_count=2,
        passed=1,
        failed=1,
        cache_ratio=None,
    )

    index_path = _write_run_index(runs)
    text = index_path.read_text(encoding="utf-8")

    assert index_path == runs / "index.md"
    assert text.index("20260102T000000Z-bbbbbbbb") < text.index("20260101T000000Z-aaaaaaaa")
    assert "| PASS | 2/2 |" in text
    assert "| FAIL | 1/2 |" in text
    assert "| 85.3% |" in text
    assert "[report](20260101T000000Z-aaaaaaaa/report.md)" in text


def test_run_index_without_runs_writes_placeholder(tmp_path: Path) -> None:
    index_path = _write_run_index(tmp_path / "empty")

    text = index_path.read_text(encoding="utf-8")

    assert "_No archived runs yet._" in text
