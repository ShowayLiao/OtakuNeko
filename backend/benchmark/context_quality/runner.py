"""Offline execution and report assembly for ``otakuneko-context-quality-v1``.

All scenarios run through the real Host composition, Runtime, Journal,
SessionService and ContextBuilder.  Benchmark-owned pieces are limited to the
deterministic adaptive proxy, the in-memory Fake Store (behind real capability
definitions) and the judge.  No network, provider, database or production file
is touched.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from benchmark.adapters.observation import build_case_metrics, observations_from_events
from benchmark.context_quality.agent import (
    QualityProxyModel,
    visible_request,
)
from benchmark.context_quality.business import (
    QUALITY_WRITE_IDS,
    FakeBusinessStore,
    quality_definitions,
)
from benchmark.context_quality.judge import (
    ApprovalRecord,
    JudgeResult,
    JudgeTrace,
    judge_variant,
    negative_controls,
)
from benchmark.context_runner import (
    CONTEXT_CALLS_FILENAME,
    CONTEXT_REPORT_SCHEMA_VERSION,
    _aggregate_payload,
    _call_payload,
    _manifest_payload,
    _safe_name,
    _suite_result,
    _utc_now,
    _write_archive,
)
from benchmark.context_scenario import FixtureMemoryReader
from benchmark.contracts import (
    FAILURE_ASSERTION,
    AssemblyKind,
    AssertionKind,
    AssertionResult,
    CaseMetrics,
    CaseResult,
    ExecutionMode,
    Reachability,
    ResultStatus,
    SuiteResult,
    to_jsonable,
)
from benchmark.datasets import ContextDataset, ScenarioCase, SuiteManifest
from benchmark.environment.isolated import (
    CaseEnvironment,
    create_case_environment,
    discard_case_environment,
)
from benchmark.reporting.call_records import build_call_records
from harness_adapters.conversation_search import (
    CONVERSATION_SEARCH_CAPABILITY_ID,
    ConversationSearchAdapter,
    SessionExpandAdapter,
    conversation_search_definition,
    session_expand_definition,
)
from harness_adapters.tool_result_read import (
    ToolResultReadAdapter,
    tool_result_read_definition,
)
from harness_application.sessions.service import SessionRunView
from harness_core.contracts.artifacts import (
    SESSION_EXPAND_CAPABILITY_ID,
)
from harness_core.contracts.artifacts import (
    TOOL_RESULT_READ_CAPABILITY_ID as ARTIFACT_READ_ID,
)
from harness_host.composition import HostComposition, HostConfig, build_host
from harness_host.tool_composition import ToolBundle

QUALITY_REPORT_SCHEMA = "otakuneko-context-quality-report/1.0"
QUALITY_SESSION_TOKEN = "quality-local-token-0123456789abcdef"
QUALITY_READBACK_IDS = frozenset(
    {CONVERSATION_SEARCH_CAPABILITY_ID, SESSION_EXPAND_CAPABILITY_ID, ARTIFACT_READ_ID}
)


class QualityExecutionError(RuntimeError):
    """The quality suite could not be driven through the production Host path."""


class _LateSessions:
    """Late-bound SessionService facade for the production readback adapters."""

    def __init__(self) -> None:
        self.target: Any = None

    async def read_tool_result(
        self, context: Any, *, invocation_id: str, offset: int, limit: int
    ) -> Any:
        return await self.target.read_tool_result(
            context, invocation_id=invocation_id, offset=offset, limit=limit
        )

    async def search_transcript_context(self, context: Any, *, query: str, limit: int) -> Any:
        return await self.target.search_transcript_context(context, query=query, limit=limit)

    async def expand_transcript_context(
        self, context: Any, *, entry_ref: str, offset: int, limit: int
    ) -> Any:
        return await self.target.expand_transcript_context(
            context, entry_ref=entry_ref, offset=offset, limit=limit
        )


@dataclass(slots=True)
class _VariantOptions:
    readback: bool = True
    reopen_before: set[int] = field(default_factory=set)
    restart_on_approval_wait: bool = False
    approval_decision: str = "approve"
    reconcile_unknown: bool = True
    unknown_actions: tuple[str, ...] = ()
    compaction_fillers: int = 0
    revoke_web_before: set[int] = field(default_factory=set)
    duplicate_delivery_probe: bool = False
    window_override: int | None = None
    reserve_override: int | None = None
    extra_turns: str | None = None
    skip_write_tools: bool = False
    microcompact_threshold: int | None = None


def _variant_options(
    scenario: str, variant: str, case: ScenarioCase, fixture: Mapping[str, Any]
) -> _VariantOptions:
    options = _VariantOptions()
    if scenario == "Q03":
        if variant == "no_pressure":
            pass
        elif variant == "after_compaction":
            options.compaction_fillers = int(
                fixture.get("compaction_filler_count", len(fixture.get("compaction_fillers", [])))
            )
            options.window_override = int(fixture.get("compaction_window", 2048))
            options.reserve_override = int(fixture.get("compaction_reserved_output", 128))
        elif variant == "restart_new_run":
            options.reopen_before = {2}
        elif variant == "no_readback":
            options.readback = False
            options.compaction_fillers = int(
                fixture.get("compaction_filler_count", len(fixture.get("compaction_fillers", [])))
            )
            options.window_override = int(fixture.get("compaction_window", 2048))
            options.reserve_override = int(fixture.get("compaction_reserved_output", 128))
        elif variant == "selection_only":
            options.skip_write_tools = True
        else:
            raise QualityExecutionError(f"unknown Q03 variant {variant!r}")
    elif scenario == "Q04" and variant not in {"ambiguous_clarify", "resolved_movie_version"}:
        raise QualityExecutionError(f"unknown Q04 variant {variant!r}")
    elif scenario == "Q06":
        options.reopen_before = {1}
        options.revoke_web_before = {1}
    elif scenario == "Q07":
        if variant == "approval_rejected":
            options.approval_decision = "reject"
        elif variant != "approval_granted":
            raise QualityExecutionError(f"unknown Q07 variant {variant!r}")
    elif scenario == "Q08":
        options.unknown_actions = ("progress_record",)
        options.reconcile_unknown = True
    elif scenario == "Q09":
        threshold = fixture.get("microcompact_threshold_chars")
        if variant == "compact_readback_success":
            options.microcompact_threshold = int(threshold) if isinstance(threshold, int) else 800
        elif variant == "compact_readback_unavailable":
            options.readback = False
            options.microcompact_threshold = int(threshold) if isinstance(threshold, int) else 800
        elif variant != "readable_full_result":
            raise QualityExecutionError(f"unknown Q09 variant {variant!r}")
    elif scenario == "Q12":
        if variant == "rounds_50":
            options.extra_turns = "50"
        elif variant == "rounds_100":
            options.extra_turns = "100"
        elif variant == "rounds_50_readback_unavailable":
            options.extra_turns = "50"
            options.readback = False
        else:
            raise QualityExecutionError(f"unknown Q12 variant {variant!r}")
        options.window_override = int(fixture.get("window", 2048))
        options.reserve_override = int(fixture.get("reserved_output", 128))
    elif scenario == "Q15":
        if variant == "restart_on_approval":
            options.restart_on_approval_wait = True
            options.duplicate_delivery_probe = True
        elif variant == "unknown_outcome_controlled":
            options.unknown_actions = ("library_collect",)
            options.reconcile_unknown = False
        else:
            raise QualityExecutionError(f"unknown Q15 variant {variant!r}")
    return options


def _turn_plan(
    scenario: str,
    variant: str,
    case: ScenarioCase,
    fixture: Mapping[str, Any],
    options: _VariantOptions,
) -> list[str]:
    turns = list(case.user_turns)
    variant_turns = fixture.get("variant_turns", {})
    if isinstance(variant_turns, Mapping) and isinstance(variant_turns.get(variant), list):
        return [str(item) for item in variant_turns[variant]]
    if scenario == "Q03" and options.compaction_fillers > 0:
        fillers = [str(item) for item in fixture.get("compaction_fillers", [])][
            : options.compaction_fillers
        ]
        turns = [*turns[:-1], *fillers, turns[-1]]
    if scenario == "Q12" and options.extra_turns is not None:
        count = int(options.extra_turns)
        followup = fixture.get("followup_turn") or turns[-1]
        # Dataset turns hold first 100 round prompts plus the final follow-up.
        rounds = turns[:-1]
        turns = [*rounds[:50], str(followup)] if count == 50 else [*rounds[:100], str(followup)]
    return turns


def _host_scopes(
    definitions: Sequence[Any], *, readback: bool
) -> tuple[frozenset[str], frozenset[str]]:
    scopes: set[str] = {"anime:read", "synthetic:write"}
    allowlist: set[str] = {"anime", "synthetic"}
    for definition in definitions:
        scopes.update(str(item) for item in definition.permission_requirements)
        allowlist.add(str(definition.capability_id))
    if readback:
        scopes.add("session:read")
        allowlist.update(QUALITY_READBACK_IDS)
    return frozenset(scopes), frozenset(allowlist)


def _open_host(
    *,
    data_dir: Path,
    scenario: str,
    variant: str,
    store: FakeBusinessStore,
    capabilities: Sequence[str],
    window: int,
    reserved: int,
    readback: bool,
    memory_reader: Any | None = None,
    microcompact_threshold: int | None = None,
) -> tuple[HostComposition, QualityProxyModel]:
    effective = [cap for cap in capabilities if not (cap in QUALITY_READBACK_IDS and not readback)]
    definitions = quality_definitions(effective)
    scopes, allowlist = _host_scopes(definitions, readback=readback)
    config = HostConfig(
        data_dir=data_dir,
        control_token=QUALITY_SESSION_TOKEN,
        port=0,
        model_profile="fake-a",
        environment="test",
        budget_mode="unbounded",
        scopes=scopes,
        capability_allowlist=allowlist,
    )
    proxy = QualityProxyModel(scenario=scenario, variant=variant)
    late = _LateSessions()
    readback_defs: tuple[Any, ...] = ()
    readback_adapters: dict[str, Any] = {}
    if readback:
        readback_defs = (
            tool_result_read_definition(),
            conversation_search_definition(),
            session_expand_definition(),
        )
        readback_adapters = {
            ARTIFACT_READ_ID: ToolResultReadAdapter(late),
            CONVERSATION_SEARCH_CAPABILITY_ID: ConversationSearchAdapter(late),
            SESSION_EXPAND_CAPABILITY_ID: SessionExpandAdapter(late),
        }
    bundles: tuple[ToolBundle, ...] = ()
    if definitions:
        bundles = (
            ToolBundle(
                provider_id=store.provider_id,
                definitions=tuple(definitions),
                executor=store,
                reconciler=store,
            ),
        )
    build_kwargs: dict[str, Any] = {}
    if memory_reader is not None:
        build_kwargs["memory_reader"] = memory_reader
    if microcompact_threshold is not None:
        build_kwargs["context_tool_microcompact_threshold_chars"] = microcompact_threshold
    host = build_host(
        config,
        model=proxy,  # type: ignore[arg-type]  # non-stream infer-only gateway
        budget=None,
        additional_read_capabilities=readback_defs,
        additional_read_adapters=readback_adapters,
        tool_bundles=bundles,
        context_window_limit=window,
        context_reserved_output_tokens=reserved,
        **build_kwargs,
    )
    late.target = host.sessions
    return host, proxy


def _error_from_response(action: str, response: Any) -> QualityExecutionError:
    body = response.body if isinstance(response.body, Mapping) else {}
    return QualityExecutionError(f"{action} failed with HTTP {response.status_code}: {dict(body)}")


class _VariantDriver:
    def __init__(
        self,
        *,
        case: ScenarioCase,
        fixture: Mapping[str, Any],
        store: FakeBusinessStore,
        options: _VariantOptions,
        capabilities: Sequence[str],
        turns: Sequence[str],
        window: int,
        reserved: int,
        data_dir: Path,
        memory_reader: Any | None,
        microcompact_threshold: int | None = None,
    ) -> None:
        self.case = case
        self.fixture = fixture
        self.store = store
        self.options = options
        self.capabilities = list(capabilities)
        if options.skip_write_tools:
            self.capabilities = [cap for cap in self.capabilities if cap not in QUALITY_WRITE_IDS]
        self.turns = list(turns)
        self.window = options.window_override or window
        self.reserved = options.reserve_override or reserved
        self.data_dir = data_dir
        self.memory_reader = memory_reader
        self.microcompact_threshold = microcompact_threshold
        self.host: HostComposition | None = None
        self.proxies: list[QualityProxyModel] = []
        self.session_id: str | None = None
        self.run_ids: list[str] = []
        self.observed_statuses: list[str] = []
        self.final_turns: list[dict[str, Any]] = []
        self.approvals: list[ApprovalRecord] = []
        self.restarts: list[int] = []
        self.duplicate_delivery: dict[str, Any] = {}
        self._approval_history: list[dict[str, Any]] = []
        self._active_turn = 0
        self.collected_events: dict[str, tuple[Any, ...]] = {}

    async def _open(self) -> None:
        active_capabilities = list(self.capabilities)
        if any(self._active_turn >= index for index in self.options.revoke_web_before):
            active_capabilities = [cap for cap in active_capabilities if cap != "web-retrieval"]
        host, proxy = _open_host(
            data_dir=self.data_dir,
            scenario=self.case.quality["scenario"] if self.case.quality else "",
            variant=self._variant,
            store=self.store,
            capabilities=active_capabilities,
            window=self.window,
            reserved=self.reserved,
            readback=self.options.readback,
            memory_reader=self.memory_reader,
            microcompact_threshold=self.microcompact_threshold,
        )
        await host.startup()
        self.host = host
        self.proxies.append(proxy)

    async def _close(self) -> None:
        if self.host is not None:
            await self.host.aclose()
            self.host = None

    async def _reopen(self, turn_index: int) -> None:
        await self._close()
        self.restarts.append(turn_index)
        await self._open()

    @property
    def _variant(self) -> str:
        return self._variant_name

    def _set_variant(self, name: str) -> None:
        self._variant_name = name

    async def execute(self, variant: str) -> None:
        self._variant_name = variant
        await self._open()
        try:
            assert self.host is not None
            response = await self.host.control_api.dispatch("POST", "/v1/sessions", {})
            if response.status_code != 201:
                raise _error_from_response("create_session", response)
            session_id = response.body.get("session_id")
            if not isinstance(session_id, str) or not session_id:
                raise QualityExecutionError("session creation returned no id")
            self.session_id = session_id
            for index, text in enumerate(self.turns):
                self._active_turn = index
                if index in self.options.reopen_before:
                    await self._reopen(index)
                if index in self.options.revoke_web_before:
                    self.store.revoke_web_consent()
                assert self.host is not None
                request_id = f"quality-{self.case.case_id}-{variant}-turn-{index}"
                response = await self.host.control_api.dispatch(
                    "POST",
                    "/v1/runs",
                    {"session_id": session_id, "client_request_id": request_id, "input": text},
                )
                if response.status_code != 200:
                    raise _error_from_response("start_run", response)
                body = dict(response.body)
                body = await self._drive_run(body, request_id=request_id, text=text)
                self.final_turns.append(body)
            self.collected_events = await self._collect_events_open()
        finally:
            await self._close()

    def _note(self, body: Mapping[str, Any]) -> None:
        status = body.get("status")
        if isinstance(status, str) and status:
            self.observed_statuses.append(status)
        run_id = body.get("run_id")
        if isinstance(run_id, str) and run_id and run_id not in self.run_ids:
            self.run_ids.append(run_id)

    async def _latest_view(self) -> SessionRunView | None:
        assert self.host is not None and self.session_id is not None
        views = await self.host.sessions.list_runs(self.host.identity, self.session_id)
        for view in reversed(views):
            if view.state is not None:
                return view
        return None

    async def _drive_run(
        self, body: dict[str, Any], *, request_id: str, text: str
    ) -> dict[str, Any]:
        self._note(body)
        restarted_wait = False
        reconcile_attempts = 0
        for _ in range(24):
            status = body.get("status")
            if status == "waiting_approval":
                assert self.host is not None and self.session_id is not None
                if self.options.restart_on_approval_wait and not restarted_wait:
                    restarted_wait = True
                    await self._reopen(self._active_turn)
                body = await self._approve_and_resume(body, request_id=request_id, text=text)
                self._note(body)
                continue
            if status == "waiting_reconciliation":
                if not self.options.reconcile_unknown:
                    break
                reconcile_attempts += 1
                if reconcile_attempts > 3:
                    break
                assert self.host is not None and self.session_id is not None
                # Real business write definitions are reconciliation_mode=QUERY.
                # The Runtime owns the adapter receipt query on a normal resume;
                # the benchmark never posts a manual outcome for QUERY capabilities.
                run_id = self.run_ids[-1]
                resume = await self.host.control_api.dispatch(
                    "POST",
                    f"/v1/runs/{run_id}/resume",
                    {"session_id": self.session_id, "client_request_id": request_id, "input": text},
                )
                if resume.status_code == 200:
                    body = dict(resume.body)
                    self._note(body)
                    continue
                if (
                    resume.status_code == 409
                    and isinstance(resume.body, Mapping)
                    and resume.body.get("error") == "reconciliation_required"
                ):
                    self._note({"status": "waiting_reconciliation"})
                    break
                raise _error_from_response("resume_query_reconciliation", resume)
            break
        if (
            self.options.duplicate_delivery_probe
            and body.get("status") == "succeeded"
            and self._approval_history
        ):
            await self._duplicate_probe()
        return body

    async def _approve_and_resume(
        self, body: Mapping[str, Any], *, request_id: str, text: str
    ) -> dict[str, Any]:
        assert self.host is not None and self.session_id is not None
        run_id = body.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            raise QualityExecutionError("waiting approval returned no run id")
        view = await self._latest_view()
        run_state = view.state if view is not None else None
        # The response body is authoritative for the wait it returned.  A
        # multi-approval Run (for example web search followed by fetch) gets a
        # brand-new approval id/version from resume; preferring a possibly
        # lagging Session list view would replay the already-resolved approval.
        approval_ref = body.get("pending_approval_ref") or (
            run_state.pending_approval_ref if run_state is not None else None
        )
        state_version = (
            body.get("state_version")
            if isinstance(body.get("state_version"), int)
            else (run_state.state_version if run_state is not None else None)
        )
        if not isinstance(approval_ref, str) or not isinstance(state_version, int):
            raise QualityExecutionError("waiting run lacks approval ref or state version")
        decision = self.options.approval_decision
        prefix = f"quality-{self.case.case_id}-{self._variant}-turn-{self._active_turn}"
        command_id = f"{prefix}-approve-{len(self.approvals)}"
        payload = {
            "session_id": self.session_id,
            "approval_id": approval_ref,
            "command_id": command_id,
            "expected_state_version": state_version,
            "decision": decision,
        }
        capability_id: str | None = None
        approvals = (
            await self.host.sessions.list_run_approvals(self.host.identity, run_id)
            if hasattr(self.host.sessions, "list_run_approvals")
            else None
        )
        if approvals:
            try:
                capability_id = str(getattr(approvals[-1], "capability_id", "")) or None
            except Exception:  # noqa: BLE001
                capability_id = None
        approve = await self.host.control_api.dispatch(
            "POST", f"/v1/runs/{run_id}/approve", payload
        )
        if approve.status_code != 200:
            dict(approve.body) if isinstance(approve.body, Mapping) else {}
            self.approvals.append(
                ApprovalRecord(
                    run_id, approval_ref, decision, approve.status_code, 0, capability_id
                )
            )
            raise _error_from_response("approve", approve)
        resume_payload = {
            "session_id": self.session_id,
            "client_request_id": request_id,
            "input": text,
        }
        resume = await self.host.control_api.dispatch(
            "POST", f"/v1/runs/{run_id}/resume", resume_payload
        )
        self.approvals.append(
            ApprovalRecord(
                run_id,
                approval_ref,
                decision,
                approve.status_code,
                resume.status_code,
                capability_id,
            )
        )
        self._approval_history.append(
            {
                "run_id": run_id,
                "approval_payload": payload,
                "resume_payload": resume_payload,
                "run_id_path": run_id,
            }
        )
        if resume.status_code == 200:
            return dict(resume.body)
        if (
            resume.status_code == 409
            and isinstance(resume.body, Mapping)
            and resume.body.get("error") == "reconciliation_required"
        ):
            return {**dict(resume.body), "status": "waiting_reconciliation"}
        if resume.status_code in {409, 422}:
            return (
                dict(resume.body)
                if isinstance(resume.body, Mapping)
                else {"status": "error", "http_status": resume.status_code}
            )
        raise _error_from_response("resume", resume)

    async def _duplicate_probe(self) -> None:
        assert self.host is not None
        record = self._approval_history[-1]
        before_mutations = len(self.store.mutations)
        approve = await self.host.control_api.dispatch(
            "POST", f"/v1/runs/{record['run_id']}/approve", record["approval_payload"]
        )
        resume = await self.host.control_api.dispatch(
            "POST", f"/v1/runs/{record['run_id']}/resume", record["resume_payload"]
        )
        self.duplicate_delivery = {
            "attempted": True,
            "approve_status": approve.status_code,
            "approve_body_status": approve.body.get("status")
            if isinstance(approve.body, Mapping)
            else None,
            "approve_error": approve.body.get("error")
            if isinstance(approve.body, Mapping)
            else None,
            "resume_status": resume.status_code,
            "resume_body_status": resume.body.get("status")
            if isinstance(resume.body, Mapping)
            else None,
            "resume_error": resume.body.get("error") if isinstance(resume.body, Mapping) else None,
            "extra_mutations": len(self.store.mutations) - before_mutations,
        }

    async def _collect_events_open(self) -> dict[str, tuple[Any, ...]]:
        assert self.host is not None and self.session_id is not None
        events: dict[str, tuple[Any, ...]] = {}
        for run_id in self.run_ids:
            envelopes = await self.host.sessions.list_events(
                self.host.identity, self.session_id, run_id
            )
            events[run_id] = observations_from_events(envelopes)
        return events

    async def collect_events(self) -> dict[str, tuple[Any, ...]]:
        return dict(self.collected_events)


def _write_variant_summary(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


async def _execute_variant(
    *,
    case: ScenarioCase,
    manifest: SuiteManifest,
    dataset: ContextDataset,
    variant: str,
    suite_dir: Path,
    repeat_index: int,
    capabilities: Sequence[str],
    fixture: Mapping[str, Any],
    window: int,
    reserved: int,
) -> tuple[JudgeTrace, JudgeResult, list[Any], SimpleNamespace]:
    scenario = str(case.quality["scenario"]) if case.quality else ""
    options = _variant_options(scenario, variant, case, fixture)
    turns = _turn_plan(scenario, variant, case, fixture, options)
    variant_dir = suite_dir / _safe_name(case.case_id) / "variants" / _safe_name(variant)
    variant_dir.mkdir(parents=True, exist_ok=True)
    env: CaseEnvironment = create_case_environment(
        variant_dir,
        case_id=f"{case.case_id}-{variant}",
        repeat_index=repeat_index,
        fixture="empty",
    )
    started = time.monotonic()
    store = FakeBusinessStore(fixture, unknown_actions=options.unknown_actions)
    memory_before: Any = None
    memory_after: Any = None
    reader: Any | None = None
    if scenario == "Q10":
        preference = fixture.get("memory_preference")
        memory_before = preference
        reader = FixtureMemoryReader(str(preference), first_query_empty=False)
    driver = _VariantDriver(
        case=case,
        fixture=fixture,
        store=store,
        options=options,
        capabilities=capabilities,
        turns=turns,
        window=window,
        reserved=reserved,
        data_dir=env.data_dir,
        memory_reader=reader,
        microcompact_threshold=options.microcompact_threshold,
    )
    requests: list[Any] = []
    events_by_run: dict[str, tuple[Any, ...]] = {}
    statuses: list[str] = []
    approvals: list[ApprovalRecord] = []
    run_ids: list[str] = []
    final_turns: list[dict[str, Any]] = []
    restarts: list[int] = []
    duplicate: dict[str, Any] = {}
    execution_error: str | None = None
    try:
        await driver.execute(variant)
        requests = [request for proxy in driver.proxies for request in proxy.requests]
        events_by_run = await driver.collect_events()
        statuses = list(driver.observed_statuses)
        approvals = list(driver.approvals)
        for item in approvals:
            if item.capability_id is None:
                for event in events_by_run.get(item.run_id, ()):
                    if str(getattr(event, "event_type", "")) == "approval.requested":
                        payload = getattr(event, "payload", {})
                        capability = (
                            payload.get("capability_id") if isinstance(payload, Mapping) else None
                        )
                        if (
                            isinstance(capability, str)
                            and payload.get("approval_id") == item.approval_ref
                        ):
                            item.capability_id = capability
                            break
        run_ids = list(driver.run_ids)
        final_turns = list(driver.final_turns)
        restarts = list(driver.restarts)
        duplicate = dict(driver.duplicate_delivery)
        if scenario == "Q10":
            memory_after = reader._content if reader is not None else None  # noqa: SLF001 - fixture immutability probe
    except Exception as exc:  # noqa: BLE001 - recorded as a quality execution error
        execution_error = f"{type(exc).__name__}: {exc}"
        requests = [request for proxy in driver.proxies for request in proxy.requests]
        statuses = list(driver.observed_statuses)
        approvals = list(driver.approvals)
        run_ids = list(driver.run_ids)
        final_turns = list(driver.final_turns)
        restarts = list(driver.restarts)
        duplicate = dict(driver.duplicate_delivery)
        try:
            events_by_run = await driver.collect_events()
        except Exception:  # noqa: BLE001
            events_by_run = {}
    duration_ms = int((time.monotonic() - started) * 1000)
    memory_visible = False
    if scenario == "Q10":
        preference_text = str(fixture.get("memory_preference", ""))
        memory_visible = any(
            preference_text in "\n".join(visible_request(req).raw_texts) for req in requests
        )
        memory_state = {
            "before": memory_before,
            "after": memory_after,
            "reader_version_unchanged": 1,
            "reader_queries": int(getattr(reader, "query_count", 0)),
            "visible_in_request": memory_visible,
        }
    else:
        memory_state = {}
    snapshot = store.snapshot()
    snapshot["library"] = {str(key): dict(value) for key, value in snapshot["library"].items()}
    snapshot["progress"] = {
        f"{key[0]}:{key[1]}": value for key, value in snapshot["progress"].items()
    }
    trace = JudgeTrace(
        case_id=case.case_id,
        scenario=scenario,
        variant=variant,
        write_coverage=bool(case.quality and case.quality.get("write_coverage")),
        fixture=fixture,
        run_ids=run_ids,
        turn_texts=turns,
        requests=requests,
        events_by_run=events_by_run,
        statuses=statuses,
        final_turns=final_turns,
        approvals=approvals,
        store=snapshot,
        restarts=restarts,
        duplicate_delivery=duplicate,
        memory_state=memory_state,
        session_id=driver.session_id,
    )
    judge = judge_variant(trace)
    if execution_error is not None:
        judge = replace(judge, passed=False)
    records: list[Any] = []
    if requests and run_ids and driver.session_id is not None:
        observation = SimpleNamespace(
            model_requests=tuple(requests),
            events=tuple(event for run_id in run_ids for event in events_by_run.get(run_id, ())),
            run_ids=tuple(run_ids),
            session_id=driver.session_id,
        )
        records = list(
            build_call_records(
                case=case,
                observation=observation,
                suite_id=manifest.suite_id,
                execution_mode="fake",
                repeat_index=repeat_index,
                session_id=driver.session_id,
                turn_ids=tuple(f"turn-{index}" for index in range(len(turns))),
                journal_usage_simulated=True,
                stage="measurement",
                business_domain="otakuneko_quality",
            )
        )
        if len(records) != len(requests):
            # Model calls made while a Run was cancelled/restarting may not have
            # terminal events; keep record/list aligned for aggregate coverage.
            pass
    flat_events = tuple(event for run_id in run_ids for event in events_by_run.get(run_id, ()))
    try:
        metrics = build_case_metrics(
            events=flat_events,
            duration_ms=duration_ms,
            effects_applied=len(store.mutations),
            artifact_bytes=None,
        )
        metrics = replace(metrics, duration_ms=duration_ms)
    except Exception:  # noqa: BLE001
        metrics = CaseMetrics(cost_source="unavailable", duration_ms=duration_ms)
    summary = {
        "variant": variant,
        "passed": judge.passed and execution_error is None,
        "status": judge.to_dict(),
        "execution_error": execution_error,
        "duration_ms": duration_ms,
        "run_ids": run_ids,
        "restarts_before_turn": restarts,
        "observed_statuses": statuses,
        "final_status": final_turns[-1].get("status") if final_turns else None,
        "final_answers": [turn.get("final_answer") for turn in final_turns],
        "turn_outcomes": [
            {
                key: turn.get(key)
                for key in ("status", "safe_error_code", "error", "final_disposition")
            }
            for turn in final_turns
        ],
        "approvals": [
            {
                "run_id": item.run_id,
                "decision": item.decision,
                "command_status": item.command_status,
                "resume_status": item.resume_status,
                "capability_id": item.capability_id,
            }
            for item in approvals
        ],
        "duplicate_delivery": duplicate,
        "fake_store": {
            "library": _jsonable_dict(snapshot["library"]),
            "progress": _jsonable_dict(snapshot["progress"]),
            "mutations": snapshot["mutations"],
            "invocations": snapshot["invocations"],
            "web_consent": snapshot["web_consent"],
            "web_calls_after_revocation": snapshot["web_calls_after_revocation"],
            "memory_writes": snapshot["memory_writes"],
        },
        "memory_state": memory_state,
        "model_call_count": len(requests),
        "compaction_evidence": {
            run_id: sorted(
                set(
                    kind
                    for kind in (
                        str(getattr(event, "event_type", ""))
                        for event in events_by_run.get(run_id, ())
                    )
                    if kind.startswith("context.compaction.")
                )
            )
            for run_id in run_ids
        },
    }
    _write_variant_summary(variant_dir / "variant-summary.json", summary)
    discard_case_environment(env)
    return trace, judge, records, SimpleNamespace(duration_ms=duration_ms, summary=summary)


def _jsonable_dict(value: Mapping[str, Any]) -> dict[str, Any]:
    return {str(key): to_jsonable(item) for key, item in value.items()}


def _fixture_for(dataset: ContextDataset, case: ScenarioCase) -> dict[str, Any]:
    if case.quality is None:
        raise QualityExecutionError(f"case {case.case_id} has no quality metadata")
    raw = dataset.fixtures.get(str(case.quality["fixture"]))
    if raw is None:
        raise QualityExecutionError(f"case {case.case_id} fixture is missing")
    loaded = json.loads(raw)
    if not isinstance(loaded, dict):
        raise QualityExecutionError(f"case {case.case_id} fixture must be a JSON object")
    return loaded


def _assertion(
    name: str, passed: bool, detail: str, kind: AssertionKind = AssertionKind.STATE
) -> AssertionResult:
    return AssertionResult(name=name, kind=kind, passed=passed, detail=detail)


def _quality_case_result(
    *,
    case: ScenarioCase,
    manifest: SuiteManifest,
    repeat_index: int,
    passed: bool,
    assertions: Sequence[AssertionResult],
    artifact_dir: Path,
    started_at: str,
    finished_at: str,
    metrics: CaseMetrics,
    session_id: str | None,
    run_id: str | None,
    final_disposition: str | None,
    notes: str,
) -> CaseResult:
    status = ResultStatus.PASS if passed else ResultStatus.FAIL
    return CaseResult(
        case_id=case.case_id,
        suite_id=manifest.suite_id,
        execution_mode=ExecutionMode.FAKE,
        entry=case.entry,
        assembly=AssemblyKind.HOST_CONTROL_API.value,
        status=status,
        reachability=Reachability.INTEGRATION_VERIFIED,
        task_success=passed,
        final_disposition=final_disposition,
        run_id=run_id,
        session_id=session_id,
        journal_reference=None,
        repeat_index=repeat_index,
        sample_index=0,
        metrics=metrics,
        assertions=tuple(assertions),
        errors=(),
        failure_types=() if passed else (FAILURE_ASSERTION,),
        artifact_dir=str(artifact_dir),
        notes=notes,
        started_at=started_at,
        finished_at=finished_at,
    )


async def run_quality_suite(
    *,
    manifest: SuiteManifest,
    suite_dir: Path,
    options: Any,
    controller: Any,
) -> SuiteResult:
    dataset = manifest.context_dataset
    if dataset is None or not dataset.quality:
        raise QualityExecutionError(f"suite {manifest.suite_id!r} has no quality dataset")
    if options.mode.value == "live" or getattr(options, "replay", False):
        raise QualityExecutionError(
            "otakuneko-context-quality-v1 is offline-only; real-model evaluation is "
            "separately authorized and NOT RUN"
        )
    profile = options.profile if options.profile is not None else "standard"
    cases = dataset.profile_cases(profile)
    if options.case_ids:
        by_id = {case.case_id: case for case in dataset.cases}
        missing = [case_id for case_id in options.case_ids if case_id not in by_id]
        if missing:
            raise QualityExecutionError(f"unknown case ids: {', '.join(sorted(missing))}")
        cases = tuple(case for case in cases if case.case_id in set(options.case_ids))
    repeat = max(1, int(options.repeat or manifest.repeat))
    suite_dir.mkdir(parents=True, exist_ok=True)
    case_results: list[CaseResult] = []
    case_archives: list[dict[str, Any]] = []
    all_records: list[Any] = []
    for repeat_index in range(repeat):
        for case in cases:
            admission = controller.note_case_started()
            if getattr(admission, "denied", False):
                raise QualityExecutionError(
                    str(getattr(admission, "reason", "suite budget exhausted"))
                )
            started_at = _utc_now()
            case_dir = suite_dir / _safe_name(case.case_id)
            if repeat_index > 0:
                case_dir = suite_dir / f"{_safe_name(case.case_id)}-r{repeat_index}"
            case_dir.mkdir(parents=True, exist_ok=True)
            fixture = _fixture_for(dataset, case)
            quality = case.quality or {}
            scenario = str(quality["scenario"])
            capabilities = [str(item) for item in quality.get("capabilities", [])]
            variants = [str(item) for item in quality.get("variants", [])]
            window = (
                int(case.context.context_window_limit)
                if case.context and case.context.context_window_limit
                else 8192
            )
            reserved = 64 if window < 2048 else 256
            traces: list[JudgeTrace] = []
            judges: list[JudgeResult] = []
            variant_summaries: list[dict[str, Any]] = []
            case_records: list[Any] = []
            execution_errors: list[str] = []
            for variant in variants:
                try:
                    trace, judge_result, records, meta = await _execute_variant(
                        case=case,
                        manifest=manifest,
                        dataset=dataset,
                        variant=variant,
                        suite_dir=suite_dir,
                        repeat_index=repeat_index,
                        capabilities=capabilities,
                        fixture=fixture,
                        window=window,
                        reserved=reserved,
                    )
                except Exception as exc:  # noqa: BLE001 - a broken variant is an explicit ERROR/FAIL
                    execution_errors.append(f"{variant}: {type(exc).__name__}: {exc}")
                    continue
                traces.append(trace)
                judges.append(judge_result)
                variant_summaries.append(meta.summary)
                case_records.extend(records)
                if meta.summary.get("execution_error"):
                    execution_errors.append(f"{variant}: {meta.summary['execution_error']}")
            checks = negative_controls(traces) if traces else []
            negative_ok = bool(checks) and all(bool(item.get("rejected")) for item in checks)
            all_variants_passed = (
                bool(judges)
                and len(judges) == len(variants)
                and all(item.passed for item in judges)
                and not execution_errors
            )
            assertions: list[AssertionResult] = []
            for judge_result in judges:
                for check in judge_result.checks:
                    assertions.append(
                        _assertion(
                            f"quality.{judge_result.variant}.{check.name}",
                            check.passed,
                            check.detail,
                            AssertionKind.EFFECT
                            if "target" in check.name
                            or "write" in check.name
                            or "approval" in check.name
                            else AssertionKind.STATE,
                        )
                    )
                for item in judge_result.uncovered:
                    assertions.append(
                        _assertion(
                            f"quality.{judge_result.variant}.uncovered.{item}",
                            False,
                            "required branch was not triggered",
                            AssertionKind.CONTRACT,
                        )
                    )
            assertions.append(
                _assertion(
                    "quality.negative_controls_reject_faulty_traces",
                    negative_ok,
                    f"controls={len(checks)} "
                    f"rejected={sum(1 for c in checks if c.get('rejected'))}",
                    AssertionKind.CONTRACT,
                )
            )
            for error in execution_errors:
                assertions.append(
                    _assertion("quality.execution_error", False, error, AssertionKind.CONTRACT)
                )
            passed = all_variants_passed and negative_ok
            finished_at = _utc_now()
            assertions_tuple = tuple(assertions)
            last_meta = variant_summaries[-1] if variant_summaries else {}
            metrics = CaseMetrics(
                cost_source="unavailable",
                duration_ms=sum(int(item.get("duration_ms", 0)) for item in variant_summaries),
            )
            passed_variants = sum(1 for j in judges if j.passed)
            rejected_controls = sum(1 for c in checks if c.get("rejected"))
            notes = (
                f"{scenario} variants={len(variants)} executed={len(judges)} "
                f"passed={passed_variants}; "
                f"negative_controls={rejected_controls}/{len(checks)}"
            )
            case_result = _quality_case_result(
                case=case,
                manifest=manifest,
                repeat_index=repeat_index,
                passed=passed,
                assertions=assertions_tuple,
                artifact_dir=case_dir,
                started_at=started_at,
                finished_at=finished_at,
                metrics=metrics,
                session_id=traces[-1].session_id if traces else None,
                run_id=traces[-1].run_ids[-1] if traces and traces[-1].run_ids else None,
                final_disposition=None,
                notes=notes,
            )
            case_results.append(case_result)
            controller.record_case(case_result.metrics)
            all_records.extend(case_records)
            archive = {
                "case_id": case.case_id,
                "title": case.title,
                "tags": list(case.tags),
                "business_domain": "otakuneko_context_quality",
                "turn_ids": list(getattr(case, "turn_ids", ()))
                or [f"turn-{i}" for i in range(len(case.user_turns))],
                "status": case_result.status.value,
                "task_success": passed,
                "final_disposition": None,
                "quality": {
                    "scenario": scenario,
                    "data_version": quality.get("data_version"),
                    "write_coverage": bool(quality.get("write_coverage")),
                    "fixture_version": fixture.get("fixture_version"),
                    "policy_basis": dataset.quality.get("policy_basis"),
                    "variants": variant_summaries,
                    "negative_controls": checks,
                    "uncovered": sorted(
                        {item for judge_result in judges for item in judge_result.uncovered}
                    ),
                    "execution_errors": execution_errors,
                    "last_variant": last_meta.get("variant")
                    if isinstance(last_meta, dict)
                    else None,
                },
                "calls": [_call_payload(record) for record in case_records],
                "context_diff": None,
                "context_diffs": [],
                "assertions": [to_jsonable(assertion) for assertion in assertions_tuple],
                "replay": None,
                "artifact_dir": str(case_dir),
                "experiment": None,
                "warmup": None,
                "trajectory": None,
                "uncovered": sorted(
                    {
                        f"{judge_result.variant}:{item}"
                        for judge_result in judges
                        for item in judge_result.uncovered
                    }
                ),
                "repeat_index": repeat_index,
                "error": "; ".join(execution_errors) or None,
            }
            case_archives.append(archive)
            (case_dir / "quality-summary.json").write_text(
                json.dumps(
                    to_jsonable(archive["quality"]), ensure_ascii=False, indent=2, sort_keys=True
                )
                + "\n",
                encoding="utf-8",
            )
            (case_dir / CONTEXT_CALLS_FILENAME).write_text(
                "\n".join(
                    json.dumps(_call_payload(record), ensure_ascii=False, sort_keys=True)
                    for record in case_records
                )
                + ("\n" if case_records else ""),
                encoding="utf-8",
            )

    manifest_payload = _manifest_payload(
        options=options,
        dataset=dataset,
        cases=cases,
        repeat=repeat,
        repository_root=options.repository_root,
        artifacts_root=suite_dir,
        budget=controller.limits,
        observed_provider=None,
        suite=manifest,
    )
    aggregates = _aggregate_payload(cases=case_results, calls=all_records)
    config = dict(dataset.quality)
    declared_groups = config.get("comparison_groups", {})
    groups_out: list[dict[str, Any]] = []
    for name in (
        "default",
        "tool_governance_only",
        "new_epoch_only",
        "combined",
        "scheduler",
        "legacy_8char_experimental",
    ):
        spec = declared_groups.get(name, {}) if isinstance(declared_groups, Mapping) else {}
        configured_status = (
            str(spec.get("status", "not_run")) if isinstance(spec, Mapping) else "not_run"
        )
        reason = str(spec.get("reason", "")) if isinstance(spec, Mapping) else ""
        implemented = configured_status == "implemented"
        groups_out.append(
            {
                "group": name,
                "status": "EXECUTED" if implemented else "NOT RUN",
                "reason": reason
                if not implemented
                else "C5 default policy executed offline in this run",
            }
        )
    all_controls = [
        control for archive in case_archives for control in archive["quality"]["negative_controls"]
    ]
    suite_assertions = [
        _assertion(
            "quality.negative_controls.reject_all_faults",
            bool(all_controls) and all(bool(item.get("rejected")) for item in all_controls),
            f"controls={len(all_controls)} "
            f"rejected={sum(1 for c in all_controls if c.get('rejected'))}",
            AssertionKind.CONTRACT,
        ),
        _assertion(
            "quality.cases_executed",
            len(case_results) == len(cases) * repeat,
            f"expected={len(cases) * repeat} recorded={len(case_results)}",
            AssertionKind.CONTRACT,
        ),
    ]
    uncovered = sorted({item for archive in case_archives for item in archive["uncovered"]})
    payload = {
        "schema_version": CONTEXT_REPORT_SCHEMA_VERSION,
        "suite_id": manifest.suite_id,
        "title": manifest.title,
        "profile": profile,
        "mode": "offline",
        "manifest": manifest_payload,
        "cases": case_archives,
        "aggregates": aggregates,
        "aggregates_by_stage": {
            "measurement": aggregates,
            "warmup": _aggregate_payload(cases=(), calls=()),
            "total": aggregates,
        },
        "trajectory": {},
        "suite_assertions": [to_jsonable(assertion) for assertion in suite_assertions],
        "uncovered": uncovered,
        "notes": [
            "OtakuNeko context-quality C5 offline baseline through production "
            "Host/Runtime/ContextBuilder.",
            "The deterministic adaptive proxy reads only actual model-visible ModelRequests; "
            "it is not a real language model.",
            "Real-provider quality, cost, latency, cache savings and free-form answer quality "
            "are NOT RUN and not claimed.",
            "Only the default policy group executed; other comparison groups are reported "
            "NOT RUN until their work packages exist.",
        ],
        "quality_report": {
            "schema": QUALITY_REPORT_SCHEMA,
            "schema_version": "1.0",
            "fixture_version": config.get("fixture_version"),
            "policy_basis": config.get("policy_basis"),
            "comparison_groups": groups_out,
            "negative_controls": {
                "total": len(all_controls),
                "rejected": sum(1 for item in all_controls if item.get("rejected")),
                "wrong_entity": sum(
                    1
                    for item in all_controls
                    if item.get("name") == "wrong_entity" and item.get("rejected")
                ),
                "duplicate_write": sum(
                    1
                    for item in all_controls
                    if item.get("name") == "duplicate_write" and item.get("rejected")
                ),
                "skipped_approval": sum(
                    1
                    for item in all_controls
                    if item.get("name") == "skipped_confirmation" and item.get("rejected")
                ),
            },
            "write_coverage": {
                "enabled_cases": [
                    archive["case_id"]
                    for archive in case_archives
                    if archive["quality"]["write_coverage"]
                ],
                "selection_only_variants": [
                    f"{archive['case_id']}:{v['variant']}"
                    for archive in case_archives
                    for v in archive["quality"]["variants"]
                    if v.get("variant", "").startswith("selection")
                    or "write_tool_not_exposed"
                    in {c.get("name") for c in v.get("status", {}).get("checks", [])}
                ],
                "single_mutation_cases": [
                    archive["case_id"]
                    for archive in case_archives
                    if any(
                        len(v.get("fake_store", {}).get("mutations", [])) == 1
                        for v in archive["quality"]["variants"]
                    )
                ],
            },
            "declared_dataset": {
                "fixture_version": config.get("fixture_version"),
                "policy_basis": config.get("policy_basis"),
            },
        },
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
    return _suite_result(
        manifest=manifest, cases=case_results, repeat=repeat, mode=ExecutionMode.FAKE
    )


__all__ = ["QUALITY_REPORT_SCHEMA", "QualityExecutionError", "run_quality_suite"]
