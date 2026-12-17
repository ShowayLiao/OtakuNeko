"""Explicit local replay mapping tests using synthetic temp paths only."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchmark.context_cli import main_context
from benchmark.context_runner import ContextBenchmarkError, _resolve_replay_source_dir
from benchmark.contracts import BudgetLimits, ExecutionMode
from benchmark.replay_map import (
    LOCAL_REPLAY_MAP_SCHEMA_VERSION,
    LocalReplayMapError,
    load_local_replay_map,
)
from benchmark.runner import RunOptions, run_benchmark

BACKEND_ROOT = Path(__file__).resolve().parents[3]
BENCHMARKS_ROOT = BACKEND_ROOT.parent / "benchmarks"
SUITE_PATH = BENCHMARKS_ROOT / "cache-v1" / "suite.json"


def _capture(root: Path, case_dir: str, content: bytes) -> Path:
    path = root / case_dir / "replay.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _entry(
    baseline_id: str,
    suite_id: str,
    case_id: str,
    suffix: str,
    capture: Path,
) -> dict[str, Any]:
    raw = capture.read_bytes()
    return {
        "baseline_id": baseline_id,
        "suite_id": suite_id,
        "case_id": case_id,
        "repeat_suffix": suffix,
        "capture_file": str(capture),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
    }


def _write_map(path: Path, roots: list[Path], entries: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": LOCAL_REPLAY_MAP_SCHEMA_VERSION,
        "allowed_roots": [str(root) for root in roots],
        "entries": entries,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _options(map_path: Path, baseline: str | None) -> SimpleNamespace:
    return SimpleNamespace(replay_source=map_path, replay_baseline=baseline)


def test_local_replay_map_resolves_same_suite_case_by_baseline(
    tmp_path: Path,
) -> None:
    captures = tmp_path / "captures"
    first = _capture(captures / "baseline-a", "CASE-1", b"a\n")
    second = _capture(captures / "baseline-b", "CASE-1", b"b\n")
    repeat = _capture(captures / "repeat", "CASE-1-r1", b"r1\n")
    map_path = _write_map(
        tmp_path / "outside" / "map.json",
        [captures],
        [
            _entry("baseline-a", "suite-z", "CASE-1", "", first),
            _entry("baseline-b", "suite-z", "CASE-1", "", second),
            _entry("baseline-a", "suite-z", "CASE-1", "-r1", repeat),
        ],
    )

    case = SimpleNamespace(case_id="CASE-1")
    assert (
        _resolve_replay_source_dir(_options(map_path, "baseline-a"), "suite-z", case, "")
        == first.parent.resolve()
    )
    assert (
        _resolve_replay_source_dir(_options(map_path, "baseline-b"), "suite-z", case, "")
        == second.parent.resolve()
    )
    assert (
        _resolve_replay_source_dir(_options(map_path, "baseline-a"), "suite-z", case, "-r1")
        == repeat.parent.resolve()
    )


def test_local_replay_map_explicit_unconfigured_and_missing_errors(
    tmp_path: Path,
) -> None:
    captures = tmp_path / "captures"
    capture = _capture(captures, "CASE-1", b"a\n")
    map_path = _write_map(
        tmp_path / "outside" / "map.json",
        [captures],
        [_entry("baseline-a", "suite-z", "CASE-1", "", capture)],
    )
    case = SimpleNamespace(case_id="CASE-1")

    with pytest.raises(ContextBenchmarkError, match="replay source is not configured"):
        _resolve_replay_source_dir(
            SimpleNamespace(replay_source=None, replay_baseline=None), "suite-z", case, ""
        )
    with pytest.raises(ContextBenchmarkError, match="explicit baseline id"):
        _resolve_replay_source_dir(_options(map_path, None), "suite-z", case, "")
    with pytest.raises(
        ContextBenchmarkError, match="local replay map file is missing or unreadable"
    ):
        _resolve_replay_source_dir(
            _options(tmp_path / "missing-map.json", "baseline-a"), "suite-z", case, ""
        )
    with pytest.raises(ContextBenchmarkError, match="no local replay mapping"):
        _resolve_replay_source_dir(_options(map_path, "baseline-b"), "suite-z", case, "")
    with pytest.raises(ContextBenchmarkError, match="does not match current suite"):
        _resolve_replay_source_dir(_options(map_path, "baseline-a"), "other-suite", case, "")

    capture.unlink()
    with pytest.raises(
        ContextBenchmarkError, match="mapped replay capture is missing or unreadable"
    ):
        _resolve_replay_source_dir(_options(map_path, "baseline-a"), "suite-z", case, "")


def test_local_replay_map_rejects_mismatch_out_of_bounds_and_invalid_entries(
    tmp_path: Path,
) -> None:
    captures = tmp_path / "captures"
    wrong_dir = _capture(captures, "WRONG-DIR", b"a\n")
    wrong_dir_map = _write_map(
        tmp_path / "outside" / "wrong-dir.json",
        [captures],
        [_entry("baseline-a", "suite-z", "CASE-1", "", wrong_dir)],
    )
    with pytest.raises(ContextBenchmarkError, match="does not match expected case directory"):
        _resolve_replay_source_dir(
            _options(wrong_dir_map, "baseline-a"), "suite-z", SimpleNamespace(case_id="CASE-1"), ""
        )

    tampered = _capture(captures / "TAMPER", "CASE-1", b"a\n")
    tampered_map = _write_map(
        tmp_path / "outside" / "tampered.json",
        [captures],
        [_entry("baseline-a", "suite-z", "CASE-1", "", tampered)],
    )
    tampered.write_bytes(b"changed\n")
    with pytest.raises(ContextBenchmarkError, match="bytes or sha256 do not match"):
        _resolve_replay_source_dir(
            _options(tampered_map, "baseline-a"), "suite-z", SimpleNamespace(case_id="CASE-1"), ""
        )

    outside_root = tmp_path / "other-root"
    outside_capture = _capture(outside_root, "CASE-1", b"a\n")
    oob_map = _write_map(
        tmp_path / "outside" / "oob.json",
        [captures],
        [_entry("baseline-a", "suite-z", "CASE-1", "", outside_capture)],
    )
    with pytest.raises(LocalReplayMapError, match="out of bounds"):
        load_local_replay_map(oob_map)
    with pytest.raises(ContextBenchmarkError, match="out of bounds"):
        _resolve_replay_source_dir(
            _options(oob_map, "baseline-a"), "suite-z", SimpleNamespace(case_id="CASE-1"), ""
        )

    duplicate_map = _write_map(
        tmp_path / "outside" / "duplicate.json",
        [captures],
        [
            _entry("baseline-a", "suite-z", "CASE-1", "", tampered),
            _entry("baseline-a", "suite-z", "CASE-1", "", tampered),
        ],
    )
    with pytest.raises(LocalReplayMapError, match="duplicate local replay map entry"):
        load_local_replay_map(duplicate_map)

    bad_schema = tmp_path / "outside" / "bad-schema.json"
    bad_schema.write_text(json.dumps({"schema_version": "other/1"}), encoding="utf-8")
    with pytest.raises(LocalReplayMapError, match="unsupported local replay map schema_version"):
        load_local_replay_map(bad_schema)


def test_context_cli_requires_explicit_local_map_and_baseline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = main_context(
        [
            "run",
            "--suite",
            str(SUITE_PATH),
            "--mode",
            "replay",
            "--replay-baseline",
            "<baseline-id>",
        ]
    )
    assert exit_code == 2
    assert "replay-baseline requires explicit local --replay-source" in capsys.readouterr().out

    captures = tmp_path / "captures"
    capture = _capture(captures, "CASE-1", b"a\n")
    map_path = _write_map(
        tmp_path / "outside" / "map.json",
        [captures],
        [_entry("baseline-a", "suite-z", "CASE-1", "", capture)],
    )
    exit_code = main_context(
        [
            "run",
            "--suite",
            str(SUITE_PATH),
            "--mode",
            "replay",
            "--replay-source",
            str(map_path),
        ]
    )
    assert exit_code == 2
    assert "local replay map requires explicit --replay-baseline" in capsys.readouterr().out

    exit_code = main_context(
        [
            "run",
            "--suite",
            str(SUITE_PATH),
            "--mode",
            "replay",
            "--replay-source",
            str(tmp_path / "outside" / "missing.json"),
            "--replay-baseline",
            "<baseline-id>",
        ]
    )
    assert exit_code == 2
    assert "local replay map file is missing or unreadable" in capsys.readouterr().out


def test_local_replay_map_missing_entry_marks_cases_not_run(tmp_path: Path) -> None:
    captures = tmp_path / "captures"
    capture = _capture(captures, "CASE-1", b"a\n")
    map_path = _write_map(
        tmp_path / "outside" / "map.json",
        [captures],
        [_entry("mapped-baseline", "suite-z", "CASE-1", "", capture)],
    )
    options = RunOptions(
        suites=("cache-v1",),
        mode=ExecutionMode.FAKE,
        replay=True,
        replay_source=map_path,
        replay_baseline="missing-baseline",
        artifacts_dir=tmp_path / "artifacts",
        suite_root=BENCHMARKS_ROOT,
        budget=BudgetLimits(max_cases=1),
        case_ids=("CACHE-HIT",),
    )
    report = asyncio.run(run_benchmark(options))
    cases = report.suites[0].cases
    assert {case.status.value for case in cases} == {"NOT_RUN"}
    failure_types = {item for case in cases for item in case.failure_types}
    assert "skipped" in failure_types
    status = getattr(report.overall_status, "value", report.overall_status)
    assert str(status) != "PASS"
