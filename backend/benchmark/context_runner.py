"""Context-engineering benchmark execution (schema ``2.1``).

This module executes the ``context-v1`` dataset through the existing
``ScenarioAgentAdapter`` -> Host composition -> Runtime -> ContextBuilder path.
Nothing in the Harness is mocked: the only benchmark-owned pieces are the
scripted model gateway (offline mode), the recording/replay gateways and the
synthetic read tools / Memory fixtures defined by :mod:`benchmark.context_scenario`.

Artifacts written per Run (inside the suite directory):

* ``context-report.json`` - the machine-readable context report consumed by the
  CLI and by the P3 baseline/comparison tooling (manifest, per-case calls with
  request/context fingerprints, aggregates, assertions, uncovered items);
* ``context-report.md`` - a human-readable summary of the same payload;
* ``<case>/calls.jsonl`` - one JSON object per production model call;
* ``<case>/context-diff.json`` - component-level diff between consecutive turns;
* ``<case>/replay.jsonl`` - recorded model exchanges when replay verification
  is enabled.

The report keeps provider-reported usage (raw) and a derived public projection
side by side so the P1 telemetry口径 and the benchmark口径 stay comparable.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchmark.adapters.live import (
    LiveModeUnavailable,
    load_live_model,
    validate_live_mode,
)
from benchmark.adapters.replay import (
    RecordingModelGateway,
    ReplayModelGateway,
    ReplayStore,
)
from benchmark.adapters.scenario_agent import ScenarioAgentAdapter, ScenarioObservation
from benchmark.adapters.scripted import build_scripted_model
from benchmark.adapters.wire_capture import WireProbeGateway, WireProbeRecorder
from benchmark.budget import (
    BudgetExhaustedError,
    SuiteBudgetController,
    estimate_tokens,
)
from benchmark.context_diff import (
    diff_call_components,
    diff_components,
    diff_summary_text,
)
from benchmark.context_scenario import (
    CONTEXT_FIXTURE_CATALOG_VERSION,
    fixture_host_kwargs,
)
from benchmark.contracts import (
    FAILURE_ASSERTION,
    FAILURE_BUDGET,
    FAILURE_LIVE_OPT_IN,
    FAILURE_SKIPPED,
    FAILURE_WARMUP,
    AssemblyKind,
    AssertionKind,
    AssertionResult,
    CaseMetrics,
    CaseResult,
    ErrorCategory,
    ExecutionMode,
    Reachability,
    ResultStatus,
    RunError,
    SuiteResult,
    to_jsonable,
)
from benchmark.datasets import (
    BACKEND_ROOT,
    DATASETS_ROOT,
    ContextDataset,
    ScenarioCase,
    SuiteManifest,
    canonical_digest,
)
from benchmark.environment.isolated import (
    create_case_environment,
    discard_case_environment,
)
from benchmark.metrics.aggregate import aggregate_cases
from benchmark.provenance import (
    BENCHMARK_VERSION,
    collect_environment_snapshot,
    collect_source_snapshot,
)
from benchmark.replay_map import (
    LocalReplayMapError,
    is_local_replay_map_path,
    resolve_local_replay_map,
)
from benchmark.reporting.call_records import (
    build_call_records,
    compare_deterministic_records,
    records_by_turn,
    replace_record,
    tool_definition_components,
    write_call_records,
)
from benchmark.scoring.scenario import ScenarioScoring, score_scenario
from benchmark.trajectory import (
    TrajectoryStore,
    build_trajectory,
    compare_trajectories,
)
from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.model.errors import ProviderToolCallError, ToolCallErrorReason
from harness_core.contracts.reasoning import ReasoningConfig, ReasoningMode

LOGGER = logging.getLogger(__name__)

CONTEXT_REPORT_SCHEMA_VERSION = "context-benchmark/1.0"
CONTEXT_REPORT_JSON = "context-report.json"
CONTEXT_REPORT_MARKDOWN = "context-report.md"
CONTEXT_CALLS_FILENAME = "calls.jsonl"
CONTEXT_DIFF_FILENAME = "context-diff.json"
CONTEXT_REPLAY_FILENAME = "replay.jsonl"
CONTEXT_TRAJECTORY_FILENAME = "trajectory.jsonl"
CONTEXT_TRAJECTORY_SCHEMA_VERSION = "trajectory/1.0"
DEFAULT_PROFILE = "standard"

LIVE_PAID_EXECUTION_NOTE = (
    "paid live execution is not authorized in P2; gates were validated but the case "
    "is recorded as NOT RUN without issuing any provider call"
)

UNCOVERED_LLM_SUMMARY = (
    "C07 llm-summary compaction path is NOT COVERED: the Host composition does not "
    "expose the context-window/compaction knobs required to drive the proactive "
    "summary request in a deterministic offline run"
)
UNCOVERED_LIVE = (
    "live mode and real-provider replay are NOT RUN: no paid provider authorization "
    "is configured for this workspace"
)
UNCOVERED_PROVIDER_EVIDENCE = (
    "offline scripted responses carry no provider request evidence; request_hash "
    "coverage is therefore 0 for offline runs by design"
)


class ContextBenchmarkError(ValueError):
    """A context benchmark run cannot be executed as requested."""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _safe_name(value: str) -> str:
    return "".join(char if char.isalnum() or char in "-_." else "_" for char in value) or "case"


def _mode_label(options: Any) -> str:
    if options.mode is ExecutionMode.LIVE:
        return "live"
    if options.replay:
        return "replay"
    return "offline"


def _budget_payload(limits: Any | None) -> dict[str, Any]:
    if limits is None:
        return {
            "max_cases": None,
            "max_total_tokens": None,
            "max_cost_usd": None,
            "max_total_duration_seconds": None,
            "per_case_max_steps": None,
        }
    return {
        "max_cases": limits.max_cases,
        "max_total_tokens": limits.max_total_tokens,
        "max_cost_usd": limits.max_cost_usd,
        "max_total_duration_seconds": limits.max_total_duration_seconds,
        "per_case_max_steps": limits.per_case_max_steps,
    }


def _validate_options(options: Any) -> None:
    if options.mode is ExecutionMode.LIVE:
        # Live execution is gated in the CLI and recorded as NOT RUN; the runner
        # validating it here keeps direct API callers honest as well.
        return
    if options.warmup:
        raise ContextBenchmarkError(
            "warmup>0 only makes sense with a provider cache; offline/replay runs must "
            "use --warmup 0"
        )
    if options.request_interval_ms:
        raise ContextBenchmarkError(
            "request intervals are a live-provider pacing control; offline/replay runs "
            "must use --request-interval-ms 0"
        )
    if options.allow_paid:
        raise ContextBenchmarkError(
            "--allow-paid is only meaningful in live mode; offline/replay never bill"
        )


def _turn_ids(case: ScenarioCase) -> tuple[str, ...]:
    if case.turn_specs:
        return tuple(turn.turn_id for turn in case.turn_specs)
    return tuple(f"{case.case_id}.turn-{index + 1}" for index in range(len(case.user_turns)))


def _select_cases(
    dataset: ContextDataset,
    *,
    case_ids: Sequence[str],
    profile: str | None,
) -> tuple[ScenarioCase, ...]:
    selected = dataset.profile_cases(profile)
    if not case_ids:
        return selected
    wanted = tuple(str(case_id) for case_id in case_ids)
    by_id = {case.case_id: case for case in dataset.cases}
    missing = [case_id for case_id in wanted if case_id not in by_id]
    if missing:
        raise ContextBenchmarkError(f"unknown case ids: {', '.join(sorted(missing))}")
    selected_ids = {case.case_id for case in selected}
    not_in_profile = [case_id for case_id in wanted if case_id not in selected_ids]
    if not_in_profile:
        raise ContextBenchmarkError(
            f"case ids not in profile {profile!r}: {', '.join(sorted(not_in_profile))}"
        )
    return tuple(by_id[case_id] for case_id in wanted)


# ---------------------------------------------------------------------------
# Assertions
# ---------------------------------------------------------------------------


def _visible_capability_ids(record: Any) -> frozenset[str]:
    return frozenset(
        str(component.get("source_ref_id"))
        for component in tool_definition_components(record)
        if component.get("source_ref_id")
    )


def _source_kinds(records: Sequence[Any]) -> frozenset[str]:
    return frozenset(
        str(component.get("source_kind")) for record in records for component in record.components
    )


def _event_error_codes(observation: ScenarioObservation) -> tuple[str, ...]:
    codes: list[str] = []
    for event in observation.events:
        if event.event_type != "tool.failed":
            continue
        code = event.payload.get("error_code")
        if isinstance(code, str):
            codes.append(code)
    return tuple(codes)


def _visible_history_counts(records: Sequence[Any]) -> list[int]:
    return [
        sum(
            1
            for component in record.components
            if component.get("source_kind") in {"session_history", "history"}
        )
        for record in records
    ]


def _history_window_evidence(records: Sequence[Any], turn_count: int) -> dict[str, Any]:
    """Deterministic-compaction evidence derived from snapshot composition.

    When the model-visible session history has been trimmed to fit the context
    budget the builder silently drops older whole turns: the dropped turns are
    not counted in ``Snapshot.truncation_actions`` (they are a selection
    decision, not a truncation action), so the provider-facing evidence lives
    in the per-call context components instead.
    """

    counts = _visible_history_counts(records)
    last_turn_index = records[-1].turn_index if records else -1
    expected_full_history = 2 * max(last_turn_index, 0)
    bounded = (
        turn_count >= 6
        and bool(counts)
        and last_turn_index >= 5
        and counts[-1] < expected_full_history
    )
    return {
        "turn_count": turn_count,
        "visible_session_history_counts": counts,
        "max_visible_session_history": max(counts) if counts else 0,
        "expected_full_history_messages": expected_full_history,
        "bounded": bounded,
    }


def _context_assertions(
    *,
    case: ScenarioCase,
    observation: ScenarioObservation,
    records: Sequence[Any],
    turn_ids: Sequence[str],
) -> tuple[tuple[AssertionResult, ...], tuple[str, ...]]:
    spec = case.context
    if spec is None:
        return (), ()
    assertions: list[AssertionResult] = []
    uncovered: list[str] = []

    if spec.expected_tools:
        missing_by_call: list[str] = []
        for record in records:
            visible = _visible_capability_ids(record)
            missing = sorted(set(spec.expected_tools) - visible)
            if missing:
                missing_by_call.append(f"call {record.call_index}: {', '.join(missing)}")
        assertions.append(
            AssertionResult(
                name="context.expected_tools_visible",
                kind=AssertionKind.STATE,
                passed=not missing_by_call and bool(records),
                detail=(
                    "all expected tools are visible in every model request"
                    if not missing_by_call
                    else "; ".join(missing_by_call)
                ),
                evidence={"expected_tools": list(spec.expected_tools)},
            )
        )

    if spec.expect_tool_rejection:
        codes = _event_error_codes(observation)
        assertions.append(
            AssertionResult(
                name="context.hidden_tool_rejected",
                kind=AssertionKind.EVENT,
                passed="unknown_capability" in codes,
                detail=f"tool.failed error codes: {list(codes)}",
            )
        )

    if spec.expect_memory_source:
        present = "memory" in _source_kinds(records)
        assertions.append(
            AssertionResult(
                name="context.memory_source_present",
                kind=AssertionKind.STATE,
                passed=present,
                detail="a Memory-derived context component appears in a later request",
            )
        )

    if spec.expect_contributor_source:
        present = "context_provider" in _source_kinds(records)
        assertions.append(
            AssertionResult(
                name="context.contributor_source_present",
                kind=AssertionKind.STATE,
                passed=present,
                detail="a provider-contributed fragment appears in a later request",
            )
        )

    mailbox_components = [
        component
        for record in records
        for component in record.components
        if component.get("source_kind") == "mailbox"
    ]
    if spec.expect_mailbox_source:
        present_refs = sorted(
            {
                str(component["source_ref_id"])
                for component in mailbox_components
                if "source_ref_id" in component
            }
        )
        missing_refs = sorted(set(spec.mailbox_present_refs) - set(present_refs))
        assertions.append(
            AssertionResult(
                name="context.mailbox_source_present",
                kind=AssertionKind.STATE,
                passed=bool(present_refs) and not missing_refs,
                detail=(
                    f"mailbox refs injected={present_refs}; "
                    f"expected={list(spec.mailbox_present_refs)}"
                    + (f"; missing={missing_refs}" if missing_refs else "")
                ),
                evidence={"mailbox_refs": present_refs},
            )
        )
    if spec.mailbox_absent_refs:
        absent_present_refs = {
            str(component["source_ref_id"])
            for component in mailbox_components
            if "source_ref_id" in component
        }
        leaked = sorted(set(spec.mailbox_absent_refs) & absent_present_refs)
        assertions.append(
            AssertionResult(
                name="context.mailbox_absent_refs",
                kind=AssertionKind.CONTRACT,
                passed=not leaked,
                detail=(
                    "non-active mailbox entries never reach the prompt; "
                    f"absent refs={list(spec.mailbox_absent_refs)}; leaked={leaked}"
                ),
                evidence={"leaked_refs": leaked},
            )
        )

    if spec.expect_instruction_components:
        per_call = [
            any(component.get("source_kind") == "instruction" for component in record.components)
            for record in records
        ]
        assertions.append(
            AssertionResult(
                name="context.instruction_components",
                kind=AssertionKind.STATE,
                passed=bool(records) and all(per_call),
                detail=(
                    "every model request carries at least one instruction component "
                    f"(per call={per_call})"
                ),
            )
        )

    if spec.expect_runtime_control:
        runtime_control_calls = [
            record.call_index
            for record in records
            if any(
                component.get("source_kind") == "runtime_control" for component in record.components
            )
        ]
        assertions.append(
            AssertionResult(
                name="context.runtime_control_components",
                kind=AssertionKind.STATE,
                passed=bool(runtime_control_calls),
                detail=(f"dynamic runtime-control block injected in calls {runtime_control_calls}"),
            )
        )

    if spec.expect_dedupe:
        duplicates = [
            record.call_index
            for record in records
            if len({component["component_id"] for component in record.components})
            != len(record.components)
        ]
        provider_counts = [
            sum(
                1
                for component in record.components
                if component.get("source_kind") == "context_provider"
            )
            for record in records
        ]
        passed = bool(records) and not duplicates and provider_counts == [1] * len(records)
        assertions.append(
            AssertionResult(
                name="context.contributions_deduplicated",
                kind=AssertionKind.CONTRACT,
                passed=passed,
                detail=(
                    "duplicate source refs are bound once: "
                    f"provider component counts={provider_counts}; duplicate call ids={duplicates}"
                ),
                evidence={"provider_counts": provider_counts},
            )
        )

    if spec.expect_usage_recorded:
        missing = [
            record.call_index
            for record in records
            if record.usage_source is None
            or record.input_tokens is None
            or record.output_tokens is None
        ]
        assertions.append(
            AssertionResult(
                name="context.usage_recorded",
                kind=AssertionKind.METRIC,
                passed=bool(records) and not missing,
                detail=(
                    "provider usage and local token estimates are recorded separately; "
                    f"calls missing usage={missing}"
                ),
                evidence={
                    "usage_sources": [record.usage_source for record in records],
                    "input_tokens": [record.input_tokens for record in records],
                },
            )
        )

    if spec.expect_stable_identity:
        grouped: dict[tuple[int | None, int], set[str]] = {}
        for record in records:
            grouped.setdefault((record.turn_index, record.call_index), set()).add(
                record.request_sha256
            )
        unstable = sorted(key for key, digests in grouped.items() if len(digests) > 1)
        assertions.append(
            AssertionResult(
                name="context.stable_request_identity",
                kind=AssertionKind.CONTRACT,
                passed=bool(grouped) and not unstable,
                detail=(
                    "identical request fingerprints across repeats for every call: "
                    f"unstable={unstable}"
                ),
                evidence={"call_count": len(grouped)},
            )
        )

    if spec.expect_budget_notice_change:
        notices = [record.budget_notice_sha256 for record in records]
        assertions.append(
            AssertionResult(
                name="context.budget_notice_changed",
                kind=AssertionKind.STATE,
                passed=len(set(notices)) >= 2,
                detail=f"budget notice digests across calls: {notices}",
            )
        )
        first_user_input = (
            [
                component["content_sha256"]
                for component in records[0].components
                if component.get("source_kind") == "user_input"
            ]
            if records
            else []
        )
        stable = bool(first_user_input) and all(
            set(first_user_input)
            <= {
                component["content_sha256"]
                for component in record.components
                if "content_sha256" in component
            }
            for record in records[1:]
        )
        assertions.append(
            AssertionResult(
                name="context.user_input_stable",
                kind=AssertionKind.CONTRACT,
                passed=stable,
                detail=(
                    "raw user input component digests remain present and unchanged "
                    f"across {len(records)} call(s)"
                ),
                evidence={"first_call_user_input": first_user_input},
            )
        )

    if spec.expect_pressure is not None:
        pressures = [record.pressure for record in records]
        assertions.append(
            AssertionResult(
                name="context.budget_pressure",
                kind=AssertionKind.METRIC,
                passed=spec.expect_pressure in pressures,
                detail=f"expected pressure {spec.expect_pressure!r}; observed {pressures}",
            )
        )

    if spec.expect_compaction:
        compaction_calls = [record for record in records if record.compaction_events]
        strategies = sorted(
            {
                str(event.get("strategy"))
                for record in compaction_calls
                for event in record.compaction_events
            }
        )
        deterministic_calls = [
            record for record in records if getattr(record, "compaction_count", 0) > 0
        ]
        shrank = all(
            event.get("estimated_tokens_before") is not None
            and event.get("estimated_tokens_after") is not None
            and int(event["estimated_tokens_before"]) > int(event["estimated_tokens_after"])
            for record in compaction_calls
            for event in record.compaction_events
        )
        observed = bool(compaction_calls) or bool(deterministic_calls)
        window = _history_window_evidence(records, len(turn_ids))
        observed = observed or bool(window["bounded"])
        assertions.append(
            AssertionResult(
                name="context.compaction_observed",
                kind=AssertionKind.EVENT,
                passed=observed and (shrank if compaction_calls else True),
                detail=(
                    f"compaction calls={len(compaction_calls)}; "
                    f"deterministic compaction calls={len(deterministic_calls)}; "
                    f"deterministic history window bounded={window['bounded']} "
                    f"(visible session history={window['max_visible_session_history']} "
                    f"vs expected full={window['expected_full_history_messages']}); "
                    f"strategies={strategies}; tokens shrank={shrank}"
                ),
                evidence={
                    "strategies": strategies,
                    "deterministic_calls": len(deterministic_calls),
                    "deterministic_window": window,
                },
            )
        )
        if spec.expect_compaction_strategies:
            observed_strategies = [
                str(event.get("strategy"))
                for record in records
                for event in record.compaction_events
                if event.get("strategy") is not None
            ]
            missing = sorted(set(spec.expect_compaction_strategies) - set(observed_strategies))
            assertions.append(
                AssertionResult(
                    name="context.compaction_strategies",
                    kind=AssertionKind.EVENT,
                    passed=bool(observed_strategies) and not missing,
                    detail=(
                        f"observed compaction strategies={sorted(set(observed_strategies))}; "
                        f"expected={list(spec.expect_compaction_strategies)}; missing={missing}"
                    ),
                    evidence={"strategies": sorted(set(observed_strategies))},
                )
            )
        if spec.summary_mode == "llm_summary":
            uncovered.append(f"{case.case_id}: {UNCOVERED_LLM_SUMMARY}")
    elif spec.summary_mode == "llm_summary":
        uncovered.append(f"{case.case_id}: {UNCOVERED_LLM_SUMMARY}")
    elif spec.summary_mode == "deterministic":
        uncovered.append(
            f"{case.case_id}: deterministic compaction expected but "
            "expect_compaction is false in the dataset"
        )

    if spec.expect_input_within_window:
        measured = [
            (record.call_index, record.input_tokens, record.context_limit_tokens)
            for record in records
        ]
        over = [
            (index, tokens, limit)
            for index, tokens, limit in measured
            if tokens is not None and limit is not None and tokens > limit
        ]
        assertions.append(
            AssertionResult(
                name="context.input_within_window",
                kind=AssertionKind.CONTRACT,
                passed=bool(records) and not over,
                detail=(
                    f"input tokens vs model context window: {measured}; over-limit calls={over}"
                ),
            )
        )

    if spec.expect_turn_ids:
        mismatched = [
            (record.call_index, record.turn_id)
            for record in records
            if record.turn_index < len(turn_ids) and record.turn_id != turn_ids[record.turn_index]
        ]
        assertions.append(
            AssertionResult(
                name="context.turn_ids",
                kind=AssertionKind.CONTRACT,
                passed=not mismatched and len(records) > 0,
                detail=f"turn ids={list(turn_ids)}; mismatched={mismatched}",
            )
        )

    return tuple(assertions), tuple(uncovered)


def _apply_context_assertions(
    scoring: ScenarioScoring,
    assertions: Sequence[AssertionResult],
) -> ScenarioScoring:
    if scoring.status is ResultStatus.PASS and any(not item.passed for item in assertions):
        failed = tuple(item.name for item in assertions if not item.passed)
        return replace(
            scoring,
            status=ResultStatus.FAIL,
            failure_types=(*scoring.failure_types, FAILURE_ASSERTION),
            errors=(
                *scoring.errors,
                RunError(
                    category=ErrorCategory.SCORER,
                    code="context_assertion_failed",
                    message=f"context assertions failed: {', '.join(failed)}",
                    retryable=False,
                    source="context_runner",
                ),
            ),
        )
    return scoring


# ---------------------------------------------------------------------------
# Call/usage payloads
# ---------------------------------------------------------------------------


def _public_usage(record: Any) -> dict[str, int]:
    values: dict[str, int] = {}
    for name in ("input_tokens", "output_tokens", "total_tokens"):
        value = getattr(record, name)
        if value is not None:
            values[name] = int(value)
    for name in ("cache_read_tokens", "cache_write_tokens"):
        value = getattr(record, name)
        if value is not None:
            values[name] = int(value)
    input_tokens = record.input_tokens
    explicit_miss = getattr(record, "cache_miss_tokens", None)
    if explicit_miss is not None:
        values["cache_miss_tokens"] = int(explicit_miss)
        return values
    cache_read = record.cache_read_tokens
    cache_write = record.cache_write_tokens
    if input_tokens is not None and cache_read is not None and cache_write is not None:
        miss = input_tokens - cache_read - cache_write
        if miss >= 0:
            values["cache_miss_tokens"] = miss
    return values


def _call_payload(record: Any) -> dict[str, Any]:
    payload: dict[str, Any] = record.to_dict()
    estimated_input_tokens = sum(
        max(int(component.get("content_bytes") or 0) // 4, 1) for component in record.components
    )
    payload["usage"] = {
        "raw": {
            "input_tokens": record.input_tokens,
            "output_tokens": record.output_tokens,
            "total_tokens": record.total_tokens,
            "cache_read_tokens": record.cache_read_tokens,
            "cache_write_tokens": record.cache_write_tokens,
            "reasoning_tokens": record.reasoning_tokens,
            "cache_miss_tokens": getattr(record, "cache_miss_tokens", None),
        },
        "public": _public_usage(record),
        "usage_source": record.usage_source,
        "usage_complete": record.usage_complete,
        "estimated_input_tokens": estimated_input_tokens,
    }
    provider_usage = getattr(record, "provider_usage", None)
    if provider_usage is not None:
        payload["usage"]["raw"]["provider_usage"] = dict(provider_usage)
    return payload


# ---------------------------------------------------------------------------
# Report assembly
# ---------------------------------------------------------------------------


def _observed_provider(calls: Sequence[Any]) -> Mapping[str, str] | None:
    """Return the provider/model actually used by the recorded calls, if any."""

    for call in calls:
        provider_id = getattr(call, "provider_id", None)
        model_id = getattr(call, "model_id", None)
        if provider_id and model_id:
            return {"provider_id": str(provider_id), "model_id": str(model_id)}
    return None


def _manifest_payload(
    *,
    options: Any,
    dataset: ContextDataset,
    cases: Sequence[ScenarioCase],
    repeat: int,
    repository_root: Path,
    artifacts_root: Path | None = None,
    budget: Any | None = None,
    observed_provider: Mapping[str, str] | None = None,
    suite: Any | None = None,
) -> dict[str, Any]:
    try:
        source = collect_source_snapshot(repository_root)
        source_payload: dict[str, Any] = {
            "git_commit": source.git_commit,
            "git_branch": source.git_branch,
            "worktree_dirty": source.worktree_dirty,
            "dirty_paths": list(source.dirty_paths),
            "source_digest": source.source_digest,
        }
    except Exception as exc:  # noqa: BLE001 - provenance must not block a run
        source_payload = {
            "git_commit": None,
            "git_branch": None,
            "worktree_dirty": None,
            "dirty_paths": [],
            "source_digest": None,
            "provenance_error": type(exc).__name__,
        }
    try:
        environment = collect_environment_snapshot(
            isolated_data_dir=artifacts_root or Path("."),
            network_policy="blocked",
        )
        environment_payload = dict(to_jsonable(environment))
    except Exception as exc:  # noqa: BLE001
        environment_payload = {"provenance_error": type(exc).__name__}
    first_model = cases[0].model if cases else None
    provider_id = getattr(first_model, "provider_id", None)
    model_id = getattr(first_model, "model_id", None)
    provider_source = "dataset"
    if observed_provider:
        observed_provider_id = observed_provider.get("provider_id")
        observed_model_id = observed_provider.get("model_id")
        if observed_provider_id:
            provider_id = observed_provider_id
            provider_source = "observed_calls"
        if observed_model_id:
            model_id = observed_model_id
            provider_source = "observed_calls"
    return {
        "benchmark_version": BENCHMARK_VERSION,
        "report_schema_version": CONTEXT_REPORT_SCHEMA_VERSION,
        "mode": _mode_label(options),
        "execution_mode": options.mode.value,
        "source": source_payload,
        "environment": environment_payload,
        "dataset": {
            "dataset_id": dataset.dataset_id,
            "version": dataset.version,
            "sha256": dataset.sha256,
            "schema_version": dataset.schema_version,
            # The published v1 report identifies the bundled dataset relative to backend.
            "path": (
                dataset.path.relative_to(BACKEND_ROOT).as_posix()
                if dataset.path == DATASETS_ROOT / "context-v1.json"
                else str(dataset.path)
            ),
            "fixture_catalog_version": CONTEXT_FIXTURE_CATALOG_VERSION,
            "fixture_sha256": dict(dataset.fixture_sha256),
            "case_count": len(cases),
        },
        "suite": (
            {
                "suite_id": suite.suite_id,
                "title": suite.title,
                "version": suite.version,
                "assembly": suite.assembly,
                "kind": getattr(suite.kind, "value", str(suite.kind)),
                "reachability": suite.default_reachability(options.mode).value,
                "dataset_identity": (
                    to_jsonable(suite.dataset_identity())
                    if suite.dataset_identity() is not None
                    else None
                ),
                "tags": list(suite.tags),
                "replaces": suite.replaces,
            }
            if suite is not None
            else None
        ),
        "harness": {
            "assembly": AssemblyKind.HOST_CONTROL_API.value,
            "runtime": "harness_core.runtime",
            "context_engine": "harness_core.context.builder",
            "journal": "sqlite",
            "provider_id": provider_id,
            "model_id": model_id,
            "provider_source": provider_source,
            "model_profile": "fake-a" if options.mode is ExecutionMode.FAKE else "external",
            "context_limit_tokens": 4096,
            "context_limit_tokens_source": (
                "host default; per-case context.context_window_limit overrides it"
            ),
            "reserved_output_tokens": 256,
            "compaction_policy": "deterministic-context-builder-v1",
            "profile": options.profile or "all",
        },
        "request_params": {
            "seed": options.seed,
            "streaming": False,
            "response_format": None,
            "max_output_tokens": None,
            "warmup": options.warmup,
            "request_interval_ms": options.request_interval_ms,
        },
        "cache_config": {
            "prompt_cache_key_supported": False,
            "prompt_cache_key_scope": "run",
            "provider_cache_observable": options.mode is ExecutionMode.LIVE,
        },
        "repeat": repeat,
        "seed": options.seed,
        "budget": _budget_payload(budget if budget is not None else options.budget),
        "generated_at": _utc_now(),
    }


def _percentile(values: Sequence[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    index = min(int(round(fraction * (len(ordered) - 1))), len(ordered) - 1)
    return ordered[index]


def _aggregate_payload(
    *,
    cases: Sequence[CaseResult],
    calls: Sequence[Any],
) -> dict[str, Any]:
    attempts = len(calls)

    def _sum(name: str) -> int | None:
        values = [getattr(call, name) for call in calls if getattr(call, name) is not None]
        return sum(int(value) for value in values) if values else None

    total_input = _sum("input_tokens")
    total_cache_read = _sum("cache_read_tokens")
    total_cache_miss = _sum("cache_miss_tokens")
    weighted_hit_ratio = (
        total_cache_read / total_input if total_cache_read is not None and total_input else None
    )
    uncached_input = (
        total_input - total_cache_read
        if total_input is not None and total_cache_read is not None
        else None
    )
    latencies = [
        float(call.latency_ms) for call in calls if getattr(call, "latency_ms", None) is not None
    ]
    first_token_latencies = [
        float(call.first_token_latency_ms)
        for call in calls
        if getattr(call, "first_token_latency_ms", None) is not None
    ]
    provider_usage_calls = [
        call for call in calls if getattr(call, "provider_usage", None) is not None
    ]
    provider_hit = sum(
        int(call.provider_usage.get("prompt_cache_hit_tokens") or 0)
        for call in provider_usage_calls
    )
    provider_miss = sum(
        int(call.provider_usage.get("prompt_cache_miss_tokens") or 0)
        for call in provider_usage_calls
    )
    provider_input = provider_hit + provider_miss
    return {
        "case_count": len(cases),
        "executed_cases": sum(1 for case in cases if case.status in _EXECUTED),
        "passed_cases": sum(1 for case in cases if case.status is ResultStatus.PASS),
        "failed_cases": sum(1 for case in cases if case.status is ResultStatus.FAIL),
        "error_cases": sum(1 for case in cases if case.status is ResultStatus.ERROR),
        "not_run_cases": sum(1 for case in cases if case.status is ResultStatus.NOT_RUN),
        "attempts": attempts,
        "call_count": attempts,
        "total_input_tokens": total_input,
        "total_output_tokens": _sum("output_tokens"),
        "total_cache_read_tokens": total_cache_read,
        "total_cache_write_tokens": _sum("cache_write_tokens"),
        "total_cache_miss_tokens": total_cache_miss,
        "total_uncached_input_tokens": uncached_input if (uncached_input or 0) >= 0 else None,
        "total_reasoning_tokens": _sum("reasoning_tokens"),
        # Weighted hit rate: sum(cache_read) / sum(input); never an arithmetic
        # mean of per-call rates.
        "cache_hit_ratio": weighted_hit_ratio,
        "cache_read_ratio": weighted_hit_ratio,
        "usage_complete_calls": sum(1 for call in calls if call.usage_complete is True),
        "usage_partial_calls": sum(
            1 for call in calls if call.input_tokens is not None and call.usage_complete is not True
        ),
        "estimated_input_tokens": (
            sum(
                sum(
                    max(int(component.get("content_bytes") or 0) // 4, 1)
                    for component in call.components
                )
                for call in calls
            )
            if calls
            else None
        ),
        "latency_p50_ms": _percentile(latencies, 0.5),
        "latency_p95_ms": _percentile(latencies, 0.95),
        "first_token_latency_p50_ms": _percentile(first_token_latencies, 0.5),
        "first_token_latency_p95_ms": _percentile(first_token_latencies, 0.95),
        "first_token_latency_calls": len(first_token_latencies),
        "provider_reported_calls": len(provider_usage_calls),
        "provider_cache_hit_tokens": provider_hit if provider_usage_calls else None,
        "provider_cache_miss_tokens": provider_miss if provider_usage_calls else None,
        "provider_cache_hit_ratio": (
            provider_hit / provider_input if provider_usage_calls and provider_input else None
        ),
        "compaction_events": sum(len(call.compaction_events) for call in calls),
        "compaction_observed_calls": sum(
            1 for call in calls if getattr(call, "compaction_count", 0) > 0
        ),
        "prefix_diagnostic_calls": sum(
            1 for call in calls if getattr(call, "comparison_reference_call_id", None) is not None
        ),
        "coverage": {
            "attempts": attempts,
            "with_request_evidence": sum(1 for call in calls if call.request_evidence is not None),
            "with_usage": sum(1 for call in calls if call.input_tokens is not None),
            "with_snapshot_pressure": sum(1 for call in calls if call.pressure is not None),
        },
    }


_EXECUTED = frozenset(
    {
        ResultStatus.PASS,
        ResultStatus.FAIL,
        ResultStatus.ERROR,
    }
)


def _suite_assertions(
    *,
    dataset: ContextDataset,
    cases: Sequence[ScenarioCase],
    records_by_case: Mapping[str, Sequence[Any]],
) -> tuple[AssertionResult, ...]:
    assertions: list[AssertionResult] = []

    fixture_mismatches = [
        key
        for key, value in dataset.fixtures.items()
        if dataset.fixture_sha256.get(key) != canonical_digest(value)
    ]
    assertions.append(
        AssertionResult(
            name="fixture.catalog_digest_matches",
            kind=AssertionKind.CONTRACT,
            passed=not fixture_mismatches and bool(dataset.fixtures),
            detail=f"fixtures={len(dataset.fixtures)}; mismatched={fixture_mismatches}",
        )
    )

    partners = [
        (case, case.context.expect_tools_change_with)
        for case in cases
        if case.context is not None and case.context.expect_tools_change_with
    ]
    for case, partner_id in partners:
        partner_records = records_by_case.get(partner_id, ())
        case_records = records_by_case.get(case.case_id, ())
        if not case_records or not partner_records:
            assertions.append(
                AssertionResult(
                    name=f"context.tools_change.{case.case_id}",
                    kind=AssertionKind.STATE,
                    passed=False,
                    detail=f"missing records for {case.case_id} or partner {partner_id}",
                )
            )
            continue
        case_tools = _visible_capability_ids(case_records[0])
        partner_tools = _visible_capability_ids(partner_records[0])
        case_tool_hashes = tuple(record.tools_sha256 for record in case_records)
        partner_tool_hashes = tuple(record.tools_sha256 for record in partner_records)
        assertions.append(
            AssertionResult(
                name=f"context.tools_change.{case.case_id}",
                kind=AssertionKind.STATE,
                passed=case_tools != partner_tools and case_tool_hashes != partner_tool_hashes,
                detail=(
                    f"visible tools {sorted(case_tools)} vs partner "
                    f"{sorted(partner_tools)}; tools hash differ="
                    f"{case_tool_hashes != partner_tool_hashes}"
                ),
            )
        )
    return tuple(assertions)


def _repeat_determinism_assertions(
    *,
    records_by_repeat: Mapping[tuple[str, int], Sequence[Any]],
    case_ids: Sequence[str],
) -> tuple[AssertionResult, ...]:
    assertions: list[AssertionResult] = []
    any_repeat = False
    for case_id in case_ids:
        indices = sorted(key[1] for key in records_by_repeat if key[0] == case_id)
        if len(indices) < 2:
            continue
        any_repeat = True
        samples = {index: records_by_repeat[(case_id, index)] for index in indices}
        baseline = tuple(replace_record(record, repeat_index=0) for record in samples[indices[0]])
        differences: list[str] = []
        expected_count = len(baseline)
        for repeat_index in indices[1:]:
            current = tuple(
                replace_record(record, repeat_index=0) for record in samples[repeat_index]
            )
            if len(current) != expected_count:
                differences.append(
                    f"repeat {repeat_index}: call count {len(current)} != {expected_count}"
                )
                continue
            equal, diffs = compare_deterministic_records(baseline, current)
            if not equal:
                differences.append(f"repeat {repeat_index}: {diffs}")
        assertions.append(
            AssertionResult(
                name=f"repeat.determinism.{case_id}",
                kind=AssertionKind.CONTRACT,
                passed=not differences,
                detail="call records identical across repeats"
                if not differences
                else ("; ".join(differences)),
            )
        )
    if not any_repeat:
        assertions.append(
            AssertionResult(
                name="repeat.determinism",
                kind=AssertionKind.CONTRACT,
                passed=True,
                detail="repeat=1: no cross-repeat comparison requested",
            )
        )
    return tuple(assertions)


# ---------------------------------------------------------------------------
# Fixed-trajectory reports (cache-v3 P1)
# ---------------------------------------------------------------------------


def _trajectory_aggregate(
    dataset: ContextDataset,
    case_archives: Sequence[Mapping[str, Any]],
    trajectories: Mapping[tuple[str, int], TrajectoryStore],
) -> dict[str, Any] | None:
    if not _trajectory_enabled(dataset):
        return None
    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for archive in case_archives:
        case_id = archive.get("case_id")
        if not isinstance(case_id, str) or case_id in seen:
            continue
        seen.add(case_id)
        repeats: list[dict[str, Any]] = sorted(
            (
                {
                    "repeat": repeat,
                    "fingerprint": store.fingerprint(),
                    "records": len(store),
                    "segments": store.segments(),
                }
                for (entry_case, repeat), store in trajectories.items()
                if entry_case == case_id
            ),
            key=lambda item: int(item["repeat"]),
        )
        fingerprints = {
            _repeat_normalized_fingerprint(store)
            for (entry_case, _), store in trajectories.items()
            if entry_case == case_id
        }
        cases.append(
            {
                "case_id": case_id,
                "repeats": repeats,
                "repeat_consistent": None if len(repeats) < 2 else len(fingerprints) == 1,
            }
        )
    statuses: dict[str, int] = {}
    for store in trajectories.values():
        for name, count in store.segments().get("status", {}).items():
            statuses[str(name)] = statuses.get(str(name), 0) + int(count)
    return {
        "schema_version": CONTEXT_TRAJECTORY_SCHEMA_VERSION,
        "configured": True,
        "config": dict(_trajectory_config(dataset)),
        "cases": cases,
        "totals": {
            "cases": len(cases),
            "trajectories": len(trajectories),
            "records": sum(len(store) for store in trajectories.values()),
            "status": statuses,
        },
    }


def _trajectory_assertions(
    *,
    dataset: ContextDataset,
    cases: Sequence[ScenarioCase],
    trajectories: Mapping[tuple[str, int], TrajectoryStore],
) -> tuple[AssertionResult, ...]:
    if not _trajectory_enabled(dataset):
        return ()
    assertions: list[AssertionResult] = []
    missing_cases: list[str] = []
    for case in cases:
        repeats = sorted(
            (
                (repeat, store)
                for (case_id, repeat), store in trajectories.items()
                if case_id == case.case_id
            ),
            key=lambda item: item[0],
        )
        if not repeats:
            missing_cases.append(case.case_id)
            continue
        if len(repeats) < 2:
            continue
        baseline = repeats[0][1]
        differences: list[str] = []
        for repeat, store in repeats[1:]:
            comparison = compare_trajectories(
                _repeat_normalized_store(baseline),
                _repeat_normalized_store(store),
            )
            if comparison.equal:
                continue
            first = comparison.first_divergence
            differences.append(
                f"repeat {repeat} diverged: "
                + (
                    json.dumps(first.to_dict(), ensure_ascii=False)
                    if first is not None
                    else "unknown"
                )
            )
        assertions.append(
            AssertionResult(
                name=f"trajectory.stability.{case.case_id}",
                kind=AssertionKind.CONTRACT,
                passed=not differences,
                detail="; ".join(differences) or "trajectories identical across repeats",
            )
        )
    statuses: dict[str, int] = {}
    for store in trajectories.values():
        for name, count in store.segments().get("status", {}).items():
            statuses[str(name)] = statuses.get(str(name), 0) + int(count)
    unexpected = {name: count for name, count in statuses.items() if name != "captured" and count}
    passed = not missing_cases and not unexpected
    detail = (
        f"cases={len(cases)}; captured={sum(statuses.values())}; "
        f"missing={sorted(missing_cases)}; unexpected_status={unexpected}"
    )
    assertions.append(
        AssertionResult(
            name="trajectory.captured",
            kind=AssertionKind.CONTRACT,
            passed=passed,
            detail=detail,
        )
    )
    return tuple(assertions)


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


async def run_context_suite(
    *,
    manifest: SuiteManifest,
    suite_dir: Path,
    options: Any,
    controller: SuiteBudgetController,
) -> SuiteResult:
    """Execute one ``context`` suite and write its archive."""

    dataset = manifest.context_dataset
    if dataset is None:
        raise ContextBenchmarkError(f"context suite {manifest.suite_id!r} has no 2.1 dataset")
    if dataset.quality:
        # C5 business-quality datasets (schema 4.0) use the same context report
        # envelope but execute the deterministic adaptive proxy and Fake Store.
        # Legacy context/cache datasets never carry this block and stay on the
        # original scripted-model path below byte-for-byte.
        from benchmark.context_quality.runner import run_quality_suite

        return await run_quality_suite(
            manifest=manifest,
            suite_dir=suite_dir,
            options=options,
            controller=controller,
        )
    _validate_options(options)
    profile = options.profile if options.profile is not None else DEFAULT_PROFILE
    cases = _select_cases(dataset, case_ids=options.case_ids, profile=profile)
    repeat = max(1, options.repeat or manifest.repeat)
    case_repeats = {
        case.case_id: max(
            repeat,
            case.context.repeat if case.context is not None and case.context.repeat else 1,
        )
        for case in cases
    }
    effective_repeat = max(case_repeats.values()) if case_repeats else repeat
    suite_dir.mkdir(parents=True, exist_ok=True)

    if options.mode is ExecutionMode.LIVE:
        block_reason = _live_block_reason(options)
        if block_reason is not None:
            return _blocked_live_suite(
                manifest=manifest,
                dataset=dataset,
                cases=cases,
                suite_dir=suite_dir,
                options=options,
                repeat=effective_repeat,
                reason=block_reason,
                budget=controller.limits,
            )

    case_results: list[CaseResult] = []
    case_archives: list[dict[str, Any]] = []
    records_by_case: dict[str, list[Any]] = {}
    records_by_repeat: dict[tuple[str, int], list[Any]] = {}
    all_calls: list[Any] = []
    warmup_calls: list[Any] = []
    trajectories_by_repeat: dict[tuple[str, int], TrajectoryStore] = {}
    uncovered: list[str] = [UNCOVERED_LLM_SUMMARY]
    if options.mode is not ExecutionMode.LIVE:
        uncovered.extend([UNCOVERED_LIVE, UNCOVERED_PROVIDER_EVIDENCE])
    stopped: str | None = None

    for case in cases:
        for repeat_index in range(case_repeats[case.case_id]):
            if stopped is not None:
                case_results.append(
                    _budget_case(
                        case,
                        manifest,
                        repeat_index,
                        reason=stopped,
                        mode=options.mode,
                    )
                )
                continue
            if (
                options.replay
                and getattr(options, "replay_source", None) is not None
                and options.mode is not ExecutionMode.LIVE
            ):
                try:
                    _resolve_replay_source_dir(
                        options,
                        manifest.suite_id,
                        case,
                        "" if repeat_index == 0 else f"-r{repeat_index}",
                    )
                except ContextBenchmarkError as exc:
                    case_results.append(
                        _missing_capture_case(
                            case,
                            manifest,
                            repeat_index,
                            reason=str(exc),
                            mode=options.mode,
                        )
                    )
                    continue
            admission = controller.note_case_started()
            if admission.denied:
                stopped = admission.reason or "suite budget exhausted"
                case_results.append(
                    _budget_case(
                        case,
                        manifest,
                        repeat_index,
                        reason=stopped,
                        mode=options.mode,
                    )
                )
                continue
            try:
                result, archive = await _execute_case(
                    case=case,
                    dataset=dataset,
                    manifest=manifest,
                    suite_dir=suite_dir,
                    options=options,
                    repeat_index=repeat_index,
                    controller=controller,
                )
            except BudgetExhaustedError as exc:
                stopped = str(exc) or "suite budget exhausted"
                case_results.append(
                    _budget_case(
                        case,
                        manifest,
                        repeat_index,
                        reason=stopped,
                        mode=options.mode,
                    )
                )
                continue
            case_results.append(result)
            calls = archive.pop("_records", ())
            warmup_records = archive.pop("_warmup_records", ())
            trajectory_store = archive.pop("_trajectory", None)
            if isinstance(trajectory_store, TrajectoryStore) and len(trajectory_store):
                trajectories_by_repeat[(case.case_id, repeat_index)] = trajectory_store
            if warmup_records:
                warmup_calls.extend(warmup_records)
            uncovered.extend(archive.pop("_uncovered", ()))
            case_archives.append(archive)
            controller.record_case(result.metrics)
            if calls:
                records_by_case.setdefault(case.case_id, []).extend(calls)
                records_by_repeat.setdefault((case.case_id, repeat_index), []).extend(calls)
                all_calls.extend(calls)

    observed_provider = _observed_provider(all_calls)
    manifest_payload = _manifest_payload(
        options=options,
        dataset=dataset,
        cases=cases,
        repeat=effective_repeat,
        repository_root=options.repository_root,
        artifacts_root=suite_dir,
        budget=controller.limits,
        observed_provider=observed_provider,
        suite=manifest,
    )
    suite_assertions = _suite_assertions(
        dataset=dataset, cases=cases, records_by_case=records_by_case
    )
    if options.mode is not ExecutionMode.LIVE:
        suite_assertions = (
            *suite_assertions,
            *_repeat_determinism_assertions(
                records_by_repeat=records_by_repeat,
                case_ids=[case.case_id for case in cases],
            ),
        )
    suite_assertions = (
        *suite_assertions,
        *_trajectory_assertions(
            dataset=dataset,
            cases=cases,
            trajectories=trajectories_by_repeat,
        ),
    )
    notes = [
        "context report produced by benchmark.context_runner through the production "
        "ScenarioAgentAdapter/Host/Runtime/ContextBuilder path",
    ]
    if warmup_calls:
        notes.append(
            "warmup calls are isolated in a separate environment and stage=warmup; "
            "aggregates are measurement-only, aggregates_by_stage separates warmup/total"
        )
    if options.mode is ExecutionMode.LIVE:
        notes.append(
            "live run: usage, request evidence and provider cache counters come from the "
            "real provider; repeat determinism is not asserted for paid live runs"
        )
    else:
        notes.append(
            "latency_ms/first_token_latency_ms and provider_usage are provider-observed; the "
            "scripted offline model reports neither, so those fields are null (never 0)"
        )
    if options.mode is ExecutionMode.LIVE or (
        options.replay and getattr(options, "replay_source", None) is not None
    ):
        notes.append(
            "captured-provider run: scripted answer-text assertions "
            "(final_answer_contains/user_visible_result_contains) are not enforced; "
            "task outcome, disposition and call-count assertions still apply"
        )
    if _trajectory_enabled(dataset):
        notes.append(
            "fixed-trajectory capture: every warmup and measurement model call is mirrored "
            "through the production chat-completions adapter in an in-process MockTransport "
            "probe; the probe result is discarded and never changes the runtime response"
        )
    aggregates = _aggregate_payload(cases=case_results, calls=all_calls)
    aggregate_stages = {
        "measurement": aggregates,
        "warmup": _aggregate_payload(cases=(), calls=warmup_calls),
        "total": _aggregate_payload(cases=case_results, calls=[*all_calls, *warmup_calls]),
    }
    manifest_payload["request_params"]["stages"] = {
        "measurement": "always",
        "warmup": "executed per case cache config or --warmup",
        "warmup_calls": len(warmup_calls),
    }
    trajectory_payload = _trajectory_aggregate(
        dataset,
        case_archives,
        trajectories_by_repeat,
    )
    payload = {
        "schema_version": CONTEXT_REPORT_SCHEMA_VERSION,
        "suite_id": manifest.suite_id,
        "title": manifest.title,
        "profile": profile,
        "mode": _mode_label(options),
        "manifest": manifest_payload,
        "cases": case_archives,
        "aggregates": aggregates,
        "aggregates_by_stage": aggregate_stages,
        "trajectory": trajectory_payload,
        "suite_assertions": [to_jsonable(assertion) for assertion in suite_assertions],
        "uncovered": sorted(set(uncovered)),
        "notes": notes,
    }
    _write_archive(suite_dir, payload)

    failed_suite_assertions = [
        assertion.name for assertion in suite_assertions if not assertion.passed
    ]
    if failed_suite_assertions:
        detail = ", ".join(failed_suite_assertions)
        case_results = [
            replace(
                result,
                status=ResultStatus.FAIL,
                failure_types=(*result.failure_types, FAILURE_ASSERTION),
                notes=f"{result.notes or ''} suite assertions failed: {detail}".strip(),
            )
            if result.status is ResultStatus.PASS
            else result
            for result in case_results
        ]

    suite_result = _suite_result(
        manifest=manifest,
        cases=case_results,
        repeat=effective_repeat,
        mode=options.mode,
    )
    return suite_result


def _cache_plan(case: ScenarioCase, options: Any) -> dict[str, Any]:
    """Resolve the warmup/measurement plan for one case.

    Case-level ``cache`` configuration wins over the legacy CLI ``--warmup`` /
    ``--request-interval-ms`` flags so one suite can mix cache experiments.
    """

    configured_warmup = max(0, int(getattr(options, "warmup", 0) or 0))
    configured_interval = max(0, int(getattr(options, "request_interval_ms", 0) or 0))
    cache = getattr(case, "cache", None)
    if cache is None:
        turns: tuple[str, ...] = ()
        warmup_repeat = 0
        if configured_warmup > 0 and case.user_turns:
            turns = tuple(case.user_turns[:1])
            warmup_repeat = configured_warmup
        return {
            "kind": "none",
            "order": None,
            "warmup_turns": turns,
            "warmup_repeat": warmup_repeat,
            "interval_ms": configured_interval,
            "note": None,
        }
    warmup = cache.warmup
    turns = tuple(warmup.user_turns) if warmup is not None else ()
    warmup_repeat = warmup.repeat if warmup is not None else 0
    if not turns and configured_warmup > 0 and case.user_turns:
        turns = tuple(case.user_turns[:1])
        warmup_repeat = configured_warmup
    return {
        "kind": cache.kind,
        "order": cache.order,
        "warmup_turns": turns,
        "warmup_repeat": warmup_repeat if turns else 0,
        "interval_ms": cache.interval_ms or configured_interval,
        "note": cache.note,
    }


def _experiment_payload(case: ScenarioCase, plan: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "kind": plan["kind"],
        "order": plan["order"],
        "interval_ms_configured": int(plan["interval_ms"]),
        "warmup_requested": bool(plan["warmup_turns"]),
        "warmup_repeat": int(plan["warmup_repeat"]),
        "note": plan["note"],
        "business_domain": _business_domain(case),
        "context_window_limit": _context_window_limit(case),
    }


def _context_window_limit(case: ScenarioCase) -> int | None:
    spec = getattr(case, "context", None)
    return spec.context_window_limit if spec is not None else None


def _warmup_case_for(case: ScenarioCase, turns: Sequence[str]) -> ScenarioCase:
    """Warmup executes the same production path in an isolated environment."""

    return replace(case, user_turns=tuple(turns), flow="single_turn", cache=None)


def _usage_totals(records: Sequence[Any]) -> dict[str, Any]:
    def _sum(name: str) -> int | None:
        values = [getattr(record, name) for record in records if getattr(record, name) is not None]
        return sum(int(value) for value in values) if values else None

    input_tokens = _sum("input_tokens")
    cache_read = _sum("cache_read_tokens")
    return {
        "calls": len(records),
        "input_tokens": input_tokens,
        "output_tokens": _sum("output_tokens"),
        "cache_read_tokens": cache_read,
        "cache_write_tokens": _sum("cache_write_tokens"),
        "cache_miss_tokens": _sum("cache_miss_tokens"),
        "cache_read_ratio": (
            cache_read / input_tokens if cache_read is not None and input_tokens else None
        ),
    }


def _trajectory_config(dataset: ContextDataset) -> Mapping[str, Any]:
    """Return the optional fixed-trajectory configuration of a dataset."""

    config = getattr(dataset, "trajectory", None)
    return config if isinstance(config, Mapping) else {}


def _trajectory_enabled(dataset: ContextDataset) -> bool:
    return bool(_trajectory_config(dataset))


def _probe_override(
    model_override: Any,
    recorder: WireProbeRecorder,
    gateways: list[WireProbeGateway],
) -> Any:
    """Wrap every produced gateway with a real-wire probe that cannot alter the model result."""

    def factory(selected: ScenarioCase) -> Any:
        probe = WireProbeGateway(model_override(selected), recorder)
        gateways.append(probe)
        return probe

    return factory


def _context_host_kwargs_factory(
    dataset: ContextDataset, *, reasoning: ReasoningConfig | None = None
) -> Callable[[ScenarioCase], dict[str, Any]]:
    """Build scenario Host kwargs, optionally pinning the Run's reasoning mode."""

    def factory(case: ScenarioCase) -> dict[str, Any]:
        kwargs = dict(fixture_host_kwargs(case, dataset.fixtures))
        if reasoning is not None:
            kwargs["reasoning"] = reasoning
        return kwargs

    return factory


