"""Fresh, isolated harness assembly for one benchmark sample.

Every sample gets its own temporary directory, its own SQLite journal and transcript
(WAL, ``synchronous=FULL`` — identical to production configuration) and its own
scripted fake provider/tools.  No network, no real user data, no real model API.
"""

from __future__ import annotations

import asyncio
import shutil
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from tests.harness.batch02_support import RuntimeHarness, make_runtime
from tests.harness.support import FIXED_NOW

from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.context import ContextSummaryRequest
from harness_core.contracts.execution import ExecutionContext, RunRequest
from harness_core.runtime.engine import RunOutcome

from .fakes import FAKE_SEARCH_CAPABILITY, identity as default_identity
from .instrument import (
    InstrumentedConnection,
    LoopLagSampler,
    Recorder,
    instrument_commit,
    instrument_method,
    process_cpu_seconds,
    snapshot_rss,
)

TERMINAL_STATUS_VALUES = frozenset({"succeeded", "failed", "cancelled", "timed_out"})


def _instrument_journal(journal: SQLiteRunJournal, recorder: Recorder) -> None:
    # Writer connection: used only on the journal-store thread (writes + txns).
    journal._connection = InstrumentedConnection(journal._connection, recorder, "journal")
    # Hybrid read design (P2b): read-only methods run inline on the event loop
    # against a second WAL reader connection, so it gets its own label.
    read_connection = getattr(journal, "_read_connection", None)
    if read_connection is not None:
        journal._read_connection = InstrumentedConnection(
            read_connection, recorder, "journal-read"
        )
    journal.commit = instrument_commit(recorder, journal.commit)
    instrument_method(journal, "list_events", recorder, "journal.list_events")
    instrument_method(journal, "load_run", recorder, "journal.load_run")
    instrument_method(journal, "reserve", recorder, "journal.reserve")
    instrument_method(journal, "complete", recorder, "journal.complete")


def _instrument_transcript(transcript: SQLiteTranscript, recorder: Recorder) -> None:
    # Transcript writes run on the transcript-store thread; title_jobs shares the
    # same connection, so both surfaces count under the single "transcript" label.
    original = transcript._connection
    wrapped = InstrumentedConnection(original, recorder, "transcript")
    transcript._connection = wrapped
    title_jobs = getattr(transcript, "title_jobs", None)
    if title_jobs is not None and getattr(title_jobs, "_connection", None) is original:
        title_jobs._connection = wrapped


