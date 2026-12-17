from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.harness.batch02_support import make_runtime
from tests.harness.integration.test_core_v2_early_dispatch import (
    _APPROVAL_REQUIRED_CAPABILITY,
    _GatedReadTool,
    _identity,
    _service,
    _WriteTool,
)

from harness_adapters.fakes.models import (
    FakeModelA,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole
from harness_core.contracts.execution import RunRequest, RunStatus, UserInput
from harness_core.contracts.models import (
    DecisionKind,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.runtime.commands import CommandReplayConflict


def test_session_owner_created_at_is_durable_and_queryable_by_owner(tmp_path) -> None:
    database = tmp_path / "transcript.sqlite3"
    with SQLiteTranscript(database) as transcript:
        transcript.create_session(
            "session-owned",
            owner_ref="subject-1",
            tenant_id="tenant-1",
            created_at="2026-11-18T09:00:00Z",
        )
        transcript.create_session(
            "session-other",
            owner_ref="subject-2",
            tenant_id="tenant-1",
            created_at="2026-11-18T09:01:00Z",
        )

    with SQLiteTranscript(database) as transcript:
        sessions = transcript.list_sessions(owner_ref="subject-1", tenant_id="tenant-1")

    assert [(item.session_id, item.created_at) for item in sessions] == [
        ("session-owned", "2026-11-18T09:00:00Z")
    ]


def test_legacy_session_without_creation_time_remains_listable(tmp_path) -> None:
    with SQLiteTranscript(tmp_path / "legacy.sqlite3") as transcript:
        transcript.create_session("legacy-session", owner_ref="subject-1", tenant_id="tenant-1")
        sessions = transcript.list_sessions(owner_ref="subject-1", tenant_id="tenant-1")

    assert [(item.session_id, item.created_at) for item in sessions] == [("legacy-session", None)]


def test_accept_run_is_idempotent_and_does_not_wait_for_completion() -> None:
    async def scenario() -> None:
        tool = _GatedReadTool()
        service = _service(FakeModelA(), tool)
        identity = _identity()
        session = service.create_session(identity)
        request = RunRequest(
            session_id=session.session_id,
            input=UserInput(text="async request"),
            client_request_id="browser-send-1",
            agent_profile_ref="harness-browser-v1",
        )

        first = await service.accept_run(identity, request)
        await asyncio.wait_for(tool.started.wait(), timeout=1)
        assert not tool.finished.is_set()
        second = await service.accept_run(identity, request)

        assert first.run_id == second.run_id
        assert first.state is not None
        assert second.state is not None
        assert first.state.status.value in {"queued", "running", "succeeded"}
        assert len(await service.get_transcript(identity, session.session_id)) == 1
        tool.release.set()
        outcome = await service.run(identity, request)
        assert outcome.state.status.value == "succeeded"
        resumed = await service.resume_agent_run(
            identity,
            first.run_id,
            command_id="resume-command-1",
            agent_profile_ref="harness-browser-v1",
            expected_state_version=outcome.state.state_version,
        )
        assert resumed.state.run_id == first.run_id
        replay = await service.resume_agent_run(
            identity,
            first.run_id,
            command_id="resume-command-1",
            agent_profile_ref="harness-browser-v1",
            expected_state_version=outcome.state.state_version,
        )
        assert replay.state.run_id == first.run_id
        with pytest.raises(CommandReplayConflict):
            await service.resume_agent_run(
                identity,
                first.run_id,
                command_id="resume-command-1",
                agent_profile_ref="harness-browser-v1",
                expected_state_version=outcome.state.state_version + 1,
            )

    asyncio.run(scenario())


def _waiting_approval_model() -> ScriptedModel:
    proposal = ToolProposal(
        proposal_id="save-1",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="save",
        arguments={"resource_id": "item-1"},
    )
    return ScriptedModel(
        provider_id="approval-replay-fake",
        model_id="approval-replay-script",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


def test_waiting_approval_resume_replay_returns_recorded_waiting_state() -> None:
    async def scenario() -> None:
        harness = make_runtime(
            model=_waiting_approval_model(),
            definitions=(_APPROVAL_REQUIRED_CAPABILITY,),
            tool=_WriteTool(),
        )
        ids = iter(range(1, 1000))
        service = SessionService(
            runtime=harness.runtime,
            journal=harness.journal,
            id_factory=lambda prefix: f"{prefix}-{next(ids)}",
        )
        identity = replace(
            _identity(),
            scopes=frozenset({"anime:read", "anime:write"}),
        )
        session = service.create_session(identity)
        request = RunRequest(
            session_id=session.session_id,
            input=UserInput(text="save the item"),
            client_request_id="approval-resume-replay",
            agent_profile_ref="harness-browser-v1",
        )

        waiting = await service.run(identity, request)
        assert waiting.state.status is RunStatus.WAITING_APPROVAL

        first = await service.resume_agent_run(
            identity,
            waiting.state.run_id,
            command_id="resume-waiting-command",
            agent_profile_ref="harness-browser-v1",
            expected_state_version=waiting.state.state_version,
        )
        replay = await service.resume_agent_run(
            identity,
            waiting.state.run_id,
            command_id="resume-waiting-command",
            agent_profile_ref="harness-browser-v1",
            expected_state_version=waiting.state.state_version,
        )

        assert first.state.status is RunStatus.WAITING_APPROVAL
        assert replay.state.status is RunStatus.WAITING_APPROVAL
        assert replay.state.run_id == waiting.state.run_id
        assert replay.state.state_version == waiting.state.state_version
        assert replay.state.pending_approval_ref == waiting.state.pending_approval_ref
        assert replay.result is None
        assert replay.final_answer is None

    asyncio.run(scenario())


def test_session_list_is_scoped_to_authenticated_owner() -> None:
    async def scenario() -> None:
        service = _service(FakeModelA(), _GatedReadTool())
        owner = _identity()
        other = replace(
            owner,
            principal_id="user-2",
            authorization_subject_ref="user-2",
        )
        service.create_session(owner)
        service.create_session(other)

        sessions = await service.list_sessions(owner)

        assert len(sessions) == 1
        assert sessions[0].owner_ref == owner.owner_ref

    asyncio.run(scenario())


def test_session_title_source_and_saved_title_are_owner_scoped() -> None:
    async def scenario() -> None:
        service = _service(FakeModelA(), _GatedReadTool())
        owner = _identity()
        other = replace(
            owner,
            principal_id="user-2",
            authorization_subject_ref="user-2",
        )
        session = service.create_session(owner)

        empty = await service.title_generation_source(owner, session.session_id)
        assert empty.existing_title is None
        assert empty.user_text is None
        assert empty.assistant_text is None

        service._transcript.append(
            session.session_id,
            TranscriptEntry(
                entry_id="title-entry-user",
                run_id="title-run",
                role=MessageRole.USER,
                content="first user turn",
            ),
        )
        service._transcript.append(
            session.session_id,
            TranscriptEntry(
                entry_id="title-entry-assistant",
                run_id="title-run",
                role=MessageRole.ASSISTANT,
                content="first assistant turn",
            ),
        )

        source = await service.title_generation_source(owner, session.session_id)
        assert source.user_text == "first user turn"
        assert source.assistant_text == "first assistant turn"

        saved = await service.save_session_title(owner, session.session_id, "  简短标题  ")
        sessions = await service.list_sessions(owner)
        existing = await service.title_generation_source(owner, session.session_id)

        assert saved == "简短标题"
        assert sessions[0].title == "简短标题"
        assert existing.existing_title == "简短标题"

        with pytest.raises(SessionAccessDenied):
            await service.save_session_title(other, session.session_id, "越权标题")
        with pytest.raises(ValueError):
            await service.save_session_title(owner, session.session_id, "标题" * 41)
        with pytest.raises(ValueError):
            await service.save_session_title(owner, session.session_id, "标题\n注入")

    asyncio.run(scenario())


def test_delete_session_removes_transcript_entries_and_listing() -> None:
    async def scenario() -> None:
        service = _service(FakeModelA(), _GatedReadTool())
        identity = _identity()
        session = service.create_session(identity)
        service._transcript.append(
            session.session_id,
            TranscriptEntry(
                entry_id="delete-entry",
                run_id="delete-run",
                role=MessageRole.USER,
                content="delete me",
            ),
        )

        await service.delete_session(identity, session.session_id)

        assert await service.list_sessions(identity) == ()
        outbox = service._transcript.list_outbox_events(after_sequence=0, limit=10)
        assert [event.event_type for event in outbox] == ["source.invalidated"]
        assert outbox[0].source_id == "delete-entry"
        with pytest.raises(SessionAccessDenied):
            await service.get_transcript(identity, session.session_id)
        with pytest.raises(SessionAccessDenied):
            await service.delete_session(identity, session.session_id)

    asyncio.run(scenario())
