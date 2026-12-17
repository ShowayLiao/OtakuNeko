"""P6 soak-lite: repeated short Runs must not leak Run-scoped containers."""

from __future__ import annotations

import asyncio
from pathlib import Path

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.integration.test_p1_read_path import _identity

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.execution import TERMINAL_RUN_STATUSES

SESSION_COUNT = 3
RUNS_PER_SESSION = 10


class _SoakHarness:
    def __init__(self, tmp_path: Path) -> None:
        self.journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
        self.transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
        self.runtime_harness = make_runtime(model=FakeModelB(), journal=self.journal)
        self.service = SessionService(
            runtime=self.runtime_harness.runtime,
            journal=self.journal,
            transcript=self.transcript,
        )

    def close(self) -> None:
        self.transcript.close()
        self.journal.close()


def _containers(service: SessionService) -> dict[str, int]:
    runtime = service._runtime
    ownership = runtime.ownership
    return {
        "tokens": len(runtime._tokens),
        "holders": len(ownership._holders),
        "ownership_locks": len(ownership._locks),
        "run_locks": len(service._run_locks),
        "run_lock_waiters": len(service._run_lock_waiters),
        "tasks": len(service._tasks),
        "run_slots": len(service._run_slots),
    }


def test_many_short_runs_do_not_leak_run_scoped_containers(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = _SoakHarness(tmp_path)
        try:
            identity = _identity()
            sessions = [
                harness.service.create_session(identity).session_id for _ in range(SESSION_COUNT)
            ]
            for index in range(SESSION_COUNT * RUNS_PER_SESSION):
                session_id = sessions[index % SESSION_COUNT]
                request = make_run_request(
                    text=f"soak {index}",
                    session_id=session_id,
                    client_request_id=f"soak-client-{index}",
                )
                outcome = await harness.service.run(identity, request)
                assert outcome.state.status in TERMINAL_RUN_STATUSES
            await asyncio.sleep(0)
            assert _containers(harness.service) == {
                "tokens": 0,
                "holders": 0,
                "ownership_locks": 0,
                "run_locks": 0,
                "run_lock_waiters": 0,
                "tasks": 0,
                "run_slots": 0,
            }
            for session_id in sessions:
                entries = harness.transcript.snapshot(session_id)
                assistant = [entry for entry in entries if entry.role.value == "assistant"]
                assert len(assistant) == RUNS_PER_SESSION
                assert len({entry.entry_id for entry in entries}) == len(entries)
        finally:
            harness.close()

    asyncio.run(scenario())


def test_sequential_runs_keep_journal_sequences_contiguous(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = _SoakHarness(tmp_path)
        try:
            identity = _identity()
            session_id = harness.service.create_session(identity).session_id
            run_ids = []
            for index in range(5):
                request = make_run_request(
                    text=f"sequence {index}",
                    session_id=session_id,
                    client_request_id=f"sequence-client-{index}",
                )
                outcome = await harness.service.run(identity, request)
                run_ids.append(outcome.state.run_id)
            for run_id in run_ids:
                events = await harness.journal.list_events(run_id)
                sequences = [event.sequence for event in events]
                assert sequences == list(range(1, len(sequences) + 1))
                assert len({event.event_id for event in events}) == len(events)
            active = await harness.service.list_active_runs(identity)
            assert active == ()
        finally:
            harness.close()

    asyncio.run(scenario())
