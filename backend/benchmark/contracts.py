"""Stable data contracts for the benchmark infrastructure.

The benchmark is *evaluation infrastructure*: it lives outside ``harness_core``
and only consumes supported Harness/Host/Adapter interfaces.  Nothing in this
package may change Harness execution semantics to make a case pass.

Contracts in this module are the single source of truth for the JSON/Markdown
report shape.  Two independent dimensions are always kept apart:

* ``status``      - what happened to this evaluation attempt.
* ``reachability`` - what the result actually proves about production paths.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "2.0"

# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class ExecutionMode(StrEnum):
    """How the agent under test is driven."""

    FAKE = "fake"
    LIVE = "live"


class ResultStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    ERROR = "ERROR"
    SKIPPED = "SKIPPED"
    NOT_RUN = "NOT_RUN"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"


TERMINAL_STATUSES = frozenset(
    {
        ResultStatus.PASS,
        ResultStatus.FAIL,
        ResultStatus.ERROR,
        ResultStatus.SKIPPED,
        ResultStatus.NOT_RUN,
        ResultStatus.BUDGET_EXHAUSTED,
    }
)

EXECUTED_STATUSES = frozenset(
    {ResultStatus.PASS, ResultStatus.FAIL, ResultStatus.ERROR, ResultStatus.BUDGET_EXHAUSTED}
)


class Reachability(StrEnum):
    """What a result proves.  Independent from ``ResultStatus``.

    A fake-model PASS is never automatically promoted to live/production proof.
    """

    FAKE_VERIFIED = "FAKE_VERIFIED"
    INTEGRATION_VERIFIED = "INTEGRATION_VERIFIED"
    LIVE_VERIFIED = "LIVE_VERIFIED"
    NOT_REACHABLE = "NOT_REACHABLE"
    NOT_VERIFIED = "NOT_VERIFIED"


_REACHABILITY_ORDER = {
    Reachability.NOT_VERIFIED: 0,
    Reachability.NOT_REACHABLE: 1,
    Reachability.FAKE_VERIFIED: 2,
    Reachability.INTEGRATION_VERIFIED: 3,
    Reachability.LIVE_VERIFIED: 4,
}


def strongest_reachability(values: Sequence[Reachability]) -> Reachability:
    if not values:
        return Reachability.NOT_VERIFIED
    return max(values, key=lambda item: _REACHABILITY_ORDER[item])


class SuiteKind(StrEnum):
    SCENARIO = "scenario"
    CONTRACTS = "contracts"
    RECOVERY = "recovery"
    QUALITY = "quality"
    CONTEXT = "context"
    EXTERNAL = "external"


class AssemblyKind(StrEnum):
    """Supported composition entry points."""

    HOST_CONTROL_API = "host.control_api"
    HOST_HTTP = "host.http"
    PYTEST_SUITE = "pytest.suite"
    EXTERNAL_ADAPTER = "external.adapter"


class AssertionKind(StrEnum):
    CONTRACT = "contract"
    STATE = "state"
    EFFECT = "effect"
    EVENT = "event"
    SAFETY = "safety"
    OUTCOME = "outcome"
    METRIC = "metric"


class ErrorCategory(StrEnum):
    HARNESS = "harness"
    MODEL = "model"
    ENVIRONMENT = "environment"
    BUDGET = "budget"
    DATASET = "dataset"
    ADAPTER = "adapter"
    SCORER = "scorer"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"


class CostSource(StrEnum):
    PROVIDER_REPORTED = "provider_reported"
    ESTIMATED = "estimated"
    UNAVAILABLE = "unavailable"


# Failure taxonomy used for reporting and historical comparison.
FAILURE_TASK = "task_failure"
FAILURE_ASSERTION = "assertion_failure"
FAILURE_HARNESS = "harness_error"
FAILURE_MODEL = "model_error"
FAILURE_ENVIRONMENT = "environment_error"
FAILURE_BUDGET = "budget_exhausted"
FAILURE_TIMEOUT = "timeout"
FAILURE_ADAPTER = "adapter_error"
FAILURE_DATASET = "dataset_error"
FAILURE_LIVE_OPT_IN = "live_opt_in_required"
FAILURE_NOT_REACHABLE = "not_reachable"
FAILURE_SKIPPED = "skipped"
FAILURE_WARMUP = "warmup_failed"


# ---------------------------------------------------------------------------
# Provenance snapshots
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SourceSnapshot:
    git_commit: str | None
    git_branch: str | None
    worktree_dirty: bool | None
    dirty_paths: tuple[str, ...]
    source_digest: str
    runner_version: str


@dataclass(frozen=True, slots=True)
class DatasetIdentity:
    dataset_id: str
    version: str
    sha256: str
    path: str | None
    case_count: int


@dataclass(frozen=True, slots=True)
class HarnessSnapshot:
    assembly: str
    model_provider: str | None
    model_id: str | None
    model_profile: str | None
    policy_version: str | None
    budget_mode: str | None
    run_budget: Mapping[str, Any]
    context_limit_tokens: int | None
    compaction_policy: str
    settings: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EnvironmentSnapshot:
    python_version: str
    platform: str
    harness_versions: Mapping[str, str | None]
    dependency_versions: Mapping[str, str]
    isolated_data_dir: str | None
    network_policy: str


@dataclass(frozen=True, slots=True)
class BudgetLimits:
    max_cases: int | None = None
    max_total_tokens: int | None = None
    max_cost_usd: float | None = None
    max_total_duration_seconds: float | None = None
    per_case_max_steps: int | None = None


@dataclass(frozen=True, slots=True)
class RunManifest:
    schema_version: str
    benchmark_version: str
    run_id: str
    created_at: str
    execution_mode: ExecutionMode
    repeat: int
    seed: int
    suites: tuple[str, ...]
    source: SourceSnapshot
    datasets: tuple[DatasetIdentity, ...]
    harness: HarnessSnapshot
    environment: EnvironmentSnapshot
    budget: BudgetLimits
    config_set: str | None = None
    labels: Mapping[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Case-level results
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CaseMetrics:
    """Per-case measurements.

    ``None`` means "not available", never zero.  Tool executions are counted
    from committed tool results, not from model proposals or event volume.
    """

    model_calls: int | None = None
    tool_calls: int | None = None
    successful_tool_calls: int | None = None
    failed_tool_calls: int | None = None
    unknown_outcome_calls: int | None = None
    approval_requests: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd: float | None = None
    cost_source: str = CostSource.UNAVAILABLE.value
    duration_ms: int | None = None
    steps: int | None = None
    event_count: int | None = None
    compaction_count: int | None = None
    effects_applied: int | None = None
    recovery_attempts: int | None = None
    artifact_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class AssertionResult:
    name: str
    kind: AssertionKind
    passed: bool
    detail: str | None = None
    evidence: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RunError:
    category: ErrorCategory
    code: str
    message: str
    retryable: bool | None = None
    source: str | None = None


@dataclass(frozen=True, slots=True)
class CaseResult:
    case_id: str
    suite_id: str
    execution_mode: ExecutionMode
    entry: str
    assembly: str
    status: ResultStatus
    reachability: Reachability
    task_success: bool | None
    final_disposition: str | None
    run_id: str | None
    session_id: str | None
    journal_reference: str | None
    repeat_index: int
    sample_index: int
    metrics: CaseMetrics
    assertions: tuple[AssertionResult, ...] = ()
    errors: tuple[RunError, ...] = ()
    failure_types: tuple[str, ...] = ()
    artifact_dir: str | None = None
    notes: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


# ---------------------------------------------------------------------------
# Suite / report level
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AggregateMetrics:
    repeat: int = 1
    case_count: int = 0
    executed_cases: int = 0
    passed_cases: int = 0
    failed_cases: int = 0
    error_cases: int = 0
    skipped_cases: int = 0
    not_run_cases: int = 0
    budget_exhausted_cases: int = 0
    total_samples: int = 0
    successful_samples: int = 0
    pass_at_1: float | None = None
    pass_at_k: float | None = None
    total_input_tokens: int | None = None
    total_output_tokens: int | None = None
    total_cached_input_tokens: int | None = None
    total_cost_usd: float | None = None
    tokens_per_success: float | None = None
    cost_per_success: float | None = None
    latency_p50_ms: float | None = None
    latency_p95_ms: float | None = None
    recovery_success_rate: float | None = None
    safety_violations: int = 0
    failure_types: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SuiteResult:
    suite_id: str
    suite_kind: SuiteKind
    title: str
    dataset: DatasetIdentity | None
    repeat: int
    execution_mode: ExecutionMode
    cases: tuple[CaseResult, ...]
    aggregate: AggregateMetrics
    reachability: Reachability = Reachability.NOT_VERIFIED
    skipped_reason: str | None = None


@dataclass(frozen=True, slots=True)
class BenchmarkReport:
    schema_version: str
    benchmark_version: str
    run: RunManifest
    suites: tuple[SuiteResult, ...]
    aggregate: AggregateMetrics
    overall_status: ResultStatus
    generated_at: str
    notes: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def to_jsonable(value: Any) -> Any:
    """Recursively convert contract objects to JSON-safe primitives."""

    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    if hasattr(value, "__dataclass_fields__"):
        return {key: to_jsonable(item) for key, item in asdict(value).items()}
    if isinstance(value, Path):
        return str(value)
    return value


def report_to_dict(report: BenchmarkReport) -> dict[str, Any]:
    payload = to_jsonable(report)
    assert isinstance(payload, dict)
    return payload


def write_report_json(path: Path, report: BenchmarkReport) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = report_to_dict(report)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def load_report(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"report root must be an object: {path}")
    return payload


def case_success(case: CaseResult) -> bool:
    return case.status is ResultStatus.PASS and case.task_success is not False


def iter_cases(report_suites: Sequence[SuiteResult]) -> list[CaseResult]:
    return [case for suite in report_suites for case in suite.cases]


__all__ = [
    "SCHEMA_VERSION",
    "AggregateMetrics",
    "AssertionKind",
    "AssertionResult",
    "AssemblyKind",
    "BenchmarkReport",
    "BudgetLimits",
    "CaseMetrics",
    "CaseResult",
    "CostSource",
    "DatasetIdentity",
    "EnvironmentSnapshot",
    "ErrorCategory",
    "ExecutionMode",
    "FAILURE_ADAPTER",
    "FAILURE_ASSERTION",
    "FAILURE_BUDGET",
    "FAILURE_DATASET",
    "FAILURE_ENVIRONMENT",
    "FAILURE_HARNESS",
    "FAILURE_LIVE_OPT_IN",
    "FAILURE_MODEL",
    "FAILURE_NOT_REACHABLE",
    "FAILURE_SKIPPED",
    "FAILURE_TASK",
    "FAILURE_TIMEOUT",
    "FAILURE_WARMUP",
    "HarnessSnapshot",
    "Reachability",
    "ResultStatus",
    "RunError",
    "RunManifest",
    "SourceSnapshot",
    "SuiteKind",
    "SuiteResult",
    "EXECUTED_STATUSES",
    "TERMINAL_STATUSES",
    "case_success",
    "iter_cases",
    "load_report",
    "report_to_dict",
    "strongest_reachability",
    "to_jsonable",
    "write_report_json",
]
