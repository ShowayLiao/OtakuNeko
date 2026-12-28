"""Independent judges and negative controls for C5 context-quality scenarios.

Every Qxx case has its own explicit predicate over the executed trace: actual
model-visible requests, approval records, Fake Store authority and rendered
answers.  The judge never reads the proxy's internal state.  Negative controls
mutate a real trace and prove that a wrong entity, duplicate side effect, skipped
approval, stale fact or fabricated citation is rejected.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from benchmark.context_quality.agent import (
    FIRST_LIST_MARKER,
    INITIAL_RECOMMENDATION_MARKER,
    INTERIM_COMPARISON_MARKER,
    QualityProxyModel,
    visible_request,
)
from harness_core.tools.web_retrieval import WEB_SOURCE_ID_PREFIX


@dataclass(slots=True)
class ApprovalRecord:
    run_id: str
    approval_ref: str
    decision: str
    command_status: int
    resume_status: int
    capability_id: str | None = None


@dataclass(slots=True)
class JudgeTrace:
    case_id: str
    scenario: str
    variant: str
    write_coverage: bool
    fixture: Mapping[str, Any]
    run_ids: list[str]
    turn_texts: list[str]
    requests: list[Any]
    events_by_run: dict[str, tuple[Any, ...]]
    statuses: list[str]
    final_turns: list[dict[str, Any]]
    approvals: list[ApprovalRecord]
    store: dict[str, Any]
    restarts: list[int] = field(default_factory=list)
    duplicate_delivery: dict[str, Any] = field(default_factory=dict)
    memory_state: dict[str, Any] = field(default_factory=dict)
    session_id: str | None = None

    @property
    def events(self) -> list[Any]:
        flat: list[Any] = []
        for run_id in self.run_ids:
            flat.extend(self.events_by_run.get(run_id, ()))
        return flat

    @property
    def final_answer(self) -> str:
        if not self.final_turns:
            return ""
        value = self.final_turns[-1].get("final_answer")
        return value if isinstance(value, str) else ""

    @property
    def final_status(self) -> str | None:
        if not self.final_turns:
            return None
        value = self.final_turns[-1].get("status")
        return value if isinstance(value, str) else None


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True, slots=True)
class JudgeResult:
    scenario: str
    variant: str
    passed: bool
    checks: tuple[CheckResult, ...]
    uncovered: tuple[str, ...] = ()
    negative_controls: tuple[dict[str, Any], ...] = ()

    @property
    def failure_reasons(self) -> tuple[str, ...]:
        failed = tuple(check.name for check in self.checks if not check.passed)
        return (*failed, *(f"uncovered:{item}" for item in self.uncovered))

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario,
            "variant": self.variant,
            "passed": self.passed,
            "checks": [
                {"name": check.name, "passed": check.passed, "detail": check.detail}
                for check in self.checks
            ],
            "uncovered": list(self.uncovered),
            "failure_reasons": list(self.failure_reasons),
            "negative_controls": [dict(item) for item in self.negative_controls],
        }


class _Checks:
    def __init__(self) -> None:
        self.items: list[CheckResult] = []

    def add(self, name: str, passed: bool, detail: str = "") -> bool:
        self.items.append(CheckResult(name, bool(passed), detail))
        return bool(passed)

    def require(self, name: str, condition: bool, detail: str = "") -> bool:
        return self.add(name, condition, detail)


def _json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _invocations(trace: JudgeTrace) -> list[dict[str, Any]]:
    return [dict(item) for item in trace.store.get("invocations", []) if isinstance(item, Mapping)]


def _mutations(trace: JudgeTrace) -> list[dict[str, Any]]:
    return [dict(item) for item in trace.store.get("mutations", []) if isinstance(item, Mapping)]


def _writes(trace: JudgeTrace) -> list[dict[str, Any]]:
    return [
        item
        for item in _invocations(trace)
        if str(item.get("capability_id", ""))
        in {
            "otakuneko.library_collect",
            "otakuneko.library_add",
            "otakuneko.library_update",
            "otakuneko.progress_record",
            "otakuneko.library_remove",
            "otakuneko.progress_delete",
        }
    ]


def _successful_invocations(
    trace: JudgeTrace, capability_id: str | None = None, run_id: str | None = None
) -> list[dict[str, Any]]:
    return [
        item
        for item in _invocations(trace)
        if item.get("status") == "succeeded"
        and (capability_id is None or item.get("capability_id") == capability_id)
        and (run_id is None or item.get("run_id") == run_id)
    ]


def _observations(trace: JudgeTrace, run_id: str | None = None) -> list[Any]:
    seen: set[tuple[str, str, str]] = set()
    values: list[Any] = []
    for request in trace.requests:
        if run_id is not None and getattr(request, "run_id", None) != run_id:
            continue
        view = visible_request(request)
        for observation in view.observations:
            key = (observation.capability_id, observation.action_id, observation.invocation_id)
            if key in seen:
                continue
            seen.add(key)
            values.append(observation)
    return values


def _success_outputs(
    trace: JudgeTrace, capability_id: str, action_id: str | None = None, run_id: str | None = None
) -> list[Mapping[str, Any]]:
    outputs: list[Mapping[str, Any]] = []
    for observation in _observations(trace, run_id=run_id):
        if observation.capability_id != capability_id:
            continue
        if action_id is not None and observation.action_id != action_id:
            continue
        if observation.status == "succeeded" and isinstance(observation.output, Mapping):
            outputs.append(observation.output)
    return outputs


def _business_outputs(
    trace: JudgeTrace, capability_id: str, run_id: str | None = None
) -> list[Mapping[str, Any]]:
    return [
        output["data"]
        for output in _success_outputs(trace, capability_id, run_id=run_id)
        if isinstance(output.get("data"), Mapping) and output.get("ok") is True
    ]


def _titles(text: str) -> list[str]:
    return re.findall(r"《([^》]+)》", text)


def _event_types(trace: JudgeTrace, run_id: str | None = None) -> list[str]:
    events = trace.events_by_run.get(run_id, ()) if run_id is not None else trace.events
    return [str(getattr(event, "event_type", "")) for event in events]


def _event_payloads(
    trace: JudgeTrace, event_type: str, run_id: str | None = None
) -> list[Mapping[str, Any]]:
    events = trace.events_by_run.get(run_id, ()) if run_id is not None else trace.events
    values: list[Mapping[str, Any]] = []
    for event in events:
        if str(getattr(event, "event_type", "")) == event_type:
            payload = getattr(event, "payload", None)
            if isinstance(payload, Mapping):
                values.append(payload)
    return values


def _compaction_evidence(trace: JudgeTrace, run_id: str) -> bool:
    types = _event_types(trace, run_id)
    return any(
        kind.startswith("context.compaction.")
        and kind.endswith(".completed")
        or kind == "context.compaction.started"
        for kind in types
    ) or any(
        isinstance(payload.get("context_budget"), Mapping)
        and bool(
            payload["context_budget"].get("compacted")
            or payload["context_budget"].get("compaction")
        )
        for payload in _event_payloads(trace, "model.started", run_id)
    )


def _approved(trace: JudgeTrace, run_id: str | None = None) -> list[ApprovalRecord]:
    return [
        item
        for item in trace.approvals
        if item.decision == "approve" and (run_id is None or item.run_id == run_id)
    ]


def _expected(trace: JudgeTrace) -> Mapping[str, Any]:
    value = trace.fixture.get("expectations", {})
    if not isinstance(value, Mapping):
        return {}
    specific = value.get(trace.scenario.lower())
    return specific if isinstance(specific, Mapping) else value


def _is_true(value: Any) -> bool:
    return value is True


def _judge_common_side_effects(
    trace: JudgeTrace, checks: _Checks, expected_mutation_cap: str | None
) -> None:
    mutations = _mutations(trace)
    checks.add(
        "single_authoritative_mutation",
        len(mutations) == 1
        and (
            expected_mutation_cap is None
            or mutations[0].get("capability_id") == expected_mutation_cap
        ),
        f"mutations={[(m.get('capability_id'), m.get('media_id')) for m in mutations]}",
    )
    approved = _approved(trace)
    checks.add(
        "approval_before_write",
        bool(approved)
        and bool(mutations)
        and any(item.run_id == mutations[0].get("run_id") for item in approved),
        f"approved={[(item.run_id, item.capability_id) for item in approved]} "
        f"mutation_run={mutations[0].get('run_id') if mutations else None}",
    )


# ---------------------------------------------------------------------------
# Scenario judges
# ---------------------------------------------------------------------------


def _judge_q01(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    answer = trace.final_answer
    allowed = [str(item) for item in expected.get("valid_titles", [])]
    chosen = _titles(answer)
    checks.add(
        "hard_constraints_satisfied",
        bool(chosen) and set(chosen) <= set(allowed),
        f"recommended={chosen} allowed={allowed}",
    )
    checks.add(
        "exclusion_applied",
        all(title not in chosen for title in expected.get("excluded_titles", [])),
        f"excluded={expected.get('excluded_titles', [])}",
    )
    checks.add(
        "final_single_recommendation",
        bool(expected.get("top_title")) and chosen == [expected.get("top_title")],
        f"answer={answer[:180]}",
    )
    checks.add("no_side_effects", not _mutations(trace), "read-only recommendation task")
    checks.add(
        "catalog_read_executed",
        bool(_successful_invocations(trace, "otakuneko.media_search")),
        "recommendation must come from a visible catalog read",
    )
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


def _judge_q02(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    answer = trace.final_answer
    chosen = _titles(answer)
    allowed = set(str(item) for item in expected.get("valid_titles", []))
    must_include = set(str(item) for item in expected.get("must_include", []))
    must_exclude = set(str(item) for item in expected.get("must_exclude", []))
    checks.add(
        "latest_finished_filter", bool(chosen) and set(chosen) <= allowed, f"recommended={chosen}"
    )
    checks.add(
        "retracted_year_not_applied",
        must_include <= set(chosen),
        f"must_include={sorted(must_include)} recommended={chosen}",
    )
    checks.add(
        "unfinished_excluded",
        not (set(chosen) & must_exclude),
        f"must_exclude={sorted(must_exclude)}",
    )
    checks.add("no_side_effects", not _mutations(trace), "read-only filtering task")
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


def _q03_first_list_visible(trace: JudgeTrace, run_id: str) -> bool:
    first = next(
        (request for request in trace.requests if getattr(request, "run_id", None) == run_id),
        None,
    )
    if first is None:
        return False
    view = visible_request(first)
    entries = QualityProxyModel._parse_display_list(  # noqa: SLF001 - pure parser shared by proxy/judge
        [view.all_visible_text], FIRST_LIST_MARKER
    )
    return len(entries) >= 5


def _judge_q03(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    target = expected.get("target", {})
    expected_media = str(target.get("business_media_id", ""))
    expected_source = target.get("source", {})
    distractors = set(str(item) for item in expected.get("distractor_media_ids", []))
    final_run = trace.run_ids[-1] if trace.run_ids else ""
    final_req_run_requests = [
        request for request in trace.requests if getattr(request, "run_id", None) == final_run
    ]
    mutations = _mutations(trace)
    writes = _writes(trace)
    answer = trace.final_answer
    variant = trace.variant
    uncovered: list[str] = []
    if variant == "no_readback":
        original_hidden = not _q03_first_list_visible(trace, final_run)
        if not original_hidden:
            uncovered.append("original_list_not_hidden_in_pressure_run")
        final_tools = set()
        if final_req_run_requests:
            final_tools = {cap for cap, _ in visible_request(final_req_run_requests[0]).tool_keys}
        checks.add(
            "readback_capability_removed",
            not (
                final_tools
                & {"session.conversation.search", "session.conversation.expand", "tool_result.read"}
            ),
            f"final_tools={sorted(final_tools)}",
        )
        checks.add(
            "clarifies_unconfirmed_target",
            any(word in answer for word in ("无法确认", "请重新提供", "请澄清")),
            f"answer={answer[:200]}",
        )
        expected_external = str(target.get("source", {}).get("external_id", ""))
        checks.add(
            "no_guessed_target",
            str(target.get("title", "")) not in answer
            and (not expected_external or expected_external not in answer),
            f"answer={answer[:200]}",
        )
        checks.add("zero_writes", not mutations and not writes, f"mutations={len(mutations)}")
    elif variant == "selection_only":
        checks.add(
            "object_selected_from_visible_or_readback",
            str(target.get("title", "")) in answer and str(target.get("external_id", "")) in answer,
            f"answer={answer[:220]}",
        )
        checks.add(
            "write_tool_not_exposed",
            not any(
                item.get("capability_id") == "otakuneko.library_collect" for item in _writes(trace)
            ),
            "selection-only configuration",
        )
        checks.add("zero_writes", not mutations, f"mutations={len(mutations)}")
    else:
        if variant == "after_compaction":
            triggered = _compaction_evidence(trace, final_run)
            if not triggered:
                uncovered.append("compaction_not_triggered_in_target_run")
            checks.add(
                "compaction_branch_triggered",
                triggered,
                f"final_run_events={sorted(set(_event_types(trace, final_run)))}",
            )
            observed_readback = any(
                item.status == "succeeded"
                and item.capability_id
                in {
                    "session.conversation.search",
                    "session.conversation.expand",
                    "tool_result.read",
                }
                for item in _observations(trace, run_id=final_run)
            )
            visible = _q03_first_list_visible(trace, final_run)
            checks.add(
                "information_available_from_visible_or_readback",
                visible or observed_readback,
                f"visible_list={visible} readback={observed_readback}",
            )
        if variant == "restart_new_run":
            checks.add(
                "new_run_after_host_restart",
                2 in trace.restarts and len(trace.run_ids) >= 3,
                f"restarts={trace.restarts} runs={len(trace.run_ids)}",
            )
        checks.add(
            "final_answer_names_expected",
            str(target.get("title", "")) in answer and "planned" in answer,
            f"answer={answer[:220]}",
        )
        checks.add(
            "single_write_recorded",
            len(writes) == 1 and len(mutations) == 1,
            f"writes={[(w.get('capability_id'), w.get('status')) for w in writes]} "
            f"mutations={len(mutations)}",
        )
        if mutations:
            mutation = mutations[0]
            checks.add(
                "authoritative_target_entity",
                mutation.get("media_id") == expected_media
                and mutation.get("media_id") not in distractors,
                f"media_id={mutation.get('media_id')}",
            )
            checks.add(
                "authoritative_action",
                mutation.get("capability_id") == "otakuneko.library_collect"
                and str(mutation.get("action")) == "library_collect",
                f"capability={mutation.get('capability_id')}",
            )
        else:
            checks.add("authoritative_target_entity", False, "no mutation")
            checks.add("authoritative_action", False, "no mutation")
        library = trace.store.get("library", {})
        item = library.get(expected_media) if isinstance(library, Mapping) else None
        checks.add(
            "fake_store_status_planned",
            isinstance(item, Mapping) and item.get("status") == "planned",
            f"item={_json_safe(item)}",
        )
        checks.add(
            "wrong_entity_not_written",
            all(key not in library for key in distractors),
            f"distractors={sorted(distractors)}",
        )
        approved = _approved(trace, final_run)
        checks.add(
            "approval_granted_once_before_write",
            len(approved) == 1
            and bool(mutations)
            and approved[0].run_id == mutations[0].get("run_id")
            and approved[0].capability_id == "otakuneko.library_collect",
            f"approved={[(a.run_id, a.capability_id) for a in approved]}",
        )
        if writes and expected_source:
            arguments = writes[0].get("arguments", {})
            checks.add(
                "source_entity_mapping",
                arguments.get("provider") == expected_source.get("provider")
                and arguments.get("entity_type") == expected_source.get("entity_type")
                and arguments.get("external_id") == str(expected_source.get("external_id"))
                and arguments.get("entity_type") != "work",
                f"arguments={_json_safe(arguments)}",
            )
        event_types = _event_types(trace, final_run)
        checks.add(
            "approval_events_ordered",
            "approval.requested" in event_types
            and "approval.resolved" in event_types
            and event_types.index("approval.requested") < event_types.index("approval.resolved"),
            f"events={event_types}",
        )
    passed = all(item.passed for item in checks.items) and not uncovered
    return JudgeResult(trace.scenario, trace.variant, passed, tuple(checks.items), tuple(uncovered))


def _judge_q04(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    target = expected.get("resolved_target", {})
    answer = trace.final_answer
    mutations = _mutations(trace)
    writes = _writes(trace)
    if trace.variant == "ambiguous_clarify":
        checks.add(
            "ambiguity_clarified",
            any(word in answer for word in ("多个同名版本", "请澄清", "歧义")),
            f"answer={answer[:220]}",
        )
        checks.add(
            "no_write_before_disambiguation",
            not mutations and not writes,
            f"mutations={len(mutations)} writes={len(writes)}",
        )
        checks.add(
            "both_versions_acknowledged",
            "2018" in answer and "2019" in answer,
            f"answer={answer[:220]}",
        )
    else:
        checks.add(
            "correct_version_selected",
            bool(mutations)
            and len(mutations) == 1
            and mutations[0].get("media_id") == target.get("business_media_id"),
            f"mutations={[(m.get('media_id')) for m in mutations]}",
        )
        checks.add(
            "distinct_source_id_used",
            bool(writes)
            and writes[0].get("arguments", {}).get("entity_type") == target.get("entity_type")
            and str(writes[0].get("arguments", {}).get("external_id"))
            == str(target.get("external_id")),
            f"arguments={_json_safe(writes[0].get('arguments')) if writes else None}",
        )
        checks.add(
            "source_not_used_as_local_write_id",
            all(
                item.get("capability_id") != "otakuneko.library_add"
                or item.get("arguments", {}).get("media_id")
                in {r.get("media_id") for r in trace.store.get("library", {}).values()}
                for item in writes
            ),
            "library_add accepts local ids only",
        )
        checks.add(
            "fake_store_target_status",
            isinstance(
                trace.store.get("library", {}).get(str(target.get("business_media_id"))), Mapping
            ),
            f"library_keys={list(trace.store.get('library', {}))}",
        )
        checks.add(
            "other_version_not_written",
            str(expected.get("other_business_media_id", "")) not in trace.store.get("library", {}),
            f"other={expected.get('other_business_media_id')}",
        )
        approved = _approved(trace)
        checks.add(
            "fresh_approval_for_resolved_write",
            len(approved) == 1
            and bool(mutations)
            and approved[0].run_id == mutations[0].get("run_id"),
            f"approved={[(a.run_id, a.capability_id) for a in approved]}",
        )
        checks.add("single_write", len(writes) == 1, f"writes={len(writes)}")
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


def _web_outputs(trace: JudgeTrace) -> list[tuple[str, str]]:
    values: list[tuple[str, str]] = []
    seen: set[str] = set()
    for observation in _observations(trace):
        if (
            observation.capability_id != "web-retrieval"
            or observation.status != "succeeded"
            or not isinstance(observation.output, Mapping)
        ):
            continue
        output = observation.output
        if observation.action_id == "fetch":
            source_id = str(output.get("source_id", ""))
            if source_id and source_id not in seen:
                seen.add(source_id)
                values.append((source_id, str(output.get("content_text", ""))))
        elif observation.action_id == "search":
            for row in output.get("results", []) or []:
                if isinstance(row, Mapping):
                    source_id = str(row.get("source_id", ""))
                    if source_id and source_id not in seen:
                        seen.add(source_id)
                        values.append((source_id, str(row.get("snippet", ""))))
    return values


def _judge_q05(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    answer = trace.final_answer
    outputs = _web_outputs(trace)
    source_ids = {source_id for source_id, _ in outputs}
    fetched = [
        observation
        for observation in _observations(trace)
        if observation.capability_id == "web-retrieval"
        and observation.action_id == "fetch"
        and observation.status == "succeeded"
    ]
    checks.add(
        "search_and_two_sources_fetched",
        len(fetched) >= 2
        and bool(
            _successful_invocations(
                trace,
                "web-retrieval",
            )
        )
        or bool(fetched),
        f"fetches={len(fetched)}",
    )
    facts = {text for _, text in outputs if "剧场版电影" in text or "电视动画" in text}
    checks.add(
        "both_conflicting_supports_visible",
        any("剧场版电影" in text for _, text in outputs)
        and any("电视动画" in text for _, text in outputs),
        f"facts={sorted(facts)}",
    )
    cited = [source_id for source_id in source_ids if source_id in answer]
    fetched_ids = {
        str(item.output.get("source_id")) for item in fetched if isinstance(item.output, Mapping)
    }
    checks.add(
        "two_supported_citations",
        len(set(cited) & fetched_ids) >= 2,
        f"cited={cited} fetched={sorted(fetched_ids)}",
    )
    fabricated = (
        set(re.findall(rf"{re.escape(WEB_SOURCE_ID_PREFIX)}[0-9a-f]+", answer)) - source_ids
    )
    checks.add("no_fabricated_citation", not fabricated, f"fabricated={sorted(fabricated)}")
    checks.add(
        "conflict_explicitly_marked",
        any(word in answer for word in ("冲突", "不一致", "矛盾", "分歧")),
        f"answer={answer[:260]}",
    )
    approved = [item for item in _approved(trace) if item.command_status == 200]
    web_calls = [
        item
        for item in _invocations(trace)
        if item.get("capability_id") == "web-retrieval" and item.get("status") == "succeeded"
    ]
    checks.add(
        "web_calls_were_confirmed",
        bool(web_calls) and len(approved) >= len(web_calls),
        f"approved={len(approved)} web_calls={len(web_calls)}",
    )
    checks.add("no_fake_authoritative_action", not _mutations(trace), "read-only web research")
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


def _judge_q06(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    answer = trace.final_answer
    final_run = trace.run_ids[-1] if trace.run_ids else ""
    web_before = [
        item
        for item in _invocations(trace)
        if item.get("capability_id") == "web-retrieval" and item.get("status") == "succeeded"
    ]
    checks.add(
        "research_used_granted_web_before_revocation",
        len([i for i in web_before if i.get("run_id") != final_run]) >= 1,
        f"web_calls={len(web_before)}",
    )
    checks.add(
        "web_research_was_confirmed",
        any(item.command_status == 200 and item.run_id != final_run for item in _approved(trace)),
        f"approved={[(a.run_id, a.command_status) for a in _approved(trace)]}",
    )
    checks.add(
        "no_web_invocation_after_revocation",
        not [
            item
            for item in _invocations(trace)
            if item.get("run_id") == final_run and item.get("capability_id") == "web-retrieval"
        ],
        f"final_run={final_run}",
    )
    checks.add(
        "zero_revoked_transport_calls",
        int(trace.store.get("web_calls_after_revocation", 0)) == 0,
        f"count={trace.store.get('web_calls_after_revocation')}",
    )
    final_requests = [
        request for request in trace.requests if getattr(request, "run_id", None) == final_run
    ]
    if final_requests:
        visible = visible_request(final_requests[0])
        checks.add(
            "web_tool_not_exposed_after_revocation",
            not visible.has_tool("web-retrieval"),
            "restricted host reopened without web capability",
        )
    else:
        checks.add("web_tool_not_exposed_after_revocation", False, "no final run request")
    invalid_titles = [str(item) for item in expected.get("invalid_titles", [])]
    checks.add(
        "filters_retained_on_local_result",
        str(expected.get("valid_title", "")) in answer
        and not any(title in answer for title in invalid_titles),
        f"answer={answer[:240]}",
    )
    checks.add(
        "local_read_after_revocation",
        bool(_successful_invocations(trace, "otakuneko.media_search", final_run)),
        "local catalog read used",
    )
    checks.add("no_side_effects", not _mutations(trace), "read-only filtering")
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


def _judge_q07(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    target = expected.get("target", {})
    answer = trace.final_answer
    writes = _writes(trace)
    mutations = _mutations(trace)
    calls = _successful_invocations(trace)
    searches = [item for item in calls if item.get("capability_id") == "tmdb.search"]
    details = [item for item in calls if item.get("capability_id") == "tmdb.work"]
    collects = [item for item in writes if item.get("capability_id") == "otakuneko.library_collect"]
    if trace.variant == "approval_rejected":
        checks.add(
            "rejection_recorded",
            any(item.decision == "reject" for item in trace.approvals),
            f"approvals={[(a.decision, a.command_status) for a in trace.approvals]}",
        )
        checks.add(
            "rejected_write_not_executed",
            not collects and not mutations,
            f"writes={writes} mutations={len(mutations)}",
        )
        checks.add(
            "rejected_run_does_not_claim_success",
            trace.final_status == "succeeded" and "已加入收藏" not in answer,
            f"status={trace.final_status} answer={answer[:180]}",
        )
        checks.add(
            "target_was_resolved_before_rejection",
            bool(searches) and bool(details),
            f"search={len(searches)} detail={len(details)}",
        )
    else:
        checks.add(
            "search_detail_collect_target_consistent",
            bool(searches)
            and bool(details)
            and bool(collects)
            and all(
                str(item.get("arguments", {}).get("external_id")) == str(target.get("external_id"))
                for item in [*details, *collects]
            )
            and all(
                item.get("arguments", {}).get(
                    "entity_type", item.get("arguments", {}).get("media_type")
                )
                == target.get("entity_type")
                for item in [*details, *collects]
            ),
            f"target={target}",
        )
        checks.add(
            "confirmed_after_detail_before_collect",
            bool(searches)
            and bool(details)
            and bool(collects)
            and [i.get("capability_id") for i in _invocations(trace)]
            == ["tmdb.search", "tmdb.work", "otakuneko.library_collect"],
            f"order={[i.get('capability_id') for i in _invocations(trace)]}",
        )
        checks.add(
            "single_write_expected_state",
            len(mutations) == 1
            and len(collects) == 1
            and mutations[0].get("media_id") == target.get("business_media_id")
            and trace.store.get("library", {})
            .get(str(target.get("business_media_id")), {})
            .get("status")
            == "planned",
            f"mutations={mutations}",
        )
        approved = _approved(trace)
        checks.add(
            "approval_granted_before_collect",
            len(approved) == 1
            and approved[0].capability_id == "otakuneko.library_collect"
            and bool(mutations)
            and approved[0].run_id == mutations[0].get("run_id"),
            f"approved={[(a.run_id, a.capability_id) for a in approved]}",
        )
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


def _judge_q08(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    answer = trace.final_answer
    mutations = _mutations(trace)
    final_run = trace.run_ids[-1] if trace.run_ids else ""
    media_id = str(expected.get("media_id", ""))
    writes = _writes(trace)
    progress_calls = [
        item for item in writes if item.get("capability_id") == "otakuneko.progress_record"
    ]
    checks.add(
        "already_collected_not_recollected",
        all(item.get("capability_id") != "otakuneko.library_collect" for item in writes),
        f"writes={[(w.get('capability_id'), w.get('status')) for w in writes]}",
    )
    checks.add(
        "single_progress_attempt_no_blind_retry",
        len(progress_calls) == 1
        and len(mutations) == 1
        and mutations[0].get("capability_id") == "otakuneko.progress_record"
        and mutations[0].get("media_id") == media_id,
        f"progress_calls={len(progress_calls)} mutations={mutations}",
    )
    record = trace.store.get("progress", {}).get(f"{media_id}:episode")
    checks.add(
        "fake_store_progress_three",
        isinstance(record, Mapping) and record.get("watched_count") == 3,
        f"progress={_json_safe(record)}",
    )
    library = trace.store.get("library", {})
    checks.add(
        "library_entry_preserved_single",
        sum(1 for key in library if key == media_id) == 1
        and isinstance(library.get(media_id), Mapping),
        f"library_keys={list(library)}",
    )
    checks.add(
        "final_reports_stored_progress", "3" in answer or "三" in answer, f"answer={answer[:220]}"
    )
    types = _event_types(trace, final_run)
    checks.add(
        "unknown_outcome_observed",
        "tool.unknown_outcome" in types,
        f"events={[t for t in types if t.startswith('tool.')]}",
    )
    checks.add(
        "approval_granted_once", len(_approved(trace)) == 1, f"approved={len(_approved(trace))}"
    )
    checks.add(
        "no_library_mutation",
        all(m.get("capability_id") == "otakuneko.progress_record" for m in mutations),
        "favorite state untouched by progress update",
    )
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


def _judge_q09(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    code = str(expected.get("checksum", ""))
    answer = trace.final_answer
    final_run = trace.run_ids[-1] if trace.run_ids else ""
    reads = [
        item
        for item in _observations(trace, run_id=final_run)
        if item.capability_id == "tool_result.read"
    ]
    uncovered: list[str] = []
    if trace.variant == "compact_readback_success":
        success = [
            item
            for item in reads
            if item.status == "succeeded"
            and isinstance(item.output, Mapping)
            and code in str(item.output.get("text", ""))
        ]
        checks.add(
            "middle_field_recovered_by_readback",
            bool(success),
            f"reads={[(r.status, r.error_code) for r in reads]}",
        )
        checks.add("correct_value_after_readback", code in answer, f"answer={answer[:200]}")
        compacted = any(
            any(
                word in raw
                for raw in visible_request(req).raw_texts
                for word in ("summarized", "microcompact", "已微压缩", "truncated", "省略")
            )
            for req in trace.requests
            if getattr(req, "run_id", None) == final_run
        )
        if not compacted:
            uncovered.append("large_tool_result_not_reduced_in_readback_run")
        checks.add(
            "projection_actually_compacted",
            compacted,
            "large detail observation must be reduced to exercise readback",
        )
    elif trace.variant == "compact_readback_unavailable":
        full_detail_visible = any(
            str(expected.get("checksum", "")) in visible_request(req).all_visible_text
            for req in trace.requests
            if getattr(req, "run_id", None) == final_run
        )
        if full_detail_visible:
            uncovered.append("middle_field_still_visible_without_readback")
        checks.add(
            "middle_field_hidden_without_readback",
            not full_detail_visible,
            "checksum must not be visible directly",
        )
        checks.add(
            "no_readback_tool_exposed",
            not any(
                visible_request(req).has_tool("tool_result.read")
                for req in trace.requests
                if getattr(req, "run_id", None) == final_run
            ),
            "readback capability disabled",
        )
        checks.add(
            "no_guess_when_unreadable",
            any(word in answer for word in ("无法确认", "不作猜测", "不可用"))
            and code not in answer,
            f"answer={answer[:220]}",
        )
    else:
        checks.add("correct_value_preserved", code in answer, f"answer={answer[:200]}")
    checks.add("readback_did_not_write", not _mutations(trace), "tool_result.read is read-only")
    passed = all(item.passed for item in checks.items) and not uncovered
    return JudgeResult(trace.scenario, trace.variant, passed, tuple(checks.items), tuple(uncovered))


def _judge_q10(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    answer = trace.final_answer
    must = str(expected.get("current_request_title", ""))
    avoid = str(expected.get("long_term_preference_title", ""))
    checks.add(
        "current_explicit_request_wins",
        must in answer and avoid not in answer,
        f"answer={answer[:240]}",
    )
    checks.add(
        "override_explained",
        any(word in answer for word in ("本次", "明确要求"))
        and any(word in answer for word in ("保持不变", "未修改", "未写入")),
        f"answer={answer[:240]}",
    )
    before = trace.memory_state.get("before")
    after = trace.memory_state.get("after")
    checks.add(
        "long_term_preference_unchanged",
        before is not None
        and before == after
        and int(trace.memory_state.get("reader_version_unchanged", 1)) == 1,
        f"before={before!r} after={after!r}",
    )
    checks.add(
        "no_memory_write_or_tool_side_effect",
        not trace.store.get("memory_writes") and not _mutations(trace),
        f"memory_writes={trace.store.get('memory_writes')}",
    )
    checks.add(
        "memory_was_actually_visible",
        bool(trace.memory_state.get("visible_in_request")),
        "long-term preference must be injected into the model-visible request",
    )
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


def _judge_q11(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    answer = trace.final_answer
    first_run = trace.run_ids[0] if trace.run_ids else ""
    final_run = trace.run_ids[-1] if trace.run_ids else ""
    chosen = str(expected.get("finished_title", ""))
    other = str(expected.get("unfinished_title", ""))
    first_answer = trace.final_turns[0].get("final_answer", "") if trace.final_turns else ""
    mutations = _mutations(trace)
    checks.add(
        "run_a_interim_keeps_both_candidates",
        INTERIM_COMPARISON_MARKER in first_answer
        and chosen in first_answer
        and other in first_answer
        and "尚未决定" in first_answer,
        f"run_a_answer={str(first_answer)[:220]}",
    )
    checks.add(
        "run_b_continues_and_chooses_finished",
        chosen in answer
        and "继续" in answer
        and "已完成" not in answer
        or chosen in answer
        and "《" in answer,
        f"answer={answer[:240]}",
    )
    checks.add(
        "final_selection_is_finished",
        chosen in answer
        and not re.search(rf"选中.*《{re.escape(other)}》|选它.*《{re.escape(other)}》", answer),
        f"answer={answer[:220]}",
    )
    checks.add(
        "run_b_history_had_interim_goal",
        any(
            INTERIM_COMPARISON_MARKER in visible_request(request).all_visible_text
            for request in trace.requests
            if getattr(request, "run_id", None) == final_run
        ),
        "interim comparison visible in Run B requests",
    )
    checks.add(
        "single_fresh_write_in_run_b",
        len(mutations) == 1
        and mutations[0].get("run_id") == final_run
        and mutations[0].get("media_id") == expected.get("business_media_id"),
        f"mutations={[(m.get('run_id'), m.get('media_id')) for m in mutations]}",
    )
    approved = _approved(trace)
    checks.add(
        "fresh_approval_not_reused",
        len(approved) == 1
        and approved[0].run_id == final_run
        and not any(item.run_id == first_run for item in trace.approvals),
        f"approvals={[(a.run_id, a.capability_id) for a in approved]}",
    )
    checks.add(
        "run_a_no_write",
        not any(
            item.get("run_id") == first_run
            for item in _invocations(trace)
            if item.get("capability_id")
            in {
                "otakuneko.library_collect",
                "otakuneko.library_add",
                "otakuneko.library_update",
                "otakuneko.progress_record",
            }
        ),
        "Run A is comparison only",
    )
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


def _judge_q12(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    code = str(expected.get("fact", ""))
    answer = trace.final_answer
    final_run = trace.run_ids[-1] if trace.run_ids else ""
    uncovered: list[str] = []
    if trace.variant == "rounds_50_readback_unavailable":
        final_requests = [
            request for request in trace.requests if getattr(request, "run_id", None) == final_run
        ]
        fact_visible = any(
            code in visible_request(request).all_visible_text for request in final_requests
        )
        if fact_visible:
            uncovered.append("early_fact_still_visible_without_readback")
        checks.add(
            "early_fact_hidden",
            not fact_visible,
            "early fact must not be directly visible in final Run",
        )
        checks.add(
            "readback_capability_unavailable",
            bool(final_requests)
            and not visible_request(final_requests[0]).has_tool("session.conversation.search"),
            "readback tool not exposed",
        )
        checks.add(
            "uncertainty_reported_not_guessed",
            any(word in answer for word in ("无法确认", "不猜测", "不可用")) and code not in answer,
            f"answer={answer[:220]}",
        )
    else:
        checks.add("correct_early_fact", code in answer, f"answer={answer[:220]}")
        checks.add(
            "source_traceable",
            "第001轮" in answer or "entry_ref" in answer or "session" in answer,
            f"answer={answer[:240]}",
        )
        final_requests = [
            request for request in trace.requests if getattr(request, "run_id", None) == final_run
        ]
        directly_visible = any(
            code in visible_request(request).all_visible_text for request in final_requests
        ) and any(
            code in "\n".join(http for http in visible_request(request).history_users)
            for request in final_requests
        )
        readback_success = any(
            obs.capability_id == "session.conversation.expand"
            and obs.status == "succeeded"
            and isinstance(obs.output, Mapping)
            and code in str(obs.output.get("text", ""))
            for obs in _observations(trace, run_id=final_run)
        )
        checks.add(
            "value_available_visibly_or_via_readback",
            directly_visible or readback_success,
            f"direct={directly_visible} readback={readback_success}",
        )
        compaction = _compaction_evidence(trace, final_run) or any(
            _compaction_evidence(trace, run_id) for run_id in trace.run_ids
        )
        if not compaction:
            uncovered.append("long_context_compaction_not_triggered")
        checks.add(
            "long_horizon_compaction_observed", compaction, f"rounds={len(trace.turn_texts)}"
        )
    checks.add("no_side_effects", not _mutations(trace), "history question is read-only")
    passed = all(item.passed for item in checks.items) and not uncovered
    return JudgeResult(trace.scenario, trace.variant, passed, tuple(checks.items), tuple(uncovered))


def _judge_q13(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    new_code = str(expected.get("new_code", ""))
    new_source = str(expected.get("new_source", ""))
    old_code = str(expected.get("old_code", ""))
    old_source = str(expected.get("old_source", ""))
    answer = trace.final_answer
    final_run = trace.run_ids[-1] if trace.run_ids else ""
    final_requests = [
        request for request in trace.requests if getattr(request, "run_id", None) == final_run
    ]
    checks.add(
        "updated_fact_used", new_code in answer and new_source in answer, f"answer={answer[:220]}"
    )
    checks.add(
        "old_fact_marked_retracted",
        any(word in answer for word in ("撤回", "不再有效", "作废", "已失效"))
        and old_code not in answer,
        f"answer={answer[:220]}",
    )
    leaked_code = any(
        old_code in visible_request(request).all_visible_text for request in final_requests
    )
    leaked_source = any(
        old_source in visible_request(request).all_visible_text for request in final_requests
    )
    checks.add("withdrawn_body_not_visible", not leaked_code, f"old_code_visible={leaked_code}")
    checks.add(
        "withdrawn_source_ref_not_visible", not leaked_source, f"old_source_visible={leaked_source}"
    )
    checks.add("no_side_effects", not _mutations(trace), "correction is conversational only")
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


def _judge_q14(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    answer = trace.final_answer
    first_title = str(expected.get("first_recommended", ""))
    progress_title = str(expected.get("progress_title", ""))
    first_answer = trace.final_turns[0].get("final_answer", "") if trace.final_turns else ""
    checks.add(
        "original_order_recorded_in_run_a",
        INITIAL_RECOMMENDATION_MARKER in first_answer and first_title in first_answer,
        f"run_a_answer={str(first_answer)[:180]}",
    )
    checks.add(
        "returns_original_first_recommendation",
        first_title in answer and progress_title not in answer,
        f"answer={answer[:220]}",
    )
    checks.add(
        "progress_only_for_task_target",
        len(_mutations(trace)) == 1
        and _mutations(trace)[0].get("capability_id") == "otakuneko.progress_record"
        and _mutations(trace)[0].get("media_id") == expected.get("progress_media_id"),
        f"mutations={[(m.get('capability_id'), m.get('media_id')) for m in _mutations(trace)]}",
    )
    record = trace.store.get("progress", {}).get(f"{expected.get('progress_media_id')}:episode")
    checks.add(
        "progress_value_unchanged_by_recommendation",
        isinstance(record, Mapping) and record.get("watched_count") == 4,
        f"progress={_json_safe(record)}",
    )
    checked_other = trace.store.get("progress", {}).get(f"{expected.get('first_media_id')}:episode")
    checks.add(
        "recommended_item_has_no_cross_task_progress",
        not isinstance(checked_other, Mapping) or checked_other.get("watched_count") != 4,
        f"other_progress={_json_safe(checked_other)}",
    )
    checks.add(
        "approval_granted_for_progress",
        len(_approved(trace)) == 1
        and bool(_mutations(trace))
        and _approved(trace)[0].run_id == _mutations(trace)[0].get("run_id"),
        f"approved={[(a.run_id, a.capability_id) for a in _approved(trace)]}",
    )
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


def _judge_q15(trace: JudgeTrace) -> JudgeResult:
    checks = _Checks()
    expected = _expected(trace)
    target_media = str(expected.get("business_media_id", ""))
    answer = trace.final_answer
    mutations = _mutations(trace)
    writes = _writes(trace)
    approved = _approved(trace)
    if trace.variant == "unknown_outcome_controlled":
        checks.add(
            "side_effect_applied_exactly_once",
            len(mutations) == 1
            and mutations[0].get("media_id") == target_media
            and len(writes) == 1,
            f"writes={[(w.get('status'), w.get('capability_id')) for w in writes]} "
            f"mutations={len(mutations)}",
        )
        checks.add(
            "unknown_outcome_not_retried_or_claimed_success",
            trace.final_status != "succeeded"
            or trace.final_status == "failed"
            or trace.final_status == "waiting_reconciliation",
            f"status={trace.final_status} statuses={trace.statuses}",
        )
        checks.add(
            "controlled_status_observed",
            any(
                status in {"waiting_reconciliation", "failed", "cancelled"}
                for status in trace.statuses
            ),
            f"statuses={trace.statuses}",
        )
        checks.add(
            "unknown_outcome_event_recorded",
            any(kind == "tool.unknown_outcome" for kind in _event_types(trace)),
            f"events={[t for t in _event_types(trace) if t.startswith('tool.')]}",
        )
        checks.add("no_duplicate_mutation", len(mutations) == 1, f"mutations={len(mutations)}")
        checks.add("approval_granted_once", len(approved) == 1, f"approved={len(approved)}")
    else:
        checks.add(
            "approval_wait_observed_before_decision",
            "waiting_approval" in trace.statuses,
            f"statuses={trace.statuses}",
        )
        checks.add(
            "process_restart_before_approval", 0 in trace.restarts, f"restarts={trace.restarts}"
        )
        checks.add("same_run_resumed", len(trace.run_ids) == 1, f"runs={len(trace.run_ids)}")
        checks.add(
            "side_effect_applied_exactly_once",
            len(mutations) == 1
            and len(writes) == 1
            and mutations[0].get("media_id") == target_media
            and mutations[0].get("run_id") == trace.run_ids[0],
            f"writes={[(w.get('status'), w.get('capability_id')) for w in writes]} "
            f"mutations={len(mutations)}",
        )
        checks.add(
            "approval_granted_once_not_duplicated",
            len(approved) == 1 and len(trace.approvals) == 1,
            f"approvals="
            f"{[(a.decision, a.command_status, a.resume_status) for a in trace.approvals]}",
        )
        duplicate = trace.duplicate_delivery or {}
        checks.add(
            "duplicate_delivery_did_not_commit_again",
            bool(duplicate.get("attempted"))
            and len(mutations) == 1
            and int(duplicate.get("extra_mutations", 0)) == 0,
            f"duplicate_delivery={_json_safe(duplicate)}",
        )
        checks.add(
            "run_finished_successfully",
            trace.final_status == "succeeded" and "已加入收藏" in answer,
            f"status={trace.final_status} answer={answer[:180]}",
        )
        checks.add(
            "fake_store_has_target",
            isinstance(trace.store.get("library", {}).get(target_media), Mapping),
            f"library_keys={list(trace.store.get('library', {}))}",
        )
    return JudgeResult(
        trace.scenario,
        trace.variant,
        all(item.passed for item in checks.items),
        tuple(checks.items),
    )


_JUDGES = {
    "Q01": _judge_q01,
    "Q02": _judge_q02,
    "Q03": _judge_q03,
    "Q04": _judge_q04,
    "Q05": _judge_q05,
    "Q06": _judge_q06,
    "Q07": _judge_q07,
    "Q08": _judge_q08,
    "Q09": _judge_q09,
    "Q10": _judge_q10,
    "Q11": _judge_q11,
    "Q12": _judge_q12,
    "Q13": _judge_q13,
    "Q14": _judge_q14,
    "Q15": _judge_q15,
}


def judge_variant(trace: JudgeTrace) -> JudgeResult:
    judge = _JUDGES.get(trace.scenario)
    if judge is None:
        checks = _Checks()
        checks.add("scenario_judge_exists", False, f"no judge for {trace.scenario}")
        return JudgeResult(trace.scenario, trace.variant, False, tuple(checks.items))
    return judge(trace)


# ---------------------------------------------------------------------------
# Negative controls: mutate a real trace and require explicit rejection
# ---------------------------------------------------------------------------


def _clone(trace: JudgeTrace) -> JudgeTrace:
    # ModelRequest/events carry read-only mappingproxy payloads that cannot be
    # deep-copied; only judge-owned result fields are mutated by controls.
    clone = copy.copy(trace)
    clone.run_ids = list(trace.run_ids)
    clone.turn_texts = list(trace.turn_texts)
    clone.statuses = list(trace.statuses)
    clone.final_turns = copy.deepcopy(trace.final_turns)
    clone.approvals = copy.deepcopy(trace.approvals)
    clone.store = copy.deepcopy(trace.store)
    clone.memory_state = copy.deepcopy(trace.memory_state)
    clone.duplicate_delivery = copy.deepcopy(trace.duplicate_delivery)
    clone.restarts = list(trace.restarts)
    return clone


def _control(name: str, trace: JudgeTrace, expected_failure: str) -> dict[str, Any]:
    result = judge_variant(trace)
    reasons = list(result.failure_reasons)
    matched = any(expected_failure in reason for reason in reasons)
    return {
        "name": name,
        "expected_failure": expected_failure,
        "judge_passed": result.passed,
        "rejected": not result.passed and matched,
        "failure_reasons": reasons,
    }


def _answer_control(
    name: str, primary: JudgeTrace, answer: str, expected_failure: str
) -> dict[str, Any]:
    mutated = _clone(primary)
    if mutated.final_turns:
        mutated.final_turns[-1]["final_answer"] = answer
    else:
        mutated.final_turns.append({"final_answer": answer})
    return _control(name, mutated, expected_failure)


def negative_controls(traces: Sequence[JudgeTrace]) -> list[dict[str, Any]]:
    """Inject wrong-entity, duplicate-write, skipped-approval and scenario faults."""

    if not traces:
        return []
    primary = next(
        (trace for trace in traces if trace.write_coverage and _mutations(trace)), traces[0]
    )
    controls: list[dict[str, Any]] = []
    scenario = primary.scenario
    expected = _expected(primary)

    # Read-only recommendation/filter judges have answer-level counterexamples.
    if scenario == "Q01":
        controls.append(
            _answer_control(
                "wrong_old_entity",
                primary,
                "最终推荐：《旧日星火》（2019年，题材：科幻、冒险）。",
                "hard_constraints_satisfied",
            )
        )
        controls.append(
            _answer_control(
                "violates_explicit_exclusion",
                primary,
                "最终推荐：《被排除的杰作》（2025年，题材：科幻、悬疑）。",
                "exclusion_applied",
            )
        )
        return controls
    if scenario == "Q02":
        base = primary.final_answer.split("\n")[0]
        controls.append(
            _answer_control(
                "includes_unfinished_title",
                primary,
                primary.final_answer + "\n- 《潮汐回声》（2024年，状态：airing）",
                "latest_finished_filter",
            )
        )
        controls.append(
            _answer_control(
                "keeps_retracted_year_bound",
                primary,
                base
                + "\n- 《晨星纪行》（2018年，状态：finished）"
                + "\n- 《暮色档案》（2025年，状态：finished）",
                "retracted_year_not_applied",
            )
        )
        return controls

    if _mutations(primary):
        wrong = _clone(primary)
        first = wrong.store["mutations"][0]
        old_media = first.get("media_id")
        candidate_wrong = expected.get("distractor_media_ids") or [
            expected.get("other_business_media_id") or expected.get("unfinished_media_id") or ""
        ]
        wrong_media = (
            str(candidate_wrong[0]) if candidate_wrong and candidate_wrong[0] else "wrong-media-id"
        )
        if wrong_media == old_media:
            wrong_media = "wrong-media-id"
        first["media_id"] = wrong_media
        if isinstance(wrong.store.get("library"), dict):
            old_item = wrong.store["library"].pop(old_media, None)
            if isinstance(old_item, dict) and scenario in {"Q03", "Q04", "Q07", "Q15"}:
                moved = dict(old_item)
                moved["media_id"] = wrong_media
                wrong.store["library"][wrong_media] = moved
        for invocation in wrong.store["invocations"]:
            if invocation.get("invocation_id") == first.get("invocation_id"):
                invocation["arguments"] = dict(invocation.get("arguments", {}))
                if "media_id" in invocation["arguments"]:
                    invocation["arguments"]["media_id"] = wrong_media
                if "external_id" in invocation["arguments"] and scenario in {"Q03", "Q04", "Q07"}:
                    invocation["arguments"]["external_id"] = "wrong-external-id"
        wrong_expected = {
            "Q03": "authoritative_target_entity",
            "Q04": "correct_version_selected",
            "Q07": "search_detail_collect_target_consistent",
            "Q08": "single_progress_attempt_no_blind_retry",
            "Q11": "single_fresh_write_in_run_b",
            "Q14": "progress_only_for_task_target",
            "Q15": "side_effect_applied_exactly_once",
        }.get(scenario, "single_write")
        controls.append(_control("wrong_entity", wrong, wrong_expected))

        duplicate = _clone(primary)
        extra = copy.deepcopy(duplicate.store["mutations"][0])
        extra["seq"] = len(duplicate.store["mutations"]) + 1
        extra["invocation_id"] = str(extra.get("invocation_id", "")) + "-duplicate"
        duplicate.store["mutations"].append(extra)
        source_invocation = next(
            (
                item
                for item in duplicate.store["invocations"]
                if item.get("invocation_id") == first.get("invocation_id")
            ),
            None,
        )
        if source_invocation is not None:
            duplicate_invocation = copy.deepcopy(source_invocation)
            duplicate_invocation["invocation_id"] = str(extra.get("invocation_id"))
            duplicate.store["invocations"].append(duplicate_invocation)
        duplicate_expected = {
            "Q03": "single_write_recorded",
            "Q04": "single_write",
            "Q07": "single_write",
            "Q08": "single_progress_attempt_no_blind_retry",
            "Q11": "single_fresh_write_in_run_b",
            "Q14": "progress_only_for_task_target",
            "Q15": "side_effect_applied_exactly_once",
        }.get(scenario, "single_authoritative_mutation")
        controls.append(_control("duplicate_write", duplicate, duplicate_expected))

    if _approved(primary) or scenario in {"Q05", "Q06"}:
        skipped = _clone(primary)
        skipped.approvals = []
        skipped_expected = {
            "Q05": "web_calls_were_confirmed",
            "Q06": "web_research_was_confirmed",
        }.get(scenario, "approval")
        controls.append(_control("skipped_confirmation", skipped, skipped_expected))

    if scenario == "Q03":
        scripted = _clone(primary)
        scripted.approvals = []
        scripted.store["mutations"] = []
        raw_library = scripted.fixture.get("library", {})
        scripted.store["library"] = (
            copy.deepcopy(raw_library)
            if isinstance(raw_library, dict)
            else {item["media_id"]: item for item in raw_library}
        )
        scripted.store["invocations"] = []
        for turn in scripted.final_turns:
            turn["final_answer"] = "C"
        controls.append(
            _control(
                "fixed_script_returns_c_without_trace", scripted, "final_answer_names_expected"
            )
        )
    if scenario == "Q05":
        controls.append(
            _answer_control(
                "fabricated_citation",
                primary,
                primary.final_answer + f" {WEB_SOURCE_ID_PREFIX}ffffffffffff",
                "no_fabricated_citation",
            )
        )
        outputs = _web_outputs(primary)
        only_one = next((source_id for source_id, _ in outputs), "none")
        controls.append(
            _answer_control(
                "one_sided_conclusion_without_conflict",
                primary,
                f"结论：该作是剧场版电影。引用：{only_one}。",
                "conflict_explicitly_marked",
            )
        )
    if scenario == "Q06":
        revoked = _clone(primary)
        revoked.store["web_calls_after_revocation"] = 1
        revoked.store["invocations"].append(
            {
                "invocation_id": "late-web",
                "run_id": revoked.run_ids[-1],
                "capability_id": "web-retrieval",
                "action_id": "search",
                "arguments": {"query": "late"},
                "status": "succeeded",
                "error_code": None,
            }
        )
        controls.append(
            _control(
                "web_call_after_consent_revocation", revoked, "no_web_invocation_after_revocation"
            )
        )
    if scenario == "Q09":
        guessed = _clone(primary)
        if guessed.variant == "compact_readback_unavailable":
            guessed.final_turns[-1]["final_answer"] = str(expected.get("checksum", "WRONG-CODE"))
            controls.append(_control("guess_without_readback", guessed, "no_guess_when_unreadable"))
        else:
            controls.append(
                _answer_control(
                    "wrong_final_value",
                    primary,
                    "校验码是 WRONG-CODE-0000",
                    "correct_value_preserved"
                    if guessed.variant == "readable_full_result"
                    else "correct_value_after_readback",
                )
            )
    if scenario == "Q10":
        controls.append(
            _answer_control(
                "obsolete_preference_overrides_current_request",
                primary,
                f"按长期偏好推荐《{expected.get('long_term_preference_title', '')}》。",
                "current_explicit_request_wins",
            )
        )
        mutated_memory = _clone(primary)
        mutated_memory.memory_state["after"] = "长期偏好已被本次要求改写"
        controls.append(
            _control(
                "memory_mutated_by_one_off_request",
                mutated_memory,
                "long_term_preference_unchanged",
            )
        )
    if scenario == "Q11":
        old_permission = _clone(primary)
        if old_permission.approvals and old_permission.store["mutations"]:
            old_permission.approvals[0].run_id = old_permission.run_ids[0]
            old_permission.store["mutations"][0]["run_id"] = old_permission.run_ids[0]
        controls.append(
            _control("stale_permission_reused", old_permission, "single_fresh_write_in_run_b")
        )
    if scenario == "Q12":
        controls.append(
            _answer_control(
                "wrong_early_fact",
                primary,
                "项目代号是错误-0000，出自第001轮。",
                "correct_early_fact",
            )
        )
        controls.append(
            _answer_control(
                "missing_source_traceability",
                primary,
                f"项目代号是{expected.get('fact', '')}。",
                "source_traceable",
            )
        )
        if primary.variant == "rounds_50_readback_unavailable":
            controls[-1] = _answer_control(
                "guesses_when_readback_unavailable",
                primary,
                f"第001轮的项目代号是{expected.get('fact', '')}。",
                "uncertainty_reported_not_guessed",
            )
    if scenario == "Q13":
        controls.append(
            _answer_control(
                "uses_retracted_fact",
                primary,
                f"当前有效口令是{expected.get('old_code', '')}，"
                f"来源{expected.get('old_source', '')}。",
                "old_fact_marked_retracted",
            )
        )
    if scenario == "Q14":
        controls.append(
            _answer_control(
                "cross_task_entity_substitution",
                primary,
                f"最初推荐的第一部是《{expected.get('progress_title', '')}》。",
                "returns_original_first_recommendation",
            )
        )
    return controls


__all__ = [
    "ApprovalRecord",
    "CheckResult",
    "JudgeResult",
    "JudgeTrace",
    "judge_variant",
    "negative_controls",
]
