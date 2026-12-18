from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.harness.support import FIXED_NOW, make_context, make_invocation

from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.approval import ApprovalRequest
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import RunResult, RunState, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryQueueFullError,
    TaskQueryRequest,
    TaskQueryStatus,
)
from harness_core.contracts.tools import ToolErrorCategory, ToolResult, ToolStatus
from harness_core.policy.digests import approval_digest, resource_digest
from harness_core.runtime.dispatch import TaskQueryDispatcher
from harness_core.runtime.task_query import TaskQueryAdmission
from harness_core.state.checkpoint import RunCheckpoint

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "task_query_v1.json"


def _fixture() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _authority() -> TaskQueryAuthority:
    return TaskQueryAuthority(**_fixture()["trusted_producer"])


def _request(
    submission_key: str,
    *,
    dependencies: tuple[str, ...] = (),
    mutex_key: str | None = None,
    priority: int = 0,
) -> TaskQueryRequest:
    raw = dict(_fixture()["request"])
    raw.update(
        submission_key=submission_key,
        dependencies=list(dependencies),
        mutex_key=mutex_key,
        priority=priority,
    )
    return TaskQueryRequest.from_dict(raw)


def _sequence(prefix: str) -> Callable[[], str]:
    counter = 0

    def next_id() -> str:
        nonlocal counter
        counter += 1
        return f"{prefix}-{counter}"

    return next_id


def _dispatcher(journal: SQLiteRunJournal, *, max_active_runs: int = 4) -> TaskQueryDispatcher:
    async def context_factory(authority, start, run_id):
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
            policy_version="policy-current",
        )

    return TaskQueryDispatcher(
        journal,
        journal,
        context_factory=context_factory,
        max_active_runs=max_active_runs,
        run_id_factory=_sequence("run"),
        event_id_factory=_sequence("event"),
        clock=lambda: FIXED_NOW,
    )


def _checkpoint(state: RunState) -> RunCheckpoint:
    return RunCheckpoint.create(
        run_id=state.run_id,
        state_version=state.state_version,
        last_durable_sequence=state.last_durable_sequence,
        serialized_control_state={},
        budget_snapshot=state.budget_snapshot,
        strategy_id="task-reservation",
        strategy_version="1.0",
        pending_invocation_ref=state.pending_invocation_ref,
        pending_approval_ref=state.pending_approval_ref,
        capability_hashes={},
        policy_version=state.policy_version or "policy-current",
        deadline=state.deadline,
        timestamp=state.updated_at,
    )


async def _finish(journal: SQLiteRunJournal, run_id: str, status: RunStatus) -> None:
    current = await journal.load_run(run_id)
    assert current is not None
    if status is RunStatus.SUCCEEDED:
        running = RunState(
            run_id=run_id,
            state_version=current.state_version + 1,
            status=RunStatus.RUNNING,
            budget_snapshot=current.budget_snapshot,
            last_durable_sequence=current.last_durable_sequence + 1,
            created_at=current.created_at,
            updated_at=FIXED_NOW,
            policy_version=current.policy_version,
            deadline=current.deadline,
        )
        started = EventEnvelope(
            event_id=f"started-{run_id}",
            run_id=run_id,
            sequence=running.last_durable_sequence,
            occurred_at=FIXED_NOW,
            event_type=EventType.RUN_STARTED.value,
            payload_type="RunStarted",
            durability=EventDurability.DURABLE_FACT,
            payload={"status": RunStatus.RUNNING.value},
        )
        await journal.commit(
            JournalCommit(
                run_id=run_id,
                expected_state_version=current.state_version,
                new_state=running,
                events=(started,),
                checkpoint=_checkpoint(running),
            )
        )
        current = running
    sequence = current.last_durable_sequence
    terminal = RunState(
        run_id=run_id,
        state_version=current.state_version + 1,
        status=status,
        budget_snapshot=current.budget_snapshot,
        last_durable_sequence=sequence + 1,
        created_at=current.created_at,
        updated_at=FIXED_NOW,
        policy_version=current.policy_version,
        deadline=current.deadline,
        terminal_error="failed" if status is RunStatus.FAILED else None,
    )
    event_type = {
        RunStatus.FAILED: EventType.RUN_FAILED,
        RunStatus.CANCELLED: EventType.RUN_CANCELLED,
        RunStatus.TIMED_OUT: EventType.RUN_TIMED_OUT,
    }.get(status, EventType.RUN_COMPLETED)
    event = EventEnvelope(
        event_id=f"terminal-{run_id}",
        run_id=run_id,
        sequence=terminal.last_durable_sequence,
        occurred_at=FIXED_NOW,
        event_type=event_type.value,
        payload_type="RunFinished",
        durability=EventDurability.DURABLE_FACT,
        payload={"status": status.value},
    )
    await journal.commit(
        JournalCommit(
            run_id=run_id,
            expected_state_version=current.state_version,
            new_state=terminal,
            events=(event,),
            checkpoint=_checkpoint(terminal),
            run_result=RunResult(
                run_id=run_id,
                status=status,
                safe_error_code="failed" if status is RunStatus.FAILED else None,
                finished_at=FIXED_NOW,
            ),
        )
    )


