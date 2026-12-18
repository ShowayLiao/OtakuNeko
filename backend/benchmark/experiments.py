"""P5 experiment specs: compare two Harness configurations on the same dataset.

An experiment is a versioned JSON document that names suites and a set of
variants.  A variant is a set of overrides that are *actually accepted* by
``harness_host.composition.build_host`` / ``HostConfig``.  Overrides that the
supported Host entry point cannot express are reported per variant as
``UnsupportedOverride`` instead of being silently dropped.

Nothing in this module executes a run; it only validates and resolves specs.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchmark.contracts import ExecutionMode
from benchmark.datasets import BACKEND_ROOT, canonical_digest

EXPERIMENT_SCHEMA_VERSION = "1.0"
EXPERIMENTS_ROOT = BACKEND_ROOT / "evals" / "harness" / "experiments"

MODEL_PROFILES = ("fake-a", "fake-b", "fake-write")
BUDGET_MODES = ("bounded", "unbounded")
ASSEMBLIES = ("host.control_api", "host.http")
RUN_BUDGET_KEYS = ("max_model_calls", "max_tool_calls", "max_steps")

#: Overrides the benchmark can translate into HostComposition parameters.
SUPPORTED_OVERRIDES = ("model_profile", "budget_mode", "assembly", "run_budget")

#: Overrides callers commonly ask for but the supported Host entry cannot express.
UNSUPPORTED_OVERRIDES: Mapping[str, str] = {
    "compaction": (
        "not exposed by the supported HostComposition/build_host entry; "
        "ContextBuilder/compaction policy is fixed in composition.py"
    ),
    "memory_retrieval": (
        "not exposed by build_host; memory retrieval wiring is fixed in composition.py"
    ),
    "subagent": "not exposed by build_host; a Run executes one model/tool loop",
    "context_builder": (
        "not exposed by build_host; ContextBuilder is constructed inside composition.py"
    ),
    "provider": "not a build_host parameter; the model gateway is supplied programmatically",
    "model_id": "not a build_host parameter; the model is selected by the supplied gateway",
    "temperature": "not a build_host parameter; sampling is fixed by the model gateway",
    "max_context_tokens": (
        "not a build_host parameter; the context window comes from the provider "
        "capability in composition.py"
    ),
}

_TOP_LEVEL_KEYS = frozenset(
    {
        "schema_version",
        "experiment_id",
        "description",
        "suite_ids",
        "mode",
        "repeat",
        "seed",
        "variants",
    }
)
_VARIANT_KEYS = frozenset({"name", "overrides"})


class ExperimentError(ValueError):
    """Experiment spec is missing, malformed, or references unsupported values."""


@dataclass(frozen=True, slots=True)
class UnsupportedOverride:
    name: str
    reason: str


@dataclass(frozen=True, slots=True)
class ResolvedVariant:
    name: str
    overrides: Mapping[str, Any]
    unsupported: tuple[UnsupportedOverride, ...]


@dataclass(frozen=True, slots=True)
class ExperimentSpec:
    schema_version: str
    experiment_id: str
    description: str
    suite_ids: tuple[str, ...]
    mode: ExecutionMode
    repeat: int
    seed: int | None
    variants: tuple[ResolvedVariant, ...]
    path: Path
    sha256: str


def _require_str(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ExperimentError(f"{path}: expects a non-empty string")
    return value


def _require_int(value: Any, path: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ExperimentError(f"{path}: expects an integer")
    if minimum is not None and value < minimum:
        raise ExperimentError(f"{path}: must be at least {minimum}")
    return value


def _require_mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ExperimentError(f"{path}: expects an object")
    return value


def _reject_unknown(mapping: Mapping[str, Any], allowed: frozenset[str], path: str) -> None:
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise ExperimentError(f"{path}: unknown field(s): {', '.join(unknown)}")


def _validate_run_budget(value: Any, path: str) -> dict[str, int | None]:
    mapping = _require_mapping(value, path)
    unknown = sorted(set(mapping) - set(RUN_BUDGET_KEYS))
    if unknown:
        raise ExperimentError(f"{path}: unknown field(s): {', '.join(unknown)}")
    resolved: dict[str, int | None] = {}
    for key, item in mapping.items():
        if item is None:
            resolved[key] = None
        elif isinstance(item, bool) or not isinstance(item, int) or item < 0:
            raise ExperimentError(f"{path}.{key}: expects a non-negative integer or null")
        else:
            resolved[key] = item
    return resolved


def _validate_override(name: str, value: Any, variant_path: str) -> Any:
    path = f"{variant_path}.{name}"
    if name == "model_profile":
        if value not in MODEL_PROFILES:
            raise ExperimentError(f"{path}: must be one of {', '.join(MODEL_PROFILES)}")
        return value
    if name == "budget_mode":
        if value not in BUDGET_MODES:
            raise ExperimentError(f"{path}: must be one of {', '.join(BUDGET_MODES)}")
        return value
    if name == "assembly":
        if value not in ASSEMBLIES:
            raise ExperimentError(f"{path}: must be one of {', '.join(ASSEMBLIES)}")
        return value
    if name == "run_budget":
        return _validate_run_budget(value, path)
    raise AssertionError(f"unhandled supported override: {name}")


def resolve_variant(name: str, overrides: Mapping[str, Any]) -> ResolvedVariant:
    """Split raw overrides into accepted values and explicit unsupported records."""

    variant_name = _require_str(name, "variant.name")
    raw = _require_mapping(overrides, f"variant[{variant_name}].overrides")
    resolved: dict[str, Any] = {}
    unsupported: list[UnsupportedOverride] = []
    for key, value in raw.items():
        if not isinstance(key, str):
            raise ExperimentError(f"variant[{variant_name}].overrides: keys must be strings")
        if key in SUPPORTED_OVERRIDES:
            resolved[key] = _validate_override(key, value, f"variant[{variant_name}].overrides")
        elif key in UNSUPPORTED_OVERRIDES:
            unsupported.append(UnsupportedOverride(name=key, reason=UNSUPPORTED_OVERRIDES[key]))
        else:
            unsupported.append(
                UnsupportedOverride(
                    name=key,
                    reason="unknown override: not supported by build_host",
                )
            )
    return ResolvedVariant(name=variant_name, overrides=resolved, unsupported=tuple(unsupported))


def _parse_variants(raw: Any, path: str) -> tuple[ResolvedVariant, ...]:
    if not isinstance(raw, list):
        raise ExperimentError(f"{path}: expects an array")
    if len(raw) < 2:
        raise ExperimentError(f"{path}: an experiment requires at least two variants")
    variants: list[ResolvedVariant] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        item_path = f"{path}[{index}]"
        mapping = _require_mapping(item, item_path)
        _reject_unknown(mapping, _VARIANT_KEYS, item_path)
        name = _require_str(mapping.get("name"), f"{item_path}.name")
        if name in seen:
            raise ExperimentError(f"{item_path}.name: duplicate variant name {name!r}")
        seen.add(name)
        overrides = _require_mapping(mapping.get("overrides", {}), f"{item_path}.overrides")
        variants.append(resolve_variant(name, overrides))
    return tuple(variants)


def load_experiment(path: Path) -> ExperimentSpec:
    """Load and validate one experiment JSON document."""

    experiment_path = Path(path).expanduser()
    try:
        raw = json.loads(experiment_path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ExperimentError(f"{experiment_path}: experiment spec cannot be read") from error
    except json.JSONDecodeError as error:
        raise ExperimentError(f"{experiment_path}: experiment spec must be valid JSON") from error
    if not isinstance(raw, Mapping):
        raise ExperimentError(f"{experiment_path}: experiment root must be an object")
    _reject_unknown(raw, _TOP_LEVEL_KEYS, str(experiment_path))
    schema_version = _require_str(raw.get("schema_version"), f"{experiment_path}.schema_version")
    if schema_version != EXPERIMENT_SCHEMA_VERSION:
        raise ExperimentError(
            f"{experiment_path}.schema_version: unsupported version {schema_version!r}; "
            f"expected {EXPERIMENT_SCHEMA_VERSION!r}"
        )
    suite_ids_raw = raw.get("suite_ids")
    if not isinstance(suite_ids_raw, list) or not suite_ids_raw:
        raise ExperimentError(f"{experiment_path}.suite_ids: expects a non-empty array")
    suite_ids = tuple(
        _require_str(item, f"{experiment_path}.suite_ids[{index}]")
        for index, item in enumerate(suite_ids_raw)
    )
    if len(set(suite_ids)) != len(suite_ids):
        raise ExperimentError(f"{experiment_path}.suite_ids: duplicate suite id")
    mode_value = _require_str(raw.get("mode"), f"{experiment_path}.mode")
    try:
        mode = ExecutionMode(mode_value)
    except ValueError as error:
        raise ExperimentError(
            f"{experiment_path}.mode: must be one of "
            f"{', '.join(item.value for item in ExecutionMode)}"
        ) from error
    repeat = _require_int(raw.get("repeat"), f"{experiment_path}.repeat", minimum=1)
    seed_raw = raw.get("seed")
    seed = None if seed_raw is None else _require_int(seed_raw, f"{experiment_path}.seed")
    return ExperimentSpec(
        schema_version=schema_version,
        experiment_id=_require_str(raw.get("experiment_id"), f"{experiment_path}.experiment_id"),
        description=_require_str(raw.get("description"), f"{experiment_path}.description"),
        suite_ids=suite_ids,
        mode=mode,
        repeat=repeat,
        seed=seed,
        variants=_parse_variants(raw.get("variants"), f"{experiment_path}.variants"),
        path=experiment_path.resolve(),
        sha256=canonical_digest(raw),
    )


def experiment_to_dict(spec: ExperimentSpec) -> Mapping[str, Any]:
    """JSON-safe representation, including resolved variants and provenance."""

    return {
        "schema_version": spec.schema_version,
        "experiment_id": spec.experiment_id,
        "description": spec.description,
        "suite_ids": list(spec.suite_ids),
        "mode": spec.mode.value,
        "repeat": spec.repeat,
        "seed": spec.seed,
        "variants": [
            {
                "name": variant.name,
                "overrides": dict(variant.overrides),
                "unsupported": [
                    {"name": item.name, "reason": item.reason} for item in variant.unsupported
                ],
            }
            for variant in spec.variants
        ],
        "path": str(spec.path),
        "sha256": spec.sha256,
    }


def load_experiment_by_id(
    experiment_id: str,
    root: Path = EXPERIMENTS_ROOT,
) -> ExperimentSpec:
    """Find an experiment spec by id by scanning ``root/*.json``."""

    root_path = Path(root).expanduser()
    if root_path.is_dir():
        for candidate in sorted(root_path.glob("*.json")):
            try:
                spec = load_experiment(candidate)
            except ExperimentError:
                continue
            if spec.experiment_id == experiment_id:
                return spec
    raise ExperimentError(f"unknown experiment id: {experiment_id}")


__all__ = [
    "ASSEMBLIES",
    "BUDGET_MODES",
    "EXPERIMENT_SCHEMA_VERSION",
    "EXPERIMENTS_ROOT",
    "MODEL_PROFILES",
    "RUN_BUDGET_KEYS",
    "SUPPORTED_OVERRIDES",
    "UNSUPPORTED_OVERRIDES",
    "ExperimentError",
    "ExperimentSpec",
    "ResolvedVariant",
    "UnsupportedOverride",
    "experiment_to_dict",
    "load_experiment",
    "load_experiment_by_id",
    "resolve_variant",
]
