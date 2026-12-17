"""Regression suite for the 2026-12-15 context-cache repair round.

Covers the three P0 failures (summary projection journaling, budget-excluded
memory tombstoning, multi-summary recovery), projection validation/publication
isolation, bounded snip refs, verified incremental projection reuse and L2
rewrite accounting.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.harness.acceptance import test_core_v3_compaction_runtime as runtime_tests
from tests.harness.batch02_support import make_budget, make_run_request, make_runtime
from tests.harness.integration import test_context_append_timeline as timeline
from tests.harness.integration import test_session_projection_reuse as reuse
from tests.harness.support import make_context

from harness_adapters.fakes.models import ScriptedModel
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.transcript import InMemoryTranscript
from harness_core.context.builder import ContextBuilder
from harness_core.context.compaction import DeterministicCompactor
from harness_core.context.index import snip_compressed_ref, snip_entry
from harness_core.context.trace import rebuild_context_trace
from harness_core.context.window import ContextWindowOverride
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    AssistantToolCall,
    ContextBlock,
    ContextMessage,
    ContextSummaryRequest,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.memory import MemoryQueryResult, MemoryRecord, MemoryStatus
from harness_core.loop.state import LoopState


class _InjectedCrash(BaseException):
    pass


class _CrashAfterSecondSummaryCommit:
    """Crash after the second summary's events/checkpoint are durably committed."""

    def __init__(self, journal: Any, *, after: int = 2) -> None:
        self._journal = journal
        self._after = after
        self._matched = 0
        self._crashed = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._journal, name)

    async def load_checkpoint(self, run_id: str) -> Any:
        return await self._journal.load_checkpoint(run_id)

    async def accept_fact(self, fact: Any) -> Any:
        return await self._journal.accept_fact(fact)

    async def commit(self, commit: Any) -> Any:
        result = await self._journal.commit(commit)
        for event in commit.events:
            if (
                event.event_type == EventType.CONTEXT_COMPACTION_COMPLETED.value
                and event.payload.get("strategy") == "llm-summary-v1"
            ):
                self._matched += 1
        if not self._crashed and self._matched >= self._after:
            self._crashed = True
            raise _InjectedCrash
        return result


def _summary_marker_turn(marker: str) -> Any:
    return runtime_tests._turn(
        "## Current Goal\nContinue the long task.\n"
        "## User Constraints\nKeep precise historical facts.\n"
        f"## Completed Work\n{marker} reviewed earlier turns."
    )


def _second_summary_turn() -> Any:
    return _summary_marker_turn("SECOND_SUMMARY_MARKER")


def _cross_run_model() -> tuple[ScriptedModel, list[int]]:
    turns = tuple(
        runtime_tests._turn(f"seed answer {index} " + "x" * 320) for index in range(4)
    ) + (
        runtime_tests._search_turn("跨Run一"),
        _summary_marker_turn("RUN_A_SUMMARY_MARKER"),
        runtime_tests._turn("FINAL RUN A"),
        runtime_tests._search_turn("跨Run二"),
        _summary_marker_turn("RUN_B_SUMMARY_MARKER"),
        runtime_tests._turn("FINAL RUN B"),
    )
    limits = [5000, 4800, 4600, 4600, 4220, 5000, 5000, 5000, 5000, 5000, 5000]
    return runtime_tests._model(turns), limits


def _two_summary_model() -> tuple[ScriptedModel, list[int]]:
    seed_count = 4
    seed_len = 320
    turns = tuple(
        runtime_tests._turn(f"seed answer {index} " + "x" * seed_len) for index in range(seed_count)
    ) + (
        runtime_tests._search_turn("科幻"),
        runtime_tests._summary_turn(),
        runtime_tests._search_turn("动画"),
        runtime_tests._search_turn("漫画"),
        _second_summary_turn(),
        runtime_tests._turn("FINAL after two summaries"),
    )
    limits = [5000, 4800, 4600, 4600, 4220, 5000, 5000, 5000, 5000, 5000, 5000]
    return runtime_tests._model(turns), limits


def _install_shrinking_window(
    runtime: Any, model: ScriptedModel, limits: list[int], *, seed_count: int = 4
) -> None:
    def override() -> ContextWindowOverride:
        offset = max(0, len(model.requests) - seed_count)
        return ContextWindowOverride(
            model_context_limit=limits[min(offset, len(limits) - 1)],
            reserved_output_tokens=256,
        )

    runtime._context_window_override = override  # noqa: SLF001 - deterministic test dial


def _test_budget() -> Any:
    return make_budget(
        max_model_calls=20,
        max_tool_calls=12,
        max_input_tokens=200_000,
        max_output_tokens=200_000,
        max_steps=30,
    )


async def _seed_two_summary_session(harness: Any, service: Any, identity: Any, session: Any) -> Any:
    for index in range(4):
        seeded = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id=f"repair-seed-{index}",
                text=f"seed turn {index} " + "y" * 320,
            ),
        )
        assert seeded.state.status is RunStatus.SUCCEEDED
    return make_run_request(
        session_id=session.session_id,
        client_request_id="repair-two-summaries",
        text="继续并保留精确事实",
    )


