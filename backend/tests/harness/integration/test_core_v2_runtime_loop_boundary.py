"""W1 / Batch203：Runtime 以 Journal 事实驱动 Loop 转换。"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import FakeModelA
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.tools import ToolErrorCategory, ToolResult, ToolStatus
from harness_core.ports.journal import RunJournalPort


class _SimulatedCrash(RuntimeError):
    """模拟提交/派发之间的进程中断。"""


class _CommitProxy:
    def __init__(
        self,
        journal: RunJournalPort,
        *,
        fail_before=None,
        fail_after=None,
    ) -> None:
        self._journal = journal
        self._fail_before = fail_before
        self._fail_after = fail_after
        self._tripped = False

    def __getattr__(self, name: str):
        return getattr(self._journal, name)

    async def commit(self, commit: JournalCommit) -> None:
        if not self._tripped and self._fail_before is not None and self._fail_before(commit):
            self._tripped = True
            raise _SimulatedCrash("commit rejected before writing")
        await self._journal.commit(commit)
        if not self._tripped and self._fail_after is not None and self._fail_after(commit):
            self._tripped = True
            raise _SimulatedCrash("process stopped after the fact was committed")


class _RejectedAfterDispatchTool:
    def __init__(self) -> None:
        self.invocations = 0

    async def invoke(self, invocation, context):
        self.invocations += 1
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.REJECTED,
            attempt=invocation.attempt,
            error_category=ToolErrorCategory.AUTHORIZATION,
            error_code="downstream_rejected",
        )


class _CrashWithStaleToolResultCheckpoint:
    def __init__(self, journal: RunJournalPort) -> None:
        self._journal = journal
        self._crashed = False

    def __getattr__(self, name):
        return getattr(self._journal, name)

    async def commit(self, commit: JournalCommit) -> None:
        is_dispatched_rejection = any(
            event.event_type == EventType.TOOL_FAILED
            and event.payload.get("status") == ToolStatus.REJECTED.value
            for event in commit.events
        )
        if not self._crashed and is_dispatched_rejection:
            self._crashed = True
            await self._journal.commit(replace(commit, checkpoint=None))
            raise _SimulatedCrash("tool result committed while the Checkpoint stayed behind")
        await self._journal.commit(commit)


def _has_event(*event_types: EventType):
    def predicate(commit: JournalCommit) -> bool:
        return any(event.event_type in event_types for event in commit.events)

    return predicate


def test_scripted_run_commits_fact_cursor_with_the_loop_state() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=FakeModelA())
        context = make_context()
        outcome = await harness.runtime.run(make_run_request(), context)

        assert outcome.state.status is RunStatus.SUCCEEDED
        checkpoint = await harness.journal.load_checkpoint(context.run_id)
        assert checkpoint is not None
        control = checkpoint.serialized_control_state
        assert control["decision"]["kind"] == "final"
        assert control["pending_proposals"] == ()
        assert control["tool_calls"] == 1
        assert len(control["observation_refs"]) == 1

        events = await harness.journal.list_events(context.run_id)
        fact_sequences = [
            event.sequence
            for event in events
            if event.event_type
            in {
                EventType.RUN_STARTED,
                EventType.MODEL_COMPLETED,
                EventType.TOOL_COMPLETED,
                EventType.TOOL_FAILED,
            }
        ]
        assert control["consumed_fact_sequence"] == fact_sequences[-1]

    asyncio.run(scenario())


def test_finalized_streamed_proposal_recovers_after_completion_commit_failure() -> None:
    async def scenario() -> None:
        journal = InMemoryRunJournal()
        model = FakeModelA()
        proxy = _CommitProxy(journal, fail_before=_has_event(EventType.MODEL_COMPLETED))
        budget = make_budget(
            max_model_calls=8,
            max_tool_calls=8,
            max_steps=20,
            max_input_tokens=16_384,
            max_output_tokens=4096,
        )
        crashing = make_runtime(model=model, journal=proxy, budget=budget)
        context = make_context()

        with pytest.raises(_SimulatedCrash):
            await crashing.runtime.run(make_run_request(), context)

        assert len(model.requests) == 1
        assert len(crashing.tool.invocations) == 1

        resumed = make_runtime(model=FakeModelA(), journal=journal, budget=budget)
        outcome = await resumed.runtime.resume(make_run_request(), context)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.final_answer is not None
        retried, next_turn = resumed.tool.invocations
        assert retried.invocation_id == crashing.tool.invocations[0].invocation_id
        assert retried.attempt == 2
        assert next_turn.invocation_id != retried.invocation_id
        assert next_turn.attempt == 1
        assert outcome.model_requests[0].model_call_id != model.requests[0].model_call_id

    asyncio.run(scenario())


def test_crash_after_tool_fact_commit_resumes_without_replaying_the_tool() -> None:
    async def scenario() -> None:
        journal = InMemoryRunJournal()
        model = FakeModelA()
        proxy = _CommitProxy(journal, fail_after=_has_event(EventType.TOOL_COMPLETED))
        crashing = make_runtime(model=model, journal=proxy)
        context = make_context()

        with pytest.raises(_SimulatedCrash):
            await crashing.runtime.run(make_run_request(), context)
        assert len(crashing.tool.invocations) == 1

        resumed = make_runtime(model=model, journal=journal)
        outcome = await resumed.runtime.resume(make_run_request(), context)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(crashing.tool.invocations) == 1
        assert len(model.requests) == 2
        checkpoint = await journal.load_checkpoint(context.run_id)
        assert checkpoint is not None
        control = checkpoint.serialized_control_state
        assert len(control["observation_refs"]) == 1
        events = await journal.list_events(context.run_id)
        fact_sequences = [
            event.sequence
            for event in events
            if event.event_type
            in {
                EventType.RUN_STARTED,
                EventType.MODEL_COMPLETED,
                EventType.TOOL_COMPLETED,
                EventType.TOOL_FAILED,
            }
        ]
        assert control["consumed_fact_sequence"] == fact_sequences[-1]

    asyncio.run(scenario())


def test_finish_transaction_failure_keeps_the_run_non_terminal_until_resume() -> None:
    async def scenario() -> None:
        journal = InMemoryRunJournal()
        model = FakeModelA()
        proxy = _CommitProxy(journal, fail_before=_has_event(EventType.RUN_COMPLETED))
        crashing = make_runtime(model=model, journal=proxy)
        context = make_context()

        with pytest.raises(_SimulatedCrash):
            await crashing.runtime.run(make_run_request(), context)
        state = await journal.load_run(context.run_id)
        assert state is not None
        assert state.status is not RunStatus.SUCCEEDED

        resumed = make_runtime(model=model, journal=journal)
        outcome = await resumed.runtime.resume(make_run_request(), context)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.final_answer is not None
        assert len(model.requests) == 2

    asyncio.run(scenario())


def test_policy_rejection_is_a_committed_loop_fact_not_a_tool_call() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=FakeModelA())
        context = make_context(capability_allowlist=())
        outcome = await harness.runtime.run(make_run_request(), context)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert harness.tool.invocations == ()
        events = await harness.journal.list_events(context.run_id)
        assert any(event.event_type == EventType.TOOL_FAILED for event in events)
        checkpoint = await harness.journal.load_checkpoint(context.run_id)
        assert checkpoint is not None
        control = checkpoint.serialized_control_state
        assert control["tool_calls"] == 0
        assert len(control["observation_refs"]) == 1
        assert control["tool_result_refs"][0]["status"] == ToolStatus.REJECTED.value

    asyncio.run(scenario())


def test_rejected_result_after_dispatch_counts_as_a_tool_call_during_recovery() -> None:
    async def scenario() -> None:
        journal = InMemoryRunJournal()
        model = FakeModelA()
        tool = _RejectedAfterDispatchTool()
        proxy = _CrashWithStaleToolResultCheckpoint(journal)
        crashing = make_runtime(model=model, tool=tool, journal=proxy)
        context = make_context()

        with pytest.raises(_SimulatedCrash, match="Checkpoint stayed behind"):
            await crashing.runtime.run(make_run_request(), context)

        resumed = make_runtime(model=model, tool=tool, journal=journal)
        outcome = await resumed.runtime.resume(make_run_request(), context)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert tool.invocations == 1
        checkpoint = await journal.load_checkpoint(context.run_id)
        assert checkpoint is not None
        assert checkpoint.serialized_control_state["tool_calls"] == 1
        assert (
            checkpoint.serialized_control_state["tool_result_refs"][0]["status"]
            == ToolStatus.REJECTED.value
        )

    asyncio.run(scenario())
