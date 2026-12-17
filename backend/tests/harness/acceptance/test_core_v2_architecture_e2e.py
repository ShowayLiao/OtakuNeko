from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.codec import digest_json
from harness_core.contracts.context import MessageRole, SourceKind
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.journal import CommitResult, JournalCommit, LoopFactRecord
from harness_core.contracts.memory import MemoryQuery, MemoryQueryResult, MemoryRecord
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.session import CancelCommandReceipt, CancelRunCommand, CommandActor
from harness_core.contracts.tools import ToolStatus
from harness_core.ports.journal import RunJournalPort


class _InjectedProcessCrash(BaseException):
    pass


class _CrashOnceJournal:
    def __init__(
        self,
        journal: RunJournalPort,
        *,
        after_fact_type: str | None = None,
        before_result_commit: bool = False,
    ) -> None:
        self._journal = journal
        self._after_fact_type = after_fact_type
        self._before_result_commit = before_result_commit
        self._crashed = False

    def __getattr__(self, name: str):
        return getattr(self._journal, name)

    async def load_checkpoint(self, run_id: str):
        return await self._journal.load_checkpoint(run_id)

    async def accept_fact(self, fact: LoopFactRecord) -> LoopFactRecord:
        accepted = await self._journal.accept_fact(fact)
        if not self._crashed and fact.fact_type == self._after_fact_type:
            self._crashed = True
            raise _InjectedProcessCrash
        return accepted

    async def commit(self, commit: JournalCommit) -> CommitResult:
        if not self._crashed and self._before_result_commit and commit.invocation_results:
            self._crashed = True
            raise _InjectedProcessCrash
        return await self._journal.commit(commit)


class _CrashAfterFactCommit:
    """Durably accept a fact, then crash the process on the Nth matching fact."""

    def __init__(self, journal: RunJournalPort, *, fact_type: str, after: int = 1) -> None:
        self._journal = journal
        self._fact_type = fact_type
        self._after = after
        self._matched = 0

    def __getattr__(self, name: str):
        return getattr(self._journal, name)

    async def load_checkpoint(self, run_id: str):
        return await self._journal.load_checkpoint(run_id)

    async def accept_fact(self, fact: LoopFactRecord) -> LoopFactRecord:
        accepted = await self._journal.accept_fact(fact)
        if fact.fact_type == self._fact_type:
            self._matched += 1
            if self._matched >= self._after:
                self._after = 10**9
                raise _InjectedProcessCrash
        return accepted

    async def commit(self, commit: JournalCommit) -> CommitResult:
        return await self._journal.commit(commit)


def _memory_record(**overrides: Any) -> MemoryRecord:
    fixture = Path(__file__).parents[1] / "fixtures" / "contracts" / "vertical_slice.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))["memory_record"]
    return replace(MemoryRecord.from_dict(data), **overrides)


class _SwitchingMemory:
    def __init__(self, batches: tuple[tuple[MemoryRecord, ...], ...]) -> None:
        self._batches = batches
        self.calls = 0

    async def query(self, request: MemoryQuery, context: Any) -> MemoryQueryResult:
        batch = self._batches[min(self.calls, len(self._batches) - 1)]
        self.calls += 1
        return MemoryQueryResult(
            records=batch,
            source_refs=(),
            query_strategy="r11-resume-memory",
            retrieval_policy_version="r11-resume-memory-v1",
        )


class _FailAssistantOnceTranscript(InMemoryTranscript):
    def __init__(self) -> None:
        super().__init__()
        self.fail_assistant_once = True

    def append(self, session_id: str, entry: TranscriptEntry) -> None:
        if entry.role is MessageRole.ASSISTANT and self.fail_assistant_once:
            self.fail_assistant_once = False
            raise OSError("injected transcript assistant write failure")
        super().append(session_id, entry)


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read", "session:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _final(content: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
    )


def _tool_turn() -> ScriptedTurn:
    proposal = ToolProposal(
        proposal_id="e2e-search-proposal",
        capability_id=FAKE_SEARCH_CAPABILITY.capability_id,
        capability_version=FAKE_SEARCH_CAPABILITY.capability_version,
        action_id=FAKE_SEARCH_CAPABILITY.action_id,
        arguments={"query": "space"},
    )
    return ScriptedTurn(
        decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )


def _model(*turns: ScriptedTurn, streaming: bool = True) -> ScriptedModel:
    capabilities = fake_model_capabilities()
    if not streaming:
        capabilities = replace(capabilities, supports_stream=False)
    return ScriptedModel(
        provider_id="w9-e2e-fake",
        model_id="scripted-e2e",
        turns=turns,
        capabilities=capabilities,
    )


