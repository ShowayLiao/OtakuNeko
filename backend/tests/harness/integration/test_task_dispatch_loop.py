"""Offline Host acceptance for queued Task Query dispatch and execution."""

from __future__ import annotations

import asyncio
from pathlib import Path

from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import FakeModelA
from harness_application.profiles import ProfileRegistry
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryRecord,
    TaskQueryRequest,
    TaskQueryStatus,
    TaskRunStart,
)
from harness_core.runtime.dispatch import TaskQueryDispatcher
from harness_host.composition import HostComposition, HostConfig, build_host

PROFILE_ID = "scheduled-analysis"
PROFILE_VERSION = "1.0"
PRINCIPAL_ID = "scheduled-owner"
TENANT_ID = "scheduled-tenant"
DEADLINE = "2030-01-01T00:00:00Z"


class FakeTaskInputReader:
    """Resolve a reserved Task Run to deterministic offline input text."""

    def __init__(self, text: str = "Run this scheduled analysis.") -> None:
        self.text = text

    async def resolve_task_input(self, start: TaskRunStart, *, context: ExecutionContext) -> str:
        return self.text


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


def _request(submission_key: str = "scheduled-1") -> TaskQueryRequest:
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
        HostConfig(data_dir=tmp_path, control_token="t" * 40),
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


def test_queued_task_query_is_dispatched_started_and_closed(tmp_path: Path) -> None:
    host = _host(tmp_path)

    async def scenario():
        try:
            receipt = await host.task_query_admission.submit(_authority(), _request())
            assert receipt.status is TaskQueryStatus.ACCEPTED
            await host.startup()
            assert await host.dispatch_once() == 1
            record = await _wait_for_closed(host, receipt.query_id)
            run_id = record.receipt.run_id
            assert run_id is not None
            state = await host.journal.load_run(run_id)
            result = await host.journal.load_run_result(run_id)
            events = await host.journal.list_events(run_id)
            return record, state, result, events
        finally:
            await host.aclose()

    record, state, result, events = asyncio.run(scenario())

    assert record.receipt.status is TaskQueryStatus.CLOSED
    assert record.receipt.result_ref == f"run-result:{record.receipt.run_id}"
    assert state is not None
    assert state.run_kind == "task"
    assert state.status is RunStatus.SUCCEEDED
    assert result is not None
    assert result.status is RunStatus.SUCCEEDED
    assert [event.event_type for event in events].count(EventType.RUN_RESERVED.value) == 1


def test_dispatch_once_without_candidates_returns_zero(tmp_path: Path) -> None:
    host = _host(tmp_path)

    async def scenario() -> int:
        try:
            await host.startup()
            assert await host.journal.list_dispatch_candidates() == ()
            return await host.dispatch_once()
        finally:
            await host.aclose()

    assert asyncio.run(scenario()) == 0


def test_pending_bound_task_can_be_recovered_under_a_later_host_scope(
    tmp_path: Path,
) -> None:
    host = _host(tmp_path)

    async def scenario() -> tuple[int, int]:
        try:
            await host.task_query_admission.submit(_authority(), _request())
            dispatcher = TaskQueryDispatcher(
                queue=host.journal,
                journal=host.journal,
                context_factory=_task_context,
            )
            initial = await dispatcher.dispatch_available()
            recovered = await dispatcher.recover_pending_bound()
            return len(initial), len(recovered)
        finally:
            await host.aclose()

    assert asyncio.run(scenario()) == (1, 1)