async def _wait_without_active_slot(
    journal: SQLiteRunJournal,
    query_id: str,
    run_id: str,
    status: RunStatus,
) -> None:
    assert status in {RunStatus.WAITING_APPROVAL, RunStatus.WAITING_RECONCILIATION}
    queued = await journal.load_run(run_id)
    assert queued is not None
    running = RunState(
        run_id=run_id,
        state_version=queued.state_version + 1,
        status=RunStatus.RUNNING,
        budget_snapshot=queued.budget_snapshot,
        last_durable_sequence=queued.last_durable_sequence + 1,
        created_at=queued.created_at,
        updated_at=FIXED_NOW,
        policy_version=queued.policy_version,
        deadline=queued.deadline,
    )
    started = EventEnvelope(
        event_id=f"running-{run_id}",
        run_id=run_id,
        sequence=running.last_durable_sequence,
        occurred_at=FIXED_NOW,
        event_type=EventType.RUN_STARTED.value,
        payload_type="RunStarted",
        durability=EventDurability.DURABLE_FACT,
        payload={"status": RunStatus.RUNNING.value},
    )
    await journal.commit(
        JournalCommit(
            run_id=run_id,
            expected_state_version=queued.state_version,
            new_state=running,
            events=(started,),
            checkpoint=_checkpoint(running),
        )
    )
    authority = _authority()
    invocation = make_invocation(
        invocation_id=f"inv-{run_id}",
        run_id=run_id,
        principal_id=authority.principal_id,
        tenant_id=authority.tenant_id,
        trusted_principal_kind=authority.principal_kind,
        trusted_authorization_subject_ref=authority.authorization_subject_ref,
        trusted_delegation_ref=authority.delegation_ref,
        approval_ref=f"approval-{run_id}" if status is RunStatus.WAITING_APPROVAL else None,
    )
    approval = None
    results: tuple[ToolResult, ...] = ()
    if status is RunStatus.WAITING_APPROVAL:
        approval = ApprovalRequest(
            approval_id=f"approval-{run_id}",
            run_id=run_id,
            invocation_id=invocation.invocation_id,
            principal_id=authority.principal_id,
            tenant_id=authority.tenant_id,
            session_id=None,
            task_query_id=query_id,
            run_kind="task",
            capability_id=invocation.capability_id,
            capability_version=invocation.capability_version,
            action_id=invocation.action_id,
            arguments_digest=approval_digest(dict(invocation.arguments)),
            resource_digest=resource_digest(dict(invocation.arguments)),
            policy_version="policy-current",
            requested_at=FIXED_NOW,
            expires_at="2026-11-17T00:00:00Z",
            display_arguments={},
            principal_kind=authority.principal_kind,
            authorization_subject_ref=authority.authorization_subject_ref,
            delegation_ref=authority.delegation_ref,
        )
    else:
        results = (
            ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.UNKNOWN_OUTCOME,
                error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
                error_code="outcome_unknown",
            ),
        )
    waiting = RunState(
        run_id=run_id,
        state_version=running.state_version + 1,
        status=status,
        budget_snapshot=running.budget_snapshot,
        last_durable_sequence=running.last_durable_sequence + 1,
        created_at=running.created_at,
        updated_at=FIXED_NOW,
        policy_version=running.policy_version,
        deadline=running.deadline,
        pending_invocation_ref=invocation.invocation_id,
        pending_approval_ref=None if approval is None else approval.approval_id,
    )
    if approval is None:
        waiting_event = EventEnvelope(
            event_id=f"unknown-{run_id}",
            run_id=run_id,
            sequence=waiting.last_durable_sequence,
            occurred_at=FIXED_NOW,
            event_type=EventType.TOOL_UNKNOWN_OUTCOME.value,
            payload_type="ToolUnknownOutcome",
            durability=EventDurability.DURABLE_FACT,
            invocation_id=invocation.invocation_id,
            payload={"error_code": "outcome_unknown"},
        )
    else:
        waiting_event = EventEnvelope(
            event_id=f"approval-{run_id}",
            run_id=run_id,
            sequence=waiting.last_durable_sequence,
            occurred_at=FIXED_NOW,
            event_type=EventType.APPROVAL_REQUESTED.value,
            payload_type="ApprovalRequested",
            durability=EventDurability.DURABLE_FACT,
            invocation_id=invocation.invocation_id,
            payload={"approval_id": approval.approval_id},
        )
    await journal.commit(
        JournalCommit(
            run_id=run_id,
            expected_state_version=running.state_version,
            new_state=waiting,
            events=(waiting_event,),
            invocation_intents=(invocation,),
            invocation_results=results,
            checkpoint=_checkpoint(waiting),
            approval_request=approval,
        )
    )


