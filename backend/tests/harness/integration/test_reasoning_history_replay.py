"""Reasoning-continuation replay across Session history, projection, and commands.

The application layer keys provider continuations by ``continuation_ref`` (the
Transcript ``entry_id``) so a later Run can replay a prior assistant turn. These
tests keep the journal and runtime boundaries fake where a full durable stack is
not needed, and assert that no continuation payload leaks into the transcript.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.history_reader import (
    HistoryReferenceUnavailable,
    SessionHistoryReader,
)
from harness_application.sessions.service import SessionService
from harness_application.sessions.transcript import (
    InMemoryTranscript,
    TranscriptEntry,
    TranscriptSummary,
)
from harness_core.contracts.context import MessageRole, SourceKind
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.journal import ProviderContinuationRecord
from harness_core.contracts.reasoning import ProviderContinuation
from harness_core.contracts.session import CommandActor

_SESSION_ID = "session-1"
_OWNER = "user-1"
_TENANT = "tenant-1"


def _actor() -> CommandActor:
    return CommandActor(principal_id=_OWNER, tenant_id=_TENANT, session_id=_SESSION_ID)


def _continuation(run_id: str, *, model_call_id: str | None = None) -> ProviderContinuation:
    call_id = model_call_id or f"model-call-{run_id}"
    return ProviderContinuation(
        ref=call_id,
        provider_id="deepseek",
        protocol="deepseek-reasoning-v1",
        payload={"content": f"answer for {run_id}", "reasoning_content": "prior thought"},
        tool_call_ids=(),
    )


def _record(run_id: str, *, model_call_id: str | None = None) -> ProviderContinuationRecord:
    return ProviderContinuationRecord(
        run_id=run_id,
        model_call_id=model_call_id or f"model-call-{run_id}",
        continuation=_continuation(run_id, model_call_id=model_call_id),
    )


def _entry(entry_id: str, run_id: str, role: MessageRole, content: str) -> TranscriptEntry:
    return TranscriptEntry(entry_id=entry_id, run_id=run_id, role=role, content=content)


def _transcript(entries: tuple[TranscriptEntry, ...] = ()) -> InMemoryTranscript:
    transcript = InMemoryTranscript()
    transcript.create_session(_SESSION_ID, owner_ref=_OWNER, tenant_id=_TENANT)
    for entry in entries:
        transcript.append(_SESSION_ID, entry)
    return transcript


class _TerminalState:
    def __init__(self, status: RunStatus = RunStatus.SUCCEEDED) -> None:
        self.status = status


class _StubJournal:
    """Minimal journal surface used by SessionHistoryReader."""

    def __init__(
        self,
        *,
        terminal_runs: tuple[str, ...] = (),
        records: dict[str, ProviderContinuationRecord] | None = None,
    ) -> None:
        self._terminal_runs = set(terminal_runs)
        self._records = {} if records is None else dict(records)
        self.continuation_calls: list[str] = []

    async def load_run(self, run_id: str) -> _TerminalState | None:
        if run_id not in self._terminal_runs:
            return None
        return _TerminalState()

    async def load_latest_provider_continuation(
        self, run_id: str
    ) -> ProviderContinuationRecord | None:
        self.continuation_calls.append(run_id)
        return self._records.get(run_id)


class _StubAdmission:
    def __init__(self, run_ids: tuple[str, ...]) -> None:
        self._run_ids = run_ids

    async def list_run_ids(self, actor: CommandActor) -> tuple[str, ...]:
        return self._run_ids


def _reader(
    transcript: InMemoryTranscript,
    journal: _StubJournal,
    *,
    run_ids: tuple[str, ...] = ("run-1",),
) -> SessionHistoryReader:
    return SessionHistoryReader(transcript, journal, _StubAdmission(run_ids))


def test_snapshot_resolves_assistant_continuation_once_per_run() -> None:
    transcript = _transcript(
        (
            _entry("run-1:user", "run-1", MessageRole.USER, "first question"),
            _entry("run-1:assistant", "run-1", MessageRole.ASSISTANT, "first answer"),
            _entry(
                "run-1:assistant-repaired",
                "run-1",
                MessageRole.ASSISTANT,
                "first answer again",
            ),
        )
    )
    journal = _StubJournal(terminal_runs=("run-1",), records={"run-1": _record("run-1")})

    async def scenario() -> None:
        snapshot = await _reader(transcript, journal).snapshot(_actor(), exclude_run_id="run-2")
        assert snapshot.version == 3
        assert snapshot.refs == ("run-1:user", "run-1:assistant", "run-1:assistant-repaired")
        assert journal.continuation_calls == ["run-1"]
        persisted = _record("run-1").continuation
        assistant = snapshot.continuations["run-1:assistant"]
        repaired = snapshot.continuations["run-1:assistant-repaired"]
        # The catalog is keyed by the history message ref; the binding is rebound to
        # that key because the Runtime requires ``continuation.ref == key``.
        assert set(snapshot.continuations) == {
            "run-1:assistant",
            "run-1:assistant-repaired",
        }
        assert assistant.ref == "run-1:assistant"
        assert repaired.ref == "run-1:assistant-repaired"
        for resolved in (assistant, repaired):
            assert resolved.provider_id == persisted.provider_id
            assert resolved.protocol == persisted.protocol
            assert resolved.payload == persisted.payload
            assert resolved.tool_call_ids == persisted.tool_call_ids
            assert resolved.payload_digest != persisted.payload_digest
        assert snapshot.messages[0].continuation_ref is None
        assert snapshot.messages[1].continuation_ref == "run-1:assistant"
        assert snapshot.messages[2].continuation_ref == "run-1:assistant-repaired"

    asyncio.run(scenario())


def test_missing_payload_keeps_reference_but_not_catalog() -> None:
    entries = (
        _entry("run-1:user", "run-1", MessageRole.USER, "first question"),
        _entry("run-1:assistant", "run-1", MessageRole.ASSISTANT, "first answer"),
    )
    transcript = _transcript(entries)

    async def scenario() -> None:
        journal = _StubJournal(terminal_runs=("run-1",), records={})
        snapshot = await _reader(transcript, journal).snapshot(_actor(), exclude_run_id="run-2")
        assert snapshot.continuations == {}
        assert snapshot.refs == ("run-1:user", "run-1:assistant")
        assert snapshot.messages[1].continuation_ref == "run-1:assistant"
        # read() shares the same helper and returns the same messages.
        assert await _reader(transcript, journal).read(_actor(), exclude_run_id="run-2") == (
            snapshot.messages
        )

        # A payload must not change the frozen reference set itself.
        journal_with_payload = _StubJournal(
            terminal_runs=("run-1",), records={"run-1": _record("run-1")}
        )
        with_payload = await _reader(transcript, journal_with_payload).snapshot(
            _actor(), exclude_run_id="run-2"
        )
        assert with_payload.refs == snapshot.refs

    asyncio.run(scenario())


def test_frozen_reference_replay_keeps_continuations_and_rejects_tampering() -> None:
    entries = (
        _entry("run-1:user", "run-1", MessageRole.USER, "first question"),
        _entry("run-1:assistant", "run-1", MessageRole.ASSISTANT, "first answer"),
    )
    journal = _StubJournal(terminal_runs=("run-1",), records={"run-1": _record("run-1")})
    reader = _reader(_transcript(entries), journal)

    async def scenario() -> None:
        snapshot = await reader.snapshot(_actor(), exclude_run_id="run-2")
        frozen = await reader.snapshot_refs(_actor(), snapshot.refs)
        assert frozen.messages == snapshot.messages
        assert frozen.refs == snapshot.refs
        assert frozen.continuations == snapshot.continuations
        await reader.verify_refs(_actor(), snapshot.refs, snapshot.messages)

        tampered = (
            replace(snapshot.messages[0], content="tampered question"),
            snapshot.messages[1],
        )
        with pytest.raises(HistoryReferenceUnavailable, match="a frozen history entry changed"):
            await reader.verify_refs(_actor(), snapshot.refs, tampered)

    asyncio.run(scenario())


def _projection_fixture() -> tuple[tuple[TranscriptEntry, ...], InMemoryTranscript]:
    entries: list[TranscriptEntry] = []
    for index in range(12):
        run_id = f"run-{index // 2}"
        role = MessageRole.USER if index % 2 == 0 else MessageRole.ASSISTANT
        content = f"turn {index // 2} {'question' if role is MessageRole.USER else 'answer'}"
        entries.append(
            TranscriptEntry(
                entry_id=f"{run_id}:{role.value}",
                run_id=run_id,
                role=role,
                content=content,
            )
        )
    return tuple(entries), _transcript(tuple(entries))


def _saved_summary(
    transcript: InMemoryTranscript, entries: tuple[TranscriptEntry, ...]
) -> TranscriptSummary:
    covered = entries[:2]
    summary = TranscriptSummary(
        session_id=_SESSION_ID,
        text="the first turns were summarized",
        version=1,
        source_version=SessionContextProjection._entries_version(covered),
        covered_entry_refs=tuple(entry.entry_id for entry in covered),
        model_call_id="summary-model-call",
    )
    transcript.save_summary(summary)
    return summary


def test_projection_preserves_references_and_filters_the_catalog() -> None:
    entries, transcript = _projection_fixture()
    _saved_summary(transcript, entries)
    projector = SessionContextProjection(transcript)
    backlog_continuation = _continuation("run-1")
    summarized_continuation = _continuation("run-0")
    recent_continuation = _continuation("run-5")
    catalog = {
        "run-0:assistant": summarized_continuation,
        "run-1:assistant": backlog_continuation,
        "run-5:assistant": recent_continuation,
    }

    bare = projector.project(_SESSION_ID, entries)
    projection = projector.project(_SESSION_ID, entries, catalog)

    # References are deterministic and present even without a payload.
    assert bare.continuations == {}
    # ADR-0032：摘要覆盖的前两条 entry 不再投影；其余 10 条原文全部投影，
    # 因此 backlog continuation（run-1）与最近 continuation（run-5）都保留，
    # 只有已被摘要覆盖的 run-0 continuation 被丢弃。
    assert projection.continuations == {
        "run-1:assistant": backlog_continuation,
        "run-5:assistant": recent_continuation,
    }
    # ADR-0032：应用层不再按条数阈值产生摘要请求。
    assert projection.summary_request is None
    assert bare.summary_request is None

    projected = list(projection.messages)
    assistant_messages = [message for message in projected if message.role is MessageRole.ASSISTANT]
    assert [message.continuation_ref for message in assistant_messages] == [
        f"run-{index}:assistant" for index in (1, 2, 3, 4, 5)
    ]
    user_messages = [message for message in projected if message.role is MessageRole.USER]
    assert all(message.continuation_ref is None for message in user_messages)
    assert [message.source.kind for message in projected[:2]] == [
        SourceKind.SESSION_SUMMARY,
        SourceKind.SESSION_INDEX,
    ]
    assert all(message.continuation_ref is None for message in projected[:2])
    # The summary covers the first two entries; everything else is projected raw.
    assert len(projected) == 2 + len(entries) - 2
    # A continuation for an entry that is summarized out of this projection is dropped.
    assert "run-0:assistant" not in projection.continuations


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=_OWNER,
        principal_kind="user",
        tenant_id=_TENANT,
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


class _StubServiceAdmission:
    """Minimal RunAdmissionPort surface used by SessionService history paths."""

    def __init__(self, run_ids: tuple[str, ...] = ("run-1",)) -> None:
        self._run_ids = run_ids
        self.completed: list[tuple[str, bool, bool]] = []

    async def list_run_ids(self, actor: CommandActor) -> tuple[str, ...]:
        return self._run_ids

    async def complete(
        self,
        actor: CommandActor,
        *,
        run_id: str,
        terminal: bool,
        run_missing: bool,
    ) -> None:
        self.completed.append((run_id, terminal, run_missing))


class _FakeCommands:
    """RuntimeCommandService stand-in that records the forwarded kwargs."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def create(self, command: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return SimpleNamespace(
            final_answer=None,
            context_summary=None,
            snapshots=(),
            state=SimpleNamespace(run_id="run-1"),
        )