def _live_benchmark_reasoning() -> ReasoningConfig:
    """Reasoning is pinned off for live context benchmark runs.

    The suite's context windows (1024-4096 tokens) reserve at most 256 tokens
    for output. Hidden reasoning tokens share that budget, so a provider that
    defaults thinking on truncates tool proposals/answers; disabling thinking
    keeps the benchmark focused on context/cache behaviour and keeps the wire
    probe able to render every captured request.
    """

    return ReasoningConfig(mode=ReasoningMode.DISABLED)


def _merge_trajectory(target: TrajectoryStore, source: TrajectoryStore) -> TrajectoryStore:
    for record in source.records:
        target.append(record)
    return target


def _trajectory_summary(store: TrajectoryStore, *, repeat_index: int) -> dict[str, Any]:
    segments = store.segments()
    return {
        "schema_version": CONTEXT_TRAJECTORY_SCHEMA_VERSION,
        "fingerprint": store.fingerprint(),
        "records": len(store),
        "repeat": repeat_index,
        "stages": list(segments.get("stages", ())),
        "status": dict(segments.get("status", {})),
    }


def _repeat_normalized_store(store: TrajectoryStore) -> TrajectoryStore:
    """Drop the repeat coordinate so one case's repeats can be compared."""

    normalized = TrajectoryStore()
    for record in store.records:
        normalized.append(replace(record, attempt=replace(record.attempt, repeat=0)))
    return normalized