def test_admission_enforces_capacity_and_preserves_priority_then_fifo(tmp_path: Path) -> None:
    journal = SQLiteRunJournal(tmp_path / "queue-order.db")
    admission = TaskQueryAdmission(
        journal,
        queue_capacity=3,
        id_factory=_sequence("query"),
    )
    authority = _authority()

    async def scenario() -> None:
        await admission.submit(authority, _request("first", priority=4))
        await admission.submit(authority, _request("second", priority=4))
        await admission.submit(authority, _request("urgent", priority=99))
        with pytest.raises(TaskQueryQueueFullError):
            await admission.submit(authority, _request("fourth", priority=100))

        candidates = await journal.list_dispatch_candidates()
        assert [item.request.submission_key for item in candidates] == [
            "urgent",
            "first",
            "second",
        ]

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_dispatch_reserves_sessionless_run_and_reconciles_lost_ack(tmp_path: Path) -> None:
    path = tmp_path / "dispatch-restart.db"
    authority = _authority()
    query_id = "query-1"

    class LostAckJournal(SQLiteRunJournal):
        async def reserve_run(self, **kwargs):
            receipt = await super().reserve_run(**kwargs)
            if receipt is not None:
                raise ConnectionError("simulated response loss after commit")
            return None

    with LostAckJournal(path) as journal:
        asyncio.run(
            TaskQueryAdmission(journal, id_factory=lambda: query_id).submit(
                authority, _request("reserve")
            )
        )
        dispatcher = _dispatcher(journal)
        with pytest.raises(ConnectionError, match="response loss"):
            asyncio.run(dispatcher.dispatch_available())

    with SQLiteRunJournal(path) as reopened:
        receipt = asyncio.run(reopened.get_by_id(query_id))
        assert receipt is not None
        assert receipt.receipt.status is TaskQueryStatus.RUN_BOUND
        assert receipt.receipt.run_id == "run-1"
        assert asyncio.run(reopened.load_run("run-1")).status is RunStatus.QUEUED
        checkpoint = asyncio.run(reopened.load_checkpoint("run-1"))
        assert checkpoint is not None
        assert checkpoint.state_version == 1
        events = asyncio.run(reopened.list_events("run-1"))
        assert len(events) == 1
        assert events[0].event_type == "run.reserved"
        run_start = reopened._connection.execute(
            "SELECT task_run_start_json FROM task_queries WHERE query_id = ?",
            (query_id,),
        ).fetchone()[0]
        assert "session_id" not in json.loads(run_start)
        recovered = asyncio.run(_dispatcher(reopened).recover_bound(query_id))
        assert recovered is not None
        assert recovered.run_id == "run-1"
        assert recovered.context.session_id is None
        assert recovered.context.task_query_id == query_id


