"""P4 external benchmark adapter interface and the τ²-bench adapter.

External benchmarks (currently τ²-bench) are **opt-in and never fetched
automatically**.  The operator must provide the official dataset locally and
install the official environment/scorer separately; this module only loads a
local tasks file, preserves the raw task plus its digest, and reports honestly
that nothing official was executed.

No code path here instantiates an official τ² environment, imports the ``tau2``
package, or touches the network.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from benchmark.contracts import (
    FAILURE_NOT_REACHABLE,
    CaseMetrics,
    CaseResult,
    CostSource,
    ErrorCategory,
    ExecutionMode,
    Reachability,
    ResultStatus,
    RunError,
    SuiteResult,
)
from benchmark.datasets import (
    BACKEND_ROOT,
    SuiteManifest,
    canonical_digest,
)

OFFICIAL_UNAVAILABLE_REASON = "official tau2 environment/scorer not installed in this workspace"
OFFICIAL_EXECUTION_DISABLED_REASON = (
    "official tau2 runner execution is opt-in only; this adapter never executes it"
)
SKIPPED_REASON = "official τ² environment/scorer unavailable; adapter interface verified only"

_TAU2_CONFIG_KEYS = frozenset(
    {
        "data_dir",
        "tasks_file",
        "official_scorer",
        "official_runner_command",
        "allow_network_downloads",
    }
)


class ExternalAdapterError(RuntimeError):
    """An external adapter is misconfigured or its local dataset is malformed."""


@dataclass(frozen=True, slots=True)
class ExternalTask:
    task_id: str
    domain: str | None
    raw: Mapping[str, Any]
    sha256: str
    source: str


@dataclass(frozen=True, slots=True)
class ExternalLoadResult:
    tasks: tuple[ExternalTask, ...]
    dataset_sha256: str
    source_path: str | None
    official_available: bool
    unavailable_reason: str | None


class ExternalBenchmarkAdapter(Protocol):
    """Minimal contract an external benchmark adapter must satisfy."""

    adapter_id: str

    def load(self) -> ExternalLoadResult: ...

    def run_suite(
        self, manifest: SuiteManifest, *, execution_mode: ExecutionMode
    ) -> SuiteResult: ...


class Tau2BenchAdapter:
    """Load τ²-shaped local tasks and emit honest NOT_RUN results.

    ``config`` comes from ``SuiteManifest.external.config``:

    * ``data_dir``                - required; relative paths resolve from ``backend/``
    * ``tasks_file``              - default ``tasks.json``, relative to ``data_dir``
    * ``official_scorer``         - optional scorer name, recorded but not executed
    * ``official_runner_command`` - optional command probed on disk (never executed)
    * ``allow_network_downloads`` - must be false
    """

    adapter_id = "tau2"

    def __init__(self, config: Mapping[str, Any]) -> None:
        if not isinstance(config, Mapping):
            raise ExternalAdapterError("tau2 adapter config must be an object")
        unknown = sorted(set(config) - _TAU2_CONFIG_KEYS)
        if unknown:
            raise ExternalAdapterError(
                f"tau2 adapter config has unsupported field(s): {', '.join(unknown)}"
            )
        if config.get("allow_network_downloads", False):
            raise ExternalAdapterError(
                "network download refused: benchmark adapters must not fetch datasets automatically"
            )
        data_dir = config.get("data_dir")
        if not isinstance(data_dir, str) or not data_dir.strip():
            raise ExternalAdapterError("tau2 adapter config requires a non-empty data_dir")
        tasks_file = config.get("tasks_file", "tasks.json")
        if not isinstance(tasks_file, str) or not tasks_file.strip():
            raise ExternalAdapterError("tau2 adapter config tasks_file must be a non-empty string")
        scorer = config.get("official_scorer")
        if scorer is not None and (not isinstance(scorer, str) or not scorer.strip()):
            raise ExternalAdapterError(
                "tau2 adapter config official_scorer must be null or a non-empty string"
            )
        runner = config.get("official_runner_command")
        if runner is not None and (not isinstance(runner, str) or not runner.strip()):
            raise ExternalAdapterError(
                "tau2 adapter config official_runner_command must be null or a non-empty string"
            )
        self._data_dir = Path(data_dir).expanduser()
        self._tasks_file = tasks_file
        self._official_scorer = scorer
        self._official_runner_command = runner

    # -- resolution -------------------------------------------------------

    @property
    def data_dir(self) -> Path:
        """``data_dir`` resolved relative to the backend root when not absolute."""

        if self._data_dir.is_absolute():
            return self._data_dir
        return (BACKEND_ROOT / self._data_dir).resolve()

    @property
    def tasks_path(self) -> Path:
        return self.data_dir / self._tasks_file

    # -- adapter protocol -------------------------------------------------

    def load(self) -> ExternalLoadResult:
        tasks_path = self.tasks_path
        official_available, unavailable_reason = self._official_state()
        if not tasks_path.is_file():
            return ExternalLoadResult(
                tasks=(),
                dataset_sha256=canonical_digest({"tasks": []}),
                source_path=None,
                official_available=official_available,
                unavailable_reason=unavailable_reason,
            )
        try:
            payload = json.loads(tasks_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as error:
            raise ExternalAdapterError(f"tau2 tasks file cannot be read: {tasks_path}") from error
        except json.JSONDecodeError as error:
            raise ExternalAdapterError(
                f"tau2 tasks file is not valid JSON: {tasks_path}"
            ) from error
        raw_tasks = _extract_task_list(payload, tasks_path)
        tasks = _parse_tasks(raw_tasks, tasks_path)
        return ExternalLoadResult(
            tasks=tasks,
            dataset_sha256=canonical_digest({"tasks": [dict(task.raw) for task in tasks]}),
            source_path=str(tasks_path),
            official_available=official_available,
            unavailable_reason=unavailable_reason,
        )

    def run_suite(self, manifest: SuiteManifest, *, execution_mode: ExecutionMode) -> SuiteResult:
        loaded = self.load()
        if not loaded.tasks:
            cases: tuple[CaseResult, ...] = ()
            skipped_reason = loaded.unavailable_reason or "tau2 tasks file produced no tasks"
        else:
            cases = tuple(
                _not_run_case(manifest, task, loaded.unavailable_reason, execution_mode)
                for task in loaded.tasks
            )
            skipped_reason = SKIPPED_REASON
        aggregate = _aggregate_cases(cases, repeat=manifest.repeat)
        return SuiteResult(
            suite_id=manifest.suite_id,
            suite_kind=manifest.kind,
            title=manifest.title,
            dataset=manifest.dataset_identity(),
            repeat=manifest.repeat,
            execution_mode=execution_mode,
            cases=cases,
            aggregate=aggregate,
            reachability=Reachability.NOT_VERIFIED,
            skipped_reason=skipped_reason,
        )

    # -- internals --------------------------------------------------------

    def _official_state(self) -> tuple[bool, str | None]:
        runner = self._official_runner_command
        if runner is None:
            return False, OFFICIAL_UNAVAILABLE_REASON
        if _command_on_disk(runner):
            return True, None
        return False, f"official tau2 runner command not found on disk: {runner}"


def adapter_for(manifest: SuiteManifest) -> ExternalBenchmarkAdapter:
    """Instantiate the adapter named by a suite manifest's external block."""

    external = manifest.external
    if external is None:
        raise ExternalAdapterError("suite manifest has no external adapter block")
    name = external.adapter.strip().casefold()
    if name == "tau2":
        return Tau2BenchAdapter(external.config)
    raise ExternalAdapterError(f"unknown external adapter: {external.adapter!r}")


