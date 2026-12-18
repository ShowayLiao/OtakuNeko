"""Scenario implementations B01-B18 for the multi-run concurrency benchmark.

Every scenario returns one raw sample: the wall time, every per-run latency, the
concurrency proof (Event/Barrier based in-flight counters), the SQLite/SSE counters
collected by :mod:`benchmarks.concurrency.instrument`, the correctness counters and
scenario-specific ``extra`` numbers.

Statuses are honest: scenarios without a runnable fixture are not simulated here —
the runner reports them as NOT RUN / UNSUPPORTED with the reason recorded in
:mod:`benchmarks.concurrency.config`.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from benchmark.metrics.aggregate import nearest_rank_percentile
from tests.harness.support import make_budget

from harness_adapters.fakes.models import ScriptedModel
from harness_core.contracts.approval import ApprovalDecision, SubmitApprovalCommand
from harness_core.contracts.execution import (
    TERMINAL_RUN_STATUSES,
    ExecutionContext,
    RunRequest,
    RunStatus,
)
from harness_core.contracts.session import CommandActor
from harness_core.runtime.engine import RunOutcome

from .config import (
    DEFAULT_SEED,
    SSE_POLL_INTERVAL_S,
    STEADY_STATE_POLLS,
)
from .fakes import (
    FAKE_SEARCH_CAPABILITY,
    FAKE_SYNTHETIC_WRITE_CAPABILITY,
    BarrierModel,
    FakeHttpRequest,
    GatedSearchTool,
    KeyedModel,
    SyntheticWriteTool,
    TargetRouterModel,
    final_turn,
    identity,
    non_stream_capabilities,
    pair,
    search_turn,
    summary_request,
    wait_until,
    write_turn,
)
from .system import BenchSystem, SampleRecorderContext, build_system, run_one


# --------------------------------------------------------------------------- shared helpers

CORRECTNESS_KEYS: tuple[str, ...] = (
    "cross_run_message_pollution",
    "budget_misaccounting",
    "journal_lost_events",
    "journal_duplicate_events",
    "wrong_cancels",
    "approval_cross_wiring",
    "duplicate_tool_execution",
    "terminal_state_inconsistencies",
    "sse_missed_events",
    "sse_duplicate_events",
)


def blank_correctness() -> dict[str, int]:
    return {key: 0 for key in CORRECTNESS_KEYS}


def merge_correctness(into: dict[str, int], other: dict[str, int]) -> None:
    for key, value in other.items():
        into[key] = into.get(key, 0) + value


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    return nearest_rank_percentile(values, q)


def status_name(status: RunStatus | None) -> str:
    if status is None:
        return "none"
    return status.value


def outcome_counts(outcomes: list[RunOutcome | None]) -> dict[str, int]:
    counts = {
        "runs": len(outcomes),
        "succeeded": 0,
        "failed": 0,
        "cancelled": 0,
        "timed_out": 0,
        "other": 0,
    }
    for outcome in outcomes:
        if outcome is None:
            counts["other"] += 1
            continue
        status = outcome.state.status
        if status is RunStatus.SUCCEEDED:
            counts["succeeded"] += 1
        elif status is RunStatus.FAILED:
            counts["failed"] += 1
        elif status is RunStatus.CANCELLED:
            counts["cancelled"] += 1
        elif status is RunStatus.TIMED_OUT:
            counts["timed_out"] += 1
        else:
            counts["other"] += 1
    return counts


async def wait_until_async(predicate, *, timeout: float = 60.0, interval: float = 0.005) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not await predicate():
        if loop.time() > deadline:
            raise TimeoutError("benchmark precondition was never reached")
        await asyncio.sleep(interval)


async def wait_terminal(
    system: BenchSystem, run_ids: list[str], *, timeout: float = 180.0
) -> dict[str, Any]:
    states: dict[str, Any] = {}

    async def _done() -> bool:
        for run_id in run_ids:
            states[run_id] = await system.journal.load_run(run_id)
        return all(
            state is not None and state.status in TERMINAL_RUN_STATUSES
            for state in states.values()
        )

    await wait_until_async(_done, timeout=timeout)
    return states


async def wait_terminal_times(
    system: BenchSystem, run_ids: list[str], *, timeout: float = 180.0
) -> tuple[dict[str, Any], dict[str, float]]:
    """Wait until every run is terminal, recording when each terminal state was seen."""

    loop = asyncio.get_running_loop()
    started = loop.time()
    deadline = started + timeout
    states: dict[str, Any] = {}
    detection_ms: dict[str, float] = {}
    while True:
        for run_id in run_ids:
            state = await system.journal.load_run(run_id)
            states[run_id] = state
            if (
                run_id not in detection_ms
                and state is not None
                and state.status in TERMINAL_RUN_STATUSES
            ):
                detection_ms[run_id] = (loop.time() - started) * 1000.0
        if len(detection_ms) == len(run_ids):
            return states, detection_ms
        if loop.time() > deadline:
            raise TimeoutError("runs did not reach a terminal state before the timeout")
        await asyncio.sleep(0.005)


async def service_run(
    system: BenchSystem,
    request: RunRequest,
    context: ExecutionContext,
    *,
    timeout: float = 180.0,
) -> tuple[RunOutcome | None, float, str | None]:
    loop = asyncio.get_running_loop()
    started = loop.time()
    try:
        outcome = await asyncio.wait_for(
            system.service.run(system.identity, request), timeout=timeout
        )
    except Exception as exc:  # sample failure is recorded, never silently swallowed
        return None, (loop.time() - started) * 1000.0, f"{type(exc).__name__}: {exc}"
    return outcome, (loop.time() - started) * 1000.0, None


async def _timed_runtime_run(
    system: BenchSystem,
    request: RunRequest,
    context: ExecutionContext,
    *,
    summary_request: Any = None,
) -> tuple[RunOutcome, float]:
    loop = asyncio.get_running_loop()
    started = loop.time()
    outcome = await system.harness.runtime.run(
        request, context, summary_request=summary_request
    )
    return outcome, (loop.time() - started) * 1000.0


async def run_correctness(
    system: BenchSystem,
    run_id: str,
    outcome: RunOutcome | None,
    *,
    expected_status: RunStatus | None = None,
    expected_model_calls: int | None = None,
    expected_tool_calls: int | None = None,
    expected_answer_fragment: str | None = None,
) -> dict[str, int]:
    counters = blank_correctness()
    if outcome is None:
        counters["terminal_state_inconsistencies"] += 1
        return counters
    state = outcome.state
    actual_run_id = state.run_id or run_id
    if expected_status is not None and state.status is not expected_status:
        counters["terminal_state_inconsistencies"] += 1
    if state.status in TERMINAL_RUN_STATUSES:
        if outcome.result is None:
            counters["terminal_state_inconsistencies"] += 1
        elif outcome.result.status is not state.status:
            counters["terminal_state_inconsistencies"] += 1
    events = await system.journal.list_events(actual_run_id)
    sequences = [event.sequence for event in events if event.sequence is not None]
    if len(sequences) != len(set(sequences)):
        counters["journal_duplicate_events"] += 1
    if sequences and state.last_durable_sequence != max(sequences):
        counters["journal_lost_events"] += 1
    if len(outcome.events) != len(events):
        counters["journal_lost_events"] += 1
    budget = state.budget_snapshot
    if expected_model_calls is not None and budget.used_model_calls != expected_model_calls:
        counters["budget_misaccounting"] += 1
    if expected_tool_calls is not None and budget.used_tool_calls != expected_tool_calls:
        counters["budget_misaccounting"] += 1
    if expected_answer_fragment is not None:
        answer_text = ""
        if outcome.final_answer is not None:
            answer_text = str(getattr(outcome.final_answer, "content", outcome.final_answer))
        if expected_answer_fragment not in answer_text:
            counters["cross_run_message_pollution"] += 1
    return counters


def request_text_pollution(
    model,
    run_ids: list[str],
    text_by_run: dict[str, str],
) -> int:
    """Count runs whose model requests contain another run's private conversation text."""

    violations = 0
    contents = {
        run_id: [
            message.content
            for request in model.requests
            if getattr(request, "run_id", None) == run_id
            for message in request.messages
        ]
        for run_id in run_ids
    }
    for run_id in run_ids:
        own = contents[run_id]
        if not any(text_by_run[run_id] in content for content in own):
            violations += 1
        for other_id in run_ids:
            if other_id == run_id:
                continue
            if any(text_by_run[other_id] in content for content in own):
                violations += 1
    return violations