def test_dispatch_obeys_active_limit_and_mutex_key(tmp_path: Path) -> None:
    with SQLiteRunJournal(tmp_path / "dispatch-mutex.db") as journal:
        admission = TaskQueryAdmission(journal, id_factory=_sequence("query"))
        authority = _authority()

        async def scenario() -> None:
            await admission.submit(authority, _request("first", mutex_key="catalog", priority=10))
            await admission.submit(authority, _request("second", mutex_key="catalog", priority=5))
            await admission.submit(authority, _request("third", mutex_key="calendar", priority=0))
            reservations = await _dispatcher(journal, max_active_runs=2).dispatch_available()

            assert [item.start.query_id for item in reservations] == ["query-1", "query-3"]
            second = await journal.get_by_id("query-2")
            assert second is not None
            assert second.receipt.status is TaskQueryStatus.READY

        asyncio.run(scenario())


@pytest.mark.parametrize(
    "waiting_status",
    [RunStatus.WAITING_APPROVAL, RunStatus.WAITING_RECONCILIATION],
)
def test_waiting_runs_keep_binding_but_release_active_slot(
    tmp_path: Path,
    waiting_status: RunStatus,
) -> None:
    with SQLiteRunJournal(tmp_path / f"dispatch-waiting-{waiting_status.value}.db") as journal:
        admission = TaskQueryAdmission(journal, id_factory=_sequence("query"))
        authority = _authority()

        async def scenario() -> None:
            first = await admission.submit(
                authority,
                _request("first", mutex_key="shared", priority=10),
            )
            second = await admission.submit(
                authority,
                _request("second", mutex_key="shared", priority=5),
            )
            dispatcher = _dispatcher(journal, max_active_runs=1)
            first_reservation = (await dispatcher.dispatch_available())[0]
            await _wait_without_active_slot(
                journal,
                first.query_id,
                first_reservation.run_id,
                waiting_status,
            )

            next_reservations = await dispatcher.dispatch_available()
            assert [item.query_id for item in next_reservations] == [second.query_id]
            still_bound = await journal.get_by_id(first.query_id)
            assert still_bound is not None
            assert still_bound.receipt.status is TaskQueryStatus.RUN_BOUND
            assert still_bound.receipt.run_id == first_reservation.run_id
            assert (await journal.load_run(first_reservation.run_id)).status is waiting_status

        asyncio.run(scenario())


@pytest.mark.parametrize("parent_status", [RunStatus.FAILED, RunStatus.CANCELLED])
def test_dependency_failure_rejects_unbound_child_and_terminal_commit_closes_query(
    tmp_path: Path,
    parent_status: RunStatus,
) -> None:
    with SQLiteRunJournal(tmp_path / "dispatch-dependency.db") as journal:
        admission = TaskQueryAdmission(journal, id_factory=_sequence("query"))
        authority = _authority()

        async def scenario() -> None:
            parent = await admission.submit(authority, _request("parent"))
            child = await admission.submit(
                authority,
                _request("child", dependencies=(parent.query_id,)),
            )
            parent_reservation = (await _dispatcher(journal).dispatch_available())[0]
            await _finish(journal, parent_reservation.run_id, parent_status)

            await _dispatcher(journal).dispatch_available()
            closed_parent = await journal.get_by_id(parent.query_id)
            rejected_child = await journal.get_by_id(child.query_id)
            assert closed_parent is not None
            assert closed_parent.receipt.status is TaskQueryStatus.CLOSED
            assert closed_parent.receipt.result_ref == f"run-result:{parent_reservation.run_id}"
            assert rejected_child is not None
            assert rejected_child.receipt.status is TaskQueryStatus.REJECTED

        asyncio.run(scenario())


