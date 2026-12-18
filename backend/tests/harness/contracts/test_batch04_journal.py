"""Batch04 合同测试：Journal 持久 Step 与 InMemory/SQLite 共同语义。"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
from dataclasses import replace
from pathlib import Path

import pytest
from tests.harness.support import FIXED_NOW, make_budget, make_invocation, make_run_state

from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import RunResult, RunStatus, StepKind, StepRecord, StepStatus
from harness_core.contracts.journal import JournalCommit, JournalError
from harness_core.contracts.models import Disposition, FinalAnswer
from harness_core.contracts.tools import OUTPUT_PROJECTION_VERSION_V2, ToolResult, ToolStatus


def _event(sequence: int, event_id: str) -> EventEnvelope:
    return EventEnvelope(
        event_id=event_id,
        run_id="run-1",
        sequence=sequence,
        occurred_at=FIXED_NOW,
        event_type=EventType.RUN_STARTED.value,
        payload_type="RunStarted",
        durability=EventDurability.DURABLE_FACT,
        payload={"status": "running"},
    )


def _require_step_commit_support() -> None:
    if "steps" not in inspect.signature(JournalCommit).parameters:
        pytest.fail("JournalCommit must carry StepRecord snapshots")


def test_journal_commit_round_trips_step_snapshots() -> None:
    _require_step_commit_support()
    step = StepRecord(
        step_id="step-1",
        run_id="run-1",
        kind=StepKind.MODEL,
        status=StepStatus.STARTED,
        started_at=FIXED_NOW,
    )
    commit = JournalCommit(
        run_id="run-1",
        expected_state_version=0,
        new_state=make_run_state(
            state_version=1,
            status=RunStatus.RUNNING,
            last_durable_sequence=1,
            current_step_id="step-1",
        ),
        events=(_event(1, "evt-1"),),
        steps=(step,),
    )

    assert JournalCommit.from_dict(commit.to_dict()) == commit


def test_inmemory_journal_persists_one_way_step_completion() -> None:
    _require_step_commit_support()
    journal = InMemoryRunJournal()
    list_steps = getattr(journal, "list_steps", None)
    if list_steps is None:
        pytest.fail("RunJournalPort implementations must expose list_steps")

    async def scenario() -> None:
        started = StepRecord(
            step_id="step-1",
            run_id="run-1",
            kind=StepKind.MODEL,
            status=StepStatus.STARTED,
            started_at=FIXED_NOW,
        )
        await journal.commit(
            JournalCommit(
                run_id="run-1",
                expected_state_version=0,
                new_state=make_run_state(
                    state_version=1,
                    status=RunStatus.RUNNING,
                    last_durable_sequence=1,
                    current_step_id="step-1",
                ),
                events=(_event(1, "evt-1"),),
                steps=(started,),
            )
        )
        assert await journal.list_steps("run-1") == (started,)

        completed = replace(started, status=StepStatus.SUCCEEDED, ended_at=FIXED_NOW)
        await journal.commit(
            JournalCommit(
                run_id="run-1",
                expected_state_version=1,
                new_state=make_run_state(
                    state_version=2,
                    status=RunStatus.RUNNING,
                    last_durable_sequence=2,
                ),
                events=(_event(2, "evt-2"),),
                steps=(completed,),
            )
        )
        assert await journal.list_steps("run-1") == (completed,)

    asyncio.run(scenario())


@pytest.mark.parametrize("backend", ["inmemory", "sqlite"])
def test_journal_rejects_result_without_a_committed_invocation(
    backend: str,
    tmp_path: Path,
) -> None:
    if backend == "inmemory":
        journal = InMemoryRunJournal()
    else:
        journal = _sqlite_journal_type()(tmp_path / "journal.db")

    async def scenario() -> None:
        with pytest.raises(JournalError, match="invocation"):
            await journal.commit(
                JournalCommit(
                    run_id="run-1",
                    expected_state_version=0,
                    new_state=make_run_state(
                        state_version=1,
                        status=RunStatus.RUNNING,
                    ),
                    invocation_results=(
                        ToolResult(
                            invocation_id="inv-missing",
                            status=ToolStatus.SUCCEEDED,
                            output={"items": []},
                        ),
                    ),
                )
            )

    try:
        asyncio.run(scenario())
    finally:
        if backend == "sqlite":
            journal.close()


def _sqlite_journal_type():
    module_name = "harness_adapters.state.sqlite"
    if importlib.util.find_spec(module_name) is None:
        pytest.fail("SQLiteRunJournal adapter is required by Batch04")
    module = importlib.import_module(module_name)
    return module.SQLiteRunJournal


@pytest.mark.parametrize(
    "status",
    [RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.TIMED_OUT],
)
def test_terminal_journal_commit_requires_durable_run_result(status: RunStatus) -> None:
    with pytest.raises(ContractValidationError, match="terminal.*RunResult"):
        JournalCommit(
            run_id="run-1",
            expected_state_version=0,
            new_state=make_run_state(state_version=1, status=status),
        )


@pytest.mark.parametrize("backend", ["inmemory", "sqlite"])
def test_journal_conformance_persists_terminal_result_and_steps(
    backend: str,
    tmp_path: Path,
) -> None:
    _require_step_commit_support()
    if backend == "inmemory":
        journal = InMemoryRunJournal()
        db_path = None
    else:
        journal = _sqlite_journal_type()(tmp_path / "journal.db")
        db_path = tmp_path / "journal.db"

    async def scenario() -> None:
        budget = make_budget(used_model_calls=1, reserved_tool_calls=1)
        started = StepRecord(
            step_id="step-1",
            run_id="run-1",
            kind=StepKind.MODEL,
            status=StepStatus.STARTED,
            started_at=FIXED_NOW,
        )
        await journal.commit(
            JournalCommit(
                run_id="run-1",
                expected_state_version=0,
                new_state=make_run_state(
                    state_version=1,
                    status=RunStatus.RUNNING,
                    last_durable_sequence=1,
                    current_step_id="step-1",
                    budget_snapshot=budget,
                ),
                events=(_event(1, "evt-1"),),
                steps=(started,),
                invocation_intents=(make_invocation(),),
            )
        )
        final_answer = FinalAnswer(disposition=Disposition.ANSWERED, content="done")
        result = RunResult(
            run_id="run-1",
            status=RunStatus.SUCCEEDED,
            final_output_ref="answer:run-1",
            usage_summary={"model_calls": 1, "tool_calls": 0, "steps": 1},
            finished_at=FIXED_NOW,
        )
        await journal.commit(
            JournalCommit(
                run_id="run-1",
                expected_state_version=1,
                new_state=make_run_state(
                    state_version=2,
                    status=RunStatus.SUCCEEDED,
                    last_durable_sequence=2,
                    budget_snapshot=budget,
                ),
                events=(_event(2, "evt-2"),),
                steps=(replace(started, status=StepStatus.SUCCEEDED, ended_at=FIXED_NOW),),
                run_result=result,
                final_answer=final_answer,
                invocation_results=(
                    ToolResult(
                        invocation_id="inv-1",
                        status=ToolStatus.SUCCEEDED,
                        output={"items": []},
                    ),
                ),
            )
        )

        if db_path is not None:
            journal.close()
            reopened = _sqlite_journal_type()(db_path)
        else:
            reopened = journal

        state = await reopened.load_run("run-1")
        assert state is not None and state.status is RunStatus.SUCCEEDED
        assert [event.event_id for event in await reopened.list_events("run-1")] == [
            "evt-1",
            "evt-2",
        ]
        assert (await reopened.list_steps("run-1"))[0].status is StepStatus.SUCCEEDED
        assert await reopened.load_run_result("run-1") == result
        assert await reopened.load_final_answer("run-1") == final_answer
        assert state.budget_snapshot == budget
        assert await reopened.load_invocation("inv-1") == make_invocation()
        assert await reopened.load_result("inv-1") == ToolResult(
            invocation_id="inv-1",
            status=ToolStatus.SUCCEEDED,
            output={"items": []},
            output_projection_version=OUTPUT_PROJECTION_VERSION_V2,
        )
        if db_path is not None:
            reopened.close()

    asyncio.run(scenario())