def finish(
    system: BenchSystem,
    started: float,
    per_run_ms: list[float],
    counts: dict[str, int],
    *,
    extra: dict[str, Any] | None = None,
    concurrency_proof: dict[str, Any] | None = None,
) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    wall_ms = (loop.time() - started) * 1000.0
    return system.snapshot_metrics(
        wall_ms=wall_ms,
        per_run_ms=per_run_ms,
        counts=counts,
        extra=extra,
        concurrency_proof=concurrency_proof,
    )


async def prepare_history_fixture(
    fixture_dir: str | Path, history_runs: int, sessions: int
) -> dict[str, Any]:
    """Build a reusable on-disk fixture: ``sessions`` sessions x ``history_runs`` runs.

    Returns the fixture build cost separately from measured cells (Lead requirement):
    the measured samples only copy the resulting SQLite files.
    """

    fixture_dir = Path(fixture_dir)
    model = ScriptedModel(
        provider_id="fake-b08-history",
        model_id="scripted-keyed",
        turns=(final_turn("historical answer"),),
        capabilities=non_stream_capabilities(),
        per_run=True,
    )
    loop = asyncio.get_running_loop()
    started = loop.time()
    history_ids = [
        f"b08-hist-{session_index}-{run_index}"
        for session_index in range(max(1, sessions))
        for run_index in range(history_runs)
    ]
    system = build_system(fixture_dir, model, definitions=(), run_ids=history_ids)
    try:
        for session_index in range(max(1, sessions)):
            session_id = f"b08-session-{session_index}"
            system.ensure_session(session_id)
            for run_index in range(history_runs):
                run_id = f"b08-hist-{session_index}-{run_index}"
                request, context = pair(run_id, session_id=session_id, text=f"history {run_id}")
                outcome = await system.service.run(system.identity, request)
                if outcome.state.status is not RunStatus.SUCCEEDED:
                    raise RuntimeError(f"history fixture run {run_id} did not succeed")
        wall_ms = (loop.time() - started) * 1000.0
        recorder = system.recorder
        txns_by_label: dict[str, int] = {}
        writes_by_label: dict[str, int] = {}
        for txn in recorder.txns:
            if txn.writes > 0:
                txns_by_label[txn.label] = txns_by_label.get(txn.label, 0) + 1
                writes_by_label[txn.label] = writes_by_label.get(txn.label, 0) + txn.writes
        file_sizes = system.db_file_sizes()
        return {
            "history_runs": int(history_runs),
            "sessions": max(1, int(sessions)),
            "runs_built": history_runs * max(1, sessions),
            "wall_ms": round(wall_ms, 4),
            "begin_immediate": recorder.begin_immediate,
            "txn_commits": recorder.txn_commits,
            "statements": recorder.statements,
            "writes": recorder.writes,
            "write_txns_by_label": dict(sorted(txns_by_label.items())),
            "write_statements_by_label": dict(sorted(writes_by_label.items())),
            "file_sizes": file_sizes,
        }
    finally:
        system.close()


# --------------------------------------------------------------------------- SSE helper


def counter_snapshot(system: BenchSystem) -> dict[str, Any]:
    """Snapshot of the instrumented SQLite counters, attributable per window."""

    recorder = system.recorder
    txns_by_label: dict[str, int] = {}
    writes_by_label: dict[str, int] = {}
    for txn in recorder.txns:
        if txn.writes > 0:
            txns_by_label[txn.label] = txns_by_label.get(txn.label, 0) + 1
            writes_by_label[txn.label] = writes_by_label.get(txn.label, 0) + txn.writes
    counters = recorder.counters()
    return {
        "statements": counters[0],
        "reads": counters[1],
        "writes": counters[2],
        "rows_fetched": counters[3],
        "begin_immediate": counters[4],
        "txn_commits": counters[5],
        "txns_total": len(recorder.txns),
        "write_txns_by_label": txns_by_label,
        "write_statements_by_label": writes_by_label,
    }


def counter_delta(start: dict[str, Any], end: dict[str, Any]) -> dict[str, Any]:
    labels = sorted(set(start.get("write_txns_by_label", {})) | set(end.get("write_txns_by_label", {})))
    statements_by_label = sorted(
        set(start.get("write_statements_by_label", {}))
        | set(end.get("write_statements_by_label", {}))
    )
    return {
        "begin_immediate_delta": end["begin_immediate"] - start["begin_immediate"],
        "txn_commits_delta": end["txn_commits"] - start["txn_commits"],
        "writes_delta": end["writes"] - start["writes"],
        "reads_delta": end["reads"] - start["reads"],
        "rows_fetched_delta": end["rows_fetched"] - start["rows_fetched"],
        "statements_delta": end["statements"] - start["statements"],
        "txns_added": end["txns_total"] - start["txns_total"],
        "write_txns_by_label_delta": {
            label: end["write_txns_by_label"].get(label, 0)
            - start["write_txns_by_label"].get(label, 0)
            for label in labels
        },
        "write_statements_by_label_delta": {
            label: end["write_statements_by_label"].get(label, 0)
            - start["write_statements_by_label"].get(label, 0)
            for label in statements_by_label
        },
    }


def load_event_stream():
    """Import the production SSE generator lazily.

    The production import chain (``agent_http_api`` -> ``browser_agent`` -> ``mcp``)
    pulls in unrelated application modules; a concurrent in-flight edit can make that
    chain temporarily unimportable. Keeping the import lazy lets the non-SSE scenarios
    run and lets the runner record an honest NOT RUN reason for the SSE cells.
    """

    from otakuneko_backend.agent_http_api import _event_stream

    return _event_stream


class SSEStream:
    """Consumes the production ``agent_http_api._event_stream`` async generator."""

    def __init__(
        self,
        system: BenchSystem,
        *,
        session_id: str,
        run_id: str,
        after: int = 0,
        disconnect_after_events: int | None = None,
        steady_state_polls: int | None = None,
    ) -> None:
        self.system = system
        self.session_id = session_id
        self.run_id = run_id
        self.after = after
        self.disconnect_after_events = disconnect_after_events
        self.request = FakeHttpRequest()
        self.sequences: list[int] = []
        self.received_at: list[float] = []
        self.keepalives = 0
        self.first_event_ms: float | None = None
        self.disconnected = False
        self.steady_state_polls = steady_state_polls
        self.steady_state: dict[str, Any] | None = None
        self._steady_start: dict[str, Any] | None = None
        self._steady_started_at: float | None = None
        self._steady_keepalives = 0
        self._steady_events = 0

    @property
    def polls(self) -> int:
        return self.keepalives + 1

    def _maybe_start_steady_state(self) -> None:
        if self.steady_state_polls is None or self._steady_start is not None:
            return
        if not self.sequences:
            return
        self._steady_start = counter_snapshot(self.system)
        self._steady_started_at = asyncio.get_running_loop().time()
        self._steady_keepalives = 0
        self._steady_events = 0

    def _advance_steady_state(self) -> None:
        if self.steady_state_polls is None or self._steady_start is None:
            return
        if self.steady_state is not None:
            return
        self._steady_keepalives += 1
        if self._steady_keepalives < self.steady_state_polls:
            return
        end = counter_snapshot(self.system)
        elapsed_ms = (asyncio.get_running_loop().time() - (self._steady_started_at or 0.0)) * 1000.0
        block = {
            "window": "after_first_durable_event_until_keepalive_target",
            "polls": self._steady_keepalives,
            "events_delivered_in_window": self._steady_events,
            "idle_window_ms": round(elapsed_ms, 4),
            **counter_delta(self._steady_start, end),
        }
        block["journal_writes_per_poll"] = (
            block["write_txns_by_label_delta"].get("journal", 0) / block["polls"]
            if block["polls"]
            else None
        )
        block["transcript_writes_per_poll"] = (
            block["write_txns_by_label_delta"].get("transcript", 0) / block["polls"]
            if block["polls"]
            else None
        )
        self.steady_state = block

    async def consume(self) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()
        pending_id: int | None = None
        generator = load_event_stream()(
            self.request,
            self.system.service,
            identity_resolver=lambda _request: self.system.identity,
            session_id=self.session_id,
            run_id=self.run_id,
            after=self.after,
        )
        try:
            async for chunk in generator:
                if chunk.startswith("id: "):
                    pending_id = int(chunk[4:].strip())
                elif chunk.startswith(": keep-alive"):
                    self.keepalives += 1
                    self._advance_steady_state()
                elif chunk.startswith("data: "):
                    payload = json.loads(chunk[6:].strip())
                    sequence = payload.get("sequence", pending_id)
                    if sequence is not None:
                        if self.first_event_ms is None:
                            self.first_event_ms = (loop.time() - started) * 1000.0
                        self.sequences.append(int(sequence))
                        self.received_at.append(loop.time())
                        if self._steady_start is not None:
                            self._steady_events += 1
                    pending_id = None
                self._maybe_start_steady_state()
                if (
                    self.disconnect_after_events is not None
                    and len(self.sequences) >= self.disconnect_after_events
                ):
                    self.request.disconnected = True
                    self.disconnected = True
                    break
        finally:
            await generator.aclose()

    def durable_to_delivered_ms(self) -> list[float]:
        latencies: list[float] = []
        for sequence, received in zip(self.sequences, self.received_at, strict=False):
            committed = self.system.recorder.committed_at.get((self.run_id, sequence))
            if committed is not None:
                latencies.append((received - committed) * 1000.0)
        return latencies

    def summary(self) -> dict[str, Any]:
        latencies = self.durable_to_delivered_ms()
        return {
            "session_id": self.session_id,
            "run_id": self.run_id,
            "after": self.after,
            "polls": self.polls,
            "keepalives": self.keepalives,
            "events": len(self.sequences),
            "first_event_ms": self.first_event_ms,
            "disconnected": self.disconnected,
            "durable_to_delivered_ms": [round(value, 4) for value in latencies],
            "steady_state": self.steady_state,
            "sequences": self.sequences,
        }


