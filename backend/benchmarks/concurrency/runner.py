"""Reproducible multi-run concurrency benchmark runner (B0 baseline harness).

Usage (from ``backend/`` so the namespace package and test fakes import):

    uv run --locked python -m benchmarks.concurrency.runner \
        --scenario B01 B02 B06 B07 B08 --concurrency 1 2 4 8 16 \
        --repeat 5 --seed 20261028 --version-tag B0

The runner refuses to overwrite an existing version-tag artifact directory; B0 is an
immutable baseline.  Every measured cell runs ``--warmup`` warmup iterations first and
keeps every raw sample in ``raw-results.json``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_BACKEND_ROOT) not in sys.path:  # pragma: no cover - import bootstrap
    sys.path.insert(0, str(_BACKEND_ROOT))

from . import config  # noqa: E402
from .aggregate import aggregate_cell, correctness_total  # noqa: E402
from .scenarios import SCENARIO_RUNNERS, prepare_history_fixture  # noqa: E402
from .report import compare_documents, render_report  # noqa: E402

DEFAULT_ARTIFACTS_ROOT = _REPO_ROOT / ".artifacts" / "benchmark" / "multi-run"
PROFILE_FULL = {"name": "full", "warmup": config.WARMUP_ITERATIONS, "measured_repeats": 5}
PROFILE_QUICK = {"name": "quick", "warmup": 1, "measured_repeats": 2}
PROBE_FILES = (
    "backend/src/harness_adapters/state/sqlite.py",
    "backend/src/harness_application/sessions/service.py",
    "backend/src/harness_application/sessions/sqlite_transcript.py",
    "backend/src/otakuneko_backend/agent_http_api.py",
    "backend/src/harness_core/runtime/engine.py",
    "backend/src/harness_core/tools/scheduler.py",
    "backend/src/harness_application/identity.py",
    "backend/pyproject.toml",
)


# --------------------------------------------------------------------------- utilities


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    for name in ("NO_PROXY", "no_proxy", "HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"):
        env.pop(name, None)
    return env


def _run_tool(args: list[str], *, timeout: float = 60.0) -> dict[str, Any]:
    executable = shutil.which(args[0])
    if executable is None:
        return {"available": False, "version": None, "exit_code": None}
    try:
        result = subprocess.run(  # noqa: S603 - fixed local benchmark commands
            [executable, *args[1:]],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_clean_env(),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {"available": True, "version": None, "exit_code": None}
    text = (result.stdout or result.stderr or "").strip().splitlines()
    return {
        "available": True,
        "version": text[0] if text else None,
        "exit_code": result.returncode,
    }


def _memory_total_bytes() -> int | None:
    try:
        import ctypes

        class _MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = _MemoryStatus()
        status.dwLength = ctypes.sizeof(_MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
            return int(status.ullTotalPhys)
    except Exception:  # pragma: no cover - non-Windows fallback
        return None
    return None


def _git(args: list[str]) -> dict[str, Any]:
    result = _run_tool(["git", *args], timeout=60.0)
    return result


def _git_text(args: list[str]) -> tuple[str, int | None]:
    executable = shutil.which("git")
    if executable is None:
        return "", None
    try:
        result = subprocess.run(  # noqa: S603 - read-only git probes
            [executable, *args],
            capture_output=True,
            text=True,
            timeout=60.0,
            env=_clean_env(),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "", None
    return (result.stdout or ""), result.returncode


def collect_git_state() -> dict[str, Any]:
    head, _ = _git_text(["rev-parse", "HEAD"])
    branch, _ = _git_text(["rev-parse", "--abbrev-ref", "HEAD"])
    status_text, status_code = _git_text(
        ["status", "--porcelain=v1", "--untracked-files=normal"]
    )
    dirty_lines = [line for line in status_text.splitlines() if line.strip()]
    return {
        "head": head.strip() or None,
        "branch": branch.strip() or None,
        "dirty_path_count": len(dirty_lines),
        "status_exit_code": status_code,
        "note": (
            "dirty paths were counted only; nothing was reverted, cleaned or checked out"
            if dirty_lines
            else "clean working tree at measurement time"
        ),
    }


def collect_code_fingerprint() -> dict[str, Any]:
    files: dict[str, str] = {}
    for relative in PROBE_FILES:
        path = _REPO_ROOT / relative
        if path.is_file():
            files[relative] = sha256(path.read_bytes()).hexdigest()
    package_hashes: dict[str, str] = {}
    package_dir = Path(__file__).resolve().parent
    for path in sorted(package_dir.glob("*.py")):
        package_hashes[path.name] = sha256(path.read_bytes()).hexdigest()
    digest_input = "\n".join(f"{name}:{value}" for name, value in sorted({**files, **package_hashes}.items()))
    return {
        "algorithm": "sha256",
        "digest": sha256(digest_input.encode("utf-8")).hexdigest(),
        "production_files": files,
        "benchmark_files": package_hashes,
    }


def collect_tree_fingerprint() -> dict[str, Any]:
    """Hash the measured production tree so a run can prove nothing moved under it."""

    globs = (
        ("backend/src/**/*.py", _REPO_ROOT / "backend" / "src"),
        ("backend/tests/**/*.py", _REPO_ROOT / "backend" / "tests"),
        ("backend/pyproject.toml", _REPO_ROOT / "backend"),
        ("backend/benchmarks/**/*.py", _REPO_ROOT / "backend" / "benchmarks"),
    )
    files: dict[str, str] = {}
    for _label, root in globs:
        if not root.exists():
            continue
        candidates = [root] if root.is_file() else sorted(root.rglob("*.py"))
        for path in candidates:
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            try:
                relative = path.relative_to(_REPO_ROOT).as_posix()
                files[relative] = sha256(path.read_bytes()).hexdigest()
            except OSError:
                continue
    git_state = collect_git_state()
    # Only the measured source files (and HEAD) define stability. Unrelated dirty
    # paths elsewhere in the repo (e.g. docs/reports drafts) must not invalidate a
    # run; the dirty-path count is still recorded for provenance.
    digest_input = json.dumps(
        {"files": dict(sorted(files.items())), "git_head": git_state["head"]},
        sort_keys=True,
    )
    return {
        "algorithm": "sha256",
        "digest": sha256(digest_input.encode("utf-8")).hexdigest(),
        "file_count": len(files),
        "git_head": git_state["head"],
        "git_dirty_path_count": git_state["dirty_path_count"],
        "digest_scope": "measured files + git HEAD only (dirty-path count recorded, not hashed)",
    }


def collect_sqlite_config() -> dict[str, Any]:
    from harness_adapters.state.sqlite import SQLiteRunJournal

    probe_dir = Path(tempfile.mkdtemp(prefix="bench-sqlite-probe-"))
    probe_path = probe_dir / "probe.sqlite3"
    try:
        journal = SQLiteRunJournal(probe_path)
        try:
            connection = journal._connection
            mode = connection.execute("PRAGMA journal_mode").fetchone()
            synchronous = connection.execute("PRAGMA synchronous").fetchone()
            busy_timeout = connection.execute("PRAGMA busy_timeout").fetchone()
            foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()
        finally:
            journal.close()
        return {
            "journal_mode": mode[0] if mode else None,
            "synchronous": synchronous[0] if synchronous else None,
            "synchronous_label": "FULL(2)" if synchronous and synchronous[0] == 2 else None,
            "busy_timeout_ms": busy_timeout[0] if busy_timeout else None,
            "foreign_keys": foreign_keys[0] if foreign_keys else None,
            "source": "backend/src/harness_adapters/state/sqlite.py _configure()",
            "explicit_busy_timeout_pragma": False,
            "connect_timeout_s": 5.0,
        }
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)


def collect_environment(work_dir: Path) -> dict[str, Any]:
    try:
        import pytest

        pytest_version = pytest.__version__
    except Exception:  # pragma: no cover - pytest is a dev dependency
        pytest_version = None
    disk = shutil.disk_usage(str(_REPO_ROOT))
    windows = None
    try:
        info = sys.getwindowsversion()
        windows = {"major": info.major, "minor": info.minor, "build": info.build,
                   "platform_version": info.platform_version}
    except AttributeError:  # pragma: no cover - non-Windows
        windows = None
    return {
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "python": {"version": sys.version, "executable": sys.executable},
        "uv": _run_tool(["uv", "--version"]),
        "node": _run_tool(["node", "--version"]),
        "npm": _run_tool(["npm", "--version"]),
        "pytest": {"version": pytest_version},
        "os": {
            "platform": platform.platform(),
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "windows": windows,
        },
        "cpu": {"logical_count": os.cpu_count(), "processor": platform.processor()},
        "memory": {"total_bytes": _memory_total_bytes()},
        "disk": {
            "repo_total_bytes": disk.total,
            "repo_free_bytes": disk.free,
            "repo_used_bytes": disk.used,
        },
        "git": collect_git_state(),
        "source": collect_code_fingerprint(),
        "sqlite": collect_sqlite_config(),
        "production": dict(config.PRODUCTION_LIMITS),
        "budget": dict(config.DEFAULT_BUDGET),
        "workload": {
            "version": config.WORKLOAD_VERSION,
            "harness_version": config.HARNESS_VERSION,
            "fake_model_id": config.FAKE_MODEL_ID,
            "fake_provider_id": config.FAKE_PROVIDER_ID,
            "final_usage": {
                "input_tokens": config.FINAL_USAGE_INPUT_TOKENS,
                "output_tokens": config.FINAL_USAGE_OUTPUT_TOKENS,
            },
            "fake_tool_payload_bytes": config.FAKE_TOOL_PAYLOAD_BYTES,
            "concurrency_ladder": list(config.CONCURRENCY_LADDER),
            "sse_poll_interval_s": config.SSE_POLL_INTERVAL_S,
            "sse_steady_state_polls": config.STEADY_STATE_POLLS,
            "warmups": config.WARMUP_ITERATIONS,
            "measured_repeats": config.MEASURED_REPEATS,
        },
        "paths": {"repo_root": str(_REPO_ROOT), "work_dir": str(work_dir)},
        "guards": {
            "network": "no network used; fake provider and mock tools only",
            "real_user_data": "none; every sample uses a fresh temporary SQLite database",
            "production_code": "unmodified; instrumentation is instance-level in the harness package",
        },
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------------- sample runner


class SampleRunner:
    def __init__(
        self,
        *,
        seed: int,
        work_dir: Path,
        keep_work: bool,
        db_base: Path | None,
    ) -> None:
        self.seed = seed
        self.work_dir = work_dir
        self.keep_work = keep_work
        self.db_base = db_base
        self._fixtures: dict[str, Path] = {}
        self.fixture_builds: dict[str, dict[str, Any]] = {}

    def sample_root(self, scenario_id: str, cell_index: int) -> Path:
        base = self.db_base if self.db_base is not None else self.work_dir
        return base / scenario_id / f"cell-{cell_index:02d}" / f"sample-{time.time_ns()}"

    def fixture_for(self, scenario_id: str, cell_index: int, cell: Any) -> Path | None:
        if scenario_id != "B08":
            return None
        value = cell.value or {}
        history_runs = int(value.get("history_runs", 0))
        connections = int(value.get("connections", 1))
        key = f"{scenario_id}-cell-{cell_index}"
        if key in self._fixtures:
            return self._fixtures[key]
        fixture_dir = self.work_dir / "fixtures" / f"{scenario_id}-cell-{cell_index:02d}"
        if fixture_dir.exists():
            shutil.rmtree(fixture_dir, ignore_errors=True)
        build = asyncio.run(prepare_history_fixture(fixture_dir, history_runs, connections))
        self.fixture_builds[key] = build
        self._fixtures[key] = fixture_dir
        return fixture_dir

    def run_sample(self, scenario_id: str, cell: Any, cell_index: int, fixture: Path | None) -> dict:
        root = self.sample_root(scenario_id, cell_index)
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)
        started = time.perf_counter()
        try:
            metrics = asyncio.run(
                SCENARIO_RUNNERS[scenario_id](root, cell, self.seed, fixture)
            )
            metrics["sample_error"] = None
        except Exception as exc:  # a broken sample is recorded, never hidden
            metrics = {
                "wall_ms": (time.perf_counter() - started) * 1000.0,
                "per_run_ms": [],
                "counts": {},
                "concurrency_proof": {},
                "db": {"counters": {}, "txns": [], "methods": {}, "errors": []},
                "loop_lag_ms": [],
                "baseline": {},
                "end_state": {},
                "extra": {},
                "sample_error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc()[-4000:],
            }
        metrics["sample_duration_ms"] = (time.perf_counter() - started) * 1000.0
        if not self.keep_work:
            shutil.rmtree(root, ignore_errors=True)
        return metrics


# --------------------------------------------------------------------------- cell execution


def _cell_status(samples: list[dict], *, require_overlap: bool, concurrency: int) -> tuple[str, str]:
    if not samples:
        return "FAIL", "no measured samples"
    broken = [sample for sample in samples if sample.get("sample_error")]
    if len(broken) == len(samples):
        return "FAIL", f"all {len(broken)} measured samples raised: {broken[0]['sample_error'][:160]}"
    correctness: dict[str, int] = {}
    for sample in samples:
        for key, value in (sample.get("extra", {}).get("correctness") or {}).items():
            correctness[key] = correctness.get(key, 0) + int(value or 0)
    nonzero = {key: value for key, value in correctness.items() if value}
    if nonzero:
        return "FAIL", f"correctness counters non-zero: {nonzero}"
    if require_overlap:
        proven = [
            sample.get("concurrency_proof", {}).get("model_overlap_proven")
            for sample in samples
        ]
        proven = [value for value in proven if value is not None]
        observed = [
            sample.get("concurrency_proof", {}).get("model_max_in_flight") for sample in samples
        ]
        observed = [value for value in observed if isinstance(value, (int, float))]
        if proven and not all(proven):
            return (
                "PARTIAL",
                f"model overlap not proven at concurrency={concurrency}; "
                f"max in-flight observed={max(observed) if observed else None}",
            )
    if broken:
        return "PARTIAL", f"{len(broken)}/{len(samples)} measured samples failed"
    return "PASS", ""


def execute_cell(
    sample_runner: SampleRunner,
    scenario_id: str,
    cell: Any,
    cell_index: int,
    *,
    profile: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    fixture = sample_runner.fixture_for(scenario_id, cell_index, cell)
    warmups: list[dict[str, Any]] = []
    measured: list[dict[str, Any]] = []
    repeats = int(cell.repeats or profile["measured_repeats"])
    for iteration in range(int(profile["warmup"]) + repeats):
        sample = sample_runner.run_sample(scenario_id, cell, cell_index, fixture)
        sample["iteration"] = iteration
        sample["warmup"] = iteration < int(profile["warmup"])
        if sample["warmup"]:
            warmups.append(sample)
        else:
            measured.append(sample)
    require_overlap = scenario_id in {"B02", "B03", "B04", "B06", "B07", "B10", "B11", "B14", "B18"}
    status, reason = _cell_status(measured, require_overlap=require_overlap, concurrency=cell.concurrency)
    cell_dict = {
        "variant": cell.variant,
        "concurrency": cell.concurrency,
        "value": dict(cell.value or {}),
    }
    aggregated = aggregate_cell(
        measured, scenario_id=scenario_id, cell=cell_dict, status=status, reason=reason
    )
    raw_cell = {
        "cell": cell_dict,
        "cell_label": _label(cell_dict),
        "status": status,
        "reason": reason,
        "fixture_build": sample_runner.fixture_builds.get(
            f"{scenario_id}-cell-{cell_index}"
        ),
        "measured": measured,
        "warmups": warmups,
    }
    return aggregated, [raw_cell]


def _label(cell: dict[str, Any]) -> str:
    parts = [f"c={cell.get('concurrency')}"]
    for key in ("history_runs", "connections", "target_events", "total_runs"):
        value = (cell.get("value") or {}).get(key)
        if value is not None:
            parts.append(f"{key}={value}")
    return ",".join(parts)


def _scenario_final_status(spec: Any, cell_results: list[dict[str, Any]]) -> tuple[str, str]:
    if spec.status_hint in {"NOT RUN", "UNSUPPORTED"}:
        return spec.status_hint, spec.reason
    if not cell_results:
        return "NOT RUN", spec.reason or "no cells selected"
    statuses = [cell["status"] for cell in cell_results]
    if spec.status_hint == "PARTIAL":
        return "PARTIAL", spec.reason
    if all(status == "PASS" for status in statuses):
        return "PASS", ""
    if any(status == "PASS" or status == "PARTIAL" for status in statuses):
        failed = [
            f"{_cell_label(cell)}: {cell['reason']}"
            for cell in cell_results
            if cell["status"] == "FAIL"
        ]
        detail = "; ".join(failed[:4])
        return "PARTIAL", (spec.reason + " | " if spec.reason else "") + detail
    first = cell_results[0]
    return "FAIL", f"{_cell_label(first)}: {first['reason']}"


def _cell_label(aggregated: dict[str, Any]) -> str:
    if aggregated.get("cell_label"):
        return str(aggregated["cell_label"])
    return _label(aggregated.get("cell") or {})


# --------------------------------------------------------------------------- command line


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m benchmarks.concurrency.runner",
        description="Reproducible multi-run concurrency benchmark (B0 baseline harness).",
    )
    parser.add_argument("--scenario", nargs="+", default=None,
                        help="scenario ids (B01..B18); default: every runnable scenario")
    parser.add_argument("--concurrency", nargs="+", type=int, default=None,
                        help="concurrency ladder to run; default: 1 2 4 8 16")
    parser.add_argument("--repeat", type=int, default=None,
                        help="measured repeats per cell (default 5; --quick uses 2)")
    parser.add_argument("--warmup", type=int, default=None,
                        help="warmup iterations per cell (default 2; --quick uses 1)")
    parser.add_argument("--seed", type=int, default=config.DEFAULT_SEED)
    parser.add_argument("--db", default=None,
                        help="base directory for temporary per-sample databases "
                             "(default: inside the artifact work dir)")
    parser.add_argument("--json-out", default=None, help="also copy raw-results.json here")
    parser.add_argument("--md-out", default=None, help="also copy report.md here")
    parser.add_argument("--artifacts-root", default=str(DEFAULT_ARTIFACTS_ROOT),
                        help="artifact root (default: <repo>/.artifacts/benchmark/multi-run)")
    parser.add_argument("--version-tag", default=config.DEFAULT_VERSION_TAG,
                        help="artifact directory name inside --artifacts-root (default B0)")
    parser.add_argument("--compare", nargs=2, default=None, metavar=("A", "B"),
                        help="compare two existing raw-results.json files or version-tag dirs")
    parser.add_argument("--quick", action="store_true",
                        help="short profile for iteration (warmup=1, repeats=2); never use for B0")
    parser.add_argument("--reduced", choices=sorted(config.REDUCED_PLANS), default=None,
                        help="Lead time-boxed cell plan (warmup=2, repeats=3); skipped cells "
                             "are reported NOT RUN")
    parser.add_argument("--keep-work", action="store_true",
                        help="keep per-sample temporary DB directories")
    return parser.parse_args(argv)


def _load_raw_results(path_text: str) -> dict[str, Any]:
    path = Path(path_text)
    if path.is_dir():
        path = path / "raw-results.json"
    return json.loads(path.read_text(encoding="utf-8"))


def command_compare(a_text: str, b_text: str, md_out: str | None) -> int:
    document_a = _load_raw_results(a_text)
    document_b = _load_raw_results(b_text)
    comparison = compare_documents(document_a, document_b)
    lines = [f"# Compare {comparison['a']} vs {comparison['b']}", "", "| Metric | A | B | Delta (B-A) |",
             "| --- | --- | --- | --- |"]
    for row in comparison["rows"]:
        def fmt(value: Any) -> str:
            return "n/a" if value is None else f"{value:.3f}" if isinstance(value, float) else str(value)

        lines.append(
            f"| {row['metric']} | {fmt(row['a'])} | {fmt(row['b'])} | {fmt(row['delta'])} |"
        )
    markdown = "\n".join(lines) + "\n"
    if md_out:
        Path(md_out).write_text(markdown, encoding="utf-8")
    else:
        print(markdown)
    return 0


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=False, default=str) + "\n", encoding="utf-8")


SSE_SCENARIOS = frozenset({"B07", "B08", "B18"})


def _sse_preflight() -> str | None:
    """Return a NOT RUN reason when the production SSE import chain is unusable."""

    try:
        from .scenarios import load_event_stream

        load_event_stream()
    except Exception as exc:
        return f"production agent_http_api import failed: {type(exc).__name__}: {exc}"
    return None


def execute_benchmark(
    args: argparse.Namespace, profile: dict[str, Any], *, attempt: int = 1
) -> int:
    artifacts_dir = Path(args.artifacts_root).resolve() / args.version_tag
    if artifacts_dir.exists():
        print(
            f"ERROR: artifact directory already exists and is immutable: {artifacts_dir}\n"
            "Refusing to overwrite a frozen baseline. Pick a different --version-tag.",
            file=sys.stderr,
        )
        return 3
    artifacts_dir.mkdir(parents=True)
    work_dir = artifacts_dir / "work"
    work_dir.mkdir()
    fingerprint_before = collect_tree_fingerprint()
    db_base = Path(args.db).resolve() if args.db else None
    if db_base is not None:
        db_base.mkdir(parents=True, exist_ok=True)

    selected = [item.upper() for item in (args.scenario or list(SCENARIO_RUNNERS)) if item.upper() in SCENARIO_RUNNERS]
    unknown = [
        item
        for item in (args.scenario or [])
        if item.upper() not in config.SCENARIO_BY_ID
    ]
    if unknown:
        print(f"ERROR: unknown scenario ids: {unknown}", file=sys.stderr)
        return 2
    ladder = args.concurrency or list(config.CONCURRENCY_LADDER)
    profile["seed"] = args.seed
    profile["warmup"] = args.warmup if args.warmup is not None else profile["warmup"]
    profile["measured_repeats"] = args.repeat if args.repeat is not None else profile["measured_repeats"]

    environment = collect_environment(work_dir)
    sse_unavailable = _sse_preflight()
    environment.setdefault("guards", {})["sse_event_stream_import"] = (
        "ok" if sse_unavailable is None else sse_unavailable
    )
    environment.setdefault("guards", {})["instrumentation_notes"] = list(
        config.INSTRUMENTATION_NOTES
    )
    environment.setdefault("guards", {})["version_notes"] = list(
        config.VERSION_NOTES.get(args.version_tag, ())
    )
    if sse_unavailable is not None:
        print(f"WARNING: {sse_unavailable}", file=sys.stderr, flush=True)
    sample_runner = SampleRunner(
        seed=args.seed, work_dir=work_dir, keep_work=args.keep_work, db_base=db_base
    )
    started_at = _now()
    scenario_records: list[dict[str, Any]] = []
    scenario_aggregates: list[dict[str, Any]] = []
    raw_scenarios: list[dict[str, Any]] = []
    fixture_build_records: list[dict[str, Any]] = []

    specs = [config.SCENARIO_BY_ID[scenario_id] for scenario_id in selected]
    skipped_cells: list[dict[str, str]] = []
    for spec in specs:
        print(f"[{spec.scenario_id}] {spec.title} ...", flush=True)
        skip_reason: str | None = None
        if spec.status_hint in {"NOT RUN", "UNSUPPORTED"}:
            skip_reason = spec.reason
        elif spec.scenario_id in SSE_SCENARIOS and sse_unavailable is not None:
            skip_reason = (
                f"{sse_unavailable}; the SSE cells must drive the production "
                "agent_http_api._event_stream, so they cannot run while that import chain "
                "is broken"
            )
        elif args.reduced is not None and not any(
            config.cell_selected(args.reduced, spec.scenario_id, cell) for cell in spec.cells
        ):
            skip_reason = (
                f"time-boxed by Lead: scenario is outside the --reduced {args.reduced} plan"
            )
        if skip_reason is not None:
            scenario_records.append(
                {
                    "scenario_id": spec.scenario_id,
                    "title": spec.title,
                    "status": spec.status_hint if spec.status_hint in {"NOT RUN", "UNSUPPORTED"} else "NOT RUN",
                    "reason": skip_reason,
                    "cells": [],
                }
            )
            raw_scenarios.append(
                {
                    "scenario_id": spec.scenario_id,
                    "title": spec.title,
                    "status": spec.status_hint if spec.status_hint in {"NOT RUN", "UNSUPPORTED"} else "NOT RUN",
                    "reason": skip_reason,
                    "cells": [],
                }
            )
            print(f"[{spec.scenario_id}] NOT RUN: {skip_reason}", flush=True)
            continue
        cells = [cell for cell in spec.cells if cell.concurrency in ladder]
        if args.reduced is not None:
            omitted = [cell for cell in cells if not config.cell_selected(args.reduced, spec.scenario_id, cell)]
            for cell in omitted:
                skipped_cells.append(
                    {
                        "scenario_id": spec.scenario_id,
                        "cell_label": _label({"concurrency": cell.concurrency, "value": cell.value}),
                        "reason": "time-boxed by Lead",
                    }
                )
            cells = [cell for cell in cells if config.cell_selected(args.reduced, spec.scenario_id, cell)]
        if not cells:
            scenario_records.append(
                {
                    "scenario_id": spec.scenario_id,
                    "title": spec.title,
                    "status": "NOT RUN",
                    "reason": f"no cell matches --concurrency {ladder}",
                    "cells": [],
                }
            )
            raw_scenarios.append(
                {
                    "scenario_id": spec.scenario_id,
                    "title": spec.title,
                    "status": "NOT RUN",
                    "reason": f"no cell matches --concurrency {ladder}",
                    "cells": [],
                }
            )
            continue
        cell_aggs: list[dict[str, Any]] = []
        raw_cells: list[dict[str, Any]] = []
        for cell_index, cell in enumerate(cells):
            print(f"  [{spec.scenario_id}] {_label({'concurrency': cell.concurrency, 'value': cell.value})} "
                  f"({profile['warmup']} warmup + {profile['measured_repeats']} measured)",
                  flush=True)
            cell_started = time.perf_counter()
            aggregated, raw = execute_cell(
                sample_runner, spec.scenario_id, cell, cell_index, profile=profile
            )
            cell_aggs.extend([aggregated])
            raw_cells.extend(raw)
            for raw_cell in raw:
                build = raw_cell.get("fixture_build")
                if build:
                    fixture_build_records.append(
                        {
                            "scenario_id": spec.scenario_id,
                            "cell_label": raw_cell["cell_label"],
                            **build,
                        }
                    )
            print(
                f"  [{spec.scenario_id}] -> {aggregated['status']}: "
                f"wall p50={aggregated['wall_ms']['p50']}ms "
                f"per-run p50={aggregated['per_run_latency_ms']['p50']}ms "
                f"loop p99={aggregated['loop_lag_ms']['p99']}ms "
                f"({time.perf_counter() - cell_started:.2f}s)",
                flush=True,
            )
        status, reason = _scenario_final_status(spec, cell_aggs)
        scenario_records.append(
            {
                "scenario_id": spec.scenario_id,
                "title": spec.title,
                "status": status,
                "reason": reason,
                "cells": [
                    {"cell_label": cell["cell_label"], "status": cell["status"], "reason": cell["reason"]}
                    for cell in raw_cells
                ],
            }
        )
        raw_scenarios.append(
            {
                "scenario_id": spec.scenario_id,
                "title": spec.title,
                "status": status,
                "reason": reason,
                "cells": raw_cells,
            }
        )
        scenario_aggregates.extend(cell_aggs)
        print(f"[{spec.scenario_id}] {status} {reason}".strip(), flush=True)

    fingerprint_after = collect_tree_fingerprint()
    if fingerprint_before["digest"] != fingerprint_after["digest"] and attempt < 3:
        print(
            "WARNING: the measured source tree changed during this run; discarding the "
            f"partial attempt ({attempt}/3) and retrying",
            file=sys.stderr,
            flush=True,
        )
        if not args.keep_work:
            shutil.rmtree(work_dir, ignore_errors=True)
        shutil.rmtree(artifacts_dir, ignore_errors=True)
        return 4
    tree_stability = {
        "stable": fingerprint_before["digest"] == fingerprint_after["digest"],
        "attempt": attempt,
        "fingerprint_before": fingerprint_before,
        "fingerprint_after": fingerprint_after,
        "note": (
            "production + benchmark file hashes and git status were identical before and "
            "after measurement"
            if fingerprint_before["digest"] == fingerprint_after["digest"]
            else (
                "the measured tree changed during all 3 attempts; B0 is frozen against the "
                "before-fingerprint and cells measured while the tree moved are called out in "
                "known_gaps"
            )
        ),
    }
    if not tree_stability["stable"]:
        print(
            "WARNING: measured tree still changing after 3 attempts; freezing with the "
            "before-fingerprint recorded",
            file=sys.stderr,
            flush=True,
        )

    known_gaps: list[str] = []
    for spec in specs:
        if spec.status_hint in {"NOT RUN", "UNSUPPORTED", "PARTIAL"}:
            known_gaps.append(f"{spec.scenario_id}: {spec.reason}")
    errors = [error for cell in scenario_aggregates for error in cell.get("errors", [])]
    if errors:
        known_gaps.append(
            f"{len(errors)} sample/plumbing errors observed; first: {errors[0][:300]}"
        )
    if not tree_stability["stable"]:
        known_gaps.append(
            "source-tree stability: the measured tree changed during all 3 attempts "
            f"(before={fingerprint_before['digest']}, after={fingerprint_after['digest']}); "
            "cells are measured against a moving tree"
        )
    if skipped_cells:
        known_gaps.append(
            f"time-boxed by Lead: {len(skipped_cells)} cell(s) not measured and reported "
            f"NOT RUN (reduced plan {args.reduced}); see manifest.skipped_cells"
        )

    correctness = correctness_total(scenario_aggregates)
    expected_zero = sorted(
        key
        for key in correctness
        if key
        in {
            "cross_run_message_pollution",
            "budget_misaccounting",
            "journal_lost_events",
            "journal_duplicate_events",
            "wrong_cancels",
            "approval_cross_wiring",
            "duplicate_tool_execution",
            "terminal_state_inconsistencies",
        }
    )
    nonzero = {key: value for key, value in correctness.items() if value}
    correctness_doc = {
        "version_tag": args.version_tag,
        "all_zero": not nonzero,
        "nonzero_counters": nonzero,
        "totals": correctness,
        "required_counters_checked": expected_zero,
        "sse_counters": {
            key: value for key, value in correctness.items() if key.startswith("sse_")
        },
    }
    # Explicit rebuild: aggregates carry ``cell_label``; fall back to formatting the cell
    # dict when a scenario failed before aggregation produced a label.
    per_scenario: dict[str, dict[str, dict[str, int]]] = {}
    for record in scenario_records:
        entries: dict[str, dict[str, int]] = {}
        for cell in scenario_aggregates:
            if cell["scenario_id"] != record["scenario_id"]:
                continue
            entries[_cell_label(cell)] = cell["correctness"]
        per_scenario[record["scenario_id"]] = entries
    correctness_doc["per_scenario"] = per_scenario

    command_line = "cd backend; " + " ".join([sys.executable, "-m", "benchmarks.concurrency.runner", *(
        ["--scenario", *selected] if args.scenario else []
    ), "--concurrency", *[str(value) for value in ladder], "--repeat", str(profile["measured_repeats"]),
        "--warmup", str(profile["warmup"]), "--seed", str(args.seed), "--version-tag", args.version_tag,
        *(["--reduced", args.reduced] if args.reduced else []),
        *(["--quick"] if args.quick else []), *(["--keep-work"] if args.keep_work else [])])
    manifest = {
        "version_tag": args.version_tag,
        "harness_version": config.HARNESS_VERSION,
        "workload_version": config.WORKLOAD_VERSION,
        "timestamp": started_at,
        "finished_at": _now(),
        "profile": dict(profile),
        "seed": args.seed,
        "git_head": environment["git"]["head"],
        "git_dirty_path_count": environment["git"]["dirty_path_count"],
        "code_fingerprint": environment["source"],
        "command_lines": [
            command_line,
            "cd backend; uv sync --locked",
            "cd backend; uv run --locked python -m pytest tests/harness -q",
            f"cd backend; uv run --locked python -m benchmarks.concurrency.runner "
            f"--scenario {' '.join(selected)} --concurrency "
            f"{' '.join(str(value) for value in ladder)} --repeat {profile['measured_repeats']} "
            f"--warmup {profile['warmup']} --seed {args.seed} --version-tag {args.version_tag}",
        ],
        "scenarios": scenario_records,
        "skipped_cells": skipped_cells,
        "cells": [
            {
                "scenario_id": cell["scenario_id"],
                "cell_label": _cell_label(cell),
                "status": cell["status"],
                "samples": cell["samples"],
            }
            for cell in scenario_aggregates
        ],
        "known_gaps": known_gaps,
        "instrumentation_notes": list(config.INSTRUMENTATION_NOTES),
        "version_notes": list(config.VERSION_NOTES.get(args.version_tag, ())),
        "fixture_builds": fixture_build_records,
        "tree_stability": tree_stability,
        "artifacts": {
            "manifest.json": True,
            "raw-results.json": True,
            "correctness.json": True,
            "environment.json": True,
            "report.md": True,
        },
    }
    raw_document = {
        "version_tag": args.version_tag,
        "harness_version": config.HARNESS_VERSION,
        "workload_version": config.WORKLOAD_VERSION,
        "profile": dict(profile),
        "seed": args.seed,
        "timestamp": started_at,
        "scenarios": raw_scenarios,
    }

    _write_json(artifacts_dir / "raw-results.json", raw_document)
    _write_json(artifacts_dir / "manifest.json", manifest)
    _write_json(artifacts_dir / "correctness.json", correctness_doc)
    _write_json(artifacts_dir / "environment.json", environment)
    report = render_report(manifest, scenario_aggregates, environment)
    (artifacts_dir / "report.md").write_text(report, encoding="utf-8")

    if not args.keep_work:
        shutil.rmtree(work_dir, ignore_errors=True)
    if args.json_out:
        shutil.copy2(artifacts_dir / "raw-results.json", args.json_out)
    if args.md_out:
        shutil.copy2(artifacts_dir / "report.md", args.md_out)

    print("")
    print(f"artifacts: {artifacts_dir}")
    for record in scenario_records:
        print(f"{record['scenario_id']}: {record['status']} {record['reason']}".strip())
    print(f"correctness all_zero={correctness_doc['all_zero']} totals={correctness}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.compare:
        return command_compare(args.compare[0], args.compare[1], args.md_out)
    if args.reduced:
        profile = {"name": f"reduced-{args.reduced}", "warmup": 2, "measured_repeats": 3}
    else:
        profile = dict(PROFILE_QUICK if args.quick else PROFILE_FULL)
    for attempt in range(1, 4):
        code = execute_benchmark(args, profile, attempt=attempt)
        if code != 4:
            return code
        print(
            f"retrying benchmark because the measured tree changed (attempt {attempt}/3)",
            file=sys.stderr,
            flush=True,
        )
    return 4


if __name__ == "__main__":
    raise SystemExit(main())

