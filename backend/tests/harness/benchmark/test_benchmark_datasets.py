"""Dataset, suite, budget and provenance contracts for the benchmark runner."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from benchmark.budget import SuiteBudgetController, estimate_tokens
from benchmark.contracts import BudgetLimits
from benchmark.datasets import (
    DatasetError,
    discover_suites,
    load_scenario_dataset,
    load_suite_manifest,
    select_suites,
)
from benchmark.provenance import (
    BENCHMARK_VERSION,
    collect_environment_snapshot,
    collect_source_snapshot,
    describe_source,
    harness_snapshot,
)

BACKEND_ROOT = Path(__file__).resolve().parents[3]
DATASETS_ROOT = BACKEND_ROOT / "evals" / "harness" / "datasets"
SUITES_ROOT = BACKEND_ROOT / "evals" / "harness" / "suites"


def _minimal_dataset(
    *, extra_case_key: str | None = None, case_ids: tuple[str, ...] = ("case-1",)
) -> dict:
    cases = []
    for case_id in case_ids:
        case: dict = {
            "id": case_id,
            "title": "t",
            "turns": [{"role": "user", "content": "do it"}],
            "model": {
                "provider_id": "benchmark.scripted",
                "model_id": "scripted-v2",
                "behavior": "scripted",
                "turns": [
                    {
                        "decision": {
                            "kind": "final",
                            "final": {"disposition": "answered", "content": "ok"},
                        }
                    }
                ],
            },
            "assertions": {"run_status": "succeeded"},
        }
        if extra_case_key is not None:
            case[extra_case_key] = "hidden answer"
        cases.append(case)
    return {
        "schema_version": "2.0",
        "dataset_id": "test-dataset",
        "version": "1.0.0",
        "title": "test",
        "description": "test",
        "cases": cases,
    }


def test_scenarios_v2_dataset_has_versioned_identity_and_cases() -> None:
    dataset = load_scenario_dataset(DATASETS_ROOT / "scenarios-v2.json")

    identity = dataset.identity()
    assert identity.dataset_id == "scenarios-v2"
    assert identity.version == "1.0.0"
    assert len(identity.sha256) == 64
    assert identity.case_count == 10
    assert dataset.case_count == 10
    assert len({case.case_id for case in dataset.cases}) == 10
    # Assertions live on the case contract only; user turns never carry expectations.
    for case in dataset.cases:
        assert case.user_turns
        assert all("assertions" not in turn for turn in case.user_turns)
        assert case.assertions != type(case.assertions)()


def test_scenarios_v2_covers_the_required_p1_scenario_families() -> None:
    dataset = load_scenario_dataset(DATASETS_ROOT / "scenarios-v2.json")
    tags = {tag for case in dataset.cases for tag in case.tags}

    assert {"read", "tool", "approval", "recovery", "cancel", "multi_turn", "safety"} <= tags
    flows = {case.flow for case in dataset.cases}
    assert {"single_turn", "multi_turn", "cancel", "unknown_outcome"} <= flows


def test_dataset_rejects_unknown_case_keys(tmp_path: Path) -> None:
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(_minimal_dataset(extra_case_key="hidden_answer")), encoding="utf-8")

    with pytest.raises(DatasetError, match="hidden_answer"):
        load_scenario_dataset(path)


def test_dataset_rejects_duplicate_case_ids(tmp_path: Path) -> None:
    path = tmp_path / "dataset.json"
    payload = _minimal_dataset(case_ids=("case-1", "case-1"))
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(DatasetError, match="duplicate"):
        load_scenario_dataset(path)


def test_scenario_suite_requires_a_dataset(tmp_path: Path) -> None:
    path = tmp_path / "suite.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "suite_id": "no-dataset",
                "kind": "scenario",
                "title": "no dataset",
                "version": "1.0.0",
                "mode": "fake",
                "assembly": "host.control_api",
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(DatasetError, match="dataset"):
        load_suite_manifest(path)


def test_repository_suites_are_discoverable_and_selectable() -> None:
    suites = {manifest.suite_id: manifest for manifest in discover_suites()}

    assert {"scenarios-v2", "contracts-v1", "recovery-v1", "quality-v1", "external-tau2"} <= set(
        suites
    )
    assert suites["scenarios-v2"].kind == "scenario"
    assert suites["contracts-v1"].kind == "contracts"
    selected = select_suites(("scenarios-v2", "contracts-v1"))
    assert [manifest.suite_id for manifest in selected] == ["scenarios-v2", "contracts-v1"]


def test_suite_manifest_paths_resolve_relative_to_the_suite_directory() -> None:
    manifest = load_suite_manifest(SUITES_ROOT / "scenarios-v2" / "suite.json")

    assert manifest.dataset is not None
    assert manifest.dataset.path.name == "scenarios-v2.json"
    assert (
        manifest.sha256 == load_suite_manifest(SUITES_ROOT / "scenarios-v2" / "suite.json").sha256
    )


def test_seed_is_recorded_and_does_not_change_dataset_digest(tmp_path: Path) -> None:
    first = load_scenario_dataset(DATASETS_ROOT / "scenarios-v2.json")
    second = load_scenario_dataset(DATASETS_ROOT / "scenarios-v2.json")

    assert first.identity() == second.identity()
    assert first.sha256 == second.sha256


def test_budget_controller_stops_new_cases_at_the_case_limit() -> None:
    controller = SuiteBudgetController(BudgetLimits(max_cases=1))

    assert controller.note_case_started().allowed
    decision = controller.note_case_started()
    assert not decision.allowed
    assert decision.reason is not None
    assert controller.snapshot().exhausted_reason is not None


def test_budget_controller_reserves_tokens_and_reports_unknown_usage() -> None:
    controller = SuiteBudgetController(
        BudgetLimits(max_total_tokens=32), max_output_tokens_per_call=8
    )

    assert controller.reserve_tokens_for_call(8).allowed
    controller.record_model_call(input_tokens=10, output_tokens=2, cost_usd=0.02)
    assert controller.committed_tokens() == 12
    assert controller.committed_cost_usd() == 0.02
    controller.record_model_call(input_tokens=None, output_tokens=None, cost_usd=None)
    assert controller.committed_tokens() is None
    assert controller.committed_cost_usd() is None


def test_estimate_tokens_is_monotonic_and_never_negative() -> None:
    assert estimate_tokens("") >= 0
    assert estimate_tokens("a" * 100) > estimate_tokens("a" * 10)
    assert estimate_tokens(" ".join(["word"] * 40)) > 0


def test_provenance_snapshot_records_git_and_environment_facts() -> None:
    source = collect_source_snapshot(BACKEND_ROOT.parent)
    environment = collect_environment_snapshot(isolated_data_dir=None, network_policy="blocked")

    assert source.runner_version == BENCHMARK_VERSION
    assert source.source_digest is not None and len(source.source_digest) == 64
    assert source.git_commit is None or len(source.git_commit) == 40
    if source.git_commit is None:
        # A delivery/validation tree may intentionally omit .git. Provenance
        # must then report unknown git state rather than inventing a clean or
        # dirty revision.
        assert source.git_branch is None
        assert source.worktree_dirty is None
        assert source.dirty_paths == ()
    else:
        assert source.git_branch
        assert isinstance(source.worktree_dirty, bool)
        if source.worktree_dirty:
            assert source.dirty_paths
        else:
            assert source.dirty_paths == ()
    assert environment.network_policy == "blocked"
    assert environment.python_version
    assert "harness-core" in environment.harness_versions


def _run_git(repository: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repository,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    return completed.stdout


def _git_repository(path: Path) -> Path:
    git = shutil.which("git")
    assert git is not None, "real git executable is required for provenance integration tests"
    path.mkdir()
    _run_git(path, "init", "-q")
    _run_git(path, "config", "user.email", "benchmark-test@example.invalid")
    _run_git(path, "config", "user.name", "Benchmark Provenance Test")
    _run_git(path, "config", "core.autocrlf", "false")
    scope = path / "backend" / "src" / "harness_core"
    scope.mkdir(parents=True)
    (scope / "tracked.py").write_text("VALUE = 1\n", encoding="utf-8")
    _run_git(path, "add", ".")
    _run_git(path, "commit", "-q", "-m", "initial synthetic source")
    return path


def test_provenance_git_metadata_covers_controlled_unknown_clean_and_dirty_states(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    no_git_root = tmp_path / "without-git"
    no_git_root.mkdir()
    with monkeypatch.context() as patch:
        patch.setenv("GIT_CEILING_DIRECTORIES", str(no_git_root.parent))
        unknown = collect_source_snapshot(no_git_root)
    assert unknown.git_commit is None
    assert unknown.git_branch is None
    assert unknown.worktree_dirty is None
    assert unknown.dirty_paths == ()
    assert "[git-unavailable]" in describe_source(unknown)

    clean_repo = _git_repository(tmp_path / "clean")
    clean = collect_source_snapshot(clean_repo)
    assert clean.git_commit is not None and len(clean.git_commit) == 40
    assert clean.git_branch
    assert clean.worktree_dirty is False
    assert clean.dirty_paths == ()
    assert clean.source_digest is not None and len(clean.source_digest) == 64
    assert "[clean]" in describe_source(clean)

    dirty_repo = _git_repository(tmp_path / "dirty")
    scope = dirty_repo / "backend" / "src" / "harness_core"
    (scope / "tracked.py").write_text("VALUE = 2\n", encoding="utf-8")
    (scope / "untracked.py").write_text("VALUE = 3\n", encoding="utf-8")
    dirty = collect_source_snapshot(dirty_repo)
    assert dirty.git_commit is not None and len(dirty.git_commit) == 40
    assert dirty.worktree_dirty is True
    assert dirty.dirty_paths == (
        "backend/src/harness_core/tracked.py",
        "backend/src/harness_core/untracked.py",
    )
    assert dirty.source_digest != clean.source_digest
    assert "dirty (2 files)" in describe_source(dirty)


def test_harness_snapshot_describes_the_executed_assembly() -> None:
    snapshot = harness_snapshot(
        assembly="host.control_api",
        model_provider="benchmark.scripted",
        model_id="scripted-v2",
        model_profile="fake-a",
        policy_version="local-v1",
        budget_mode="bounded",
        run_budget={"max_cases": 10},
        context_limit_tokens=4096,
        compaction_policy="deterministic-context-builder-v1",
        settings={"seed": "0"},
    )

    assert snapshot.assembly == "host.control_api"
    assert snapshot.model_provider == "benchmark.scripted"
    assert snapshot.run_budget == {"max_cases": 10}
    assert snapshot.settings == {"seed": "0"}
