"""W5 / Batch207: private accepted Loop facts are durable and idempotent."""

from __future__ import annotations

import asyncio
import importlib
import sqlite3
from pathlib import Path

import pytest
from tests.harness.support import FIXED_NOW, make_run_state

from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_adapters.state.schema import (
    SCHEMA_V1,
    SCHEMA_V2,
    SCHEMA_V3,
    SCHEMA_V4,
    SCHEMA_V5,
    SCHEMA_VERSION,
)
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.journal import JournalCommit, JournalError, LoopFactRecord


def _run_started() -> EventEnvelope:
    return EventEnvelope(
        event_id="run-started",
        run_id="run-1",
        sequence=1,
        occurred_at=FIXED_NOW,
        event_type=EventType.RUN_STARTED.value,
        payload_type="RunStarted",
        durability=EventDurability.DURABLE_FACT,
        payload={"status": "running"},
    )


def _sqlite_journal_type():
    return importlib.import_module("harness_adapters.state.sqlite").SQLiteRunJournal


@pytest.mark.parametrize("backend", ["inmemory", "sqlite"])
def test_accept_fact_is_idempotent_private_and_sequence_scoped(
    backend: str,
    tmp_path: Path,
) -> None:
    if backend == "inmemory":
        journal = InMemoryRunJournal()
    else:
        journal = _sqlite_journal_type()(tmp_path / "journal.db")

    async def scenario() -> None:
        await journal.commit(
            JournalCommit(
                run_id="run-1",
                expected_state_version=0,
                new_state=make_run_state(
                    run_id="run-1",
                    state_version=1,
                    status=RunStatus.RUNNING,
                    last_durable_sequence=1,
                ),
                events=(_run_started(),),
            )
        )
        proposal = LoopFactRecord(
            run_id="run-1",
            fact_id="model-1:proposal:0",
            fact_type="StreamedToolProposalCommitted",
            payload={"arguments": {"query": "private query"}},
        )
        accepted = await journal.accept_fact(proposal)
        assert accepted.fact_sequence == 1
        assert await journal.accept_fact(proposal) == accepted
        with pytest.raises(JournalError, match="different content"):
            await journal.accept_fact(
                LoopFactRecord(
                    run_id="run-1",
                    fact_id=proposal.fact_id,
                    fact_type=proposal.fact_type,
                    payload={"arguments": {"query": "changed query"}},
                )
            )
        assert await journal.list_facts("run-1") == (accepted,)
        assert await journal.list_facts("run-1", after_sequence=1) == ()
        public_events = await journal.list_events("run-1")
        assert tuple(event.event_id for event in public_events) == ("run-started",)
        assert "private query" not in repr(public_events)

    try:
        asyncio.run(scenario())
    finally:
        if backend == "sqlite":
            journal.close()


def test_sqlite_schema_v5_migrates_additively_to_v8(tmp_path: Path) -> None:
    path = tmp_path / "schema-v5.db"
    connection = sqlite3.connect(path)
    try:
        for statements in (SCHEMA_V1, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4, SCHEMA_V5):
            for statement in statements:
                connection.execute(statement)
        connection.execute("PRAGMA user_version = 5")
        connection.commit()
    finally:
        connection.close()

    journal = _sqlite_journal_type()(path)
    try:
        version = journal._connection.execute("PRAGMA user_version").fetchone()[0]
        table = journal._connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'loop_facts'"
        ).fetchone()
        task_queries = journal._connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'task_queries'"
        ).fetchone()
        assert version == SCHEMA_VERSION
        assert table is not None
        assert task_queries is not None
    finally:
        journal.close()
