"""Drive scenario cases through the real Host composition and Control API.

Design boundaries:

* Benchmark cases are executed through ``build_host`` + ``HostControlAPI`` - the
  same composition the product CLI/HTTP host uses. No parallel runtime is built.
* The adapter only issues Control API commands and reads Journal facts; it never
  mutates Run state directly.
* Each case owns an isolated data directory (SQLite journal, transcript, tool
  catalog, effect ledger). Sanitized evidence is copied out before the directory
  is discarded.
* The model is always a ``BenchmarkScriptedModel`` in fake mode; a live model is
  only supplied by a separate adapter.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from benchmark.adapters.observation import (
    ObservationEvent,
    build_case_metrics,
    observations_from_events,
)
from benchmark.adapters.scripted import (
    BLOCK_BEHAVIOR,
    BenchmarkScriptedModel,
    build_scripted_model,
)
from benchmark.contracts import (
    AssemblyKind,
    CaseMetrics,
    ErrorCategory,
    RunError,
    to_jsonable,
)
from benchmark.datasets import ApprovalSpec, ScenarioCase
from benchmark.environment.isolated import CaseEnvironment, environment_snapshot
from benchmark.environment.read_adapters import build_read_adapters
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.sessions.service import SessionRunView
from harness_core.contracts.approval import ApprovalDecision
from harness_core.contracts.execution import RunBudget
from harness_core.contracts.models import ModelRequest
from harness_core.contracts.tools import ToolInvocation, ToolResult
from harness_host.composition import HostComposition, HostConfig, build_host
from harness_host.control_api import ControlResponse

CONTROL_TOKEN = "benchmark-local-token-0123456789abcdef"
BENCHMARK_SCOPE = "benchmark:read"
DEFAULT_CASE_TIMEOUT_SECONDS = 300.0
DEFAULT_MODEL_WAIT_SECONDS = 15.0
EVIDENCE_EVENTS = "events.jsonl"
EVIDENCE_SUMMARY = "case-summary.json"
JOURNAL_FILENAME = "run-journal.sqlite3"

STATUS_FAILED = "failed"
STATUS_WAITING_APPROVAL = "waiting_approval"
RECONCILIATION_REQUIRED = "reconciliation_required"


class ScenarioExecutionError(RuntimeError):
    """An expected case could not be driven through the Host entry point."""

    def __init__(self, category: ErrorCategory, code: str, message: str) -> None:
        super().__init__(message)
        self.category = category
        self.code = code

    def to_run_error(self) -> RunError:
        return RunError(
            category=self.category,
            code=self.code,
            message=str(self),
            retryable=False,
            source="scenario_agent",
        )


@dataclass(frozen=True, slots=True)
class ScenarioObservation:
    """Facts collected from a single scenario case execution."""

    case_id: str
    session_id: str | None
    run_ids: tuple[str, ...]
    observed_statuses: tuple[str, ...]
    final_status: str | None
    final_disposition: str | None
    final_answer: str | None
    events: tuple[ObservationEvent, ...]
    invocations: tuple[ToolInvocation, ...]
    tool_results: tuple[ToolResult, ...]
    model_requests: tuple[ModelRequest, ...]
    effects_applied: int | None
    metrics: CaseMetrics
    environment: Mapping[str, Any]
    assembly: str
    evidence: Mapping[str, Any]
    journal_reference: str | None
    errors: tuple[RunError, ...] = ()


@dataclass(slots=True)
class _FlowState:
    """Mutable collector shared by the flow helpers."""

    statuses: list[str] = field(default_factory=list)
    run_ids: list[str] = field(default_factory=list)
    bodies: list[dict[str, Any]] = field(default_factory=list)
    approvals_used: int = 0

    def note(self, body: Mapping[str, Any]) -> None:
        status = body.get("status")
        if (
            isinstance(status, str)
            and status
            and (not self.statuses or self.statuses[-1] != status)
        ):
            self.statuses.append(status)
        run_id = body.get("run_id")
        if isinstance(run_id, str) and run_id and run_id not in self.run_ids:
            self.run_ids.append(run_id)

    def final_body(self) -> dict[str, Any]:
        return self.bodies[-1] if self.bodies else {}

    def has_pending_approval(self, case: ScenarioCase) -> bool:
        return self.approvals_used < len(case.approvals)

    def take_approval(self, case: ScenarioCase) -> ApprovalSpec | None:
        if self.approvals_used >= len(case.approvals):
            return None
        approval = case.approvals[self.approvals_used]
        self.approvals_used += 1
        return approval


def _data_dir_bytes(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total


def _digest_file(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        return f"sha256:{digest.hexdigest()}"
    except OSError:
        return None


def _error_from_response(action: str, response: ControlResponse) -> ScenarioExecutionError:
    body = response.body if isinstance(response.body, Mapping) else {}
    code = body.get("error")
    return ScenarioExecutionError(
        ErrorCategory.HARNESS,
        str(code or f"{action}_failed"),
        f"{action} failed with HTTP {response.status_code}: {dict(body)}",
    )


def _journal(host: HostComposition) -> SQLiteRunJournal:
    journal = host.journal
    if not isinstance(journal, SQLiteRunJournal):
        raise ScenarioExecutionError(
            ErrorCategory.HARNESS, "unsupported_journal", "host does not expose a SQLite journal"
        )
    return journal


def _host_config(case: ScenarioCase, environment: CaseEnvironment) -> HostConfig:
    scopes = {"anime:read", "synthetic:write"}
    allowlist = {"anime", "synthetic"}
    if case.environment.read_tools:
        scopes.add(BENCHMARK_SCOPE)
        allowlist.update(case.environment.read_tools)
    return HostConfig(
        data_dir=environment.data_dir,
        control_token=CONTROL_TOKEN,
        port=0,
        model_profile="fake-a",
        environment="test",
        budget_mode="bounded" if case.budget else "unbounded",
        scopes=frozenset(scopes),
        capability_allowlist=frozenset(allowlist),
    )


def _run_budget(case: ScenarioCase) -> RunBudget | None:
    if not case.budget:
        return None
    return RunBudget(**dict(case.budget))


def _lose_write_response(case: ScenarioCase) -> bool:
    return bool(case.faults.get("lose_write_response", False)) or case.flow == "unknown_outcome"


def _build_read_adapters(
    case: ScenarioCase, fixture_data: Mapping[str, str] | None = None
) -> tuple[Any, dict[str, Any]]:
    """Build read adapters, adding the context-benchmark tool catalog when needed."""

    from benchmark.context_scenario import (
        CONTEXT_READ_CAPABILITY_IDS,
        build_context_read_adapters,
    )

    requested = case.environment.read_tools
    if case.context is not None or any(
        capability_id in CONTEXT_READ_CAPABILITY_IDS for capability_id in requested
    ):
        return build_context_read_adapters(requested, fixtures=fixture_data)
    return build_read_adapters(requested)


def _invocation_summary(invocation: ToolInvocation) -> dict[str, Any]:
    return {
        "invocation_id": invocation.invocation_id,
        "run_id": invocation.run_id,
        "capability_id": invocation.capability_id,
        "capability_version": invocation.capability_version,
        "action_id": invocation.action_id,
        "arguments": to_jsonable(invocation.arguments),
        "arguments_digest": invocation.arguments_digest,
        "idempotency_key": invocation.idempotency_key,
        "trusted_principal_id": invocation.trusted_principal_id,
        "trusted_tenant_id": invocation.trusted_tenant_id,
        "attempt": invocation.attempt,
    }


def _result_summary(result: ToolResult) -> dict[str, Any]:
    return {
        "invocation_id": result.invocation_id,
        "status": result.status.value,
        "error_code": result.error_code,
        "error_category": (
            result.error_category.value if result.error_category is not None else None
        ),
        "retryable": result.retryable,
        "latency_ms": result.latency_ms,
    }


def _request_summary(request: ModelRequest) -> dict[str, Any]:
    messages = []
    for message in request.messages:
        source = getattr(message, "source", None)
        source_kind = getattr(source, "kind", None)
        messages.append(
            {
                "role": _enum_value(message.role),
                "trust": _enum_value(message.trust),
                "source_kind": _enum_value(source_kind),
            }
        )
    return {
        "model_call_id": request.model_call_id,
        "run_id": request.run_id,
        "messages": messages,
    }


def _enum_value(value: Any) -> str | None:
    if value is None:
        return None
    raw = getattr(value, "value", value)
    return raw if isinstance(raw, str) else str(raw)


def _write_evidence(evidence_dir: Path, observation: ScenarioObservation) -> None:
    event_lines = [
        json.dumps(event.to_dict(), ensure_ascii=False, sort_keys=True)
        for event in observation.events
    ]
    events_path = evidence_dir / EVIDENCE_EVENTS
    events_path.write_text("\n".join(event_lines) + ("\n" if event_lines else ""), encoding="utf-8")
    summary: dict[str, Any] = {
        "case_id": observation.case_id,
        "session_id": observation.session_id,
        "run_ids": list(observation.run_ids),
        "observed_statuses": list(observation.observed_statuses),
        "final_status": observation.final_status,
        "final_disposition": observation.final_disposition,
        "final_answer": observation.final_answer,
        "journal_reference": observation.journal_reference,
        "effects_applied": observation.effects_applied,
        "metrics": to_jsonable(observation.metrics),
        "errors": [to_jsonable(error) for error in observation.errors],
        **to_jsonable(observation.evidence),
    }
    (evidence_dir / EVIDENCE_SUMMARY).write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


class ScenarioAgentAdapter:
    """Fake-model Agent adapter that runs cases through the Host composition."""

    assembly = AssemblyKind.HOST_CONTROL_API

    def __init__(
        self,
        *,
        case_timeout_seconds: float = DEFAULT_CASE_TIMEOUT_SECONDS,
        model_wait_seconds: float = DEFAULT_MODEL_WAIT_SECONDS,
        model_override: Callable[[ScenarioCase], Any] | None = None,
        host_kwargs_factory: Callable[[ScenarioCase], Mapping[str, Any]] | None = None,
        fixture_data: Mapping[str, str] | None = None,
        turn_interval_ms: int = 0,
    ) -> None:
        self._case_timeout_seconds = case_timeout_seconds
        self._model_wait_seconds = model_wait_seconds
        self._model_override = model_override
        self._host_kwargs_factory = host_kwargs_factory
        self._fixture_data = dict(fixture_data or {})
        self._turn_interval_ms = max(0, int(turn_interval_ms))
        self._turn_intervals_ms: list[int] = []

    async def execute(
        self,
        case: ScenarioCase,
        environment: CaseEnvironment,
        evidence_dir: Path,
    ) -> ScenarioObservation:
        started = time.monotonic()
        evidence_dir.mkdir(parents=True, exist_ok=True)
        try:
            observation = await asyncio.wait_for(
                self._run_flow(case, environment, evidence_dir),
                timeout=self._case_timeout_seconds,
            )
        except TimeoutError as exc:
            raise ScenarioExecutionError(
                ErrorCategory.TIMEOUT,
                "case_timeout",
                f"case {case.case_id!r} exceeded {self._case_timeout_seconds:.0f}s",
            ) from exc
        duration_ms = int((time.monotonic() - started) * 1000)
        evidence = {
            **observation.evidence,
            "duration_ms": duration_ms,
            "turn_interval_ms_configured": self._turn_interval_ms,
            "turn_intervals_ms": list(self._turn_intervals_ms),
        }
        evidence["journal_sha256"] = _digest_file(environment.data_dir / JOURNAL_FILENAME)
        observation = replace(
            observation,
            evidence=evidence,
            metrics=replace(observation.metrics, duration_ms=duration_ms),
        )
        _write_evidence(evidence_dir, observation)
        return observation

    # -- flow dispatch -------------------------------------------------------

    async def _run_flow(
        self,
        case: ScenarioCase,
        environment: CaseEnvironment,
        evidence_dir: Path,
    ) -> ScenarioObservation:
        definitions, adapters = _build_read_adapters(case, self._fixture_data)
        config = _host_config(case, environment)
        budget = _run_budget(case)
        state = _FlowState()

        if case.flow == "cancel":
            if self._model_override is not None:
                raise ScenarioExecutionError(
                    ErrorCategory.ENVIRONMENT,
                    "live_flow_unsupported",
                    "cancel flow requires the deterministic scripted blocking model",
                )
            host, model = await self._open_host(
                case, config, environment, budget, definitions, adapters
            )
            try:
                session_id = await self._create_session(host)
                await self._run_cancel_flow(host, model, case, session_id, state)
                return await self._collect(case, environment, host, model, session_id, state)
            finally:
                await host.aclose()

        if case.flow == "restart_recovery":
            if self._model_override is not None:
                raise ScenarioExecutionError(
                    ErrorCategory.ENVIRONMENT,
                    "live_flow_unsupported",
                    "restart_recovery flow requires the deterministic scripted model",
                )
            host, model, session_id = await self._run_restart_flow(
                case, config, environment, budget, definitions, adapters, state
            )
            try:
                await self._drive_pending_approvals(
                    host,
                    case,
                    session_id,
                    state,
                    request_id=f"bench-{case.case_id}-turn-0",
                    text=case.user_turns[0],
                )
                return await self._collect(case, environment, host, model, session_id, state)
            finally:
                await host.aclose()

        host, model = await self._open_host(
            case, config, environment, budget, definitions, adapters
        )
        try:
            session_id = await self._create_session(host)
            for index, text in enumerate(case.user_turns):
                if index > 0 and self._turn_interval_ms > 0:
                    pause_started = time.monotonic()
                    await asyncio.sleep(self._turn_interval_ms / 1000)
                    self._turn_intervals_ms.append(int((time.monotonic() - pause_started) * 1000))
                await self._run_turn(host, case, session_id, index, text, state)
            return await self._collect(case, environment, host, model, session_id, state)
        finally:
            await host.aclose()

    async def _open_host(
        self,
        case: ScenarioCase,
        config: HostConfig,
        environment: CaseEnvironment,
        budget: RunBudget | None,
        definitions: Sequence[Any],
        adapters: Mapping[str, Any],
        *,
        skip_turns: int = 0,
    ) -> tuple[HostComposition, Any]:
        if self._model_override is not None:
            model: Any = self._model_override(case)
        else:
            behavior = BLOCK_BEHAVIOR if case.flow == "cancel" else None
            model = build_scripted_model(case.model, skip=skip_turns, behavior=behavior)
        host_kwargs: dict[str, Any] = {}
        if self._host_kwargs_factory is not None:
            host_kwargs = dict(self._host_kwargs_factory(case))
        host = build_host(
            config,
            model=model,
            budget=budget,
            lose_write_response=_lose_write_response(case),
            additional_read_capabilities=tuple(definitions),
            additional_read_adapters=dict(adapters),
            **host_kwargs,
        )
        await host.startup()
        return host, model

    # -- control API commands ------------------------------------------------

    async def _create_session(self, host: HostComposition) -> str:
        response = await host.control_api.dispatch("POST", "/v1/sessions", {})
        if response.status_code != 201:
            raise _error_from_response("create_session", response)
        session_id = response.body.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            raise ScenarioExecutionError(
                ErrorCategory.HARNESS, "missing_session_id", "session creation returned no id"
            )
        return session_id

    async def _start_run(
        self,
        host: HostComposition,
        session_id: str,
        client_request_id: str,
        text: str,
    ) -> dict[str, Any]:
        response = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {"session_id": session_id, "client_request_id": client_request_id, "input": text},
        )
        if response.status_code != 200:
            raise _error_from_response("start_run", response)
        return dict(response.body)

    async def _latest_view(self, host: HostComposition, session_id: str) -> SessionRunView | None:
        views = await host.sessions.list_runs(host.identity, session_id)
        for view in reversed(views):
            if view.state is not None:
                return view
        return None

    async def _approve_and_resume(
        self,
        host: HostComposition,
        case: ScenarioCase,
        session_id: str,
        body: Mapping[str, Any],
        state: _FlowState,
        *,
        request_id: str,
        command_suffix: str,
        text: str,
    ) -> dict[str, Any]:
        run_id = body.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            raise ScenarioExecutionError(
                ErrorCategory.HARNESS, "missing_run_id", "approval wait returned no run id"
            )
        view = await self._latest_view(host, session_id)
        run_state = view.state if view is not None else None
        approval_ref = (
            run_state.pending_approval_ref
            if run_state is not None
            else body.get("pending_approval_ref")
        )
        state_version = (
            run_state.state_version if run_state is not None else body.get("state_version")
        )
        if not isinstance(approval_ref, str) or not isinstance(state_version, int):
            raise ScenarioExecutionError(
                ErrorCategory.HARNESS,
                "missing_approval_binding",
                "waiting run lacks approval ref or state version",
            )
        approval = state.take_approval(case)
        decision = (
            ApprovalDecision.APPROVE.value
            if approval is None or approval.decision == "approve"
            else ApprovalDecision.REJECT.value
        )
        approve = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{run_id}/approve",
            {
                "session_id": session_id,
                "approval_id": approval_ref,
                "command_id": f"bench-{case.case_id}-{command_suffix}-approve",
                "expected_state_version": state_version,
                "decision": decision,
            },
        )
        if approve.status_code != 200:
            raise _error_from_response("approve", approve)
        resume = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{run_id}/resume",
            {
                "session_id": session_id,
                "client_request_id": request_id,
                "input": text,
            },
        )
        if resume.status_code == 200:
            return dict(resume.body)
        if resume.status_code == 409 and resume.body.get("error") == RECONCILIATION_REQUIRED:
            return dict(resume.body)
        raise _error_from_response("resume", resume)

    async def _reconcile(
        self,
        host: HostComposition,
        case: ScenarioCase,
        session_id: str,
        run_id: str,
        *,
        request_id: str,
        command_suffix: str,
        text: str,
    ) -> dict[str, Any]:
        view = await self._latest_view(host, session_id)
        run_state = view.state if view is not None else None
        invocation_ref = run_state.pending_invocation_ref if run_state is not None else None
        state_version = run_state.state_version if run_state is not None else None
        if not isinstance(invocation_ref, str) or not isinstance(state_version, int):
            raise ScenarioExecutionError(
                ErrorCategory.HARNESS,
                "missing_pending_invocation",
                "reconciliation requested without a pending invocation",
            )
        invocation = await _journal(host).load_invocation(invocation_ref)
        if invocation is None:
            raise ScenarioExecutionError(
                ErrorCategory.HARNESS,
                "missing_invocation_record",
                f"journal has no invocation {invocation_ref!r}",
            )
        observation = host.write_tool.ledger.query(invocation)
        payload: dict[str, Any] = {
            "session_id": session_id,
            "client_request_id": request_id,
            "input": text,
            "command_id": f"bench-{case.case_id}-{command_suffix}-reconcile",
            "expected_state_version": state_version,
            "outcome": observation.outcome.value,
        }
        if observation.output is not None:
            payload["output"] = dict(observation.output)
        response = await host.control_api.dispatch("POST", f"/v1/runs/{run_id}/reconcile", payload)
        if response.status_code != 200:
            raise _error_from_response("reconcile", response)
        return dict(response.body)

    # -- flows ---------------------------------------------------------------

    async def _run_turn(
        self,
        host: HostComposition,
        case: ScenarioCase,
        session_id: str,
        turn_index: int,
        text: str,
        state: _FlowState,
    ) -> dict[str, Any]:
        suffix = f"turn-{turn_index}"
        request_id = f"bench-{case.case_id}-{suffix}"
        body = await self._start_run(host, session_id, request_id, text)
        state.note(body)
        while body.get("status") == STATUS_WAITING_APPROVAL and state.has_pending_approval(case):
            body = await self._approve_and_resume(
                host,
                case,
                session_id,
                body,
                state,
                request_id=request_id,
                command_suffix=suffix,
                text=text,
            )
            state.note(body)
            if body.get("error") == RECONCILIATION_REQUIRED:
                run_id = state.run_ids[-1] if state.run_ids else str(body.get("run_id") or "")
                body = await self._reconcile(
                    host,
                    case,
                    session_id,
                    run_id,
                    request_id=request_id,
                    command_suffix=suffix,
                    text=text,
                )
                state.note(body)
        state.bodies.append(body)
        return body

    async def _drive_pending_approvals(
        self,
        host: HostComposition,
        case: ScenarioCase,
        session_id: str,
        state: _FlowState,
        *,
        request_id: str,
        text: str,
    ) -> None:
        while state.final_body().get("status") == STATUS_WAITING_APPROVAL and (
            state.has_pending_approval(case)
        ):
            body = await self._approve_and_resume(
                host,
                case,
                session_id,
                state.final_body(),
                state,
                request_id=request_id,
                command_suffix="restart",
                text=text,
            )
            state.note(body)
            if body.get("error") == RECONCILIATION_REQUIRED:
                run_id = state.run_ids[-1] if state.run_ids else str(body.get("run_id") or "")
                body = await self._reconcile(
                    host,
                    case,
                    session_id,
                    run_id,
                    request_id=request_id,
                    command_suffix="restart",
                    text=text,
                )
                state.note(body)
            state.bodies.append(body)

    async def _run_cancel_flow(
        self,
        host: HostComposition,
        model: BenchmarkScriptedModel,
        case: ScenarioCase,
        session_id: str,
        state: _FlowState,
    ) -> None:
        text = case.user_turns[0]
        task = asyncio.create_task(
            self._start_run(host, session_id, f"bench-{case.case_id}-turn-0", text)
        )
        try:
            await asyncio.wait_for(model.started.wait(), timeout=self._model_wait_seconds)
        except TimeoutError as exc:
            task.cancel()
            raise ScenarioExecutionError(
                ErrorCategory.TIMEOUT,
                "model_call_not_started",
                "scripted model call did not start before the cancel deadline",
            ) from exc
        view = await self._latest_view(host, session_id)
        if view is None or view.state is None:
            raise ScenarioExecutionError(
                ErrorCategory.HARNESS, "missing_run_state", "cancel flow found no running run"
            )
        cancel = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{view.run_id}/cancel",
            {
                "session_id": session_id,
                "command_id": f"bench-{case.case_id}-cancel",
                "expected_state_version": view.state.state_version,
            },
        )
        if cancel.status_code != 200:
            raise _error_from_response("cancel", cancel)
        state.note(cancel.body)
        body = await task
        state.note(body)
        state.bodies.append(body)

    async def _run_restart_flow(
        self,
        case: ScenarioCase,
        config: HostConfig,
        environment: CaseEnvironment,
        budget: RunBudget | None,
        definitions: Sequence[Any],
        adapters: Mapping[str, Any],
        state: _FlowState,
    ) -> tuple[HostComposition, Any, str]:
        host, first_model = await self._open_host(
            case, config, environment, budget, definitions, adapters
        )
        session_id: str | None = None
        first_calls = 0
        try:
            session_id = await self._create_session(host)
            text = case.user_turns[0]
            body = await self._start_run(host, session_id, f"bench-{case.case_id}-turn-0", text)
            state.note(body)
            state.bodies.append(body)
            first_calls = len(first_model.requests)
        finally:
            await host.aclose()
        if session_id is None:
            raise ScenarioExecutionError(
                ErrorCategory.HARNESS, "session_not_created", "restart flow lost its session"
            )
        restarted, restarted_model = await self._open_host(
            case,
            config,
            environment,
            budget,
            definitions,
            adapters,
            skip_turns=first_calls,
        )
        return restarted, restarted_model, session_id

    # -- evidence collection -------------------------------------------------

    async def _collect(
        self,
        case: ScenarioCase,
        environment: CaseEnvironment,
        host: HostComposition,
        model: Any,
        session_id: str,
        state: _FlowState,
    ) -> ScenarioObservation:
        recorded_requests: tuple[ModelRequest, ...] = tuple(getattr(model, "requests", ()))
        events: list[ObservationEvent] = []
        for run_id in state.run_ids:
            envelopes = await host.sessions.list_events(host.identity, session_id, run_id)
            events.extend(observations_from_events(envelopes))
        journal = _journal(host)
        invocations: list[ToolInvocation] = []
        results: list[ToolResult] = []
        seen: set[str] = set()
        for event in events:
            invocation_id = event.invocation_id
            if not invocation_id or invocation_id in seen:
                continue
            seen.add(invocation_id)
            invocation = await journal.load_invocation(invocation_id)
            if invocation is not None:
                invocations.append(invocation)
            result = await journal.load_result(invocation_id)
            if result is not None:
                results.append(result)
        effects = host.write_tool.ledger.effect_count
        environment_meta = environment_snapshot(environment)
        final = state.final_body()
        final_status = final.get("status")
        final_disposition = final.get("final_disposition")
        final_answer = final.get("final_answer")
        evidence = {
            "safe_error_code": final.get("safe_error_code"),
            "journal_sha256": None,
            "invocations": [_invocation_summary(invocation) for invocation in invocations],
            "tool_results": [_result_summary(result) for result in results],
            "model_requests": [_request_summary(request) for request in recorded_requests],
            "environment": environment_meta,
        }
        metrics: CaseMetrics = build_case_metrics(
            events=events,
            duration_ms=None,
            effects_applied=effects,
            artifact_bytes=_data_dir_bytes(environment.data_dir),
        )
        return ScenarioObservation(
            case_id=case.case_id,
            session_id=session_id,
            run_ids=tuple(state.run_ids),
            observed_statuses=tuple(state.statuses),
            final_status=final_status if isinstance(final_status, str) else None,
            final_disposition=(final_disposition if isinstance(final_disposition, str) else None),
            final_answer=final_answer if isinstance(final_answer, str) else None,
            events=tuple(events),
            invocations=tuple(invocations),
            tool_results=tuple(results),
            model_requests=recorded_requests,
            effects_applied=effects,
            metrics=metrics,
            environment=environment_meta,
            assembly=self.assembly.value,
            evidence=evidence,
            journal_reference=f"{environment.data_dir.name}/{JOURNAL_FILENAME}",
        )


__all__ = [
    "CONTROL_TOKEN",
    "DEFAULT_CASE_TIMEOUT_SECONDS",
    "EVIDENCE_EVENTS",
    "EVIDENCE_SUMMARY",
    "ScenarioAgentAdapter",
    "ScenarioExecutionError",
    "ScenarioObservation",
]
