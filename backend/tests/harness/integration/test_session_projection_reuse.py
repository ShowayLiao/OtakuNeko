"""Session history projection reuse (CCO-P3).

The application layer binds the served Session history to committed entry
versions, journals that binding with the model call, and persists the adopted
projection on the Transcript. A later Run of the same Session must reuse the
stored baseline and project only newly committed entries instead of rewriting
the history it already served.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import replace

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_budget, make_context

from harness_adapters.fakes.approval_reviewer import ScriptedApprovalReviewer
from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_application.identity import AuthenticatedIdentity
from harness_application.profiles import ProfileRegistry
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import (
    InMemoryTranscript,
    TranscriptConflict,
    TranscriptEntry,
)
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewResult,
)
from harness_core.contracts.context import (
    ContextMessage,
    ContextSourceManifest,
    ContextSummaryRequest,
    MessageRole,
    SessionHistoryProjection,
    SessionHistoryRepresentation,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import PermissionMode, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_core.runtime.admission import InMemoryRunAdmission


def _profile_registry(*, max_history_messages: int = 4) -> ProfileRegistry:
    registry = ProfileRegistry()
    registry.register(
        Profile(
            profile_id="anime-assistant-v1",
            version="1.0",
            input_schema={"type": "string"},
            output_schema={"type": "string"},
            system_instruction="History window test profile.",
            context_policy=ProfileContextPolicy(
                source_allowlist=frozenset({"session"}),
                include_session_history=True,
                max_history_messages=max_history_messages,
            ),
            required_capabilities=frozenset({"anime"}),
            capability_allowlist=frozenset({"anime"}),
        )
    )
    return registry


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _service(
    store: InMemoryTranscript,
    *answers: str,
    profile_registry=None,
    finish_reasons=None,
    model=None,
    admission=None,
    id_factory=None,
    **runtime_kwargs,
):
    if model is None:
        reasons = tuple(finish_reasons or (FinishReason.STOP,) * len(answers))
        model = ScriptedModel(
            provider_id="fake-provider",
            model_id="fake-model",
            turns=tuple(
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content=answer,
                        ),
                    ),
                    finish_reason=reason,
                    safe_error=("provider_unavailable" if reason is FinishReason.ERROR else None),
                )
                for answer, reason in zip(answers, reasons, strict=True)
            ),
            capabilities=fake_model_capabilities(),
        )
    harness = make_runtime(
        model=model,
        profile_registry=profile_registry,
        **runtime_kwargs,
    )
    ids = iter(range(1, 10_000))
    service = SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        transcript=store,
        admission=admission,
        id_factory=id_factory or (lambda prefix: f"{prefix}-{next(ids)}"),
        clock=lambda: FIXED_NOW,
        profile_registry=profile_registry,
    )
    return service, harness, model


def _entry(ref: str, content: str, *, run_id: str = "run-history") -> TranscriptEntry:
    return TranscriptEntry(
        entry_id=ref,
        run_id=run_id,
        role=MessageRole.USER,
        content=content,
    )


class _SessionFixture:
    def __init__(self, session_id: str = "session-projection") -> None:
        self.store = InMemoryTranscript()
        self.store.create_session(
            session_id,
            owner_ref="user-1",
            tenant_id="tenant-1",
            created_at=FIXED_NOW,
        )
        self.session_id = session_id
        self.projector = SessionContextProjection(self.store)
        self.entries = (
            _entry("entry-1", "first user turn"),
            _entry("entry-2", "first answer", run_id="run-history"),
        )


def test_service_publishes_initial_projection_then_reuses_the_baseline() -> None:
    async def scenario() -> None:
        store = InMemoryTranscript()
        service, harness, _ = _service(store, "first answer", "second answer")
        identity = _identity()
        session = service.create_session(identity)

        first = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="projection-1",
                text="first user turn",
            ),
        )
        assert first.final_answer is not None
        assert first.final_answer.content == "first answer"

        initial = store.load_history_projection(session.session_id)
        assert initial is not None
        assert initial.change_reason == "initial"
        assert initial.projection_version == 1
        # The baseline covers the history served to this Run, which is empty.
        assert initial.journal_cursor == 0
        assert initial.entries == ()

        # The committed Snapshot carries the full entry binding while the journal
        # keeps only the compact version binding of the adopted projection.
        snapshots = first.snapshots
        assert snapshots
        committed = snapshots[-1].source_versions
        assert committed is not None
        assert committed.history_projection == initial
        events = await harness.journal.list_events(first.state.run_id)
        started = [event for event in events if event.event_type == "model.started"]
        assert len(started) == 1
        journaled = started[0].payload["context_source_versions"]["history_projection"]
        assert tuple(journaled.get("entries") or ()) == ()
        assert journaled["session_history_version"] == initial.session_history_version

        second = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="projection-2",
                text="second user turn",
            ),
        )
        assert second.final_answer is not None
        assert second.final_answer.content == "second answer"

        appended = store.load_history_projection(session.session_id)
        assert appended is not None
        assert appended.change_reason == "append"
        assert appended.baseline_version == initial.baseline_version
        assert appended.projection_version == initial.projection_version + 1
        assert appended.journal_cursor == 2
        assert len(appended.entries) == 2
        # Entries committed by the first Run are now covered raw, in order.
        assert [entry.representation for entry in appended.entries] == [
            SessionHistoryRepresentation.RAW,
            SessionHistoryRepresentation.RAW,
        ]
        assert all(entry.source_kind is SourceKind.SESSION_HISTORY for entry in appended.entries)
        assert len(appended.served_refs) == 2

    asyncio.run(scenario())


def test_unchanged_projection_keeps_its_version() -> None:
    fixture = _SessionFixture()
    first = fixture.projector.project(fixture.session_id, fixture.entries).history_projection
    fixture.store.save_history_projection(fixture.session_id, first)

    repeated = fixture.projector.project(fixture.session_id, fixture.entries).history_projection

    assert repeated.change_reason == "no_change"
    assert repeated.projection_version == first.projection_version
    assert repeated.baseline_version == first.baseline_version


def test_authorization_change_forces_a_rebuild_without_rewriting_entries() -> None:
    fixture = _SessionFixture()
    first = fixture.projector.project(
        fixture.session_id,
        fixture.entries,
        authorization_version="user:user-1:scopes=anime:read",
    ).history_projection
    fixture.store.save_history_projection(fixture.session_id, first)

    widened = fixture.projector.project(
        fixture.session_id,
        fixture.entries,
        authorization_version="user:user-1:scopes=anime:read,session:read",
    ).history_projection

    assert widened.change_reason == "authorization_change"
    assert widened.projection_version == first.projection_version + 1
    assert widened.baseline_version != first.baseline_version
    assert [entry.entry_ref for entry in widened.entries] == [
        entry.entry_ref for entry in first.entries
    ]


def test_stale_projection_write_is_rejected() -> None:
    fixture = _SessionFixture()
    first = fixture.projector.project(fixture.session_id, fixture.entries).history_projection
    fixture.store.save_history_projection(fixture.session_id, first)
    stale = SessionHistoryProjection(
        baseline_version=first.baseline_version,
        policy_version=first.policy_version,
        projection_version=first.projection_version,
        journal_cursor=first.journal_cursor,
        session_history_version="sha256:" + "0" * 64,
        entries=first.entries,
        served_refs=first.served_refs,
        retained_refs=first.retained_refs,
        change_reason="initial",
    )

    with pytest.raises(TranscriptConflict):
        fixture.store.save_history_projection(fixture.session_id, stale)
    with pytest.raises(TranscriptConflict):
        fixture.store.save_history_projection(
            fixture.session_id,
            stale,
            expected_version=first.projection_version + 1,
        )


def test_summary_transition_marks_covered_entries_as_summarized() -> None:
    fixture = _SessionFixture()
    first = fixture.projector.project(fixture.session_id, fixture.entries).history_projection
    fixture.store.save_history_projection(fixture.session_id, first)
    covered = fixture.entries[0]
    request = ContextSummaryRequest(
        summary_version=1,
        source_version=SessionContextProjection._entries_version((covered,)),
        entry_refs=(covered.entry_id,),
        source_messages=(covered.as_context_message(),),
    )
    fixture.projector.save_summary(
        fixture.session_id,
        request,
        text="summary of the first user turn",
        model_call_id="model-call-summary",
    )

    summary_projection = fixture.projector.project(fixture.session_id, fixture.entries)
    summarized = summary_projection.history_projection

    assert summarized.change_reason == "summary_change"
    assert summarized.summary_version == 1
    assert summarized.summary_ref == f"summary:{fixture.session_id}:1"
    # Covered entries are represented by the summary, not by a raw binding.
    assert [entry.entry_ref for entry in summarized.entries] == [fixture.entries[1].entry_id]
    assert [entry.representation for entry in summarized.entries] == [
        SessionHistoryRepresentation.RAW
    ]
    refs = [message.source.ref_id for message in summary_projection.messages]
    assert f"summary:{fixture.session_id}:1" in refs
    assert covered.entry_id not in refs
    assert fixture.entries[1].entry_id in refs


def test_builder_manifest_and_hash_bind_the_projection_identity() -> None:
    fixture = _SessionFixture()
    projection = fixture.projector.project(fixture.session_id, fixture.entries).history_projection
    builder = ContextBuilder("Policy", 8000, 256)
    manifest = ContextSourceManifest(
        session_history_version="history-v1",
        journal_cursor=0,
        memory_scope_version="memory-v1",
        visible_tool_definitions_version="tools-v1",
        policy_template_version="policy-v1",
        run_budget_version="budget-v1",
        compaction_policy_version="compaction-v1",
    )

    snapshot = builder.build(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="task",
        user_ref="input",
        history=tuple(
            ContextMessage(
                role=MessageRole.USER,
                content=entry.content,
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=entry.entry_id),
            )
            for entry in fixture.entries
        ),
        source_versions=manifest,
        history_projection=projection,
    )

    assert snapshot.source_versions is not None
    assert snapshot.source_versions.history_projection == projection
    assert snapshot.build_metadata["history_projection"]["baseline_version"] == (
        projection.baseline_version
    )
    restored = ContextSourceManifest.from_dict(snapshot.source_versions.to_dict())
    assert restored.history_projection == projection


def test_profile_trimmed_history_is_not_published_as_the_served_projection() -> None:
    async def scenario() -> None:
        store = InMemoryTranscript()
        service, harness, model = _service(
            store,
            "first answer",
            "second answer",
            "third answer",
            "fourth answer",
            profile_registry=_profile_registry(max_history_messages=4),
        )
        identity = _identity()
        session = service.create_session(identity)

        for index in range(1, 5):
            outcome = await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id=f"trimmed-projection-{index}",
                    text=f"question {index}",
                ),
            )
            assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
            if index == 3:
                third = store.load_history_projection(session.session_id)
                assert third is not None
                assert third.journal_cursor == 4

        # The fourth Run receives six transcript entries, trims them to the profile
        # window of four and must discard the projection computed from the untrimmed
        # history instead of publishing a claim that is not the served projection.
        snapshot = outcome.snapshots[-1]
        assert "history_projection_trimmed" in snapshot.warnings
        assert snapshot.source_versions is not None
        assert snapshot.source_versions.history_projection is None
        served = [
            message
            for message in model.requests[-1].messages
            if message.source is not None and message.source.kind is SourceKind.SESSION_HISTORY
        ]
        assert len(served) == 4

        events = await harness.journal.list_events(outcome.state.run_id)
        started = [event for event in events if event.event_type == "model.started"]
        assert len(started) == 1
        journaled = started[0].payload["context_source_versions"]
        assert journaled.get("history_projection") is None

        retained = store.load_history_projection(session.session_id)
        assert retained is not None
        assert retained.projection_version == third.projection_version
        assert retained.journal_cursor == third.journal_cursor
        assert retained == third

    asyncio.run(scenario())


def test_failed_run_does_not_publish_a_projection() -> None:
    async def scenario() -> None:
        store = InMemoryTranscript()
        service, _harness, _model = _service(
            store,
            "published answer",
            "failed answer",
            finish_reasons=(FinishReason.STOP, FinishReason.ERROR),
        )
        identity = _identity()
        session = service.create_session(identity)

        first = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="publish-success",
                text="successful run",
            ),
        )
        assert first.state.status is RunStatus.SUCCEEDED
        initial = store.load_history_projection(session.session_id)
        assert initial is not None
        assert initial.change_reason == "initial"
        assert initial.journal_cursor == 0

        failed = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="publish-failure",
                text="failed run",
            ),
        )
        assert failed.state.status is RunStatus.FAILED

        retained = store.load_history_projection(session.session_id)
        assert retained == initial

    asyncio.run(scenario())


class _ModelStartedCrash(RuntimeError):
    """模拟进程在模型调用提交前中断。"""


class _CrashBeforeModelStarted:
    def __init__(self, journal) -> None:
        self._journal = journal
        self._tripped = False

    def __getattr__(self, name):
        return getattr(self._journal, name)

    async def commit(self, commit: JournalCommit) -> None:
        if not self._tripped and any(
            event.event_type == EventType.MODEL_STARTED for event in commit.events
        ):
            self._tripped = True
            raise _ModelStartedCrash("process stopped before the model call")
        await self._journal.commit(commit)


def test_interrupted_run_does_not_publish_a_projection() -> None:
    async def scenario() -> None:
        store = InMemoryTranscript()
        service, harness, _ = _service(store, "first answer")
        identity = _identity()
        session = service.create_session(identity)

        first = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="interrupted-publish-1",
                text="first run",
            ),
        )
        assert first.state.status is RunStatus.SUCCEEDED
        initial = store.load_history_projection(session.session_id)
        assert initial is not None

        crashing_model = ScriptedModel(
            provider_id="fake-provider",
            model_id="fake-model",
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="interrupted answer",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
            ),
            capabilities=fake_model_capabilities(),
        )
        crashing_harness = make_runtime(
            model=crashing_model,
            journal=_CrashBeforeModelStarted(harness.journal),
        )
        ids = iter(range(5000, 10_000))
        crashing = SessionService(
            runtime=crashing_harness.runtime,
            journal=crashing_harness.journal,
            transcript=store,
            id_factory=lambda prefix: f"{prefix}-{next(ids)}",
            clock=lambda: FIXED_NOW,
        )
        outcome = None
        with contextlib.suppress(_ModelStartedCrash):
            outcome = await crashing.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id="interrupted-publish-2",
                    text="interrupted run",
                ),
            )
        if outcome is not None:
            assert outcome.state.status is not RunStatus.SUCCEEDED

        retained = store.load_history_projection(session.session_id)
        assert retained == initial

    asyncio.run(scenario())


def test_sqlite_projection_survives_reopen_and_rejects_stale_writes(tmp_path) -> None:
    path = tmp_path / "transcript.sqlite3"
    store = SQLiteTranscript(path)
    try:
        store.create_session(
            "session-sqlite",
            owner_ref="user-1",
            tenant_id="tenant-1",
            created_at=FIXED_NOW,
        )
        projection = SessionContextProjection(store).project("session-sqlite", ())
        initial = projection.history_projection
        assert initial is not None
        store.save_history_projection("session-sqlite", initial)
    finally:
        store.close()

    reopened = SQLiteTranscript(path)
    try:
        assert reopened.load_history_projection("session-sqlite") == initial
        with pytest.raises(TranscriptConflict):
            reopened.save_history_projection(
                "session-sqlite",
                initial,
                expected_version=initial.projection_version + 1,
            )
    finally:
        reopened.close()


def _invoke_turn() -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(
                ToolProposal(
                    proposal_id="proposal-1",
                    capability_id=FAKE_SEARCH_CAPABILITY.capability_id,
                    capability_version=FAKE_SEARCH_CAPABILITY.capability_version,
                    action_id=FAKE_SEARCH_CAPABILITY.action_id,
                    arguments={"query": "space"},
                ),
            ),
        ),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )


def test_waiting_run_does_not_publish_a_projection() -> None:
    async def scenario() -> None:
        store = InMemoryTranscript()
        model = ScriptedModel(
            provider_id="fake-provider",
            model_id="fake-model",
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="first answer",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
                _invoke_turn(),
            ),
            capabilities=fake_model_capabilities(),
        )
        reviewer = ScriptedApprovalReviewer(
            results=(
                ApprovalReviewResult(
                    decision=ApprovalReviewDecision.ESCALATE,
                    reason="需要用户确认。",
                ),
            )
        )
        service, _harness, _ = _service(
            store,
            model=model,
            definitions=(
                replace(FAKE_SEARCH_CAPABILITY, approval_policy_ref="approval-anime-search"),
            ),
            tool=FakeReadOnlySearchTool(),
            approval_reviewer=reviewer,
        )
        identity = _identity()
        session = service.create_session(identity)

        first = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="waiting-publish-1",
                text="first run",
            ),
        )
        assert first.state.status is RunStatus.SUCCEEDED
        initial = store.load_history_projection(session.session_id)
        assert initial is not None

        waiting = await service.run(
            identity,
            replace(
                make_run_request(
                    session_id=session.session_id,
                    client_request_id="waiting-publish-2",
                    text="second run",
                ),
                permission_mode=PermissionMode.AUTO,
            ),
        )
        assert waiting.state.status is RunStatus.WAITING_APPROVAL, (
            waiting.result.to_dict() if waiting.result is not None else None
        )

        retained = store.load_history_projection(session.session_id)
        assert retained == initial

    asyncio.run(scenario())


def _ids(start: int):
    counter = iter(range(start, start + 1000))
    return lambda prefix: f"{prefix}-{next(counter)}"


def _long_model(count: int) -> ScriptedModel:
    return ScriptedModel(
        provider_id="fake-provider",
        model_id="fake-model",
        turns=tuple(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content=f"answer {index} " + "x" * 400,
                    ),
                ),
                finish_reason=FinishReason.STOP,
            )
            for index in range(count)
        ),
        capabilities=fake_model_capabilities(),
    )


async def _seed_session(store, budget, admission, turns: int):
    service, harness, _ = _service(
        store,
        model=_long_model(turns),
        context_limit=12_000,
        budget=budget,
        admission=admission,
    )
    identity = _identity()
    session = service.create_session(identity)
    for index in range(turns):
        outcome = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id=f"seed-{index}",
                text=f"question {index} " + "x" * 400,
            ),
        )
        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    return service, harness, session, identity


@pytest.mark.parametrize(
    ("context_limit", "visible_count", "uncovered_count"),
    ((1500, 0, 10), (2500, 2, 8), (4096, 4, 6)),
)
def test_builder_budget_exclusion_discards_served_projection_claims(
    context_limit: int,
    visible_count: int,
    uncovered_count: int,
) -> None:
    async def scenario() -> None:
        store = InMemoryTranscript()
        admission = InMemoryRunAdmission()
        budget = make_budget(
            max_input_tokens=60_000,
            max_output_tokens=2048,
            max_model_calls=8,
        )
        service, harness, session, identity = await _seed_session(store, budget, admission, 5)
        before = store.load_history_projection(session.session_id)
        assert before is not None
        # The published baseline lags by one Run: ten entries are committed, eight
        # of them were already projected when the fifth Run succeeded.
        assert len(before.served_refs) == 8

        model = _long_model(1)
        trimmed, trimmed_harness, _ = _service(
            store,
            model=model,
            context_limit=context_limit,
            budget=budget,
            journal=harness.journal,
            admission=admission,
            id_factory=_ids(20_000),
        )
        outcome = await trimmed.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id=f"trim-{context_limit}",
                text="question 5 " + "x" * 400,
            ),
        )
        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        snapshot = outcome.snapshots[-1]
        assert "history_projection_trimmed" in snapshot.warnings
        assert snapshot.source_versions is not None
        assert snapshot.source_versions.history_projection is None
        marker = snapshot.build_metadata["history_projection_trimmed"]
        assert marker["reason"] == "builder_budget_exclusion"
        assert len(marker["uncovered_refs"]) == uncovered_count
        visible = [
            block for block in snapshot.blocks if block.source.kind is SourceKind.SESSION_HISTORY
        ]
        assert len(visible) == visible_count
        requested = [
            message
            for message in model.requests[-1].messages
            if message.source is not None and message.source.kind is SourceKind.SESSION_HISTORY
        ]
        assert len(requested) == visible_count
        events = await trimmed_harness.journal.list_events(outcome.state.run_id)
        started = [event for event in events if event.event_type == EventType.MODEL_STARTED]
        assert started
        assert started[0].payload["context_source_versions"].get("history_projection") is None
        after = store.load_history_projection(session.session_id)
        assert after == before

    asyncio.run(scenario())


def test_full_window_adopts_and_publishes_the_complete_projection() -> None:
    async def scenario() -> None:
        store = InMemoryTranscript()
        admission = InMemoryRunAdmission()
        budget = make_budget(
            max_input_tokens=60_000,
            max_output_tokens=2048,
            max_model_calls=8,
        )
        _service_a, harness, session, identity = await _seed_session(store, budget, admission, 5)
        before = store.load_history_projection(session.session_id)
        assert before is not None
        assert before.projection_version == 5

        model = _long_model(1)
        service, _harness, _ = _service(
            store,
            model=model,
            context_limit=12_000,
            budget=budget,
            journal=harness.journal,
            admission=admission,
            id_factory=_ids(20_000),
        )
        outcome = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="full-window",
                text="question 5 " + "x" * 400,
            ),
        )
        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        snapshot = outcome.snapshots[-1]
        assert "history_projection_trimmed" not in snapshot.warnings
        assert snapshot.source_versions is not None
        assert snapshot.source_versions.history_projection is not None
        visible = [
            block for block in snapshot.blocks if block.source.kind is SourceKind.SESSION_HISTORY
        ]
        assert len(visible) == 10
        after = store.load_history_projection(session.session_id)
        assert after is not None
        assert after.projection_version == before.projection_version + 1
        assert after.baseline_version == before.baseline_version
        assert len(after.served_refs) == 10
        assert [entry.representation for entry in after.entries] == [
            SessionHistoryRepresentation.RAW
        ] * 10

    asyncio.run(scenario())


def test_memory_budget_exclusion_does_not_invalidate_history_projection() -> None:
    store = InMemoryTranscript()
    store.create_session(
        "session-memory-trim",
        owner_ref="user-1",
        tenant_id="tenant-1",
        created_at=FIXED_NOW,
    )
    projector = SessionContextProjection(store)
    entries = (
        TranscriptEntry(
            entry_id="entry-1",
            run_id="run-history",
            role=MessageRole.USER,
            content="first user turn " + "u" * 400,
        ),
        TranscriptEntry(
            entry_id="entry-2",
            run_id="run-history",
            role=MessageRole.ASSISTANT,
            content="first answer " + "a" * 400,
        ),
    )
    projection = projector.project("session-memory-trim", entries)
    assert projection.history_projection is not None
    builder = ContextBuilder("Policy", 2000, 256)
    memory = ContextMessage(
        role=MessageRole.USER,
        content="m" * 3000,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.MEMORY, ref_id="memory:1"),
    )
    snapshot = builder.build(
        execution_context=make_context(),
        model_call_id="model-memory-trim",
        user_text="continue",
        user_ref="user-input",
        history=projection.messages,
        memory_candidates=(memory,),
        source_versions=ContextSourceManifest(
            session_history_version="1",
            journal_cursor=1,
            memory_scope_version="1",
            visible_tool_definitions_version="1",
            policy_template_version="1",
            run_budget_version="1",
            compaction_policy_version="v1",
        ),
        history_projection=projection.history_projection,
    )
    assert "memory:1" in snapshot.excluded_refs
    assert "history_projection_trimmed" not in snapshot.warnings
    assert "history_projection" in snapshot.build_metadata
    assert snapshot.source_versions is not None
    assert snapshot.source_versions.history_projection == projection.history_projection
    served = [
        block.source.ref_id
        for block in snapshot.blocks
        if block.source.kind is SourceKind.SESSION_HISTORY
    ]
    assert served == ["entry-1", "entry-2"]


def test_failed_assistant_commit_does_not_publish_a_projection(monkeypatch) -> None:
    async def scenario() -> None:
        store = InMemoryTranscript()
        service, _harness, _ = _service(store, "first answer", "second answer")
        identity = _identity()
        session = service.create_session(identity)
        first = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="commit-fail-1",
                text="first user turn",
            ),
        )
        assert first.state.status is RunStatus.SUCCEEDED
        initial = store.load_history_projection(session.session_id)
        assert initial is not None
        entries_before = store.snapshot(session.session_id)

        async def blocked_commit(*_args, **_kwargs) -> None:
            raise RuntimeError("assistant commit interrupted for test")

        monkeypatch.setattr(service, "_commit_assistant_turn", blocked_commit)
        with pytest.raises(RuntimeError, match="assistant commit interrupted"):
            await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id="commit-fail-2",
                    text="second user turn",
                ),
            )
        retained = store.load_history_projection(session.session_id)
        assert retained == initial
        entries_after = store.snapshot(session.session_id)
        committed_runs = {
            entry.run_id for entry in entries_after if entry.role is MessageRole.ASSISTANT
        }
        assert len(committed_runs) == 1
        assert len(entries_after) == len(entries_before) + 1

    asyncio.run(scenario())
