"""P6.3 measurement: outbox write amplification and query cost.

Run from ``backend/`` with the project uv environment:

    uv run --locked python .artifacts/measure_p6_perf.py

Scratch script: numbers are copied into the implementation report.
"""

from __future__ import annotations

import asyncio
import statistics
import sys
import tempfile
import time
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from tests.harness.batch02_support import make_run_request  # noqa: E402
from tests.harness.support import FIXED_NOW, make_context, make_run_state  # noqa: E402

from harness_adapters.state.sqlite import SQLiteRunJournal  # noqa: E402
from harness_core.contracts.execution import RunResult, RunStatus  # noqa: E402
from harness_core.contracts.journal import JournalCommit  # noqa: E402
from harness_core.contracts.models import Disposition, FinalAnswer  # noqa: E402
from harness_core.contracts.session import CommandActor, CreateRunCommand  # noqa: E402

TENANT = "tenant-1"
PRINCIPAL = "user-1"
RUNS = 200
SESSION_COUNT = 20


def _command(run_id: str, session_id: str) -> CreateRunCommand:
    return CreateRunCommand(
        command_id=f"request-{run_id}",
        expected_state_version=0,
        actor=CommandActor(principal_id=PRINCIPAL, tenant_id=TENANT, session_id=session_id),
        request=make_run_request(session_id=session_id, client_request_id=f"request-{run_id}"),
        execution_context=make_context(
            principal_id=PRINCIPAL,
            tenant_id=TENANT,
            run_id=run_id,
            session_id=session_id,
        ),
    )


def _commit(run_id: str, version: int, status: RunStatus) -> JournalCommit:
    run_result = None
    final_answer = None
    if status is RunStatus.SUCCEEDED:
        run_result = RunResult(
            run_id=run_id,
            status=status,
            finished_at=FIXED_NOW,
            final_output_ref=f"answer:{run_id}",
        )
        final_answer = FinalAnswer(disposition=Disposition.ANSWERED, content="answer")
    return JournalCommit(
        run_id=run_id,
        expected_state_version=version - 1,
        new_state=make_run_state(run_id=run_id, state_version=version, status=status),
        run_result=run_result,
        final_answer=final_answer,
    )


async def main() -> None:
    with tempfile.TemporaryDirectory() as raw:
        journal = SQLiteRunJournal(Path(raw) / "journal.db")
        try:
            await _measure(journal)
        finally:
            journal.close()


async def _measure(journal: SQLiteRunJournal) -> None:
    reserve_ms: list[float] = []
    commit_ms: list[float] = []
    sessions: dict[str, str] = {}

    for index in range(RUNS):
        session_id = f"session-{index % SESSION_COUNT}"
        run_id = f"run-{index}"
        sessions[run_id] = session_id
        started = time.perf_counter()
        await journal.reserve(_command(run_id, session_id), run_id=run_id)
        reserve_ms.append((time.perf_counter() - started) * 1000)
        for version, status in (
            (1, RunStatus.RUNNING),
            (2, RunStatus.SUCCEEDED),
        ):
            started = time.perf_counter()
            await journal.commit(_commit(run_id, version, status))
            commit_ms.append((time.perf_counter() - started) * 1000)

    outbox_rows = journal._read_connection.execute(
        "SELECT COUNT(*) AS n FROM run_state_outbox"
    ).fetchone()["n"]
    run_rows = journal._read_connection.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"]
    event_rows = journal._read_connection.execute(
        "SELECT COUNT(*) AS n FROM runtime_events"
    ).fetchone()["n"]

    head = await journal.application_event_position(tenant_id=TENANT, principal_id=PRINCIPAL)
    earliest = await journal.application_event_earliest_position(
        tenant_id=TENANT, principal_id=PRINCIPAL
    )

    def percentile(values: list[float], fraction: float) -> float:
        ordered = sorted(values)
        index = min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))
        return ordered[index]

    query_cycles = 50
    poll_costs: list[float] = []
    for _ in range(query_cycles):
        started = time.perf_counter()
        await journal.application_event_position(tenant_id=TENANT, principal_id=PRINCIPAL)
        await journal.list_application_events(
            tenant_id=TENANT,
            principal_id=PRINCIPAL,
            after_sequence=head,
            limit=200,
        )
        poll_costs.append((time.perf_counter() - started) * 1000)

    session_ids = tuple(f"session-{index}" for index in range(SESSION_COUNT))
    sessions_costs: list[float] = []
    for _ in range(query_cycles):
        started = time.perf_counter()
        latest = await journal.latest_runs_for_sessions(
            tenant_id=TENANT,
            principal_id=PRINCIPAL,
            session_ids=session_ids,
        )
        assert len(latest) == SESSION_COUNT
        sessions_costs.append((time.perf_counter() - started) * 1000)

    scaled: dict[str, tuple[float, float]] = {}
    for size in (1, 5, 20):
        subset = session_ids[:size]
        samples: list[float] = []
        for _ in range(query_cycles):
            started = time.perf_counter()
            await journal.latest_runs_for_sessions(
                tenant_id=TENANT,
                principal_id=PRINCIPAL,
                session_ids=subset,
            )
            samples.append((time.perf_counter() - started) * 1000)
        scaled[str(size)] = (
            round(statistics.mean(samples), 2),
            round(max(samples), 2),
        )

    print(
        {
            "runs": RUNS,
            "sessions": SESSION_COUNT,
            "reserve_ms_mean": round(statistics.mean(reserve_ms), 2),
            "reserve_ms_p95": round(percentile(reserve_ms, 0.95), 2),
            "commit_ms_mean": round(statistics.mean(commit_ms), 2),
            "commit_ms_p95": round(percentile(commit_ms, 0.95), 2),
            "commit_ms_max": round(max(commit_ms), 2),
            "run_rows": run_rows,
            "runtime_event_rows": event_rows,
            "outbox_rows": outbox_rows,
            "outbox_rows_per_run": round(outbox_rows / RUNS, 2),
            "head": head,
            "earliest": earliest,
            "poll_cycle_ms_mean": round(statistics.mean(poll_costs), 2),
            "poll_cycle_ms_max": round(max(poll_costs), 2),
            "session_summary_query_ms_mean": round(statistics.mean(sessions_costs), 2),
            "session_summary_query_ms_max": round(max(sessions_costs), 2),
            "session_summary_by_size": scaled,
        }
    )


if __name__ == "__main__":
    asyncio.run(main())