def test_summary_projection_can_be_journaled_after_a_valid_summary() -> None:
    async def scenario() -> None:
        store = InMemoryTranscript()
        service, _, _ = reuse._service(
            store, "first answer", "second answer", "third answer", context_limit=6000
        )
        identity = reuse._identity()
        session = service.create_session(identity)
        for index in range(1, 3):
            outcome = await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id=f"summary-seed-{index}",
                    text=f"user turn {index}",
                ),
            )
            assert outcome.state.status is RunStatus.SUCCEEDED
        entries = tuple(store.snapshot(session.session_id))
        projector = SessionContextProjection(store)
        covered = entries[:2]
        request = ContextSummaryRequest(
            summary_version=1,
            source_version=projector._entries_version(covered),
            entry_refs=tuple(entry.entry_id for entry in covered),
            source_messages=tuple(entry.as_context_message() for entry in covered),
        )
        projector.save_summary(
            session.session_id,
            request,
            text="summary of first two entries",
            model_call_id="summary-1",
        )
        outcome = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="after-summary",
                text="user turn 3",
            ),
        )
        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        started = [
            event for event in outcome.events if event.event_type == EventType.MODEL_STARTED.value
        ]
        assert started
        projection_payload = started[0].payload["context_source_versions"]["history_projection"]
        assert projection_payload["journal_compact"] is True
        assert projection_payload["summary_ref"] == f"summary:{session.session_id}:1"
        published = store.load_history_projection(session.session_id)
        assert published is not None and published.summary_version == 1

    asyncio.run(scenario())


def test_budget_excluded_memory_reenters_without_a_removed_tombstone() -> None:
    async def scenario() -> None:
        fixture = Path(__file__).parents[1] / "fixtures" / "contracts" / "vertical_slice.json"
        record_data = json.loads(fixture.read_text(encoding="utf-8"))["memory_record"]
        record = replace(
            MemoryRecord.from_dict(record_data),
            memory_id="m-reenter",
            content="MEMORY_UNIQUE " + "m" * 300,
            version=1,
            status=MemoryStatus.ACTIVE,
        )

        class Reader:
            async def query(self, request: Any, context: Any) -> MemoryQueryResult:
                return MemoryQueryResult(
                    records=(record,),
                    source_refs=("memory-source",),
                    query_strategy="repair-test",
                    retrieval_policy_version="repair-test-v1",
                )

        model = runtime_tests._model(
            (
                runtime_tests._search_turn("科幻"),
                runtime_tests._search_turn("动画"),
                runtime_tests._turn("FINAL after memory reentry"),
            )
        )
        harness = make_runtime(
            model=model,
            memory_reader=Reader(),
            context_limit=5000,
            budget=_test_budget(),
        )
        limits = [5000, 2600, 5000, 5000]

        def override() -> ContextWindowOverride:
            offset = len(model.requests)
            return ContextWindowOverride(
                model_context_limit=limits[min(offset, len(limits) - 1)],
                reserved_output_tokens=256,
            )

        harness.runtime._context_window_override = override  # noqa: SLF001
        outcome = await harness.runtime.run(make_run_request(), make_context())

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert len(model.requests) == 3
        present = [
            "MEMORY_UNIQUE" in "".join(message.content for message in request.messages)
            for request in model.requests
        ]
        assert present == [True, False, True]
        snapshots = outcome.snapshots
        assert len(snapshots) == 3
        assert snapshots[1].excluded_refs and "m-reenter" in snapshots[1].excluded_refs
        for snapshot in snapshots:
            manifest = snapshot.source_versions
            assert manifest is not None
            assert any(fact.source_ref == "m-reenter" for fact in manifest.accepted_facts)
        warnings = tuple(warning for snapshot in snapshots for warning in snapshot.warnings)
        assert "memory_source_removed" not in warnings

    asyncio.run(scenario())


def test_truncated_memory_page_does_not_tombstone_unconfirmed_fact() -> None:
    async def scenario() -> None:
        fixture = Path(__file__).parents[1] / "fixtures" / "contracts" / "vertical_slice.json"
        record_data = json.loads(fixture.read_text(encoding="utf-8"))["memory_record"]
        base = MemoryRecord.from_dict(record_data)
        record_a = replace(
            base,
            memory_id="m-a",
            content="OLD_MEMORY_A " + "a" * 180,
            version=1,
            status=MemoryStatus.ACTIVE,
        )
        record_b = replace(
            base,
            memory_id="m-b",
            content="MEMORY_B_ONLY " + "b" * 180,
            version=1,
            status=MemoryStatus.ACTIVE,
        )
        batches = iter(
            (
                ((record_a,), False),
                ((record_b,), True),
                ((record_a, record_b), False),
            )
        )

        class Reader:
            async def query(self, request: Any, context: Any) -> MemoryQueryResult:
                records, truncated = next(batches)
                return MemoryQueryResult(
                    records=records,
                    source_refs=("memory-source",),
                    query_strategy="truncated-page-test",
                    retrieval_policy_version="truncated-page-v1",
                    truncated=truncated,
                )

        model = runtime_tests._model(
            (
                runtime_tests._search_turn("科幻"),
                runtime_tests._search_turn("动画"),
                runtime_tests._turn("FINAL after truncated memory page"),
            )
        )
        harness = make_runtime(
            model=model,
            memory_reader=Reader(),
            context_limit=5000,
            budget=_test_budget(),
        )
        outcome = await harness.runtime.run(make_run_request(), make_context())

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert len(model.requests) == 3
        text = [
            "".join(message.content for message in request.messages) for request in model.requests
        ]
        assert "OLD_MEMORY_A" in text[0] and "MEMORY_B_ONLY" not in text[0]
        # The truncated page did not reconfirm A, so its old body is withheld.
        assert "OLD_MEMORY_A" not in text[1]
        assert "MEMORY_B_ONLY" in text[1]
        # A later complete page reconfirms A and it returns in its original place.
        assert "OLD_MEMORY_A" in text[2] and "MEMORY_B_ONLY" in text[2]
        snapshots = outcome.snapshots
        assert len(snapshots) == 3
        middle = snapshots[1]
        assert "memory_candidates_truncated" in middle.warnings
        assert "memory_source_removed" not in middle.warnings
        assert middle.source_versions is not None
        assert any(fact.source_ref == "m-a" for fact in middle.source_versions.accepted_facts)
        assert any(fact.source_ref == "m-b" for fact in middle.source_versions.accepted_facts)
        assert "memory_source_removed" not in tuple(
            warning for snapshot in snapshots for warning in snapshot.warnings
        )

    asyncio.run(scenario())


