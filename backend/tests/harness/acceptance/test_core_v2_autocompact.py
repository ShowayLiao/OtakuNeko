from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import replace

from tests.harness.batch02_support import make_budget, make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_context

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import (
    InMemoryTranscript,
    TranscriptEntry,
)
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.context import (
    ContextSummaryRequest,
    MessageRole,
    SourceKind,
    TrustLabel,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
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


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"session:read"}),
        capability_allowlist=frozenset(),
        policy_version="policy-1",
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


def _turn(content: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
    )


def _summary_request(
    entries: tuple[TranscriptEntry, ...],
    *,
    covered: int = 2,
    summary_version: int = 1,
) -> ContextSummaryRequest:
    """ADR-0032：应用层不再自动生成摘要请求，测试按旧流程手工构造等价请求。"""

    covered_entries = entries[:covered]
    return ContextSummaryRequest(
        summary_version=summary_version,
        source_version=SessionContextProjection._entries_version(covered_entries),
        entry_refs=tuple(entry.entry_id for entry in covered_entries),
        source_messages=tuple(entry.as_context_message() for entry in covered_entries),
    )


async def _long_session(model: ScriptedModel, *, budget=None):
    harness = make_runtime(model=model, budget=budget)
    transcript = InMemoryTranscript()
    counter = iter(range(1, 1000))
    service = SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        transcript=transcript,
        id_factory=lambda prefix: f"{prefix}-{next(counter)}",
        clock=lambda: FIXED_NOW,
    )
    identity = _identity()
    session = service.create_session(identity)
    for index in range(5):
        seed = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id=f"w9-seed-{index}",
                text=f"conversation fact {index} reference-{index}",
            ),
        )
        assert seed.state.status is RunStatus.SUCCEEDED
    return service, harness, transcript, identity, session


def test_projection_keeps_transcript_immutable_and_builds_versioned_sources() -> None:
    transcript = InMemoryTranscript()
    transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
    raw_entries = _entries()
    for entry in raw_entries:
        transcript.append("session-1", entry)

    projection = SessionContextProjection(transcript)
    first = projection.project("session-1", transcript.snapshot("session-1"))

    # ADR-0032：投影不再按条数阈值请求摘要，全量原文直接进入上下文。
    assert first.summary_request is None
    assert [message.source.kind for message in first.messages] == [
        *(SourceKind.SESSION_HISTORY for _ in range(10)),
    ]
    assert all(message.trust is TrustLabel.UNTRUSTED_DATA for message in first.messages)

    request = _summary_request(raw_entries)
    projection.save_summary(
        "session-1",
        request,
        text="Important decisions from the first two entries.",
        model_call_id="model-summary-1",
    )
    second = projection.project("session-1", transcript.snapshot("session-1"))

    assert [message.source.kind for message in second.messages] == [
        SourceKind.SESSION_SUMMARY,
        SourceKind.SESSION_INDEX,
        *(SourceKind.SESSION_HISTORY for _ in range(8)),
    ]
    assert second.messages[0].source.ref_id == "summary:session-1:1"
    assert second.messages[1].source.ref_id.startswith("index:session-1:")
    assert second.summary_request is None
    # The transcript stays immutable apart from the durable position assigned on
    # append (position is part of the read/unread contract); summary projections
    # never rewrite or reorder conversation entries.
    assert transcript.snapshot("session-1") == tuple(
        replace(entry, position=index + 1) for index, entry in enumerate(raw_entries)
    )


