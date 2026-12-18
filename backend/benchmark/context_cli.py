"""``evaluate.py context`` - context-engineering benchmark CLI.

Subcommands implemented here:

* ``list``     - enumerate the context-v1 dataset cases, profiles and fixtures;
* ``doctor``   - check fixture/dataset digests, assembly reachability, capture
  capability, live authorization and budget configuration without running a
  single model call;
* ``run``      - execute the context suite (Offline / Replay) through the
  production Runtime/ContextBuilder path and write the JSON report, the
  per-call JSONL, the Context Diff and the Markdown summary;
* ``baseline`` - run the suite (or publish an existing archive bundle) as a
  content-addressed baseline; identical content is idempotent and existing
  baselines are never overwritten;
* ``compare``  - compare a current suite archive against a published baseline;
  the manifest compatibility check runs first and mismatched fields must be
  declared with ``--vary``;
* ``evaluate`` - read a report and enforce correctness/completion/usage
  coverage thresholds without issuing a single model call.

Exit codes follow the existing benchmark CLI: ``0`` completed, ``1`` at least
one case FAIL/ERROR (or an incompatible/regressing comparison / failed
threshold), ``2`` invalid configuration or an authorization gate.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from benchmark.baselines import (
    DEFAULT_BASELINES_ROOT,
    BaselineError,
    compare_baseline,
    load_context_report,
    publish_baseline,
    render_comparison_markdown,
    resolve_baseline,
)
from benchmark.context_runner import (
    CONTEXT_REPORT_JSON,
    CONTEXT_REPORT_MARKDOWN,
    ContextBenchmarkError,
)
from benchmark.context_scenario import CONTEXT_FIXTURE_CATALOG, CONTEXT_FIXTURE_CATALOG_VERSION
from benchmark.contracts import (
    BudgetLimits,
    ExecutionMode,
    ResultStatus,
    SuiteKind,
    to_jsonable,
)
from benchmark.datasets import (
    SUITES_ROOT,
    ContextDataset,
    SuiteManifest,
    canonical_digest,
    load_suite_manifest,
)
from benchmark.provenance import BENCHMARK_VERSION
from benchmark.replay_map import (
    LocalReplayMapError,
    is_local_replay_map_path,
    load_local_replay_map,
)
from benchmark.runner import DEFAULT_ARTIFACTS_ROOT, RunOptions, run_benchmark

DEFAULT_SUITE = "context-v1"
DEFAULT_PROFILE = "standard"
LIVE_ENV_PREFIX = "HARNESS_MODEL_"
FAILURE_STATUSES = frozenset(
    {
        ResultStatus.FAIL,
        ResultStatus.ERROR,
        ResultStatus.BUDGET_EXHAUSTED,
    }
)


class ContextCliError(ValueError):
    """Invalid CLI configuration; reported as a JSON error with exit code 2."""


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def build_context_parser(
    parser: argparse.ArgumentParser | None = None,
) -> tuple[argparse.ArgumentParser, argparse._SubParsersAction]:
    """Build the ``context`` parser and return it with the subparser action.

    The subparser handle is returned so the P3 tooling can append
    ``baseline|compare|evaluate`` without changing the P2 command layout.
    """

    if parser is None:
        parser = argparse.ArgumentParser(
            prog="evaluate.py context",
            description="Context-engineering benchmark (production-path execution).",
        )
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser(
        "list", help="list context benchmark cases, profiles and fixtures"
    )
    list_parser.add_argument("--suite", default=DEFAULT_SUITE, help="suite id")
    list_parser.add_argument("--profile", default=None, help="case profile (default: all)")

    doctor_parser = subparsers.add_parser(
        "doctor", help="check dataset/assemblies/authorization/budget without running"
    )
    doctor_parser.add_argument("--suite", default=DEFAULT_SUITE, help="suite id")
    doctor_parser.add_argument("--mode", choices=("offline", "replay", "live"), default="offline")
    doctor_parser.add_argument("--allow-live", action="store_true")
    doctor_parser.add_argument("--allow-paid", action="store_true")
    doctor_parser.add_argument("--max-cases", type=int, default=None)
    doctor_parser.add_argument("--max-cost-usd", type=float, default=None)
    doctor_parser.add_argument("--max-output-tokens", type=int, default=None)
    doctor_parser.add_argument("--max-total-tokens", type=int, default=None)

    run_parser = subparsers.add_parser(
        "run", help="run the context suite and write the report bundle"
    )
    _add_run_arguments(run_parser, dry_run=True)

    baseline_parser = subparsers.add_parser(
        "baseline", help="publish a content-addressed baseline (runs the suite by default)"
    )
    _add_run_arguments(baseline_parser, dry_run=False)
    baseline_parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="publish an existing suite archive instead of running the suite",
    )
    baseline_parser.add_argument(
        "--baselines-root",
        type=Path,
        default=DEFAULT_BASELINES_ROOT,
        help="content-addressed baseline root",
    )
    baseline_parser.add_argument(
        "--label",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="baseline label (repeatable)",
    )
    baseline_parser.add_argument(
        "--allow-incomplete",
        action="store_true",
        help="publish even when cases FAIL/ERROR/NOT RUN (not for CI)",
    )

    compare_parser = subparsers.add_parser(
        "compare", help="compare a current archive against a published baseline"
    )
    compare_parser.add_argument("--baseline", required=True, help="baseline id or directory")
    compare_parser.add_argument(
        "--candidate", type=Path, required=True, help="current report/run/suite archive path"
    )
    compare_parser.add_argument("--baselines-root", type=Path, default=DEFAULT_BASELINES_ROOT)
    compare_parser.add_argument(
        "--vary",
        action="append",
        default=[],
        metavar="FIELD",
        help="declared manifest field that may differ (repeatable, dotted prefix allowed)",
    )
    compare_parser.add_argument("--note", action="append", default=[], help="comparison note")
    compare_parser.add_argument(
        "--output-dir", type=Path, default=None, help="write comparison.json/.md here"
    )

    evaluate_parser = subparsers.add_parser(
        "evaluate", help="enforce correctness/completion/coverage thresholds on a report"
    )
    evaluate_parser.add_argument("--report", type=Path, required=True)
    evaluate_parser.add_argument("--min-pass-rate", type=float, default=1.0)
    evaluate_parser.add_argument("--min-completion", type=float, default=1.0)
    evaluate_parser.add_argument(
        "--max-failing-cases",
        type=int,
        default=0,
        help="permitted FAIL/ERROR/NOT RUN case count",
    )
    evaluate_parser.add_argument("--min-usage-coverage", type=float, default=0.0)
    evaluate_parser.add_argument(
        "--require-request-evidence",
        action="store_true",
        help="require request evidence on every attempt (live/replay only)",
    )
    evaluate_parser.add_argument(
        "--gate",
        type=Path,
        default=None,
        help="gate.json with offline_deterministic/live_paid/baseline_compare thresholds",
    )
    evaluate_parser.add_argument(
        "--baseline",
        default=None,
        help="baseline id or directory for the baseline_compare gate",
    )
    evaluate_parser.add_argument(
        "--baselines-root",
        type=Path,
        default=DEFAULT_BASELINES_ROOT,
        help="root directory containing published baselines",
    )
    return parser, subparsers


def _add_run_arguments(parser: argparse.ArgumentParser, *, dry_run: bool) -> None:
    parser.add_argument("--suite", default=DEFAULT_SUITE, help="suite id")
    parser.add_argument("--profile", default=DEFAULT_PROFILE, help="case profile")
    parser.add_argument("--case", action="append", default=[], help="case id (repeatable)")
    parser.add_argument(
        "--mode",
        choices=("offline", "replay", "live"),
        default="offline",
        help="offline=scripted model, replay=recorded exchanges, live=paid provider",
    )
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--warmup", type=int, default=0, help="live-only warmup requests")
    parser.add_argument(
        "--request-interval-ms", type=int, default=0, help="live-only request pacing"
    )
    parser.add_argument("--max-output-tokens", type=int, default=None)
    parser.add_argument("--max-total-tokens", type=int, default=None)
    parser.add_argument("--max-model-calls", type=int, default=None)
    parser.add_argument("--max-cost-usd", type=float, default=None)
    parser.add_argument("--max-cases", type=int, default=None)
    parser.add_argument("--max-total-seconds", type=float, default=None)
    parser.add_argument("--per-case-max-steps", type=int, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    if dry_run:
        parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--allow-paid", action="store_true")
    parser.add_argument(
        "--replay-source",
        type=Path,
        default=None,
        help=(
            "existing run/suite archive whose replay.jsonl is replayed, or an explicit "
            "local replay map JSON file (requires --mode replay); rows are matched by "
            "baseline/case ids"
        ),
    )
    parser.add_argument(
        "--replay-baseline",
        default=None,
        help=(
            "baseline id selecting entries in an explicit local replay map JSON file "
            "(requires --mode replay and --replay-source <local-replay-map.json>; "
            "placeholder <baseline-id>)"
        ),
    )


def _parser() -> argparse.ArgumentParser:
    return build_context_parser()[0]


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _load_context_suite(suite_id: str) -> SuiteManifest:
    suite_path = Path(suite_id)
    if not suite_path.suffix:
        suite_path = SUITES_ROOT / suite_id / "suite.json"
    if not suite_path.exists():
        raise ContextCliError(f"context suite not found: {suite_path}")
    manifest = load_suite_manifest(suite_path)
    if manifest.kind is not SuiteKind.CONTEXT:
        raise ContextCliError(
            f"suite {manifest.suite_id!r} has kind {manifest.kind.value!r}, expected 'context'"
        )
    if manifest.context_dataset is None:
        raise ContextCliError(f"context suite {manifest.suite_id!r} has no 2.1 dataset")
    return manifest


RUN_INDEX_FILENAME = "index.md"


def _index_text(value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return "—"


def _index_cache_hit(aggregates: Mapping[str, Any]) -> str:
    ratio = aggregates.get("cache_read_ratio")
    if isinstance(ratio, (int, float)) and not isinstance(ratio, bool):
        return f"{ratio * 100:.1f}%"
    return "—"


def _write_run_index(output_dir: Path) -> Path:
    """Write ``index.md`` summarizing the context runs archived in ``output_dir``."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    rows: list[str] = []
    run_dirs = sorted(
        (item for item in output_dir.iterdir() if item.is_dir()),
        key=lambda item: item.name,
        reverse=True,
    )
    for run_dir in run_dirs:
        context_reports = sorted(run_dir.glob("*/context-report.json"))
        if not context_reports:
            continue
        context_report = context_reports[0]
        try:
            payload = json.loads(context_report.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, Mapping):
            continue
        manifest_payload = payload.get("manifest")
        manifest = manifest_payload if isinstance(manifest_payload, Mapping) else {}
        aggregates_payload = payload.get("aggregates")
        aggregates = aggregates_payload if isinstance(aggregates_payload, Mapping) else {}
        harness_payload = manifest.get("harness")
        harness = harness_payload if isinstance(harness_payload, Mapping) else {}
        total = aggregates.get("case_count")
        passed = aggregates.get("passed_cases")
        failing = 0
        for key in ("failed_cases", "error_cases", "not_run_cases"):
            value = aggregates.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                failing += value
        if isinstance(total, int) and isinstance(passed, int) and not isinstance(total, bool):
            verdict = "PASS" if passed == total and failing == 0 else "FAIL"
            cases_text = f"{passed}/{total}"
        else:
            verdict = "?"
            cases_text = "—"
        report_target = run_dir / "report.md"
        if not report_target.is_file():
            report_target = context_report
        try:
            link = os.path.relpath(report_target, output_dir).replace("\\", "/")
        except ValueError:  # pragma: no cover - different drives on Windows
            link = str(report_target)
        mode = manifest.get("mode") or manifest.get("execution_mode") or "—"
        profile = payload.get("profile") or harness.get("profile") or "—"
        rows.append(
            "| {run} | {mode} | {profile} | {suite} | {verdict} | {cases} | {input_tokens} "
            "| {cache_read} | {cache_hit} | [report]({link}) |".format(
                run=run_dir.name,
                mode=mode,
                profile=profile,
                suite=context_report.parent.name,
                verdict=verdict,
                cases=cases_text,
                input_tokens=_index_text(aggregates.get("total_input_tokens")),
                cache_read=_index_text(aggregates.get("total_cache_read_tokens")),
                cache_hit=_index_cache_hit(aggregates),
                link=link,
            )
        )
    lines = [
        "# Context benchmark runs",
        "",
        "Auto-generated by `evaluate.py context run`; newest first.",
        "",
    ]
    if rows:
        lines.extend(
            [
                "| Run | Mode | Profile | Suite | Result | Cases | Input tokens | Cache read "
                "| Cache hit | Report |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        lines.extend(rows)
    else:
        lines.append("_No archived runs yet._")
    lines.append("")
    index_path = output_dir / RUN_INDEX_FILENAME
    index_path.write_text("\n".join(lines), encoding="utf-8")
    return index_path


def _profiles_payload(dataset: ContextDataset) -> dict[str, Any]:
    """Profile membership plus static token estimates (no model call required)."""

    payload: dict[str, Any] = {}
    for name in sorted(dataset.profiles):
        selected = dataset.profile_cases(name)
        estimated_calls = 0
        input_tokens = 0
        output_tokens = 0
        usage_known = True
        for case in selected:
            for turn in case.model.turns:
                estimated_calls += 1
                usage = getattr(turn, "usage", None)
                if (
                    usage is None
                    or getattr(usage, "input_tokens", None) is None
                    or getattr(usage, "output_tokens", None) is None
                ):
                    usage_known = False
                    continue
                input_tokens += int(usage.input_tokens)
                output_tokens += int(usage.output_tokens)
        payload[name] = {
            "case_ids": [case.case_id for case in selected],
            "budget": dataset.profile_budget(name),
            "estimated_model_calls": estimated_calls,
            "estimated_input_tokens": input_tokens if usage_known else None,
            "estimated_output_tokens": output_tokens if usage_known else None,
            "estimate_source": "scripted_usage" if usage_known else None,
        }
    return payload


def _dataset_payload(dataset: ContextDataset) -> dict[str, Any]:
    return {
        "dataset_id": dataset.dataset_id,
        "version": dataset.version,
        "schema_version": dataset.schema_version,
        "sha256": dataset.sha256,
        "path": str(dataset.path),
        "fixture_catalog_version": CONTEXT_FIXTURE_CATALOG_VERSION,
        "fixture_sha256": dict(dataset.fixture_sha256),
        "case_count": dataset.case_count,
        "profiles": _profiles_payload(dataset),
    }


def _case_payload(case: Any) -> dict[str, Any]:
    model_turns = getattr(case.model, "turns", ())
    context = case.context
    return {
        "case_id": case.case_id,
        "title": case.title,
        "tags": list(case.tags),
        "turns": len(case.user_turns),
        "turn_ids": ([turn.turn_id for turn in case.turn_specs] if case.turn_specs else []),
        "expected_model_calls": len(model_turns),
        "model_provider": case.model.provider_id,
        "model_id": case.model.model_id,
        "expected_tools": list(context.expected_tools) if context else [],
        "summary_mode": context.summary_mode if context else None,
        "host_hooks": context.host_hooks if context else None,
        "expect_compaction": context.expect_compaction if context else False,
        "expect_pressure": context.expect_pressure if context else None,
    }


def _estimated_budget(cases: Sequence[Any], repeat: int) -> dict[str, Any]:
    calls = sum(len(case.model.turns) for case in cases) * repeat
    input_tokens = 0
    output_tokens = 0
    usage_known = True
    for case in cases:
        for turn in case.model.turns:
            usage = turn.usage
            if usage is None or usage.input_tokens is None or usage.output_tokens is None:
                usage_known = False
                continue
            input_tokens += usage.input_tokens * repeat
            output_tokens += usage.output_tokens * repeat
    return {
        "estimated_model_calls": calls,
        "estimated_input_tokens": input_tokens if usage_known else None,
        "estimated_output_tokens": output_tokens if usage_known else None,
        "estimated_cost_usd": None,
    }


def _budget_limits_from_args(args: argparse.Namespace) -> BudgetLimits:
    return BudgetLimits(
        max_cases=getattr(args, "max_cases", None),
        max_total_tokens=getattr(args, "max_total_tokens", None),
        max_cost_usd=getattr(args, "max_cost_usd", None),
        max_total_duration_seconds=getattr(args, "max_total_seconds", None),
        per_case_max_steps=getattr(args, "per_case_max_steps", None),
    )


def _merge_profile_budget(
    limits: BudgetLimits, profile_budget: Mapping[str, int | float | None]
) -> BudgetLimits:
    """Layer a dataset profile budget under the explicit CLI limits.

    Explicit CLI flags win; the profile only fills in limits the caller left
    unset. ``max_output_tokens`` / ``max_model_calls`` are not part of
    ``BudgetLimits`` and are handled separately (the former is a live gate, the
    latter an admission check), so they are ignored here.
    """

    def pick(field: str, key: str) -> int | float | None:
        explicit = getattr(limits, field)
        if explicit is not None:
            return explicit
        return profile_budget.get(key)

    return BudgetLimits(
        max_cases=pick("max_cases", "max_cases"),  # type: ignore[arg-type]
        max_total_tokens=pick("max_total_tokens", "max_total_tokens"),  # type: ignore[arg-type]
        max_cost_usd=pick("max_cost_usd", "max_cost_usd"),  # type: ignore[arg-type]
        max_total_duration_seconds=limits.max_total_duration_seconds,
        per_case_max_steps=limits.per_case_max_steps,
    )


def _mode_from_args(args: argparse.Namespace) -> ExecutionMode:
    return ExecutionMode.LIVE if args.mode == "live" else ExecutionMode.FAKE


def _print_json(payload: Mapping[str, Any]) -> None:
    print(json.dumps(dict(payload), ensure_ascii=False, sort_keys=True))


def _error(message: str) -> int:
    _print_json({"error": message})
    return 2


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------


def _command_list(args: argparse.Namespace) -> int:
    manifest = _load_context_suite(args.suite)
    dataset = manifest.context_dataset
    assert dataset is not None
    cases = dataset.profile_cases(args.profile)
    _print_json(
        {
            "suite": {
                "suite_id": manifest.suite_id,
                "title": manifest.title,
                "version": manifest.version,
                "assembly": manifest.assembly,
                "reachability": manifest.default_reachability(ExecutionMode.FAKE).value,
                "dataset": to_jsonable(manifest.dataset_identity())
                if manifest.dataset_identity() is not None
                else None,
                "tags": list(manifest.tags),
            },
            "dataset": _dataset_payload(dataset),
            "profile": args.profile,
            "cases": [_case_payload(case) for case in cases],
        }
    )
    return 0


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


def _mode_gates(args: argparse.Namespace) -> tuple[bool, list[str]]:
    if args.mode != "live":
        return True, []
    gates: list[str] = []
    if not args.allow_live:
        gates.append("missing --allow-live")
    if not args.allow_paid:
        gates.append("missing --allow-paid (explicit paid authorization)")
    if args.max_cost_usd is None and args.max_cases is None:
        gates.append("missing budget (--max-cost-usd/--max-cases)")
    if args.max_output_tokens is None and args.max_total_tokens is None:
        gates.append("missing token caps (--max-output-tokens/--max-total-tokens)")
    return not gates, gates


def _command_doctor(args: argparse.Namespace) -> int:
    checks: list[dict[str, Any]] = []

    def _add(name: str, status: str, detail: str) -> None:
        checks.append({"check": name, "status": status, "detail": detail})

    _add(
        "version.benchmark",
        "PASS",
        f"benchmark_version={BENCHMARK_VERSION} context_schema=2.1 report_schema=1.0",
    )

    try:
        manifest = _load_context_suite(args.suite)
        dataset = manifest.context_dataset
        assert dataset is not None
        _add(
            "dataset.load",
            "PASS",
            f"dataset={dataset.dataset_id} v{dataset.version} schema="
            f"{dataset.schema_version} cases={dataset.case_count} sha256={dataset.sha256}",
        )
        mismatched = [
            key
            for key, value in dataset.fixtures.items()
            if dataset.fixture_sha256.get(key) != canonical_digest(value)
        ]
        _add(
            "dataset.fixture_digests",
            "FAIL" if mismatched else "PASS",
            f"fixtures={len(dataset.fixtures)} mismatched={mismatched} "
            f"catalog={CONTEXT_FIXTURE_CATALOG_VERSION}",
        )
        unknown = sorted(set(dataset.fixtures) - set(CONTEXT_FIXTURE_CATALOG))
        _add(
            "dataset.fixture_catalog",
            "FAIL" if unknown else "PASS",
            f"catalog_keys={len(CONTEXT_FIXTURE_CATALOG)} unknown={unknown}",
        )
        _add(
            "dataset.profiles",
            "PASS" if {"standard", "full"} <= set(dataset.profiles) else "FAIL",
            f"profiles={sorted(dataset.profiles)} full_superset="
            f"{set(dataset.profiles.get('standard', ())) <= set(dataset.profiles.get('full', ()))}",
        )
    except (ContextCliError, ValueError) as exc:
        _add("dataset.load", "FAIL", str(exc))
        manifest = None

    _add(
        "assembly.host_control_api",
        "PASS",
        "assembly=host.control_api; Runtime built by harness_host.composition.build_host "
        "(production ContextBuilder/Journal path)",
    )

    if args.mode == "offline":
        _add(
            "capture.request_evidence",
            "NOT RUN",
            "offline scripted responses carry no provider request evidence; "
            "request_hash coverage is 0 by design",
        )
    else:
        env_present = [name for name in os.environ if name.startswith(LIVE_ENV_PREFIX)]
        _add(
            "capture.request_evidence",
            "NOT RUN" if not env_present else "WARN",
            f"{LIVE_ENV_PREFIX}* keys present={len(env_present)}; live capture not exercised in P2",
        )

    ok, gates = _mode_gates(args)
    _add(
        "authorization.live",
        "NOT RUN" if args.mode == "live" else "PASS",
        "paid live execution is not authorized in P2; no provider call is issued"
        if args.mode == "live"
        else "offline/replay runs are free and deterministic",
    )
    if args.mode == "live":
        _add("authorization.gates", "PASS" if ok else "FAIL", "; ".join(gates) or "all gates set")

    limits = _budget_limits_from_args(args)
    _add(
        "budget.limits",
        "PASS",
        json.dumps(
            {
                "max_cases": limits.max_cases,
                "max_total_tokens": limits.max_total_tokens,
                "max_cost_usd": limits.max_cost_usd,
                "max_total_duration_seconds": limits.max_total_duration_seconds,
                "per_case_max_steps": limits.per_case_max_steps,
            },
            sort_keys=True,
        ),
    )

    has_failure = any(check["status"] == "FAIL" for check in checks)
    exit_code = 1 if has_failure else 0
    _print_json({"suite": args.suite, "mode": args.mode, "checks": checks, "exit": exit_code})
    return exit_code


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


def _dry_run_payload(args: argparse.Namespace) -> dict[str, Any]:
    manifest = _load_context_suite(args.suite)
    dataset = manifest.context_dataset
    assert dataset is not None
    if args.repeat < 1:
        raise ContextCliError("--repeat must be >= 1")
    try:
        cases = dataset.profile_cases(args.profile)
    except ValueError as exc:
        raise ContextCliError(str(exc)) from exc
    if args.case:
        by_id = {case.case_id: case for case in cases}
        unknown = [case_id for case_id in args.case if case_id not in by_id]
        if unknown:
            raise ContextCliError(f"case ids not in profile {args.profile!r}: {unknown}")
        cases = tuple(by_id[case_id] for case_id in args.case)
    budget = _estimated_budget(cases, args.repeat)
    if args.max_model_calls is not None and budget["estimated_model_calls"] > args.max_model_calls:
        raise ContextCliError(
            f"estimated model calls {budget['estimated_model_calls']} exceed "
            f"--max-model-calls {args.max_model_calls}"
        )
    ok, gates = _mode_gates(args)
    if args.mode == "live" and not ok:
        raise ContextCliError("live gates not satisfied: " + "; ".join(gates))
    artifacts = Path(args.output_dir) if args.output_dir else DEFAULT_ARTIFACTS_ROOT
    return {
        "dry_run": True,
        "suite": manifest.suite_id,
        "profile": args.profile,
        "mode": args.mode,
        "repeat": args.repeat,
        "seed": args.seed,
        "warmup": args.warmup,
        "request_interval_ms": args.request_interval_ms,
        "case_ids": [case.case_id for case in cases],
        "entries": [case.entry for case in cases],
        "estimated": budget,
        "upper_bound": {
            "model_calls": budget["estimated_model_calls"],
            "warmup_calls": args.warmup * len(cases) if args.mode == "live" else 0,
            "retry_calls": 0 if args.mode == "offline" else None,
        },
        "authorization_gates": {"satisfied": ok, "notes": gates},
        "artifacts_dir": str(artifacts),
        "live": args.mode == "live",
        "provider_calls_issued": False,
    }


def _execute_context_run(args: argparse.Namespace) -> tuple[Any, Path]:
    """Execute one context suite run and return its report plus run directory."""

    if args.mode == "live":
        ok, gates = _mode_gates(args)
        if not ok:
            raise ContextCliError("live gates not satisfied: " + "; ".join(gates))
    else:
        if args.allow_live or args.allow_paid:
            raise ContextCliError("--allow-live/--allow-paid only apply to --mode live")
        if args.warmup or args.request_interval_ms:
            raise ContextCliError(
                "warmup/request intervals are live-provider controls; offline/replay "
                "runs must keep them at 0"
            )
    if args.replay_source is not None and args.mode != "replay":
        raise ContextCliError("--replay-source requires --mode replay")
    if args.replay_baseline is not None and args.mode != "replay":
        raise ContextCliError("--replay-baseline requires --mode replay")
    if args.replay_baseline is not None and args.replay_source is None:
        raise ContextCliError(
            "--replay-baseline requires explicit local --replay-source mapping file"
        )
    if (
        args.replay_source is not None
        and is_local_replay_map_path(args.replay_source)
    ):
        if not args.replay_baseline:
            raise ContextCliError("local replay map requires explicit --replay-baseline")
        try:
            load_local_replay_map(args.replay_source)
        except LocalReplayMapError as exc:
            raise ContextCliError(str(exc)) from exc
    elif args.replay_baseline is not None:
        raise ContextCliError(
            "--replay-baseline requires --replay-source to be a local replay map JSON file"
        )
    manifest = _load_context_suite(args.suite)
    dataset = manifest.context_dataset
    assert dataset is not None
    if args.repeat < 1:
        raise ContextCliError("--repeat must be >= 1")
    if args.case:
        known = {case.case_id for case in dataset.cases}
        unknown = [case_id for case_id in args.case if case_id not in known]
        if unknown:
            raise ContextCliError(f"unknown case ids: {unknown}")
    budget = _budget_limits_from_args(args)
    profile_budget = dataset.profile_budget(args.profile) if args.profile else {}
    if profile_budget:
        budget = _merge_profile_budget(budget, profile_budget)
    options = RunOptions(
        suites=(manifest.suite_id,),
        suite_root=manifest.path.parent.parent,
        mode=_mode_from_args(args),
        repeat=args.repeat,
        seed=args.seed,
        budget=budget,
        artifacts_dir=args.output_dir,
        allow_live=args.allow_live,
        profile=args.profile,
        case_ids=tuple(args.case),
        replay=args.mode == "replay",
        replay_source=args.replay_source,
        replay_baseline=args.replay_baseline,
        warmup=args.warmup,
        request_interval_ms=args.request_interval_ms,
        allow_paid=args.allow_paid,
        environ=dict(os.environ),
    )
    max_model_calls = args.max_model_calls
    if max_model_calls is None:
        configured = profile_budget.get("max_model_calls")
        if isinstance(configured, int):
            max_model_calls = configured
    if max_model_calls is not None:
        cases = dataset.profile_cases(args.profile)
        if args.case:
            cases = tuple(case for case in cases if case.case_id in set(args.case))
        estimated = _estimated_budget(cases, args.repeat)["estimated_model_calls"]
        if estimated > max_model_calls:
            raise ContextCliError(
                f"estimated model calls {estimated} exceed --max-model-calls {max_model_calls}"
            )
    report = asyncio.run(run_benchmark(options))
    run_dir = Path(options.artifacts_dir or DEFAULT_ARTIFACTS_ROOT) / report.run.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    report_json = run_dir / "report.json"
    report_md = run_dir / "report.md"
    from benchmark.reporting.json_report import write_json_report
    from benchmark.reporting.markdown import write_markdown_report

    write_json_report(report_json, report)
    write_markdown_report(
        report_md,
        report,
        extra_notes=(
            "context report bundle: context-report.json / context-report.md / calls.jsonl "
            "/ context-diff.json per case",
        ),
    )
    return report, run_dir


def _command_run(args: argparse.Namespace) -> int:
    try:
        if args.dry_run:
            _print_json(_dry_run_payload(args))
            return 0
        report, run_dir = _execute_context_run(args)
    except ContextCliError as exc:
        return _error(str(exc))
    except ContextBenchmarkError as exc:
        return _error(str(exc))
    except (OSError, ValueError, RuntimeError) as exc:
        return _error(f"{type(exc).__name__}: {exc}")

    report_json = run_dir / "report.json"
    report_md = run_dir / "report.md"
    manifest = _load_context_suite(args.suite)
    cases = tuple(case for suite in report.suites for case in suite.cases)
    suite_dir = run_dir / manifest.suite_id
    summary = {
        "overall": report.overall_status,
        "run_id": report.run.run_id,
        "mode": args.mode,
        "profile": args.profile,
        "report_json": str(report_json),
        "report_md": str(report_md),
        "context_report_json": str(suite_dir / CONTEXT_REPORT_JSON),
        "context_report_md": str(suite_dir / CONTEXT_REPORT_MARKDOWN),
        "cases": [{"case_id": case.case_id, "status": case.status.value} for case in cases],
        "aggregate": to_jsonable(report.aggregate),
    }
    if report.run.source.worktree_dirty:
        summary["worktree_dirty"] = True
        summary["dirty_paths"] = len(report.run.source.dirty_paths)
    summary["run_index"] = str(_write_run_index(run_dir.parent))
    _print_json(summary)
    if any(case.status in FAILURE_STATUSES for case in cases):
        return 1
    return 0


# ---------------------------------------------------------------------------
# baseline / compare / evaluate (P3)
# ---------------------------------------------------------------------------


def _parse_labels(raw: Sequence[str]) -> dict[str, str]:
    labels: dict[str, str] = {}
    for item in raw:
        key, separator, value = item.partition("=")
        if not separator or not key.strip():
            raise ContextCliError(f"invalid --label {item!r}; expected KEY=VALUE")
        labels[key.strip()] = value.strip()
    return labels


def _baseline_payload(record: Any) -> dict[str, Any]:
    return {
        "baseline_id": record.baseline_id,
        "path": str(record.path),
        "suite_id": record.suite_id,
        "profile": record.profile,
        "mode": record.mode,
        "report_json": str(record.path / CONTEXT_REPORT_JSON),
        "sample_state": dict(record.sample_state),
    }


def _command_baseline(args: argparse.Namespace) -> int:
    try:
        labels = _parse_labels(args.label)
        report: Mapping[str, Any] | None = None
        source = args.report
        if source is None:
            run_report, run_dir = _execute_context_run(args)
            _write_run_index(run_dir.parent)
            report = load_context_report(run_dir)
            source = run_dir
        else:
            report = load_context_report(source)
        aggregates = report.get("aggregates")
        aggregates = aggregates if isinstance(aggregates, Mapping) else {}
        complete = bool(
            aggregates.get("case_count") is not None
            and aggregates.get("executed_cases") == aggregates.get("case_count")
            and not aggregates.get("failed_cases")
            and not aggregates.get("error_cases")
            and not aggregates.get("not_run_cases")
        )
        if not complete and not args.allow_incomplete:
            return _error(
                "refusing to publish an incomplete baseline "
                f"(failed={aggregates.get('failed_cases')} "
                f"errors={aggregates.get('error_cases')} "
                f"not_run={aggregates.get('not_run_cases')}); "
                "re-run with --allow-incomplete to publish anyway"
            )
        record = publish_baseline(source, baselines_root=args.baselines_root, labels=labels)
    except (ContextCliError, ContextBenchmarkError, BaselineError) as exc:
        return _error(str(exc))
    except (OSError, ValueError, RuntimeError) as exc:
        return _error(f"{type(exc).__name__}: {exc}")
    _print_json({"baseline": _baseline_payload(record), "published": True})
    return 0


def _command_compare(args: argparse.Namespace) -> int:
    try:
        record = resolve_baseline(args.baseline, baselines_root=args.baselines_root)
        result = compare_baseline(
            record,
            args.candidate,
            vary=tuple(args.vary),
            notes=tuple(args.note),
        )
        if args.output_dir is not None:
            output_dir = Path(args.output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / "comparison.json").write_text(
                json.dumps(result.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            (output_dir / "comparison.md").write_text(
                render_comparison_markdown(result), encoding="utf-8"
            )
    except (BaselineError, ContextBenchmarkError) as exc:
        return _error(str(exc))
    except (OSError, ValueError, RuntimeError) as exc:
        return _error(f"{type(exc).__name__}: {exc}")
    payload = result.to_dict()
    if args.output_dir is not None:
        payload["output_dir"] = str(args.output_dir)
    _print_json(payload)
    if not result.compatible or result.regressions:
        return 1
    return 0


def _load_gate_payload(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContextCliError(f"cannot read gate file {path}: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise ContextCliError(f"gate file {path} must be a JSON object")
    return json.loads(json.dumps(payload))


def _report_mode(report: Mapping[str, Any]) -> str | None:
    manifest = report.get("manifest")
    if isinstance(manifest, Mapping):
        mode = manifest.get("mode")
        if isinstance(mode, str):
            return mode
    mode = report.get("mode")
    return mode if isinstance(mode, str) else None


def _check_result(name: str, passed: bool, detail: str, *, category: str) -> dict[str, Any]:
    return {
        "gate": category,
        "check": name,
        "status": "PASS" if passed else "FAIL",
        "detail": detail,
    }


def _threshold_gate(
    category: str,
    gate_payload: Mapping[str, Any],
    args: argparse.Namespace,
) -> dict[str, Any]:
    gates = gate_payload.get("gates")
    if isinstance(gates, Mapping):
        configured = gates.get(category)
        if isinstance(configured, Mapping):
            return dict(configured)
    return {}


def _command_evaluate(args: argparse.Namespace) -> int:
    try:
        report = load_context_report(args.report)
        from benchmark.baselines import collect_metrics

        metrics = collect_metrics(report)
        gate_payload = _load_gate_payload(args.gate) if args.gate is not None else {}
    except (BaselineError, ContextBenchmarkError, ContextCliError) as exc:
        return _error(str(exc))
    except (OSError, ValueError, RuntimeError) as exc:
        return _error(f"{type(exc).__name__}: {exc}")

    mode = _report_mode(report)
    attempts = metrics.get("attempts") or 0
    with_usage = (metrics.get("coverage") or {}).get("with_usage") or 0
    with_evidence = (metrics.get("coverage") or {}).get("with_request_evidence") or 0
    case_count = metrics.get("case_count")
    executed = metrics.get("executed_cases")
    completion = (
        (executed or 0) / case_count if isinstance(case_count, int) and case_count else None
    )
    failing = sum(
        int(metrics.get(name) or 0) for name in ("failed_cases", "error_cases", "not_run_cases")
    )
    pass_rate = metrics.get("pass_rate")
    usage_coverage = (with_usage / attempts) if attempts else None

    def _threshold(category: str, name: str, default: float | int) -> float | int:
        configured = _threshold_gate(category, gate_payload, args)
        value = configured.get(name, default)
        return value if isinstance(value, (int, float)) else default

    def _category_checks(category: str) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = []
        min_pass_rate = float(_threshold(category, "min_pass_rate", args.min_pass_rate))
        min_completion = float(_threshold(category, "min_completion", args.min_completion))
        max_failing = int(_threshold(category, "max_failing_cases", args.max_failing_cases))
        min_usage = float(_threshold(category, "min_usage_coverage", args.min_usage_coverage))
        checks.append(
            _check_result(
                "correctness.pass_rate",
                pass_rate is not None and pass_rate >= min_pass_rate,
                f"pass_rate={pass_rate} min={min_pass_rate}",
                category=category,
            )
        )
        checks.append(
            _check_result(
                "completion.executed",
                completion is not None and completion >= min_completion,
                f"completion={completion} min={min_completion}",
                category=category,
            )
        )
        checks.append(
            _check_result(
                "completion.failing_cases",
                failing <= max_failing,
                f"failing={failing} max={max_failing}",
                category=category,
            )
        )
        checks.append(
            _check_result(
                "coverage.usage",
                usage_coverage is not None and usage_coverage >= min_usage,
                f"usage_coverage={usage_coverage} min={min_usage}",
                category=category,
            )
        )
        return checks

    gates: dict[str, Any] = {}

    offline_checks = _category_checks("offline_deterministic")
    evidence_required_offline = bool(args.require_request_evidence)
    if mode in {"offline", "replay"}:
        configured = _threshold_gate("offline_deterministic", gate_payload, args)
        require_repeat = bool(configured.get("require_repeat_determinism", False))
        if evidence_required_offline:
            evidence_coverage = (with_evidence / attempts) if attempts else None
            offline_checks.append(
                _check_result(
                    "coverage.request_evidence",
                    evidence_coverage is not None and evidence_coverage >= 1.0,
                    f"request_evidence_coverage={evidence_coverage} required=True",
                    category="offline_deterministic",
                )
            )
        repeat_assertions = [
            item
            for item in report.get("suite_assertions", ())
            if str(item.get("name", "")).startswith("repeat.determinism")
        ]
        replay_cases = [
            case
            for case in report.get("cases", ())
            if isinstance(case, Mapping) and isinstance(case.get("replay"), Mapping)
        ]
        if require_repeat:
            repeat_ok = all(bool(item.get("passed")) for item in repeat_assertions)
            offline_checks.append(
                _check_result(
                    "determinism.repeat",
                    repeat_ok,
                    f"repeat assertions={len(repeat_assertions)}",
                    category="offline_deterministic",
                )
            )
            if mode == "replay" and replay_cases:
                replay_ok = all(
                    bool(case["replay"].get("request_fingerprints_identical"))
                    and not case["replay"].get("differences")
                    for case in replay_cases
                )
                offline_checks.append(
                    _check_result(
                        "determinism.replay_fingerprints",
                        replay_ok,
                        f"replay cases={len(replay_cases)} fingerprints identical={replay_ok}",
                        category="offline_deterministic",
                    )
                )
        gates["offline_deterministic"] = {
            "status": "PASS" if all(c["status"] != "FAIL" for c in offline_checks) else "FAIL",
            "mode": mode,
            "checks": offline_checks,
        }
    else:
        gates["offline_deterministic"] = {
            "status": "NOT RUN",
            "mode": mode,
            "detail": "offline_deterministic gate only applies to offline/replay reports",
            "checks": [],
        }

    if mode == "live":
        live_checks = _category_checks("live_paid")
        configured = _threshold_gate("live_paid", gate_payload, args)
        if configured.get("require_provider_request_evidence") is not None:
            required = bool(configured.get("require_provider_request_evidence"))
        else:
            required = bool(args.require_request_evidence)
        evidence_coverage = (with_evidence / attempts) if attempts else None
        live_checks.append(
            _check_result(
                "coverage.request_evidence",
                (not required) or (evidence_coverage is not None and evidence_coverage >= 1.0),
                f"request_evidence_coverage={evidence_coverage} required={required}",
                category="live_paid",
            )
        )
        gates["live_paid"] = {
            "status": "PASS" if all(c["status"] != "FAIL" for c in live_checks) else "FAIL",
            "mode": mode,
            "checks": live_checks,
        }
    else:
        gates["live_paid"] = {
            "status": "NOT RUN",
            "mode": mode,
            "detail": (
                "no paid live execution in this report; run with --mode live --allow-live "
                "--allow-paid to evaluate provider-reported usage"
            ),
            "checks": [],
        }

    if args.baseline:
        baseline_checks: list[dict[str, Any]] = []
        try:
            baseline = resolve_baseline(args.baseline, baselines_root=args.baselines_root)
            comparison = compare_baseline(baseline, Path(args.report))
        except (BaselineError, ContextBenchmarkError, OSError, ValueError) as exc:
            gates["baseline_compare"] = {
                "status": "ERROR",
                "detail": str(exc),
                "checks": [],
            }
        else:
            baseline_metrics = comparison.baseline_metrics
            current_metrics = comparison.current_metrics
            configured = _threshold_gate("baseline_compare", gate_payload, args)
            max_hit_drop = float(configured.get("max_cache_hit_drop", 0.05))
            max_input_growth = float(configured.get("max_input_token_growth", 0.25))
            baseline_hit = baseline_metrics.get("cache_read_ratio")
            current_hit = current_metrics.get("cache_read_ratio")
            hit_drop = (
                float(baseline_hit) - float(current_hit)
                if isinstance(baseline_hit, (int, float)) and isinstance(current_hit, (int, float))
                else None
            )
            baseline_input = baseline_metrics.get("total_input_tokens")
            current_input = current_metrics.get("total_input_tokens")
            input_growth = (
                (float(current_input) - float(baseline_input)) / float(baseline_input)
                if isinstance(baseline_input, (int, float))
                and isinstance(current_input, (int, float))
                and baseline_input
                else None
            )
            baseline_checks.extend(
                [
                    _check_result(
                        "compatibility",
                        bool(comparison.compatible),
                        f"compatible={comparison.compatible} differences={comparison.differences}",
                        category="baseline_compare",
                    ),
                    _check_result(
                        "regressions",
                        not comparison.regressions,
                        f"regressions={comparison.regressions}",
                        category="baseline_compare",
                    ),
                    _check_result(
                        "cache_hit_drop",
                        hit_drop is None or hit_drop <= max_hit_drop,
                        f"cache_hit_drop={hit_drop} max={max_hit_drop}",
                        category="baseline_compare",
                    ),
                    _check_result(
                        "input_token_growth",
                        input_growth is None or input_growth <= max_input_growth,
                        f"input_token_growth={input_growth} max={max_input_growth}",
                        category="baseline_compare",
                    ),
                ]
            )
            gates["baseline_compare"] = {
                "status": "PASS" if all(c["status"] != "FAIL" for c in baseline_checks) else "FAIL",
                "baseline_id": baseline.baseline_id,
                "checks": baseline_checks,
                "comparison": comparison.to_dict(),
            }
    else:
        gates["baseline_compare"] = {
            "status": "NOT RUN",
            "detail": "no --baseline supplied; publish and pass a baseline to enable comparison",
            "checks": [],
        }

    flattened = [check for gate in gates.values() for check in gate.get("checks", ())]
    passed = all(gate.get("status") != "FAIL" for gate in gates.values())
    _print_json(
        {
            "report": str(args.report),
            "mode": mode,
            "passed": passed,
            "gates": gates,
            "checks": flattened,
            "metrics": metrics,
        }
    )
    return 0 if passed else 1


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main_context(argv: Sequence[str] | None = None) -> int:
    """Run one ``evaluate.py context`` invocation and return its exit code."""

    parser = _parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command == "list":
        return _command_list(args)
    if args.command == "doctor":
        return _command_doctor(args)
    if args.command == "run":
        return _command_run(args)
    if args.command == "baseline":
        return _command_baseline(args)
    if args.command == "compare":
        return _command_compare(args)
    if args.command == "evaluate":
        return _command_evaluate(args)
    return _error(f"unknown context command: {args.command}")


__all__ = [
    "build_context_parser",
    "main_context",
]
