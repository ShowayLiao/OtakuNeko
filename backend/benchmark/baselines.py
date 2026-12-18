"""Content-addressed context-engineering baselines and comparison (P3).

The context benchmark run produces one suite archive directory::

    <run_dir>/<suite_id>/context-report.json
    <run_dir>/<suite_id>/context-report.md
    <run_dir>/<suite_id>/<case_id>/calls.jsonl
    <run_dir>/<suite_id>/<case_id>/context-diff.json

A baseline publishes such an archive under a content-addressed id derived from
the canonical baseline manifest *and* the digests of every result file.  The
publication is staged in a temporary directory, verified, then moved into place;
an existing baseline is never overwritten.

The comparator checks the manifest first (provider / model / profile / dataset
version / execution mode / sampling parameters / warmup / interval / cache
configuration / budget) and only then compares metrics and per-case outcomes.
Incompatible manifests are reported instead of silently producing a misleading
delta; ``vary`` explicitly declares the fields a comparison is allowed to cross.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchmark.datasets import canonical_digest

BASELINE_SCHEMA_VERSION = "context-baseline/1.0"
COMPARISON_SCHEMA_VERSION = "context-comparison/1.0"

REPORT_JSON = "context-report.json"
REPORT_MARKDOWN = "context-report.md"
CALLS_FILENAME = "calls.jsonl"
CONTEXT_DIFF_FILENAME = "context-diff.json"
TRAJECTORY_FILENAME = "trajectory.jsonl"
MANIFEST_FILENAME = "manifest.json"
CHECKSUMS_FILENAME = "SHA256SUMS"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

SUITE_DIR = Path(__file__).resolve().parent.parent / "evals" / "harness"
DEFAULT_BASELINES_ROOT = SUITE_DIR / "baselines" / "context-v1"

#: Manifest keys that must match before a delta is treated as comparable.
COMPARABLE_FIELDS = (
    "benchmark_version",
    "suite_id",
    "profile",
    "mode",
    "execution_mode",
    "dataset",
    "harness",
    "request_params",
    "cache_config",
    "sampling",
    "budget",
)


class BaselineError(ValueError):
    """Raised when a baseline cannot be published, loaded, or compared."""


class BaselineCollisionError(BaselineError):
    """Raised when an existing baseline directory has different content."""


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise BaselineError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise BaselineError(f"invalid JSON in {path}: {exc}") from exc


def _require_mapping(value: Any, *, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise BaselineError(f"{where} must be an object")
    return value


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _as_str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


# ---------------------------------------------------------------------------
# Locating a suite archive
# ---------------------------------------------------------------------------


def resolve_report_path(path: Path) -> Path:
    """Resolve ``path`` to one ``context-report.json``.

    Accepts the report file itself, a suite directory, or a run directory that
    contains exactly one suite archive.
    """

    candidate = path.expanduser()
    if candidate.is_file():
        return candidate
    if not candidate.is_dir():
        raise BaselineError(f"no context report at {candidate}")
    direct = candidate / REPORT_JSON
    if direct.is_file():
        return direct
    nested = sorted(candidate.glob(f"*/{REPORT_JSON}"))
    if len(nested) == 1:
        return nested[0]
    if not nested:
        raise BaselineError(f"no {REPORT_JSON} under {candidate}")
    raise BaselineError(
        f"ambiguous context report under {candidate}; found {len(nested)} "
        "suite archives, pass one explicitly"
    )


def suite_directory(report_path: Path) -> Path:
    return report_path.resolve().parent


def load_context_report(path: Path) -> Mapping[str, Any]:
    report_path = resolve_report_path(path)
    payload = _require_mapping(_read_json(report_path), where=str(report_path))
    validate_context_report(payload, where=str(report_path))
    return payload


def validate_context_report(report: Mapping[str, Any], *, where: str) -> None:
    """Validate the fields baselines depend on, with clear errors."""

    for key in ("suite_id", "profile", "mode"):
        if not isinstance(report.get(key), str) or not report.get(key):
            raise BaselineError(f"{where} is missing a valid {key!r}")
    run_manifest = _require_mapping(report.get("manifest"), where=f"{where} manifest")
    if not isinstance(run_manifest.get("benchmark_version"), str):
        raise BaselineError(f"{where} manifest is missing benchmark_version")
    dataset = run_manifest.get("dataset")
    if not isinstance(dataset, Mapping) or not isinstance(dataset.get("dataset_id"), str):
        raise BaselineError(f"{where} manifest is missing the dataset identity")
    cases = report.get("cases")
    if not isinstance(cases, Sequence) or isinstance(cases, (str, bytes)):
        raise BaselineError(f"{where} has a non-list cases field")
    aggregates = _require_mapping(report.get("aggregates"), where=f"{where} aggregates")
    if _as_int(aggregates.get("case_count")) is None:
        raise BaselineError(f"{where} aggregates is missing case_count")


# ---------------------------------------------------------------------------
# Result files
# ---------------------------------------------------------------------------


def collect_result_files(directory: Path) -> list[dict[str, Any]]:
    """Return ``[{path, sha256, bytes}]`` for every result file in a suite archive."""

    root = directory.resolve()
    entries: list[dict[str, Any]] = []
    for name in (REPORT_JSON, REPORT_MARKDOWN):
        path = root / name
        if path.is_file():
            entries.append(_result_entry(root, path))
    for path in sorted(root.glob(f"*/{CALLS_FILENAME}")):
        entries.append(_result_entry(root, path))
    for path in sorted(root.glob(f"*/{CONTEXT_DIFF_FILENAME}")):
        entries.append(_result_entry(root, path))
    for path in sorted(root.glob(f"*/{TRAJECTORY_FILENAME}")):
        entries.append(_result_entry(root, path))
    for path in sorted(root.glob(f"*/warmup/{TRAJECTORY_FILENAME}")):
        entries.append(_result_entry(root, path))
    entries.sort(key=lambda entry: entry["path"])
    if not entries:
        raise BaselineError(f"no result files under {root}")
    return entries


def _result_entry(root: Path, path: Path) -> dict[str, Any]:
    return {
        "path": path.relative_to(root).as_posix(),
        "sha256": _sha256_file(path),
        "bytes": path.stat().st_size,
    }


def verify_result_files(directory: Path, manifest: Mapping[str, Any]) -> None:
    """Recompute result digests and raise when the archive was modified."""

    root = directory.resolve()
    recorded = manifest.get("result_files")
    if not isinstance(recorded, Sequence):
        raise BaselineError("baseline manifest has no result_files")
    expected = {
        str(entry.get("path")): str(entry.get("sha256"))
        for entry in recorded
        if isinstance(entry, Mapping)
    }
    actual = {entry["path"]: entry["sha256"] for entry in collect_result_files(root)}
    missing = sorted(set(expected) - set(actual))
    if missing:
        raise BaselineError(f"baseline is missing result file(s): {', '.join(missing)}")
    changed = [name for name in sorted(expected) if expected[name] != actual[name]]
    if changed:
        raise BaselineError("baseline result digest mismatch for: " + ", ".join(changed))


# ---------------------------------------------------------------------------
# Baselines
# ---------------------------------------------------------------------------


def _comparison_field(manifest: Mapping[str, Any], field: str) -> Any:
    """Read a comparable field from the nested comparison payload (or legacy top level)."""
    comparison = manifest.get("comparison")
    if isinstance(comparison, Mapping) and field in comparison:
        return comparison.get(field)
    return manifest.get(field)


@dataclass(frozen=True, slots=True)
class BaselineRecord:
    baseline_id: str
    path: Path
    manifest: Mapping[str, Any]
    report: Mapping[str, Any]

    @property
    def suite_id(self) -> str | None:
        return _as_str(_comparison_field(self.manifest, "suite_id"))

    @property
    def profile(self) -> str | None:
        return _as_str(_comparison_field(self.manifest, "profile"))

    @property
    def mode(self) -> str | None:
        return _as_str(_comparison_field(self.manifest, "mode"))

    @property
    def sample_state(self) -> Mapping[str, Any]:
        state = self.manifest.get("sample_state")
        return state if isinstance(state, Mapping) else {}

    def summary(self) -> dict[str, Any]:
        return {
            "baseline_id": self.baseline_id,
            "path": str(self.path),
            "suite_id": self.suite_id,
            "profile": self.profile,
            "mode": self.mode,
            "dataset": self.manifest.get("dataset"),
            "harness": self.manifest.get("harness"),
            "sample_state": dict(self.sample_state),
            "generated_at": self.manifest.get("generated_at"),
        }


def _comparison_payload(manifest: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for field in COMPARABLE_FIELDS:
        payload[field] = manifest.get(field)
    return payload


def build_baseline_manifest(
    report: Mapping[str, Any],
    result_files: Sequence[Mapping[str, Any]],
    *,
    labels: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build the canonical baseline manifest for one suite report."""

    validate_context_report(report, where="context report")
    run_manifest = _require_mapping(report["manifest"], where="report manifest")
    aggregates = _require_mapping(report["aggregates"], where="report aggregates")
    request_params = (
        run_manifest.get("request_params")
        if isinstance(run_manifest.get("request_params"), Mapping)
        else {}
    )
    dataset = run_manifest.get("dataset")
    case_count = _as_int(aggregates.get("case_count"))
    executed = _as_int(aggregates.get("executed_cases"))
    failed = _as_int(aggregates.get("failed_cases"))
    errors = _as_int(aggregates.get("error_cases"))
    not_run = _as_int(aggregates.get("not_run_cases"))
    complete = bool(
        case_count is not None
        and executed == case_count
        and (failed or 0) == 0
        and (errors or 0) == 0
        and (not_run or 0) == 0
    )
    comparison = {
        "benchmark_version": run_manifest.get("benchmark_version"),
        "suite_id": report.get("suite_id"),
        "profile": report.get("profile"),
        "mode": report.get("mode"),
        "execution_mode": run_manifest.get("execution_mode"),
        "dataset": dataset,
        "harness": run_manifest.get("harness"),
        "request_params": request_params,
        "cache_config": run_manifest.get("cache_config"),
        "sampling": {
            "repeat": run_manifest.get("repeat"),
            "seed": run_manifest.get("seed", request_params.get("seed")),
            "warmup": request_params.get("warmup"),
            "request_interval_ms": request_params.get("request_interval_ms"),
        },
        "budget": run_manifest.get("budget"),
    }
    manifest: dict[str, Any] = {
        "schema_version": BASELINE_SCHEMA_VERSION,
        "generated_at": run_manifest.get("generated_at"),
        "source": run_manifest.get("source"),
        "case_count": case_count,
        "sample_state": {
            "case_count": case_count,
            "executed_cases": executed,
            "passed_cases": _as_int(aggregates.get("passed_cases")),
            "failed_cases": failed,
            "error_cases": errors,
            "not_run_cases": not_run,
            "attempts": _as_int(aggregates.get("attempts")),
            "warmup_calls_excluded": True,
            "complete": complete,
        },
        "comparison": comparison,
        "result_files": [dict(entry) for entry in result_files],
        "labels": {str(key): str(value) for key, value in (labels or {}).items()},
    }
    return manifest