def _repeat_normalized_fingerprint(store: TrajectoryStore) -> str:
    return _repeat_normalized_store(store).fingerprint()


async def _close_probes(gateways: Sequence[WireProbeGateway]) -> None:
    for gateway in gateways:
        await gateway.aclose()


async def _execute_warmup(
    *,
    case: ScenarioCase,
    dataset: ContextDataset,
    manifest: SuiteManifest,
    suite_dir: Path,
    options: Any,
    repeat_index: int,
    controller: SuiteBudgetController | None,
    plan: Mapping[str, Any],
) -> tuple[dict[str, Any], tuple[Any, ...], str | None]:
    """Run the isolated warmup requests for one case.

    Warmup shares the production Host/Runtime/ContextBuilder/Model path (so the
    provider cache is actually primed) but uses its own environment, its own
    replay store and the ``warmup`` stage tag.  Failures are reported instead of
    being silently turned into a successful measurement.
    """

    warmup_turns = tuple(plan["warmup_turns"])
    warmup_repeat = int(plan["warmup_repeat"])
    warmup_case = _warmup_case_for(case, warmup_turns)
    warmup_dir = suite_dir / f"{_safe_name(case.case_id)}" / "warmup"
    warmup_dir.mkdir(parents=True, exist_ok=True)
    store = ReplayStore()
    live = options.mode is ExecutionMode.LIVE
    if live:
        model_override: Any = _live_model_factory(options, controller, store)
    else:
        scripted_store = store
        model_override = lambda selected: _recording_model(selected, scripted_store)  # noqa: E731
    recorder: WireProbeRecorder | None = None
    probe_gateways: list[WireProbeGateway] = []
    if _trajectory_enabled(dataset):
        recorder = WireProbeRecorder()
        model_override = _probe_override(model_override, recorder, probe_gateways)
    adapter = ScenarioAgentAdapter(
        host_kwargs_factory=_context_host_kwargs_factory(
            dataset,
            reasoning=_live_benchmark_reasoning() if live else None,
        ),
        model_override=model_override,
        fixture_data=dataset.fixtures,
        turn_interval_ms=int(plan["interval_ms"]),
    )
    env = create_case_environment(
        warmup_dir,
        case_id=f"{case.case_id}-warmup",
        repeat_index=repeat_index,
        fixture=case.environment.fixture,
    )
    started_at = _utc_now()
    try:
        observations: list[ScenarioObservation] = []
        observation_captures: list[tuple[Any, ...]] = []
        error: str | None = None
        for _ in range(max(1, warmup_repeat)):
            captured_before = len(recorder.captures) if recorder is not None else 0
            try:
                observation = await adapter.execute(warmup_case, env, warmup_dir)
            except Exception as exc:  # noqa: BLE001 - reported, never silently ignored
                error = f"{type(exc).__name__}: {exc}"
                break
            observations.append(observation)
            if recorder is not None:
                # Only the captures produced by this observation belong to it;
                # the recorder keeps accumulating across warmup repeats.
                observation_captures.append(recorder.captures[captured_before:])
        records: list[Any] = []
        trajectory_store = TrajectoryStore()
        for index, observation in enumerate(observations):
            observation_records = tuple(
                build_call_records(
                    case=warmup_case,
                    observation=observation,
                    suite_id=manifest.suite_id,
                    execution_mode=options.mode.value,
                    repeat_index=repeat_index,
                    session_id=observation.session_id,
                    turn_ids=tuple(f"warmup:{turn}" for turn in range(len(warmup_turns))),
                    journal_usage_simulated=not live,
                    identity=store.identity() if live else None,
                    stage="warmup",
                    business_domain=_business_domain(case),
                )
            )
            records.extend(observation_records)
            if recorder is not None:
                stage = "warmup" if len(observations) == 1 else f"warmup#{index + 1}"
                _merge_trajectory(
                    trajectory_store,
                    build_trajectory(
                        records=observation_records,
                        captures=observation_captures[index],
                        stage=stage,
                    ),
                )
        if records:
            write_call_records(warmup_dir / CONTEXT_CALLS_FILENAME, records)
        trajectory_summary: dict[str, Any] | None = None
        if len(trajectory_store):
            trajectory_store.write_jsonl(warmup_dir / CONTEXT_TRAJECTORY_FILENAME)
            trajectory_summary = _trajectory_summary(trajectory_store, repeat_index=repeat_index)
        summary = {
            "executed": error is None,
            "status": "succeeded" if error is None else "failed",
            "repeat": max(1, warmup_repeat),
            "turns": list(warmup_turns),
            "turn_ids": [f"warmup:{turn}" for turn in range(len(warmup_turns))],
            "call_count": len(records),
            "usage": _usage_totals(records),
            "started_at": started_at,
            "finished_at": _utc_now(),
            "error": error,
            "trajectory": trajectory_summary,
        }
        return summary, tuple(records), error
    finally:
        await _close_probes(probe_gateways)
        discard_case_environment(env)


