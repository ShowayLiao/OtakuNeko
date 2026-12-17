"""Offline tests for the P5 experiment spec loader and override resolution."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from benchmark.contracts import ExecutionMode
from benchmark.experiments import (
    EXPERIMENTS_ROOT,
    ExperimentError,
    experiment_to_dict,
    load_experiment,
    load_experiment_by_id,
    resolve_variant,
)

_BUDGET_AB = EXPERIMENTS_ROOT / "budget-ab-v1.json"


def _write_experiment(directory: Path, payload: object, name: str = "experiment.json") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _valid_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": "1.0",
        "experiment_id": "test-experiment",
        "description": "test experiment",
        "suite_ids": ["scenarios-v2"],
        "mode": "fake",
        "repeat": 1,
        "seed": 0,
        "variants": [
            {"name": "baseline", "overrides": {}},
            {"name": "bounded", "overrides": {"budget_mode": "bounded"}},
        ],
    }
    payload.update(overrides)
    return payload


def test_committed_budget_ab_spec_resolves() -> None:
    spec = load_experiment(_BUDGET_AB)

    assert spec.experiment_id == "budget-ab-v1"
    assert spec.suite_ids == ("scenarios-v2",)
    assert spec.mode is ExecutionMode.FAKE
    assert spec.repeat == 1
    assert spec.seed == 0
    assert len(spec.variants) == 2
    assert [variant.name for variant in spec.variants] == ["unbounded", "bounded"]
    assert all(variant.unsupported == () for variant in spec.variants)
    assert spec.variants[0].overrides == {"budget_mode": "unbounded"}
    assert spec.variants[1].overrides == {"budget_mode": "bounded"}
    assert len(spec.sha256) == 64
    assert spec.path == _BUDGET_AB.resolve()


def test_load_experiment_by_id_finds_committed_spec() -> None:
    spec = load_experiment_by_id("budget-ab-v1")

    assert spec.experiment_id == "budget-ab-v1"


def test_load_experiment_by_id_rejects_unknown_id() -> None:
    with pytest.raises(ExperimentError, match="unknown experiment id"):
        load_experiment_by_id("no-such-experiment")


def test_unsupported_override_is_recorded_not_dropped(tmp_path: Path) -> None:
    payload = _valid_payload(
        variants=[
            {"name": "compacted", "overrides": {"compaction": "on", "budget_mode": "bounded"}},
            {"name": "baseline", "overrides": {}},
        ]
    )
    spec = load_experiment(_write_experiment(tmp_path, payload))

    compacted = spec.variants[0]
    assert compacted.overrides == {"budget_mode": "bounded"}
    assert [item.name for item in compacted.unsupported] == ["compaction"]
    assert "build_host" in compacted.unsupported[0].reason
    assert spec.variants[1].unsupported == ()


def test_unknown_override_is_recorded_with_unknown_reason() -> None:
    variant = resolve_variant("experimental", {"made_up_knob": True})

    assert variant.overrides == {}
    assert variant.unsupported[0].name == "made_up_knob"
    assert "unknown override" in variant.unsupported[0].reason


def test_supported_overrides_validate_value_domains() -> None:
    variant = resolve_variant(
        "variant",
        {
            "model_profile": "fake-write",
            "assembly": "host.http",
            "run_budget": {"max_model_calls": 8, "max_steps": 16},
        },
    )

    assert variant.unsupported == ()
    assert variant.overrides["model_profile"] == "fake-write"
    assert variant.overrides["assembly"] == "host.http"
    assert variant.overrides["run_budget"] == {"max_model_calls": 8, "max_steps": 16}


@pytest.mark.parametrize("overrides", [{"model_profile": "gpt-live"}, {"budget_mode": "tight"}])
def test_invalid_supported_override_value_raises(overrides: dict[str, object]) -> None:
    with pytest.raises(ExperimentError, match="must be one of"):
        resolve_variant("variant", overrides)


def test_run_budget_requires_non_negative_integers() -> None:
    with pytest.raises(ExperimentError, match="non-negative integer"):
        resolve_variant("variant", {"run_budget": {"max_model_calls": -1}})


def test_duplicate_variant_names_raise(tmp_path: Path) -> None:
    payload = _valid_payload(
        variants=[
            {"name": "same", "overrides": {}},
            {"name": "same", "overrides": {}},
        ]
    )

    with pytest.raises(ExperimentError, match="duplicate variant name"):
        load_experiment(_write_experiment(tmp_path, payload))


def test_unknown_top_level_key_raises(tmp_path: Path) -> None:
    payload = _valid_payload(extra_key="surprise")

    with pytest.raises(ExperimentError, match="unknown field"):
        load_experiment(_write_experiment(tmp_path, payload))


def test_experiment_requires_at_least_two_variants(tmp_path: Path) -> None:
    payload = _valid_payload(variants=[{"name": "only", "overrides": {}}])

    with pytest.raises(ExperimentError, match="at least two variants"):
        load_experiment(_write_experiment(tmp_path, payload))


def test_experiment_to_dict_is_json_safe() -> None:
    spec = load_experiment(_BUDGET_AB)
    payload = experiment_to_dict(spec)

    encoded = json.dumps(dict(payload))
    assert "budget-ab-v1" in encoded
    assert payload["sha256"] == spec.sha256
    assert payload["variants"][1]["overrides"] == {"budget_mode": "bounded"}
    assert payload["variants"][1]["unsupported"] == []
