"""Benchmark runner.

The runner is the only component that owns suite selection, repetition,
benchmark-level budget admission, provenance collection and report assembly. It
calls the existing Host composition / Control API through the scenario adapter,
the pinned pytest subsets through the pytest adapter and the external benchmark
adapter for external suites. It never re-implements Harness execution.

Execution modes:
- ``fake``: deterministic ScriptedModel cases only; no network, no cost.
- ``live``: requires an explicit opt-in (``allow_live``), a configured external
  model endpoint and a benchmark budget; the live gateway is wrapped so every
  model call is admitted against the suite budget before it is issued.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchmark.adapters.external import ExternalAdapterError, adapter_for
from benchmark.adapters.live import (
    LiveModeUnavailable,
    load_live_model,
    validate_live_mode,
)
from benchmark.adapters.pytest_suite import PytestSuiteError, run_pytest_suite
from benchmark.adapters.scenario_agent import (
    ScenarioAgentAdapter,
    ScenarioExecutionError,
    ScenarioObservation,
)
from benchmark.budget import (
    BudgetExhaustedError,
    SuiteBudgetController,
    estimate_tokens,
    merge_profile_budget,
)
from benchmark.contracts import (
    FAILURE_ADAPTER,
    FAILURE_BUDGET,
    FAILURE_ENVIRONMENT,
    FAILURE_LIVE_OPT_IN,
    FAILURE_NOT_REACHABLE,
    FAILURE_TIMEOUT,
    SCHEMA_VERSION,
    AssemblyKind,
    BenchmarkReport,
    BudgetLimits,
    CaseMetrics,
    CaseResult,
    DatasetIdentity,
    ErrorCategory,
    ExecutionMode,
    Reachability,
    ResultStatus,
    RunError,
    RunManifest,
    SuiteKind,
    SuiteResult,
    strongest_reachability,
)
from benchmark.datasets import SUITES_ROOT, ScenarioCase, SuiteManifest, select_suites
from benchmark.environment.isolated import (
    create_case_environment,
    discard_case_environment,
)
from benchmark.metrics.aggregate import aggregate_cases, aggregate_suites
from benchmark.provenance import (
    BENCHMARK_VERSION,
    collect_environment_snapshot,
    collect_source_snapshot,
    harness_snapshot,
)
from benchmark.scoring.scenario import ScenarioScoring, score_scenario

DEFAULT_ARTIFACTS_ROOT = Path(__file__).resolve().parents[1] / ".artifacts" / "evals" / "benchmark"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FAKE_MODEL_PROFILE = "fake-a"
LIVE_MODEL_PROFILE = "external"
BENCHMARK_MODEL_PROVIDER = "benchmark.scripted"
BENCHMARK_MODEL_ID = "scripted-v2"


@dataclass(frozen=True, slots=True)
class RunOptions:
    """Everything that identifies and bounds one benchmark run."""

    suites: tuple[str, ...]
    mode: ExecutionMode = ExecutionMode.FAKE
    repeat: int = 1
    seed: int = 0
    budget: BudgetLimits = field(default_factory=BudgetLimits)
    artifacts_dir: Path | None = None
    allow_live: bool = False
    allow_external: bool = False
    labels: Mapping[str, str] = field(default_factory=dict)
    config_set: str | None = None
    suite_root: Path | None = None
    repository_root: Path = REPOSITORY_ROOT
    environ: Mapping[str, str] | None = None
    # Context-engineering benchmark (schema 2.1) options. Defaults keep every
    # legacy scenario/contracts/recovery/quality run byte-identical.
    profile: str | None = None
    case_ids: tuple[str, ...] = ()
    replay: bool = False
    replay_source: Path | None = None
    replay_baseline: str | None = None
    warmup: int = 0
    request_interval_ms: int = 0
    allow_paid: bool = False


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _new_run_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def _budget_dict(limits: BudgetLimits) -> dict[str, Any]:
    return {
        "max_cases": limits.max_cases,
        "max_total_tokens": limits.max_total_tokens,
        "max_cost_usd": limits.max_cost_usd,
        "max_total_duration_seconds": limits.max_total_duration_seconds,
        "per_case_max_steps": limits.per_case_max_steps,
    }


def _error_from_scenario(exc: ScenarioExecutionError) -> RunError:
    return exc.to_run_error()


def _budget_case(
    case: ScenarioCase,
    suite: SuiteManifest,
    repeat_index: int,
    *,
    reason: str,
    mode: ExecutionMode,
) -> CaseResult:
    error = RunError(
        category=ErrorCategory.BUDGET,
        code="suite_budget_exhausted",
        message=reason,
        retryable=False,
        source="runner",
    )
    return CaseResult(
        case_id=case.case_id,
        suite_id=suite.suite_id,
        execution_mode=mode,
        entry=case.entry,
        assembly=AssemblyKind.HOST_CONTROL_API.value,
        status=ResultStatus.BUDGET_EXHAUSTED,
        reachability=Reachability.NOT_VERIFIED,
        task_success=False,
        final_disposition=None,
        run_id=None,
        session_id=None,
        journal_reference=None,
        repeat_index=repeat_index,
        sample_index=0,
        metrics=CaseMetrics(cost_source="unavailable"),
        errors=(error,),
        failure_types=(FAILURE_BUDGET,),
        notes="not executed: benchmark suite budget exhausted",
    )


def _not_run_case(
    case: ScenarioCase,
    suite: SuiteManifest,
    repeat_index: int,
    *,
    reason: str,
    failure_type: str = FAILURE_LIVE_OPT_IN,
    reachability: Reachability = Reachability.NOT_VERIFIED,
    mode: ExecutionMode = ExecutionMode.FAKE,
) -> CaseResult:
    error = RunError(
        category=ErrorCategory.ADAPTER,
        code=failure_type,
        message=reason,
        retryable=False,
        source="runner",
    )
    return CaseResult(
        case_id=case.case_id,
        suite_id=suite.suite_id,
        execution_mode=mode,
        entry=case.entry,
        assembly=AssemblyKind.HOST_CONTROL_API.value,
        status=ResultStatus.NOT_RUN,
        reachability=reachability,
        task_success=None,
        final_disposition=None,
        run_id=None,
        session_id=None,
        journal_reference=None,
        repeat_index=repeat_index,
        sample_index=0,
        metrics=CaseMetrics(cost_source="unavailable"),
        errors=(error,),
        failure_types=(failure_type,),
        notes=reason,
    )


def _case_result(
    case: ScenarioCase,
    suite: SuiteManifest,
    observation: ScenarioObservation,
    scoring: ScenarioScoring,
    *,
    mode: ExecutionMode,
    reachability: Reachability,
    repeat_index: int,
    artifact_dir: Path,
    started_at: str,
) -> CaseResult:
    finished_at = _utc_now()
    return CaseResult(
        case_id=case.case_id,
        suite_id=suite.suite_id,
        execution_mode=mode,
        entry=case.entry,
        assembly=observation.assembly,
        status=scoring.status,
        reachability=reachability,
        task_success=scoring.task_success,
        final_disposition=observation.final_disposition,
        run_id=observation.run_ids[-1] if observation.run_ids else None,
        session_id=observation.session_id,
        journal_reference=observation.journal_reference,
        repeat_index=repeat_index,
        sample_index=0,
        metrics=observation.metrics,
        assertions=scoring.assertions,
        errors=scoring.errors,
        failure_types=scoring.failure_types,
        artifact_dir=str(artifact_dir),
        started_at=started_at,
        finished_at=finished_at,
    )


def _error_case(
    case: ScenarioCase,
    suite: SuiteManifest,
    exc: Exception,
    *,
    mode: ExecutionMode,
    repeat_index: int,
    artifact_dir: Path,
    started_at: str,
) -> CaseResult:
    if isinstance(exc, ScenarioExecutionError):
        error = _error_from_scenario(exc)
    elif isinstance(exc, TimeoutError):
        error = RunError(
            category=ErrorCategory.TIMEOUT,
            code="case_timeout",
            message=str(exc) or "case timed out",
            retryable=False,
            source="runner",
        )
    else:
        error = RunError(
            category=ErrorCategory.ENVIRONMENT,
            code=type(exc).__name__,
            message=str(exc),
            retryable=False,
            source="runner",
        )
    failure_types = (
        FAILURE_TIMEOUT if error.category is ErrorCategory.TIMEOUT else FAILURE_ENVIRONMENT
    )
    return CaseResult(
        case_id=case.case_id,
        suite_id=suite.suite_id,
        execution_mode=mode,
        entry=case.entry,
        assembly=AssemblyKind.HOST_CONTROL_API.value,
        status=ResultStatus.ERROR,
        reachability=Reachability.NOT_VERIFIED,
        task_success=None,
        final_disposition=None,
        run_id=None,
        session_id=None,
        journal_reference=None,
        repeat_index=repeat_index,
        sample_index=0,
        metrics=CaseMetrics(cost_source="unavailable"),
        errors=(error,),
        failure_types=(failure_types,),
        artifact_dir=str(artifact_dir),
        started_at=started_at,
        finished_at=_utc_now(),
    )


class _RecordingBudgetGateway:
    """Delegating model gateway that records requests and admits each call."""

    def __init__(self, gateway: Any, controller: SuiteBudgetController) -> None:
        self._gateway = gateway
        self._controller = controller
        self.requests: list[Any] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._gateway, name)

    async def infer(self, request: Any) -> Any:
        prompt_text = "".join(message.content for message in getattr(request, "messages", ()))
        decision = self._controller.reserve_tokens_for_call(estimate_tokens(prompt_text))
        if decision.denied:
            raise BudgetExhaustedError(decision.reason or "suite budget exhausted")
        self.requests.append(request)
        response = await self._gateway.infer(request)
        usage = getattr(response, "usage", None)
        cost_usd: float | None = None
        if usage is not None and usage.cost_usd_micros is not None:
            cost_usd = usage.cost_usd_micros / 1_000_000
        self._controller.record_model_call(
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            cost_usd=cost_usd,
        )
        return response


def _live_model_factory(
    controller: SuiteBudgetController, environ: Mapping[str, str] | None
) -> Callable[[ScenarioCase], Any]:
    def build(_case: ScenarioCase) -> Any:
        live = load_live_model(environ, require_budget=True)
        return _RecordingBudgetGateway(live.gateway, controller)

    return build


class BenchmarkRunner:
    """Runs selected suites and returns one normalized report."""

    def __init__(self, options: RunOptions) -> None:
        self._options = options
        self._controller = SuiteBudgetController(options.budget)
        self._notes: list[str] = []

    async def run(self) -> BenchmarkReport:
        options = self._options
        root = options.suite_root if options.suite_root is not None else SUITES_ROOT
        manifests = select_suites(options.suites, root=root)
        if options.profile is not None:
            for manifest in manifests:
                dataset = manifest.context_dataset
                if dataset is None:
                    continue
                merged = merge_profile_budget(
                    self._controller.limits, dataset.profile_budget(options.profile)
                )
                if merged != self._controller.limits:
                    self._controller = SuiteBudgetController(merged)
                break
        run_id = _new_run_id()
        artifacts_dir = Path(options.artifacts_dir or DEFAULT_ARTIFACTS_ROOT) / run_id
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        suites: list[SuiteResult] = []
        for manifest in manifests:
            suites.append(await self._run_suite(manifest, artifacts_dir))
        source = collect_source_snapshot(options.repository_root)
        if source.worktree_dirty:
            self._notes.append(
                "worktree had uncommitted changes; source_digest covers the modified "
                f"benchmark sources ({len(source.dirty_paths)} paths)"
            )
        environment = collect_environment_snapshot(
            isolated_data_dir=artifacts_dir, network_policy="blocked"
        )
        datasets: list[DatasetIdentity] = []
        for manifest in manifests:
            identity = manifest.dataset_identity()
            if identity is not None:
                datasets.append(identity)
        harness = harness_snapshot(
            assembly=_assembly_for(manifests),
            model_provider=(
                BENCHMARK_MODEL_PROVIDER if options.mode is ExecutionMode.FAKE else "external"
            ),
            model_id=(BENCHMARK_MODEL_ID if options.mode is ExecutionMode.FAKE else None),
            model_profile=(
                FAKE_MODEL_PROFILE if options.mode is ExecutionMode.FAKE else LIVE_MODEL_PROFILE
            ),
            policy_version="local-v1",
            budget_mode=_harness_budget_mode(manifests),
            run_budget=_budget_dict(options.budget),
            context_limit_tokens=4096,
            compaction_policy="deterministic-context-builder-v1",
            settings={"seed": str(options.seed)},
        )
        run_manifest = RunManifest(
            schema_version=SCHEMA_VERSION,
            benchmark_version=BENCHMARK_VERSION,
            run_id=run_id,
            created_at=_utc_now(),
            execution_mode=options.mode,
            repeat=options.repeat,
            seed=options.seed,
            suites=tuple(s.suite_id for s in manifests),
            source=source,
            datasets=tuple(datasets),
            harness=harness,
            environment=environment,
            budget=options.budget,
            config_set=options.config_set,
            labels=dict(options.labels),
        )
        aggregate = aggregate_suites(suites)
        report = BenchmarkReport(
            schema_version=SCHEMA_VERSION,
            benchmark_version=BENCHMARK_VERSION,
            run=run_manifest,
            suites=tuple(suites),
            aggregate=aggregate,
            overall_status=_overall_status(suites),
            generated_at=_utc_now(),
            notes=tuple(self._notes + self._budget_notes()),
        )
        return report

    # -- suite dispatch ------------------------------------------------------

    async def _run_suite(self, manifest: SuiteManifest, artifacts_root: Path) -> SuiteResult:
        suite_dir = artifacts_root / manifest.suite_id
        suite_dir.mkdir(parents=True, exist_ok=True)
        if manifest.kind is SuiteKind.CONTRACTS or manifest.kind is SuiteKind.RECOVERY:
            return self._run_pytest_suite(manifest, suite_dir)
        if manifest.kind is SuiteKind.SCENARIO:
            return await self._run_scenario_suite(manifest, suite_dir)
        if manifest.kind is SuiteKind.QUALITY:
            return await self._run_quality_suite(manifest, suite_dir)
        if manifest.kind is SuiteKind.CONTEXT:
            return await self._run_context_suite(manifest, suite_dir)
        if manifest.kind is SuiteKind.EXTERNAL:
            return self._run_external_suite(manifest, suite_dir)
        raise AssertionError(f"unsupported suite kind: {manifest.kind}")

    async def _run_context_suite(self, manifest: SuiteManifest, suite_dir: Path) -> SuiteResult:
        from benchmark.context_runner import run_context_suite

        return await run_context_suite(
            manifest=manifest,
            suite_dir=suite_dir,
            options=self._options,
            controller=self._controller,
        )

    def _run_pytest_suite(self, manifest: SuiteManifest, suite_dir: Path) -> SuiteResult:
        try:
            result = run_pytest_suite(
                manifest,
                execution_mode=self._options.mode,
                workdir=suite_dir / "pytest",
            )
        except PytestSuiteError as exc:
            return _failed_suite(manifest, self._options.mode, exc, FAILURE_ADAPTER)
        for case in result.cases:
            self._controller.record_case(case.metrics)
        return result

    async def _run_scenario_suite(self, manifest: SuiteManifest, suite_dir: Path) -> SuiteResult:
        if manifest.dataset is None:
            raise AssertionError(f"scenario suite {manifest.suite_id!r} has no dataset")
        if self._options.mode is ExecutionMode.LIVE:
            return await self._run_live_suite(manifest, suite_dir)
        return await self._run_fake_suite(manifest, suite_dir)

    async def _run_fake_suite(self, manifest: SuiteManifest, suite_dir: Path) -> SuiteResult:
        assert manifest.dataset is not None
        adapter = ScenarioAgentAdapter()
        repeat = max(1, self._options.repeat or manifest.repeat)
        cases: list[CaseResult] = []
        stopped: str | None = None
        for repeat_index in range(repeat):
            for case in manifest.dataset.cases:
                if stopped is not None:
                    cases.append(
                        _budget_case(
                            case, manifest, repeat_index, reason=stopped, mode=self._options.mode
                        )
                    )
                    continue
                admission = self._controller.note_case_started()
                if admission.denied:
                    stopped = admission.reason or "suite budget exhausted"
                    cases.append(
                        _budget_case(
                            case, manifest, repeat_index, reason=stopped, mode=self._options.mode
                        )
                    )
                    continue
                cases.append(
                    await self._execute_case(adapter, case, manifest, suite_dir, repeat_index)
                )
        return _suite_result(manifest, cases, repeat, self._options.mode)

    async def _run_quality_suite(self, manifest: SuiteManifest, suite_dir: Path) -> SuiteResult:
        assert manifest.dataset is not None
        if self._options.mode is not ExecutionMode.LIVE:
            reason = (
                "quality suite requires live models; run with --mode live and "
                "explicit --allow-live after configuring HARNESS_MODEL_*"
            )
            cases = [
                _not_run_case(case, manifest, 0, reason=reason, mode=self._options.mode)
                for case in manifest.dataset.cases
            ]
            return _suite_result(manifest, cases, 1, self._options.mode)
        return await self._run_live_suite(manifest, suite_dir)

    async def _run_live_suite(self, manifest: SuiteManifest, suite_dir: Path) -> SuiteResult:
        assert manifest.dataset is not None
        if not self._options.allow_live:
            reason = "live model execution requires explicit --allow-live opt-in"
            blocked = [
                _not_run_case(case, manifest, 0, reason=reason, mode=self._options.mode)
                for case in manifest.dataset.cases
            ]
            return _suite_result(manifest, blocked, 1, self._options.mode)
        try:
            validate_live_mode(
                self._options.environ,
                budget_configured=_live_budget_configured(self._options.budget),
            )
        except LiveModeUnavailable as exc:
            blocked = [
                _not_run_case(case, manifest, 0, reason=str(exc), mode=self._options.mode)
                for case in manifest.dataset.cases
            ]
            return _suite_result(manifest, blocked, 1, self._options.mode)
        adapter = ScenarioAgentAdapter(
            model_override=_live_model_factory(self._controller, self._options.environ)
        )
        repeat = max(1, self._options.repeat or manifest.repeat)
        cases: list[CaseResult] = []
        stopped: str | None = None
        for repeat_index in range(repeat):
            for case in manifest.dataset.cases:
                if stopped is not None:
                    cases.append(
                        _budget_case(
                            case, manifest, repeat_index, reason=stopped, mode=self._options.mode
                        )
                    )
                    continue
                admission = self._controller.note_case_started()
                if admission.denied:
                    stopped = admission.reason or "suite budget exhausted"
                    cases.append(
                        _budget_case(
                            case, manifest, repeat_index, reason=stopped, mode=self._options.mode
                        )
                    )
                    continue
                cases.append(
                    await self._execute_case(adapter, case, manifest, suite_dir, repeat_index)
                )
        return _suite_result(manifest, cases, repeat, self._options.mode)

    def _run_external_suite(self, manifest: SuiteManifest, suite_dir: Path) -> SuiteResult:
        if not self._options.allow_external:
            reason = (
                "external benchmark suites require explicit --allow-external and the "
                "official dependency/environment; nothing was executed"
            )
            case = ScenarioCase(
                case_id=f"{manifest.suite_id}:external",
                title=manifest.title,
                tags=(),
                environment=_empty_environment(),
                flow="single_turn",
                model=_empty_model(),
                user_turns=(),
                approvals=(),
                faults={},
                budget={},
                assertions=_empty_assertions(),
            )
            cases = [
                _not_run_case(
                    case,
                    manifest,
                    0,
                    reason=reason,
                    failure_type=FAILURE_NOT_REACHABLE,
                    reachability=Reachability.NOT_REACHABLE,
                )
            ]
            return _suite_result(manifest, cases, 1, self._options.mode)
        try:
            adapter = adapter_for(manifest)
            return adapter.run_suite(manifest, execution_mode=self._options.mode)
        except ExternalAdapterError as exc:
            return _failed_suite(manifest, self._options.mode, exc, FAILURE_ADAPTER)

    # -- single case ---------------------------------------------------------

    async def _execute_case(
        self,
        adapter: ScenarioAgentAdapter,
        case: ScenarioCase,
        manifest: SuiteManifest,
        suite_dir: Path,
        repeat_index: int,
    ) -> CaseResult:
        suffix = "" if repeat_index == 0 else f"-r{repeat_index}"
        artifact_dir = suite_dir / f"{_safe_name(case.case_id)}{suffix}"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        started_at = _utc_now()
        environment = create_case_environment(
            artifact_dir,
            case_id=case.case_id,
            repeat_index=repeat_index,
            fixture=case.environment.fixture,
        )
        try:
            observation = await adapter.execute(case, environment, artifact_dir)
        except Exception as exc:  # noqa: BLE001 - classified into RunError below
            discard_case_environment(environment)
            return _error_case(
                case,
                manifest,
                exc,
                mode=self._options.mode,
                repeat_index=repeat_index,
                artifact_dir=artifact_dir,
                started_at=started_at,
            )
        scoring = score_scenario(case, observation)
        discard_case_environment(environment)
        result = _case_result(
            case,
            manifest,
            observation,
            scoring,
            mode=self._options.mode,
            reachability=manifest.default_reachability(self._options.mode),
            repeat_index=repeat_index,
            artifact_dir=artifact_dir,
            started_at=started_at,
        )
        self._controller.record_case(result.metrics)
        return result

    # -- notes ---------------------------------------------------------------

    def _budget_notes(self) -> list[str]:
        notes = list(self._notes)
        snapshot = self._controller.snapshot()
        notes.append(f"budget admission: {snapshot.reservation_note}")
        if snapshot.exhausted_reason:
            notes.append(f"budget exhausted: {snapshot.exhausted_reason}")
        if snapshot.unknown_usage_calls:
            notes.append(
                f"{snapshot.unknown_usage_calls} model calls reported no provider token usage; "
                "token totals are unavailable rather than zero"
            )
        if snapshot.unknown_cost_calls:
            notes.append(
                f"{snapshot.unknown_cost_calls} model calls reported no provider cost; "
                "cost totals are unavailable rather than zero"
            )
        return notes


def _bounded(case: ScenarioCase) -> bool:
    return bool(case.budget)


def _harness_budget_mode(manifests: Sequence[SuiteManifest]) -> str:
    for manifest in manifests:
        for case in _dataset_cases(manifest):
            if _bounded(case):
                return "bounded"
    return "unbounded"


def _dataset_cases(manifest: SuiteManifest) -> tuple[ScenarioCase, ...]:
    return manifest.dataset.cases if manifest.dataset is not None else ()


def _assembly_for(manifests: Sequence[SuiteManifest]) -> str:
    assemblies = {
        manifest.assembly or AssemblyKind.HOST_CONTROL_API.value for manifest in manifests
    }
    return ",".join(sorted(assemblies))


def _live_budget_configured(limits: BudgetLimits) -> bool:
    return limits.max_cases is not None or limits.max_cost_usd is not None


def _overall_status(suites: Sequence[SuiteResult]) -> ResultStatus:
    cases = [case for suite in suites for case in suite.cases]
    statuses = {case.status for case in cases}
    if ResultStatus.ERROR in statuses:
        return ResultStatus.ERROR
    if ResultStatus.BUDGET_EXHAUSTED in statuses:
        return ResultStatus.BUDGET_EXHAUSTED
    if any(not suite.cases for suite in suites):
        return ResultStatus.FAIL
    if ResultStatus.FAIL in statuses:
        return ResultStatus.FAIL
    if ResultStatus.PASS in statuses:
        return ResultStatus.PASS
    if ResultStatus.SKIPPED in statuses:
        return ResultStatus.SKIPPED
    return ResultStatus.NOT_RUN


def _suite_result(
    manifest: SuiteManifest,
    cases: Sequence[CaseResult],
    repeat: int,
    mode: ExecutionMode,
) -> SuiteResult:
    case_tuple = tuple(cases)
    reachability = strongest_reachability(tuple(case.reachability for case in case_tuple))
    return SuiteResult(
        suite_id=manifest.suite_id,
        suite_kind=manifest.kind,
        title=manifest.title,
        dataset=manifest.dataset_identity(),
        repeat=repeat,
        execution_mode=mode,
        cases=case_tuple,
        aggregate=aggregate_cases(case_tuple, repeat=repeat),
        reachability=reachability,
    )


def _failed_suite(
    manifest: SuiteManifest,
    mode: ExecutionMode,
    exc: Exception,
    failure_type: str,
) -> SuiteResult:
    error = RunError(
        category=ErrorCategory.ADAPTER,
        code=type(exc).__name__,
        message=str(exc),
        retryable=False,
        source="runner",
    )
    case = CaseResult(
        case_id=f"{manifest.suite_id}:adapter",
        suite_id=manifest.suite_id,
        execution_mode=mode,
        entry="benchmark.adapter",
        assembly=manifest.assembly or AssemblyKind.PYTEST_SUITE.value,
        status=ResultStatus.ERROR,
        reachability=Reachability.NOT_VERIFIED,
        task_success=None,
        final_disposition=None,
        run_id=None,
        session_id=None,
        journal_reference=None,
        repeat_index=0,
        sample_index=0,
        metrics=CaseMetrics(cost_source="unavailable"),
        errors=(error,),
        failure_types=(failure_type,),
        notes=f"suite failed to run: {exc}",
    )
    return SuiteResult(
        suite_id=manifest.suite_id,
        suite_kind=manifest.kind,
        title=manifest.title,
        dataset=manifest.dataset_identity(),
        repeat=manifest.repeat,
        execution_mode=mode,
        cases=(case,),
        aggregate=aggregate_cases((case,), repeat=manifest.repeat),
        reachability=Reachability.NOT_VERIFIED,
    )


def _safe_name(value: str) -> str:
    return "".join(char if char.isalnum() or char in "-_." else "_" for char in value) or "case"


def _empty_environment() -> Any:
    from benchmark.datasets import EnvironmentSpec

    return EnvironmentSpec()


def _empty_model() -> Any:
    from benchmark.datasets import ModelSpec

    return ModelSpec(
        provider_id="benchmark.external", model_id="none", behavior="scripted", turns=()
    )


def _empty_assertions() -> Any:
    from benchmark.datasets import ScenarioAssertions

    return ScenarioAssertions()


async def run_benchmark(options: RunOptions) -> BenchmarkReport:
    """Run the selected suites and return the normalized report."""

    return await BenchmarkRunner(options).run()


__all__ = ["BenchmarkRunner", "DEFAULT_ARTIFACTS_ROOT", "RunOptions", "run_benchmark"]
