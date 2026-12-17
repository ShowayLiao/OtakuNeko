"""Offline tests for the P4 external benchmark adapter (τ²-bench).

The official τ² environment/scorer is not installed in this workspace, so every
test asserts honest "not run / not verified" output from local synthetic data.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from benchmark.adapters.external import (
    OFFICIAL_UNAVAILABLE_REASON,
    SKIPPED_REASON,
    ExternalAdapterError,
    Tau2BenchAdapter,
    adapter_for,
)
from benchmark.contracts import (
    ErrorCategory,
    ExecutionMode,
    Reachability,
    ResultStatus,
)
from benchmark.datasets import BACKEND_ROOT, load_suite_manifest

_FIXTURE_DIR = BACKEND_ROOT / "evals" / "harness" / "external" / "tau2"
_EXTERNAL_SUITE = BACKEND_ROOT / "evals" / "harness" / "suites" / "external" / "tau2" / "suite.json"
_TASKS_FILE = "sample-tasks.json"


def _adapter(**overrides: object) -> Tau2BenchAdapter:
    config: dict[str, object] = {"data_dir": str(_FIXTURE_DIR), "tasks_file": _TASKS_FILE}
    config.update(overrides)
    return Tau2BenchAdapter(config)


def _write_tasks(directory: Path, payload: object) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    tasks_path = directory / "tasks.json"
    tasks_path.write_text(json.dumps(payload), encoding="utf-8")
    return tasks_path


def test_loads_synthetic_sample_tasks() -> None:
    loaded = _adapter().load()

    assert [task.task_id for task in loaded.tasks] == [
        "synthetic-airline-001",
        "synthetic-retail-001",
        "synthetic-telecom-001",
    ]
    assert loaded.tasks[0].domain == "airline"
    assert all(len(task.sha256) == 64 for task in loaded.tasks)
    assert loaded.official_available is False
    assert loaded.unavailable_reason == OFFICIAL_UNAVAILABLE_REASON
    assert loaded.source_path is not None and loaded.source_path.endswith(_TASKS_FILE)
    assert len(loaded.dataset_sha256) == 64


def test_digests_are_stable_across_loads() -> None:
    first = _adapter().load()
    second = _adapter().load()

    assert first.dataset_sha256 == second.dataset_sha256
    assert [task.sha256 for task in first.tasks] == [task.sha256 for task in second.tasks]


def test_network_downloads_are_refused() -> None:
    with pytest.raises(ExternalAdapterError, match="network download refused"):
        _adapter(allow_network_downloads=True)


def test_unknown_config_key_is_rejected() -> None:
    with pytest.raises(ExternalAdapterError, match="unsupported field"):
        _adapter(unexpected="value")


def test_relative_data_dir_resolves_from_backend_root() -> None:
    adapter = Tau2BenchAdapter(
        {"data_dir": "evals/harness/external/tau2", "tasks_file": _TASKS_FILE}
    )

    assert adapter.data_dir == _FIXTURE_DIR.resolve()


def test_missing_data_dir_returns_empty_result_not_error(tmp_path: Path) -> None:
    adapter = Tau2BenchAdapter({"data_dir": str(tmp_path / "absent"), "tasks_file": _TASKS_FILE})

    loaded = adapter.load()

    assert loaded.tasks == ()
    assert loaded.source_path is None
    assert loaded.official_available is False
    assert loaded.unavailable_reason == OFFICIAL_UNAVAILABLE_REASON


def test_malformed_json_raises(tmp_path: Path) -> None:
    (tmp_path / "tasks.json").write_text("not json", encoding="utf-8")
    adapter = Tau2BenchAdapter({"data_dir": str(tmp_path), "tasks_file": "tasks.json"})

    with pytest.raises(ExternalAdapterError, match="not valid JSON"):
        adapter.load()


def test_malformed_task_shape_raises(tmp_path: Path) -> None:
    _write_tasks(tmp_path, {"tasks": [{"domain": "airline"}]})
    adapter = Tau2BenchAdapter({"data_dir": str(tmp_path), "tasks_file": "tasks.json"})

    with pytest.raises(ExternalAdapterError, match="id or task_id"):
        adapter.load()


def test_duplicate_task_ids_raise(tmp_path: Path) -> None:
    _write_tasks(
        tmp_path,
        {"tasks": [{"id": "duplicate"}, {"id": "duplicate"}]},
    )
    adapter = Tau2BenchAdapter({"data_dir": str(tmp_path), "tasks_file": "tasks.json"})

    with pytest.raises(ExternalAdapterError, match="duplicate task id"):
        adapter.load()


def test_missing_official_runner_is_reported_not_executed() -> None:
    loaded = _adapter(official_runner_command="tau2-runner-command-that-does-not-exist").load()

    assert loaded.official_available is False
    assert loaded.unavailable_reason is not None
    assert "not found on disk" in loaded.unavailable_reason


def test_run_suite_emits_honest_not_run_cases() -> None:
    manifest = load_suite_manifest(_EXTERNAL_SUITE)
    adapter = adapter_for(manifest)
    assert adapter.adapter_id == "tau2"

    result = adapter.run_suite(manifest, execution_mode=ExecutionMode.LIVE)

    assert result.suite_id == "external-tau2"
    assert result.suite_kind is manifest.kind
    assert result.dataset is None
    assert result.reachability is Reachability.NOT_VERIFIED
    assert result.skipped_reason == SKIPPED_REASON
    assert len(result.cases) == 3
    assert result.aggregate.case_count == 3
    assert result.aggregate.not_run_cases == 3
    for case in result.cases:
        assert case.status is ResultStatus.NOT_RUN
        assert case.execution_mode is ExecutionMode.LIVE
        assert case.entry == "external.tau2"
        assert case.assembly == "external.adapter"
        assert case.task_success is None
        assert case.reachability is Reachability.NOT_VERIFIED
        assert case.repeat_index == 0
        assert case.sample_index == 0
        assert case.metrics.cost_source == "unavailable"
        assert case.notes == case.case_id
        assert case.errors[0].category is ErrorCategory.ADAPTER
        assert case.errors[0].code == "official_runner_unavailable"
        assert case.errors[0].message == OFFICIAL_UNAVAILABLE_REASON


def test_run_suite_with_empty_tasks_reports_load_reason(tmp_path: Path) -> None:
    _write_tasks(tmp_path, {"tasks": []})
    manifest = load_suite_manifest(_EXTERNAL_SUITE)
    adapter = Tau2BenchAdapter({"data_dir": str(tmp_path), "tasks_file": "tasks.json"})

    result = adapter.run_suite(manifest, execution_mode=ExecutionMode.LIVE)

    assert result.cases == ()
    assert result.aggregate.case_count == 0
    assert result.skipped_reason == OFFICIAL_UNAVAILABLE_REASON


def test_adapter_for_rejects_unknown_adapter() -> None:
    manifest = SimpleNamespace(external=SimpleNamespace(adapter="unknown", config={}))

    with pytest.raises(ExternalAdapterError, match="unknown external adapter"):
        adapter_for(manifest)  # type: ignore[arg-type]


def test_suite_config_resolves_to_bundled_sample() -> None:
    manifest = load_suite_manifest(_EXTERNAL_SUITE)
    assert manifest.external is not None
    adapter = Tau2BenchAdapter(manifest.external.config)

    assert adapter.tasks_path == _FIXTURE_DIR / _TASKS_FILE