def _session_service(
    model: ScriptedModel,
    *,
    transcript: InMemoryTranscript | None = None,
    journal=None,
    memory_reader=None,
):
    harness = make_runtime(
        model=model,
        definitions=(FAKE_SEARCH_CAPABILITY,),
        tool=FakeReadOnlySearchTool(),
        journal=journal,
        memory_reader=memory_reader,
    )
    counter = iter(range(1, 1000))
    sessions = SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        transcript=transcript,
        id_factory=lambda prefix: f"{prefix}-{next(counter)}",
        clock=lambda: FIXED_NOW,
    )
    return sessions, harness


def test_session_runtime_stream_tool_observation_and_next_run_share_owned_history() -> None:
    async def scenario() -> None:
        model = _model(_tool_turn(), _final("tool answer"), _final("second run answer"))
        tool = FakeReadOnlySearchTool()
        harness = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=tool,
        )
        counter = iter(range(1, 1000))
        service = SessionService(
            runtime=harness.runtime,
            journal=harness.journal,
            id_factory=lambda prefix: f"{prefix}-{next(counter)}",
            clock=lambda: FIXED_NOW,
        )
        identity = _identity()
        session = service.create_session(identity)

        first = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="e2e-request-1",
                text="search the catalog",
            ),
        )
        assert first.state.status is RunStatus.SUCCEEDED
        assert len(tool.invocations) == 1
        invocation = tool.invocations[0]
        result = await harness.journal.load_result(invocation.invocation_id)
        assert result is not None and result.status is ToolStatus.SUCCEEDED
        assert len(first.observations) == 1
        next_snapshot_refs = {block.source.ref_id for block in first.snapshots[1].blocks}
        assert invocation.invocation_id in next_snapshot_refs
        assert any(
            event.event_type == EventType.TOOL_COMPLETED
            and event.payload.get("invocation_id") == invocation.invocation_id
            for event in first.events
        )
        assert all("space" not in repr(event.payload) for event in first.events)

        second = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="e2e-request-2",
                text="continue the session",
            ),
        )
        assert second.state.status is RunStatus.SUCCEEDED
        assert len(tool.invocations) == 1
        history_refs = {
            block.source.ref_id
            for block in second.snapshots[0].blocks
            if block.source.kind is SourceKind.SESSION_HISTORY
        }
        assert f"{first.state.run_id}:user" in history_refs
        assert f"{first.state.run_id}:assistant" in history_refs

    asyncio.run(scenario())


def test_resume_replays_accepted_model_fact_without_repeating_model_call(tmp_path) -> None:
    async def scenario() -> None:
        backing = SQLiteRunJournal(tmp_path / "accepted-fact-journal.sqlite3")
        journal = _CrashOnceJournal(backing, after_fact_type="ModelCompletedCommitted")
        model = _model(_final("committed answer"), _final("must not be called"))
        service, _ = _session_service(model, journal=journal)
        identity = _identity()
        session = service.create_session(identity)
        request = make_run_request(
            session_id=session.session_id,
            client_request_id="e2e-fact-crash",
            text="crash after model fact",
        )

        with pytest.raises(_InjectedProcessCrash):
            await service.run(identity, request)

        view = (await service.list_runs(identity, session.session_id))[0]
        assert view.state is not None and view.state.status is RunStatus.RUNNING
        outcome = await service.resume_run(identity, view.run_id, request)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "committed answer"
        assert len(model.requests) == 1
        assert any(
            entry.entry_id == f"{view.run_id}:assistant"
            for entry in await service.get_transcript(identity, session.session_id)
        )
        backing.close()

    asyncio.run(scenario())


def test_resume_replays_tool_result_fact_after_journal_result_commit_failure(tmp_path) -> None:
    async def scenario() -> None:
        backing = SQLiteRunJournal(tmp_path / "result-fact-journal.sqlite3")
        journal = _CrashOnceJournal(backing, before_result_commit=True)
        model = _model(_tool_turn(), _final("recovered tool answer"))
        service, harness = _session_service(model, journal=journal)
        identity = _identity()
        session = service.create_session(identity)
        request = make_run_request(
            session_id=session.session_id,
            client_request_id="e2e-result-crash",
            text="perform a read and recover",
        )

        with pytest.raises(_InjectedProcessCrash):
            await service.run(identity, request)

        view = (await service.list_runs(identity, session.session_id))[0]
        assert view.state is not None and view.state.status is RunStatus.RUNNING
        outcome = await service.resume_run(identity, view.run_id, request)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(harness.tool.invocations) == 1
        invocation = harness.tool.invocations[0]
        result = await backing.load_result(invocation.invocation_id)
        assert result is not None and result.status is ToolStatus.SUCCEEDED
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "recovered tool answer"
        backing.close()

    asyncio.run(scenario())


