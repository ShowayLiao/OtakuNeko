"""Offline acceptance for unified Task Query execution on one AgentRuntime."""

from __future__ import annotations

import asyncio
from pathlib import Path

from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import FakeModelA
from harness_application.profiles import ProfileRegistry
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryRecord,
    TaskQueryRequest,
    TaskQueryStatus,
    TaskRunStart,
)
from harness_host.composition import HostComposition, HostConfig, build_host

PROFILE_ID = "scheduled-analysis"
PROFILE_VERSION = "1.0"
PRINCIPAL_ID = "scheduled-owner"
TENANT_ID = "scheduled-tenant"
DEADLINE = "2030-01-01T00:00:00Z"


class FakeTaskInputReader:
    """Resolve a reserved Task Run to deterministic offline input text."""

    async def resolve_task_input(self, start: TaskRunStart, *, context: ExecutionContext) -> str:
        return "Run this scheduled analysis."


def _registry() -> ProfileRegistry:
    registry = ProfileRegistry()
    registry.register(
        Profile(
            profile_id=PROFILE_ID,
            version=PROFILE_VERSION,
            input_schema={"type": "string"},
            output_schema={"type": "string"},
            system_instruction="Run the scheduled analysis offline.",
            context_policy=ProfileContextPolicy(
                source_allowlist=frozenset({"session"}),
                include_session_history=True,
                max_history_messages=8,
            ),
            required_capabilities=frozenset({"anime"}),
            capability_allowlist=frozenset({"anime"}),
        )
    )
    return registry


def _authority() -> TaskQueryAuthority:
    return TaskQueryAuthority(
        producer_id="scheduled-analysis",
        tenant_id=TENANT_ID,
        principal_id=PRINCIPAL_ID,
        principal_kind="user",
        authorization_subject_ref=PRINCIPAL_ID,
        delegation_ref=None,
        authorization_version="authz-v1",
    )


def _request(submission_key: str) -> TaskQueryRequest:
    return TaskQueryRequest(
        submission_key=submission_key,
        profile_id=PROFILE_ID,
        profile_version=PROFILE_VERSION,
        input_ref={"kind": "analysis_task", "ref": "scheduled-input-1"},
        input_version="1",
        budget=make_budget(max_model_calls=4, max_tool_calls=2, max_steps=8),
        deadline=DEADLINE,
    )


async def _task_context(
    authority: TaskQueryAuthority,
    start: TaskRunStart,
    run_id: str,
) -> ExecutionContext:
    return make_context(
        principal_id=authority.principal_id,
        tenant_id=authority.tenant_id,
        run_id=run_id,
        run_kind="task",
        session_id=None,
        task_query_id=start.query_id,
        authorization_subject_ref=authority.authorization_subject_ref,
        delegation_ref=authority.delegation_ref,
        deadline=start.deadline,
        profile_id=start.profile_id,
        profile_version=start.profile_version,
    )


def _host(tmp_path: Path) -> HostComposition:
    return build_host(
        HostConfig(data_dir=tmp_path, control_token="u" * 40),
        model=FakeModelA(),
        profile_registry=_registry(),
        task_input_reader=FakeTaskInputReader(),
        task_context_factory=_task_context,
    )


async def _wait_for_closed(host: HostComposition, query_id: str) -> TaskQueryRecord:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 10.0
    while True:
        record = await host.journal.get_by_id(query_id)
        if record is not None and record.receipt.status is TaskQueryStatus.CLOSED:
            return record
        if loop.time() >= deadline:
            raise AssertionError(f"Task Query {query_id} did not reach CLOSED")
        await asyncio.sleep(0.01)


def test_task_query_runs_on_the_same_runtime_without_a_session(tmp_path: Path) -> None:
    host = _host(tmp_path)
    authority = _authority()
    request = _request("unified-1")

    async def scenario():
        try:
            admission = host.task_query_admission
            assert admission is not None
            first = await admission.submit(authority, request)
            replay = await admission.submit(authority, request)
            same_runtime = host.sessions._runtime is host.runtime
            await host.startup()
            assert await host.dispatch_once() == 1
            record = await _wait_for_closed(host, first.query_id)
            run_id = record.receipt.run_id
            assert run_id is not None
            state = await host.journal.load_run(run_id)
            sessions = await host.sessions.list_sessions(host.identity)
            second_dispatch = await host.dispatch_once()
            return first, replay, same_runtime, record, state, sessions, second_dispatch
        finally:
            await host.aclose()

    first, replay, same_runtime, record, state, sessions, second_dispatch = asyncio.run(scenario())

    # A replayed submission returns the original scoped receipt instead of a new Query.
    assert replay == first
    assert replay.request_digest == first.request_digest
    assert replay.query_id == first.query_id

    assert same_runtime is True
    assert sessions == ()
    assert second_dispatch == 0
    assert record.receipt.status is TaskQueryStatus.CLOSED
    assert record.receipt.result_ref == f"run-result:{record.receipt.run_id}"
    assert state is not None
    assert state.run_kind == "task"
    assert state.status is RunStatus.SUCCEEDED


def test_restart_recovery_reuses_recover_bound_and_the_same_run(tmp_path: Path) -> None:
    first_host = _host(tmp_path)
    authority = _authority()
    request = _request("restart-1")

    async def reserve_only():
        try:
            admission = first_host.task_query_admission
            assert admission is not None
            receipt = await admission.submit(authority, request)
            dispatcher = first_host.task_dispatcher
            assert dispatcher is not None
            # Reserve the Run before Host startup so the background task-dispatch loop
            # cannot win the race and start it; this test verifies the queued handoff.
            reservations = await dispatcher.dispatch_available()
            assert len(reservations) == 1
            await first_host.startup()
            record = await first_host.journal.get_by_id(receipt.query_id)
            reserved = await first_host.journal.load_run(reservations[0].run_id)
            return receipt.query_id, reservations[0], record, reserved
        finally:
            await first_host.aclose()

    query_id, reservation, record, reserved = asyncio.run(reserve_only())
    run_id = reservation.run_id
    assert record is not None
    assert record.receipt.status is TaskQueryStatus.RUN_BOUND
    assert record.receipt.run_id == run_id
    assert reserved is not None
    assert reserved.run_kind == "task"
    assert reserved.status is RunStatus.QUEUED

    # A new Host provides new dispatcher and SessionService instances over the same
    # Journal; the Supervisor deliberately leaves a QUEUED reserved Run to dispatch.
    second_host = _host(tmp_path)

    async def recover():
        try:
            pending = await second_host.journal.load_run(run_id)
            assert pending is not None and pending.status is RunStatus.QUEUED
            await second_host.startup()
            # The dispatch loop retries the durable reservation after a restart and
            # starts that same Run instead of admitting a second one for the Query.
            closed = await _wait_for_closed(second_host, query_id)
            state = await second_host.journal.load_run(run_id)
            dispatcher = second_host.task_dispatcher
            assert dispatcher is not None
            assert await dispatcher.recover_bound(query_id) is None
            return closed, state
        finally:
            await second_host.aclose()

    closed, state = asyncio.run(recover())

    assert closed.receipt.status is TaskQueryStatus.CLOSED
    assert closed.receipt.run_id == run_id
    assert state is not None
    assert state.status is RunStatus.SUCCEEDED