@dataclass
class BenchSystem:
    root: Path
    recorder: Recorder
    journal: SQLiteRunJournal
    transcript: SQLiteTranscript
    harness: RuntimeHarness
    identity: AuthenticatedIdentity
    service: SessionService | None
    sessions: set[str] = field(default_factory=set)
    baseline: dict = field(default_factory=dict)
    db_sizes_baseline: dict[str, int] = field(default_factory=dict)

    # -- setup helpers -------------------------------------------------------------
    def ensure_session(self, session_id: str) -> None:
        if self.service:
            if session_id in self.sessions:
                return
            try:
                self.service._transcript.create_session(
                    session_id,
                    owner_ref=self.identity.principal_id,
                    tenant_id=self.identity.tenant_id,
                )
            except Exception:
                # A copied fixture DB may already own the session; that is the intended
                # state for history scenarios, so an existing session is not an error.
                if session_id not in self.sessions:
                    self.recorder.errors.append(f"ensure_session({session_id}) already existed")
            self.sessions.add(session_id)
        else:  # pragma: no cover - runtime-direct scenarios never need session ownership
            try:
                self.transcript.create_session(
                    session_id,
                    owner_ref=self.identity.principal_id,
                    tenant_id=self.identity.tenant_id,
                )
            except Exception:
                self.recorder.errors.append(f"ensure_session({session_id}) already existed")
            self.sessions.add(session_id)

    def close(self) -> None:
        for resource in (self.transcript, self.journal):
            try:
                resource.close()
            except Exception as exc:  # pragma: no cover - best-effort teardown
                self.recorder.errors.append(f"close failed: {exc!r}")

    # -- measurement ---------------------------------------------------------------
    def db_file_sizes(self) -> dict[str, int]:
        sizes: dict[str, int] = {}
        for base in ("journal.sqlite3", "transcript.sqlite3"):
            for suffix in ("", "-wal", "-shm"):
                path = self.root / f"{base}{suffix}"
                if path.exists():
                    sizes[f"{base}{suffix}"] = path.stat().st_size
        return sizes

    def runtime_state(self) -> dict[str, int]:
        runtime = self.harness.runtime
        state = {
            "asyncio_tasks": len(asyncio.all_tasks()),
            "cancellation_tokens": len(getattr(runtime, "_tokens", {}) or {}),
            "ownership_holders": len(getattr(runtime.ownership, "_holders", {}) or {}),
            "pending_run_locks": len(getattr(self.service, "_run_locks", {}) or {})
            if self.service
            else 0,
            "progress_runs": len(getattr(self.service, "_progress", {}) or {})
            if self.service
            else 0,
            "task_registry": len(getattr(self.service, "_tasks", {}) or {})
            if self.service
            else 0,
        }
        return state

    def recorder_summary(self) -> dict:
        recorder = self.recorder
        methods: dict[str, dict] = {}
        for bucket, records in recorder.methods.items():
            methods[bucket] = {
                "count": len(records),
                "durations_ms": [round(r.duration_ms, 4) for r in records],
                "statements": [r.statements for r in records],
                "reads": [r.reads for r in records],
                "writes": [r.writes for r in records],
                "rows": [r.rows for r in records],
                "txns": [r.txns for r in records],
            }
        return {
            "counters": {
                "statements": recorder.statements,
                "reads": recorder.reads,
                "writes": recorder.writes,
                "rows_fetched": recorder.rows_fetched,
                "begin_immediate": recorder.begin_immediate,
                "txn_commits": recorder.txn_commits,
                "txn_rollbacks": recorder.txn_rollbacks,
                "commit_without_txn": recorder.commit_without_txn,
            },
            "txns": [
                {
                    "label": txn.label,
                    "duration_ms": round(txn.duration_ms, 4),
                    "statements": txn.statements,
                    "rows": txn.rows,
                    "writes": txn.writes,
                }
                for txn in recorder.txns
            ],
            "methods": methods,
            "statements_by_label": dict(recorder.statements_by_label),
            "errors": list(recorder.errors),
        }

    def snapshot_metrics(
        self,
        *,
        wall_ms: float,
        per_run_ms: list[float],
        counts: dict[str, int],
        extra: dict | None = None,
        concurrency_proof: dict | None = None,
    ) -> dict:
        db = self.recorder_summary()
        db["file_sizes_baseline"] = dict(self.db_sizes_baseline)
        db["file_sizes"] = self.db_file_sizes()
        db["growth_bytes"] = {
            name: size - self.db_sizes_baseline.get(name, 0)
            for name, size in db["file_sizes"].items()
        }
        lag = list(self.recorder.loop_lag_ms)
        state = self.runtime_state()
        return {
            "wall_ms": round(wall_ms, 4),
            "per_run_ms": [round(value, 4) for value in per_run_ms],
            "counts": dict(counts),
            "concurrency_proof": dict(concurrency_proof or {}),
            "db": db,
            "loop_lag_ms": [round(value, 4) for value in lag],
            "baseline": dict(self.baseline),
            "end_state": state,
            "extra": dict(extra or {}),
        }


def _capture_baseline(system: BenchSystem) -> None:
    rss = snapshot_rss()
    system.baseline = {
        "asyncio_tasks": len(asyncio.all_tasks()),
        "cancellation_tokens": len(getattr(system.harness.runtime, "_tokens", {}) or {}),
        "ownership_holders": len(
            getattr(system.harness.runtime.ownership, "_holders", {}) or {}
        ),
        "pending_run_locks": len(getattr(system.service, "_run_locks", {}) or {})
        if system.service
        else 0,
        "progress_runs": len(getattr(system.service, "_progress", {}) or {})
        if system.service
        else 0,
        "rss_bytes": rss["rss_bytes"],
        "peak_rss_bytes": rss["peak_rss_bytes"],
        "cpu_user_s": process_cpu_seconds(),
    }
    system.db_sizes_baseline = system.db_file_sizes()