def test_sqlite_restart_truncated_memory_does_not_tombstone_unconfirmed_fact(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        fixture = Path(__file__).parents[1] / "fixtures" / "contracts" / "vertical_slice.json"
        record_data = json.loads(fixture.read_text(encoding="utf-8"))["memory_record"]
        base = MemoryRecord.from_dict(record_data)
        record_a = replace(
            base,
            memory_id="m-restart-a",
            content="RESTART_MEMORY_A " + "a" * 180,
            version=3,
            status=MemoryStatus.ACTIVE,
        )
        record_b = replace(
            base,
            memory_id="m-restart-b",
            content="RESTART_MEMORY_B " + "b" * 180,
            version=2,
            status=MemoryStatus.ACTIVE,
        )

        class Reader:
            def __init__(self) -> None:
                self.calls = 0

            async def query(self, request: Any, context: Any) -> MemoryQueryResult:
                self.calls += 1
                if self.calls == 1:
                    records, truncated = (record_a,), False
                elif self.calls == 2:
                    # Process interruption after the first main call/tool result
                    # committed and before the next main model call reads Memory.
                    raise _InjectedCrash
                elif self.calls == 3:
                    records, truncated = (record_b,), True
                else:
                    records, truncated = (record_a, record_b), False
                return MemoryQueryResult(
                    records=records,
                    source_refs=("memory-source",),
                    query_strategy="sqlite-restart-truncation",
                    retrieval_policy_version="sqlite-restart-v1",
                    truncated=truncated,
                )

        model = runtime_tests._model(
            (
                runtime_tests._search_turn("科幻"),
                runtime_tests._search_turn("动画"),
                runtime_tests._turn("FINAL after sqlite restart memory recovery"),
            )
        )
        reader = Reader()
        path = tmp_path / "memory-restart.sqlite3"
        journal = SQLiteRunJournal(path)
        first = make_runtime(
            model=model,
            journal=journal,
            memory_reader=reader,
            context_limit=5000,
            budget=_test_budget(),
        )
        request = make_run_request()
        context = make_context()
        with pytest.raises(_InjectedCrash):
            await first.runtime.run(request, context)
        journal.close()

        reopened = SQLiteRunJournal(path)
        try:
            resumed = make_runtime(
                model=model,
                journal=reopened,
                memory_reader=reader,
                context_limit=5000,
                budget=_test_budget(),
            )
            outcome = await resumed.runtime.resume(request, context)
            assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
            assert reader.calls == 4
            assert len(model.requests) == 3
            text = [
                "".join(message.content for message in item.messages) for item in model.requests
            ]
            assert "RESTART_MEMORY_A" in text[0] and "RESTART_MEMORY_B" not in text[0]
            # After restart the truncated page still must not tombstone A or show its body.
            assert "RESTART_MEMORY_B" in text[1]
            assert "RESTART_MEMORY_A" not in text[1]
            assert "RESTART_MEMORY_A" in text[2] and "RESTART_MEMORY_B" in text[2]
            warnings = tuple(
                weight for snapshot in outcome.snapshots for weight in snapshot.warnings
            )
            assert "memory_candidates_truncated" in warnings
            assert "memory_source_removed" not in warnings
            middle = outcome.snapshots[0]
            assert middle.source_versions is not None
            assert any(
                fact.source_ref == "m-restart-a" for fact in middle.source_versions.accepted_facts
            )
        finally:
            reopened.close()

    asyncio.run(scenario())


def test_transcript_stores_reject_journal_compact_projection(tmp_path: Path) -> None:
    from harness_application.sessions.sqlite_transcript import SQLiteTranscript

    fixture = reuse._SessionFixture()
    full = fixture.projector.project(fixture.session_id, fixture.entries).history_projection
    assert full is not None and not full.journal_compact
    compact = full.with_entries()
    assert compact.journal_compact
    memory = InMemoryTranscript()
    memory.create_session("compact-memory", owner_ref="user-1", tenant_id="tenant-1")
    with pytest.raises(ContractValidationError, match="journal-compact"):
        memory.save_history_projection("compact-memory", compact)
    memory._history_projections["compact-memory"] = compact  # type: ignore[attr-defined]
    with pytest.raises(ContractValidationError, match="journal-compact"):
        memory.load_history_projection("compact-memory")
    with SQLiteTranscript(tmp_path / "compact.sqlite3") as sqlite_store:
        sqlite_store.create_session("compact-sqlite", owner_ref="user-1", tenant_id="tenant-1")
        with pytest.raises(ContractValidationError, match="journal-compact"):
            sqlite_store.save_history_projection("compact-sqlite", compact)


def test_summary_version_matches_model_visible_history_for_referenced_entry() -> None:
    from harness_application.sessions.transcript import (
        TranscriptEntry,
        TranscriptReferenceDisplay,
    )
    from harness_core.contracts.message_input import QuoteTarget, ReferenceItem, ReferenceType
    from harness_core.runtime.engine import AgentRuntime

    reference = ReferenceItem(
        id="ref-1",
        type=ReferenceType.QUOTE,
        target=QuoteTarget(
            message_id="run-1:user",
            revision_id="sha256:" + "a" * 64,
            selected_text="reply",
            start=0,
            end=5,
        ),
    )
    entry = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="reply body",
        references=(reference,),
        display=(
            TranscriptReferenceDisplay(
                reference_id="ref-1",
                type=ReferenceType.QUOTE,
                title="Quoted source",
            ),
        ),
    )
    assert entry.history_content != entry.content
    message = entry.as_context_message()
    runtime_version = AgentRuntime._summary_entry_version(None, (message,))
    assert SessionContextProjection._summary_coverage_version((entry,)) == runtime_version
    transcript = InMemoryTranscript()
    transcript.create_session("session-ref", owner_ref="user-1", tenant_id="tenant-1")
    transcript.append("session-ref", entry)
    projector = SessionContextProjection(transcript)
    projector.save_summary(
        "session-ref",
        ContextSummaryRequest(
            summary_version=1,
            source_version=runtime_version,
            entry_refs=(entry.entry_id,),
            source_messages=(message,),
        ),
        text="summary of a referenced entry",
        model_call_id="summary-ref",
    )
    projected = projector.project("session-ref", (entry,))
    kinds = [item.source.kind for item in projected.messages]
    assert SourceKind.SESSION_SUMMARY in kinds
    assert SourceKind.SESSION_HISTORY not in kinds
    assert projected.summary_coverage == (message,)


