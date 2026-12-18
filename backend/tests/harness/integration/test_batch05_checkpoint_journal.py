from __future__ import annotations

import asyncio
import sqlite3

import pytest
from tests.harness.contracts.test_batch05_checkpoint import make_checkpoint

from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.execution import RunBudget, RunState, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.events.projector import EventProjector


def state(*, version: int, sequence: int) -> RunState:
    now = "2026-10-29T11:00:00Z"
    return RunState(
        run_id="run-atomic",
        state_version=version,
        status=RunStatus.RUNNING,
        budget_snapshot=RunBudget(max_model_calls=4, max_tool_calls=3, max_steps=8),
        last_durable_sequence=sequence,
        created_at=now,
        updated_at=now,
        policy_version="policy-1",
        deadline="2026-10-29T12:00:00Z",
    )


def commit(*, version: int, sequence: int) -> JournalCommit:
    event = EventProjector().run_started(
        event_id=f"event-{sequence}",
        run_id="run-atomic",
        sequence=sequence,
        occurred_at="2026-10-29T11:00:00Z",
    )
    checkpoint = make_checkpoint(
        run_id="run-atomic",
        state_version=version,
        last_durable_sequence=sequence,
    )
    return JournalCommit(
        run_id="run-atomic",
        expected_state_version=version - 1,
        new_state=state(version=version, sequence=sequence),
        events=(event,),
        checkpoint=checkpoint,
    )


def test_sqlite_commits_checkpoint_atomically_with_run_state_and_events(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "journal.sqlite3"
        with SQLiteRunJournal(path) as journal:
            first = commit(version=1, sequence=1)
            await journal.commit(first)
            assert await journal.load_checkpoint("run-atomic") == first.checkpoint

            connection = sqlite3.connect(path)
            try:
                connection.execute(
                    """CREATE TRIGGER reject_checkpoint BEFORE UPDATE ON checkpoints
                       BEGIN SELECT RAISE(ABORT, 'checkpoint write blocked'); END"""
                )
                connection.commit()
            finally:
                connection.close()

            with pytest.raises(sqlite3.IntegrityError, match="checkpoint write blocked"):
                await journal.commit(commit(version=2, sequence=2))

            current = await journal.load_run("run-atomic")
            assert current is not None and current.state_version == 1
            event_sequences = tuple(
                event.sequence for event in await journal.list_events("run-atomic")
            )
            assert event_sequences == (1,)
            assert await journal.load_checkpoint("run-atomic") == first.checkpoint

    asyncio.run(scenario())