def _extract_task_list(payload: Any, tasks_path: Path) -> Sequence[Any]:
    if isinstance(payload, Mapping):
        raw_tasks = payload.get("tasks")
        if not isinstance(raw_tasks, list):
            raise ExternalAdapterError(
                f"tau2 tasks JSON object requires a tasks array: {tasks_path}"
            )
        return raw_tasks
    if isinstance(payload, list):
        return payload
    raise ExternalAdapterError(f"tau2 tasks JSON must be an object or array: {tasks_path}")


def _parse_tasks(raw_tasks: Sequence[Any], tasks_path: Path) -> tuple[ExternalTask, ...]:
    tasks: list[ExternalTask] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_tasks):
        path = f"{tasks_path}:tasks[{index}]"
        if not isinstance(raw, Mapping):
            raise ExternalAdapterError(f"{path}: task must be an object")
        task_id = _task_id(raw, path)
        if task_id in seen:
            raise ExternalAdapterError(f"{path}: duplicate task id {task_id!r}")
        seen.add(task_id)
        domain = raw.get("domain")
        if domain is not None and (not isinstance(domain, str) or not domain.strip()):
            raise ExternalAdapterError(f"{path}.domain: expects a non-empty string or null")
        tasks.append(
            ExternalTask(
                task_id=task_id,
                domain=domain,
                raw=dict(raw),
                sha256=canonical_digest(raw),
                source=str(tasks_path),
            )
        )
    return tuple(tasks)


def _task_id(raw: Mapping[str, Any], path: str) -> str:
    for key in ("id", "task_id"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value
    raise ExternalAdapterError(f"{path}: task requires a non-empty string id or task_id")


def _command_on_disk(command: str) -> bool:
    if any(separator in command for separator in ("/", "\\")):
        candidate = Path(command).expanduser()
        return candidate.is_file()
    resolved = shutil.which(command)
    return resolved is not None


def _not_run_case(
    manifest: SuiteManifest,
    task: ExternalTask,
    unavailable_reason: str | None,
    execution_mode: ExecutionMode,
) -> CaseResult:
    return CaseResult(
        case_id=task.task_id,
        suite_id=manifest.suite_id,
        execution_mode=execution_mode,
        entry="external.tau2",
        assembly="external.adapter",
        status=ResultStatus.NOT_RUN,
        reachability=Reachability.NOT_VERIFIED,
        task_success=None,
        final_disposition=None,
        run_id=None,
        session_id=None,
        journal_reference=None,
        repeat_index=0,
        sample_index=0,
        metrics=CaseMetrics(cost_source=CostSource.UNAVAILABLE.value),
        assertions=(),
        errors=(
            RunError(
                category=ErrorCategory.ADAPTER,
                code="official_runner_unavailable",
                message=unavailable_reason or OFFICIAL_EXECUTION_DISABLED_REASON,
                source="external.tau2",
            ),
        ),
        failure_types=(FAILURE_NOT_REACHABLE,),
        artifact_dir=None,
        notes=task.task_id,
    )


def _aggregate_cases(cases: tuple[CaseResult, ...], *, repeat: int) -> Any:
    try:
        from benchmark.metrics.aggregate import aggregate_cases
    except ImportError as error:
        raise RuntimeError(
            "benchmark.metrics.aggregate.aggregate_cases is not available; the Lead must "
            "wire benchmark metrics aggregation before external suites can run"
        ) from error
    return aggregate_cases(cases, repeat=repeat)


__all__ = [
    "ExternalAdapterError",
    "ExternalBenchmarkAdapter",
    "ExternalLoadResult",
    "ExternalTask",
    "OFFICIAL_EXECUTION_DISABLED_REASON",
    "OFFICIAL_UNAVAILABLE_REASON",
    "SKIPPED_REASON",
    "Tau2BenchAdapter",
    "adapter_for",
]
