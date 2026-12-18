"""P6：Runtime 安全暂停、恢复与暂停命令的端到端安全测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA
from harness_adapters.fakes.tools import FakeReadOnlySearchTool
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.pause import (
    PauseHookRequest,
    PauseSuggestion,
    PauseSuggestionDecision,
)
from harness_core.contracts.session import CommandActor, PauseRunCommand
from harness_core.runtime.commands import (
    CommandReplayConflict,
    CommandRunNotFound,
    CommandVersionConflict,
    RuntimeCommandService,
)
from harness_host.composition import HostConfig, build_host


class _GatedSearchTool(FakeReadOnlySearchTool):
    """Blocks inside the tool call until the test releases it."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def invoke(self, invocation, context):  # type: ignore[no-untyped-def]
        self.entered.set()
        await self.release.wait()
        return await super().invoke(invocation, context)


class _PauseOnceHook:
    """Suggests a pause on the first evaluation, then abstains."""

    hook_id = "hook-1"
    hook_version = "1.0"

    def __init__(self) -> None:
        self.requests: list[PauseHookRequest] = []

    async def suggest(self, request: PauseHookRequest) -> PauseSuggestion:
        self.requests.append(request)
        if len(self.requests) == 1:
            return PauseSuggestion(
                decision=PauseSuggestionDecision.PAUSE,
                reason_code="operator_requested",
            )
        return PauseSuggestion(decision=PauseSuggestionDecision.ABSTAIN)


def test_pause_command_waits_for_the_safe_point_and_resume_finishes() -> None:
    harness = make_runtime(model=FakeModelA(), tool=_GatedSearchTool())
    tool = harness.tool
    assert isinstance(tool, _GatedSearchTool)
    context = make_context(run_id="run-pause-1")
    request = make_run_request(session_id=context.session_id, client_request_id="pause-1")

    async def scenario() -> None:
        task = asyncio.create_task(harness.runtime.run(request, context))
        await asyncio.wait_for(tool.entered.wait(), timeout=2)
        before = await harness.journal.load_run("run-pause-1")
        assert before is not None

        state = await harness.runtime.request_pause(
            "run-pause-1",
            reason_code="user_requested",
            command_id="pause-1",
        )

        # The tool is still in flight: the command must not cut it off.
        assert state is not None and state.status is RunStatus.RUNNING
        assert state.state_version == before.state_version

        tool.release.set()
        outcome = await asyncio.wait_for(task, timeout=2)
        assert outcome.state.status is RunStatus.WAITING_PAUSE
        assert outcome.state.pending_pause_ref == "command:pause-1"

        events = await harness.journal.list_events("run-pause-1")
        paused = [event for event in events if event.event_type == EventType.RUN_PAUSED.value]
        assert len(paused) == 1
        assert paused[0].payload["reason_code"] == "user_requested"

        resumed = await asyncio.wait_for(harness.runtime.resume(request, context), timeout=5)
        assert resumed.state.status is RunStatus.SUCCEEDED
        assert resumed.state.pending_pause_ref is None
        # The tool ran once; resume never replays a completed side effect.
        assert len(tool.invocations) == 1

    asyncio.run(scenario())


class _Admission:
    """Minimal admission stub: ownership is supplied by the test, writes are no-ops."""

    def __init__(self, owner: CommandActor) -> None:
        self._owner = owner

    async def owner_for_run(self, run_id: str) -> CommandActor | None:
        return self._owner if run_id == "run-pause-2" else None