def test_two_proactive_summaries_continue_to_the_final_answer() -> None:
    async def scenario() -> None:
        model, limits = _two_summary_model()
        harness = make_runtime(
            model=model,
            context_limit=limits[0],
            budget=_test_budget(),
        )
        _install_shrinking_window(harness.runtime, model, limits)
        service = runtime_tests._service(harness)
        identity = runtime_tests._identity()
        session = service.create_session(identity)
        request = await _seed_two_summary_session(harness, service, identity, session)
        outcome = await service.run(identity, request)
        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "FINAL after two summaries"
        completed = [
            event
            for event in outcome.events
            if event.event_type == EventType.CONTEXT_COMPACTION_COMPLETED.value
            and event.payload.get("strategy") == "llm-summary-v1"
        ]
        assert len(completed) == 2
        kinds = [
            event.payload.get("call_kind")
            for event in outcome.events
            if event.event_type == EventType.MODEL_STARTED.value
        ]
        assert kinds == [
            "conversation",
            "summarization",
            "conversation",
            "conversation",
            "summarization",
            "conversation",
        ]
        trace = rebuild_context_trace(outcome.events, run_id=outcome.state.run_id)
        assert not [
            change
            for change in trace.changes
            if change.reason in {"history_projection_removed", "history_projection_added"}
        ]
        assert "SECOND_SUMMARY_MARKER" in "".join(
            message.content for message in model.requests[-1].messages
        )
        transcript = service._transcript  # type: ignore[attr-defined]
        saved = transcript.load_summary(session.session_id)
        assert saved is not None and saved.version == 2
        assert outcome.context_summary is not None
        assert saved.covered_entry_refs == outcome.context_summary.entry_refs
        assert saved.source_version == outcome.context_summary.source_version
        counts = [
            event.payload["entry_count"]
            for event in outcome.events
            if event.event_type == EventType.CONTEXT_COMPACTION_COMPLETED.value
            and event.payload.get("strategy") == "llm-summary-v1"
        ]
        assert len(counts) == 2 and counts[1] > counts[0]
        entries = tuple(transcript.snapshot(session.session_id))
        assert len(saved.covered_entry_refs) == counts[1]
        # The first summary's covered raw entries remain covered by the second.
        assert entries[0].entry_id in saved.covered_entry_refs
        assert entries[1].entry_id in saved.covered_entry_refs
        current_projection = SessionContextProjection(transcript).project(
            session.session_id, entries
        )
        assert tuple(message.source.ref_id for message in current_projection.summary_coverage) == (
            saved.covered_entry_refs
        )
        # Mutating an original entry covered by the first summary invalidates the
        # second summary too; it cannot silently survive because only the new tail
        # was hashed into its source version.
        changed = (replace(entries[0], content="MUTATED_FIRST_COVERED_TURN"), *entries[1:])
        reprojected = SessionContextProjection(transcript).project(session.session_id, changed)
        assert not [
            message
            for message in reprojected.messages
            if message.source.kind is SourceKind.SESSION_SUMMARY
        ]
        assert any(
            "MUTATED_FIRST_COVERED_TURN" in message.content for message in reprojected.messages
        )

    asyncio.run(scenario())