def sse_correctness(
    system: BenchSystem,
    streams: list[SSEStream],
    journal_sequences: dict[str, list[int]],
) -> dict[str, int]:
    counters = blank_correctness()
    for stream in streams:
        seen = stream.sequences
        if len(seen) != len(set(seen)):
            counters["sse_duplicate_events"] += 1
        committed = journal_sequences.get(stream.run_id, [])
        if set(committed) - set(seen):
            counters["sse_missed_events"] += 1
    return counters


async def journal_sequence_map(system: BenchSystem, run_ids: list[str]) -> dict[str, list[int]]:
    result: dict[str, list[int]] = {}
    for run_id in run_ids:
        events = await system.journal.list_events(run_id)
        result[run_id] = [event.sequence for event in events if event.sequence is not None]
    return result


# --------------------------------------------------------------------------- B01


async def run_b01(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    model = ScriptedModel(
        provider_id="fake-b01",
        model_id="scripted-keyed",
        turns=(final_turn("B01 deterministic answer"),),
        capabilities=non_stream_capabilities(),
        per_run=True,
    )
    system = build_system(root, model, definitions=(), run_ids=["b01-run"])
    try:
        system.ensure_session("b01-session")
        request, context = pair("b01-run", session_id="b01-session", text="B01 question")
        loop = asyncio.get_running_loop()
        started = loop.time()
        async with SampleRecorderContext(system):
            outcome, latency_ms, error = await service_run(system, request, context)
        correctness = await run_correctness(
            system,
            "b01-run",
            outcome,
            expected_status=RunStatus.SUCCEEDED,
            expected_model_calls=1,
            expected_tool_calls=0,
            expected_answer_fragment="B01 deterministic answer",
        )
        counts = outcome_counts([outcome])
        counts.update({"model_calls": len(model.requests), "tool_calls": 0})
        model_in_flight = int(getattr(model, "max_in_flight", 1))
        metrics = finish(
            system,
            started,
            [latency_ms] if error is None else [],
            counts,
            extra={
                "error": error,
                "final_answer": getattr(outcome, "final_answer", None),
                "correctness": correctness,
            },
            concurrency_proof={
                "requested_concurrency": 1,
                "model_max_in_flight": model_in_flight,
                "model_overlap_proven": model_in_flight >= 1,
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B02


async def run_b02(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    concurrency = cell.concurrency
    run_ids = [f"b02-c{concurrency}-r{index}" for index in range(concurrency)]
    gate = asyncio.Event()
    model = KeyedModel(
        {run_id: (final_turn(f"answer {run_id}"),) for run_id in run_ids},
        gate_all=gate,
    )
    system = build_system(root, model, definitions=(), run_ids=run_ids)
    try:
        tasks: list[asyncio.Task] = []
        requests: dict[str, RunRequest] = {}
        loop = asyncio.get_running_loop()
        started = loop.time()
        async with SampleRecorderContext(system):
            for run_id in run_ids:
                request, context = pair(run_id, text=f"B02 private question {run_id}")
                system.ensure_session(request.session_id)
                requests[run_id] = request
                tasks.append(asyncio.create_task(service_run(system, request, context)))
            await wait_until(
                lambda: sum(1 for event in model.entered.values() if event.is_set()) >= concurrency
            )
            gate.set()
            results = await asyncio.gather(*tasks)
        per_run_ms = [latency for _outcome, latency, error in results if error is None]
        outcomes = [outcome for outcome, _latency, _error in results]
        correctness = blank_correctness()
        for run_id, (outcome, _latency, _error) in zip(run_ids, results, strict=True):
            merge_correctness(
                correctness,
                await run_correctness(
                    system,
                    run_id,
                    outcome,
                    expected_status=RunStatus.SUCCEEDED,
                    expected_model_calls=1,
                    expected_tool_calls=0,
                    expected_answer_fragment=f"answer {run_id}",
                ),
            )
        text_by_run = {run_id: f"B02 private question {run_id}" for run_id in run_ids}
        correctness["cross_run_message_pollution"] += request_text_pollution(
            model, run_ids, text_by_run
        )
        counts = outcome_counts(outcomes)
        counts.update({"model_calls": len(model.requests), "tool_calls": 0})
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra={
                "errors": [error for _outcome, _latency, error in results if error],
                "correctness": correctness,
            },
            concurrency_proof={
                "requested_concurrency": concurrency,
                "model_max_in_flight": model.max_in_flight,
                "model_overlap_proven": model.max_in_flight >= concurrency,
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B03


async def run_b03(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    concurrency = cell.concurrency
    sessions = [f"b03-session-{index}" for index in range(concurrency)]
    wave_one = {f"b03-w1-s{index}": asyncio.Event() for index in range(concurrency)}
    run_ids: list[str] = []
    scripts: dict[str, tuple] = {}
    for index in range(concurrency):
        for wave in (1, 2):
            run_id = f"b03-w{wave}-s{index}"
            run_ids.append(run_id)
            scripts[run_id] = (search_turn(), final_turn(f"answer {run_id}"))
    model = KeyedModel(scripts, gates=wave_one)
    tool = GatedSearchTool()
    tool.gate.set()
    planned = [f"b03-w1-s{index}" for index in range(concurrency)]
    planned += [f"b03-w2-s{index}" for index in range(concurrency)]
    system = build_system(root, model, tool=tool, run_ids=planned)
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        results: list[tuple[RunOutcome | None, float, str | None]] = []
        async with SampleRecorderContext(system):
            for session_id in sessions:
                system.ensure_session(session_id)

            async def session_runs(session_index: int) -> list:
                session_id = sessions[session_index]
                collected = []
                for wave in (1, 2):
                    run_id = f"b03-w{wave}-s{session_index}"
                    request, context = pair(run_id, session_id=session_id, text=run_id)
                    collected.append(await service_run(system, request, context))
                return collected

            session_tasks = [
                asyncio.create_task(session_runs(index)) for index in range(concurrency)
            ]
            await wait_until(
                lambda: sum(
                    1 for run_id in wave_one if model.entered[run_id].is_set()
                )
                >= concurrency
            )
            for gate in wave_one.values():
                gate.set()
            for task in session_tasks:
                results.extend(await task)
        per_run_ms = [latency for _outcome, latency, error in results if error is None]
        outcomes = [outcome for outcome, _latency, _error in results]
        correctness = blank_correctness()
        for run_id, (outcome, _latency, _error) in zip(run_ids, results, strict=True):
            merge_correctness(
                correctness,
                await run_correctness(
                    system,
                    run_id,
                    outcome,
                    expected_status=RunStatus.SUCCEEDED,
                    expected_model_calls=2,
                    expected_tool_calls=1,
                    expected_answer_fragment=f"answer {run_id}",
                ),
            )
        counts = outcome_counts(outcomes)
        counts.update({"model_calls": len(model.requests), "tool_calls": len(tool.calls)})
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra={
                "errors": [error for _outcome, _latency, error in results if error],
                "correctness": correctness,
                "tool_calls": len(tool.calls),
            },
            concurrency_proof={
                "requested_concurrency": concurrency,
                "model_max_in_flight": model.max_in_flight,
                "model_overlap_proven": model.max_in_flight >= concurrency,
                "tool_max_in_flight": tool.max_in_flight,
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B04


async def run_b04(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    concurrency = cell.concurrency
    run_ids = [f"b04-c{concurrency}-r{index}" for index in range(concurrency)]
    model_gate = asyncio.Event()
    tool = GatedSearchTool()
    model = KeyedModel(
        {run_id: (search_turn(), final_turn(f"answer {run_id}")) for run_id in run_ids},
        gate_all=model_gate,
    )
    system = build_system(root, model, tool=tool, run_ids=run_ids)
    try:
        tasks: list[asyncio.Task] = []
        loop = asyncio.get_running_loop()
        started = loop.time()
        async with SampleRecorderContext(system):
            for run_id in run_ids:
                request, context = pair(run_id, text=run_id)
                system.ensure_session(request.session_id)
                tasks.append(asyncio.create_task(service_run(system, request, context)))
            await wait_until(
                lambda: sum(1 for event in model.entered.values() if event.is_set())
                >= concurrency
            )
            model_gate.set()
            await wait_until(
                lambda: tool.max_in_flight >= min(concurrency, 4)
                or len(tool.calls) >= min(concurrency, 4)
            )
            await asyncio.sleep(0.05)  # measured slow-tool window
            tool.gate.set()
            results = await asyncio.gather(*tasks)
        per_run_ms = [latency for _outcome, latency, error in results if error is None]
        outcomes = [outcome for outcome, _latency, _error in results]
        correctness = blank_correctness()
        for run_id, (outcome, _latency, _error) in zip(run_ids, results, strict=True):
            merge_correctness(
                correctness,
                await run_correctness(
                    system,
                    run_id,
                    outcome,
                    expected_status=RunStatus.SUCCEEDED,
                    expected_model_calls=2,
                    expected_tool_calls=1,
                    expected_answer_fragment=f"answer {run_id}",
                ),
            )
        invocation_ids = [invocation.invocation_id for invocation in tool.calls]
        if len(invocation_ids) != len(set(invocation_ids)):
            correctness["duplicate_tool_execution"] += 1
        counts = outcome_counts(outcomes)
        counts.update({"model_calls": len(model.requests), "tool_calls": len(tool.calls)})
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra={
                "errors": [error for _outcome, _latency, error in results if error],
                "correctness": correctness,
                "tool_hold_ms": 50.0,
            },
            concurrency_proof={
                "requested_concurrency": concurrency,
                "model_max_in_flight": model.max_in_flight,
                "model_overlap_proven": model.max_in_flight >= concurrency,
                "tool_max_in_flight": tool.max_in_flight,
                "tool_overlap_expected": min(concurrency, 4),
                "tool_overlap_proven": tool.max_in_flight >= min(concurrency, 4),
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B05


async def run_b05(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    concurrency = cell.concurrency
    writer_count = max(1, concurrency // 2)
    writer_ids = [f"b05-w-c{concurrency}-{index}" for index in range(writer_count)]
    plain_ids = [f"b05-p-c{concurrency}-{index}" for index in range(concurrency - writer_count)]
    scripts: dict[str, tuple] = {}
    for run_id in writer_ids:
        scripts[run_id] = (write_turn(f"resource-{run_id}"), final_turn(f"approved {run_id}"))
    for run_id in plain_ids:
        scripts[run_id] = (final_turn(f"plain {run_id}"),)
    model = KeyedModel(scripts)
    tool = SyntheticWriteTool()
    system = build_system(
        root,
        model,
        definitions=(FAKE_SYNTHETIC_WRITE_CAPABILITY,),
        tool=tool,
        budget=make_budget(max_model_calls=4, max_tool_calls=4, max_steps=8),
        run_ids=writer_ids + plain_ids,
    )
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        writer_requests: dict[str, tuple[RunRequest, ExecutionContext]] = {}
        async with SampleRecorderContext(system):
            for run_id in writer_ids:
                request, context = pair(
                    run_id,
                    text=f"write {run_id}",
                    scopes=frozenset({"synthetic:write"}),
                    allowlist=("synthetic",),
                )
                system.ensure_session(request.session_id)
                writer_requests[run_id] = (request, context)
                await system.service.accept_run(system.identity, request)

            async def writers_waiting() -> bool:
                states = [await system.journal.load_run(run_id) for run_id in writer_ids]
                return all(
                    state is not None and state.status is RunStatus.WAITING_APPROVAL
                    for state in states
                )

            await wait_until_async(writers_waiting, timeout=60)

            plain_pairs = [pair(run_id, text=f"plain {run_id}") for run_id in plain_ids]
            for request, _context in plain_pairs:
                system.ensure_session(request.session_id)
            plain_started = asyncio.get_running_loop().time()
            plain_results = (
                await asyncio.gather(
                    *[service_run(system, request, context) for request, context in plain_pairs]
                )
                if plain_pairs
                else []
            )
            plain_while_waiting_ms = (
                asyncio.get_running_loop().time() - plain_started
            ) * 1000.0
            still_waiting = 0
            for run_id in writer_ids:
                state = await system.journal.load_run(run_id)
                if state is not None and state.status is RunStatus.WAITING_APPROVAL:
                    still_waiting += 1
            writer_latencies: list[float] = []
            writer_results: list[tuple[RunOutcome | None, float, str | None]] = []
            for run_id in writer_ids:
                state = await system.journal.load_run(run_id)
                request, _context = writer_requests[run_id]
                if state is None or state.status is not RunStatus.WAITING_APPROVAL:
                    writer_results.append((None, 0.0, "writer was not waiting for approval"))
                    continue
                await system.service.approve_run(
                    system.identity,
                    run_id,
                    session_id=request.session_id,
                    approval_id=state.pending_approval_ref,
                    command_id=f"bench-approve-{run_id}",
                    expected_state_version=state.state_version,
                    decision=ApprovalDecision.APPROVE,
                )
                resume_started = asyncio.get_running_loop().time()
                try:
                    outcome = await asyncio.wait_for(
                        system.service.resume_run(system.identity, run_id, request), timeout=60
                    )
                    writer_latencies.append(
                        (asyncio.get_running_loop().time() - resume_started) * 1000.0
                    )
                    writer_results.append((outcome, writer_latencies[-1], None))
                except Exception as exc:
                    writer_results.append((None, 0.0, f"{type(exc).__name__}: {exc}"))
        all_results = list(writer_results) + list(plain_results)
        per_run_ms = [latency for _outcome, latency, error in all_results if error is None]
        outcomes = [outcome for outcome, _latency, _error in all_results]
        correctness = blank_correctness()
        for run_id, (outcome, _latency, _error) in zip(writer_ids, writer_results, strict=True):
            merge_correctness(
                correctness,
                await run_correctness(
                    system,
                    run_id,
                    outcome,
                    expected_status=RunStatus.SUCCEEDED,
                    expected_model_calls=2,
                    expected_tool_calls=1,
                    expected_answer_fragment=f"approved {run_id}",
                ),
            )
        for run_id, (outcome, _latency, _error) in zip(plain_ids, plain_results, strict=True):
            merge_correctness(
                correctness,
                await run_correctness(
                    system,
                    run_id,
                    outcome,
                    expected_status=RunStatus.SUCCEEDED,
                    expected_model_calls=1,
                    expected_tool_calls=0,
                    expected_answer_fragment=f"plain {run_id}",
                ),
            )
        for invocation in tool.invocations:
            run_id = getattr(invocation, "run_id", None)
            if run_id in writer_ids:
                if invocation.arguments.get("resource_id") != f"resource-{run_id}":
                    correctness["approval_cross_wiring"] += 1
            else:
                correctness["approval_cross_wiring"] += 1
        if len(tool.invocations) != len(writer_ids):
            correctness["duplicate_tool_execution"] += abs(len(tool.invocations) - len(writer_ids))
        counts = outcome_counts(outcomes)
        counts.update(
            {
                "model_calls": len(model.requests),
                "tool_calls": len(tool.invocations),
                "writers": len(writer_ids),
                "plain": len(plain_ids),
            }
        )
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra={
                "errors": [error for _outcome, _latency, error in all_results if error],
                "correctness": correctness,
                "writers_waiting_while_plain_progressed": still_waiting,
                "plain_while_waiting_ms": plain_while_waiting_ms,
                "approval_gate_events": 1,
            },
            concurrency_proof={
                "requested_concurrency": concurrency,
                "writers_waiting": still_waiting,
                "plain_completed_while_waiting": len(plain_results) if still_waiting else 0,
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B06


async def run_b06(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    concurrency = cell.concurrency
    run_ids = [f"b06-c{concurrency}-r{index}" for index in range(concurrency)]
    gate = asyncio.Event()
    model = KeyedModel(
        {run_id: (search_turn(), final_turn(f"answer {run_id}")) for run_id in run_ids},
        gate_all=gate,
    )
    tool = GatedSearchTool()
    tool.gate.set()
    system = build_system(root, model, tool=tool, run_ids=run_ids)
    try:
        tasks: list[asyncio.Task] = []
        loop = asyncio.get_running_loop()
        started = loop.time()
        async with SampleRecorderContext(system):
            for run_id in run_ids:
                request, context = pair(run_id, text=run_id)
                system.ensure_session(request.session_id)
                tasks.append(asyncio.create_task(service_run(system, request, context)))
            await wait_until(
                lambda: sum(1 for event in model.entered.values() if event.is_set())
                >= concurrency
            )
            gate.set()
            results = await asyncio.gather(*tasks)
        per_run_ms = [latency for _outcome, latency, error in results if error is None]
        outcomes = [outcome for outcome, _latency, _error in results]
        correctness = blank_correctness()
        for run_id, (outcome, _latency, _error) in zip(run_ids, results, strict=True):
            merge_correctness(
                correctness,
                await run_correctness(
                    system,
                    run_id,
                    outcome,
                    expected_status=RunStatus.SUCCEEDED,
                    expected_model_calls=2,
                    expected_tool_calls=1,
                    expected_answer_fragment=f"answer {run_id}",
                ),
            )
        counts = outcome_counts(outcomes)
        counts.update({"model_calls": len(model.requests), "tool_calls": len(tool.calls)})
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra={
                "errors": [error for _outcome, _latency, error in results if error],
                "correctness": correctness,
            },
            concurrency_proof={
                "requested_concurrency": concurrency,
                "model_max_in_flight": model.max_in_flight,
                "model_overlap_proven": model.max_in_flight >= concurrency,
                "tool_max_in_flight": tool.max_in_flight,
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B07


async def run_b07(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    concurrency = cell.concurrency
    run_ids = [f"b07-c{concurrency}-r{index}" for index in range(concurrency)]
    tool = GatedSearchTool()
    model = KeyedModel(
        {run_id: (search_turn(), final_turn(f"answer {run_id}")) for run_id in run_ids}
    )
    system = build_system(root, model, tool=tool, run_ids=run_ids)
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        async with SampleRecorderContext(system):
            streams: list[SSEStream] = []
            sessions: dict[str, str] = {}
            for run_id in run_ids:
                request, _context = pair(run_id, text=run_id)
                system.ensure_session(request.session_id)
                await system.service.accept_run(system.identity, request)
                sessions[run_id] = request.session_id
                streams.append(
                    SSEStream(
                        system,
                        session_id=request.session_id,
                        run_id=run_id,
                        after=0,
                        steady_state_polls=STEADY_STATE_POLLS,
                    )
                )
            stream_tasks = [asyncio.create_task(stream.consume()) for stream in streams]
            await wait_until(
                lambda: tool.max_in_flight >= min(concurrency, 4)
                or len(tool.calls) >= min(concurrency, 4)
            )
            await wait_until(
                lambda: all(stream.steady_state is not None for stream in streams),
                timeout=60.0,
            )
            tool.gate.set()
            states, detection_ms = await wait_terminal_times(system, run_ids)
            await asyncio.gather(*stream_tasks, return_exceptions=True)
        per_run_ms = list(detection_ms.values())
        journal_sequences = await journal_sequence_map(system, run_ids)
        correctness = sse_correctness(system, streams, journal_sequences)
        counts = {
            "runs": len(run_ids),
            "sessions": len(set(sessions.values())),
            "model_calls": len(model.requests),
            "tool_calls": len(tool.calls),
            "terminal": sum(
                1
                for state in states.values()
                if state is not None and state.status in TERMINAL_RUN_STATUSES
            ),
        }
        stream_summaries = [stream.summary() for stream in streams]
        for summary in stream_summaries:
            if summary.get("steady_state") is not None:
                summary["steady_state"]["concurrent_connections_in_sample"] = concurrency
                summary["steady_state"]["attributable_alone"] = concurrency == 1
        extra = {
            "sse": {
                "connections": concurrency,
                "polls_total": sum(summary["polls"] for summary in stream_summaries),
                "keepalives_total": sum(summary["keepalives"] for summary in stream_summaries),
                "events_total": sum(summary["events"] for summary in stream_summaries),
                "per_connection": stream_summaries,
                "steady_state_polls_target": STEADY_STATE_POLLS,
                "steady_state": [
                    summary["steady_state"] for summary in stream_summaries
                ],
                "steady_state_attributable_alone": concurrency == 1,
                "durable_to_delivered_ms": [
                    value
                    for summary in stream_summaries
                    for value in summary["durable_to_delivered_ms"]
                ],
                "first_event_ms": [summary["first_event_ms"] for summary in stream_summaries],
            },
            "correctness": correctness,
        }
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra=extra,
            concurrency_proof={
                "requested_concurrency": concurrency,
                "sse_connections": concurrency,
                "model_max_in_flight": model.max_in_flight,
                "model_overlap_proven": model.max_in_flight >= concurrency,
                "tool_max_in_flight": tool.max_in_flight,
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B08


async def run_b08(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    history_runs = int(cell.value.get("history_runs", 0))
    connections = int(cell.value.get("connections", 1))
    run_ids = [f"b08-live-c{connections}-h{history_runs}-{index}" for index in range(connections)]
    gate = asyncio.Event()
    model = KeyedModel(
        {run_id: (final_turn(f"answer {run_id}"),) for run_id in run_ids},
        gate_all=gate,
    )
    system = build_system(root, model, definitions=(), initial_db=fixture, run_ids=run_ids)
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        async with SampleRecorderContext(system):
            sessions: list[str] = []
            for index in range(connections):
                session_id = f"b08-session-{index}"
                system.ensure_session(session_id)
                sessions.append(session_id)
            for run_id, session_id in zip(run_ids, sessions, strict=True):
                request, _context = pair(run_id, session_id=session_id, text=run_id)
                await system.service.accept_run(system.identity, request)
            streams = [
                SSEStream(
                    system,
                    session_id=session_id,
                    run_id=run_id,
                    after=0,
                    steady_state_polls=STEADY_STATE_POLLS,
                )
                for run_id, session_id in zip(run_ids, sessions, strict=True)
            ]
            stream_tasks = [asyncio.create_task(stream.consume()) for stream in streams]
            await wait_until(
                lambda: sum(1 for event in model.entered.values() if event.is_set())
                >= connections
            )
            await wait_until(
                lambda: all(stream.steady_state is not None for stream in streams),
                timeout=60.0,
            )
            gate.set()
            states, detection_ms = await wait_terminal_times(system, run_ids)
            await asyncio.gather(*stream_tasks, return_exceptions=True)
        per_run_ms = list(detection_ms.values())
        journal_sequences = await journal_sequence_map(system, run_ids)
        correctness = sse_correctness(system, streams, journal_sequences)
        stream_summaries = [stream.summary() for stream in streams]
        for summary in stream_summaries:
            if summary.get("steady_state") is not None:
                summary["steady_state"]["concurrent_connections_in_sample"] = connections
                summary["steady_state"]["attributable_alone"] = connections == 1
        history_events = 0
        for session_id in sessions:
            views = await system.service.list_runs(system.identity, session_id)
            history_events += sum(
                1
                for view in views
                if view.state is not None and view.state.status in TERMINAL_RUN_STATUSES
            )
        counts = {
            "runs": connections,
            "history_runs": max(0, history_events - connections),
            "sessions": connections,
            "model_calls": len(model.requests),
            "tool_calls": 0,
            "terminal": sum(
                1
                for state in states.values()
                if state is not None and state.status in TERMINAL_RUN_STATUSES
            ),
        }
        extra = {
            "sse": {
                "connections": connections,
                "history_runs": max(0, history_events - connections),
                "polls_total": sum(summary["polls"] for summary in stream_summaries),
                "keepalives_total": sum(summary["keepalives"] for summary in stream_summaries),
                "events_total": sum(summary["events"] for summary in stream_summaries),
                "per_connection": stream_summaries,
                "steady_state_polls_target": STEADY_STATE_POLLS,
                "steady_state": [
                    summary["steady_state"] for summary in stream_summaries
                ],
                "steady_state_attributable_alone": connections == 1,
                "durable_to_delivered_ms": [
                    value
                    for summary in stream_summaries
                    for value in summary["durable_to_delivered_ms"]
                ],
                "first_event_ms": [summary["first_event_ms"] for summary in stream_summaries],
            },
            "correctness": correctness,
        }
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra=extra,
            concurrency_proof={
                "requested_concurrency": connections,
                "sse_connections": connections,
                "history_runs": max(0, history_events - connections),
                "model_max_in_flight": model.max_in_flight,
                "model_overlap_proven": model.max_in_flight >= connections,
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B09

_EVENTS_PER_LOOP: float | None = None


def _b09_budget(loops: int) -> dict[str, int]:
    return {
        "max_model_calls": loops + 2,
        "max_tool_calls": loops + 2,
        "max_steps": 2 * loops + 3,
        "max_input_tokens": 1_000_000_000,
        "max_output_tokens": 1_000_000_000,
    }


async def _calibrate_events_per_loop(work_root: Path) -> float:
    global _EVENTS_PER_LOOP
    if _EVENTS_PER_LOOP is not None:
        return _EVENTS_PER_LOOP
    loops = 64
    calibration_root = work_root / "b09-calibration"
    model = KeyedModel({"b09-calibration": tuple([search_turn()] * loops + [final_turn("done")])})
    system = build_system(
        calibration_root,
        model,
        budget=make_budget(**_b09_budget(loops)),
        context_limit=2_000_000,
        run_ids=["b09-calibration"],
    )
    try:
        system.ensure_session("b09-calibration")
        request, context = pair("b09-calibration", session_id="b09-calibration")
        outcome = await system.service.run(system.identity, request)
        if outcome.state.status is not RunStatus.SUCCEEDED:
            raise RuntimeError("B09 calibration run did not succeed")
        events = await system.journal.list_events("b09-calibration")
        _EVENTS_PER_LOOP = max(1.0, len(events) / loops)
    finally:
        system.close()
    return _EVENTS_PER_LOOP


async def run_b09(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    target_events = int(cell.value.get("target_events", 100))
    events_per_loop = await _calibrate_events_per_loop(root.parent / "calibration")
    loops = max(1, round(target_events / events_per_loop))
    run_id = f"b09-events-{target_events}"
    model = KeyedModel({run_id: tuple([search_turn()] * loops + [final_turn("done")])})
    system = build_system(
        root,
        model,
        budget=make_budget(**_b09_budget(loops)),
        context_limit=2_000_000,
        run_ids=[run_id],
    )
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        system.ensure_session("b09-session")
        request, context = pair(run_id, session_id="b09-session")
        async with SampleRecorderContext(system):
            outcome, latency_ms, error = await service_run(system, request, context)
            fetch_durations: list[float] = []
            fetch_rows: list[int] = []
            for _ in range(3):
                fetch_started = loop.time()
                events = await system.journal.list_events(run_id)
                fetch_durations.append((loop.time() - fetch_started) * 1000.0)
                fetch_rows.append(len(events))
            load_started = loop.time()
            await system.journal.load_run(run_id)
            load_duration_ms = (loop.time() - load_started) * 1000.0
            service_started = loop.time()
            await system.service.list_events(system.identity, "b09-session", run_id)
            service_list_events_ms = (loop.time() - service_started) * 1000.0
            repair_started = loop.time()
            await system.service.list_runs(system.identity, "b09-session")
            service_list_runs_ms = (loop.time() - repair_started) * 1000.0
        correctness = await run_correctness(
            system,
            run_id,
            outcome,
            expected_status=RunStatus.SUCCEEDED,
            expected_model_calls=loops + 1,
            expected_tool_calls=loops,
            expected_answer_fragment="done",
        )
        counts = outcome_counts([outcome])
        counts.update({"model_calls": len(model.requests), "tool_calls": loops})
        metrics = finish(
            system,
            started,
            [latency_ms] if error is None else [],
            counts,
            extra={
                "error": error,
                "correctness": correctness,
                "target_events": target_events,
                "actual_events": max(fetch_rows) if fetch_rows else 0,
                "events_per_loop": events_per_loop,
                "loops": loops,
                "journal_list_events_ms": fetch_durations,
                "journal_list_events_rows": fetch_rows,
                "journal_load_run_ms": load_duration_ms,
                "service_list_events_ms": service_list_events_ms,
                "service_list_runs_ms": service_list_runs_ms,
            },
            concurrency_proof={"requested_concurrency": 1},
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B10


async def run_b10(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    concurrency = cell.concurrency
    cancel_count = max(1, concurrency // 3)
    fail_count = max(1, concurrency // 3) if concurrency >= 3 else 0
    success_count = max(0, concurrency - cancel_count - fail_count)
    cancel_ids = [f"b10-cancel-c{concurrency}-{index}" for index in range(cancel_count)]
    fail_ids = [f"b10-fail-c{concurrency}-{index}" for index in range(fail_count)]
    success_ids = [f"b10-ok-c{concurrency}-{index}" for index in range(success_count)]
    scripts: dict[str, tuple] = {}
    for run_id in cancel_ids:
        scripts[run_id] = (search_turn(),)
    for run_id in fail_ids:
        scripts[run_id] = (final_turn(f"fail {run_id}"),)
    for run_id in success_ids:
        scripts[run_id] = (final_turn(f"ok {run_id}"),)
    tool = GatedSearchTool()
    retry_ids_planned = [f"b10-retry-c{concurrency}-{index}" for index in range(len(cancel_ids))]
    for retry_id in retry_ids_planned:
        scripts[retry_id] = (final_turn(f"retry ok {retry_id}"),)
    model = KeyedModel(scripts, fail_runs=frozenset(fail_ids))
    system = build_system(
        root, model, tool=tool, run_ids=cancel_ids + fail_ids + success_ids + retry_ids_planned
    )
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        async with SampleRecorderContext(system):
            tasks: dict[str, asyncio.Task] = {}
            contexts: dict[str, tuple[RunRequest, ExecutionContext]] = {}
            for run_id in cancel_ids + fail_ids + success_ids:
                request, context = pair(run_id, text=run_id)
                system.ensure_session(request.session_id)
                contexts[run_id] = (request, context)
                tasks[run_id] = asyncio.create_task(service_run(system, request, context))
            if cancel_ids:
                await wait_until(
                    lambda: tool.max_in_flight >= min(cancel_count, 4)
                    or len(tool.calls) >= min(cancel_count, 4)
                )
                for run_id in cancel_ids:
                    await system.harness.runtime.cancel(run_id)
                await asyncio.sleep(0)
            tool.gate.set()
            gathered = await asyncio.gather(*tasks.values())
            results = dict(zip(tasks.keys(), gathered, strict=True))
            retry_results: dict[str, tuple[RunOutcome | None, float, str | None]] = {}
            for index, run_id in enumerate(cancel_ids):
                retry_id = f"b10-retry-c{concurrency}-{index}"
                request, context = pair(retry_id, text=f"retry {run_id}")
                system.ensure_session(request.session_id)
                retry_results[retry_id] = await service_run(system, request, context)
        correctness = blank_correctness()
        expected = {}
        for run_id in cancel_ids:
            expected[run_id] = RunStatus.CANCELLED
        for run_id in fail_ids:
            expected[run_id] = RunStatus.FAILED
        for run_id in success_ids:
            expected[run_id] = RunStatus.SUCCEEDED
        outcomes: list[RunOutcome | None] = []
        per_run_ms: list[float] = []
        for run_id, (outcome, latency, error) in results.items():
            outcomes.append(outcome)
            if error is None:
                per_run_ms.append(latency)
            if outcome is None or outcome.state.status is not expected[run_id]:
                correctness["wrong_cancels"] += 1
            merge_correctness(
                correctness,
                await run_correctness(
                    system,
                    run_id,
                    outcome,
                    expected_status=expected[run_id],
                    expected_model_calls=1,
                    expected_tool_calls=None if run_id in cancel_ids else 0,
                ),
            )
            if run_id in fail_ids and outcome is not None and outcome.result is not None:
                if outcome.result.safe_error_code != "model_error":
                    correctness["terminal_state_inconsistencies"] += 1
        retry_ids = list(retry_results)
        for retry_id, (outcome, latency, error) in retry_results.items():
            outcomes.append(outcome)
            if error is None:
                per_run_ms.append(latency)
            merge_correctness(
                correctness,
                await run_correctness(
                    system,
                    retry_id,
                    outcome,
                    expected_status=RunStatus.SUCCEEDED,
                    expected_model_calls=1,
                    expected_tool_calls=0,
                ),
            )
        state_after = {
            run_id: await system.journal.load_run(run_id) for run_id in cancel_ids
        }
        for run_id, state in state_after.items():
            if state is None or state.status is not RunStatus.CANCELLED:
                correctness["wrong_cancels"] += 1
        counts = outcome_counts(outcomes)
        counts.update(
            {
                "model_calls": len(model.requests),
                "tool_calls": len(tool.calls),
                "cancel_group": len(cancel_ids),
                "fail_group": len(fail_ids),
                "success_group": len(success_ids),
                "retries": len(retry_ids),
            }
        )
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra={
                "errors": [
                    error
                    for _outcome, _latency, error in list(results.values())
                    + list(retry_results.values())
                    if error
                ],
                "correctness": correctness,
                "retry_successes": sum(
                    1
                    for outcome, _latency, _error in retry_results.values()
                    if outcome is not None and outcome.state.status is RunStatus.SUCCEEDED
                ),
            },
            concurrency_proof={
                "requested_concurrency": concurrency,
                "cancel_group": len(cancel_ids),
                "tool_max_in_flight": tool.max_in_flight,
                "model_max_in_flight": model.max_in_flight,
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B11


async def run_b11(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    concurrency = cell.concurrency
    run_ids = [f"b11-c{concurrency}-r{index}" for index in range(concurrency)]
    gate = asyncio.Event()
    model = KeyedModel(
        {
            run_id: (final_turn(f"answer {run_id}"), final_turn(f"summary {run_id}"))
            for run_id in run_ids
        },
        gate_all=gate,
    )
    system = build_system(
        root,
        model,
        definitions=(),
        budget=make_budget(max_model_calls=4, max_input_tokens=20_000, max_steps=8),
        run_ids=run_ids,
    )
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        async with SampleRecorderContext(system):
            tasks: list[asyncio.Task] = []
            contexts: dict[str, tuple[RunRequest, ExecutionContext]] = {}
            for run_id in run_ids:
                request, context = pair(run_id, text=f"compaction private {run_id}")
                system.ensure_session(request.session_id)
                contexts[run_id] = (request, context)
                tasks.append(
                    asyncio.create_task(
                        _timed_runtime_run(
                            system, request, context, summary_request=summary_request()
                        )
                    )
                )
            await wait_until(
                lambda: sum(1 for event in model.entered.values() if event.is_set())
                >= concurrency
            )
            gate.set()
            gathered = await asyncio.gather(*tasks, return_exceptions=True)
        outcomes: list[RunOutcome | None] = []
        per_run_ms: list[float] = []
        for item in gathered:
            if isinstance(item, BaseException):
                outcomes.append(None)
                continue
            outcome, latency_ms = item
            outcomes.append(outcome)
            per_run_ms.append(latency_ms)
        correctness = blank_correctness()
        good_outcomes: list[RunOutcome | None] = []
        for run_id, outcome in zip(run_ids, outcomes, strict=True):
            if outcome is None:
                good_outcomes.append(None)
                correctness["terminal_state_inconsistencies"] += 1
                continue
            good_outcomes.append(outcome)
            merge_correctness(
                correctness,
                await run_correctness(
                    system,
                    run_id,
                    outcome,
                    expected_status=RunStatus.SUCCEEDED,
                    expected_model_calls=2,
                    expected_tool_calls=0,
                    expected_answer_fragment=f"answer {run_id}",
                ),
            )
            if outcome.context_summary is None:
                correctness["terminal_state_inconsistencies"] += 1
        text_by_run = {run_id: f"compaction private {run_id}" for run_id in run_ids}
        correctness["cross_run_message_pollution"] += request_text_pollution(
            model, run_ids, text_by_run
        )
        counts = outcome_counts(good_outcomes)
        counts.update({"model_calls": len(model.requests), "tool_calls": 0})
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra={
                "errors": [
                    f"{type(item).__name__}: {item}"
                    for item in gathered
                    if isinstance(item, BaseException)
                ],
                "correctness": correctness,
                "context_summaries": sum(
                    1
                    for outcome in good_outcomes
                    if outcome is not None and outcome.context_summary is not None
                ),
            },
            concurrency_proof={
                "requested_concurrency": concurrency,
                "model_max_in_flight": model.max_in_flight,
                "model_overlap_proven": model.max_in_flight >= concurrency,
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B12


async def run_b12(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    concurrency = cell.concurrency
    total_runs = max(8, concurrency * 4)
    sessions = [f"b12-session-{index}" for index in range(concurrency)]
    per_session = total_runs // concurrency
    run_ids = [
        f"b12-s{session_index}-r{index}"
        for session_index in range(concurrency)
        for index in range(per_session)
    ]
    scripts = {run_id: (final_turn(f"answer {run_id}"),) for run_id in run_ids}
    model = KeyedModel(scripts)
    planned = [
        f"b12-s{session_index}-r{index}"
        for index in range(per_session)
        for session_index in range(concurrency)
    ]
    system = build_system(root, model, definitions=(), run_ids=planned)
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        results: list[tuple[RunOutcome | None, float, str | None]] = []
        async with SampleRecorderContext(system):
            for session_id in sessions:
                system.ensure_session(session_id)

            async def session_loop(session_index: int) -> list:
                session_id = sessions[session_index]
                collected = []
                for index in range(per_session):
                    run_id = f"b12-s{session_index}-r{index}"
                    request, context = pair(run_id, session_id=session_id, text=run_id)
                    collected.append(await service_run(system, request, context))
                return collected

            session_tasks = [
                asyncio.create_task(session_loop(index)) for index in range(concurrency)
            ]
            for task in session_tasks:
                results.extend(await task)
        outcomes = [outcome for outcome, _latency, _error in results]
        per_run_ms = [latency for _outcome, latency, error in results if error is None]
        correctness = blank_correctness()
        for outcome in results:
            if outcome[0] is not None:
                merge_correctness(
                    correctness,
                    await run_correctness(
                        system,
                        outcome[0].state.run_id,
                        outcome[0],
                        expected_status=RunStatus.SUCCEEDED,
                        expected_model_calls=1,
                        expected_tool_calls=0,
                    ),
                )
        end_state = system.runtime_state()
        baseline = system.baseline
        leak = {
            "asyncio_tasks_delta": end_state["asyncio_tasks"] - int(baseline["asyncio_tasks"]),
            "cancellation_tokens_delta": end_state["cancellation_tokens"]
            - int(baseline["cancellation_tokens"]),
            "ownership_holders_delta": end_state["ownership_holders"]
            - int(baseline["ownership_holders"]),
            "pending_run_locks": end_state["pending_run_locks"],
            "progress_runs": end_state["progress_runs"],
            "task_registry": end_state["task_registry"],
        }
        counts = outcome_counts(outcomes)
        counts.update({"model_calls": len(model.requests), "tool_calls": 0, "total_runs": total_runs})
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra={
                "errors": [error for _outcome, _latency, error in results if error],
                "correctness": correctness,
                "leak": leak,
                "total_runs": total_runs,
            },
            concurrency_proof={
                "requested_concurrency": concurrency,
                "model_max_in_flight": model.max_in_flight,
                "total_runs": total_runs,
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B14


async def run_b14(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    concurrency = cell.concurrency
    run_ids = [f"b14-c{concurrency}-r{index}" for index in range(concurrency)]
    target_a = ScriptedModel(
        provider_id="fake-target-a",
        model_id="scripted-keyed",
        turns=(final_turn("target a answer"),),
        capabilities=non_stream_capabilities(),
        per_run=True,
    )
    target_b = ScriptedModel(
        provider_id="fake-target-b",
        model_id="scripted-keyed",
        turns=(final_turn("target b answer"),),
        capabilities=non_stream_capabilities(),
        per_run=True,
    )
    routes = {
        run_id: (target_a if index % 2 == 0 else target_b) for index, run_id in enumerate(run_ids)
    }
    gate = asyncio.Event()
    router = TargetRouterModel(routes, gate=gate)
    system = build_system(root, router, definitions=(), run_ids=run_ids)
    try:
        tasks: list[asyncio.Task] = []
        loop = asyncio.get_running_loop()
        started = loop.time()
        async with SampleRecorderContext(system):
            for run_id in run_ids:
                request, context = pair(run_id, text=run_id)
                system.ensure_session(request.session_id)
                tasks.append(asyncio.create_task(service_run(system, request, context)))
            await wait_until(lambda: len(router.entered) >= concurrency)
            gate.set()
            results = await asyncio.gather(*tasks)
        per_run_ms = [latency for _outcome, latency, error in results if error is None]
        outcomes = [outcome for outcome, _latency, _error in results]
        correctness = blank_correctness()
        for run_id, (outcome, _latency, _error) in zip(run_ids, results, strict=True):
            merge_correctness(
                correctness,
                await run_correctness(
                    system,
                    run_id,
                    outcome,
                    expected_status=RunStatus.SUCCEEDED,
                    expected_model_calls=1,
                    expected_tool_calls=0,
                ),
            )
            expected_provider = (
                "fake-target-a" if run_ids.index(run_id) % 2 == 0 else "fake-target-b"
            )
            if router.provider_by_run.get(run_id) != expected_provider:
                correctness["cross_run_message_pollution"] += 1
        counts = outcome_counts(outcomes)
        counts.update({"model_calls": len(router.requests), "tool_calls": 0})
        providers = sorted(set(router.provider_by_run.values()))
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra={
                "errors": [error for _outcome, _latency, error in results if error],
                "correctness": correctness,
                "providers_used": providers,
                "distinct_targets": len(providers),
            },
            concurrency_proof={
                "requested_concurrency": concurrency,
                "model_max_in_flight": router.max_in_flight,
                "model_overlap_proven": router.max_in_flight >= concurrency,
                "distinct_fake_targets": len(providers),
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- B18


async def run_b18(root: Path, cell, seed: int, fixture: Path | None = None) -> dict[str, Any]:
    concurrency = cell.concurrency
    run_ids = [f"b18-c{concurrency}-r{index}" for index in range(concurrency)]
    gate = asyncio.Event()
    model = KeyedModel(
        {run_id: (search_turn(), final_turn(f"answer {run_id}")) for run_id in run_ids},
        gate_all=gate,
    )
    tool = GatedSearchTool()
    system = build_system(root, model, tool=tool, run_ids=run_ids)
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        async with SampleRecorderContext(system):
            sessions: dict[str, str] = {}
            for run_id in run_ids:
                request, _context = pair(run_id, text=run_id)
                system.ensure_session(request.session_id)
                await system.service.accept_run(system.identity, request)
                sessions[run_id] = request.session_id
            first_streams = [
                SSEStream(
                    system,
                    session_id=sessions[run_id],
                    run_id=run_id,
                    after=0,
                    disconnect_after_events=2,
                )
                for run_id in run_ids
            ]
            first_tasks = [asyncio.create_task(stream.consume()) for stream in first_streams]
            await asyncio.gather(*first_tasks, return_exceptions=True)
            second_streams = [
                SSEStream(
                    system,
                    session_id=sessions[run_id],
                    run_id=run_id,
                    after=first_stream.sequences[-1] if first_stream.sequences else 0,
                )
                for run_id, first_stream in zip(run_ids, first_streams, strict=True)
            ]
            second_tasks = [asyncio.create_task(stream.consume()) for stream in second_streams]
            await wait_until(
                lambda: sum(1 for event in model.entered.values() if event.is_set())
                >= concurrency
            )
            await asyncio.sleep(0.02)
            gate.set()
            tool.gate.set()
            states, detection_ms = await wait_terminal_times(system, run_ids)
            await asyncio.gather(*second_tasks, return_exceptions=True)
        journal_sequences = await journal_sequence_map(system, run_ids)
        correctness = blank_correctness()
        for first_stream, second_stream, run_id in zip(
            first_streams, second_streams, run_ids, strict=True
        ):
            combined = first_stream.sequences + second_stream.sequences
            if len(combined) != len(set(combined)):
                correctness["sse_duplicate_events"] += 1
            if set(journal_sequences.get(run_id, [])) - set(combined):
                correctness["sse_missed_events"] += 1
            if not first_stream.disconnected:
                correctness["sse_missed_events"] += 1
            state = states.get(run_id)
            if state is None or state.status is not RunStatus.SUCCEEDED:
                correctness["terminal_state_inconsistencies"] += 1
        per_run_ms = list(detection_ms.values())
        counts = {
            "runs": len(run_ids),
            "sessions": len(set(sessions.values())),
            "model_calls": len(model.requests),
            "tool_calls": len(tool.calls),
            "terminal": sum(
                1
                for state in states.values()
                if state is not None and state.status in TERMINAL_RUN_STATUSES
            ),
            "reconnects": len(second_streams),
        }
        first_summaries = [stream.summary() for stream in first_streams]
        second_summaries = [stream.summary() for stream in second_streams]
        extra = {
            "sse": {
                "connections": concurrency,
                "disconnects": sum(1 for stream in first_streams if stream.disconnected),
                "reconnects": len(second_streams),
                "polls_total": sum(summary["polls"] for summary in first_summaries + second_summaries),
                "keepalives_total": sum(
                    summary["keepalives"] for summary in first_summaries + second_summaries
                ),
                "events_total": sum(
                    summary["events"] for summary in first_summaries + second_summaries
                ),
                "per_connection": first_summaries + second_summaries,
                "durable_to_delivered_ms": [
                    value
                    for summary in first_summaries + second_summaries
                    for value in summary["durable_to_delivered_ms"]
                ],
            },
            "correctness": correctness,
        }
        metrics = finish(
            system,
            started,
            per_run_ms,
            counts,
            extra=extra,
            concurrency_proof={
                "requested_concurrency": concurrency,
                "sse_connections": concurrency,
                "reconnects": len(second_streams),
                "model_max_in_flight": model.max_in_flight,
                "model_overlap_proven": model.max_in_flight >= concurrency,
            },
        )
    finally:
        system.close()
    return metrics


# --------------------------------------------------------------------------- registry

SCENARIO_RUNNERS = {
    "B01": run_b01,
    "B02": run_b02,
    "B03": run_b03,
    "B04": run_b04,
    "B05": run_b05,
    "B06": run_b06,
    "B07": run_b07,
    "B08": run_b08,
    "B09": run_b09,
    "B10": run_b10,
    "B11": run_b11,
    "B12": run_b12,
    "B14": run_b14,
    "B18": run_b18,
}


__all__ = [
    "SCENARIO_RUNNERS",
    "blank_correctness",
    "merge_correctness",
    "percentile",
    "prepare_history_fixture",
]