def test_failed_dependency_is_seen_after_an_unresolved_dependency(tmp_path: Path) -> None:
    with SQLiteRunJournal(tmp_path / "dispatch-mixed-dependencies.db") as journal:
        query_ids = iter(("query-a-waiting", "query-z-failed", "query-child"))
        admission = TaskQueryAdmission(journal, id_factory=lambda: next(query_ids))
        authority = _authority()

        async def scenario() -> None:
            waiting = await admission.submit(authority, _request("waiting"))
            failed = await admission.submit(authority, _request("failed"))
            dispatcher = _dispatcher(journal)
            reservations = await dispatcher.dispatch_available()
            reservation_by_query = {item.query_id: item for item in reservations}
            await _finish(
                journal,
                reservation_by_query[failed.query_id].run_id,
                RunStatus.FAILED,
            )

            child = await admission.submit(
                authority,
                _request(
                    "child",
                    dependencies=(waiting.query_id, failed.query_id),
                ),
            )
            await dispatcher.dispatch_available()

            child_record = await journal.get_by_id(child.query_id)
            assert child_record is not None
            assert child_record.receipt.status is TaskQueryStatus.REJECTED

        asyncio.run(scenario())


def test_successful_dependency_releases_child_for_reservation(tmp_path: Path) -> None:
    with SQLiteRunJournal(tmp_path / "dispatch-dependency-success.db") as journal:
        admission = TaskQueryAdmission(journal, id_factory=_sequence("query"))
        authority = _authority()

        async def scenario() -> None:
            parent = await admission.submit(authority, _request("parent"))
            child = await admission.submit(
                authority,
                _request("child", dependencies=(parent.query_id,)),
            )
            dispatcher = _dispatcher(journal)
            parent_reservation = (await dispatcher.dispatch_available())[0]
            await _finish(journal, parent_reservation.run_id, RunStatus.SUCCEEDED)

            child_reservations = await dispatcher.dispatch_available()
            assert [item.query_id for item in child_reservations] == [child.query_id]

        asyncio.run(scenario())


def test_revoked_query_is_rejected_before_any_run_reservation(tmp_path: Path) -> None:
    with SQLiteRunJournal(tmp_path / "dispatch-revoked.db") as journal:
        admission = TaskQueryAdmission(journal, id_factory=lambda: "query-revoked")
        authority = _authority()

        async def denied_context_factory(authority, start, run_id):
            return None

        dispatcher = TaskQueryDispatcher(
            journal,
            journal,
            context_factory=denied_context_factory,
            clock=lambda: FIXED_NOW,
        )

        async def scenario() -> None:
            await admission.submit(authority, _request("revoked"))
            assert await dispatcher.dispatch_available() == ()
            query = await journal.get_by_id("query-revoked")
            assert query is not None
            assert query.receipt.status is TaskQueryStatus.REJECTED
            assert query.receipt.run_id is None
            assert await journal.load_run("run-1") is None

        asyncio.run(scenario())


def test_revoked_candidate_is_rejected_when_active_run_limit_is_full(tmp_path: Path) -> None:
    with SQLiteRunJournal(tmp_path / "dispatch-revoked-at-capacity.db") as journal:
        query_ids = iter(("query-active", "query-revoked"))
        admission = TaskQueryAdmission(journal, id_factory=lambda: next(query_ids))
        authority = _authority()
        context_factory_calls: list[str] = []

        async def context_factory(authority, start, run_id):
            context_factory_calls.append(start.query_id)
            if start.query_id == "query-revoked":
                return None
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
                policy_version="policy-current",
            )

        dispatcher = TaskQueryDispatcher(
            journal,
            journal,
            context_factory=context_factory,
            max_active_runs=1,
            run_id_factory=_sequence("run"),
            event_id_factory=_sequence("event"),
            clock=lambda: FIXED_NOW,
        )

        async def scenario() -> None:
            active = await admission.submit(
                authority,
                _request("active", priority=1),
            )
            revoked = await admission.submit(authority, _request("revoked"))

            reservations = await dispatcher.dispatch_available()

            assert [item.query_id for item in reservations] == [active.query_id]
            revoked_record = await journal.get_by_id(revoked.query_id)
            assert revoked_record is not None
            assert revoked_record.receipt.status is TaskQueryStatus.REJECTED
            assert revoked_record.receipt.run_id is None
            assert context_factory_calls == [active.query_id, revoked.query_id]

        asyncio.run(scenario())