def build_system(
    root: str | Path,
    model,
    *,
    tool=None,
    definitions=(FAKE_SEARCH_CAPABILITY,),
    budget=None,
    context_limit: int = 4096,
    service: bool = True,
    initial_db: str | Path | None = None,
    recorder: Recorder | None = None,
    identity: AuthenticatedIdentity | None = None,
    run_ids: Sequence[str] | None = None,
) -> BenchSystem:
    """Assemble a fresh isolated system; ``initial_db`` pre-populates journal+transcript.

    ``run_ids`` makes the run ids that :class:`SessionService` creates deterministic:
    the service asks its id factory for ``"run"`` in admission order, so the scenario's
    planned ids line up with the runs it then addresses by id.
    """

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    if initial_db is not None:
        source_dir = Path(initial_db)
        for path in source_dir.iterdir():
            if path.is_file():
                shutil.copy2(path, root / path.name)

    journal = SQLiteRunJournal(root / "journal.sqlite3")
    transcript = SQLiteTranscript(root / "transcript.sqlite3")
    recorder = recorder or Recorder()
    _instrument_journal(journal, recorder)
    _instrument_transcript(transcript, recorder)

    harness = make_runtime(
        model=model,
        journal=journal,
        definitions=definitions,
        tool=tool,
        budget=budget,
        context_limit=context_limit,
    )
    inst = identity or default_identity()

    session_service: SessionService | None = None
    if service:
        counter = iter(range(1, 1_000_000))
        planned_ids = deque(run_ids or ())

        def _next_id(prefix: str) -> str:
            if prefix == "run" and planned_ids:
                return planned_ids.popleft()
            return f"{prefix}-{next(counter)}"

        session_service = SessionService(
            runtime=harness.runtime,
            journal=journal,
            transcript=transcript,
            id_factory=_next_id,
            clock=lambda: FIXED_NOW,
        )
        for name, bucket in (
            ("run", "service.run"),
            ("accept_run", "service.accept_run"),
            ("list_runs", "service.list_runs"),
            ("list_events", "service.list_events"),
            ("list_progress", "service.list_progress"),
            ("get_run_view", "service.get_run_view"),
        ):
            instrument_method(session_service, name, recorder, bucket)

    system = BenchSystem(
        root=root,
        recorder=recorder,
        journal=journal,
        transcript=transcript,
        harness=harness,
        identity=inst,
        service=session_service,
    )
    _capture_baseline(system)
    return system


async def run_one(
    system: BenchSystem,
    request: RunRequest,
    context: ExecutionContext,
    *,
    summary: ContextSummaryRequest | None = None,
    timeout: float = 120.0,
) -> tuple[RunOutcome | None, float, str | None]:
    """Run one request, returning (outcome, latency_ms, error)."""

    started = asyncio.get_running_loop().time()
    try:
        if summary is None:
            outcome = await asyncio.wait_for(
                system.harness.runtime.run(request, context), timeout=timeout
            )
        else:
            outcome = await asyncio.wait_for(
                system.harness.runtime.run(request, context, summary_request=summary),
                timeout=timeout,
            )
    except Exception as exc:  # recorded as a sample failure, never silently swallowed
        elapsed_ms = (asyncio.get_running_loop().time() - started) * 1000.0
        return None, elapsed_ms, f"{type(exc).__name__}: {exc}"
    elapsed_ms = (asyncio.get_running_loop().time() - started) * 1000.0
    return outcome, elapsed_ms, None


class SampleRecorderContext:
    """Async context manager that starts/stops the loop-lag sampler around a cell."""

    def __init__(self, system: BenchSystem, *, interval_s: float = 0.01) -> None:
        self._sampler = LoopLagSampler(system.recorder, interval_s=interval_s)

    async def __aenter__(self) -> LoopLagSampler:
        await self._sampler.start()
        return self._sampler

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self._sampler.stop()