def test_pause_command_is_idempotent_and_guarded() -> None:
    harness = make_runtime(model=FakeModelA(), tool=_GatedSearchTool())
    tool = harness.tool
    assert isinstance(tool, _GatedSearchTool)
    context = make_context(run_id="run-pause-2")
    request = make_run_request(session_id=context.session_id, client_request_id="pause-2")

    async def scenario() -> None:
        task = asyncio.create_task(harness.runtime.run(request, context))
        await asyncio.wait_for(tool.entered.wait(), timeout=2)
        current = await harness.journal.load_run("run-pause-2")
        assert current is not None
        owner = CommandActor(
            principal_id="user-1",
            tenant_id="tenant-1",
            session_id=context.session_id,
        )
        service = RuntimeCommandService(
            runtime=harness.runtime,
            journal=harness.journal,
            admission=_Admission(owner),  # type: ignore[arg-type]
        )
        command = PauseRunCommand(
            command_id="cmd-1",
            expected_state_version=current.state_version,
            actor=owner,
            run_id="run-pause-2",
        )

        receipt = await service.pause(command)
        assert receipt.status is RunStatus.RUNNING
        replay = await service.pause(command)
        assert replay == receipt

        conflicting = PauseRunCommand(
            command_id="cmd-1",
            expected_state_version=current.state_version + 1,
            actor=owner,
            run_id="run-pause-2",
        )
        with pytest.raises(CommandReplayConflict):
            await service.pause(conflicting)

        stale = PauseRunCommand(
            command_id="cmd-2",
            expected_state_version=current.state_version + 5,
            actor=owner,
            run_id="run-pause-2",
        )
        with pytest.raises(CommandVersionConflict):
            await service.pause(stale)

        stranger = PauseRunCommand(
            command_id="cmd-3",
            expected_state_version=current.state_version,
            actor=CommandActor(
                principal_id="user-2",
                tenant_id="tenant-1",
                session_id=context.session_id,
            ),
            run_id="run-pause-2",
        )
        with pytest.raises(CommandRunNotFound):
            await service.pause(stranger)

        tool.release.set()
        outcome = await asyncio.wait_for(task, timeout=2)
        assert outcome.state.status is RunStatus.WAITING_PAUSE
        assert outcome.state.pending_pause_ref == "command:cmd-1"
        events = await harness.journal.list_events("run-pause-2")
        paused = [event for event in events if event.event_type == EventType.RUN_PAUSED.value]
        assert len(paused) == 1

        resumed = await asyncio.wait_for(
            harness.runtime.resume(
                make_run_request(session_id=context.session_id, client_request_id="pause-2-resume"),
                context,
            ),
            timeout=5,
        )
        assert resumed.state.status is RunStatus.SUCCEEDED

    asyncio.run(scenario())


def test_pause_hook_pauses_a_run_and_resume_completes_it() -> None:
    hook = _PauseOnceHook()
    harness = make_runtime(model=FakeModelA(), pause_hooks=(hook,))
    context = make_context(run_id="run-pause-hook")
    request = make_run_request(session_id=context.session_id, client_request_id="pause-hook")

    async def scenario() -> None:
        outcome = await asyncio.wait_for(harness.runtime.run(request, context), timeout=5)
        assert outcome.state.status is RunStatus.WAITING_PAUSE
        assert outcome.state.pending_pause_ref == "hook:hook-1"
        assert len(hook.requests) == 1
        events = await harness.journal.list_events("run-pause-hook")
        paused = [event for event in events if event.event_type == EventType.RUN_PAUSED.value]
        assert len(paused) == 1
        assert paused[0].payload["reason_code"] == "operator_requested"
        assert paused[0].payload["extension_id"] == "hook-1"

        resumed = await asyncio.wait_for(harness.runtime.resume(request, context), timeout=5)
        assert resumed.state.status is RunStatus.SUCCEEDED

    asyncio.run(scenario())


def test_control_api_exposes_the_pause_command_and_resume(tmp_path: Path) -> None:
    hook = _PauseOnceHook()
    host = build_host(
        HostConfig(data_dir=tmp_path, control_token="p" * 40),
        model=FakeModelA(),
        pause_hooks=(hook,),
    )

    async def scenario() -> None:
        session = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = session.body["session_id"]
        paused = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {
                "session_id": session_id,
                "client_request_id": "pause-canary-1",
                "input": "find a science fiction anime",
            },
        )
        assert paused.status_code == 200
        assert paused.body["status"] == RunStatus.WAITING_PAUSE.value
        run_id = paused.body["run_id"]

        receipt = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{run_id}/pause",
            {
                "session_id": session_id,
                "command_id": "pause-canary-1",
                "expected_state_version": paused.body["state_version"],
            },
        )
        assert receipt.status_code == 200
        assert receipt.body["status"] == RunStatus.WAITING_PAUSE.value

        resumed = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{run_id}/resume",
            {
                "session_id": session_id,
                "client_request_id": "pause-canary-1",
                "input": "find a science fiction anime",
            },
        )
        assert resumed.status_code == 200
        assert resumed.body["status"] == RunStatus.SUCCEEDED.value

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_paused_run_survives_restart_and_resumes(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite3"
    hook = _PauseOnceHook()
    journal = SQLiteRunJournal(path)
    harness = make_runtime(model=FakeModelA(), pause_hooks=(hook,), journal=journal)
    context = make_context(run_id="run-pause-restart")
    request = make_run_request(session_id=context.session_id, client_request_id="pause-restart")

    async def first_run() -> None:
        outcome = await harness.runtime.run(request, context)
        assert outcome.state.status is RunStatus.WAITING_PAUSE
        assert outcome.state.pending_pause_ref == "hook:hook-1"

    try:
        asyncio.run(first_run())
    finally:
        journal.close()

    reopened = SQLiteRunJournal(path)
    resumed_harness = make_runtime(model=FakeModelA(), journal=reopened)

    async def resumed_run() -> None:
        outcome = await resumed_harness.runtime.resume(request, context)
        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.state.pending_pause_ref is None

    try:
        asyncio.run(resumed_run())
    finally:
        reopened.close()