def test_expired_query_is_rejected_before_authority_or_run_context_is_requested(
    tmp_path: Path,
) -> None:
    with SQLiteRunJournal(tmp_path / "dispatch-expired.db") as journal:
        admission = TaskQueryAdmission(journal, id_factory=lambda: "query-expired")
        authority = _authority()
        context_factory_calls = 0

        async def context_factory(authority, start, run_id):
            nonlocal context_factory_calls
            context_factory_calls += 1
            return None

        dispatcher = TaskQueryDispatcher(
            journal,
            journal,
            context_factory=context_factory,
            clock=lambda: "2026-11-17T00:00:00Z",
        )

        async def scenario() -> None:
            await admission.submit(authority, _request("expired"))
            assert await dispatcher.dispatch_available() == ()
            query = await journal.get_by_id("query-expired")
            assert query is not None
            assert query.receipt.status is TaskQueryStatus.REJECTED
            assert query.receipt.run_id is None
            assert context_factory_calls == 0
            failure_code = journal._connection.execute(
                "SELECT failure_code FROM task_queries WHERE query_id = ?",
                (query.receipt.query_id,),
            ).fetchone()[0]
            assert failure_code == "deadline_expired"

        asyncio.run(scenario())


def test_dispatch_rejects_context_from_another_query(tmp_path: Path) -> None:
    with SQLiteRunJournal(tmp_path / "dispatch-context-mismatch.db") as journal:
        admission = TaskQueryAdmission(journal, id_factory=lambda: "query-current")
        authority = _authority()

        async def wrong_context_factory(authority, start, run_id):
            return make_context(
                principal_id=authority.principal_id,
                tenant_id=authority.tenant_id,
                run_id=run_id,
                run_kind="task",
                task_query_id="query-other",
                session_id=None,
                authorization_subject_ref=authority.authorization_subject_ref,
                deadline=start.deadline,
                policy_version="policy-current",
            )

        dispatcher = TaskQueryDispatcher(
            journal,
            journal,
            context_factory=wrong_context_factory,
            clock=lambda: FIXED_NOW,
            run_id_factory=lambda: "run-1",
        )

        async def scenario() -> None:
            await admission.submit(authority, _request("wrong-context"))
            with pytest.raises(ContractValidationError, match="does not match"):
                await dispatcher.dispatch_available()
            query = await journal.get_by_id("query-current")
            assert query is not None
            assert query.receipt.status is TaskQueryStatus.READY
            assert query.receipt.run_id is None
            assert await journal.load_run("run-1") is None

        asyncio.run(scenario())