def _business_domain(case: ScenarioCase) -> str | None:
    spec = getattr(case, "context", None)
    return spec.business_domain if spec is not None else None


async def _sleep_interval(interval_ms: int) -> int:
    """Await the configured request interval without blocking the event loop."""

    if interval_ms <= 0:
        return 0
    started = time.monotonic()
    await asyncio.sleep(interval_ms / 1000)
    return int((time.monotonic() - started) * 1000)


async def _execute_case(
    *,
    case: ScenarioCase,
    dataset: ContextDataset,
    manifest: SuiteManifest,
    suite_dir: Path,
    options: Any,
    repeat_index: int,
    controller: SuiteBudgetController | None = None,
) -> tuple[CaseResult, dict[str, Any]]:
    suffix = "" if repeat_index == 0 else f"-r{repeat_index}"
    case_dir = suite_dir / f"{_safe_name(case.case_id)}{suffix}"
    case_dir.mkdir(parents=True, exist_ok=True)
    turn_ids = _turn_ids(case)
    started_at = _utc_now()
    live = options.mode is ExecutionMode.LIVE
    replay_source_value = getattr(options, "replay_source", None)
    replay_source_dir = (
        _resolve_replay_source_dir(options, manifest.suite_id, case, suffix)
        if options.replay and replay_source_value is not None
        else None
    )

    store = ReplayStore()
    if replay_source_dir is not None:
        source_replay = replay_source_dir / CONTEXT_REPLAY_FILENAME
        (case_dir / CONTEXT_REPLAY_FILENAME).write_text(
            source_replay.read_text(encoding="utf-8"), encoding="utf-8"
        )
        store = ReplayStore.from_jsonl(source_replay)
    # Captured provider answers cannot match scripted answer text, so
    # answer-content assertions only apply to scripted executions.
    scoring_case = _scoring_case_for_capture(case) if live or replay_source_dir else case
    plan = _cache_plan(case, options)
    warmup_summary: dict[str, Any] | None = None
    warmup_records: tuple[Any, ...] = ()
    if not options.replay and int(plan["warmup_repeat"]) > 0 and plan["warmup_turns"]:
        warmup_summary, warmup_records, warmup_error = await _execute_warmup(
            case=case,
            dataset=dataset,
            manifest=manifest,
            suite_dir=suite_dir,
            options=options,
            repeat_index=repeat_index,
            controller=controller,
            plan=plan,
        )
        if warmup_error is not None:
            failed = _budget_case(
                case,
                manifest,
                repeat_index,
                reason=f"warmup failed: {warmup_error}",
                mode=options.mode,
            )
            failed = replace(
                failed,
                failure_types=(FAILURE_WARMUP,),
                notes=f"warmup failed before measurement: {warmup_error}",
            )
            archive: dict[str, Any] = {
                "case_id": case.case_id,
                "title": case.title,
                "tags": list(case.tags),
                "turn_ids": list(turn_ids),
                "status": failed.status.value,
                "task_success": False,
                "final_disposition": None,
                "calls": [],
                "context_diff": None,
                "context_diffs": [],
                "assertions": [],
                "replay": None,
                "artifact_dir": str(case_dir),
                "experiment": {
                    **_experiment_payload(case, plan),
                    "interval_ms_measured": 0,
                },
                "warmup": warmup_summary,
                "trajectory": None,
                "uncovered": [],
                "_uncovered": [],
                "_records": (),
                "_warmup_records": (),
            }
            return failed, archive
    measured_interval_ms = 0 if options.replay else await _sleep_interval(int(plan["interval_ms"]))
    if replay_source_dir is not None:
        captured_capabilities = fake_model_capabilities()
        # Replay fingerprints include the recorded provider/model identity, which for a
        # live capture is the real provider rather than the dataset's scripted stub.
        captured_provider, captured_model = store.identity()
        model_override: Any = lambda selected: ReplayModelGateway(  # noqa: E731
            store,
            capabilities=captured_capabilities,
            provider_id=captured_provider or case.model.provider_id,
            model_id=captured_model or case.model.model_id,
        )
    elif live:
        model_override = _live_model_factory(options, controller, store)
    else:
        scripted_store = store
        model_override = lambda selected: _recording_model(selected, scripted_store)  # noqa: E731
    recorder: WireProbeRecorder | None = None
    probe_gateways: list[WireProbeGateway] = []
    if _trajectory_enabled(dataset):
        recorder = WireProbeRecorder()
        model_override = _probe_override(model_override, recorder, probe_gateways)
    record_adapter = ScenarioAgentAdapter(
        host_kwargs_factory=_context_host_kwargs_factory(
            dataset,
            reasoning=(
                _live_benchmark_reasoning() if live or replay_source_dir is not None else None
            ),
        ),
        model_override=model_override,
        fixture_data=dataset.fixtures,
        turn_interval_ms=int(plan["interval_ms"]),
    )
    record_dir = case_dir / ("replay" if replay_source_dir is not None else "record")
    record_env = create_case_environment(
        record_dir,
        case_id=case.case_id,
        repeat_index=repeat_index,
        fixture=case.environment.fixture,
    )
    replay_summary: dict[str, Any] | None = None
    replay_observation: ScenarioObservation | None = None
    replay_records: tuple[Any, ...] = ()
    try:
        observation = await record_adapter.execute(scoring_case, record_env, record_dir)
        captured_identity = store.identity() if (live or replay_source_dir is not None) else None
        records = build_call_records(
            case=case,
            observation=observation,
            suite_id=manifest.suite_id,
            execution_mode=("replay" if replay_source_dir is not None else options.mode.value),
            repeat_index=repeat_index,
            session_id=observation.session_id,
            turn_ids=turn_ids,
            journal_usage_simulated=not live and replay_source_dir is None,
            identity=captured_identity,
            stage="measurement",
            business_domain=_business_domain(case),
        )
        write_call_records(case_dir / CONTEXT_CALLS_FILENAME, records)
        trajectory_store = TrajectoryStore()
        trajectory_summary: dict[str, Any] | None = None
        if recorder is not None:
            trajectory_store = build_trajectory(
                records=records,
                captures=recorder.captures,
                stage="measurement",
            )
            if len(trajectory_store):
                trajectory_store.write_jsonl(case_dir / CONTEXT_TRAJECTORY_FILENAME)
                trajectory_summary = _trajectory_summary(
                    trajectory_store,
                    repeat_index=repeat_index,
                )
        if live:
            store.write_jsonl(case_dir / CONTEXT_REPLAY_FILENAME)
            captured_provider, captured_model = store.identity()
            replay_summary = {
                "captured_exchanges": len(store),
                "capture_file": str(case_dir / CONTEXT_REPLAY_FILENAME),
                "transport_evidence": "provider",
                "provider_replay": "recorded",
                "provider_id": captured_provider,
                "model_id": captured_model,
                "journal_usage_simulated": False,
            }
        elif replay_source_dir is not None:
            replay_summary = {
                "source_case_dir": str(replay_source_dir),
                "replayed_calls": len(records),
                "transport_evidence": "provider",
                "provider_replay": "replayed_from_capture",
                "journal_usage_simulated": True,
            }
        elif options.replay:
            store.write_jsonl(case_dir / CONTEXT_REPLAY_FILENAME)
            replay_store = ReplayStore.from_jsonl(case_dir / CONTEXT_REPLAY_FILENAME)
            replay_adapter = ScenarioAgentAdapter(
                host_kwargs_factory=_context_host_kwargs_factory(dataset),
                model_override=lambda selected: ReplayModelGateway(
                    replay_store,
                    capabilities=fake_model_capabilities(),
                    provider_id=case.model.provider_id,
                    model_id=case.model.model_id,
                ),
                fixture_data=dataset.fixtures,
            )
            replay_dir = case_dir / "replay"
            replay_env = create_case_environment(
                replay_dir,
                case_id=case.case_id,
                repeat_index=repeat_index,
                fixture=case.environment.fixture,
            )
            try:
                replay_observation = await replay_adapter.execute(case, replay_env, replay_dir)
            finally:
                discard_case_environment(replay_env)
            replay_records = build_call_records(
                case=case,
                observation=replay_observation,
                suite_id=manifest.suite_id,
                execution_mode=options.mode.value,
                repeat_index=repeat_index,
                session_id=replay_observation.session_id,
                turn_ids=turn_ids,
                journal_usage_simulated=True,
                stage="measurement",
                business_domain=_business_domain(case),
            )
            comparable_records = tuple(
                replace_record(record, journal_usage_simulated=False) for record in records
            )
            comparable = tuple(
                replace_record(record, journal_usage_simulated=False) for record in replay_records
            )
            equal, differences = compare_deterministic_records(comparable_records, comparable)
            replay_summary = {
                "recorded_exchanges": len(store),
                "replayed_calls": len(replay_records),
                "request_fingerprints_identical": equal,
                "differences": differences,
                "transport_evidence": "not_captured_offline",
                "provider_replay": "NOT RUN: requires HARNESS_MODEL_* and paid authorization",
                "journal_usage_simulated": True,
            }
        scoring = score_scenario(scoring_case, observation)
        if replay_observation is not None:
            replay_scoring = score_scenario(case, replay_observation)
            replay_summary = {
                **(replay_summary or {}),
                "replay_status": replay_scoring.status.value,
                "replay_matches_record_status": replay_scoring.status is scoring.status,
            }
        context_assertions, uncovered = _context_assertions(
            case=case,
            observation=observation,
            records=records,
            turn_ids=turn_ids,
        )
        scoring = _apply_context_assertions(scoring, context_assertions)
        diff_payload, main_diff = _build_diffs(records)
        finished_at = _utc_now()
        result = _case_result(
            case=case,
            manifest=manifest,
            observation=observation,
            scoring=scoring,
            mode=options.mode,
            repeat_index=repeat_index,
            artifact_dir=case_dir,
            started_at=started_at,
            finished_at=finished_at,
        )
        archive = {
            "case_id": case.case_id,
            "title": case.title,
            "tags": list(case.tags),
            "business_domain": _business_domain(case),
            "turn_ids": list(turn_ids),
            "status": scoring.status.value,
            "task_success": scoring.task_success,
            "final_disposition": observation.final_disposition,
            "experiment": {
                **_experiment_payload(case, plan),
                "interval_ms_measured": measured_interval_ms,
                "turn_intervals_ms": list(observation.evidence.get("turn_intervals_ms", ())),
                "deterministic_window": _history_window_evidence(records, len(turn_ids)),
            },
            "warmup": warmup_summary,
            "trajectory": trajectory_summary,
            "calls": [_call_payload(record) for record in records],
            "context_diff": main_diff,
            "context_diffs": diff_payload,
            "assertions": [to_jsonable(assertion) for assertion in context_assertions],
            "replay": replay_summary,
            "artifact_dir": str(case_dir),
            "uncovered": list(uncovered),
            "_uncovered": uncovered,
            "_records": records,
            "_warmup_records": warmup_records,
            "_trajectory": trajectory_store,
        }
        (case_dir / CONTEXT_DIFF_FILENAME).write_text(
            json.dumps(diff_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return result, archive
    finally:
        await _close_probes(probe_gateways)
        discard_case_environment(record_env)


def _recording_model(case: ScenarioCase, store: ReplayStore) -> Any:
    model = build_scripted_model(case.model)
    return RecordingModelGateway(model, store)


def _scoring_case_for_capture(case: ScenarioCase) -> ScenarioCase:
    """Drop scripted answer-text assertions for captured provider executions.

    A live provider (or a replay of its capture) cannot reproduce the exact
    answer text stored in a scripted dataset.  Task-outcome, disposition,
    call-count, tool and contract assertions still apply.
    """

    assertions = case.assertions
    if (
        not assertions.final_answer_contains
        and not assertions.user_visible_result_contains
        and assertions.model_calls_max is None
    ):
        return case
    return replace(
        case,
        assertions=replace(
            assertions,
            final_answer_contains=(),
            user_visible_result_contains=(),
            model_calls_max=None,
        ),
    )


def _resolve_replay_source_dir(
    options: Any, suite_id: str, case: ScenarioCase, suffix: str
) -> Path:
    """Locate the captured ``replay.jsonl`` for one case inside an archive."""

    raw_source = getattr(options, "replay_source", None)
    if raw_source is None:
        raise ContextBenchmarkError(
            "replay source is not configured; replay captures are local-only and "
            "not included in the public package"
        )
    replay_baseline = getattr(options, "replay_baseline", None)
    root = Path(raw_source).expanduser()
    if is_local_replay_map_path(root):
        try:
            return resolve_local_replay_map(
                root,
                baseline_id=replay_baseline,
                suite_id=suite_id,
                case_id=case.case_id,
                suffix=suffix,
                expected_case_dirname=f"{_safe_name(case.case_id)}{suffix}",
            )
        except LocalReplayMapError as exc:
            raise ContextBenchmarkError(str(exc)) from exc
    if replay_baseline is not None:
        raise ContextBenchmarkError(
            "replay baseline selection requires an explicit local replay map JSON file "
            "for --replay-source"
        )
    if root.is_file():
        root = root.parent
    case_dirname = f"{_safe_name(case.case_id)}{suffix}"
    candidates = (root / case_dirname, root / suite_id / case_dirname, root)
    for candidate in candidates:
        if (candidate / CONTEXT_REPLAY_FILENAME).is_file():
            return candidate
    raise ContextBenchmarkError(
        f"replay source {root} has no {CONTEXT_REPLAY_FILENAME} for case {case.case_id!r}"
    )


def _live_model_factory(
    options: Any,
    controller: SuiteBudgetController | None,
    store: ReplayStore,
) -> Any:
    """Build one recording, budget-admitted gateway per case."""

    if controller is None:
        raise ContextBenchmarkError("live execution requires a suite budget controller")

    def build(_selected: ScenarioCase) -> Any:
        live = load_live_model(options.environ, require_budget=True)
        return RecordingModelGateway(
            _LiveBudgetGateway(live.gateway, controller),
            store,
        )

    return build


class _LiveBudgetGateway:
    """Delegating gateway that admits and accounts every paid model call."""

    def __init__(self, gateway: Any, controller: SuiteBudgetController) -> None:
        self._gateway = gateway
        self._controller = controller
        self._requests: list[Any] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._gateway, name)

    @property
    def requests(self) -> list[Any]:
        """Requests admitted to the provider, used for call-record collection."""

        return list(self._requests)

    async def infer(self, request: Any) -> Any:
        prompt_text = "".join(
            str(getattr(message, "content", "")) for message in getattr(request, "messages", ())
        )
        for attempt in range(2):
            decision = self._controller.reserve_tokens_for_call(estimate_tokens(prompt_text))
            if decision.denied:
                raise BudgetExhaustedError(decision.reason or "suite budget exhausted")
            try:
                response = await self._gateway.infer(request)
            except ProviderToolCallError as error:
                if error.reason is ToolCallErrorReason.NAME_INVALID and attempt == 0:
                    LOGGER.warning(
                        "live provider returned an invalid tool-call name; retrying once"
                    )
                    continue
                # The call reached the provider, so its evidence must exist even
                # when the provider failed; otherwise probe captures end up
                # without a call record and trajectory assembly aborts the suite.
                self._requests.append(request)
                raise
            except Exception:
                self._requests.append(request)
                raise
            self._requests.append(request)
            usage = getattr(response, "usage", None)
            cost_usd: float | None = None
            if usage is not None and getattr(usage, "cost_usd_micros", None) is not None:
                cost_usd = usage.cost_usd_micros / 1_000_000
            self._controller.record_model_call(
                input_tokens=getattr(usage, "input_tokens", None) if usage is not None else None,
                output_tokens=getattr(usage, "output_tokens", None) if usage is not None else None,
                cost_usd=cost_usd,
            )
            return response
        raise AssertionError("unreachable: retry loop must return or raise")


def _build_diffs(
    records: Sequence[Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    grouped = records_by_turn(records)
    turn_indices = sorted(grouped)
    diffs: list[dict[str, Any]] = []
    for previous_turn, current_turn in zip(turn_indices, turn_indices[1:], strict=False):
        previous_record = grouped[previous_turn][-1]
        current_record = grouped[current_turn][-1]
        component_diff = diff_components(previous_record.components, current_record.components)
        diff = diff_call_components(previous_record, current_record)
        diff["from_turn"] = previous_turn
        diff["to_turn"] = current_turn
        diff["summary"] = diff_summary_text(component_diff)
        diffs.append(diff)
    payload = {"schema_version": "context-diff/1.0", "diffs": diffs}
    main = diffs[-1] if diffs else None
    return payload, main


def _case_result(
    *,
    case: ScenarioCase,
    manifest: SuiteManifest,
    observation: ScenarioObservation,
    scoring: ScenarioScoring,
    mode: ExecutionMode,
    repeat_index: int,
    artifact_dir: Path,
    started_at: str,
    finished_at: str,
) -> CaseResult:
    return CaseResult(
        case_id=case.case_id,
        suite_id=manifest.suite_id,
        execution_mode=mode,
        entry=case.entry,
        assembly=observation.assembly,
        status=scoring.status,
        reachability=Reachability.INTEGRATION_VERIFIED,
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
        notes=case.notes,
        started_at=started_at,
        finished_at=finished_at,
    )


def _budget_case(
    case: ScenarioCase,
    manifest: SuiteManifest,
    repeat_index: int,
    *,
    reason: str,
    mode: ExecutionMode,
) -> CaseResult:
    return CaseResult(
        case_id=case.case_id,
        suite_id=manifest.suite_id,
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
        errors=(
            RunError(
                category=ErrorCategory.BUDGET,
                code="suite_budget_exhausted",
                message=reason,
                retryable=False,
                source="context_runner",
            ),
        ),
        failure_types=(FAILURE_BUDGET,),
        notes="not executed: benchmark suite budget exhausted",
    )


def _not_run_case(
    case: ScenarioCase,
    manifest: SuiteManifest,
    reason: str,
) -> CaseResult:
    return CaseResult(
        case_id=case.case_id,
        suite_id=manifest.suite_id,
        execution_mode=ExecutionMode.LIVE,
        entry=case.entry,
        assembly=AssemblyKind.HOST_CONTROL_API.value,
        status=ResultStatus.NOT_RUN,
        reachability=Reachability.NOT_VERIFIED,
        task_success=None,
        final_disposition=None,
        run_id=None,
        session_id=None,
        journal_reference=None,
        repeat_index=0,
        sample_index=0,
        metrics=CaseMetrics(cost_source="unavailable"),
        errors=(
            RunError(
                category=ErrorCategory.ADAPTER,
                code=FAILURE_LIVE_OPT_IN,
                message=reason,
                retryable=False,
                source="context_runner",
            ),
        ),
        failure_types=(FAILURE_LIVE_OPT_IN,),
        notes=reason,
    )


def _missing_capture_case(
    case: ScenarioCase,
    manifest: SuiteManifest,
    repeat_index: int,
    *,
    reason: str,
    mode: ExecutionMode,
) -> CaseResult:
    return CaseResult(
        case_id=case.case_id,
        suite_id=manifest.suite_id,
        execution_mode=mode,
        entry=case.entry,
        assembly=AssemblyKind.HOST_CONTROL_API.value,
        status=ResultStatus.NOT_RUN,
        reachability=Reachability.NOT_VERIFIED,
        task_success=None,
        final_disposition=None,
        run_id=None,
        session_id=None,
        journal_reference=None,
        repeat_index=repeat_index,
        sample_index=0,
        metrics=CaseMetrics(cost_source="unavailable"),
        errors=(
            RunError(
                category=ErrorCategory.ADAPTER,
                code=FAILURE_SKIPPED,
                message=reason,
                retryable=False,
                source="context_runner",
            ),
        ),
        failure_types=(FAILURE_SKIPPED,),
        notes=reason,
    )


def _blocked_live_suite(
    *,
    manifest: SuiteManifest,
    dataset: ContextDataset,
    cases: Sequence[ScenarioCase],
    suite_dir: Path,
    options: Any,
    repeat: int,
    reason: str,
    budget: Any | None = None,
) -> SuiteResult:
    case_results = tuple(_not_run_case(case, manifest, reason) for case in cases)
    payload = {
        "schema_version": CONTEXT_REPORT_SCHEMA_VERSION,
        "suite_id": manifest.suite_id,
        "title": manifest.title,
        "profile": options.profile or DEFAULT_PROFILE,
        "mode": "live",
        "manifest": _manifest_payload(
            options=options,
            dataset=dataset,
            cases=cases,
            repeat=repeat,
            repository_root=options.repository_root,
            artifacts_root=suite_dir,
            budget=budget,
            suite=manifest,
        ),
        "cases": [
            {
                "case_id": case.case_id,
                "title": case.title,
                "status": ResultStatus.NOT_RUN.value,
                "calls": [],
                "assertions": [],
                "replay": None,
                "uncovered": [UNCOVERED_LIVE],
            }
            for case in cases
        ],
        "aggregates": _aggregate_payload(cases=case_results, calls=()),
        "suite_assertions": [],
        "uncovered": [UNCOVERED_LIVE, UNCOVERED_PROVIDER_EVIDENCE],
        "notes": [reason],
    }
    _write_archive(suite_dir, payload)
    return _suite_result(
        manifest=manifest,
        cases=case_results,
        repeat=repeat,
        mode=ExecutionMode.LIVE,
    )


def _live_block_reason(options: Any) -> str | None:
    """Return a reason string when paid live execution must be refused."""

    gates: list[str] = []
    if not options.allow_live:
        gates.append("missing --allow-live")
    if not options.allow_paid:
        gates.append("missing --allow-paid (explicit paid authorization)")
    budget_configured = (
        options.budget.max_cost_usd is not None or options.budget.max_cases is not None
    )
    if not budget_configured:
        gates.append("missing benchmark budget (--max-cost-usd/--max-cases)")
    if not options.warmup and not options.request_interval_ms:
        gates.append("cache warmup/request interval are both 0")
    if gates:
        return f"live execution blocked: {'; '.join(gates)}"
    try:
        validate_live_mode(options.environ, budget_configured=budget_configured)
    except LiveModeUnavailable as exc:
        return f"live execution blocked: {exc}"
    return None


def _suite_result(
    *,
    manifest: SuiteManifest,
    cases: Sequence[CaseResult],
    repeat: int,
    mode: ExecutionMode,
) -> SuiteResult:
    case_tuple = tuple(cases)
    reachability = (
        Reachability.NOT_VERIFIED
        if mode is ExecutionMode.LIVE
        else Reachability.INTEGRATION_VERIFIED
    )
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


# ---------------------------------------------------------------------------
# Archive rendering
# ---------------------------------------------------------------------------


def _write_archive(suite_dir: Path, payload: Mapping[str, Any]) -> None:
    suite_dir.mkdir(parents=True, exist_ok=True)
    (suite_dir / CONTEXT_REPORT_JSON).write_text(
        json.dumps(dict(payload), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (suite_dir / CONTEXT_REPORT_MARKDOWN).write_text(
        _render_markdown(payload),
        encoding="utf-8",
    )


def _render_markdown(payload: Mapping[str, Any]) -> str:
    manifest = payload.get("manifest", {})
    aggregates = payload.get("aggregates", {})
    lines = [
        "# Context-engineering benchmark report",
        "",
        f"- suite: `{payload.get('suite_id')}` profile `{payload.get('profile')}` "
        f"mode `{payload.get('mode')}`",
        f"- generated: {manifest.get('generated_at')}",
        f"- dataset: {manifest.get('dataset', {}).get('dataset_id')} "
        f"sha256 {manifest.get('dataset', {}).get('sha256')}",
        f"- fixture catalog: {manifest.get('dataset', {}).get('fixture_catalog_version')}",
        f"- git: {manifest.get('source', {}).get('git_commit')} "
        f"(dirty={manifest.get('source', {}).get('worktree_dirty')}, "
        f"digest={manifest.get('source', {}).get('source_digest')})",
        f"- repeat/seed/warmup/interval: {manifest.get('repeat')}/"
        f"{manifest.get('seed')}/{manifest.get('request_params', {}).get('warmup')}/"
        f"{manifest.get('request_params', {}).get('request_interval_ms')}",
        "",
        "## Summary",
        "",
        "| case | status | calls | tools | compactions |",
        "| --- | --- | --- | --- | --- |",
    ]
    for case in payload.get("cases", ()):
        calls = case.get("calls", ())
        tool_ids = sorted(
            {
                capability_id
                for call in calls
                for capability_id in call.get("tool_capability_ids", ())
            }
        )
        compactions = sum(len(call.get("compaction_events", ())) for call in calls)
        lines.append(
            f"| {case.get('case_id')} | {case.get('status')} | {len(calls)} | "
            f"{', '.join(tool_ids) or '-'} | {compactions} |"
        )
    lines.extend(
        [
            "",
            "## Aggregates",
            "",
            f"- cases: {aggregates.get('case_count')} "
            f"(passed {aggregates.get('passed_cases')}, failed "
            f"{aggregates.get('failed_cases')}, not run {aggregates.get('not_run_cases')})",
            f"- attempts: {aggregates.get('attempts')}",
            f"- input tokens: {aggregates.get('total_input_tokens')}; "
            f"cache read: {aggregates.get('total_cache_read_tokens')}; "
            f"ratio: {aggregates.get('cache_read_ratio')}",
            f"- estimated input tokens: {aggregates.get('estimated_input_tokens')}",
            f"- latency p50/p95: {aggregates.get('latency_p50_ms')} / "
            f"{aggregates.get('latency_p95_ms')} ms; first token p50/p95: "
            f"{aggregates.get('first_token_latency_p50_ms')} / "
            f"{aggregates.get('first_token_latency_p95_ms')} ms",
            f"- provider reported calls: {aggregates.get('provider_reported_calls')}; "
            f"provider cache hit ratio: {aggregates.get('provider_cache_hit_ratio')}",
            f"- usage complete calls: {aggregates.get('usage_complete_calls')}; "
            f"prefix diagnostic calls: {aggregates.get('prefix_diagnostic_calls')}; "
            f"compaction events: {aggregates.get('compaction_events')}",
            "",
        ]
    )
    stages = payload.get("aggregates_by_stage") or {}
    if stages:
        lines.extend(["## Stage aggregates", ""])
        for stage in ("measurement", "warmup", "total"):
            stage_payload = stages.get(stage)
            if not isinstance(stage_payload, Mapping):
                continue
            lines.append(
                f"- {stage}: attempts {stage_payload.get('attempts')}, "
                f"input {stage_payload.get('total_input_tokens')}, "
                f"cache read {stage_payload.get('total_cache_read_tokens')}, "
                f"ratio {stage_payload.get('cache_read_ratio')}"
            )
        lines.append("")
    trajectory = payload.get("trajectory")
    if isinstance(trajectory, Mapping):
        lines.extend(["## Fixed trajectory", ""])
        totals = trajectory.get("totals") or {}
        lines.append(
            f"- trajectories: {totals.get('trajectories')}; "
            f"records: {totals.get('records')}; statuses: {totals.get('status')}"
        )
        for case_payload in trajectory.get("cases", ()):
            repeats = case_payload.get("repeats") or ()
            fingerprints = ", ".join(
                f"r{item.get('repeat')}={item.get('fingerprint')}" for item in repeats
            )
            lines.append(
                f"- {case_payload.get('case_id')}: {len(repeats)} repeat(s); "
                f"records {sum(int(item.get('records') or 0) for item in repeats)}; "
                f"fingerprints {fingerprints or '-'}"
            )
        lines.append("")
    lines.extend(
        [
            "## Suite assertions",
            "",
        ]
    )
    for assertion in payload.get("suite_assertions", ()):
        mark = "PASS" if assertion.get("passed") else "FAIL"
        lines.append(f"- [{mark}] {assertion.get('name')}: {assertion.get('detail')}")
    if not payload.get("suite_assertions"):
        lines.append("- none")
    lines.extend(["", "## Uncovered", ""])
    for item in payload.get("uncovered", ()):
        lines.append(f"- {item}")
    if not payload.get("uncovered"):
        lines.append("- none")
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "CONTEXT_REPORT_JSON",
    "CONTEXT_REPORT_MARKDOWN",
    "CONTEXT_REPORT_SCHEMA_VERSION",
    "ContextBenchmarkError",
    "run_context_suite",
]
