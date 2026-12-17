"""C5: crash-window recovery around a committed in-Run LLM summary.

The Journal summary fact and the application Transcript summary store are two
different stores. These tests pin down the two safe recovery outcomes:

* committed fact, summary not yet projected -> fail closed with
  ``context_summary_persistence_missing`` (covered by the existing W9 test);
* committed fact, summary projected and saved -> resume continues the same Run
  with the new compaction epoch instead of replaying the covered history.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

from tests.harness.batch02_support import make_budget, make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.context import ContextSummaryRequest, MessageRole, SourceKind
from harness_core.contracts.execution import RunStatus, StepStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)


class _ProcessStop(BaseException):
    pass


class _CrashAfterSummaryCompletion:
    """Simulated process exit immediately after the durable summary fact."""

    def __init__(self, journal) -> None:
        self._journal = journal
        self._armed = True

    def __getattr__(self, name):
        return getattr(self._journal, name)

    async def commit(self, command):
        result = await self._journal.commit(command)
        control = command.checkpoint.serialized_control_state
        if self._armed and control.get("context_summary_status") == "completed":
            self._armed = False
            raise _ProcessStop
        return result


def _turn(content: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
    )


def _entries(count: int = 10) -> tuple[TranscriptEntry, ...]:
    return tuple(
        TranscriptEntry(
            entry_id=f"entry-{index}",
            run_id=f"seed-run-{index}",
            role=MessageRole.USER if index % 2 else MessageRole.ASSISTANT,
            content=f"conversation fact {index} reference-{index}",
        )
        for index in range(1, count + 1)
    )


def _summary_request(
    entries: tuple[TranscriptEntry, ...],
    *,
    covered: int = 2,
) -> ContextSummaryRequest:
    """ADR-0032：应用层不再自动产生摘要请求，测试显式构造一个等价请求。"""

    covered_entries = entries[:covered]
    return ContextSummaryRequest(
        summary_version=1,
        source_version=SessionContextProjection._entries_version(covered_entries),
        entry_refs=tuple(entry.entry_id for entry in covered_entries),
        source_messages=tuple(entry.as_context_message() for entry in covered_entries),
    )


def test_resume_continues_after_committed_summary_is_projected() -> None:
    async def scenario() -> None:
        proposal = ToolProposal(
            proposal_id="recovery-search-proposal",
            capability_id="anime",
            capability_version="1.0.0",
            action_id="search",
            arguments={"query": "科幻"},
        )
        model = ScriptedModel(
            provider_id="c5-summary-recovery",
            model_id="summary-recovery-script",
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                ),
                _turn("derived summary"),
                _turn("answer after saved summary"),
            ),
            capabilities=replace(fake_model_capabilities(), supports_stream=False),
        )
        journal = InMemoryRunJournal()
        crash_journal = _CrashAfterSummaryCompletion(journal)
        transcript = InMemoryTranscript()
        transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
        for entry in _entries():
            transcript.append("session-1", entry)
        projection = SessionContextProjection(transcript).project(
            "session-1", transcript.snapshot("session-1")
        )
        summary_request = _summary_request(_entries())
        runtime = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=FakeReadOnlySearchTool(),
            journal=crash_journal,
            budget=make_budget(max_model_calls=6, max_input_tokens=20_000, max_steps=12),
        )
        request = make_run_request(
            session_id="session-1",
            client_request_id="c5-summary-recovery",
        )
        context = make_context(run_id="c5-summary-recovery")

        try:
            await runtime.runtime.run(
                request,
                context,
                history=projection.messages,
                summary_request=summary_request,
            )
        except _ProcessStop:
            pass
        else:
            raise AssertionError("expected simulated process stop after durable summary fact")

        checkpoint = await journal.load_checkpoint(context.run_id)
        assert checkpoint is not None
        control = checkpoint.serialized_control_state
        assert control["context_summary_status"] == "completed"
        # The application store persists the summary after the fact (e.g. just
        # before the crash), so the next projection already contains it.
        SessionContextProjection(transcript).save_summary(
            "session-1",
            summary_request,
            text="derived summary",
            model_call_id=control["context_summary_model_call_id"],
        )
        resumed_projection = SessionContextProjection(transcript).project(
            "session-1", transcript.snapshot("session-1")
        )
        assert any(
            message.source.kind is SourceKind.SESSION_SUMMARY
            for message in resumed_projection.messages
        )

        resumed = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=FakeReadOnlySearchTool(),
            journal=journal,
        )
        outcome = await resumed.runtime.resume(
            request,
            context,
            history=resumed_projection.messages,
            summary_request=None,
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "answer after saved summary"
        assert len(model.requests) == 3
        # The covered original history never leaves the authoritative Transcript.
        raw = transcript.snapshot("session-1")
        assert any(entry.content == "conversation fact 1 reference-1" for entry in raw)
        # 恢复不重复注入：恢复后摘要只投影一次，来源引用唯一，不重放已覆盖历史。
        resumed_refs = [block.source.ref_id for block in outcome.snapshots[0].blocks]
        assert len(resumed_refs) == len(set(resumed_refs))
        summary_blocks = [
            block
            for block in outcome.snapshots[0].blocks
            if block.source.kind is SourceKind.SESSION_SUMMARY
        ]
        assert len(summary_blocks) == 1
        resumed_request = model.requests[-1]
        assert (
            sum("derived summary" in message.content for message in resumed_request.messages) == 1
        )
        assert (
            sum(
                "conversation fact 1 reference-1" in message.content
                for message in resumed_request.messages
            )
            == 0
        )

    asyncio.run(scenario())


def test_resume_after_summary_started_emits_failed_compaction_event() -> None:
    """A crash while the summary call was in flight fails closed, not silently."""

    async def scenario() -> None:
        proposal = ToolProposal(
            proposal_id="started-search-proposal",
            capability_id="anime",
            capability_version="1.0.0",
            action_id="search",
            arguments={"query": "科幻"},
        )
        model = ScriptedModel(
            provider_id="c5-summary-started",
            model_id="summary-started-script",
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                ),
                _turn("derived summary"),
                _turn("unused"),
            ),
            capabilities=replace(fake_model_capabilities(), supports_stream=False),
        )
        journal = InMemoryRunJournal()
        crash_journal = _CrashAfterSummaryStarted(journal)
        transcript = InMemoryTranscript()
        transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
        for entry in _entries():
            transcript.append("session-1", entry)
        projection = SessionContextProjection(transcript).project(
            "session-1", transcript.snapshot("session-1")
        )
        summary_request = _summary_request(_entries())
        runtime = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=FakeReadOnlySearchTool(),
            journal=crash_journal,
            budget=make_budget(max_model_calls=6, max_input_tokens=20_000, max_steps=12),
        )
        request = make_run_request(
            session_id="session-1",
            client_request_id="c5-summary-started",
        )
        context = make_context(run_id="c5-summary-started")

        try:
            await runtime.runtime.run(
                request,
                context,
                history=projection.messages,
                summary_request=summary_request,
            )
        except _ProcessStop:
            pass
        else:
            raise AssertionError("expected simulated process stop after summary started fact")

        checkpoint = await journal.load_checkpoint(context.run_id)
        assert checkpoint is not None
        assert checkpoint.serialized_control_state["context_summary_status"] == "started"

        resumed = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=FakeReadOnlySearchTool(),
            journal=journal,
        )
        outcome = await resumed.runtime.resume(
            request,
            context,
            history=projection.messages,
            summary_request=projection.summary_request,
        )

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.state.terminal_error == "context_summary_unknown"
        failed = [
            event
            for event in outcome.events
            if str(event.event_type) == "context.compaction.failed"
        ]
        assert len(failed) == 1
        assert failed[0].payload["error_code"] == "run_interrupted"
        # The crash happened before the summary model call was dispatched, and the resumed Run
        # fails closed: exactly the pre-crash main model call, no summary retry.
        assert len(model.requests) == 1
        # The durable started fact also carries an unfinished Step and a reserved model call;
        # the controlled failure must settle both or the terminal checkpoint stays inconsistent.
        assert all(step.status is not StepStatus.STARTED for step in outcome.steps)
        resumed_checkpoint = await journal.load_checkpoint(context.run_id)
        assert resumed_checkpoint is not None
        assert resumed_checkpoint.budget_snapshot.reserved_model_calls == 0
        # One completed main call before the crash plus the settled, indeterminate summary call.
        assert resumed_checkpoint.budget_snapshot.used_model_calls == 2
        assert any(str(event.event_type) == "model.failed" for event in outcome.events)

    asyncio.run(scenario())


class _CrashAfterSummaryStarted:
    """Simulated process exit immediately after the summary Started fact."""

    def __init__(self, journal) -> None:
        self._journal = journal
        self._armed = True

    def __getattr__(self, name):
        return getattr(self._journal, name)

    async def commit(self, command):
        result = await self._journal.commit(command)
        control = command.checkpoint.serialized_control_state
        if self._armed and control.get("context_summary_status") == "started":
            self._armed = False
            raise _ProcessStop
        return result


def test_resume_started_summary_without_projection_request_fails_closed() -> None:
    """A started summary is settled even when the application cannot re-supply the request.

    The proactive summary request is Runtime-originated, so a later resume may legitimately
    have no matching projection request. The committed started fact still makes the model
    result unknown: the W9 contract requires ``context_summary_unknown`` instead of silently
    downgrading the Run to a source-mismatch failure and continuing.
    """

    async def scenario() -> None:
        proposal = ToolProposal(
            proposal_id="started-no-request-proposal",
            capability_id="anime",
            capability_version="1.0.0",
            action_id="search",
            arguments={"query": "科幻"},
        )
        model = ScriptedModel(
            provider_id="c5-summary-started-no-request",
            model_id="summary-started-no-request-script",
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                ),
                _turn("derived summary"),
                _turn("unused"),
            ),
            capabilities=replace(fake_model_capabilities(), supports_stream=False),
        )
        journal = InMemoryRunJournal()
        crash_journal = _CrashAfterSummaryStarted(journal)
        transcript = InMemoryTranscript()
        transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
        for entry in _entries():
            transcript.append("session-1", entry)
        projection = SessionContextProjection(transcript).project(
            "session-1", transcript.snapshot("session-1")
        )
        summary_request = _summary_request(_entries())
        runtime = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=FakeReadOnlySearchTool(),
            journal=crash_journal,
            budget=make_budget(max_model_calls=6, max_input_tokens=20_000, max_steps=12),
        )
        request = make_run_request(
            session_id="session-1",
            client_request_id="c5-summary-started-no-request",
        )
        context = make_context(run_id="c5-summary-started-no-request")

        try:
            await runtime.runtime.run(
                request,
                context,
                history=projection.messages,
                summary_request=summary_request,
            )
        except _ProcessStop:
            pass
        else:
            raise AssertionError("expected simulated process stop after summary started fact")

        resumed = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=FakeReadOnlySearchTool(),
            journal=journal,
        )
        outcome = await resumed.runtime.resume(
            request,
            context,
            history=projection.messages,
            summary_request=None,
        )

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.state.terminal_error == "context_summary_unknown"
        compact_failures = [
            event
            for event in outcome.events
            if str(event.event_type) == "context.compaction.failed"
        ]
        assert compact_failures
        assert all(
            event.payload["error_code"] != "context_summary_source_unavailable"
            for event in compact_failures
        )
        assert all(step.status is not StepStatus.STARTED for step in outcome.steps)
        resumed_checkpoint = await journal.load_checkpoint(context.run_id)
        assert resumed_checkpoint is not None
        assert resumed_checkpoint.budget_snapshot.reserved_model_calls == 0
        # One completed main call before the crash plus the settled, indeterminate summary call.
        assert resumed_checkpoint.budget_snapshot.used_model_calls == 2

    asyncio.run(scenario())