def test_sqlite_transcript_migrates_and_reopens_derived_context(tmp_path) -> None:
    path = tmp_path / "legacy-transcript.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE application_sessions (
            session_id TEXT PRIMARY KEY, principal_id TEXT NOT NULL, tenant_id TEXT NOT NULL
        );
        CREATE TABLE transcript_entries (
            session_id TEXT NOT NULL REFERENCES application_sessions(session_id) ON DELETE CASCADE,
            position INTEGER NOT NULL CHECK (position > 0), entry_id TEXT NOT NULL,
            run_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL,
            schema_version TEXT NOT NULL, PRIMARY KEY (session_id, entry_id),
            UNIQUE (session_id, position)
        );
        INSERT INTO application_sessions VALUES ('session-1', 'user-1', 'tenant-1');
        INSERT INTO transcript_entries VALUES (
            'session-1', 1, 'entry-1', 'seed-run-1', 'user',
            'conversation fact 1 reference-1', '1.0'
        );
        PRAGMA user_version = 1;
        """
    )
    connection.close()

    with SQLiteTranscript(path) as transcript:
        assert transcript.snapshot("session-1")[0].entry_id == "entry-1"
        for entry in _entries()[1:]:
            transcript.append("session-1", entry)
        projection = SessionContextProjection(transcript)
        result = projection.project("session-1", transcript.snapshot("session-1"))
        assert result.summary_request is None
        request = _summary_request(tuple(transcript.snapshot("session-1")))
        projection.save_summary(
            "session-1",
            request,
            text="Summary preserved across reopen.",
            model_call_id="model-summary-1",
        )
        expected_index = transcript.load_index("session-1")
        expected_summary = transcript.load_summary("session-1")
        raw_before_close = transcript.snapshot("session-1")
        assert expected_index is not None
        assert expected_summary is not None
        assert expected_summary.source_version == request.source_version

    with SQLiteTranscript(path) as reopened:
        assert reopened.snapshot("session-1") == raw_before_close
        assert reopened.load_index("session-1") == expected_index
        assert reopened.load_summary("session-1") == expected_summary


def test_runtime_summarizes_within_run_budget_and_next_turn_uses_all_sources() -> None:
    async def scenario() -> None:
        model = ScriptedModel(
            provider_id="w9-fake",
            model_id="summary-script",
            turns=(_turn("normal answer"), _turn("summary one")),
            capabilities=fake_model_capabilities(),
            per_run=True,
        )
        _service, harness, transcript, _principal, session = await _long_session(
            model,
            budget=make_budget(max_model_calls=3, max_input_tokens=20_000, max_steps=8),
        )
        raw_before_summary = transcript.snapshot(session.session_id)
        assert len(raw_before_summary) == 10
        projector = SessionContextProjection(transcript)
        projection = projector.project(session.session_id, raw_before_summary)
        request = _summary_request(raw_before_summary)

        first = await harness.runtime.run(
            make_run_request(
                session_id=session.session_id,
                client_request_id="w9-request-6",
                text="sixth current turn",
            ),
            make_context(run_id="w9-request-6", session_id=session.session_id),
            history=projection.messages,
            summary_request=request,
        )
        assert first.state.status is RunStatus.SUCCEEDED
        assert first.context_summary is not None
        assert len(first.model_requests) == 2
        assert first.state.budget_snapshot.used_model_calls == 2
        started_events = [
            event for event in first.events if event.event_type == EventType.MODEL_STARTED
        ]
        assert len(started_events) == 2
        for event in started_events:
            versions = event.payload["context_source_versions"]
            assert versions["session_history_version"]
            assert isinstance(versions["journal_cursor"], int)
            assert versions["memory_scope_version"]
            assert versions["visible_tool_definitions_version"]
            assert versions["policy_template_version"]
            assert versions["run_budget_version"]
            assert versions["compaction_policy_version"]
            assert "conversation fact 0" not in repr(event.payload)
        # ADR-0032：Runtime 仍产出摘要候选，持久化由应用层提交；这里显式模拟提交。
        projector.save_summary(
            session.session_id,
            request,
            text="derived summary",
            model_call_id=first.context_summary.model_call_id,
        )
        saved = transcript.load_summary(session.session_id)
        assert saved is not None
        assert saved.model_call_id == first.context_summary.model_call_id
        latest_refs = tuple(
            entry.entry_id for entry in transcript.snapshot(session.session_id)[-2:]
        )

        second_projection = SessionContextProjection(transcript).project(
            session.session_id, transcript.snapshot(session.session_id)
        )
        second = await harness.runtime.run(
            make_run_request(
                session_id=session.session_id,
                client_request_id="w9-request-7",
                text="seventh current turn",
            ),
            make_context(run_id="w9-request-7", session_id=session.session_id),
            history=second_projection.messages,
        )
        assert second.state.status is RunStatus.SUCCEEDED
        assert second.snapshots
        kinds = [block.source.kind for block in second.snapshots[0].blocks]
        assert SourceKind.SESSION_SUMMARY in kinds
        assert SourceKind.SESSION_INDEX in kinds
        assert kinds.count(SourceKind.SESSION_HISTORY) >= 6
        included_refs = {block.source.ref_id for block in second.snapshots[0].blocks}
        assert set(latest_refs) <= included_refs
        # ADR-0032：不存在应用层 backlog 请求，下一轮不再自动产生新摘要。
        assert second.context_summary is None
        assert second.state.budget_snapshot.used_model_calls == 1

        assert transcript.snapshot(session.session_id)[:10] == raw_before_summary

    asyncio.run(scenario())


def test_summary_budget_exhaustion_finishes_without_a_second_model_call() -> None:
    async def scenario() -> None:
        model = ScriptedModel(
            provider_id="w9-budget-fake",
            model_id="summary-budget-script",
            turns=(_turn("bounded user answer"), _turn("unused summary")),
            capabilities=replace(fake_model_capabilities(), supports_stream=False),
            per_run=True,
        )
        _service, harness, transcript, _principal, session = await _long_session(
            model,
            budget=make_budget(max_model_calls=1, max_steps=8),
        )
        raw_entries = transcript.snapshot(session.session_id)
        projection = SessionContextProjection(transcript).project(session.session_id, raw_entries)
        outcome = await harness.runtime.run(
            make_run_request(
                session_id=session.session_id,
                client_request_id="w9-budget-limited",
                text="current request with limited model budget",
            ),
            make_context(run_id="w9-budget-limited", session_id=session.session_id),
            history=projection.messages,
            summary_request=_summary_request(raw_entries),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "bounded user answer"
        assert outcome.context_summary is None
        assert len(outcome.model_requests) == 1
        assert outcome.state.budget_snapshot.used_model_calls == 1
        checkpoint = await harness.journal.load_checkpoint(outcome.state.run_id)
        assert checkpoint is not None
        assert checkpoint.serialized_control_state["context_summary_status"] == "failed"

    asyncio.run(scenario())


def test_summary_model_failure_is_safe_and_does_not_recurse() -> None:
    class _FailSummaryModel(ScriptedModel):
        def __init__(self) -> None:
            super().__init__(
                provider_id="w9-failing-summary",
                model_id="failing-summary-script",
                turns=(_turn("answer survives summary failure"), _turn("unused")),
                capabilities=replace(fake_model_capabilities(), supports_stream=False),
                per_run=True,
            )
            self.summary_attempts = 0

        async def infer(self, request):
            if any(
                message.source.ref_id.startswith("summary-request:") for message in request.messages
            ):
                self.summary_attempts += 1
                raise RuntimeError("private summary provider payload")
            return await super().infer(request)

    async def scenario() -> None:
        model = _FailSummaryModel()
        _service, harness, transcript, _principal, session = await _long_session(
            model,
            budget=make_budget(max_model_calls=4, max_input_tokens=20_000, max_steps=8),
        )
        raw_entries = transcript.snapshot(session.session_id)
        projection = SessionContextProjection(transcript).project(session.session_id, raw_entries)
        outcome = await harness.runtime.run(
            make_run_request(
                session_id=session.session_id,
                client_request_id="w9-summary-fails",
                text="keep the user answer",
            ),
            make_context(run_id="w9-summary-fails", session_id=session.session_id),
            history=projection.messages,
            summary_request=_summary_request(raw_entries),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "answer survives summary failure"
        assert outcome.context_summary is None
        assert len(outcome.model_requests) == 2
        assert model.summary_attempts == 1
        failures = [event for event in outcome.events if event.event_type == EventType.MODEL_FAILED]
        assert len(failures) == 1
        assert failures[0].payload["error_code"] == "context_summary_failed"
        assert "private summary provider payload" not in repr(outcome.events)

    asyncio.run(scenario())


def test_cancellation_during_summary_stops_without_retrying() -> None:
    class _BlockSummaryModel(ScriptedModel):
        def __init__(self) -> None:
            super().__init__(
                provider_id="w9-blocking-summary",
                model_id="blocking-summary-script",
                turns=(_turn("answer before summary"), _turn("unused summary")),
                capabilities=replace(fake_model_capabilities(), supports_stream=False),
                per_run=True,
            )
            self.summary_started = asyncio.Event()

        async def infer(self, request):
            response = await super().infer(request)
            if any(
                message.source.ref_id.startswith("summary-request:") for message in request.messages
            ):
                self.summary_started.set()
                await asyncio.Future()
            return response

    async def scenario() -> None:
        model = _BlockSummaryModel()
        _service, harness, transcript, _principal, session = await _long_session(
            model,
            budget=make_budget(max_model_calls=4, max_input_tokens=20_000, max_steps=8),
        )
        raw_entries = transcript.snapshot(session.session_id)
        projection = SessionContextProjection(transcript).project(session.session_id, raw_entries)
        run_request = make_run_request(
            session_id=session.session_id,
            client_request_id="w9-summary-cancelled",
            text="cancel summary only",
        )
        context = make_context(run_id="w9-summary-cancelled", session_id=session.session_id)
        running = asyncio.create_task(
            harness.runtime.run(
                run_request,
                context,
                history=projection.messages,
                summary_request=_summary_request(raw_entries),
            )
        )
        await asyncio.wait_for(model.summary_started.wait(), timeout=2)
        await harness.runtime.cancel(context.run_id)
        outcome = await asyncio.wait_for(running, timeout=2)

        assert outcome.state.status is RunStatus.CANCELLED
        assert outcome.context_summary is None
        assert len(outcome.model_requests) == 2
        assert len(model.requests) == 7

    asyncio.run(scenario())


def test_resume_fails_closed_if_completed_summary_is_missing_from_transcript_store() -> None:
    async def scenario() -> None:
        proposal = ToolProposal(
            proposal_id="crash-search-proposal",
            capability_id="anime",
            capability_version="1.0.0",
            action_id="search",
            arguments={"query": "科幻"},
        )
        model = ScriptedModel(
            provider_id="w9-summary-crash",
            model_id="summary-crash-script",
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                ),
                _turn("derived summary"),
                _turn("answer after summary"),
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
            client_request_id="w9-summary-crash",
        )
        context = make_context(run_id="w9-summary-crash")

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
        assert checkpoint.serialized_control_state["context_summary_status"] == "completed"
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
            summary_request=summary_request,
        )

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.state.terminal_error == "context_summary_persistence_missing"
        assert len(model.requests) == 2

    asyncio.run(scenario())


def test_large_session_index_is_deterministically_compacted_to_fit_budget() -> None:
    async def scenario() -> None:
        model = ScriptedModel(
            provider_id="w9-large-index",
            model_id="large-index-script",
            turns=(_turn("bounded answer"),),
            capabilities=replace(fake_model_capabilities(), supports_stream=False),
            per_run=True,
        )
        transcript = InMemoryTranscript()
        transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
        repeated_terms = " ".join(f"topic-{index:03}" for index in range(256))
        for index in range(24):
            transcript.append(
                "session-1",
                TranscriptEntry(
                    entry_id=f"large-entry-{index}",
                    run_id=f"large-run-{index}",
                    role=MessageRole.USER,
                    content=repeated_terms,
                ),
            )
        projection = SessionContextProjection(transcript).project(
            "session-1", transcript.snapshot("session-1")
        )
        assert projection.summary_request is None
        SessionContextProjection(transcript).save_summary(
            "session-1",
            _summary_request(tuple(transcript.snapshot("session-1")), covered=24),
            text="Earlier conversation summary.",
            model_call_id="seed-summary",
        )
        compacted_projection = SessionContextProjection(transcript).project(
            "session-1", transcript.snapshot("session-1")
        )
        assert compacted_projection.summary_request is None
        assert any(
            message.source.kind is SourceKind.SESSION_INDEX
            for message in compacted_projection.messages
        )
        runtime = make_runtime(
            model=model,
            context_builder=ContextBuilder(
                system_instruction="Index budget test",
                model_context_limit=4096,
                reserved_output_tokens=128,
            ),
        )

        outcome = await runtime.runtime.run(
            make_run_request(
                session_id="session-1",
                client_request_id="w9-large-index-run",
            ),
            make_context(run_id="w9-large-index-run"),
            history=compacted_projection.messages,
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(outcome.model_requests) == 1
        snapshot = outcome.snapshots[0]
        block_kinds = {block.source.kind for block in snapshot.blocks}
        assert SourceKind.SESSION_SUMMARY in block_kinds
        index_blocks = [
            block for block in snapshot.blocks if block.source.kind is SourceKind.SESSION_INDEX
        ]
        assert len(index_blocks) == 1
        raw_index = next(
            message
            for message in compacted_projection.messages
            if message.source.kind is SourceKind.SESSION_INDEX
        )
        assert len(index_blocks[0].content) < len(raw_index.content)
        assessment = snapshot.build_metadata["budget_assessment"]
        assert assessment["pressure"] == "deterministic_compaction_available"
        assert assessment["estimated_input_tokens"] <= assessment["allowed_input_tokens"]

    asyncio.run(scenario())


def test_summary_index_excludes_artifact_source_terms() -> None:
    from harness_core.contracts.html_artifact import COMBINED_PROFILE

    fence = chr(96) * 4
    for suffix in ("", "\n" + fence):
        transcript = InMemoryTranscript()
        transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
        user, assistant = _entries(2)
        entries = (
            user,
            replace(
                assistant,
                content=f"{fence}otaku-artifact-v1 kit Demo\n<p>peachsample</p>{suffix}",
                interactive_ui_version=COMBINED_PROFILE,
            ),
        )
        for entry in entries:
            transcript.append("session-1", entry)
        projection = SessionContextProjection(transcript)
        request = replace(
            _summary_request(entries), source_version=projection._summary_coverage_version(entries)
        )
        projection.save_summary("session-1", request, text="Demo", model_call_id="model-1")
        result = projection.project("session-1", transcript.snapshot("session-1"))
        assert result.messages[1].source.kind == SourceKind.SESSION_INDEX
        assert "peachsample" not in str(result.messages[1].content)
        assert "peachsample" in str(transcript.load_index("session-1"))