def test_two_proactive_summaries_resume_before_sink_fails_closed() -> None:
    async def scenario() -> None:
        model, limits = _two_summary_model()
        journal = _CrashAfterSecondSummaryCommit(InMemoryRunJournal(), after=2)
        harness = make_runtime(
            model=model,
            journal=journal,
            context_limit=limits[0],
            budget=_test_budget(),
        )
        _install_shrinking_window(harness.runtime, model, limits)
        service = runtime_tests._service(harness)
        identity = runtime_tests._identity()
        session = service.create_session(identity)
        request = await _seed_two_summary_session(harness, service, identity, session)
        with pytest.raises(_InjectedCrash):
            await service.run(identity, request)
        runs = await service.list_runs(identity, session.session_id)
        running = [
            view
            for view in runs
            if view.state is not None and view.state.status is RunStatus.RUNNING
        ]
        assert len(running) == 1
        outcome = await service.resume_run(identity, running[0].run_id, request)
        assert outcome.state.status is RunStatus.FAILED
        assert outcome.state.terminal_error == "context_summary_persistence_missing"
        assert outcome.final_answer is None
        completed = [
            event
            for event in outcome.events
            if event.event_type == EventType.CONTEXT_COMPACTION_COMPLETED.value
            and event.payload.get("strategy") == "llm-summary-v1"
        ]
        assert len(completed) == 2
        assert len(harness.tool.invocations) == 3
        # The served summary was never persisted, so no further model call may
        # observe a context that silently differs from the committed summary.
        assert len(model.requests) == 9

    asyncio.run(scenario())


def test_two_proactive_summaries_resume_with_persisted_summary_is_consistent() -> None:
    async def scenario() -> None:
        model, limits = _two_summary_model()
        journal = InMemoryRunJournal()
        harness = make_runtime(
            model=model,
            journal=journal,
            context_limit=limits[0],
            budget=_test_budget(),
        )
        _install_shrinking_window(harness.runtime, model, limits)
        service = runtime_tests._service(harness)
        identity = runtime_tests._identity()
        session = service.create_session(identity)
        request = await _seed_two_summary_session(harness, service, identity, session)
        persist_best_effort = service._save_summary_best_effort  # type: ignore[attr-defined]

        def crash_after_persisting_summary(
            session_id: str,
            summary_request: ContextSummaryRequest,
            *,
            text: str,
            model_call_id: str,
            run_id: str,
        ) -> None:
            persist_best_effort(
                session_id,
                summary_request,
                text=text,
                model_call_id=model_call_id,
                run_id=run_id,
            )
            if summary_request.summary_version == 2:
                # The application row is durable; fail before the next model call.
                raise _InjectedCrash

        service._save_summary_best_effort = crash_after_persisting_summary  # type: ignore[method-assign]
        with pytest.raises(_InjectedCrash):
            await service.run(identity, request)
        transcript = service._transcript  # type: ignore[attr-defined]
        persisted = transcript.load_summary(session.session_id)
        assert persisted is not None and persisted.version == 2
        runs = await service.list_runs(identity, session.session_id)
        running = [
            view
            for view in runs
            if view.state is not None and view.state.status is RunStatus.RUNNING
        ]
        assert len(running) == 1
        outcome = await service.resume_run(identity, running[0].run_id, request)
        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "FINAL after two summaries"
        completed = [
            event
            for event in outcome.events
            if event.event_type == EventType.CONTEXT_COMPACTION_COMPLETED.value
            and event.payload.get("strategy") == "llm-summary-v1"
        ]
        assert len(completed) == 2
        assert len(harness.tool.invocations) == 3
        final_request_text = "".join(message.content for message in model.requests[-1].messages)
        assert "SECOND_SUMMARY_MARKER" in final_request_text
        saved = transcript.load_summary(session.session_id)
        assert saved is not None and saved.version == 2
        assert saved.covered_entry_refs == persisted.covered_entry_refs
        entries = tuple(transcript.snapshot(session.session_id))
        assert entries[0].entry_id in saved.covered_entry_refs
        assert entries[1].entry_id in saved.covered_entry_refs

    asyncio.run(scenario())


