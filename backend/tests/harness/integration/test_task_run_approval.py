"""Offline acceptance for approving and resuming a waiting task Run.

A task Run has no Session; the trusted Task Query record is its identity
source.  These tests prove that a task-kind approval is resolved against the
durable Query binding, that the decision resumes the Run through the same
execution entry as a reserved task Run, and that foreign actors are rejected.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import FakeModelWrite
from harness_application.profiles import ProfileRegistry
from harness_core.contracts.approval import (
    ApprovalDecision,
    ApprovalStatus,
    SubmitApprovalCommand,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import ExecutionContext, RunState, RunStatus
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_core.contracts.session import CommandActor
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryRecord,
    TaskQueryRequest,
    TaskQueryStatus,
    TaskRunStart,
)
from harness_core.runtime.approval import ApprovalCommandError
from harness_host.composition import HostComposition, HostConfig, build_host

PROFILE_ID = "scheduled-write"
PROFILE_VERSION = "1.0"
PRINCIPAL_ID = "scheduled-owner"
TENANT_ID = "scheduled-tenant"
DEADLINE = "2030-01-01T00:00:00Z"


class FakeTaskInputReader:
    """Resolve a reserved Task Run to deterministic offline input text."""

    def __init__(self, text: str = "Write one synthetic record for this task.") -> None:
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
            system_instruction="Run the scheduled write offline.",
            context_policy=ProfileContextPolicy(
                source_allowlist=frozenset({"session"}),
                include_session_history=True,
                max_history_messages=8,
            ),
            required_capabilities=frozenset({"synthetic"}),
            capability_allowlist=frozenset({"synthetic"}),
        )
    )
    return registry


def _authority() -> TaskQueryAuthority:
    return TaskQueryAuthority(
        producer_id="scheduled-write",
        tenant_id=TENANT_ID,
        principal_id=PRINCIPAL_ID,
        principal_kind="user",
        authorization_subject_ref=PRINCIPAL_ID,
        delegation_ref=None,
        authorization_version="authz-v1",
    )


def _request(submission_key: str = "scheduled-write-1") -> TaskQueryRequest:
    return TaskQueryRequest(
        submission_key=submission_key,
        profile_id=PROFILE_ID,
        profile_version=PROFILE_VERSION,
        input_ref={"kind": "write_task", "ref": "scheduled-write-input-1"},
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
        capability_allowlist=("synthetic",),
        scopes=frozenset({"synthetic:write"}),
    )


def _host(tmp_path: Path) -> HostComposition:
    return build_host(
        HostConfig(data_dir=tmp_path, control_token="a" * 40),
        model=FakeModelWrite(),
        profile_registry=_registry(),
        task_input_reader=FakeTaskInputReader(),
        task_context_factory=_task_context,
    )


async def _wait_for(
    check: Callable[[], Awaitable[bool]],
    *,
    what: str,
    timeout: float = 10.0,
) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        if await check():
            return
        if loop.time() >= deadline:
            raise AssertionError(f"{what} did not settle within {timeout}s")
        await asyncio.sleep(0.01)


async def _wait_waiting(host: HostComposition, run_id: str) -> RunState:
    state = await host.journal.load_run(run_id)
    assert state is not None

    async def settled() -> bool:
        current = await host.journal.load_run(run_id)
        return current is not None and current.status is RunStatus.WAITING_APPROVAL

    await _wait_for(settled, what=f"Run {run_id} to wait for approval")
    current = await host.journal.load_run(run_id)
    assert current is not None
    return current


async def _wait_terminal(host: HostComposition, run_id: str) -> RunState:
    async def done() -> bool:
        current = await host.journal.load_run(run_id)
        return current is not None and current.status in {
            RunStatus.SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.TIMED_OUT,
        }

    await _wait_for(done, what=f"Run {run_id} to finish")
    current = await host.journal.load_run(run_id)
    assert current is not None
    return current


async def _wait_closed(host: HostComposition, query_id: str) -> TaskQueryRecord:
    async def closed() -> bool:
        record = await host.journal.get_by_id(query_id)
        return record is not None and record.receipt.status is TaskQueryStatus.CLOSED

    await _wait_for(closed, what=f"Task Query {query_id} to reach CLOSED")
    record = await host.journal.get_by_id(query_id)
    assert record is not None
    return record


async def _wait_task_settled(host: HostComposition, run_id: str) -> None:
    """Wait for the dispatched Run task to stop writing before approving.

    A streamed approval becomes durable while the Loop is still finishing the
    model call, so resolving it earlier can race the Run's own final commit.
    """

    async def settled() -> bool:
        task = host.sessions._tasks.get(run_id)
        return task is None or task.done()

    await _wait_for(settled, what=f"Run {run_id} background task to settle")


async def _start_waiting_run(host: HostComposition) -> tuple[RunState, str, str]:
    receipt = await host.task_query_admission.submit(_authority(), _request())
    assert receipt.status is TaskQueryStatus.ACCEPTED
    await host.startup()
    assert await host.dispatch_once() == 1
    record = await host.journal.get_by_id(receipt.query_id)
    assert record is not None
    run_id = record.receipt.run_id
    assert run_id is not None
    await _wait_waiting(host, run_id)
    await _wait_task_settled(host, run_id)
    waiting = await host.journal.load_run(run_id)
    assert waiting is not None
    assert waiting.status is RunStatus.WAITING_APPROVAL
    approval_id = waiting.pending_approval_ref
    assert approval_id is not None
    return waiting, run_id, approval_id


def test_approved_task_run_resumes_to_succeeded(tmp_path: Path) -> None:
    host = _host(tmp_path)

    async def scenario() -> None:
        try:
            waiting, run_id, approval_id = await _start_waiting_run(host)
            approval = await host.journal.load_approval(approval_id)
            assert approval is not None
            assert approval.run_kind == "task"
            assert approval.session_id is None
            assert approval.task_query_id is not None

            receipt = await host.sessions.approve_task_run(
                run_id,
                approval_id=approval_id,
                command_id="task-approval-1",
                expected_state_version=waiting.state_version,
                decision=ApprovalDecision.APPROVE,
            )
            assert receipt.status is ApprovalStatus.APPROVED

            terminal = await _wait_terminal(host, run_id)
            assert terminal.status is RunStatus.SUCCEEDED
            result = await host.journal.load_run_result(run_id)
            assert result is not None
            assert result.status is RunStatus.SUCCEEDED

            resolved = await host.journal.load_approval(approval_id)
            assert resolved is not None
            assert resolved.status is ApprovalStatus.CONSUMED
            assert resolved.resolved_by == PRINCIPAL_ID

            closed = await _wait_closed(host, approval.task_query_id)
            assert closed.receipt.run_id == run_id
            assert closed.receipt.result_ref == f"run-result:{run_id}"

            events = await host.journal.list_events(run_id)
            assert [event.event_type for event in events].count(EventType.RUN_RESERVED.value) == 1
            assert host.write_tool.ledger.effect_count == 1
        finally:
            await host.aclose()

    asyncio.run(scenario())


def test_task_approval_rejects_foreign_actor_and_unknown_query(tmp_path: Path) -> None:
    host = _host(tmp_path)

    async def scenario() -> None:
        try:
            waiting, run_id, approval_id = await _start_waiting_run(host)
            approval = await host.journal.load_approval(approval_id)
            assert approval is not None
            assert approval.task_query_id is not None

            foreign = CommandActor(
                principal_id="intruder",
                tenant_id=TENANT_ID,
                session_id=None,
                run_kind="task",
                task_query_id=approval.task_query_id,
                authorization_subject_ref="intruder",
            )
            with pytest.raises(ApprovalCommandError):
                await host.runtime.submit_approval(
                    SubmitApprovalCommand(
                        command_id="task-approval-foreign",
                        expected_state_version=waiting.state_version,
                        actor=foreign,
                        run_id=run_id,
                        approval_id=approval_id,
                        decision=ApprovalDecision.APPROVE,
                    )
                )

            unknown_query = CommandActor(
                principal_id=PRINCIPAL_ID,
                tenant_id=TENANT_ID,
                session_id=None,
                run_kind="task",
                task_query_id="task-query-unknown",
                authorization_subject_ref=PRINCIPAL_ID,
            )
            with pytest.raises(ApprovalCommandError):
                await host.runtime.submit_approval(
                    SubmitApprovalCommand(
                        command_id="task-approval-unknown-query",
                        expected_state_version=waiting.state_version,
                        actor=unknown_query,
                        run_id=run_id,
                        approval_id=approval_id,
                        decision=ApprovalDecision.APPROVE,
                    )
                )

            current = await host.journal.load_run(run_id)
            assert current is not None
            assert current.status is RunStatus.WAITING_APPROVAL
            still_pending = await host.journal.load_approval(approval_id)
            assert still_pending is not None
            assert still_pending.status is ApprovalStatus.PENDING

            receipt = await host.sessions.approve_task_run(
                run_id,
                approval_id=approval_id,
                command_id="task-approval-2",
                expected_state_version=current.state_version,
                decision=ApprovalDecision.APPROVE,
            )
            assert receipt.status is ApprovalStatus.APPROVED
            terminal = await _wait_terminal(host, run_id)
            assert terminal.status is RunStatus.SUCCEEDED
        finally:
            await host.aclose()

    asyncio.run(scenario())
