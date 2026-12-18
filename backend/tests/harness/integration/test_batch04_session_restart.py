"""Session request replay and transcript repair after a process-style restart."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import textwrap
from dataclasses import replace
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.integration.test_core_v2_early_dispatch import _GatedReadTool
from tests.harness.support import FIXED_NOW, make_run_state

from harness_adapters.fakes.models import FakeModelA, FakeModelB
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.context import MessageRole
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import (
    ExecutionContext,
    RunRequest,
    RunResult,
    RunStatus,
    UserInput,
)
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.models import Disposition, FinalAnswer
from harness_core.contracts.session import CommandActor, CreateRunCommand
from harness_core.runtime.commands import CommandReplayConflict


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


def test_terminal_request_replay_restores_result_and_repairs_transcript(tmp_path: Path) -> None:
    journal_path = tmp_path / "journal.db"
    transcript_path = tmp_path / "application.db"
    request = make_run_request(
        session_id="session-1",
        client_request_id="request-1",
        text="find a show",
    )
    identity = _identity()
    first_model = FakeModelB()
    first_journal = SQLiteRunJournal(journal_path)
    first_transcript = SQLiteTranscript(transcript_path)
    first_runtime = make_runtime(model=first_model, journal=first_journal)
    first_service = SessionService(
        runtime=first_runtime.runtime,
        journal=first_journal,
        transcript=first_transcript,
        id_factory=lambda prefix: {
            "session": "session-1",
            "run": "run-1",
            "trace": "trace-1",
        }[prefix],
    )

    async def first_process():
        first_service.create_session(identity)
        return await first_service.run(identity, request)

    original = asyncio.run(first_process())
    run_id = original.state.run_id
    assert len(first_model.requests) == 1
    first_transcript.close()
    first_journal.close()

    # Model a crash after the Journal commit but before the assistant append.
    connection = sqlite3.connect(transcript_path)
    connection.execute(
        "DELETE FROM transcript_entries WHERE session_id = ? AND entry_id = ?",
        (request.session_id, f"{run_id}:assistant"),
    )
    connection.commit()
    connection.close()

    replay_model = FakeModelB()
    reopened_journal = SQLiteRunJournal(journal_path)
    reopened_transcript = SQLiteTranscript(transcript_path)
    reopened_runtime = make_runtime(model=replay_model, journal=reopened_journal)
    reopened_service = SessionService(
        runtime=reopened_runtime.runtime,
        journal=reopened_journal,
        transcript=reopened_transcript,
        id_factory=lambda prefix: f"{prefix}-new",
    )
    next_request = make_run_request(
        session_id=request.session_id,
        client_request_id="request-2",
        text="continue the discussion",
    )

    async def restarted_process():
        continued = await reopened_service.run(identity, next_request)
        replayed = await reopened_service.run(identity, request)
        history = await reopened_service.get_transcript(identity, request.session_id)
        foreign = AuthenticatedIdentity(
            principal_id="user-2",
            principal_kind="user",
            tenant_id="tenant-1",
            roles=frozenset({"user"}),
            scopes=frozenset(),
            capability_allowlist=frozenset(),
            policy_version="policy-1",
        )
        with pytest.raises(SessionAccessDenied):
            await reopened_service.get_transcript(foreign, request.session_id)
        return continued, replayed, history

    try:
        continued, replayed, history = asyncio.run(restarted_process())
        assert continued.state.status.value == "succeeded"
        assert replayed.state == original.state
        assert replayed.result == original.result
        assert replayed.final_answer == original.final_answer
        assert len(replay_model.requests) == 1
        assert any(
            message.content == original.final_answer.content
            for message in replay_model.requests[0].messages
        )
        assert [entry.entry_id for entry in history] == [
            f"{run_id}:user",
            f"{run_id}:assistant",
            "run-new:user",
            "run-new:assistant",
        ]
        assert history[-1].content == original.final_answer.content
    finally:
        reopened_transcript.close()
        reopened_journal.close()


def test_resume_command_replay_receipt_survives_journal_restart(tmp_path: Path) -> None:
    journal_path = tmp_path / "resume-receipt-journal.db"
    transcript_path = tmp_path / "resume-receipt-transcript.db"
    identity = _identity()
    request = RunRequest(
        session_id="session-1",
        input=UserInput(text="durable resume receipt"),
        agent_profile_ref="harness-browser-v1",
        client_request_id="resume-receipt-request",
    )
    journal = SQLiteRunJournal(journal_path)
    transcript = SQLiteTranscript(transcript_path)
    runtime = make_runtime(model=FakeModelB(), journal=journal)
    service = SessionService(
        runtime=runtime.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=lambda prefix: {
            "session": "session-1",
            "run": "run-1",
            "trace": "trace-1",
        }[prefix],
    )

    resume_call_count = 0
    resume_release = asyncio.Event()
    original_resume = service.resume_run

    async def gated_resume(*args, **kwargs):
        nonlocal resume_call_count
        resume_call_count += 1
        asyncio.get_running_loop().call_soon(resume_release.set)
        await resume_release.wait()
        return await original_resume(*args, **kwargs)

    service.resume_run = gated_resume  # type: ignore[method-assign]

    async def create_and_resume():
        service.create_session(identity)
        outcome = await service.run(identity, request)
        run_id = outcome.state.run_id

        async def first_resume():
            return await service.resume_agent_run(
                identity,
                run_id,
                command_id="resume-command-durable",
                agent_profile_ref="harness-browser-v1",
                expected_state_version=outcome.state.state_version,
            )

        async def concurrent_replay():
            replay = await service.resume_agent_run(
                identity,
                run_id,
                command_id="resume-command-durable",
                agent_profile_ref="harness-browser-v1",
                expected_state_version=outcome.state.state_version,
            )
            return replay

        return await asyncio.gather(first_resume(), concurrent_replay())

    first_outcome, concurrent_outcome = asyncio.run(create_and_resume())
    assert resume_call_count == 1
    assert concurrent_outcome.state == first_outcome.state
    outcome = first_outcome
    run_id = outcome.state.run_id
    state_version = outcome.state.state_version
    transcript.close()
    journal.close()

    reopened_journal = SQLiteRunJournal(journal_path)
    reopened_transcript = SQLiteTranscript(transcript_path)
    replay_model = FakeModelB()
    reopened_runtime = make_runtime(model=replay_model, journal=reopened_journal)
    reopened_service = SessionService(
        runtime=reopened_runtime.runtime,
        journal=reopened_journal,
        transcript=reopened_transcript,
        delegation_verifier=type(
            "CurrentDelegation",
            (),
            {"is_current": lambda self, context: asyncio.sleep(0, result=True)},
        )(),
    )

    async def replay_with_conflict():
        replayed = await reopened_service.resume_agent_run(
            identity,
            run_id,
            command_id="resume-command-durable",
            agent_profile_ref="harness-browser-v1",
            expected_state_version=state_version,
        )
        assert replayed.state == outcome.state
        delegate = replace(
            identity,
            principal_id="agent-1",
            principal_kind="system",
            authorization_subject_ref=identity.owner_ref,
            delegation_ref="grant-1",
            roles=frozenset({"agent"}),
        )
        with pytest.raises(SessionAccessDenied):
            await reopened_service.resume_agent_run(
                delegate,
                run_id,
                command_id="resume-command-durable",
                agent_profile_ref="harness-browser-v1",
                expected_state_version=state_version,
            )
        different_subject = replace(
            delegate,
            principal_id="agent-2",
            authorization_subject_ref="user-2",
            delegation_ref="grant-2",
        )
        with pytest.raises(SessionAccessDenied):
            await reopened_service.resume_agent_run(
                different_subject,
                run_id,
                command_id="resume-command-durable",
                agent_profile_ref="harness-browser-v1",
                expected_state_version=state_version,
            )
        with pytest.raises(CommandReplayConflict):
            await reopened_service.resume_agent_run(
                identity,
                run_id,
                command_id="resume-command-durable",
                agent_profile_ref="harness-browser-v1",
                expected_state_version=state_version + 1,
            )

    try:
        asyncio.run(replay_with_conflict())
        assert replay_model.requests == ()
    finally:
        reopened_transcript.close()
        reopened_journal.close()


def test_claimed_resume_replay_after_interruption_does_not_reinvoke_fake_tool(
    tmp_path: Path,
) -> None:
    class CountingTool(_GatedReadTool):
        calls = 0

        async def invoke(self, invocation, context):
            self.calls += 1
            return await super().invoke(invocation, context)

    journal_path = tmp_path / "resume-claim-journal.db"
    transcript_path = tmp_path / "resume-claim-transcript.db"
    identity = _identity()
    request = RunRequest(
        session_id="session-1",
        input=UserInput(text="resume after claimed interruption"),
        agent_profile_ref="harness-browser-v1",
        client_request_id="resume-claim-request",
    )
    tool = CountingTool()
    journal = SQLiteRunJournal(journal_path)
    transcript = SQLiteTranscript(transcript_path)
    runtime = make_runtime(model=FakeModelA(), journal=journal, tool=tool)
    service = SessionService(
        runtime=runtime.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=lambda prefix: {
            "session": "session-1",
            "run": "run-1",
            "trace": "trace-1",
        }[prefix],
    )

    async def run_initial():
        service.create_session(identity)
        task = asyncio.create_task(service.run(identity, request))
        await tool.started.wait()
        tool.release.set()
        return await task

    outcome = asyncio.run(run_initial())
    assert tool.calls == 1
    run_id = outcome.state.run_id
    state_version = outcome.state.state_version

    async def interrupted_resume(*args, **kwargs):
        raise RuntimeError("simulated interruption after durable claim")

    service.resume_run = interrupted_resume  # type: ignore[method-assign]

    async def claim_then_interrupt():
        with pytest.raises(RuntimeError, match="simulated interruption"):
            await service.resume_agent_run(
                identity,
                run_id,
                command_id="resume-claim-command",
                agent_profile_ref="harness-browser-v1",
                expected_state_version=state_version,
            )

    asyncio.run(claim_then_interrupt())
    transcript.close()
    journal.close()

    reopened_journal = SQLiteRunJournal(journal_path)
    reopened_transcript = SQLiteTranscript(transcript_path)
    reopened_runtime = make_runtime(model=FakeModelB(), journal=reopened_journal, tool=tool)
    reopened_service = SessionService(
        runtime=reopened_runtime.runtime,
        journal=reopened_journal,
        transcript=reopened_transcript,
    )

    async def replay_claim():
        async def forbidden_resume(*args, **kwargs):
            raise AssertionError("claimed Resume replay restarted Runtime")

        reopened_service.resume_run = forbidden_resume  # type: ignore[method-assign]
        return await reopened_service.resume_agent_run(
            identity,
            run_id,
            command_id="resume-claim-command",
            agent_profile_ref="harness-browser-v1",
            expected_state_version=state_version,
        )

    try:
        replay = asyncio.run(replay_claim())
        assert replay.state == outcome.state
        assert tool.calls == 1
    finally:
        reopened_transcript.close()
        reopened_journal.close()


def test_new_process_reads_committed_run_and_request_deduplication(tmp_path: Path) -> None:
    journal_path = tmp_path / "cross-process-journal.db"
    request = make_run_request(
        session_id="session-1",
        client_request_id="request-cross-process",
        text="persisted request",
    )
    actor = CommandActor(
        principal_id="user-1",
        tenant_id="tenant-1",
        session_id="session-1",
    )
    command = CreateRunCommand(
        command_id="request-cross-process",
        expected_state_version=0,
        actor=actor,
        request=request,
        execution_context=ExecutionContext(
            principal_id="user-1",
            principal_kind="user",
            tenant_id="tenant-1",
            roles=frozenset({"user"}),
            scopes=frozenset(),
            run_id="run-cross-process",
            trace_id="trace-cross-process",
            session_id="session-1",
            capability_allowlist=frozenset(),
            policy_version="policy-1",
        ),
    )
    event = EventEnvelope(
        event_id="event-cross-process",
        run_id="run-cross-process",
        sequence=1,
        occurred_at=FIXED_NOW,
        event_type=EventType.RUN_COMPLETED.value,
        payload_type="RunCompleted",
        durability=EventDurability.DURABLE_FACT,
        payload={"status": "succeeded"},
    )
    state = make_run_state(
        run_id="run-cross-process",
        state_version=1,
        status=RunStatus.SUCCEEDED,
        last_durable_sequence=1,
    )
    run_result = RunResult(
        run_id="run-cross-process",
        status=RunStatus.SUCCEEDED,
        final_output_ref="answer:run-cross-process",
        finished_at=FIXED_NOW,
    )
    answer = FinalAnswer(disposition=Disposition.ANSWERED, content="committed answer")
    journal = SQLiteRunJournal(journal_path)

    async def persist() -> None:
        reservation = await journal.reserve(command, run_id=state.run_id)
        assert reservation.created
        await journal.commit(
            JournalCommit(
                run_id=state.run_id,
                expected_state_version=0,
                new_state=state,
                events=(event,),
                run_result=run_result,
                final_answer=answer,
            )
        )
        await journal.complete(
            command.actor,
            run_id=state.run_id,
            terminal=True,
            run_missing=False,
        )

    asyncio.run(persist())
    journal.close()

    child = textwrap.dedent(
        """
        import asyncio
        import json
        import sys
        from harness_adapters.state.sqlite import SQLiteRunJournal
        from harness_core.contracts.session import CreateRunCommand

        path = sys.argv[1]
        command = CreateRunCommand.from_dict(json.load(sys.stdin))
        journal = SQLiteRunJournal(path)

        async def read_after_restart():
            reservation = await journal.reserve(command, run_id="candidate-run")
            state = await journal.load_run("run-cross-process")
            events = await journal.list_events("run-cross-process")
            result = await journal.load_run_result("run-cross-process")
            answer = await journal.load_final_answer("run-cross-process")
            assert state is not None and result is not None and answer is not None
            print(json.dumps({
                "created": reservation.created,
                "reserved_run_id": reservation.run_id,
                "status": state.status.value,
                "last_sequence": state.last_durable_sequence,
                "event_count": len(events),
                "run_result_status": result.status.value,
                "answer": answer.content,
            }))

        try:
            asyncio.run(read_after_restart())
        finally:
            journal.close()
        """
    )
    backend_root = Path(__file__).resolve().parents[3]
    env = os.environ.copy()
    extra_pythonpath = [str(backend_root / "src"), str(backend_root)]
    if env.get("PYTHONPATH"):
        extra_pythonpath.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(extra_pythonpath)
    process = subprocess.run(
        [sys.executable, "-c", child, str(journal_path)],
        input=json.dumps(command.to_dict()),
        text=True,
        capture_output=True,
        env=env,
        timeout=20,
        check=False,
    )
    assert process.returncode == 0, process.stderr
    persisted = json.loads(process.stdout)
    assert persisted == {
        "created": False,
        "reserved_run_id": "run-cross-process",
        "status": "succeeded",
        "last_sequence": 1,
        "event_count": 1,
        "run_result_status": "succeeded",
        "answer": "committed answer",
    }


def test_same_key_retry_restarts_after_initial_journal_commit_failure(
    tmp_path: Path,
) -> None:
    from harness_core.runtime.admission import SessionBusy

    class FailFirstCommitJournal(SQLiteRunJournal):
        def __init__(self, path: Path) -> None:
            super().__init__(path)
            self.fail_next_commit = True

        async def commit(self, commit):
            if self.fail_next_commit:
                self.fail_next_commit = False
                raise sqlite3.OperationalError("injected initial commit failure")
            return await super().commit(commit)

    class BlockingModel:
        def __init__(self) -> None:
            self.delegate = FakeModelB()
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        @property
        def capabilities(self):
            return self.delegate.capabilities

        async def infer(self, request):
            self.started.set()
            await self.release.wait()
            return await self.delegate.infer(request)

        async def stream_control(self, request):
            self.started.set()
            await self.release.wait()
            async for fact in self.delegate.stream_control(request):
                yield fact

    identity = _identity()
    request = make_run_request(
        session_id="session-1",
        client_request_id="request-retry",
        text="retry after storage failure",
    )
    other_request = make_run_request(
        session_id="session-1",
        client_request_id="request-other",
        text="another request",
    )
    journal = FailFirstCommitJournal(tmp_path / "retry-journal.db")
    transcript = SQLiteTranscript(tmp_path / "retry-transcript.db")
    model = BlockingModel()
    runtime = make_runtime(model=model, journal=journal)
    ids: dict[str, int] = {}

    def id_factory(prefix: str) -> str:
        ids[prefix] = ids.get(prefix, 0) + 1
        return f"{prefix}-{ids[prefix]}"

    service = SessionService(
        runtime=runtime.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=id_factory,
    )
    service.create_session(identity)

    async def scenario() -> None:
        with pytest.raises(sqlite3.OperationalError, match="injected initial commit"):
            await service.run(identity, request)
        assert await journal.load_run("run-1") is None

        retry = asyncio.create_task(service.run(identity, request))
        try:
            await asyncio.wait_for(model.started.wait(), timeout=1)
        except TimeoutError:
            model.release.set()
            await asyncio.gather(retry, return_exceptions=True)
            raise AssertionError("same-key retry did not start a new Runtime task") from None

        with pytest.raises(SessionBusy):
            await service.run(identity, other_request)
        model.release.set()
        outcome = await retry
        assert outcome.state.status.value == "succeeded"
        assert len(model.delegate.requests) == 1

    try:
        asyncio.run(scenario())
    finally:
        transcript.close()
        journal.close()


def test_same_key_after_transcript_failure_restores_terminal_journal_outcome(
    tmp_path: Path,
) -> None:
    class FailFirstAssistantAppend(SQLiteTranscript):
        def __init__(self, path: Path) -> None:
            super().__init__(path)
            self.fail_next_assistant = True

        def append_committed(self, session_id: str, entry, *, committed_at: str, **options):
            if entry.role is MessageRole.ASSISTANT and self.fail_next_assistant:
                self.fail_next_assistant = False
                raise RuntimeError("injected transcript commit failure")
            return super().append_committed(session_id, entry, committed_at=committed_at, **options)

    identity = _identity()
    request = make_run_request(
        session_id="session-1",
        client_request_id="request-transcript-repair",
        text="repair committed answer",
    )
    journal = SQLiteRunJournal(tmp_path / "transcript-repair-journal.db")
    transcript = FailFirstAssistantAppend(tmp_path / "transcript-repair.db")
    model = FakeModelB()
    runtime = make_runtime(model=model, journal=journal)
    service = SessionService(
        runtime=runtime.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=lambda prefix: "session-1" if prefix == "session" else f"{prefix}-stable",
    )
    service.create_session(identity)

    async def scenario() -> None:
        with pytest.raises(RuntimeError, match="injected transcript commit"):
            await service.run(identity, request)
        state = await journal.load_run("run-stable")
        assert state is not None and state.status.value == "succeeded"

        replayed = await service.run(identity, request)
        assert replayed.state == state
        assert replayed.final_answer is not None
        history = await service.get_transcript(identity, request.session_id)
        assert [entry.entry_id for entry in history] == [
            "run-stable:user",
            "run-stable:assistant",
        ]
        assert len(model.requests) == 1

    try:
        asyncio.run(scenario())
    finally:
        transcript.close()
        journal.close()