def test_cross_run_proactive_summary_allocates_next_session_version() -> None:
    async def scenario() -> None:
        model, limits = _cross_run_model()
        harness = make_runtime(
            model=model,
            context_limit=limits[0],
            budget=_test_budget(),
        )
        service = runtime_tests._service(harness)
        identity = runtime_tests._identity()
        session = service.create_session(identity)
        request_a = await _seed_two_summary_session(harness, service, identity, session)
        start_a = len(model.requests)
        _install_shrinking_window(harness.runtime, model, limits, seed_count=start_a)
        outcome_a = await service.run(identity, request_a)
        assert outcome_a.state.status is RunStatus.SUCCEEDED, outcome_a.state.terminal_error
        transcript = service._transcript  # type: ignore[attr-defined]
        saved_a = transcript.load_summary(session.session_id)
        assert saved_a is not None and saved_a.version == 1
        assert "RUN_A_SUMMARY_MARKER" in "".join(
            message.content for message in model.requests[-1].messages
        )

        start_b = len(model.requests)
        _install_shrinking_window(harness.runtime, model, [3600] * len(limits), seed_count=start_b)
        outcome_b = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="cross-run-summary-b",
                text="继续跨 Run 摘要",
            ),
        )
        assert outcome_b.state.status is RunStatus.SUCCEEDED, outcome_b.state.terminal_error
        assert outcome_b.context_summary is not None
        saved_b = transcript.load_summary(session.session_id)
        assert saved_b is not None and saved_b.version == 2
        assert saved_b.covered_entry_refs == outcome_b.context_summary.entry_refs
        assert set(saved_a.covered_entry_refs) < set(saved_b.covered_entry_refs)
        assert saved_b.model_call_id == outcome_b.context_summary.model_call_id
        assert "RUN_B_SUMMARY_MARKER" in "".join(
            message.content for message in model.requests[-1].messages
        )
        assert service.summary_persistence_failures == {}

    asyncio.run(scenario())


async def _prepare_cross_run_second_summary(
    *,
    crash_after_save: bool,
) -> tuple[Any, Any, Any, Any, Any, Any, Any]:
    model, limits = _cross_run_model()
    harness = make_runtime(model=model, context_limit=limits[0], budget=_test_budget())
    service = runtime_tests._service(harness)
    identity = runtime_tests._identity()
    session = service.create_session(identity)
    request_a = await _seed_two_summary_session(harness, service, identity, session)
    start_a = len(model.requests)
    _install_shrinking_window(harness.runtime, model, limits, seed_count=start_a)
    outcome_a = await service.run(identity, request_a)
    assert outcome_a.state.status is RunStatus.SUCCEEDED, outcome_a.state.terminal_error
    transcript = service._transcript  # type: ignore[attr-defined]
    saved_a = transcript.load_summary(session.session_id)
    assert saved_a is not None and saved_a.version == 1

    persist_best_effort = service._save_summary_best_effort  # type: ignore[attr-defined]

    def crash_around_save(
        session_id: str,
        summary_request: ContextSummaryRequest,
        *,
        text: str,
        model_call_id: str,
        run_id: str,
    ) -> None:
        if summary_request.summary_version == 2 and not crash_after_save:
            raise _InjectedCrash
        persist_best_effort(
            session_id,
            summary_request,
            text=text,
            model_call_id=model_call_id,
            run_id=run_id,
        )
        if summary_request.summary_version == 2 and crash_after_save:
            raise _InjectedCrash

    service._save_summary_best_effort = crash_around_save  # type: ignore[method-assign]
    start_b = len(model.requests)
    _install_shrinking_window(harness.runtime, model, [3600] * len(limits), seed_count=start_b)
    request_b = make_run_request(
        session_id=session.session_id,
        client_request_id="cross-run-summary-b-recovery",
        text="继续跨 Run 摘要并恢复",
    )
    with pytest.raises(_InjectedCrash):
        await service.run(identity, request_b)
    return model, service, identity, session, request_b, saved_a, transcript


def test_cross_run_summary_recovery_serves_persisted_version_two() -> None:
    async def scenario() -> None:
        (
            model,
            service,
            identity,
            session,
            request_b,
            _,
            transcript,
        ) = await _prepare_cross_run_second_summary(crash_after_save=True)
        saved_b = transcript.load_summary(session.session_id)
        assert saved_b is not None and saved_b.version == 2
        runs = await service.list_runs(identity, session.session_id)
        running = [
            view
            for view in runs
            if view.state is not None and view.state.status is RunStatus.RUNNING
        ]
        assert len(running) == 1
        outcome = await service.resume_run(identity, running[0].run_id, request_b)
        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "FINAL RUN B"
        final_text = "".join(message.content for message in model.requests[-1].messages)
        assert "RUN_B_SUMMARY_MARKER" in final_text
        persisted = transcript.load_summary(session.session_id)
        assert persisted is not None and persisted.version == 2
        assert persisted.covered_entry_refs == saved_b.covered_entry_refs
        assert persisted.model_call_id == saved_b.model_call_id
        assert set(saved_b.covered_entry_refs) > {
            "run-2:user",
            "run-2:assistant",
        }

    asyncio.run(scenario())


