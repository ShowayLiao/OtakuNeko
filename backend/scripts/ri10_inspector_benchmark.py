"""RI10 isolated benchmark for the Run Inspector read path.

Seeds a real SQLite Journal with 200 / 2,000 / 10,000 durable events, then
measures snapshot, incremental paging, commit overhead and 16 concurrent
readers.  The script is deterministic (fixed seed, fixed clock) and writes raw
samples to ``.artifacts/ri10-bench/results.json``.

Usage (from ``backend/``)::

    uv run --locked python scripts/ri10_inspector_benchmark.py
"""

from __future__ import annotations

import asyncio
import json
import platform
import shutil
import sqlite3
import statistics
import subprocess
import sys
import time
import tracemalloc
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
ARTIFACTS = ROOT / ".artifacts" / "ri10-bench"
SIZES = (200, 2_000, 10_000)
BATCH_EVENTS = 50
REPEAT = 20
SUBSCRIBERS = 16
CURSOR_KEY = b"ri10-benchmark-cursor-key-0000001"


def _git(*args: str) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(ROOT.parent), *args],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    except OSError:
        return ""


def _percentiles(samples: Sequence[float]) -> dict[str, float]:
    ordered = sorted(samples)
    if not ordered:
        return {"p50": 0.0, "p95": 0.0, "p99": 0.0, "mean": 0.0}
    index = lambda q: ordered[min(len(ordered) - 1, int(q * len(ordered)))]  # noqa: E731
    return {
        "p50": round(statistics.median(ordered), 3),
        "p95": round(index(0.95), 3),
        "p99": round(index(0.99), 3),
        "mean": round(statistics.fmean(ordered), 3),
    }


async def _seed_run(
    journal: Any,
    *,
    run_id: str,
    session_id: str,
    events: int,
    commit_samples: list[float],
) -> None:
    from tests.harness.batch02_support import make_run_request
    from tests.harness.support import make_context, make_run_state

    from harness_core.contracts.events import EventDurability, EventEnvelope
    from harness_core.contracts.execution import RunResult, RunStatus
    from harness_core.contracts.journal import JournalCommit
    from harness_core.contracts.session import CommandActor, CreateRunCommand

    actor = CommandActor(
        principal_id="bench-user",
        tenant_id="bench-tenant",
        session_id=session_id,
        run_kind="conversation",
        principal_kind="user",
        authorization_subject_ref="bench-user",
    )
    request_id = f"request-{run_id}"
    await journal.reserve(
        CreateRunCommand(
            command_id=request_id,
            expected_state_version=0,
            actor=actor,
            request=make_run_request(session_id=session_id, client_request_id=request_id),
            execution_context=make_context(
                principal_id="bench-user",
                tenant_id="bench-tenant",
                run_id=run_id,
                session_id=session_id,
            ),
        ),
        run_id=run_id,
    )

    total = events

    def event(sequence: int) -> EventEnvelope:
        if sequence == 1:
            event_type, payload = "run.started", {"status": "running"}
        elif sequence == total:
            event_type, payload = "run.completed", {"status": "succeeded"}
        else:
            pair = sequence - 2
            if pair % 2 == 0:
                event_type = "tool.intent"
                payload = {
                    "invocation_id": f"inv-{pair // 2:05d}",
                    "capability_id": "anime",
                    "action_id": "search",
                }
            else:
                event_type = "tool.completed"
                payload = {
                    "invocation_id": f"inv-{pair // 2:05d}",
                    "status": "succeeded",
                    "latency_ms": 3,
                    "output_digest": "sha256:bench",
                }
        occurred = (
            f"2026-12-02T{sequence // 3600:02d}:{(sequence // 60) % 60:02d}:{sequence % 60:02d}Z"
        )
        return EventEnvelope(
            event_id=f"{run_id}-evt-{sequence:06d}",
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred,
            event_type=event_type,
            payload_type=event_type,
            durability=EventDurability.DURABLE_FACT,
            payload=payload,
        )

    sequence = 0
    version = 0
    while sequence < total:
        count = min(BATCH_EVENTS, total - sequence - 1)
        if count <= 0:
            break
        batch = [event(item) for item in range(sequence + 1, sequence + count + 1)]
        version += 1
        sequence += count
        last = version > 1
        started = time.perf_counter()
        await journal.commit(
            JournalCommit(
                run_id=run_id,
                expected_state_version=version - 1,
                new_state=make_run_state(
                    run_id=run_id,
                    state_version=version,
                    status=RunStatus.RUNNING,
                    last_durable_sequence=sequence,
                    updated_at=(
                        f"2026-12-02T{sequence // 3600:02d}:"
                        f"{(sequence // 60) % 60:02d}:{sequence % 60:02d}Z"
                    ),
                ),
                events=tuple(batch),
            )
        )
        if last:
            commit_samples.append((time.perf_counter() - started) * 1000.0)
    version += 1
    sequence += 1
    terminal = event(sequence)
    assert terminal.sequence == total, (terminal.sequence, total)
    await journal.commit(
        JournalCommit(
            run_id=run_id,
            expected_state_version=version - 1,
            new_state=make_run_state(
                run_id=run_id,
                state_version=version,
                status=RunStatus.SUCCEEDED,
                last_durable_sequence=sequence,
                updated_at=(
                    f"2026-12-02T{sequence // 3600:02d}:"
                    f"{(sequence // 60) % 60:02d}:{sequence % 60:02d}Z"
                ),
            ),
            events=(terminal,),
            run_result=RunResult(
                run_id=run_id, status=RunStatus.SUCCEEDED, finished_at=terminal.occurred_at
            ),
        )
    )