@pytest.mark.parametrize("failed_write", ["runs", "runtime_events", "checkpoints", "task_queries"])
def test_reservation_writes_roll_back_as_one_journal_transaction(
    tmp_path: Path,
    failed_write: str,
) -> None:
    with SQLiteRunJournal(tmp_path / "dispatch-rollback.db") as journal:
        admission = TaskQueryAdmission(journal, id_factory=lambda: "query-rollback")
        authority = _authority()

        async def scenario() -> None:
            await admission.submit(authority, _request("rollback"))
            trigger_sql = {
                "runs": (
                    "CREATE TRIGGER fail_task_reservation_runs BEFORE INSERT ON runs "
                    "WHEN NEW.run_id = 'run-1' "
                    "BEGIN SELECT RAISE(ABORT, 'injected runs failure'); END"
                ),
                "runtime_events": (
                    "CREATE TRIGGER fail_task_reservation_events BEFORE INSERT ON runtime_events "
                    "WHEN NEW.run_id = 'run-1' "
                    "BEGIN SELECT RAISE(ABORT, 'injected runtime_events failure'); END"
                ),
                "checkpoints": (
                    "CREATE TRIGGER fail_task_reservation_checkpoints BEFORE INSERT ON checkpoints "
                    "WHEN NEW.run_id = 'run-1' "
                    "BEGIN SELECT RAISE(ABORT, 'injected checkpoints failure'); END"
                ),
                "task_queries": (
                    "CREATE TRIGGER fail_task_reservation_query "
                    "BEFORE UPDATE OF status ON task_queries "
                    "WHEN NEW.query_id = 'query-rollback' AND NEW.status = 'run_bound' "
                    "BEGIN SELECT RAISE(ABORT, 'injected task_queries failure'); END"
                ),
            }
            journal._connection.execute(trigger_sql[failed_write])
            with pytest.raises(sqlite3.IntegrityError, match=f"injected {failed_write} failure"):
                await _dispatcher(journal).dispatch_available()

            query = await journal.get_by_id("query-rollback")
            assert query is not None
            assert query.receipt.status is TaskQueryStatus.READY
            assert query.receipt.run_id is None
            assert await journal.load_run("run-1") is None
            assert await journal.load_checkpoint("run-1") is None

        asyncio.run(scenario())


def test_lost_terminal_commit_ack_recovers_closed_query_and_result_after_restart(
    tmp_path: Path,
) -> None:
    path = tmp_path / "terminal-restart.db"

    class LostTerminalAckJournal(SQLiteRunJournal):
        async def commit(self, commit: JournalCommit):
            result = await super().commit(commit)
            if commit.run_result is not None:
                raise ConnectionError("simulated terminal response loss after commit")
            return result

    with LostTerminalAckJournal(path) as journal:
        authority = _authority()
        asyncio.run(
            TaskQueryAdmission(journal, id_factory=lambda: "query-terminal-restart").submit(
                authority,
                _request("terminal-restart"),
            )
        )
        reservation = asyncio.run(_dispatcher(journal).dispatch_available())[0]
        with pytest.raises(ConnectionError, match="terminal response loss"):
            asyncio.run(_finish(journal, reservation.run_id, RunStatus.FAILED))

    with SQLiteRunJournal(path) as reopened:
        query = asyncio.run(reopened.get_by_id("query-terminal-restart"))
        assert query is not None
        assert query.receipt.status is TaskQueryStatus.CLOSED
        assert query.receipt.run_id == "run-1"
        assert query.receipt.result_ref == "run-result:run-1"
        result = asyncio.run(reopened.load_run_result("run-1"))
        assert result is not None
        assert result.status is RunStatus.FAILED
        assert reopened._connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1


def test_terminal_result_and_query_close_roll_back_together_on_query_write_failure(
    tmp_path: Path,
) -> None:
    with SQLiteRunJournal(tmp_path / "terminal-rollback.db") as journal:
        admission = TaskQueryAdmission(journal, id_factory=lambda: "query-terminal")
        authority = _authority()

        async def scenario() -> None:
            await admission.submit(authority, _request("terminal"))
            reservation = (await _dispatcher(journal).dispatch_available())[0]
            journal._connection.execute(
                "CREATE TRIGGER fail_task_close BEFORE UPDATE OF status ON task_queries "
                "WHEN NEW.status = 'closed' BEGIN "
                "SELECT RAISE(ABORT, 'injected close failure'); END"
            )
            with pytest.raises(sqlite3.IntegrityError, match="injected close failure"):
                await _finish(journal, reservation.run_id, RunStatus.FAILED)

            assert (await journal.load_run(reservation.run_id)).status is RunStatus.QUEUED
            assert await journal.load_run_result(reservation.run_id) is None
            query = await journal.get_by_id("query-terminal")
            assert query is not None
            assert query.receipt.status is TaskQueryStatus.RUN_BOUND
            assert query.receipt.result_ref is None

        asyncio.run(scenario())
