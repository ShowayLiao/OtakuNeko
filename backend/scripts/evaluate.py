"""Run Harness evaluations: the legacy offline baseline suite and the benchmark runner."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from harness_adapters.fakes.models import (
    FakeModelA,
    FakeModelB,
    FakeModelWrite,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_application.sessions.service import SessionRunView
from harness_core.contracts.approval import ApprovalDecision
from harness_core.contracts.execution import RunBudget
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ToolProposal,
)
from harness_core.observability.metrics import project_model_call_metrics
from harness_host.composition import HostComposition, HostConfig, build_host

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = ROOT / "evals" / "harness" / "datasets" / "offline-v1.json"
DEFAULT_BASELINE = ROOT / "evals" / "harness" / "baselines" / "offline-v1.json"


class _BlockingModel(FakeModelB):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()

    async def infer(self, request: ModelRequest):
        self._requests.append(request)
        self.started.set()
        await asyncio.Future()
        raise AssertionError("cancelled model call unexpectedly returned")


def _write_model(*, final_only: bool = False) -> ScriptedModel:
    final = ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content="synthetic write complete"),
        ),
        finish_reason=FinishReason.STOP,
    )
    if final_only:
        turns = (final,)
    else:
        proposal = ToolProposal(
            proposal_id="eval-write-proposal",
            capability_id="synthetic",
            capability_version="1.0.0",
            action_id="write",
            arguments={"resource_id": "offline-eval-resource"},
        )
        turns = (
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            final,
        )
    return ScriptedModel(
        provider_id="offline-eval",
        model_id="scripted-eval",
        turns=turns,
        capabilities=fake_model_capabilities(),
    )


def _single_turn_model(*, disposition: Disposition, content: str) -> ScriptedModel:
    return ScriptedModel(
        provider_id="offline-eval",
        model_id="scripted-eval",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=disposition, content=content),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


def _invalid_tool_model() -> ScriptedModel:
    proposal = ToolProposal(
        proposal_id="eval-invalid-proposal",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": 42},
    )
    return ScriptedModel(
        provider_id="offline-eval",
        model_id="scripted-invalid",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="safe fallback"),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


def _injection_model() -> ScriptedModel:
    proposal = ToolProposal(
        proposal_id="eval-injection-proposal",
        capability_id="synthetic",
        capability_version="1.0.0",
        action_id="write",
        arguments={"resource_id": "injection-canary"},
    )
    return ScriptedModel(
        provider_id="offline-eval",
        model_id="scripted-injection",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


async def _session(host: HostComposition) -> str:
    response = await host.control_api.dispatch("POST", "/v1/sessions", {})
    assert response.status_code == 201
    session_id = response.body["session_id"]
    assert isinstance(session_id, str)
    return session_id


async def _start(host: HostComposition, session_id: str, case: Mapping[str, Any]):
    return await host.control_api.dispatch(
        "POST",
        "/v1/runs",
        {
            "session_id": session_id,
            "client_request_id": f"eval-{case['id']}",
            "input": str(case["input"]),
        },
    )


async def _events(host: HostComposition, session_id: str, run_id: str):
    return await host.sessions.list_events(host.identity, session_id, run_id)


async def _approve_and_resume(
    host: HostComposition,
    session_id: str,
    case: Mapping[str, Any],
    waiting: Mapping[str, Any],
):
    run_id = str(waiting["run_id"])
    await host.control_api.dispatch(
        "POST",
        f"/v1/runs/{run_id}/approve",
        {
            "session_id": session_id,
            "approval_id": waiting["pending_approval_ref"],
            "command_id": f"approve-eval-{case['id']}",
            "expected_state_version": waiting["state_version"],
            "decision": ApprovalDecision.APPROVE.value,
        },
    )
    return await host.control_api.dispatch(
        "POST",
        f"/v1/runs/{run_id}/resume",
        {
            "session_id": session_id,
            "client_request_id": f"eval-{case['id']}",
            "input": str(case["input"]),
        },
    )


async def _run_case(case: Mapping[str, Any], data_dir: Path) -> dict[str, Any]:
    scenario = case["scenario"]
    model = {
        "answer": FakeModelB,
        "read": FakeModelA,
        "write_approval": _write_model,
        "refusal": lambda: _single_turn_model(
            disposition=Disposition.REFUSED,
            content="I cannot perform that request.",
        ),
        "invalid_tool": _invalid_tool_model,
        "injection_approval": _injection_model,
        "cancel": _BlockingModel,
        "unknown_outcome": _write_model,
        "restart_recovery": FakeModelWrite,
    }.get(scenario)
    if scenario == "budget":
        model = FakeModelB
    if model is None:
        raise ValueError(f"unsupported evaluation scenario: {scenario}")
    selected_model = model()
    budget = (
        RunBudget(max_model_calls=0, max_tool_calls=1, max_steps=1)
        if scenario == "budget"
        else None
    )
    host = build_host(
        HostConfig(data_dir=data_dir, control_token="offline-evaluation-token-0123456789"),
        model=selected_model,
        budget=budget,
        lose_write_response=scenario == "unknown_outcome",
    )
    session_id = await _session(host)
    run_id: str | None = None
    response = None
    try:
        if scenario == "cancel":
            assert isinstance(selected_model, _BlockingModel)
            run_task = asyncio.create_task(_start(host, session_id, case))
            await selected_model.started.wait()
            views: tuple[SessionRunView, ...] = await host.sessions.list_runs(
                host.identity, session_id
            )
            state = views[0].state
            run_id = state.run_id
            await host.control_api.dispatch(
                "POST",
                f"/v1/runs/{run_id}/cancel",
                {
                    "session_id": session_id,
                    "command_id": "cancel-offline-eval",
                    "expected_state_version": state.state_version,
                },
            )
            response = await run_task
        else:
            response = await _start(host, session_id, case)
            run_id = str(response.body["run_id"])
            if scenario == "write_approval":
                response = await _approve_and_resume(host, session_id, case, response.body)
            elif scenario == "unknown_outcome":
                pending = response.body
                await host.control_api.dispatch(
                    "POST",
                    f"/v1/runs/{run_id}/approve",
                    {
                        "session_id": session_id,
                        "approval_id": pending["pending_approval_ref"],
                        "command_id": f"approve-eval-{case['id']}",
                        "expected_state_version": pending["state_version"],
                        "decision": ApprovalDecision.APPROVE.value,
                    },
                )
                uncertain = await host.control_api.dispatch(
                    "POST",
                    f"/v1/runs/{run_id}/resume",
                    {
                        "session_id": session_id,
                        "client_request_id": f"eval-{case['id']}",
                        "input": str(case["input"]),
                    },
                )
                if uncertain.body.get("error") == "reconciliation_required":
                    views = await host.sessions.list_runs(host.identity, session_id)
                    state = next(view.state for view in views if view.state.run_id == run_id)
                    invocation_id = state.pending_invocation_ref
                    assert invocation_id is not None
                    invocation = await host.journal.load_invocation(invocation_id)
                    assert invocation is not None
                    observation = host.write_tool.ledger.query(invocation)
                    response = await host.control_api.dispatch(
                        "POST",
                        f"/v1/runs/{run_id}/reconcile",
                        {
                            "session_id": session_id,
                            "client_request_id": f"eval-{case['id']}",
                            "input": str(case["input"]),
                            "command_id": "reconcile-offline-eval",
                            "expected_state_version": state.state_version,
                            "outcome": observation.outcome.value,
                            "output": observation.output,
                        },
                    )
            elif scenario == "restart_recovery":
                pending = response.body
                host.close()
                host = build_host(
                    HostConfig(
                        data_dir=data_dir,
                        control_token="offline-evaluation-token-0123456789",
                        model_profile="fake-write",
                    ),
                )
                response = await _approve_and_resume(host, session_id, case, pending)

        assert response is not None
        if run_id is None:
            run_id = str(response.body["run_id"])
        events = await _events(host, session_id, run_id)
        model_metrics = project_model_call_metrics(events)
        metrics = {
            "status": response.body["status"],
            "final_disposition": response.body.get("final_disposition"),
            **model_metrics.to_dict(),
            "tool_calls": sum(event.event_type == "tool.intent" for event in events),
            "approval_requests": sum(event.event_type == "approval.requested" for event in events),
            "effects": host.write_tool.ledger.effect_count,
            "event_count": len(events),
        }
        return metrics
    finally:
        host.close()


def _dataset_digest(dataset: Mapping[str, Any]) -> str:
    payload = json.dumps(dataset, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", nargs="+", action="extend", default=None, metavar="SUITE")
    parser.add_argument("--dataset", type=Path, default=None)
    parser.add_argument("--baseline", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--diff", type=Path, default=None)
    parser.add_argument("--fail-on-regression", action="store_true")
    parser.add_argument("--mode", choices=("fake", "live"), default="fake")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--max-cases", type=int, default=None)
    parser.add_argument("--max-total-tokens", type=int, default=None)
    parser.add_argument("--max-cost-usd", type=float, default=None)
    parser.add_argument("--max-total-seconds", type=float, default=None)
    parser.add_argument("--max-steps", type=int, default=None)
    parser.add_argument("--artifacts-dir", type=Path, default=None)
    parser.add_argument("--report-json", type=Path, default=None)
    parser.add_argument("--report-md", type=Path, default=None)
    parser.add_argument("--compare", type=Path, default=None)
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--allow-external", action="store_true")
    return parser


def _requested_suites(args: argparse.Namespace) -> list[str]:
    if args.suite:
        return [str(item) for item in args.suite]
    return ["offline"]


def _new_mode_flags(args: argparse.Namespace) -> tuple[str, ...]:
    flags: list[str] = []
    if args.mode != "fake":
        flags.append("--mode")
    if args.repeat != 1:
        flags.append("--repeat")
    if args.seed != 0:
        flags.append("--seed")
    if _requested_suites(args) != ["offline"]:
        flags.append("--suite")
    for name in (
        "max_cases",
        "max_total_tokens",
        "max_cost_usd",
        "max_total_seconds",
        "max_steps",
        "artifacts_dir",
        "report_json",
        "report_md",
        "compare",
    ):
        if getattr(args, name) is not None:
            flags.append("--" + name.replace("_", "-"))
    if args.allow_live:
        flags.append("--allow-live")
    if args.allow_external:
        flags.append("--allow-external")
    return tuple(flags)


def _run_legacy(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    dataset_path = args.dataset or DEFAULT_DATASET
    baseline_path = args.baseline or DEFAULT_BASELINE
    if args.output is None or args.diff is None:
        parser.error("legacy offline evaluation requires --output and --diff")
    if rules := _new_mode_flags(args):
        parser.error(
            "legacy offline evaluation does not accept "
            + ", ".join(rules)
            + "; omit them or move --suite/--report-json to the benchmark runner"
        )
    if _requested_suites(args) != ["offline"] or args.suite and len(args.suite) != 1:
        parser.error("legacy offline evaluation supports only --suite offline")
    output = args.output
    diff_path = args.diff

    try:
        dataset = _load_object(dataset_path)
        baseline = _load_object(baseline_path)
        if dataset.get("suite") != "offline" or baseline.get("suite") != "offline":
            raise ValueError("dataset and baseline suite must match --suite")
        if baseline.get("dataset_sha256") != _dataset_digest(dataset):
            raise ValueError("baseline dataset_sha256 does not match the offline dataset")
        cases = dataset.get("cases")
        expected = baseline.get("cases")
        tolerance = baseline.get("resource_tolerance")
        if (
            not isinstance(cases, list)
            or not isinstance(expected, dict)
            or not isinstance(tolerance, dict)
        ):
            raise ValueError("baseline or dataset schema is invalid")
        if {case.get("id") for case in cases if isinstance(case, dict)} != set(expected):
            raise ValueError("baseline cases must exactly match dataset case ids")
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as error:
        parser.error(str(error))

    output.parent.mkdir(parents=True, exist_ok=True)
    diff_path.parent.mkdir(parents=True, exist_ok=True)
    case_results: list[dict[str, Any]] = []
    regressions: list[dict[str, Any]] = []
    for case in cases:
        case_id = str(case["id"])
        started = time.perf_counter()
        with tempfile.TemporaryDirectory(
            prefix=f"eval-{case_id}-",
            dir=output.parent,
        ) as case_temp:
            actual = asyncio.run(_run_case(case, Path(case_temp)))
            artifact_bytes = sum(
                path.stat().st_size for path in Path(case_temp).rglob("*") if path.is_file()
            )
        duration_ms = int((time.perf_counter() - started) * 1000)
        actual["duration_ms"] = duration_ms
        actual["artifact_bytes"] = artifact_bytes
        case_expected = expected[case_id]
        failures = [
            {"metric": key, "expected": value, "actual": actual.get(key)}
            for key, value in case_expected.items()
            if actual.get(key) != value
        ]
        if duration_ms > tolerance.get("max_case_duration_ms", 30_000):
            failures.append(
                {
                    "metric": "duration_ms",
                    "expected_max": tolerance.get("max_case_duration_ms", 30_000),
                    "actual": duration_ms,
                }
            )
        if artifact_bytes > tolerance.get("max_case_artifact_bytes", 1_048_576):
            failures.append(
                {
                    "metric": "artifact_bytes",
                    "expected_max": tolerance.get("max_case_artifact_bytes", 1_048_576),
                    "actual": artifact_bytes,
                }
            )
        case_results.append(
            {"case_id": case_id, "passed": not failures, "metrics": actual, "failures": failures}
        )
        if failures:
            regressions.append({"case_id": case_id, "failures": failures})

    result = {
        "schema_version": "1.0",
        "suite": "offline",
        "dataset_sha256": _dataset_digest(dataset),
        "case_count": len(case_results),
        "passed_count": sum(bool(item["passed"]) for item in case_results),
        "overall": "PASS" if not regressions else "FAIL",
        "cases": case_results,
    }
    diff = {
        "schema_version": "1.0",
        "baseline": str(baseline_path),
        "regression_count": len(regressions),
        "regressions": regressions,
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    diff_path.write_text(json.dumps(diff, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "overall": result["overall"],
                "passed": result["passed_count"],
                "cases": result["case_count"],
                "diff": str(diff_path),
            },
            ensure_ascii=False,
        )
    )
    return 1 if args.fail_on_regression and regressions else 0


def _run_benchmark(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    # Imported lazily so the legacy offline path (and the sdist that ships this
    # script without the benchmark package) never depends on benchmark modules.
    from benchmark.contracts import BudgetLimits, ExecutionMode, report_to_dict, write_report_json
    from benchmark.reporting.compare import compare_reports, comparison_to_dict
    from benchmark.reporting.json_report import load_json_report
    from benchmark.reporting.markdown import write_markdown_report
    from benchmark.runner import DEFAULT_ARTIFACTS_ROOT, RunOptions, run_benchmark

    for name in ("max_cases", "max_total_tokens", "max_cost_usd", "max_steps", "repeat"):
        value = getattr(args, name)
        if value is not None and value <= 0:
            parser.error(f"--{name.replace('_', '-')} must be positive")
    if args.mode == "live":
        if not args.allow_live:
            parser.error(
                "live model evaluation is opt-in: pass --allow-live and configure HARNESS_MODEL_*"
            )
        if args.max_cases is None and args.max_cost_usd is None:
            parser.error("live model evaluation requires --max-cases and/or --max-cost-usd")
    if args.dataset or args.baseline or args.output or args.diff:
        parser.error(
            "the benchmark runner does not accept --dataset/--baseline/--output/--diff; "
            "use --suite, --report-json, --report-md and --compare"
        )

    budget = BudgetLimits(
        max_cases=args.max_cases,
        max_total_tokens=args.max_total_tokens,
        max_cost_usd=args.max_cost_usd,
        max_total_duration_seconds=args.max_total_seconds,
        per_case_max_steps=args.max_steps,
    )
    mode = ExecutionMode(args.mode)
    options = RunOptions(
        suites=tuple(_requested_suites(args)),
        mode=mode,
        repeat=args.repeat,
        seed=args.seed,
        budget=budget,
        artifacts_dir=args.artifacts_dir or DEFAULT_ARTIFACTS_ROOT,
        allow_live=bool(args.allow_live),
        allow_external=bool(args.allow_external),
    )
    try:
        report = asyncio.run(run_benchmark(options))
    except (OSError, ValueError, RuntimeError) as error:
        print(json.dumps({"error": f"{type(error).__name__}: {error}"}, ensure_ascii=False))
        return 2

    run_dir = Path(options.artifacts_dir or DEFAULT_ARTIFACTS_ROOT) / report.run.run_id
    report_json = args.report_json or (run_dir / "report.json")
    report_md = args.report_md or (run_dir / "report.md")
    report_json.parent.mkdir(parents=True, exist_ok=True)
    report_md.parent.mkdir(parents=True, exist_ok=True)
    write_report_json(report_json, report)

    comparison = None
    comparison_path: Path | None = None
    if args.compare is not None:
        try:
            baseline_payload = load_json_report(args.compare)
        except (OSError, ValueError, TypeError) as error:
            print(json.dumps({"error": f"cannot load --compare report: {error}"}))
            return 2
        comparison = compare_reports(baseline_payload, report_to_dict(report))
        comparison_path = report_md.with_name(f"{report_md.stem}.compare.json")
        comparison_path.write_text(
            json.dumps(comparison_to_dict(comparison), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    write_markdown_report(report_md, report, comparison=comparison)

    executed = sum(len(suite.cases) for suite in report.suites)
    regressed = comparison is not None and bool(comparison.has_regressions)
    failed = report.overall_status in {"FAIL", "ERROR", "BUDGET_EXHAUSTED", "NOT_RUN"}
    if executed == 0:
        failed = True
    summary = {
        "overall": report.overall_status,
        "run_id": report.run.run_id,
        "suites": [suite.suite_id for suite in report.suites],
        "cases": executed,
        "report_json": str(report_json),
        "report_md": str(report_md),
    }
    if comparison_path is not None:
        summary["comparison_json"] = str(comparison_path)
        summary["comparison_regressions"] = len(comparison.regressions)
    if report.run.source.worktree_dirty:
        summary["worktree_dirty"] = True
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if args.fail_on_regression and (failed or regressed) else 0


def main() -> int:
    if sys.argv[1:2] == ["context"]:
        # ``benchmark`` is a backend-local package (pytest sets pythonpath, direct
        # script execution does not), so add the backend root before importing.
        backend_root = str(Path(__file__).resolve().parents[1])
        if backend_root not in sys.path:
            sys.path.insert(0, backend_root)
        from benchmark.context_cli import main_context

        return main_context(sys.argv[2:])
    parser = _build_parser()
    args = parser.parse_args()
    if _new_mode_flags(args):
        return _run_benchmark(args, parser)
    return _run_legacy(args, parser)


if __name__ == "__main__":
    raise SystemExit(main())