async def _seed_single_commits(
    journal: Any,
    *,
    run_id: str,
    session_id: str,
    events: int,
    commit_samples: list[float],
) -> None:
    from tests.harness.batch02_support import make_run_request
    from tests.harness.support import make_context, make_run_state

    from harness_core.contracts.events import EventDurability, EventEnvelope
    from harness_core.contracts.execution import RunStatus
    from harness_core.contracts.journal import JournalCommit
    from harness_core.contracts.session import CommandActor, CreateRunCommand

    actor = CommandActor(
        principal_id="bench-user",
        tenant_id="bench-tenant",
        session_id=session_id,
        run_kind="conversation",
        principal_kind="user",
        authorization_subject_ref="bench-user",
    )
    request_id = f"request-{run_id}"
    await journal.reserve(
        CreateRunCommand(
            command_id=request_id,
            expected_state_version=0,
            actor=actor,
            request=make_run_request(session_id=session_id, client_request_id=request_id),
            execution_context=make_context(
                principal_id="bench-user",
                tenant_id="bench-tenant",
                run_id=run_id,
                session_id=session_id,
            ),
        ),
        run_id=run_id,
    )
    for version in range(1, events + 1):
        sequence = version
        if version == 1:
            event_type, payload = "run.started", {"status": "running"}
        elif version % 2 == 0:
            event_type = "tool.intent"
            payload = {
                "invocation_id": f"inv-{version // 2:05d}",
                "capability_id": "anime",
                "action_id": "search",
            }
        else:
            event_type = "tool.completed"
            payload = {
                "invocation_id": f"inv-{version // 2:05d}",
                "status": "succeeded",
                "latency_ms": 2,
                "output_digest": "sha256:bench",
            }
        event = EventEnvelope(
            event_id=f"{run_id}-evt-{sequence:06d}",
            run_id=run_id,
            sequence=sequence,
            occurred_at=(
                f"2026-12-02T{(sequence // 3600) + 12:02d}:"
                f"{(sequence // 60) % 60:02d}:{sequence % 60:02d}Z"
            ),
            event_type=event_type,
            payload_type=event_type,
            durability=EventDurability.DURABLE_FACT,
            payload=payload,
        )
        started = time.perf_counter()
        await journal.commit(
            JournalCommit(
                run_id=run_id,
                expected_state_version=version - 1,
                new_state=make_run_state(
                    run_id=run_id,
                    state_version=version,
                    status=RunStatus.RUNNING,
                    last_durable_sequence=sequence,
                    updated_at=event.occurred_at,
                ),
                events=(event,),
            )
        )
        commit_samples.append((time.perf_counter() - started) * 1000.0)
    terminal_sequence = events + 1
    terminal = EventEnvelope(
        event_id=f"{run_id}-evt-{terminal_sequence:06d}",
        run_id=run_id,
        sequence=terminal_sequence,
        occurred_at="2026-12-02T12:59:59Z",
        event_type="run.completed",
        payload_type="run.completed",
        durability=EventDurability.DURABLE_FACT,
        payload={"status": "succeeded"},
    )
    from harness_core.contracts.execution import RunResult

    started = time.perf_counter()
    await journal.commit(
        JournalCommit(
            run_id=run_id,
            expected_state_version=events,
            new_state=make_run_state(
                run_id=run_id,
                state_version=events + 1,
                status=RunStatus.SUCCEEDED,
                last_durable_sequence=terminal_sequence,
                updated_at=terminal.occurred_at,
            ),
            events=(terminal,),
            run_result=RunResult(
                run_id=run_id,
                status=RunStatus.SUCCEEDED,
                finished_at=terminal.occurred_at,
            ),
        )
    )
    commit_samples.append((time.perf_counter() - started) * 1000.0)


