"""Recovery entry points: browser suspend, Task Run recovery, and the lease gate."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from tests.harness.support import FIXED_NOW, make_context, make_run_state

from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.profiles import ProfileRegistry
from harness_application.sessions.service import ExecutionUnavailable, SessionService
from harness_core.contracts.codec import digest_json
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import (
    ExecutionContext,
    RunRequest,
    RunResult,
    RunState,
    RunStatus,
    UserInput,
)
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryRequest,
    TaskQueryStatus,
    TaskRunStart,
)
from harness_core.ports.admission import AdmissionPhase
from harness_core.runtime.admission import InMemoryRunAdmission
from harness_core.runtime.task_query import TaskQueryAdmission
from harness_core.state.checkpoint import RunCheckpoint
from harness_host.composition import build_host
from harness_host.config import HostConfig

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "task_query_v1.json"


class SimulatedProcessStop(BaseException):
    """Simulates a Host exiting without unwinding its Run task."""


async def _wait_for_terminal(journal: SQLiteRunJournal, run_id: str, *, timeout: float) -> RunState:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        state = await journal.load_run(run_id)
        if state is not None and state.status in {
            RunStatus.SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.TIMED_OUT,
        }:
            return state
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f"run {run_id} did not reach a terminal state")
        await asyncio.sleep(0.02)


async def _wait_for_admission(journal: SQLiteRunJournal, run_id: str, *, timeout: float) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        admission = await journal.get_admission(run_id)
        if admission is not None and admission.phase is AdmissionPhase.RUN_CREATED:
            return
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f"admission {run_id} did not reach run_created: {admission}")
        await asyncio.sleep(0.02)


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


def _started_event(run_id: str) -> EventEnvelope:
    return EventEnvelope(
        event_id=f"evt-started-{run_id}",
        run_id=run_id,
        sequence=1,
        occurred_at=FIXED_NOW,
        event_type=EventType.RUN_STARTED.value,
        payload_type="RunStarted",
        durability=EventDurability.DURABLE_FACT,
        payload={"status": RunStatus.RUNNING.value},
    )


def test_suspend_commits_interrupted_for_a_running_run(tmp_path: Path) -> None:
    host = build_host(HostConfig(data_dir=tmp_path, control_token="u" * 40))

    async def scenario() -> None:
        try:
            state = make_run_state(
                run_id="run-suspended", status=RunStatus.RUNNING, last_durable_sequence=1
            )
            await host.journal.commit(
                JournalCommit(
                    run_id=state.run_id,
                    expected_state_version=0,
                    new_state=state,
                    events=(_started_event(state.run_id),),
                )
            )

            suspended = await host.runtime.suspend(
                state.run_id, reason_code="model_credential_unavailable"
            )
            assert suspended is not None
            assert suspended.status is RunStatus.INTERRUPTED
            assert suspended.state_version == state.state_version + 1
            events = await host.journal.list_events(state.run_id)
            assert events[-1].event_type == EventType.RUN_INTERRUPTED.value
            assert events[-1].payload["reason_code"] == "model_credential_unavailable"

            # Suspending again is a no-op so a supervisor restart is idempotent.
            assert (
                await host.runtime.suspend(state.run_id, reason_code="model_credential_unavailable")
                == suspended
            )
        finally:
            host.close()

    asyncio.run(scenario())


def test_suspend_leaves_terminal_runs_untouched(tmp_path: Path) -> None:
    host = build_host(HostConfig(data_dir=tmp_path, control_token="t" * 40))

    async def scenario() -> None:
        try:
            state = make_run_state(
                run_id="run-done",
                status=RunStatus.SUCCEEDED,
                last_durable_sequence=1,
            )
            event = EventEnvelope(
                event_id="evt-done",
                run_id=state.run_id,
                sequence=1,
                occurred_at=FIXED_NOW,
                event_type=EventType.RUN_COMPLETED.value,
                payload_type="RunCompleted",
                durability=EventDurability.DURABLE_FACT,
                payload={"status": RunStatus.SUCCEEDED.value},
            )
            await host.journal.commit(
                JournalCommit(
                    run_id=state.run_id,
                    expected_state_version=0,
                    new_state=state,
                    events=(event,),
                    run_result=RunResult(
                        run_id=state.run_id,
                        status=RunStatus.SUCCEEDED,
                        finished_at=FIXED_NOW,
                        final_output_ref="answer-1",
                    ),
                )
            )

            assert await host.runtime.suspend(state.run_id, reason_code="ignored") == state
        finally:
            host.close()

    asyncio.run(scenario())


class _RecordingRuntime:
    """Minimal Runtime double that records Task Run resumes."""

    def __init__(self) -> None:
        self.calls: list[tuple[TaskRunStart, ExecutionContext, Profile | None]] = []

    async def resume_task(
        self,
        start: TaskRunStart,
        context: ExecutionContext,
        *,
        profile: Profile | None = None,
        policy: object = None,
    ) -> None:
        self.calls.append((start, context, profile))


async def _reservation(
    journal: SQLiteRunJournal,
) -> tuple[TaskQueryAuthority, TaskQueryRequest, str, TaskRunStart, str]:
    """Seed one RUN_BOUND Task Run the way the dispatcher would."""

    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    authority = TaskQueryAuthority(**fixture["trusted_producer"])
    request = TaskQueryRequest.from_dict(fixture["request"])
    receipt = await TaskQueryAdmission(journal, id_factory=lambda: "query-1").submit(
        authority, request
    )
    await journal.update_status(receipt.query_id, TaskQueryStatus.READY)
    start = TaskRunStart.from_query(query_id=receipt.query_id, request=request)
    run_id = "run-task-1"
    state = make_run_state(
        run_id=run_id,
        status=RunStatus.QUEUED,
        last_durable_sequence=1,
        budget_snapshot=start.budget,
        policy_version="policy-1",
        deadline=start.deadline,
        profile_id=start.profile_id,
        profile_version=start.profile_version,
        run_kind="task",
    )
    checkpoint = RunCheckpoint.create(
        run_id=run_id,
        state_version=state.state_version,
        last_durable_sequence=state.last_durable_sequence,
        serialized_control_state={},
        budget_snapshot=start.budget,
        strategy_id="task-reservation",
        strategy_version="1.0",
        pending_invocation_ref=None,
        pending_approval_ref=None,
        capability_hashes={},
        policy_version="policy-1",
        deadline=start.deadline,
        timestamp=FIXED_NOW,
    )
    event = EventEnvelope(
        event_id="evt-reserved",
        run_id=run_id,
        sequence=1,
        occurred_at=FIXED_NOW,
        event_type=EventType.RUN_RESERVED.value,
        payload_type="TaskRunReserved",
        durability=EventDurability.DURABLE_FACT,
        payload={
            "query_id": receipt.query_id,
            "run_kind": "task",
            "status": RunStatus.QUEUED.value,
            "start_digest": digest_json(start.to_dict()),
        },
    )
    saved = await journal.reserve_run(
        query_id=receipt.query_id,
        run_id=run_id,
        start=start,
        state=state,
        checkpoint=checkpoint,
        event=event,
        max_active_runs=4,
        now=FIXED_NOW,
    )
    assert saved is not None
    assert saved.receipt.status is TaskQueryStatus.RUN_BOUND
    return authority, request, receipt.query_id, start, run_id


def _registry() -> ProfileRegistry:
    registry = ProfileRegistry()
    registry.register(
        Profile(
            profile_id="research",
            version="1.2",
            input_schema={"type": "string"},
            output_schema={"type": "string"},
            system_instruction="Recover the task.",
            context_policy=ProfileContextPolicy(),
        )
    )
    return registry


def test_task_run_recovery_resumes_from_the_trusted_reservation(tmp_path: Path) -> None:
    journal = SQLiteRunJournal(tmp_path / "task-run.sqlite3")
    runtime = _RecordingRuntime()
    identity = _identity()

    async def context_factory(
        authority: TaskQueryAuthority, start: TaskRunStart, run_id: str
    ) -> ExecutionContext | None:
        return make_context(
            principal_id=authority.principal_id,
            tenant_id=authority.tenant_id,
            run_id=run_id,
            run_kind="task",
            task_query_id=start.query_id,
            session_id=None,
            authorization_subject_ref=authority.authorization_subject_ref,
            delegation_ref=authority.delegation_ref,
            deadline=start.deadline,
            policy_version="policy-1",
        )

    sessions = SessionService(
        runtime=runtime,  # type: ignore[arg-type]
        journal=journal,
        profile_registry=_registry(),
        task_queries=journal,
        task_context_factory=context_factory,
    )

    async def scenario() -> None:
        try:
            _, request, query_id, start, run_id = await _reservation(journal)
            assert await sessions.recover_run(identity, run_id) is True
            await sessions._tasks[run_id]

            assert len(runtime.calls) == 1
            recorded_start, context, profile = runtime.calls[0]
            assert recorded_start == TaskRunStart.from_query(query_id=query_id, request=request)
            assert context.run_kind == "task"
            assert context.task_query_id == query_id
            assert context.session_id is None
            assert profile is not None
            assert profile.profile_id == "research"
            assert start.query_id == query_id
        finally:
            journal.close()

    asyncio.run(scenario())


def test_task_run_recovery_requires_task_hooks(tmp_path: Path) -> None:
    journal = SQLiteRunJournal(tmp_path / "task-run-no-hooks.sqlite3")
    sessions = SessionService(
        runtime=_RecordingRuntime(),  # type: ignore[arg-type]
        journal=journal,
    )

    async def scenario() -> None:
        try:
            _, _, _, _, run_id = await _reservation(journal)
            assert await sessions.recover_run(_identity(), run_id) is False
        finally:
            journal.close()

    asyncio.run(scenario())


def test_execution_gate_rejects_runs_without_the_journal_lease(tmp_path: Path) -> None:
    config = HostConfig(data_dir=tmp_path, control_token="l" * 40)
    owner = build_host(config)
    outsider = build_host(config)
    session = outsider.sessions.create_session(outsider.identity)

    async def scenario() -> None:
        try:
            await owner.startup()
            await outsider.startup()
            assert outsider.supervisor is not None
            assert outsider.supervisor.execution_right_held() is False

            response = await outsider.control_api.dispatch(
                "POST",
                "/v1/runs",
                {
                    "session_id": session.session_id,
                    "client_request_id": "no-lease-1",
                    "input": "must not execute",
                },
            )
            assert response.status_code == 503
            assert response.body["error"] == "execution_unavailable"
        finally:
            await outsider.aclose()
            await owner.aclose()

    asyncio.run(scenario())


def test_session_service_gate_blocks_direct_runs() -> None:
    sessions = SessionService(
        runtime=_RecordingRuntime(),  # type: ignore[arg-type]
        journal=InMemoryRunJournal(),
        admission=InMemoryRunAdmission(),
        execution_gate=lambda: False,
    )
    request = RunRequest(
        session_id="session-1",
        input=UserInput(text="must not execute"),
        agent_profile_ref="harness-local-v1",
        client_request_id="no-lease-1",
    )

    async def scenario() -> None:
        with pytest.raises(ExecutionUnavailable):
            await sessions.run(_identity(), request)

    asyncio.run(scenario())


def test_recovered_admission_preserves_the_admitted_request(tmp_path: Path) -> None:
    """A recovered admission must reuse the admitted profile and input reference."""

    config = HostConfig(data_dir=tmp_path, control_token="p" * 40)
    registry = ProfileRegistry()
    registry.register(
        Profile(
            profile_id="research",
            version="1.2",
            input_schema={"type": "string"},
            output_schema={"type": "string"},
            system_instruction="Answer as a researcher.",
            context_policy=ProfileContextPolicy(),
        )
    )
    registry.register(
        Profile(
            profile_id="harness-local-v1",
            version="1",
            input_schema={"type": "string"},
            output_schema={"type": "string"},
            system_instruction="Default profile.",
            context_policy=ProfileContextPolicy(),
        )
    )
    host = build_host(config, profile_registry=registry)
    session = host.sessions.create_session(host.identity)
    request = RunRequest(
        session_id=session.session_id,
        input=UserInput(text="recover my custom profile", input_ref="input:original-7"),
        agent_profile_ref="research",
        client_request_id="profile-admission-1",
        run_options={"temperature": 0.2},
    )

    async def crash_before_run_state() -> None:
        original = host.runtime.run

        async def crash(*_args: object, **_kwargs: object) -> None:
            raise SimulatedProcessStop("admission accepted, RunState not committed")

        host.runtime.run = crash  # type: ignore[method-assign]
        try:
            with pytest.raises(SimulatedProcessStop):
                await host.sessions.run(host.identity, request)
        finally:
            host.runtime.run = original  # type: ignore[method-assign]

    try:
        asyncio.run(crash_before_run_state())
    finally:
        host.close()

    recovered = build_host(config, profile_registry=registry)

    async def scenario() -> None:
        try:
            unfinished = await recovered.journal.list_unfinished_admissions()
            assert len(unfinished) == 1
            run_id = unfinished[0].run_id

            stored = await recovered.journal.request_for_run(run_id)
            assert stored == request

            await recovered.startup()
            state = await _wait_for_terminal(recovered.journal, run_id, timeout=15.0)
            assert state.status is RunStatus.SUCCEEDED
            assert state.profile_id == "research"
            assert state.profile_version == "1.2"
            await _wait_for_admission(recovered.journal, run_id, timeout=5.0)
        finally:
            await recovered.aclose()

    asyncio.run(scenario())