def test_cross_run_summary_unsaved_second_summary_fails_closed() -> None:
    async def scenario() -> None:
        (
            model,
            service,
            identity,
            session,
            request_b,
            saved_a,
            transcript,
        ) = await _prepare_cross_run_second_summary(crash_after_save=False)
        runs = await service.list_runs(identity, session.session_id)
        running = [
            view
            for view in runs
            if view.state is not None and view.state.status is RunStatus.RUNNING
        ]
        assert len(running) == 1
        before = len(model.requests)
        outcome = await service.resume_run(identity, running[0].run_id, request_b)
        assert outcome.state.status is RunStatus.FAILED
        assert outcome.state.terminal_error == "context_summary_persistence_missing"
        assert len(model.requests) == before
        persisted = transcript.load_summary(session.session_id)
        assert persisted == saved_a
        assert persisted.version == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("version", 9),
        ("text", "TAMPERED SUMMARY TEXT"),
        ("model_call_id", "tampered-summary-call"),
        ("covered_entry_refs", ("run-2:user",)),
        ("source_version", "sha256:" + "0" * 64),
    ],
)
def test_cross_run_summary_mismatched_persisted_identity_fails_closed(
    field: str, value: Any
) -> None:
    async def scenario() -> None:
        (
            model,
            service,
            identity,
            session,
            request_b,
            _,
            transcript,
        ) = await _prepare_cross_run_second_summary(crash_after_save=True)
        saved_b = transcript.load_summary(session.session_id)
        assert saved_b is not None and saved_b.version == 2
        transcript._summaries[session.session_id] = replace(  # type: ignore[attr-defined]
            saved_b, **{field: value}
        )
        runs = await service.list_runs(identity, session.session_id)
        running = [
            view
            for view in runs
            if view.state is not None and view.state.status is RunStatus.RUNNING
        ]
        assert len(running) == 1
        before = len(model.requests)
        outcome = await service.resume_run(identity, running[0].run_id, request_b)
        assert outcome.state.status is RunStatus.FAILED
        assert outcome.state.terminal_error == "context_summary_persistence_missing"
        assert len(model.requests) == before

    asyncio.run(scenario())


def test_builder_rejects_misordered_history_projection() -> None:
    fixture = reuse._SessionFixture()
    projection = fixture.projector.project(fixture.session_id, fixture.entries).history_projection
    history = tuple(entry.as_context_message() for entry in reversed(fixture.entries))
    builder = ContextBuilder("Policy", 8000, 256)
    with pytest.raises(ContractValidationError, match="served history messages"):
        timeline.build(
            builder,
            history=history,
            history_projection=projection,
            manifest=timeline.base_manifest(),
        )


def test_session_projection_validator_rejects_stale_version_and_digest() -> None:
    fixture = reuse._SessionFixture()
    projection = fixture.projector.project(fixture.session_id, fixture.entries).history_projection
    changed = (replace(fixture.entries[0], content="first user turn changed"), fixture.entries[1])
    with pytest.raises(ContractValidationError, match="does not match"):
        fixture.projector.validate_projection_against_entries(
            fixture.session_id, projection, changed
        )
    with pytest.raises(ContractValidationError, match="transcript order"):
        fixture.projector.validate_projection_against_entries(
            fixture.session_id, projection, tuple(reversed(fixture.entries))
        )
    extra = (*fixture.entries, reuse._entry("entry-3", "third entry"))
    with pytest.raises(ContractValidationError, match="cover every transcript entry"):
        fixture.projector.validate_projection_against_entries(fixture.session_id, projection, extra)


def test_non_storage_projection_publish_failure_preserves_committed_answer(monkeypatch) -> None:
    async def scenario() -> None:
        store = InMemoryTranscript()
        service, _, _ = reuse._service(store, "answer survives")
        actor = reuse._identity()
        session = service.create_session(actor)

        async def fail(*args: Any, **kwargs: Any) -> Any:
            raise ContractValidationError("derived projection could not be validated")

        monkeypatch.setattr(store, "save_history_projection_async", fail)
        outcome = await service.run(
            actor,
            make_run_request(
                session_id=session.session_id, client_request_id="publish-failure", text="first"
            ),
        )
        assert outcome.state.status is RunStatus.SUCCEEDED
        snapshot = store.snapshot(session.session_id)
        assert snapshot[-1].role is MessageRole.ASSISTANT
        assert snapshot[-1].content == "answer survives"

    asyncio.run(scenario())


@pytest.mark.parametrize("ref_length", [120, 121, 128])
def test_long_source_refs_get_bounded_deterministic_snip_refs(ref_length: int) -> None:
    source_ref = "m" * ref_length
    compressed = snip_compressed_ref(source_ref)
    assert compressed == snip_compressed_ref(source_ref)
    assert len(compressed) <= 128
    block = ContextBlock(
        role=MessageRole.USER,
        content="memory content",
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.MEMORY, ref_id=source_ref),
        token_estimate=4,
    )
    entry = snip_entry(
        block=block,
        original_content="memory content",
        session_id="session-1",
        run_id="run-1",
    )
    assert entry.compressed_ref == compressed
    assert entry.original_refs == (source_ref,)
    memory = ContextMessage(
        role=MessageRole.USER,
        content="memory " + "z" * 600,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.MEMORY, ref_id=source_ref),
    )
    snapshot = timeline.build(ContextBuilder("Policy", 1800, 256), memory_candidates=(memory,))
    assert any(action.startswith("snip-v1:") for action in snapshot.truncation_actions)
    index_entries = snapshot.build_metadata["compaction"]["original_index"]["entries"]
    assert len(index_entries) == 1
    assert len(index_entries[0]["compressed_ref"]) <= 128
    assert tuple(index_entries[0]["original_refs"]) == (source_ref,)