def baseline_identifier(manifest: Mapping[str, Any]) -> str:
    """Content address: canonical manifest plus the result-file digests."""

    identity = {key: value for key, value in manifest.items() if key != "baseline_id"}
    identity["result_files"] = [
        {
            "path": str(entry.get("path")),
            "sha256": str(entry.get("sha256")),
            "bytes": _as_int(entry.get("bytes")),
        }
        for entry in manifest.get("result_files") or ()
        if isinstance(entry, Mapping)
    ]
    return canonical_digest(identity)


def publish_baseline(
    source: Path,
    *,
    baselines_root: Path = DEFAULT_BASELINES_ROOT,
    labels: Mapping[str, str] | None = None,
) -> BaselineRecord:
    """Publish a suite archive as a content-addressed baseline.

    The archive is first materialised and verified in a staging directory and
    only then moved into its final, id-named location.  Publishing identical
    content twice returns the existing baseline; different content that maps to
    an existing id is a collision and never overwrites.
    """

    report_path = resolve_report_path(source)
    source_dir = suite_directory(report_path)
    report = load_context_report(report_path)
    result_files = collect_result_files(source_dir)
    manifest = build_baseline_manifest(report, result_files, labels=labels)
    baseline_id = baseline_identifier(manifest)
    stored_manifest = dict(manifest)
    stored_manifest["baseline_id"] = baseline_id

    root = baselines_root.expanduser().resolve()
    target = root / baseline_id
    if target.exists():
        try:
            existing = load_baseline(target)
        except BaselineError as exc:
            raise BaselineCollisionError(
                f"baseline directory {target} already exists but failed verification: {exc}"
            ) from exc
        if existing.baseline_id == baseline_id:
            return existing
        raise BaselineCollisionError(
            f"baseline directory {target} already exists with a different payload"
        )

    root.mkdir(parents=True, exist_ok=True)
    staging = root / f".staging-{uuid.uuid4().hex}"
    try:
        staging.mkdir(parents=True)
        (staging / MANIFEST_FILENAME).write_text(
            json.dumps(stored_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        for entry in result_files:
            relative = Path(str(entry["path"]))
            destination = staging / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_dir / relative, destination)
            if _sha256_file(destination) != entry["sha256"]:
                raise BaselineError(f"result digest changed while publishing {relative}")
        checksums = "".join(f"{entry['sha256']}  {entry['path']}\n" for entry in result_files)
        (staging / CHECKSUMS_FILENAME).write_text(checksums, encoding="utf-8")
        verify_result_files(staging, stored_manifest)
        os.replace(staging, target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    published = load_baseline(target)
    return published


def load_baseline(path: Path) -> BaselineRecord:
    """Load and integrity-check one published baseline directory."""

    root = path.expanduser().resolve()
    manifest_path = root / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise BaselineError(f"no baseline manifest at {manifest_path}")
    raw_manifest = _require_mapping(_read_json(manifest_path), where=str(manifest_path))
    baseline_id = _as_str(raw_manifest.get("baseline_id"))
    if not baseline_id:
        raise BaselineError(f"baseline manifest {manifest_path} has no baseline_id")
    computed = baseline_identifier(raw_manifest)
    if computed != baseline_id:
        raise BaselineError(
            f"baseline manifest digest mismatch at {manifest_path}: {computed} != {baseline_id}"
        )
    verify_result_files(root, raw_manifest)
    report_path = root / REPORT_JSON
    report = load_context_report(report_path) if report_path.is_file() else {}
    return BaselineRecord(
        baseline_id=baseline_id,
        path=root,
        manifest=raw_manifest,
        report=report,
    )


def list_baselines(
    baselines_root: Path = DEFAULT_BASELINES_ROOT,
) -> list[BaselineRecord]:
    root = baselines_root.expanduser()
    if not root.is_dir():
        return []
    records: list[BaselineRecord] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if (child / MANIFEST_FILENAME).is_file():
            records.append(load_baseline(child))
    return records


def resolve_baseline(
    target: str | Path,
    *,
    baselines_root: Path = DEFAULT_BASELINES_ROOT,
) -> BaselineRecord:
    """Resolve a baseline id or directory path to a verified record."""

    candidate = Path(target).expanduser()
    if candidate.is_dir():
        return load_baseline(candidate)
    record = baselines_root.expanduser() / str(target)
    if record.is_dir():
        return load_baseline(record)
    raise BaselineError(f"unknown baseline {target!r}")


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def _iter_calls(report: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    calls: list[Mapping[str, Any]] = []
    for case in report.get("cases") or ():
        if not isinstance(case, Mapping):
            continue
        for call in case.get("calls") or ():
            if isinstance(call, Mapping):
                calls.append(call)
    return calls


def _percentile(values: Sequence[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = max(1, min(len(ordered), round(percentile / 100 * len(ordered) + 0.5)))
    return ordered[rank - 1]


def _sum_optional(values: Sequence[int | None]) -> int | None:
    present = [value for value in values if value is not None]
    return sum(present) if present else None


def collect_metrics(report: Mapping[str, Any]) -> dict[str, Any]:
    """Compute comparison metrics using actual dispatched attempts as the base."""

    aggregates = _require_mapping(report.get("aggregates"), where="report aggregates")
    calls = _iter_calls(report)
    attempts = len(calls) or _as_int(aggregates.get("attempts")) or 0
    inputs = [call.get("input_tokens") for call in calls]
    outputs = [call.get("output_tokens") for call in calls]
    cache_reads = [call.get("cache_read_tokens") for call in calls]
    cache_writes = [call.get("cache_write_tokens") for call in calls]
    total_input = _sum_optional([_as_int(value) for value in inputs])
    total_output = _sum_optional([_as_int(value) for value in outputs])
    cache_read_total = _sum_optional([_as_int(value) for value in cache_reads])
    cache_write_total = _sum_optional([_as_int(value) for value in cache_writes])
    observed = [
        (_as_int(call.get("cache_read_tokens")), _as_int(call.get("input_tokens")))
        for call in calls
    ]
    observed = [(read, used) for read, used in observed if read is not None and used]
    observed_read = sum(read for read, _ in observed)
    observed_input = sum(used for _, used in observed)
    weighted = (
        observed_read / observed_input if observed_input and observed_read is not None else None
    )
    # Mirror the report aggregate key so gate consumers (cache_hit_drop) read the same
    # ratio as the report, falling back to the call-weighted value for legacy reports
    # whose aggregates predate ``cache_read_ratio``.
    cache_read_ratio = _as_float(aggregates.get("cache_read_ratio"))
    if cache_read_ratio is None:
        cache_read_ratio = weighted
    passed = _as_int(aggregates.get("passed_cases"))
    executed = _as_int(aggregates.get("executed_cases"))
    pass_rate = (passed / executed) if passed is not None and executed else None
    tokens_per_success = total_input / passed if total_input is not None and passed else None
    latency = [
        float(value)
        for value in (_as_float(call.get("latency_ms")) for call in calls)
        if value is not None
    ]
    ttft = [
        float(value)
        for value in (_as_float(call.get("first_token_latency_ms")) for call in calls)
        if value is not None
    ]
    return {
        "case_count": _as_int(aggregates.get("case_count")),
        "executed_cases": executed,
        "passed_cases": passed,
        "failed_cases": _as_int(aggregates.get("failed_cases")),
        "error_cases": _as_int(aggregates.get("error_cases")),
        "not_run_cases": _as_int(aggregates.get("not_run_cases")),
        "pass_rate": pass_rate,
        "attempts": attempts,
        "total_input_tokens": total_input,
        "total_output_tokens": total_output,
        "total_cache_read_tokens": cache_read_total,
        "total_cache_write_tokens": cache_write_total,
        "weighted_cache_hit_ratio": weighted,
        "cache_read_ratio": cache_read_ratio,
        "cache_observed_calls": len(observed),
        "tokens_per_success": tokens_per_success,
        "latency_p50_ms": _percentile(latency, 50),
        "latency_p95_ms": _percentile(latency, 95),
        "ttft_p50_ms": _percentile(ttft, 50),
        "ttft_p95_ms": _percentile(ttft, 95),
        "coverage": {
            "attempts": attempts,
            "with_request_evidence": sum(
                1 for call in calls if call.get("request_evidence") is not None
            ),
            "with_usage": sum(1 for call in calls if call.get("input_tokens") is not None),
            "usage_complete": sum(1 for call in calls if call.get("usage_complete") is True),
        },
    }


_NUMERIC_METRICS = (
    "pass_rate",
    "attempts",
    "total_input_tokens",
    "total_output_tokens",
    "total_cache_read_tokens",
    "total_cache_write_tokens",
    "weighted_cache_hit_ratio",
    "tokens_per_success",
    "latency_p50_ms",
    "latency_p95_ms",
    "ttft_p50_ms",
    "ttft_p95_ms",
)


def _delta(baseline: Any, current: Any) -> float | None:
    left = _as_float(baseline)
    right = _as_float(current)
    if left is None or right is None:
        return None
    return right - left


def _metric_deltas(baseline: Mapping[str, Any], current: Mapping[str, Any]) -> dict[str, Any]:
    deltas: dict[str, Any] = {}
    for name in _NUMERIC_METRICS:
        deltas[name] = _delta(baseline.get(name), current.get(name))
    return deltas


# ---------------------------------------------------------------------------
# per-case comparison
# ---------------------------------------------------------------------------


def _case_index(report: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    index: dict[str, Mapping[str, Any]] = {}
    for case in report.get("cases") or ():
        if isinstance(case, Mapping) and isinstance(case.get("case_id"), str):
            index[case["case_id"]] = case
    return index


def _trajectory_snapshot(container: Mapping[str, Any]) -> dict[str, Any] | None:
    """Project a case/warmup ``trajectory`` summary for comparison (P1 fixed trajectory)."""

    payload = container.get("trajectory")
    if not isinstance(payload, Mapping):
        return None
    status = payload.get("status")
    return {
        "fingerprint": _as_str(payload.get("fingerprint")),
        "records": _as_int(payload.get("records")),
        "repeat": _as_int(payload.get("repeat")),
        "status": dict(status) if isinstance(status, Mapping) else {},
    }


def _case_snapshot(case: Mapping[str, Any]) -> dict[str, Any]:
    calls = [call for call in case.get("calls") or () if isinstance(call, Mapping)]
    components: list[str] = []
    tools_hashes: list[str] = []
    for call in calls:
        for component in call.get("components") or ():
            if isinstance(component, Mapping) and isinstance(component.get("component_id"), str):
                components.append(component["component_id"])
        tools_hash = _as_str(call.get("tools_sha256"))
        if tools_hash:
            tools_hashes.append(tools_hash)
    assertions = {}
    for assertion in case.get("assertions") or ():
        if isinstance(assertion, Mapping) and isinstance(assertion.get("name"), str):
            assertions[assertion["name"]] = bool(assertion.get("passed"))
    warmup = case.get("warmup")
    return {
        "status": _as_str(case.get("status")),
        "calls": len(calls),
        "input_tokens": _sum_optional([_as_int(call.get("input_tokens")) for call in calls]),
        "components": components,
        "tools_hashes": tools_hashes,
        "assertions": assertions,
        "trajectory": _trajectory_snapshot(case),
        "warmup_trajectory": _trajectory_snapshot(warmup) if isinstance(warmup, Mapping) else None,
    }


def _compare_case(
    case_id: str,
    baseline_case: Mapping[str, Any] | None,
    current_case: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    if baseline_case is None and current_case is None:
        return None
    if baseline_case is None:
        return {"case_id": case_id, "change": "added"}
    if current_case is None:
        return {"case_id": case_id, "change": "removed"}
    before = _case_snapshot(baseline_case)
    after = _case_snapshot(current_case)
    if before == after:
        return None
    components_before = list(dict.fromkeys(before["components"]))
    components_after = list(dict.fromkeys(after["components"]))
    assertion_changes = [
        {
            "name": name,
            "baseline": before["assertions"].get(name),
            "current": after["assertions"].get(name),
        }
        for name in sorted(set(before["assertions"]) | set(after["assertions"]))
        if before["assertions"].get(name) != after["assertions"].get(name)
    ]
    change = {
        "case_id": case_id,
        "change": "modified",
        "status": {"baseline": before["status"], "current": after["status"]},
        "calls": {"baseline": before["calls"], "current": after["calls"]},
        "input_tokens": {
            "baseline": before["input_tokens"],
            "current": after["input_tokens"],
        },
        "components_added": sorted(set(components_after) - set(components_before)),
        "components_removed": sorted(set(components_before) - set(components_after)),
        "tools_hashes_changed": before["tools_hashes"] != after["tools_hashes"],
        "assertion_changes": assertion_changes,
    }
    if before["status"] != after["status"]:
        change["regression"] = before["status"] == "PASS" and after["status"] != "PASS"
    if before["trajectory"] != after["trajectory"]:
        change["trajectory"] = {"baseline": before["trajectory"], "current": after["trajectory"]}
        change["trajectory_changed"] = True
        before_fingerprint = (before["trajectory"] or {}).get("fingerprint")
        after_fingerprint = (after["trajectory"] or {}).get("fingerprint")
        change["trajectory_regression"] = (
            before_fingerprint is not None and before_fingerprint != after_fingerprint
        )
    if before["warmup_trajectory"] != after["warmup_trajectory"]:
        change["warmup_trajectory"] = {
            "baseline": before["warmup_trajectory"],
            "current": after["warmup_trajectory"],
        }
        change["warmup_trajectory_changed"] = True
        before_warmup = (before["warmup_trajectory"] or {}).get("fingerprint")
        after_warmup = (after["warmup_trajectory"] or {}).get("fingerprint")
        change["warmup_trajectory_regression"] = (
            before_warmup is not None and before_warmup != after_warmup
        )
    return change


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ComparisonResult:
    schema_version: str
    baseline_id: str
    baseline_path: str
    compatible: bool
    vary: tuple[str, ...]
    differences: tuple[dict[str, Any], ...]
    baseline_metrics: Mapping[str, Any]
    current_metrics: Mapping[str, Any]
    deltas: Mapping[str, Any]
    cases: tuple[dict[str, Any], ...]
    assertion_changes: tuple[dict[str, Any], ...]
    regressions: tuple[str, ...]
    notes: tuple[str, ...]

    @property
    def verdict(self) -> str:
        if not self.compatible:
            return "incompatible"
        if self.regressions:
            return "regression"
        return "compatible"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "baseline_id": self.baseline_id,
            "baseline_path": self.baseline_path,
            "compatible": self.compatible,
            "verdict": self.verdict,
            "vary": list(self.vary),
            "differences": [dict(item) for item in self.differences],
            "baseline_metrics": dict(self.baseline_metrics),
            "current_metrics": dict(self.current_metrics),
            "deltas": dict(self.deltas),
            "cases": [dict(item) for item in self.cases],
            "assertion_changes": [dict(item) for item in self.assertion_changes],
            "regressions": list(self.regressions),
            "notes": list(self.notes),
        }


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    if isinstance(value, Mapping):
        for key in sorted(value, key=str):
            path = f"{prefix}.{key}" if prefix else str(key)
            flat.update(_flatten(value[key], path))
    else:
        flat[prefix] = value
    return flat


def _is_varied(field: str, vary: Sequence[str]) -> bool:
    return any(field == allowed or field.startswith(f"{allowed}.") for allowed in vary)


def _has_value(mapping: Mapping[str, Any], key: str) -> bool:
    return mapping.get(key) is not None


def _compatibility_differences(
    baseline_comparison: Mapping[str, Any],
    current_comparison: Mapping[str, Any],
    *,
    vary: Sequence[str],
    dataset_path_proven: bool,
) -> list[dict[str, Any]]:
    before = _flatten(baseline_comparison)
    after = _flatten(current_comparison)
    differences: list[dict[str, Any]] = []
    for field in sorted(set(before) | set(after)):
        if not _has_value(before, field) and not _has_value(after, field):
            continue
        if before.get(field) == after.get(field):
            continue
        allowed = _is_varied(field, vary)
        if field == "dataset.path":
            allowed = allowed and dataset_path_proven
        differences.append(
            {
                "field": field,
                "baseline": before.get(field),
                "current": after.get(field),
                "allowed": allowed,
            }
        )
    return differences


def _prove_dataset_path_equivalence(
    baseline: BaselineRecord,
    current_report: Mapping[str, Any],
    current_comparison: Mapping[str, Any],
    current_archive: Path,
) -> tuple[bool, str | None]:
    """Allow only a proven content-identical dataset path relocation.

    The published baseline's dataset digest is treated as trusted metadata.
    The candidate must carry the same complete dataset identity (all fields
    except ``path``), and the actual candidate dataset file at its declared
    path must canonicalize to that same digest. The suite manifest identity
    must also remain unchanged. Any missing or unreadable proof keeps the
    ``dataset.path`` difference incompatible rather than silently allowing it.
    """

    baseline_comparison = _require_mapping(
        baseline.manifest.get("comparison"), where="baseline comparison payload"
    )
    baseline_dataset = baseline_comparison.get("dataset")
    current_dataset = current_comparison.get("dataset")
    if not isinstance(baseline_dataset, Mapping) or not isinstance(current_dataset, Mapping):
        return False, "dataset identity metadata is missing"
    baseline_identity = {
        str(key): value for key, value in baseline_dataset.items() if key != "path"
    }
    current_identity = {str(key): value for key, value in current_dataset.items() if key != "path"}
    if baseline_identity != current_identity:
        return False, "dataset identity differs beyond dataset.path"
    expected_digest = baseline_dataset.get("sha256")
    if not isinstance(expected_digest, str) or not _SHA256_RE.fullmatch(expected_digest):
        return False, "baseline dataset digest is missing or invalid"
    if current_dataset.get("sha256") != expected_digest:
        return False, "candidate dataset digest differs from baseline"

    baseline_report = baseline.report
    baseline_manifest = baseline_report.get("manifest")
    current_manifest = current_report.get("manifest")
    if isinstance(baseline_manifest, Mapping) and isinstance(current_manifest, Mapping):
        baseline_suite = baseline_manifest.get("suite")
        current_suite = current_manifest.get("suite")
        if (baseline_suite is not None or current_suite is not None) and _normalized_suite_manifest(
            baseline_suite
        ) != _normalized_suite_manifest(current_suite):
            return False, "suite manifest identity differs from baseline"

    raw_path = current_dataset.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return False, "candidate dataset path is missing"
    dataset_path = Path(raw_path)
    if not dataset_path.is_absolute():
        dataset_path = current_archive / dataset_path
    try:
        raw_dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False, "candidate dataset file is unreadable"
    if canonical_digest(raw_dataset) != expected_digest:
        return False, "candidate dataset actual input digest differs from baseline"
    return True, None


def _normalized_suite_manifest(value: Any) -> Any:
    """Compare suite identity across platforms without weakening other fields."""

    if not isinstance(value, Mapping):
        return value
    normalized = {str(key): item for key, item in value.items()}
    identity = normalized.get("dataset_identity")
    if isinstance(identity, Mapping):
        normalized_identity = {str(key): item for key, item in identity.items()}
        path = normalized_identity.get("path")
        if isinstance(path, str):
            normalized_identity["path"] = path.replace("\\", "/")
        normalized["dataset_identity"] = normalized_identity
    return normalized


def compare_baseline(
    baseline: BaselineRecord,
    current: Path,
    *,
    vary: Sequence[str] = (),
    notes: Sequence[str] = (),
) -> ComparisonResult:
    """Compare a current suite archive against a published baseline."""

    current_report = load_context_report(current)
    current_manifest = build_baseline_manifest(current_report, result_files=())
    baseline_comparison = _require_mapping(
        baseline.manifest.get("comparison"), where="baseline comparison payload"
    )
    current_comparison = _require_mapping(
        current_manifest.get("comparison"), where="current comparison payload"
    )
    baseline_dataset = baseline_comparison.get("dataset")
    current_dataset = current_comparison.get("dataset")
    path_changed = (
        isinstance(baseline_dataset, Mapping)
        and isinstance(current_dataset, Mapping)
        and baseline_dataset.get("path") != current_dataset.get("path")
    )
    dataset_path_proven = True
    dataset_path_reason: str | None = None
    if path_changed:
        dataset_path_proven, dataset_path_reason = _prove_dataset_path_equivalence(
            baseline, current_report, current_comparison, current
        )
    differences = _compatibility_differences(
        baseline_comparison,
        current_comparison,
        vary=vary,
        dataset_path_proven=dataset_path_proven,
    )
    compatible = all(item["allowed"] for item in differences)

    baseline_metrics = collect_metrics(baseline.report)
    current_metrics = collect_metrics(current_report)
    baseline_cases = _case_index(baseline.report)
    current_cases = _case_index(current_report)
    cases = [
        diff
        for case_id in sorted(set(baseline_cases) | set(current_cases))
        if (diff := _compare_case(case_id, baseline_cases.get(case_id), current_cases.get(case_id)))
    ]
    assertion_changes = _assertion_changes(baseline.report, current_report)
    regressions = _regressions(baseline_metrics, current_metrics, cases, assertion_changes)
    comparison_notes = [
        "comparison is only meaningful when the manifest compatibility check passes",
        "warmup calls are excluded from call records and metrics by design",
        "coverage counts use actual dispatched attempts as the denominator",
        *notes,
    ]
    if path_changed and not dataset_path_proven:
        comparison_notes.append(
            "dataset.path variation not accepted: "
            + (dataset_path_reason or "trusted content digest proof unavailable")
        )
    return ComparisonResult(
        schema_version=COMPARISON_SCHEMA_VERSION,
        baseline_id=baseline.baseline_id,
        baseline_path=str(baseline.path),
        compatible=compatible,
        vary=tuple(str(item) for item in vary),
        differences=tuple(differences),
        baseline_metrics=baseline_metrics,
        current_metrics=current_metrics,
        deltas=_metric_deltas(baseline_metrics, current_metrics),
        cases=tuple(cases),
        assertion_changes=tuple(assertion_changes),
        regressions=tuple(regressions),
        notes=tuple(comparison_notes),
    )


def _assertion_index(report: Mapping[str, Any]) -> dict[str, bool]:
    index: dict[str, bool] = {}
    for assertion in report.get("suite_assertions") or ():
        if isinstance(assertion, Mapping) and isinstance(assertion.get("name"), str):
            index[assertion["name"]] = bool(assertion.get("passed"))
    return index


def _assertion_changes(
    baseline: Mapping[str, Any], current: Mapping[str, Any]
) -> list[dict[str, Any]]:
    before = _assertion_index(baseline)
    after = _assertion_index(current)
    return [
        {"name": name, "baseline": before.get(name), "current": after.get(name)}
        for name in sorted(set(before) | set(after))
        if before.get(name) != after.get(name)
    ]


def _regressions(
    baseline_metrics: Mapping[str, Any],
    current_metrics: Mapping[str, Any],
    cases: Sequence[Mapping[str, Any]],
    assertion_changes: Sequence[Mapping[str, Any]],
) -> list[str]:
    regressions: list[str] = []
    for case in cases:
        if case.get("regression") is True:
            status = case.get("status") or {}
            regressions.append(
                f"case {case.get('case_id')}: {status.get('baseline')} -> {status.get('current')}"
            )
        elif case.get("change") == "removed":
            regressions.append(f"case {case.get('case_id')} disappeared")
        if case.get("trajectory_regression") is True:
            trajectory = case.get("trajectory") or {}
            before = (trajectory.get("baseline") or {}).get("fingerprint")
            after = (trajectory.get("current") or {}).get("fingerprint")
            regressions.append(
                f"case {case.get('case_id')}: fixed trajectory changed ({before} -> {after})"
            )
        if case.get("warmup_trajectory_regression") is True:
            trajectory = case.get("warmup_trajectory") or {}
            before = (trajectory.get("baseline") or {}).get("fingerprint")
            after = (trajectory.get("current") or {}).get("fingerprint")
            regressions.append(
                f"case {case.get('case_id')}: warmup trajectory changed ({before} -> {after})"
            )
    for change in assertion_changes:
        if change.get("baseline") is True and change.get("current") is not True:
            regressions.append(f"suite assertion {change.get('name')} no longer passes")
    before_rate = _as_float(baseline_metrics.get("pass_rate"))
    after_rate = _as_float(current_metrics.get("pass_rate"))
    if before_rate is not None and after_rate is not None and after_rate < before_rate:
        regressions.append(f"pass rate dropped {before_rate:.4f} -> {after_rate:.4f}")
    return regressions


def render_comparison_markdown(result: ComparisonResult) -> str:
    lines = [
        "# Context benchmark comparison",
        "",
        f"- baseline: `{result.baseline_id}`",
        f"- verdict: **{result.verdict}**",
        f"- compatible: {result.compatible}",
        f"- vary: {', '.join(result.vary) or 'none'}",
        "",
        "## Compatibility",
        "",
    ]
    if result.differences:
        lines.extend(
            [
                "| field | baseline | current | allowed |",
                "| --- | --- | --- | --- |",
            ]
        )
        for item in result.differences:
            lines.append(
                f"| {item['field']} | {item['baseline']} | {item['current']} | {item['allowed']} |"
            )
    else:
        lines.append("Manifest fields match.")
    lines.extend(
        [
            "",
            "## Metrics",
            "",
            "| metric | baseline | current | delta |",
            "| --- | --- | --- | --- |",
        ]
    )
    for name in _NUMERIC_METRICS:
        lines.append(
            f"| {name} | {result.baseline_metrics.get(name)} | "
            f"{result.current_metrics.get(name)} | {result.deltas.get(name)} |"
        )
    lines.extend(["", "## Coverage", ""])
    for name, value in (result.current_metrics.get("coverage") or {}).items():
        lines.append(f"- {name}: {value}")
    lines.extend(["", "## Case changes", ""])
    if result.cases:
        for change in result.cases:
            status = change.get("status") or {}
            lines.append(
                f"- {change.get('case_id')}: {change.get('change')} "
                f"({status.get('baseline')} -> {status.get('current')})"
            )
            trajectory = change.get("trajectory")
            if isinstance(trajectory, Mapping):
                before = (trajectory.get("baseline") or {}).get("fingerprint")
                after = (trajectory.get("current") or {}).get("fingerprint")
                lines.append(f"  - fixed trajectory: `{before}` -> `{after}`")
            warmup_trajectory = change.get("warmup_trajectory")
            if isinstance(warmup_trajectory, Mapping):
                before = (warmup_trajectory.get("baseline") or {}).get("fingerprint")
                after = (warmup_trajectory.get("current") or {}).get("fingerprint")
                lines.append(f"  - warmup trajectory: `{before}` -> `{after}`")
    else:
        lines.append("- none")
    lines.extend(["", "## Suite assertions", ""])
    if result.assertion_changes:
        for change in result.assertion_changes:
            lines.append(
                f"- {change.get('name')}: {change.get('baseline')} -> {change.get('current')}"
            )
    else:
        lines.append("- unchanged")
    lines.extend(["", "## Regressions", ""])
    if result.regressions:
        lines.extend(f"- {item}" for item in result.regressions)
    else:
        lines.append("- none")
    lines.extend(["", "## Notes", ""])
    lines.extend(f"- {note}" for note in result.notes)
    return "\n".join(lines) + "\n"


__all__ = [
    "BASELINE_SCHEMA_VERSION",
    "COMPARISON_SCHEMA_VERSION",
    "DEFAULT_BASELINES_ROOT",
    "TRAJECTORY_FILENAME",
    "BaselineCollisionError",
    "BaselineError",
    "BaselineRecord",
    "ComparisonResult",
    "baseline_identifier",
    "build_baseline_manifest",
    "collect_metrics",
    "collect_result_files",
    "compare_baseline",
    "list_baselines",
    "load_baseline",
    "load_context_report",
    "publish_baseline",
    "render_comparison_markdown",
    "resolve_baseline",
    "resolve_report_path",
    "verify_result_files",
]
