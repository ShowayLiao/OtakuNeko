"""Print the Token Usage / cache metrics of one context-benchmark run.

Usage (from repo root, or through benchmarks\\show-usage.cmd):
    python benchmarks/show_usage.py                  # latest run under benchmarks/<suite>/runs
    python benchmarks/show_usage.py <run_id>         # specific run id (prefix match allowed)
    python benchmarks/show_usage.py --run <run_id>   # same, explicit flag

ASCII labels on purpose: Windows consoles default to a legacy code page.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BENCHMARKS_ROOT = REPO_ROOT / "benchmarks"


def _runs_roots() -> list[Path]:
    """Every <dataset>/runs directory (cache-v1, cache-v2, ...), oldest first."""
    if not BENCHMARKS_ROOT.is_dir():
        return []
    return sorted(path for path in BENCHMARKS_ROOT.glob("*/runs") if path.is_dir())


def _hex(value: Any) -> str:
    return str(value) if value is not None else "n/a"


def _number(value: Any) -> str:
    return "n/a" if value is None else str(value)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def resolve_run_dir(value: str | None) -> Path:
    roots = _runs_roots()
    if not roots:
        raise SystemExit(f"no benchmarks/*/runs directory under {BENCHMARKS_ROOT}")
    if not value:
        runs = sorted(p for root in roots for p in root.iterdir() if p.is_dir())
        if not runs:
            raise SystemExit(f"no archived runs under {', '.join(str(root) for root in roots)}")
        return runs[-1]
    candidate = Path(value)
    if candidate.is_dir():
        return candidate.resolve()
    matches: list[Path] = []
    for root in roots:
        named = root / value
        if named.is_dir():
            return named
        matches.extend(p for p in root.iterdir() if p.is_dir() and value.lower() in p.name.lower())
    if not matches:
        raise SystemExit(f"run not found: {value} (looked under {', '.join(str(r) for r in roots)})")
    return sorted(matches)[-1]


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int(value)


def _sum_calls(calls: list[Any]) -> dict[str, Any]:
    total: dict[str, Any] = {
        "calls": 0,
        "input": 0,
        "output": 0,
        "cache_read": 0,
        "cache_miss": 0,
        "known_input": 0,
        "known_read": 0,
        "provider_hit": 0,
        "provider_miss": 0,
        "provider_seen": False,
    }
    for call in calls:
        if not isinstance(call, dict):
            continue
        total["calls"] += 1
        usage = call.get("usage")
        raw = usage.get("raw") if isinstance(usage, dict) else None
        if not isinstance(raw, dict):
            continue
        value = _as_int(raw.get("input_tokens"))
        if value is not None:
            total["input"] += value
            total["known_input"] += 1
        value = _as_int(raw.get("output_tokens"))
        if value is not None:
            total["output"] += value
        value = _as_int(raw.get("cache_read_tokens"))
        if value is not None:
            total["cache_read"] += value
            total["known_read"] += 1
        value = _as_int(raw.get("cache_miss_tokens"))
        if value is not None:
            total["cache_miss"] += value
        provider = raw.get("provider_usage")
        if isinstance(provider, dict):
            total["provider_seen"] = True
            hit = _as_int(provider.get("prompt_cache_hit_tokens"))
            miss = _as_int(provider.get("prompt_cache_miss_tokens"))
            if hit is not None:
                total["provider_hit"] += hit
            if miss is not None:
                total["provider_miss"] += miss
    return total


def format_ratio(total: dict[str, Any]) -> str:
    if total["input"] <= 0 or total["known_input"] == 0:
        return "n/a"
    ratio = 100.0 * total["cache_read"] / total["input"]
    text = f"{ratio:.1f}%"
    if total["known_read"] < total["known_input"]:
        text += " (partial)"
    return text


def case_line(case: dict[str, Any]) -> str:
    calls = [call for call in (case.get("calls") or []) if isinstance(call, dict)]
    total = _sum_calls(calls)
    case_id = str(case.get("case_id"))[:18]
    status = str(case.get("status"))
    return (
        f"  {case_id:<18} {status:<7} calls={total['calls']:<3} "
        f"input={_number(total['input'] if total['known_input'] else None):<7} "
        f"out={_number(total['output'] if total['calls'] else None):<5} "
        f"cache_read={_number(total['cache_read'] if total['known_read'] else None):<7} "
        f"hit={format_ratio(total)}"
    )


def failure_line(case: dict[str, Any]) -> str | None:
    if str(case.get("status")) not in ("FAIL", "ERROR"):
        return None
    calls = [call for call in (case.get("calls") or []) if isinstance(call, dict)]
    last = calls[-1] if calls else {}
    parts = [
        f"task_success={case.get('task_success')}",
        f"disposition={case.get('final_disposition')}",
    ]
    if last:
        parts.append(f"decision={last.get('decision_kind')}")
        parts.append(f"finish={last.get('finish_reason')}")
        if last.get("error_code"):
            parts.append(f"error={last.get('error_code')}")
    return "      -> failed: " + "  ".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", nargs="?", default=None, help="run id or directory")
    parser.add_argument("--run", dest="run_flag", default=None, help="run id or directory")
    parser.add_argument("--suite", default=None, help="suite directory name (auto-detected)")
    args = parser.parse_args()
    run_dir = resolve_run_dir(args.run_flag or args.run)
    if args.suite:
        suite_dir = run_dir / args.suite
    else:
        candidates = sorted(
            child
            for child in run_dir.iterdir()
            if child.is_dir() and (child / "context-report.json").is_file()
        )
        if not candidates:
            raise SystemExit(f"no <suite>/context-report.json under {run_dir}")
        suite_dir = candidates[0]
    report_path = suite_dir / "context-report.json"
    if not report_path.is_file():
        raise SystemExit(f"no context-report.json under {suite_dir}")

    report = read_json(report_path)
    manifest = report.get("manifest") or {}
    source = manifest.get("source") or {}
    print(f"run:     {run_dir.name}")
    print(
        f"mode:    {report.get('mode')}    profile: {report.get('profile')}"
        f"    suite: {report.get('suite_id')}"
    )
    print(f"commit:  {_hex(source.get('git_commit'))}    dirty: {source.get('worktree_dirty')}")
    gate_path = run_dir / "gate.json"
    if gate_path.is_file():
        gate = read_json(gate_path)
        verdict = "PASS" if gate.get("passed") is True else "FAIL"
        checks = gate.get("checks") or []
        print(f"gate:    {verdict} ({len(checks)} checks; see gate.json)")
        for name, category in (gate.get("gates") or {}).items():
            if isinstance(category, dict):
                print(f"         - {name}: {category.get('status')}")
    else:
        print("gate:    n/a (gate not evaluated for this run)")
    print()

    cases = [case for case in (report.get("cases") or []) if isinstance(case, dict)]
    print("cases:")
    for case in cases:
        print(case_line(case))
        detail = failure_line(case)
        if detail:
            print(detail)

    all_calls: list[Any] = []
    for case in cases:
        all_calls.extend(call for call in (case.get("calls") or []) if isinstance(call, dict))
    total = _sum_calls(all_calls)
    aggregates = report.get("aggregates") or {}
    print()
    print("totals:")
    print(
        f"  attempts(calls): {total['calls']}    "
        f"input: {_number(total['input'] if total['known_input'] else None)}    "
        f"output: {_number(total['output'] if total['calls'] else None)}"
    )
    print(f"  cache_read: {_number(total['cache_read'] if total['known_read'] else None)}    "
          f"cache_miss: {_number(total['cache_miss'] if total['cache_miss'] else None)}")
    print(f"  weighted cache hit: {format_ratio(total)}   (sum cache_read / sum input)")
    if total["provider_seen"]:
        print(f"  provider raw: hit={total['provider_hit']} miss={total['provider_miss']}")
    print()
    print("aggregates:")
    for label, key in (
        ("estimated input tokens", "estimated_input_tokens"),
        ("latency p50/p95 (ms)", "latency_p50_ms"),
        ("first token p50/p95 (ms)", "first_token_latency_p50_ms"),
        ("provider cache hit ratio", "provider_cache_hit_ratio"),
        ("prefix diagnostic calls", "prefix_diagnostic_calls"),
        ("compaction events", "compaction_events"),
    ):
        value = aggregates.get(key)
        if key == "latency_p50_ms":
            value = (aggregates.get("latency_p50_ms"), aggregates.get("latency_p95_ms"))
        if key == "first_token_latency_p50_ms":
            value = (
                aggregates.get("first_token_latency_p50_ms"),
                aggregates.get("first_token_latency_p95_ms"),
            )
        if key == "provider_cache_hit_ratio" and value is not None:
            value = f"{value:.3f}"
        print(f"  {label}: {value if value is not None else '-'}")
    stages = report.get("aggregates_by_stage") or {}
    for stage in ("measurement", "warmup", "total"):
        payload = stages.get(stage)
        if isinstance(payload, dict):
            print(
                f"  stage {stage}: attempts={payload.get('attempts')} "
                f"input={payload.get('total_input_tokens')} "
                f"hit={payload.get('cache_read_ratio')}"
            )
    print()

    print(f"files (run root: {run_dir}):")
    print(f"  report md : {suite_dir / 'context-report.md'}")
    print(f"  report js : {report_path}")
    for child in sorted(p for p in suite_dir.iterdir() if p.is_dir()):
        calls = child / "calls.jsonl"
        if calls.is_file():
            print(f"  calls     : {calls}")
            replay = child / "replay.jsonl"
            if replay.is_file():
                print(f"  replay    : {replay}")
    print()
    print("hint: open the .md files for a readable table; calls.jsonl is one JSON per call.")
    print("tip : the first call on a fresh prefix usually reports cache_read=0; the repeat call is the hit.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