def test_long_ref_alias_cannot_collide_with_a_legal_direct_ref() -> None:
    long_ref = "a" * 121
    copied_alias_shape = "h:" + hashlib.sha256(long_ref.encode("utf-8")).hexdigest()
    assert len(copied_alias_shape) == 66
    alias = snip_compressed_ref(long_ref)
    escaped = snip_compressed_ref(copied_alias_shape)
    assert len(alias) <= 128 and len(escaped) <= 128
    assert alias != escaped
    assert escaped.startswith("snip-v1:e:")


def test_summary_completion_baseline_survives_loop_checkpoint_roundtrip() -> None:
    state = LoopState(
        model_calls=7,
        context_summary_status="completed",
        context_summary_version=1,
        context_summary_source_version="sha256:" + "b" * 64,
        context_summary_entry_refs=("entry-1",),
        context_summary_model_call_id="summary-call-1",
        context_summary_digest="sha256:" + "a" * 64,
        context_summary_completed_model_calls=3,
    )
    restored = LoopState.from_checkpoint_dict(state.to_checkpoint_dict())
    assert restored.context_summary_completed_model_calls == 3
    assert restored.model_calls == 7
    assert restored == state


def test_incremental_projection_reuses_only_verified_prefix() -> None:
    fixture = reuse._SessionFixture()
    first = fixture.projector.project(fixture.session_id, fixture.entries).history_projection
    fixture.store.save_history_projection(fixture.session_id, first)
    third_entry = reuse._entry("entry-3", "third entry")
    appended = fixture.projector.project(
        fixture.session_id, (*fixture.entries, third_entry)
    ).history_projection
    assert appended.change_reason == "append"
    assert appended.projection_version == first.projection_version + 1
    assert appended.entries[0] is first.entries[0]
    assert appended.entries[1] is first.entries[1]
    assert appended.entries[2] is not first.entries[0]

    fixture.store.save_history_projection(fixture.session_id, appended)
    changed = (
        replace(fixture.entries[0], content="first user turn changed"),
        fixture.entries[1],
        third_entry,
    )
    rebuilt = fixture.projector.project(fixture.session_id, changed).history_projection
    assert rebuilt.projection_version == appended.projection_version + 1
    assert all(new is not old for new, old in zip(rebuilt.entries, appended.entries, strict=True))


def test_incremental_projection_does_not_reuse_on_reorder_or_authorization_change() -> None:
    fixture = reuse._SessionFixture()
    first = fixture.projector.project(fixture.session_id, fixture.entries).history_projection
    fixture.store.save_history_projection(fixture.session_id, first)
    reordered = fixture.projector.project(
        fixture.session_id, (fixture.entries[1], fixture.entries[0])
    ).history_projection
    assert reordered.change_reason == "order_change"
    assert all(new is not old for new, old in zip(reordered.entries, first.entries, strict=True))
    fixture.store.save_history_projection(fixture.session_id, reordered)
    authorized = fixture.projector.project(
        fixture.session_id,
        fixture.entries,
        authorization_version="user:user-1:scopes=anime:read,session:read",
    ).history_projection
    assert authorized.change_reason == "authorization_change"
    assert all(
        new is not old for new, old in zip(authorized.entries, reordered.entries, strict=True)
    )


def test_l2_recompaction_of_a_prior_microcompacted_block_is_a_rewrite() -> None:
    tool_call = AssistantToolCall(call_id="call-1", capability_id="search")
    exchange = (
        ContextMessage(
            role=MessageRole.ASSISTANT,
            content="",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.MODEL_OUTPUT, ref_id="response-1"),
            assistant_tool_calls=(tool_call,),
            continuation_ref="cont-1",
        ),
        ContextMessage(
            role=MessageRole.TOOL,
            content="result " * 200,
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.TOOL_RESULT, ref_id="invocation-1"),
            tool_call_id="call-1",
        ),
    )
    arguments: dict[str, Any] = {
        "execution_context": make_context(),
        "model_call_id": "model-1",
        "user_text": "继续当前任务",
        "user_ref": "user-input",
        "protocol_exchange": exchange,
    }
    first_builder = ContextBuilder("Policy", 1400, 128, compactor=DeterministicCompactor())
    first = first_builder.build(**arguments)
    prior = next(
        block
        for block in first.blocks
        if block.source.kind is SourceKind.TOOL_RESULT
        and block.content_version == "extractive-v1:microcompact"
    )
    second_compactor = DeterministicCompactor(
        policy_version="extractive-v2", summarizer=lambda text: text[:120]
    )
    second_builder = ContextBuilder("Policy", 1400, 128, compactor=second_compactor)
    second = second_builder.build(**arguments, previous_snapshot=first)
    metadata = second.build_metadata["compaction"]
    actions = metadata["actions"]
    assert any(
        action.get("level") == "microcompact" and "invocation-1" in action.get("refs", ())
        for action in actions
    )
    assert prior.source.ref_id == "invocation-1"
    assert metadata["reuse"]["rewrote_existing"] >= 1