def test_terminal_answer_repairs_transcript_after_assistant_append_failure() -> None:
    async def scenario() -> None:
        transcript = _FailAssistantOnceTranscript()
        model = _model(_final("journal-owned answer"))
        service, harness = _session_service(model, transcript=transcript)
        identity = _identity()
        session = service.create_session(identity)
        request = make_run_request(
            session_id=session.session_id,
            client_request_id="e2e-transcript-failure",
            text="write the answer after commit",
        )

        with pytest.raises(OSError, match="transcript assistant write failure"):
            await service.run(identity, request)

        state = (await service.list_runs(identity, session.session_id))[0].state
        assert state is not None and state.status is RunStatus.SUCCEEDED
        saved = await harness.journal.load_final_answer(state.run_id)
        assert saved is not None and saved.content == "journal-owned answer"

        entries = await service.get_transcript(identity, session.session_id)
        assistants = [entry for entry in entries if entry.role is MessageRole.ASSISTANT]
        assert len(assistants) == 1
        assert assistants[0].content == "journal-owned answer"

    asyncio.run(scenario())


def test_persisted_cancel_settles_open_model_stream_on_resume(tmp_path) -> None:
    async def scenario() -> None:
        backing = SQLiteRunJournal(tmp_path / "cancel-open-stream-journal.sqlite3")
        journal = _CrashOnceJournal(backing, after_fact_type="StreamedToolProposalCommitted")
        model = _model(_tool_turn(), _final("must not be called"))
        service, _ = _session_service(model, journal=journal)
        identity = _identity()
        session = service.create_session(identity)
        request = make_run_request(
            session_id=session.session_id,
            client_request_id="e2e-cancel-open-stream",
            text="crash mid-stream then cancel",
        )

        with pytest.raises(_InjectedProcessCrash):
            await service.run(identity, request)

        state = (await service.list_runs(identity, session.session_id))[0].state
        assert state is not None and state.status is RunStatus.RUNNING
        command = CancelRunCommand(
            command_id="cancel-open-stream",
            expected_state_version=state.state_version,
            actor=CommandActor(
                principal_id="user-1",
                tenant_id="tenant-1",
                session_id=session.session_id,
            ),
            run_id=state.run_id,
        )
        await backing.save_cancel_receipt(
            CancelCommandReceipt(
                command_id=command.command_id,
                command_digest=digest_json(command.to_dict()),
                run_id=state.run_id,
                state=state,
            )
        )

        outcome = await service.resume_run(identity, state.run_id, request)

        assert outcome.state.status is RunStatus.CANCELLED
        durable = await backing.load_run(state.run_id)
        assert durable is not None and durable.status is RunStatus.CANCELLED
        assert len(model.requests) == 1
        backing.close()

    asyncio.run(scenario())


def test_resume_replays_timeline_revisions_without_repeating_tool_work(tmp_path) -> None:
    async def scenario() -> None:
        original = _memory_record(memory_id="m-r11-resume", content="偏好：科幻题材。", version=1)
        corrected = replace(original, content="偏好：奇幻题材。", version=2)
        memory = _SwitchingMemory(((original,), (corrected,)))
        backing = SQLiteRunJournal(tmp_path / "r11-timeline-resume.sqlite3")
        journal = _CrashAfterFactCommit(backing, fact_type="ModelCompletedCommitted", after=2)
        model = _model(_tool_turn(), _final("resumed after timeline replay"))
        service, harness = _session_service(model, journal=journal, memory_reader=memory)
        identity = _identity()
        session = service.create_session(identity)
        request = make_run_request(
            session_id=session.session_id,
            client_request_id="e2e-r11-timeline-resume",
            text="search with memory",
        )

        with pytest.raises(_InjectedProcessCrash):
            await service.run(identity, request)

        run_view = (await service.list_runs(identity, session.session_id))[0]
        assert run_view.state is not None and run_view.state.status is RunStatus.RUNNING
        outcome = await service.resume_run(identity, run_view.run_id, request)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "resumed after timeline replay"
        # The observed tool call is journaled work: replay never invokes the tool again.
        assert len(harness.tool.invocations) == 1
        assert len(model.requests) == 2
        resumed = "".join(message.content for message in model.requests[-1].messages)
        assert corrected.content in resumed
        assert original.content not in resumed
        # Visible order: the user input the Run observed precedes the tool observation.
        user_position = resumed.index("search with memory")
        tool_position = resumed.index("space", user_position)
        assert user_position < tool_position
        entries = await service.get_transcript(identity, session.session_id)
        assert [entry.role for entry in entries] == [MessageRole.USER, MessageRole.ASSISTANT]
        assert entries[-1].content == "resumed after timeline replay"
        backing.close()

    asyncio.run(scenario())