def _identity() -> Any:
    from harness_application.identity import AuthenticatedIdentity

    return AuthenticatedIdentity(
        principal_id="bench-user",
        principal_kind="user",
        tenant_id="bench-tenant",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read", "debug:capture:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


async def _run_size(size: int, tmp: Path) -> dict[str, Any]:
    from tests.harness.batch02_support import make_runtime

    from harness_adapters.fakes.models import FakeModelB
    from harness_adapters.state.sqlite import SQLiteRunJournal
    from harness_application.sessions.service import SessionService
    from harness_application.sessions.sqlite_transcript import SQLiteTranscript
    from harness_host.run_inspector import RunInspectorService

    directory = tmp / f"size-{size}"
    directory.mkdir(parents=True, exist_ok=True)
    journal = SQLiteRunJournal(directory / "journal.sqlite3")
    transcript = SQLiteTranscript(directory / "transcript.sqlite3")
    sessions = SessionService(
        runtime=make_runtime(model=FakeModelB(), journal=journal).runtime,
        journal=journal,
        transcript=transcript,
    )
    inspector = RunInspectorService(authorizer=sessions, reader=journal, cursor_key=CURSOR_KEY)
    identity = _identity()
    session_id = sessions.create_session(identity).session_id
    commit_samples: list[float] = []
    tracemalloc.start()
    try:
        await _seed_run(
            journal,
            run_id="run-bench",
            session_id=session_id,
            events=size,
            commit_samples=commit_samples,
        )
        snapshot_samples: list[float] = []
        for _ in range(REPEAT):
            before = time.perf_counter()
            await inspector.snapshot(
                identity, session_id=session_id, run_id="run-bench", page_size=200
            )
            snapshot_samples.append((time.perf_counter() - before) * 1000.0)
        snapshot = await inspector.snapshot(
            identity, session_id=session_id, run_id="run-bench", page_size=200
        )
        snapshot_bytes = len(json.dumps(snapshot.to_dict()))
        page_samples: list[float] = []
        page_token = snapshot.next_page_token
        page_count = 1
        while page_token is not None:
            before = time.perf_counter()
            page = await inspector.events(
                identity,
                session_id=session_id,
                run_id="run-bench",
                page_token=page_token,
                limit=200,
            )
            page_samples.append((time.perf_counter() - before) * 1000.0)
            page_token = page.next_page_token
            page_count += 1
        incremental_samples: list[float] = []
        for _ in range(REPEAT):
            before = time.perf_counter()
            await inspector.events(
                identity,
                session_id=session_id,
                run_id="run-bench",
                after=snapshot.resume_cursor.token,
                limit=200,
            )
            incremental_samples.append((time.perf_counter() - before) * 1000.0)

        async def _concurrent_once() -> float:
            before = time.perf_counter()
            await inspector.snapshot(
                identity, session_id=session_id, run_id="run-bench", page_size=200
            )
            return (time.perf_counter() - before) * 1000.0

        concurrent_samples = list(
            await asyncio.gather(*(_concurrent_once() for _ in range(SUBSCRIBERS)))
        )
        idle_commit_samples: list[float] = []
        await _seed_single_commits(
            journal,
            run_id="run-idle",
            session_id=session_id,
            events=60,
            commit_samples=idle_commit_samples,
        )
        active_commit_samples: list[float] = []
        stop = asyncio.Event()

        async def _reader_loop() -> None:
            # Mirrors the production per-Run SSE poll cadence (4 Hz).
            while not stop.is_set():
                await inspector.snapshot(
                    identity, session_id=session_id, run_id="run-bench", page_size=200
                )
                await asyncio.sleep(0.25)

        reader = asyncio.create_task(_reader_loop())
        try:
            await _seed_single_commits(
                journal,
                run_id="run-active",
                session_id=session_id,
                events=60,
                commit_samples=active_commit_samples,
            )
        finally:
            stop.set()
            await reader
        idle_p95 = _percentiles(idle_commit_samples)["p95"]
        active_p95 = _percentiles(active_commit_samples)["p95"]
        tracemalloc.reset_peak()
        _, peak = tracemalloc.get_traced_memory()
        return {
            "events": size,
            "snapshot_ms": _percentiles(snapshot_samples),
            "snapshot_payload_bytes": snapshot_bytes,
            "snapshot_event_count": len(snapshot.events),
            "incremental_page_ms": _percentiles(incremental_samples),
            "pagination_pages": page_count,
            "pagination_total_ms": round(sum(page_samples), 3),
            "commit_p95_ms": _percentiles(commit_samples),
            "commit_samples": len(commit_samples),
            "concurrent_readers": SUBSCRIBERS,
            "concurrent_snapshot_ms": _percentiles(concurrent_samples),
            "commit_single_idle_ms": _percentiles(idle_commit_samples),
            "commit_single_inspector_active_ms": _percentiles(active_commit_samples),
            "commit_single_overhead_pct": round(((active_p95 - idle_p95) / idle_p95) * 100.0, 3)
            if idle_p95
            else 0.0,
            "tracemalloc_peak_bytes": peak,
        }
    finally:
        transcript.close()
        journal.close()


def main() -> int:
    if ARTIFACTS.exists():
        shutil.rmtree(ARTIFACTS)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "sqlite": sqlite3.sqlite_version,
            "schema_version": 18,
            "cwd_relative": str(ROOT.relative_to(ROOT.parent)),
            "git_commit": _git("rev-parse", "--short", "HEAD"),
            "git_dirty_files": len(_git("status", "--porcelain").splitlines()),
        },
        "parameters": {
            "sizes": list(SIZES),
            "repeat": REPEAT,
            "subscribers": SUBSCRIBERS,
            "batch_events": BATCH_EVENTS,
        },
        "runs": {},
    }
    started = time.perf_counter()
    for size in SIZES:
        result["runs"][str(size)] = asyncio.run(_run_size(size, ARTIFACTS))
    result["total_seconds"] = round(time.perf_counter() - started, 3)
    output = ARTIFACTS / "results.json"
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result["runs"], indent=2))
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
