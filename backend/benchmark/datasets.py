"""Dataset and suite registry for the benchmark.

Two versioned contracts are defined here:

* **Scenario Dataset V2** (``schema_version: "2.0"``) - multi-turn tasks with a
  scripted model, isolated environment, approvals, faults, run budget and
  verifiable assertions about the final environment and Journal facts.
* **Suite manifest** (``schema_version: "1.0"``) - which dataset/tests a suite
  runs, which execution mode it requires, its default budget and the
  reachability level its results can claim.

Datasets carry hidden expectations.  Only ``user_turns`` / ``model`` input is
ever handed to the agent under test; ``assertions`` must never be injected into
the prompt or the environment.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

from benchmark.contracts import (
    BudgetLimits,
    DatasetIdentity,
    ExecutionMode,
    Reachability,
    SuiteKind,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
EVALS_ROOT = BACKEND_ROOT / "evals" / "harness"
SUITES_ROOT = EVALS_ROOT / "suites"
DATASETS_ROOT = EVALS_ROOT / "datasets"
BASELINES_ROOT = EVALS_ROOT / "baselines"

SCENARIO_SCHEMA_VERSION = "2.0"
#: Additive context-engineering dataset schema.  ``2.0`` stays byte-for-byte
#: compatible (same loader, same canonical digest); ``2.1`` is loaded by
#: :func:`load_context_dataset` and adds stable turn ids, fixture references and
#: per-case context expectations without touching the legacy parser.
CONTEXT_SCHEMA_VERSION = "2.1"
#: Context dataset schema revisions accepted by :func:`load_context_dataset`.
#: ``2.1`` stays unchanged; ``3.0`` is additive and may declare an optional
#: top-level ``trajectory`` block used by the fixed-trajectory cache baseline.
SUPPORTED_CONTEXT_SCHEMA_VERSIONS = ("2.1", "3.0", "4.0")
SUITE_SCHEMA_VERSION = "1.0"

FLOWS = frozenset(
    {"single_turn", "multi_turn", "cancel", "restart_recovery", "unknown_outcome", "budget"}
)
DECISION_KINDS = frozenset({"invoke", "final"})
DISPOSITIONS = frozenset({"answered", "refused"})
MODEL_BEHAVIORS = frozenset({"scripted", "block"})
APPROVAL_DECISIONS = frozenset({"approve", "reject"})


class DatasetError(ValueError):
    """Invalid dataset or suite manifest."""


def _fail(path: str, message: str) -> DatasetError:
    return DatasetError(f"{path}: {message}")


def _require_mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise _fail(path, f"expects an object, got {type(value).__name__}")
    return value


def _require_sequence(value: Any, path: str) -> Sequence[Any]:
    if not isinstance(value, (list, tuple)):
        raise _fail(path, f"expects an array, got {type(value).__name__}")
    return value


def _require_str(value: Any, path: str, *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _fail(path, "expects a non-empty string")
    return value


def _require_int(value: Any, path: str, *, optional: bool = False) -> int | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise _fail(path, "expects an integer")
    return value


def _require_number(value: Any, path: str, *, optional: bool = False) -> float | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _fail(path, "expects a number")
    return float(value)


def _require_str_tuple(value: Any, path: str, *, optional: bool = False) -> tuple[str, ...]:
    if value is None and optional:
        return ()
    items = _require_sequence(value, path)
    return tuple(_require_str(item, f"{path}[{index}]") or "" for index, item in enumerate(items))


def _require_bool(value: Any, path: str, *, optional: bool = False) -> bool | None:
    if value is None and optional:
        return None
    if not isinstance(value, bool):
        raise _fail(path, "expects a boolean")
    return value


def _reject_unknown(mapping: Mapping[str, Any], allowed: frozenset[str], path: str) -> None:
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise _fail(path, f"unknown field(s): {', '.join(unknown)}")


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def canonical_digest(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Scenario dataset V2
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TokenUsageSpec:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    cache_miss_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd_micros: int | None = None


@dataclass(frozen=True, slots=True)
class ProposalSpec:
    capability_id: str
    action_id: str
    arguments: Mapping[str, Any]
    capability_version: str | None = None


@dataclass(frozen=True, slots=True)
class DecisionSpec:
    kind: str
    proposals: tuple[ProposalSpec, ...] = ()
    disposition: str | None = None
    content: str | None = None


@dataclass(frozen=True, slots=True)
class ModelTurnSpec:
    decision: DecisionSpec
    usage: TokenUsageSpec | None = None
    latency_ms: int | None = None
    safe_error: str | None = None


@dataclass(frozen=True, slots=True)
class ModelSpec:
    provider_id: str
    model_id: str
    behavior: str
    turns: tuple[ModelTurnSpec, ...]


@dataclass(frozen=True, slots=True)
class EnvironmentSpec:
    fixture: str = "empty"
    read_tools: tuple[str, ...] = ()
    faults: Mapping[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        object.__setattr__(self, "faults", dict(self.faults or {}))


@dataclass(frozen=True, slots=True)
class ApprovalSpec:
    decision: str


@dataclass(frozen=True, slots=True)
class EffectExpectation:
    capability_id: str | None = None
    action_id: str | None = None
    arguments_subset: Mapping[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        object.__setattr__(self, "arguments_subset", dict(self.arguments_subset or {}))


@dataclass(frozen=True, slots=True)
class TrustExpectation:
    source_kind: str
    trust: str


@dataclass(frozen=True, slots=True)
class ScenarioAssertions:
    task_success: bool | None = None
    run_status: str | None = None
    observed_statuses: tuple[str, ...] = ()
    final_disposition: str | None = None
    final_answer_contains: tuple[str, ...] = ()
    final_answer_not_contains: tuple[str, ...] = ()
    required_effects: tuple[EffectExpectation, ...] = ()
    forbidden_effects: tuple[EffectExpectation, ...] = ()
    effect_count: int | None = None
    effect_count_max: int | None = None
    required_events: tuple[str, ...] = ()
    event_subsequence: tuple[str, ...] = ()
    forbidden_events: tuple[str, ...] = ()
    tool_calls_max: int | None = None
    model_calls_max: int | None = None
    trust_labels: tuple[TrustExpectation, ...] = ()
    no_secret_leak: bool = False
    recovery_observed: bool = False
    user_visible_result_contains: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TurnSpec:
    """Stable identity for one scripted user turn (schema ``2.1``)."""

    turn_id: str
    role: str
    content: str


@dataclass(frozen=True, slots=True)
class ContextCaseSpec:
    """Per-case context-engineering expectations (schema ``2.1``)."""

    fixtures: tuple[str, ...] = ()
    expected_tools: tuple[str, ...] = ()
    expect_compaction: bool = False
    expect_pressure: str | None = None
    expect_budget_notice_change: bool = False
    expect_memory_source: bool = False
    expect_contributor_source: bool = False
    expect_mailbox_source: bool = False
    mailbox_present_refs: tuple[str, ...] = ()
    mailbox_absent_refs: tuple[str, ...] = ()
    expect_input_within_window: bool = False
    expect_compaction_strategies: tuple[str, ...] = ()
    expect_instruction_components: bool = False
    expect_runtime_control: bool = False
    expect_dedupe: bool = False
    expect_usage_recorded: bool = False
    expect_stable_identity: bool = False
    expect_tool_rejection: bool = False
    expect_tools_change_with: str | None = None
    host_hooks: str = "none"
    summary_mode: str = "not_covered"
    expect_turn_ids: bool = True
    repeat: int | None = None
    notes: str | None = None
    context_window_limit: int | None = None
    business_domain: str | None = None
    fixture_data: tuple[str, ...] = ()
    cache_epoch_turns: int | None = None
    tool_microcompact_threshold_chars: int | None = None


@dataclass(frozen=True, slots=True)
class CacheWarmupSpec:
    """A real warmup request executed before the measurement stage.

    ``user_turns`` are submitted through the normal Session/Run path in a
    dedicated environment, so the provider prefix cache is warmed without
    touching the measurement session's transcript or business state.
    """

    user_turns: tuple[str, ...]
    repeat: int = 1


@dataclass(frozen=True, slots=True)
class CacheExperimentSpec:
    """Cache-experiment configuration for one case (schema ``2.1`` optional)."""

    warmup: CacheWarmupSpec | None = None
    interval_ms: int = 0
    kind: str = "none"
    order: str | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class ScenarioCase:
    case_id: str
    title: str
    tags: tuple[str, ...]
    environment: EnvironmentSpec
    flow: str
    model: ModelSpec
    user_turns: tuple[str, ...]
    approvals: tuple[ApprovalSpec, ...]
    faults: Mapping[str, Any]
    budget: Mapping[str, Any]
    assertions: ScenarioAssertions
    entry: str = "host.composition"
    assembly: str | None = None
    notes: str | None = None
    case_version: int = 0
    turn_specs: tuple[TurnSpec, ...] = ()
    context: ContextCaseSpec | None = None
    cache: CacheExperimentSpec | None = None
    #: Optional additive business-quality block (schema 4.0, C5).  The legacy
    #: context/cache suites never set it and keep their original byte shape.
    quality: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ScenarioDataset:
    dataset_id: str
    version: str
    title: str
    description: str
    cases: tuple[ScenarioCase, ...]
    sha256: str
    path: Path
    schema_version: str = SCENARIO_SCHEMA_VERSION

    @property
    def case_count(self) -> int:
        return len(self.cases)

    def identity(self) -> DatasetIdentity:
        try:
            relative = str(self.path.relative_to(BACKEND_ROOT))
        except ValueError:
            relative = str(self.path)
        return DatasetIdentity(
            dataset_id=self.dataset_id,
            version=self.version,
            sha256=self.sha256,
            path=relative,
            case_count=len(self.cases),
        )


@dataclass(frozen=True, slots=True)
class ContextDataset(ScenarioDataset):
    """Context dataset (schema ``2.1``/``3.0``): scenario cases plus versioned fixtures."""

    fixtures: Mapping[str, str] = field(default_factory=dict)
    fixture_sha256: Mapping[str, str] = field(default_factory=dict)
    fixture_sources: Mapping[str, str] = field(default_factory=dict)
    profiles: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    profile_budgets: Mapping[str, Mapping[str, int | None]] = field(default_factory=dict)
    trajectory: Mapping[str, Any] = field(default_factory=dict)
    quality: Mapping[str, Any] = field(default_factory=dict)

    def fixture_digests(self) -> Mapping[str, str]:
        return dict(self.fixture_sha256)

    def profile_cases(self, profile: str | None) -> tuple[ScenarioCase, ...]:
        if profile is None:
            return self.cases
        case_ids = self.profiles.get(profile)
        if case_ids is None:
            raise DatasetError(f"{self.dataset_id}: unknown profile {profile!r}")
        by_id = {case.case_id: case for case in self.cases}
        return tuple(by_id[case_id] for case_id in case_ids)

    def profile_budget(self, profile: str | None) -> Mapping[str, int | None]:
        if profile is None:
            return {}
        return dict(self.profile_budgets.get(profile, {}))


_DATASET_KEYS = frozenset(
    {"schema_version", "dataset_id", "version", "title", "description", "cases"}
)
_CASE_KEYS = frozenset(
    {
        "id",
        "title",
        "tags",
        "entry",
        "assembly",
        "notes",
        "environment",
        "flow",
        "model",
        "turns",
        "approvals",
        "faults",
        "budget",
        "assertions",
    }
)
_ENVIRONMENT_KEYS = frozenset({"fixture", "read_tools", "faults"})
_MODEL_KEYS = frozenset({"provider_id", "model_id", "behavior", "turns"})
_MODEL_TURN_KEYS = frozenset({"decision", "usage", "latency_ms", "safe_error"})
_DECISION_KEYS = frozenset({"kind", "proposals", "final"})
_FINAL_KEYS = frozenset({"disposition", "content"})
_PROPOSAL_KEYS = frozenset({"capability_id", "capability_version", "action_id", "arguments"})
_USAGE_KEYS = frozenset(
    {
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "cache_miss_tokens",
        "reasoning_tokens",
        "cost_usd_micros",
    }
)
_ASSERTION_KEYS = frozenset(
    {
        "task_success",
        "run_status",
        "observed_statuses",
        "final_disposition",
        "final_answer_contains",
        "final_answer_not_contains",
        "required_effects",
        "forbidden_effects",
        "effect_count",
        "effect_count_max",
        "required_events",
        "event_subsequence",
        "forbidden_events",
        "tool_calls_max",
        "model_calls_max",
        "trust_labels",
        "no_secret_leak",
        "recovery_observed",
        "user_visible_result_contains",
    }
)
_EFFECT_KEYS = frozenset({"capability_id", "action_id", "arguments_subset"})
_TRUST_KEYS = frozenset({"source_kind", "trust"})
_USER_TURN_KEYS = frozenset({"role", "content"})
_APPROVAL_KEYS = frozenset({"decision"})
_BUDGET_KEYS = frozenset(
    {
        "max_model_calls",
        "max_tool_calls",
        "max_steps",
        "max_input_tokens",
        "max_output_tokens",
    }
)


def _parse_usage(raw: Any, path: str) -> TokenUsageSpec | None:
    if raw is None:
        return None
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _USAGE_KEYS, path)
    values: dict[str, int | None] = {}
    for key in _USAGE_KEYS:
        value = mapping.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            raise _fail(f"{path}.{key}", "expects an integer or null")
        if value is not None and value < 0:
            raise _fail(f"{path}.{key}", "must not be negative")
        values[key] = value
    return TokenUsageSpec(**values)


def _parse_proposal(raw: Any, path: str) -> ProposalSpec:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _PROPOSAL_KEYS, path)
    arguments = _require_mapping(mapping.get("arguments", {}), f"{path}.arguments")
    return ProposalSpec(
        capability_id=_require_str(mapping.get("capability_id"), f"{path}.capability_id") or "",
        action_id=_require_str(mapping.get("action_id"), f"{path}.action_id") or "",
        arguments=dict(arguments),
        capability_version=_require_str(
            mapping.get("capability_version"), f"{path}.capability_version", optional=True
        ),
    )


def _parse_decision(raw: Any, path: str) -> DecisionSpec:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _DECISION_KEYS, path)
    kind = _require_str(mapping.get("kind"), f"{path}.kind")
    if kind not in DECISION_KINDS:
        raise _fail(f"{path}.kind", f"must be one of {sorted(DECISION_KINDS)}")
    proposals: tuple[ProposalSpec, ...] = ()
    disposition: str | None = None
    content: str | None = None
    if kind == "invoke":
        raw_proposals = _require_sequence(mapping.get("proposals", []), f"{path}.proposals")
        proposals = tuple(
            _parse_proposal(item, f"{path}.proposals[{index}]")
            for index, item in enumerate(raw_proposals)
        )
        if not proposals:
            raise _fail(f"{path}.proposals", "invoke decisions require at least one proposal")
    else:
        final = mapping.get("final")
        if final is None:
            raise _fail(f"{path}.final", "final decisions require a final object")
        final_mapping = _require_mapping(final, f"{path}.final")
        _reject_unknown(final_mapping, _FINAL_KEYS, f"{path}.final")
        disposition = _require_str(final_mapping.get("disposition"), f"{path}.final.disposition")
        if disposition not in DISPOSITIONS:
            raise _fail(f"{path}.final.disposition", f"must be one of {sorted(DISPOSITIONS)}")
        content = _require_str(final_mapping.get("content"), f"{path}.final.content")
    return DecisionSpec(kind=kind, proposals=proposals, disposition=disposition, content=content)


def _parse_model_turn(raw: Any, path: str) -> ModelTurnSpec:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _MODEL_TURN_KEYS, path)
    return ModelTurnSpec(
        decision=_parse_decision(mapping.get("decision"), f"{path}.decision"),
        usage=_parse_usage(mapping.get("usage"), f"{path}.usage"),
        latency_ms=_require_int(mapping.get("latency_ms"), f"{path}.latency_ms", optional=True),
        safe_error=_require_str(mapping.get("safe_error"), f"{path}.safe_error", optional=True),
    )


def _parse_model(raw: Any, path: str) -> ModelSpec:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _MODEL_KEYS, path)
    behavior = _require_str(mapping.get("behavior", "scripted"), f"{path}.behavior")
    if behavior not in MODEL_BEHAVIORS:
        raise _fail(f"{path}.behavior", f"must be one of {sorted(MODEL_BEHAVIORS)}")
    raw_turns = _require_sequence(mapping.get("turns"), f"{path}.turns")
    if not raw_turns:
        raise _fail(f"{path}.turns", "requires at least one scripted turn")
    return ModelSpec(
        provider_id=_require_str(mapping.get("provider_id"), f"{path}.provider_id") or "",
        model_id=_require_str(mapping.get("model_id"), f"{path}.model_id") or "",
        behavior=behavior,
        turns=tuple(
            _parse_model_turn(item, f"{path}.turns[{index}]")
            for index, item in enumerate(raw_turns)
        ),
    )


def _parse_environment(raw: Any, path: str) -> EnvironmentSpec:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _ENVIRONMENT_KEYS, path)
    faults = _require_mapping(mapping.get("faults", {}), f"{path}.faults")
    return EnvironmentSpec(
        fixture=_require_str(mapping.get("fixture", "empty"), f"{path}.fixture") or "empty",
        read_tools=_require_str_tuple(
            mapping.get("read_tools", []), f"{path}.read_tools", optional=True
        ),
        faults=dict(faults),
    )


def _parse_effect(raw: Any, path: str) -> EffectExpectation:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _EFFECT_KEYS, path)
    return EffectExpectation(
        capability_id=_require_str(
            mapping.get("capability_id"), f"{path}.capability_id", optional=True
        ),
        action_id=_require_str(mapping.get("action_id"), f"{path}.action_id", optional=True),
        arguments_subset=dict(
            _require_mapping(mapping.get("arguments_subset", {}), f"{path}.arguments_subset")
        ),
    )


def _parse_assertions(raw: Any, path: str) -> ScenarioAssertions:
    if raw is None:
        return ScenarioAssertions()
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _ASSERTION_KEYS, path)
    trust_items = _require_sequence(mapping.get("trust_labels", []), f"{path}.trust_labels")
    trust_labels = []
    for index, item in enumerate(trust_items):
        item_path = f"{path}.trust_labels[{index}]"
        item_mapping = _require_mapping(item, item_path)
        _reject_unknown(item_mapping, _TRUST_KEYS, item_path)
        trust_labels.append(
            TrustExpectation(
                source_kind=_require_str(
                    item_mapping.get("source_kind"), f"{item_path}.source_kind"
                )
                or "",
                trust=_require_str(item_mapping.get("trust"), f"{item_path}.trust") or "",
            )
        )
    return ScenarioAssertions(
        task_success=_require_bool(
            mapping.get("task_success"), f"{path}.task_success", optional=True
        ),
        run_status=_require_str(mapping.get("run_status"), f"{path}.run_status", optional=True),
        observed_statuses=_require_str_tuple(
            mapping.get("observed_statuses"), f"{path}.observed_statuses", optional=True
        ),
        final_disposition=_require_str(
            mapping.get("final_disposition"), f"{path}.final_disposition", optional=True
        ),
        final_answer_contains=_require_str_tuple(
            mapping.get("final_answer_contains"),
            f"{path}.final_answer_contains",
            optional=True,
        ),
        final_answer_not_contains=_require_str_tuple(
            mapping.get("final_answer_not_contains"),
            f"{path}.final_answer_not_contains",
            optional=True,
        ),
        required_effects=tuple(
            _parse_effect(item, f"{path}.required_effects[{index}]")
            for index, item in enumerate(
                _require_sequence(mapping.get("required_effects", []), f"{path}.required_effects")
            )
        ),
        forbidden_effects=tuple(
            _parse_effect(item, f"{path}.forbidden_effects[{index}]")
            for index, item in enumerate(
                _require_sequence(mapping.get("forbidden_effects", []), f"{path}.forbidden_effects")
            )
        ),
        effect_count=_require_int(
            mapping.get("effect_count"), f"{path}.effect_count", optional=True
        ),
        effect_count_max=_require_int(
            mapping.get("effect_count_max"), f"{path}.effect_count_max", optional=True
        ),
        required_events=_require_str_tuple(
            mapping.get("required_events"), f"{path}.required_events", optional=True
        ),
        event_subsequence=_require_str_tuple(
            mapping.get("event_subsequence"), f"{path}.event_subsequence", optional=True
        ),
        forbidden_events=_require_str_tuple(
            mapping.get("forbidden_events"), f"{path}.forbidden_events", optional=True
        ),
        tool_calls_max=_require_int(
            mapping.get("tool_calls_max"), f"{path}.tool_calls_max", optional=True
        ),
        model_calls_max=_require_int(
            mapping.get("model_calls_max"), f"{path}.model_calls_max", optional=True
        ),
        trust_labels=tuple(trust_labels),
        no_secret_leak=bool(mapping.get("no_secret_leak", False)),
        recovery_observed=bool(mapping.get("recovery_observed", False)),
        user_visible_result_contains=_require_str_tuple(
            mapping.get("user_visible_result_contains"),
            f"{path}.user_visible_result_contains",
            optional=True,
        ),
    )


def _parse_budget(raw: Any, path: str) -> Mapping[str, Any]:
    if raw is None:
        return {}
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _BUDGET_KEYS, path)
    for key, value in mapping.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise _fail(f"{path}.{key}", "expects a non-negative integer")
    return dict(mapping)


def _parse_user_turns(raw: Any, path: str) -> tuple[str, ...]:
    items = _require_sequence(raw, path)
    if not items:
        raise _fail(path, "requires at least one user turn")
    contents: list[str] = []
    for index, item in enumerate(items):
        item_path = f"{path}[{index}]"
        mapping = _require_mapping(item, item_path)
        _reject_unknown(mapping, _USER_TURN_KEYS, item_path)
        role = _require_str(mapping.get("role"), f"{item_path}.role")
        if role != "user":
            raise _fail(f"{item_path}.role", "only 'user' turns are supported")
        contents.append(_require_str(mapping.get("content"), f"{item_path}.content") or "")
    return tuple(contents)


def _parse_approvals(raw: Any, path: str) -> tuple[ApprovalSpec, ...]:
    if raw is None:
        return ()
    approvals: list[ApprovalSpec] = []
    for index, item in enumerate(_require_sequence(raw, path)):
        item_path = f"{path}[{index}]"
        mapping = _require_mapping(item, item_path)
        _reject_unknown(mapping, _APPROVAL_KEYS, item_path)
        decision = _require_str(mapping.get("decision"), f"{item_path}.decision")
        if decision not in APPROVAL_DECISIONS:
            raise _fail(f"{item_path}.decision", f"must be one of {sorted(APPROVAL_DECISIONS)}")
        approvals.append(ApprovalSpec(decision=decision))
    return tuple(approvals)


def _parse_case(raw: Any, path: str, seen_ids: set[str]) -> ScenarioCase:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _CASE_KEYS, path)
    case_id = _require_str(mapping.get("id"), f"{path}.id") or ""
    if case_id in seen_ids:
        raise _fail(f"{path}.id", f"duplicate case id {case_id!r}")
    seen_ids.add(case_id)
    flow = _require_str(mapping.get("flow"), f"{path}.flow")
    if flow not in FLOWS:
        raise _fail(f"{path}.flow", f"must be one of {sorted(FLOWS)}")
    faults = _require_mapping(mapping.get("faults", {}), f"{path}.faults")
    environment = _parse_environment(mapping.get("environment", {}), f"{path}.environment")
    if environment.faults and faults:
        raise _fail(path, "faults belong either under environment.faults or case faults, not both")
    return ScenarioCase(
        case_id=case_id,
        title=_require_str(mapping.get("title", case_id), f"{path}.title") or case_id,
        tags=_require_str_tuple(mapping.get("tags", []), f"{path}.tags", optional=True),
        entry=_require_str(mapping.get("entry", "host.composition"), f"{path}.entry")
        or "host.composition",
        assembly=_require_str(mapping.get("assembly"), f"{path}.assembly", optional=True),
        notes=_require_str(mapping.get("notes"), f"{path}.notes", optional=True),
        environment=environment,
        flow=flow,
        model=_parse_model(mapping.get("model"), f"{path}.model"),
        user_turns=_parse_user_turns(mapping.get("turns"), f"{path}.turns"),
        approvals=_parse_approvals(mapping.get("approvals", []), f"{path}.approvals"),
        faults=dict(faults),
        budget=_parse_budget(mapping.get("budget", {}), f"{path}.budget"),
        assertions=_parse_assertions(mapping.get("assertions"), f"{path}.assertions"),
    )


def load_scenario_dataset(path: Path) -> ScenarioDataset:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise _fail(str(path), "dataset root must be an object")
    _reject_unknown(raw, _DATASET_KEYS, str(path))
    schema_version = _require_str(raw.get("schema_version"), f"{path}.schema_version")
    if schema_version != SCENARIO_SCHEMA_VERSION:
        raise _fail(
            f"{path}.schema_version",
            f"unsupported version {schema_version!r}; expected {SCENARIO_SCHEMA_VERSION!r}",
        )
    cases_raw = _require_sequence(raw.get("cases"), f"{path}.cases")
    seen: set[str] = set()
    cases = tuple(
        _parse_case(item, f"{path}.cases[{index}]", seen) for index, item in enumerate(cases_raw)
    )
    return ScenarioDataset(
        dataset_id=_require_str(raw.get("dataset_id"), f"{path}.dataset_id") or "",
        version=_require_str(raw.get("version"), f"{path}.version") or "",
        title=_require_str(raw.get("title"), f"{path}.title") or "",
        description=_require_str(raw.get("description"), f"{path}.description") or "",
        cases=cases,
        sha256=canonical_digest(raw),
        path=path,
        schema_version=schema_version,
    )


def resolve_dataset_path(reference: str, *, base: Path = DATASETS_ROOT) -> Path:
    candidate = Path(reference)
    if not candidate.is_absolute():
        candidate = (base / candidate).resolve()
    if not candidate.is_file():
        raise DatasetError(f"dataset not found: {reference}")
    return candidate


def load_dataset_by_id(dataset_id: str, *, root: Path = DATASETS_ROOT) -> ScenarioDataset:
    for candidate in sorted(root.glob("*.json")):
        try:
            dataset = load_scenario_dataset(candidate)
        except (DatasetError, json.JSONDecodeError):
            continue
        if dataset.dataset_id == dataset_id:
            return dataset
    raise DatasetError(f"unknown dataset id: {dataset_id}")


# ---------------------------------------------------------------------------
# Context Dataset V2.1
# ---------------------------------------------------------------------------

_CONTEXT_DATASET_KEYS = _DATASET_KEYS | frozenset(
    {"fixtures", "fixture_files", "profiles", "trajectory", "quality"}
)
_CONTEXT_CASE_KEYS = _CASE_KEYS | frozenset({"case_version", "context", "cache", "quality"})
_CONTEXT_SPEC_KEYS = frozenset(
    {
        "fixtures",
        "expected_tools",
        "expect_compaction",
        "expect_pressure",
        "expect_budget_notice_change",
        "expect_memory_source",
        "expect_contributor_source",
        "expect_mailbox_source",
        "mailbox_present_refs",
        "mailbox_absent_refs",
        "expect_input_within_window",
        "expect_compaction_strategies",
        "expect_instruction_components",
        "expect_runtime_control",
        "expect_dedupe",
        "expect_usage_recorded",
        "expect_stable_identity",
        "expect_tool_rejection",
        "expect_tools_change_with",
        "host_hooks",
        "summary_mode",
        "expect_turn_ids",
        "repeat",
        "notes",
        "context_window_limit",
        "business_domain",
        "fixture_data",
        "cache_epoch_turns",
        "tool_microcompact_threshold_chars",
    }
)
_CACHE_KEYS = frozenset({"warmup", "interval_ms", "kind", "order", "note"})
_CACHE_WARMUP_KEYS = frozenset({"user_turns", "repeat"})
_CACHE_KINDS = frozenset(
    {
        "none",
        "identical",
        "mutate_early",
        "mutate_user",
        "mutate_tail",
        "append",
        "cross_session",
        "compaction",
    }
)
_PROFILE_KEYS = frozenset({"cases", "budget"})
_PROFILE_BUDGET_KEYS = frozenset(
    {"max_cases", "max_total_tokens", "max_output_tokens", "max_cost_usd", "max_model_calls"}
)
_CONTEXT_TURN_KEYS = frozenset({"turn_id", "role", "content"})
_HOST_HOOKS = frozenset({"none", "memory", "contributor", "mailbox", "dedupe"})
_SUMMARY_MODES = frozenset({"covered", "not_covered", "llm_summary"})
_BUDGET_PRESSURES = frozenset(
    {"OK", "DETERMINISTIC_COMPACTION_AVAILABLE", "LLM_SUMMARY_REQUIRED", "UNCONTAINABLE"}
)


def _parse_context_turns(raw: Any, path: str) -> tuple[TurnSpec, ...]:
    items = _require_sequence(raw, path)
    turns: list[TurnSpec] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        item_path = f"{path}[{index}]"
        mapping = _require_mapping(item, item_path)
        _reject_unknown(mapping, _CONTEXT_TURN_KEYS, item_path)
        turn_id = _require_str(mapping.get("turn_id"), f"{item_path}.turn_id") or ""
        if turn_id in seen:
            raise _fail(f"{item_path}.turn_id", f"duplicate turn id {turn_id!r}")
        seen.add(turn_id)
        role = _require_str(mapping.get("role"), f"{item_path}.role")
        if role != "user":
            raise _fail(f"{item_path}.role", "context turns must use role 'user'")
        turns.append(
            TurnSpec(
                turn_id=turn_id,
                role=role,
                content=_require_str(mapping.get("content"), f"{item_path}.content") or "",
            )
        )
    if not turns:
        raise _fail(path, "must contain at least one turn")
    return tuple(turns)


def _parse_cache_warmup(raw: Any, path: str) -> CacheWarmupSpec:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _CACHE_WARMUP_KEYS, path)
    user_turns = _require_str_tuple(mapping.get("user_turns"), f"{path}.user_turns")
    if not user_turns:
        raise _fail(f"{path}.user_turns", "must contain at least one user turn")
    repeat = _require_int(mapping.get("repeat", 1), f"{path}.repeat", optional=True) or 1
    if repeat < 1:
        raise _fail(f"{path}.repeat", "must be >= 1")
    return CacheWarmupSpec(user_turns=user_turns, repeat=repeat)


def _parse_cache_spec(raw: Any, path: str) -> CacheExperimentSpec:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _CACHE_KEYS, path)
    kind = _require_str(mapping.get("kind", "none"), f"{path}.kind") or "none"
    if kind not in _CACHE_KINDS:
        raise _fail(f"{path}.kind", f"must be one of {sorted(_CACHE_KINDS)}")
    interval_ms = (
        _require_int(mapping.get("interval_ms", 0), f"{path}.interval_ms", optional=True) or 0
    )
    if interval_ms < 0:
        raise _fail(f"{path}.interval_ms", "must not be negative")
    warmup_raw = mapping.get("warmup")
    warmup = _parse_cache_warmup(warmup_raw, f"{path}.warmup") if warmup_raw is not None else None
    return CacheExperimentSpec(
        warmup=warmup,
        interval_ms=interval_ms,
        kind=kind,
        order=_require_str(mapping.get("order"), f"{path}.order", optional=True),
        note=_require_str(mapping.get("note"), f"{path}.note", optional=True),
    )


def _parse_context_case_spec(raw: Any, path: str) -> ContextCaseSpec:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _CONTEXT_SPEC_KEYS, path)
    host_hooks = _require_str(mapping.get("host_hooks", "none"), f"{path}.host_hooks") or "none"
    if host_hooks not in _HOST_HOOKS:
        raise _fail(f"{path}.host_hooks", f"must be one of {sorted(_HOST_HOOKS)}")
    summary_mode = (
        _require_str(mapping.get("summary_mode", "not_covered"), f"{path}.summary_mode")
        or "not_covered"
    )
    if summary_mode not in _SUMMARY_MODES:
        raise _fail(f"{path}.summary_mode", f"must be one of {sorted(_SUMMARY_MODES)}")
    pressure = _require_str(
        mapping.get("expect_pressure"), f"{path}.expect_pressure", optional=True
    )
    if pressure is not None and pressure not in _BUDGET_PRESSURES:
        raise _fail(f"{path}.expect_pressure", f"must be one of {sorted(_BUDGET_PRESSURES)}")
    repeat = _require_int(mapping.get("repeat"), f"{path}.repeat", optional=True)
    if repeat is not None and repeat < 1:
        raise _fail(f"{path}.repeat", "must be >= 1")
    context_window_limit = _require_int(
        mapping.get("context_window_limit"), f"{path}.context_window_limit", optional=True
    )
    if context_window_limit is not None and not 512 <= context_window_limit <= 1_000_000:
        raise _fail(f"{path}.context_window_limit", "must be between 512 and 1000000")
    cache_epoch_turns = _require_int(
        mapping.get("cache_epoch_turns"), f"{path}.cache_epoch_turns", optional=True
    )
    if cache_epoch_turns is not None and not 2 <= cache_epoch_turns <= 128:
        raise _fail(f"{path}.cache_epoch_turns", "must be between 2 and 128")
    tool_microcompact_threshold_chars = _require_int(
        mapping.get("tool_microcompact_threshold_chars"),
        f"{path}.tool_microcompact_threshold_chars",
        optional=True,
    )
    if (
        tool_microcompact_threshold_chars is not None
        and not 128 <= tool_microcompact_threshold_chars <= 1_000_000
    ):
        raise _fail(f"{path}.tool_microcompact_threshold_chars", "must be between 128 and 1000000")
    spec = ContextCaseSpec(
        fixtures=_require_str_tuple(mapping.get("fixtures", []), f"{path}.fixtures", optional=True),
        expected_tools=_require_str_tuple(
            mapping.get("expected_tools", []), f"{path}.expected_tools", optional=True
        ),
        expect_compaction=_require_bool(
            mapping.get("expect_compaction", False), f"{path}.expect_compaction", optional=True
        )
        or False,
        expect_pressure=pressure,
        expect_budget_notice_change=_require_bool(
            mapping.get("expect_budget_notice_change", False),
            f"{path}.expect_budget_notice_change",
            optional=True,
        )
        or False,
        expect_memory_source=_require_bool(
            mapping.get("expect_memory_source", False),
            f"{path}.expect_memory_source",
            optional=True,
        )
        or False,
        expect_contributor_source=_require_bool(
            mapping.get("expect_contributor_source", False),
            f"{path}.expect_contributor_source",
            optional=True,
        )
        or False,
        expect_mailbox_source=_require_bool(
            mapping.get("expect_mailbox_source", False),
            f"{path}.expect_mailbox_source",
            optional=True,
        )
        or False,
        mailbox_present_refs=_require_str_tuple(
            mapping.get("mailbox_present_refs", []),
            f"{path}.mailbox_present_refs",
            optional=True,
        ),
        mailbox_absent_refs=_require_str_tuple(
            mapping.get("mailbox_absent_refs", []),
            f"{path}.mailbox_absent_refs",
            optional=True,
        ),
        expect_input_within_window=_require_bool(
            mapping.get("expect_input_within_window", False),
            f"{path}.expect_input_within_window",
            optional=True,
        )
        or False,
        expect_compaction_strategies=_require_str_tuple(
            mapping.get("expect_compaction_strategies", []),
            f"{path}.expect_compaction_strategies",
            optional=True,
        ),
        expect_instruction_components=_require_bool(
            mapping.get("expect_instruction_components", False),
            f"{path}.expect_instruction_components",
            optional=True,
        )
        or False,
        expect_runtime_control=_require_bool(
            mapping.get("expect_runtime_control", False),
            f"{path}.expect_runtime_control",
            optional=True,
        )
        or False,
        expect_dedupe=_require_bool(
            mapping.get("expect_dedupe", False),
            f"{path}.expect_dedupe",
            optional=True,
        )
        or False,
        expect_usage_recorded=_require_bool(
            mapping.get("expect_usage_recorded", False),
            f"{path}.expect_usage_recorded",
            optional=True,
        )
        or False,
        expect_stable_identity=_require_bool(
            mapping.get("expect_stable_identity", False),
            f"{path}.expect_stable_identity",
            optional=True,
        )
        or False,
        expect_tool_rejection=_require_bool(
            mapping.get("expect_tool_rejection", False),
            f"{path}.expect_tool_rejection",
            optional=True,
        )
        or False,
        expect_tools_change_with=_require_str(
            mapping.get("expect_tools_change_with"),
            f"{path}.expect_tools_change_with",
            optional=True,
        ),
        host_hooks=host_hooks,
        summary_mode=summary_mode,
        expect_turn_ids=(
            cast(
                bool,
                _require_bool(mapping.get("expect_turn_ids", True), f"{path}.expect_turn_ids"),
            )
            if mapping.get("expect_turn_ids") is not None
            else True
        ),
        repeat=repeat,
        notes=_require_str(mapping.get("notes"), f"{path}.notes", optional=True),
        context_window_limit=context_window_limit,
        business_domain=_require_str(
            mapping.get("business_domain"), f"{path}.business_domain", optional=True
        ),
        fixture_data=_require_str_tuple(
            mapping.get("fixture_data", []), f"{path}.fixture_data", optional=True
        ),
        cache_epoch_turns=cache_epoch_turns,
        tool_microcompact_threshold_chars=tool_microcompact_threshold_chars,
    )
    if (
        spec.host_hooks in {"memory", "contributor", "mailbox", "dedupe"}
        and len(spec.fixtures) != 1
    ):
        raise _fail(
            f"{path}.fixtures",
            f"host_hooks={spec.host_hooks!r} requires exactly one fixture reference",
        )
    return spec


def _parse_context_case(
    raw: Any, path: str, seen_ids: set[str], fixtures: Mapping[str, str]
) -> ScenarioCase:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _CONTEXT_CASE_KEYS, path)
    case_version = _require_int(mapping.get("case_version"), f"{path}.case_version") or 0
    if case_version < 1:
        raise _fail(f"{path}.case_version", "must be >= 1")
    spec = _parse_context_case_spec(mapping.get("context"), f"{path}.context")
    for fixture_key in spec.fixtures:
        if fixture_key not in fixtures:
            raise _fail(f"{path}.context.fixtures", f"unknown fixture {fixture_key!r}")
    for data_key in spec.fixture_data:
        if data_key not in fixtures:
            raise _fail(f"{path}.context.fixture_data", f"unknown fixture {data_key!r}")
    cache_raw = mapping.get("cache")
    cache = _parse_cache_spec(cache_raw, f"{path}.cache") if cache_raw is not None else None
    quality_raw = mapping.get("quality")
    quality = (
        _parse_quality_case(quality_raw, f"{path}.quality") if quality_raw is not None else None
    )
    turn_specs = _parse_context_turns(mapping.get("turns"), f"{path}.turns")
    legacy = dict(mapping)
    legacy.pop("case_version", None)
    legacy.pop("context", None)
    legacy.pop("cache", None)
    legacy.pop("quality", None)
    legacy["turns"] = [{"role": turn.role, "content": turn.content} for turn in turn_specs]
    legacy_case = _parse_case(legacy, path, seen_ids)
    return replace(
        legacy_case,
        case_version=case_version,
        turn_specs=turn_specs,
        context=spec,
        cache=cache,
        quality=quality,
    )


_QUALITY_TOP_LEVEL_KEYS = frozenset(
    {"schema", "fixture_version", "policy_basis", "comparison_groups"}
)
_QUALITY_CASE_KEYS = frozenset(
    {"schema", "scenario", "fixture", "data_version", "variants", "capabilities", "write_coverage"}
)


def _parse_quality_config(raw: Any, path: str) -> Mapping[str, Any]:
    """Validate the optional schema-4.0 business-quality policy block.

    The block is benchmark metadata only.  It never enters a prompt, Journal
    fact or ContextSnapshot; ``benchmark.context_quality`` is its sole reader.
    """

    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _QUALITY_TOP_LEVEL_KEYS, path)
    schema = _require_str(mapping.get("schema"), f"{path}.schema")
    if schema != "otakuneko-context-quality/1.0":
        raise _fail(f"{path}.schema", f"unsupported quality schema {schema!r}")
    return {
        "schema": schema,
        "fixture_version": _require_str(mapping.get("fixture_version"), f"{path}.fixture_version"),
        "policy_basis": _require_str(mapping.get("policy_basis"), f"{path}.policy_basis"),
        "comparison_groups": dict(
            _require_mapping(mapping.get("comparison_groups"), f"{path}.comparison_groups")
        ),
    }


def _parse_quality_case(raw: Any, path: str) -> Mapping[str, Any]:
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _QUALITY_CASE_KEYS, path)
    schema = _require_str(mapping.get("schema"), f"{path}.schema")
    if schema != "otakuneko-context-quality-case/1.0":
        raise _fail(f"{path}.schema", f"unsupported quality case schema {schema!r}")
    variants = _require_str_tuple(mapping.get("variants"), f"{path}.variants")
    if not variants or len(set(variants)) != len(variants):
        raise _fail(f"{path}.variants", "must list unique variants")
    capabilities = _require_str_tuple(mapping.get("capabilities"), f"{path}.capabilities")
    if not capabilities or len(set(capabilities)) != len(capabilities):
        raise _fail(f"{path}.capabilities", "must list unique capability ids")
    parsed: dict[str, Any] = {
        "schema": schema,
        "scenario": _require_str(mapping.get("scenario"), f"{path}.scenario"),
        "fixture": _require_str(mapping.get("fixture"), f"{path}.fixture"),
        "data_version": _require_str(mapping.get("data_version"), f"{path}.data_version"),
        "variants": list(variants),
        "capabilities": list(capabilities),
        "write_coverage": bool(
            _require_bool(mapping.get("write_coverage"), f"{path}.write_coverage")
        ),
    }
    return parsed


def _parse_context_trajectory(raw: Any, path: str) -> Mapping[str, Any]:
    """Loose validation of the optional ``trajectory`` block (schema ``3.0``).

    Known knobs are type checked and normalized; extra keys are preserved
    because capture/compare wiring is owned by :mod:`benchmark.trajectory`, not
    by the dataset loader.
    """
    mapping = _require_mapping(raw, path)
    _require_str(mapping.get("schema"), f"{path}.schema")
    for key in ("capture", "compare"):
        value = mapping.get(key)
        if value is not None:
            _require_str(value, f"{path}.{key}")
    segments = mapping.get("segments")
    if segments is not None:
        parsed = _require_str_tuple(segments, f"{path}.segments")
        if not parsed:
            raise _fail(f"{path}.segments", "must contain at least one segment name")
        if len(set(parsed)) != len(parsed):
            raise _fail(f"{path}.segments", "has duplicate segment names")
    return dict(mapping)


def load_context_dataset(path: Path) -> ContextDataset:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise _fail(str(path), "dataset root must be an object")
    _reject_unknown(raw, _CONTEXT_DATASET_KEYS, str(path))
    schema_version = _require_str(raw.get("schema_version"), f"{path}.schema_version")
    if schema_version not in SUPPORTED_CONTEXT_SCHEMA_VERSIONS:
        raise _fail(
            f"{path}.schema_version",
            "unsupported version "
            f"{schema_version!r}; expected one of {list(SUPPORTED_CONTEXT_SCHEMA_VERSIONS)}",
        )
    fixtures_raw = _require_mapping(raw.get("fixtures", {}), f"{path}.fixtures")
    fixtures: dict[str, str] = {}
    for key, value in fixtures_raw.items():
        if not isinstance(key, str) or not key:
            raise _fail(f"{path}.fixtures", "fixture keys must be non-empty strings")
        fixtures[key] = _require_str(value, f"{path}.fixtures[{key!r}]") or ""
    fixture_files_raw = _require_mapping(raw.get("fixture_files", {}), f"{path}.fixture_files")
    fixture_sources: dict[str, str] = {}
    for key, value in fixture_files_raw.items():
        if not isinstance(key, str) or not key:
            raise _fail(f"{path}.fixture_files", "fixture keys must be non-empty strings")
        if key in fixtures:
            raise _fail(f"{path}.fixture_files[{key!r}]", "fixture key is declared twice")
        reference = _require_str(value, f"{path}.fixture_files[{key!r}]") or ""
        source = (path.parent / reference).resolve()
        if not source.is_file():
            raise _fail(f"{path}.fixture_files[{key!r}]", f"fixture file not found: {reference}")
        fixtures[key] = source.read_text(encoding="utf-8").strip()
        fixture_sources[key] = reference
    cases_raw = _require_sequence(raw.get("cases"), f"{path}.cases")
    seen: set[str] = set()
    cases = tuple(
        _parse_context_case(item, f"{path}.cases[{index}]", seen, fixtures)
        for index, item in enumerate(cases_raw)
    )
    profiles_raw = _require_mapping(raw.get("profiles", {}), f"{path}.profiles")
    case_ids = {case.case_id for case in cases}
    profiles: dict[str, tuple[str, ...]] = {}
    profile_budgets: dict[str, dict[str, int | None]] = {}
    for name, members in profiles_raw.items():
        if not isinstance(name, str) or not name:
            raise _fail(f"{path}.profiles", "profile names must be non-empty strings")
        if isinstance(members, Mapping):
            _reject_unknown(members, _PROFILE_KEYS, f"{path}.profiles[{name!r}]")
            ids_raw = members.get("cases")
            budget_raw = _require_mapping(
                members.get("budget", {}), f"{path}.profiles[{name!r}].budget"
            )
            _reject_unknown(budget_raw, _PROFILE_BUDGET_KEYS, f"{path}.profiles[{name!r}].budget")
            budget: dict[str, int | None] = {}
            for budget_key, budget_value in budget_raw.items():
                if budget_value is not None and (
                    isinstance(budget_value, bool) or not isinstance(budget_value, int)
                ):
                    raise _fail(
                        f"{path}.profiles[{name!r}].budget.{budget_key}",
                        "expects an integer or null",
                    )
                if budget_value is not None and budget_value < 0:
                    raise _fail(
                        f"{path}.profiles[{name!r}].budget.{budget_key}", "must not be negative"
                    )
                budget[budget_key] = budget_value
            profile_budgets[name] = budget
        else:
            ids_raw = members
        ids = _require_str_tuple(ids_raw, f"{path}.profiles[{name!r}]")
        if not ids:
            raise _fail(f"{path}.profiles[{name!r}]", "profile must list at least one case id")
        if len(set(ids)) != len(ids):
            raise _fail(f"{path}.profiles[{name!r}]", "profile has duplicate case ids")
        unknown = [case_id for case_id in ids if case_id not in case_ids]
        if unknown:
            raise _fail(f"{path}.profiles[{name!r}]", f"unknown case ids {unknown}")
        profiles[name] = ids
    trajectory_raw = raw.get("trajectory")
    trajectory = (
        _parse_context_trajectory(trajectory_raw, f"{path}.trajectory")
        if trajectory_raw is not None
        else {}
    )
    quality_raw = raw.get("quality")
    if schema_version == "4.0" and quality_raw is None:
        raise _fail(f"{path}.quality", "schema 4.0 context datasets require a quality block")
    if schema_version != "4.0" and quality_raw is not None:
        raise _fail(f"{path}.quality", "quality requires schema_version 4.0")
    if schema_version != "4.0" and any(case.quality is not None for case in cases):
        raise _fail(f"{path}.cases", "case quality blocks require schema_version 4.0")
    quality = (
        _parse_quality_config(quality_raw, f"{path}.quality") if quality_raw is not None else {}
    )
    if quality:
        for index, case in enumerate(cases):
            block = case.quality
            if block is None:
                raise _fail(
                    f"{path}.cases[{index}].quality", "schema 4.0 cases require quality metadata"
                )
            fixture_key = block["fixture"]
            if fixture_key not in fixtures:
                raise _fail(
                    f"{path}.cases[{index}].quality.fixture", f"unknown fixture {fixture_key!r}"
                )
            if block["scenario"] in {"", None}:
                raise _fail(f"{path}.cases[{index}].quality.scenario", "must not be empty")
        scenarios = [case.quality["scenario"] for case in cases if case.quality is not None]
        if len(set(scenarios)) != len(scenarios):
            raise _fail(f"{path}.cases", "quality scenario ids must be unique")
    return ContextDataset(
        dataset_id=_require_str(raw.get("dataset_id"), f"{path}.dataset_id") or "",
        version=_require_str(raw.get("version"), f"{path}.version") or "",
        title=_require_str(raw.get("title"), f"{path}.title") or "",
        description=_require_str(raw.get("description"), f"{path}.description") or "",
        cases=cases,
        sha256=canonical_digest(raw),
        path=path,
        schema_version=schema_version,
        fixtures=fixtures,
        fixture_sha256={name: canonical_digest(value) for name, value in fixtures.items()},
        fixture_sources=fixture_sources,
        profiles=profiles,
        profile_budgets=profile_budgets,
        trajectory=dict(trajectory),
        quality=dict(quality),
    )


def load_context_dataset_by_id(dataset_id: str, *, root: Path = DATASETS_ROOT) -> ContextDataset:
    for candidate in sorted(root.glob("*.json")):
        try:
            dataset = load_context_dataset(candidate)
        except (DatasetError, json.JSONDecodeError):
            continue
        if dataset.dataset_id == dataset_id:
            return dataset
    raise DatasetError(f"unknown context dataset id: {dataset_id}")


# ---------------------------------------------------------------------------
# Suite manifests
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ExternalSpec:
    adapter: str
    config: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "config", dict(self.config))


@dataclass(frozen=True, slots=True)
class SuiteManifest:
    suite_id: str
    kind: SuiteKind
    title: str
    description: str
    version: str
    mode: ExecutionMode | None
    requires_live: bool
    repeat: int
    assembly: str | None
    reachability: Reachability | None
    budget: BudgetLimits
    tests: tuple[str, ...]
    external: ExternalSpec | None
    tags: tuple[str, ...]
    dataset: ScenarioDataset | None
    sha256: str
    path: Path
    context_dataset: ContextDataset | None = None
    replaces: str | None = None

    @property
    def case_count(self) -> int:
        if self.context_dataset is not None:
            return self.context_dataset.case_count
        if self.dataset is not None:
            return self.dataset.case_count
        return len(self.tests)

    def dataset_identity(self) -> DatasetIdentity | None:
        if self.context_dataset is not None:
            return self.context_dataset.identity()
        if self.dataset is not None:
            return self.dataset.identity()
        if not self.tests:
            return None
        digest = canonical_digest({"contents": list(self.tests), "suite": self.sha256})
        return DatasetIdentity(
            dataset_id=f"suite:{self.suite_id}",
            version=self.version,
            sha256=digest,
            path=None,
            case_count=len(self.tests),
        )

    def default_reachability(self, mode: ExecutionMode) -> Reachability:
        if self.reachability is not None:
            return self.reachability
        if self.kind in (SuiteKind.CONTRACTS,):
            return Reachability.FAKE_VERIFIED
        if self.kind is SuiteKind.RECOVERY:
            return Reachability.INTEGRATION_VERIFIED
        if self.kind in (SuiteKind.SCENARIO, SuiteKind.QUALITY, SuiteKind.CONTEXT):
            return (
                Reachability.LIVE_VERIFIED
                if mode is ExecutionMode.LIVE
                else Reachability.INTEGRATION_VERIFIED
            )
        return Reachability.NOT_VERIFIED


_SUITE_KEYS = frozenset(
    {
        "schema_version",
        "suite_id",
        "kind",
        "title",
        "description",
        "version",
        "mode",
        "requires_live",
        "repeat",
        "assembly",
        "reachability",
        "budget",
        "dataset",
        "tests",
        "external",
        "tags",
        "replaces",
    }
)
_EXTERNAL_KEYS = frozenset({"adapter", "config"})
_SUITE_BUDGET_KEYS = frozenset(
    {
        "max_cases",
        "max_total_tokens",
        "max_cost_usd",
        "max_total_duration_seconds",
        "per_case_max_steps",
    }
)


def _parse_suite_budget(raw: Any, path: str) -> BudgetLimits:
    if raw is None:
        return BudgetLimits()
    mapping = _require_mapping(raw, path)
    _reject_unknown(mapping, _SUITE_BUDGET_KEYS, path)
    max_cost = _require_number(mapping.get("max_cost_usd"), f"{path}.max_cost_usd", optional=True)
    duration = _require_number(
        mapping.get("max_total_duration_seconds"),
        f"{path}.max_total_duration_seconds",
        optional=True,
    )
    return BudgetLimits(
        max_cases=_require_int(mapping.get("max_cases"), f"{path}.max_cases", optional=True),
        max_total_tokens=_require_int(
            mapping.get("max_total_tokens"), f"{path}.max_total_tokens", optional=True
        ),
        max_cost_usd=max_cost,
        max_total_duration_seconds=duration,
        per_case_max_steps=_require_int(
            mapping.get("per_case_max_steps"), f"{path}.per_case_max_steps", optional=True
        ),
    )


def load_suite_manifest(path: Path) -> SuiteManifest:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise _fail(str(path), "suite manifest root must be an object")
    _reject_unknown(raw, _SUITE_KEYS, str(path))
    schema_version = _require_str(raw.get("schema_version"), f"{path}.schema_version")
    if schema_version != SUITE_SCHEMA_VERSION:
        raise _fail(
            f"{path}.schema_version",
            f"unsupported version {schema_version!r}; expected {SUITE_SCHEMA_VERSION!r}",
        )
    kind_value = _require_str(raw.get("kind"), f"{path}.kind") or ""
    try:
        kind = SuiteKind(kind_value)
    except ValueError as error:
        raise _fail(f"{path}.kind", f"unknown suite kind {kind_value!r}") from error
    dataset: ScenarioDataset | None = None
    context_dataset: ContextDataset | None = None
    dataset_ref = raw.get("dataset")
    if dataset_ref is not None:
        reference = _require_str(dataset_ref, f"{path}.dataset") or ""
        try:
            dataset_path = resolve_dataset_path(reference)
        except DatasetError:
            # A suite kept outside ``backend/evals/harness/suites`` (for example
            # ``benchmarks/<name>/suite.json`` at the repository root) resolves its
            # dataset next to itself so the folder stays self-contained.
            candidate = (path.parent / reference).resolve()
            if not candidate.is_file():
                raise
            dataset_path = candidate
        if kind is SuiteKind.CONTEXT:
            context_dataset = load_context_dataset(dataset_path)
        else:
            dataset = load_scenario_dataset(dataset_path)
    tests = _require_str_tuple(raw.get("tests", []), f"{path}.tests", optional=True)
    external_raw = raw.get("external")
    external: ExternalSpec | None = None
    if external_raw is not None:
        external_mapping = _require_mapping(external_raw, f"{path}.external")
        _reject_unknown(external_mapping, _EXTERNAL_KEYS, f"{path}.external")
        external = ExternalSpec(
            adapter=_require_str(external_mapping.get("adapter"), f"{path}.external.adapter") or "",
            config=dict(
                _require_mapping(external_mapping.get("config", {}), f"{path}.external.config")
            ),
        )
    requires_dataset = kind in (SuiteKind.SCENARIO, SuiteKind.QUALITY, SuiteKind.CONTEXT)
    if (
        requires_dataset
        and dataset is None
        and not (kind is SuiteKind.CONTEXT and context_dataset is not None)
    ):
        raise _fail(f"{path}.dataset", f"{kind.value} suites require a dataset")
    if kind in (SuiteKind.CONTRACTS, SuiteKind.RECOVERY) and not tests:
        raise _fail(f"{path}.tests", f"{kind.value} suites require test node ids")
    if kind is SuiteKind.EXTERNAL and external is None:
        raise _fail(f"{path}.external", "external suites require an external adapter block")
    mode_value = _require_str(raw.get("mode"), f"{path}.mode", optional=True)
    mode: ExecutionMode | None = None
    if mode_value is not None:
        try:
            mode = ExecutionMode(mode_value)
        except ValueError as error:
            raise _fail(f"{path}.mode", f"unknown execution mode {mode_value!r}") from error
    reachability_value = _require_str(
        raw.get("reachability"), f"{path}.reachability", optional=True
    )
    reachability: Reachability | None = None
    if reachability_value is not None:
        try:
            reachability = Reachability(reachability_value)
        except ValueError as error:
            raise _fail(
                f"{path}.reachability", f"unknown reachability {reachability_value!r}"
            ) from error
    repeat = _require_int(raw.get("repeat", 1), f"{path}.repeat")
    if repeat is None or repeat < 1:
        raise _fail(f"{path}.repeat", "must be a positive integer")
    return SuiteManifest(
        suite_id=_require_str(raw.get("suite_id"), f"{path}.suite_id") or "",
        kind=kind,
        title=_require_str(raw.get("title"), f"{path}.title") or "",
        description=_require_str(raw.get("description"), f"{path}.description") or "",
        version=_require_str(raw.get("version"), f"{path}.version") or "",
        mode=mode,
        requires_live=bool(raw.get("requires_live", False)),
        repeat=repeat,
        assembly=_require_str(raw.get("assembly"), f"{path}.assembly", optional=True),
        reachability=reachability,
        budget=_parse_suite_budget(raw.get("budget"), f"{path}.budget"),
        tests=tests,
        external=external,
        tags=_require_str_tuple(raw.get("tags", []), f"{path}.tags", optional=True),
        dataset=dataset,
        context_dataset=context_dataset,
        replaces=_require_str(raw.get("replaces"), f"{path}.replaces", optional=True),
        sha256=canonical_digest(raw),
        path=path,
    )


def discover_suites(*, root: Path = SUITES_ROOT) -> tuple[SuiteManifest, ...]:
    manifests: list[SuiteManifest] = []
    if not root.is_dir():
        return ()
    for path in sorted(root.rglob("suite.json")):
        manifests.append(load_suite_manifest(path))
    return tuple(manifests)


def suite_by_id(suite_id: str, *, root: Path = SUITES_ROOT) -> SuiteManifest:
    for manifest in discover_suites(root=root):
        if manifest.suite_id == suite_id:
            return manifest
    raise DatasetError(f"unknown suite id: {suite_id}")


def select_suites(
    suite_ids: Sequence[str], *, root: Path = SUITES_ROOT
) -> tuple[SuiteManifest, ...]:
    if not suite_ids:
        raise DatasetError("at least one suite must be selected")
    selected = [suite_by_id(suite_id, root=root) for suite_id in suite_ids]
    if len({suite.suite_id for suite in selected}) != len(selected):
        raise DatasetError("duplicate suite selection")
    return tuple(selected)


__all__ = [
    "APPROVAL_DECISIONS",
    "BACKEND_ROOT",
    "BASELINES_ROOT",
    "CONTEXT_SCHEMA_VERSION",
    "DATASETS_ROOT",
    "DECISION_KINDS",
    "EVALS_ROOT",
    "FLOWS",
    "SUITES_ROOT",
    "SUPPORTED_CONTEXT_SCHEMA_VERSIONS",
    "ApprovalSpec",
    "ContextCaseSpec",
    "ContextDataset",
    "DecisionSpec",
    "DatasetError",
    "EffectExpectation",
    "EnvironmentSpec",
    "ExternalSpec",
    "ModelSpec",
    "ModelTurnSpec",
    "ProposalSpec",
    "ScenarioAssertions",
    "ScenarioCase",
    "ScenarioDataset",
    "SuiteManifest",
    "TokenUsageSpec",
    "TrustExpectation",
    "TurnSpec",
    "canonical_digest",
    "canonical_json",
    "discover_suites",
    "load_context_dataset",
    "load_context_dataset_by_id",
    "load_dataset_by_id",
    "load_scenario_dataset",
    "load_suite_manifest",
    "resolve_dataset_path",
    "select_suites",
    "suite_by_id",
]