class _FakeRuntime:
    """AgentRuntime stand-in for the resume path."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def resume(self, request: Any, context: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return SimpleNamespace(
            final_answer=None,
            context_summary=None,
            snapshots=(),
            state=SimpleNamespace(run_id="run-1"),
        )


def _service(
    transcript: InMemoryTranscript,
    journal: _StubJournal,
    admission: _StubServiceAdmission,
    *,
    runtime: _FakeRuntime,
) -> SessionService:
    return SessionService(
        runtime=runtime,  # type: ignore[arg-type]
        journal=journal,  # type: ignore[arg-type]
        transcript=transcript,
        admission=admission,  # type: ignore[arg-type]
        id_factory=lambda prefix: f"{prefix}-fixed",
        clock=lambda: "2026-01-01T00:00:00Z",
    )


def _history_entries() -> tuple[TranscriptEntry, ...]:
    return (
        _entry("run-1:user", "run-1", MessageRole.USER, "first question"),
        _entry("run-1:assistant", "run-1", MessageRole.ASSISTANT, "first answer"),
    )


def _service_command(identity: AuthenticatedIdentity) -> Any:
    context = identity.execution_context(
        run_id="run-2",
        trace_id="trace-2",
        session_id=_SESSION_ID,
    )
    return SimpleNamespace(
        execution_context=context,
        request=SimpleNamespace(session_id=_SESSION_ID),
        actor=identity.actor(session_id=_SESSION_ID),
    )


def test_service_supplies_catalog_on_run_path() -> None:
    transcript = _transcript(_history_entries())
    journal = _StubJournal(terminal_runs=("run-1",), records={"run-1": _record("run-1")})
    admission = _StubServiceAdmission()
    commands = _FakeCommands()
    service = _service(transcript, journal, admission, runtime=_FakeRuntime())
    service._commands = commands  # type: ignore[assignment]
    identity = _identity()

    async def scenario() -> None:
        snapshot = await service._history_reader.snapshot(_actor(), exclude_run_id="run-2")
        command = _service_command(identity)
        await service._execute(
            command,
            history=snapshot.messages,
            continuations=snapshot.continuations,
            session_history_access=object(),  # type: ignore[arg-type]
        )
        assert len(commands.calls) == 1
        call = commands.calls[0]
        assert call["continuations"] == snapshot.continuations
        assert call["history"][1].continuation_ref == "run-1:assistant"
        assert admission.completed == [("run-2", False, True)]
        # Continuations are resolved at read time and never persisted to the transcript.
        assert transcript.snapshot(_SESSION_ID) == tuple(
            replace(entry, position=index + 1) for index, entry in enumerate(_history_entries())
        )

    asyncio.run(scenario())


def test_service_supplies_catalog_on_resume_path() -> None:
    transcript = _transcript(_history_entries())
    journal = _StubJournal(terminal_runs=("run-1",), records={"run-1": _record("run-1")})
    admission = _StubServiceAdmission()
    runtime = _FakeRuntime()
    service = _service(transcript, journal, admission, runtime=runtime)
    identity = _identity()

    async def scenario() -> None:
        snapshot = await service._history_reader.snapshot(_actor(), exclude_run_id="run-2")
        command = _service_command(identity)
        await service._resume(
            command,
            history=snapshot.messages,
            continuations=snapshot.continuations,
            policy=None,
            session_history_access=object(),  # type: ignore[arg-type]
        )
        assert len(runtime.calls) == 1
        assert runtime.calls[0]["continuations"] == snapshot.continuations
        assert runtime.calls[0]["history"][1].continuation_ref == "run-1:assistant"

    asyncio.run(scenario())


def test_admission_frozen_history_keeps_catalog() -> None:
    transcript = _transcript(_history_entries())
    journal = _StubJournal(terminal_runs=("run-1",), records={"run-1": _record("run-1")})
    admission = _StubServiceAdmission()
    service = _service(transcript, journal, admission, runtime=_FakeRuntime())
    identity = _identity()

    async def scenario() -> None:
        frozen = SimpleNamespace(
            history_version=2,
            history_refs=("run-1:user", "run-1:assistant"),
            run_id="run-1",
        )
        snapshot = await service._read_admission_history(
            identity,
            _SESSION_ID,
            frozen,  # type: ignore[arg-type]
        )
        assert snapshot.version == 2
        assert snapshot.refs == ("run-1:user", "run-1:assistant")
        assert set(snapshot.continuations) == {"run-1:assistant"}
        assert snapshot.continuations["run-1:assistant"].ref == "run-1:assistant"

        empty = SimpleNamespace(history_version=0, history_refs=(), run_id="run-1")
        empty_snapshot = await service._read_admission_history(
            identity,
            _SESSION_ID,
            empty,  # type: ignore[arg-type]
        )
        assert empty_snapshot.version == 0
        assert empty_snapshot.refs == ()
        assert empty_snapshot.continuations == {}

    asyncio.run(scenario())
