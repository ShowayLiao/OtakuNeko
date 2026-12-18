"""Chat retry keeps one logical turn while every attempt stays auditable."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_runtime

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import (
    RetryRejected,
    SessionBusy,
    SessionService,
)
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import (
    RetryAttemptConflict,
    TranscriptEntry,
)
from harness_core.contracts.context import MessageRole
from harness_core.contracts.execution import (
    TERMINAL_RUN_STATUSES,
    RunRequest,
    RunStatus,
    UserInput,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamEvent,
    ModelStreamFact,
    ProviderCapabilities,
)
from harness_core.contracts.session import CommandActor

_TURN_TEXT = "深度点评一下 fx 久留美战士"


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


def _scripted(*finish_reasons: FinishReason) -> ScriptedModel:
    turns = tuple(
        ScriptedTurn(
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(
                    disposition=Disposition.ANSWERED,
                    content=f"第{index}次尝试的回答",
                ),
            ),
            finish_reason=finish_reason,
            safe_error=("provider_unavailable" if finish_reason is FinishReason.ERROR else None),
        )
        for index, finish_reason in enumerate(finish_reasons, start=1)
    )
    return ScriptedModel(
        provider_id="scripted-retry",
        model_id="retry-model",
        turns=turns,
        capabilities=fake_model_capabilities(),
    )


class _GatedModel:
    """Delegates to a ScriptedModel but holds one selected model call.

    The gate replaces timing assumptions with an explicit handshake so the test can
    observe a Run that is genuinely still active.
    """

    def __init__(self, inner: ScriptedModel, *, gate_call: int) -> None:
        self._inner = inner
        self._gate_call = gate_call
        self._calls = 0
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    @property
    def provider_id(self) -> str:
        return self._inner.provider_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._inner.capabilities

    @property
    def requests(self) -> tuple[ModelRequest, ...]:
        return self._inner.requests

    async def _wait_at_gate(self) -> None:
        self._calls += 1
        if self._calls == self._gate_call:
            self.started.set()
            await self.release.wait()

    async def infer(self, request: ModelRequest) -> ModelResponse:
        await self._wait_at_gate()
        return await self._inner.infer(request)

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        await self._wait_at_gate()
        async for event in self._inner.stream(request):
            yield event

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        await self._wait_at_gate()
        async for fact in self._inner.stream_control(request):
            yield fact


class _Service:
    def __init__(self, model: ScriptedModel | _GatedModel, tmp_path: Path) -> None:
        self.journal = SQLiteRunJournal(tmp_path / "journal.db")
        self.transcript = SQLiteTranscript(tmp_path / "transcript.db")
        self.harness = make_runtime(model=model, journal=self.journal)
        counters = {"session": 0, "run": 0}

        def id_factory(prefix: str) -> str:
            counters[prefix] = counters.get(prefix, 0) + 1
            return f"{prefix}-{counters[prefix]}"

        self.service = SessionService(
            runtime=self.harness.runtime,
            journal=self.journal,
            transcript=self.transcript,
            id_factory=id_factory,
        )
        self.session_id = self.service.create_session(_identity()).session_id
        self.model = model

    def request(
        self,
        *,
        key: str,
        text: str = _TURN_TEXT,
        retry_of: str | None = None,
    ) -> RunRequest:
        return RunRequest(
            session_id=self.session_id,
            input=UserInput(text=text),
            agent_profile_ref="anime-assistant-v1",
            client_request_id=key,
            run_options={"retry_of_run_id": retry_of} if retry_of is not None else {},
        )

    def actor(self) -> CommandActor:
        return CommandActor(
            tenant_id="tenant-1",
            principal_id="user-1",
            session_id=self.session_id,
        )

    def raw_entries(self) -> tuple[TranscriptEntry, ...]:
        return self.transcript.snapshot(self.session_id)


def test_failed_retry_appends_one_attempt_without_duplicating_the_user_turn(
    tmp_path: Path,
) -> None:
    setup = _Service(_scripted(FinishReason.ERROR, FinishReason.STOP), tmp_path)
    identity = _identity()

    async def scenario() -> None:
        failed = await setup.service.run(identity, setup.request(key="key-1"))
        assert failed.state.status is RunStatus.FAILED
        assert [
            (entry.entry_id, entry.turn_id, entry.attempt_no, entry.retry_of_run_id)
            for entry in setup.raw_entries()
        ] == [("run-1:user", None, 1, None)]

        succeeded = await setup.service.run(identity, setup.request(key="key-2", retry_of="run-1"))
        assert succeeded.state.status is RunStatus.SUCCEEDED

        assert [
            (entry.entry_id, entry.turn_id, entry.attempt_no, entry.retry_of_run_id)
            for entry in setup.raw_entries()
        ] == [
            ("run-1:user", None, 1, None),
            ("run-2:user", "run-1", 2, "run-1"),
            ("run-2:assistant", "run-1", 2, None),
        ]
        snapshot = await setup.service._history_reader.snapshot(
            setup.actor(), exclude_run_id="run-3"
        )
        assert [message.content for message in snapshot.messages] == [
            _TURN_TEXT,
            "第2次尝试的回答",
        ]
        # The retried run's own context never sees the failed attempt again.
        retry_context = setup.model.requests[1].messages
        assert [
            message.content for message in retry_context if message.role is MessageRole.USER
        ] == [_TURN_TEXT]
        assert not any(message.role is MessageRole.ASSISTANT for message in retry_context)

    asyncio.run(scenario())


def test_history_without_retry_exclusion_keeps_failed_turn_until_replaced(
    tmp_path: Path,
) -> None:
    setup = _Service(_scripted(FinishReason.ERROR, FinishReason.STOP), tmp_path)

    async def scenario() -> None:
        await setup.service.run(_identity(), setup.request(key="key-1"))
        before_retry = await setup.service._history_reader.snapshot(
            setup.actor(), exclude_run_id="run-2"
        )
        assert [message.content for message in before_retry.messages] == [_TURN_TEXT]
        assert before_retry.messages[0].role is MessageRole.USER

        await setup.service.run(_identity(), setup.request(key="key-2", retry_of="run-1"))
        after_retry = await setup.service._history_reader.snapshot(
            setup.actor(), exclude_run_id="run-3"
        )
        assert [message.content for message in after_retry.messages] == [
            _TURN_TEXT,
            "第2次尝试的回答",
        ]

    asyncio.run(scenario())


def test_three_attempts_keep_one_turn_and_reject_superseded_targets(
    tmp_path: Path,
) -> None:
    setup = _Service(
        _scripted(FinishReason.ERROR, FinishReason.ERROR, FinishReason.STOP),
        tmp_path,
    )
    identity = _identity()

    async def scenario() -> None:
        await setup.service.run(identity, setup.request(key="key-1"))
        await setup.service.run(identity, setup.request(key="key-2", retry_of="run-1"))
        with pytest.raises(RetryRejected) as stale:
            await setup.service.run(identity, setup.request(key="key-3", retry_of="run-1"))
        assert stale.value.reason == "stale_attempt"
        assert [entry.attempt_no for entry in setup.raw_entries()] == [1, 2]

        succeeded = await setup.service.run(identity, setup.request(key="key-4", retry_of="run-2"))
        assert succeeded.state.status is RunStatus.SUCCEEDED
        attempts = [
            (entry.attempt_no, entry.retry_of_run_id)
            for entry in setup.raw_entries()
            if entry.role is MessageRole.USER
        ]
        assert attempts == [(1, None), (2, "run-1"), (3, "run-2")]

    asyncio.run(scenario())


def test_retry_rejects_non_failed_target_and_changed_input(tmp_path: Path) -> None:
    setup = _Service(_scripted(FinishReason.STOP, FinishReason.STOP), tmp_path)
    identity = _identity()

    async def scenario() -> None:
        await setup.service.run(identity, setup.request(key="key-1"))
        with pytest.raises(RetryRejected) as not_failed:
            await setup.service.run(identity, setup.request(key="key-2", retry_of="run-1"))
        assert not_failed.value.reason == "not_failed"

        with pytest.raises(RetryRejected) as unknown:
            await setup.service.run(identity, setup.request(key="key-3", retry_of="run-missing"))
        assert unknown.value.reason == "unknown_run"

    asyncio.run(scenario())


def test_retry_rejects_changed_text_for_the_same_turn(tmp_path: Path) -> None:
    setup = _Service(_scripted(FinishReason.ERROR, FinishReason.STOP), tmp_path)
    identity = _identity()

    async def scenario() -> None:
        await setup.service.run(identity, setup.request(key="key-1"))
        with pytest.raises(RetryRejected) as changed:
            await setup.service.run(
                identity,
                setup.request(key="key-2", text="换成另一句话", retry_of="run-1"),
            )
        assert changed.value.reason == "input_mismatch"

    asyncio.run(scenario())


def test_retry_idempotent_replay_returns_the_same_attempt(tmp_path: Path) -> None:
    setup = _Service(_scripted(FinishReason.ERROR, FinishReason.STOP), tmp_path)
    identity = _identity()

    async def scenario() -> None:
        await setup.service.run(identity, setup.request(key="key-1"))
        request = setup.request(key="key-2", retry_of="run-1")
        first = await setup.service.accept_run(identity, request)
        second = await setup.service.accept_run(identity, request)
        assert first.run_id == second.run_id == "run-2"
        await setup.service.run(identity, request)
        user_attempts = [entry for entry in setup.raw_entries() if entry.role is MessageRole.USER]
        assert [entry.attempt_no for entry in user_attempts] == [1, 2]

    asyncio.run(scenario())


def test_concurrent_retries_admit_exactly_one_new_attempt(tmp_path: Path) -> None:
    setup = _Service(_scripted(FinishReason.ERROR, FinishReason.STOP), tmp_path)
    identity = _identity()

    async def scenario() -> None:
        await setup.service.run(identity, setup.request(key="key-1"))
        results = await asyncio.gather(
            setup.service.accept_run(identity, setup.request(key="key-2", retry_of="run-1")),
            setup.service.accept_run(identity, setup.request(key="key-3", retry_of="run-1")),
            return_exceptions=True,
        )
        admitted = [item for item in results if not isinstance(item, BaseException)]
        assert len(admitted) == 1
        attempt = setup.transcript.latest_attempt(setup.session_id, "run-1")
        assert attempt is not None
        assert attempt.run_id == admitted[0].run_id
        assert attempt.attempt_no == 2

    asyncio.run(scenario())


def test_store_rejects_a_second_attempt_for_the_same_target(tmp_path: Path) -> None:
    with SQLiteTranscript(tmp_path / "transcript.db") as transcript:
        transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
        transcript.append_committed(
            "session-1",
            TranscriptEntry(
                entry_id="run-1:user",
                run_id="run-1",
                role=MessageRole.USER,
                content=_TURN_TEXT,
            ),
            committed_at="2026-11-24T00:00:00Z",
        )
        transcript.append_committed(
            "session-1",
            TranscriptEntry(
                entry_id="run-2:user",
                run_id="run-2",
                role=MessageRole.USER,
                content=_TURN_TEXT,
                turn_id="run-1",
                retry_of_run_id="run-1",
            ),
            committed_at="2026-11-24T00:00:01Z",
            expected_previous_run_id="run-1",
        )
        with pytest.raises(RetryAttemptConflict):
            transcript.append_committed(
                "session-1",
                TranscriptEntry(
                    entry_id="run-3:user",
                    run_id="run-3",
                    role=MessageRole.USER,
                    content=_TURN_TEXT,
                    turn_id="run-1",
                    retry_of_run_id="run-1",
                ),
                committed_at="2026-11-24T00:00:02Z",
                expected_previous_run_id="run-1",
            )


def test_each_attempt_retains_its_own_journal(tmp_path: Path) -> None:
    setup = _Service(_scripted(FinishReason.ERROR, FinishReason.STOP), tmp_path)
    identity = _identity()

    async def scenario() -> None:
        await setup.service.run(identity, setup.request(key="key-1"))
        await setup.service.run(identity, setup.request(key="key-2", retry_of="run-1"))
        first_events = await setup.journal.list_events("run-1")
        second_events = await setup.journal.list_events("run-2")
        assert first_events
        assert second_events
        assert all(event.run_id == "run-1" for event in first_events)
        assert all(event.run_id == "run-2" for event in second_events)
        assert {event.event_type for event in first_events} >= {"run.failed"}
        assert {event.event_type for event in second_events} >= {"run.completed"}

    asyncio.run(scenario())


def test_v10_transcript_migrates_to_attempt_columns(tmp_path: Path) -> None:
    path = tmp_path / "transcript.db"
    with SQLiteTranscript(path) as transcript:
        transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
        transcript.append_committed(
            "session-1",
            TranscriptEntry(
                entry_id="run-1:user",
                run_id="run-1",
                role=MessageRole.USER,
                content=_TURN_TEXT,
            ),
            committed_at="2026-11-24T00:00:00Z",
        )
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("DROP INDEX IF EXISTS transcript_entries_turn_attempt")
        connection.execute("ALTER TABLE transcript_entries DROP COLUMN turn_id")
        connection.execute("ALTER TABLE transcript_entries DROP COLUMN attempt_no")
        connection.execute("ALTER TABLE transcript_entries DROP COLUMN retry_of_run_id")
        connection.execute("PRAGMA user_version = 10")
    connection.close()

    with SQLiteTranscript(path) as migrated:
        entries = migrated.snapshot("session-1")
        assert [
            (entry.entry_id, entry.turn_id, entry.attempt_no, entry.retry_of_run_id)
            for entry in entries
        ] == [("run-1:user", None, 1, None)]
        assert migrated.latest_attempt("session-1", "run-1").attempt_no == 1  # type: ignore[union-attr]
        migrated.append_committed(
            "session-1",
            TranscriptEntry(
                entry_id="run-2:user",
                run_id="run-2",
                role=MessageRole.USER,
                content=_TURN_TEXT,
                turn_id="run-1",
                retry_of_run_id="run-1",
            ),
            committed_at="2026-11-24T00:00:01Z",
            expected_previous_run_id="run-1",
        )
        assert migrated.latest_attempt("session-1", "run-1").attempt_no == 2  # type: ignore[union-attr]


def test_v10_migration_keeps_legacy_entries_as_independent_turns(
    tmp_path: Path,
) -> None:
    path = tmp_path / "transcript.db"
    with SQLiteTranscript(path) as transcript:
        transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
        transcript.append_committed(
            "session-1",
            TranscriptEntry(
                entry_id="run-1:user",
                run_id="run-1",
                role=MessageRole.USER,
                content=_TURN_TEXT,
            ),
            committed_at="2026-11-24T00:00:00Z",
        )
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("DROP INDEX IF EXISTS transcript_entries_turn_attempt")
        connection.execute("ALTER TABLE transcript_entries DROP COLUMN turn_id")
        connection.execute("ALTER TABLE transcript_entries DROP COLUMN attempt_no")
        connection.execute("ALTER TABLE transcript_entries DROP COLUMN retry_of_run_id")
        connection.execute("UPDATE transcript_entries SET entry_id = 'imported:user'")
        connection.execute("PRAGMA user_version = 10")
    connection.close()

    with SQLiteTranscript(path) as transcript:
        entries = transcript.snapshot("session-1")
        # Legacy rows are neither guessed into a Turn nor dropped.
        assert [
            (entry.entry_id, entry.turn_id, entry.attempt_no, entry.retry_of_run_id)
            for entry in entries
        ] == [("imported:user", None, 1, None)]
        # An id that does not follow ``<run_id>:<kind>`` cannot become a retry target.
        assert transcript.attempt_for_run("session-1", "run-1") is None


def test_session_busy_still_blocks_a_second_active_attempt(tmp_path: Path) -> None:
    inner = _scripted(FinishReason.ERROR, FinishReason.STOP)
    # Hold the retried Run's model call so the slot is provably still occupied when
    # the third submission arrives.
    gate = _GatedModel(inner, gate_call=2)
    setup = _Service(gate, tmp_path)

    async def scenario() -> None:
        await setup.service.run(_identity(), setup.request(key="key-1"))
        accepted = await setup.service.accept_run(
            _identity(), setup.request(key="key-2", retry_of="run-1")
        )
        await gate.started.wait()
        with pytest.raises(SessionBusy):
            await setup.service.accept_run(
                _identity(), setup.request(key="key-3", retry_of="run-1")
            )
        assert accepted.run_id == "run-2"
        gate.release.set()
        while True:
            view = await setup.service.get_run_view(_identity(), setup.session_id, "run-2")
            if view.state is not None and view.state.status in TERMINAL_RUN_STATUSES:
                assert view.state.status is RunStatus.SUCCEEDED
                break
            await asyncio.sleep(0.01)

    asyncio.run(scenario())
