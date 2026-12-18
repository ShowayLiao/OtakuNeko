"""Durable Task Query dispatch and Root Run reservation."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from harness_core.contracts.codec import (
    ContractValidationError,
    digest_json,
    format_utc,
    parse_utc,
)
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import ExecutionContext, RunState, RunStatus
from harness_core.contracts.journal import JournalError
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryRecord,
    TaskQueryStatus,
    TaskRunStart,
)
from harness_core.ports.journal import RunJournalPort
from harness_core.ports.task_query import TaskQueryQueuePort
from harness_core.state.checkpoint import RunCheckpoint

TaskRunContextFactory = Callable[
    [TaskQueryAuthority, TaskRunStart, str], Awaitable[ExecutionContext | None]
]

_ACTIVE_STATUSES = frozenset(
    {
        RunStatus.QUEUED,
        RunStatus.RUNNING,
        RunStatus.RECOVERING,
        RunStatus.INTERRUPTED,
    }
)


@dataclass(frozen=True, slots=True)
class TaskRunReservation:
    query_id: str
    run_id: str
    start: TaskRunStart
    context: ExecutionContext


class TaskQueryDispatcher:
    """Revalidates trusted Task Query authority and atomically reserves Root Runs."""

    def __init__(
        self,
        queue: TaskQueryQueuePort,
        journal: RunJournalPort,
        *,
        context_factory: TaskRunContextFactory,
        max_active_runs: int = 4,
        run_id_factory: Callable[[], str] | None = None,
        event_id_factory: Callable[[], str] | None = None,
        clock: Callable[[], str] | None = None,
    ) -> None:
        if (
            isinstance(max_active_runs, bool)
            or not isinstance(max_active_runs, int)
            or max_active_runs < 1
        ):
            raise ContractValidationError("max_active_runs must be a positive integer")
        self._queue = queue
        self._journal = journal
        self._context_factory = context_factory
        self._max_active_runs = max_active_runs
        self._run_id_factory = run_id_factory or (lambda: str(uuid4()))
        self._event_id_factory = event_id_factory or (lambda: str(uuid4()))
        self._clock = clock or (lambda: format_utc(datetime.now(UTC)))

    async def dispatch_available(self) -> tuple[TaskRunReservation, ...]:
        reservations: list[TaskRunReservation] = []
        for queued in await self._queue.list_dispatch_candidates():
            record = await self._queue.get_by_id(queued.receipt.query_id)
            if record is None or record.receipt.status not in {
                TaskQueryStatus.ACCEPTED,
                TaskQueryStatus.WAITING_DEPENDENCY,
                TaskQueryStatus.READY,
            }:
                continue

            now = self._clock()
            start = TaskRunStart.from_query(
                query_id=record.receipt.query_id,
                request=record.request,
            )
            if parse_utc(start.deadline, "deadline") <= parse_utc(now, "now"):
                await self._queue.update_status(
                    record.receipt.query_id,
                    TaskQueryStatus.REJECTED,
                    failure_code="deadline_expired",
                )
                continue

            dependency_state = await self._dependencies(record)
            if dependency_state == "failed":
                await self._queue.update_status(
                    record.receipt.query_id,
                    TaskQueryStatus.REJECTED,
                    failure_code="dependency_failed",
                )
                continue
            if dependency_state == "waiting":
                if record.receipt.status is TaskQueryStatus.ACCEPTED:
                    await self._queue.update_status(
                        record.receipt.query_id,
                        TaskQueryStatus.WAITING_DEPENDENCY,
                    )
                continue

            record = await self._queue.update_status(
                record.receipt.query_id,
                TaskQueryStatus.READY,
            )
            proposed_run_id = self._run_id_factory()
            context = await self._context_factory(record.authority, start, proposed_run_id)
            if context is None:
                await self._queue.update_status(
                    record.receipt.query_id,
                    TaskQueryStatus.REJECTED,
                    failure_code="authorization_revoked",
                )
                continue
            self._validate_context(record, start, proposed_run_id, context)

            active = await self._active_bound()
            if len(active) >= self._max_active_runs:
                continue
            if record.request.mutex_key is not None and any(
                active_record.request.mutex_key == record.request.mutex_key
                for active_record, _ in active
            ):
                continue

            reservation = await self._reserve(
                record=record,
                start=start,
                context=context,
                run_id=proposed_run_id,
                now=now,
            )
            if reservation is not None:
                reservations.append(reservation)
        return tuple(reservations)

    async def recover_bound(self, query_id: str) -> TaskRunReservation | None:
        record = await self._queue.get_by_id(query_id)
        if (
            record is None
            or record.receipt.status is not TaskQueryStatus.RUN_BOUND
            or record.receipt.run_id is None
        ):
            return None
        run_id = record.receipt.run_id
        state = await self._journal.load_run(run_id)
        checkpoint = await self._journal.load_checkpoint(run_id)
        start = await self._queue.load_run_start(query_id)
        expected_start = TaskRunStart.from_query(query_id=query_id, request=record.request)
        if state is None or checkpoint is None or start != expected_start:
            raise JournalError("bound Task Query has an incomplete Run reservation")
        context = await self._context_factory(record.authority, start, run_id)
        if context is None:
            return None
        self._validate_context(record, start, run_id, context)
        return TaskRunReservation(
            query_id=query_id,
            run_id=run_id,
            start=start,
            context=context,
        )

    async def recover_pending_bound(self) -> tuple[TaskRunReservation, ...]:
        """Return durable unfinished reservations eligible for background recovery."""

        reservations: list[TaskRunReservation] = []
        for record in await self._queue.list_run_bound():
            run_id = record.receipt.run_id
            if run_id is None:
                raise JournalError("run_bound Task Query has no run_id")
            state = await self._journal.load_run(run_id)
            if state is None:
                raise JournalError("run_bound Task Query references a missing Run")
            if state.status not in {RunStatus.QUEUED, RunStatus.RUNNING}:
                continue
            reservation = await self.recover_bound(record.receipt.query_id)
            if reservation is not None:
                reservations.append(reservation)
        return tuple(reservations)

    async def _dependencies(self, record: TaskQueryRecord) -> str:
        waiting = False
        for dependency_id in record.request.dependencies:
            dependency = await self._queue.get_by_id(dependency_id)
            if dependency is None:
                return "failed"
            if dependency.receipt.status in {TaskQueryStatus.REJECTED, TaskQueryStatus.CANCELLED}:
                return "failed"
            if dependency.receipt.status is not TaskQueryStatus.CLOSED:
                waiting = True
                continue
            run_id = dependency.receipt.run_id
            if run_id is None:
                raise JournalError("closed Task Query has no bound Run")
            result = await self._journal.load_run_result(run_id)
            if result is None:
                raise JournalError("closed Task Query has no durable RunResult")
            if result.status is not RunStatus.SUCCEEDED:
                return "failed"
        return "waiting" if waiting else "ready"

    async def _active_bound(self) -> list[tuple[TaskQueryRecord, RunState]]:
        active: list[tuple[TaskQueryRecord, RunState]] = []
        for record in await self._queue.list_run_bound():
            if record.receipt.run_id is None:
                raise JournalError("run_bound Task Query has no run_id")
            state = await self._journal.load_run(record.receipt.run_id)
            if state is None:
                raise JournalError("run_bound Task Query references a missing Run")
            if state.status in _ACTIVE_STATUSES:
                active.append((record, state))
        return active

    async def _reserve(
        self,
        *,
        record: TaskQueryRecord,
        start: TaskRunStart,
        context: ExecutionContext,
        run_id: str,
        now: str,
    ) -> TaskRunReservation | None:
        state = RunState(
            run_id=run_id,
            state_version=1,
            status=RunStatus.QUEUED,
            budget_snapshot=start.budget,
            last_durable_sequence=1,
            created_at=now,
            updated_at=now,
            policy_version=context.policy_version,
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
            policy_version=context.policy_version,
            deadline=start.deadline,
            timestamp=now,
        )
        event = EventEnvelope(
            event_id=self._event_id_factory(),
            run_id=run_id,
            sequence=1,
            occurred_at=now,
            event_type=EventType.RUN_RESERVED.value,
            payload_type="TaskRunReserved",
            durability=EventDurability.DURABLE_FACT,
            payload={
                "query_id": start.query_id,
                "run_kind": "task",
                "status": "queued",
                "start_digest": digest_json(start.to_dict()),
            },
        )
        saved = await self._queue.reserve_run(
            query_id=record.receipt.query_id,
            run_id=run_id,
            start=start,
            state=state,
            checkpoint=checkpoint,
            event=event,
            max_active_runs=self._max_active_runs,
            now=now,
        )
        if saved is None:
            return None
        actual_run_id = saved.receipt.run_id
        if actual_run_id is None:
            raise JournalError("reserved Task Query has no run_id")
        reservation_context = context
        if actual_run_id != run_id:
            recovered_context = await self._context_factory(saved.authority, start, actual_run_id)
            if recovered_context is None:
                return None
            self._validate_context(saved, start, actual_run_id, recovered_context)
            reservation_context = recovered_context
        return TaskRunReservation(
            query_id=start.query_id,
            run_id=actual_run_id,
            start=start,
            context=reservation_context,
        )

    @staticmethod
    def _validate_context(
        record: TaskQueryRecord,
        start: TaskRunStart,
        run_id: str,
        context: ExecutionContext,
    ) -> None:
        authority = record.authority
        if (
            context.run_kind != "task"
            or context.session_id is not None
            or context.task_query_id != start.query_id
            or context.run_id != run_id
            or context.principal_id != authority.principal_id
            or context.principal_kind != authority.principal_kind
            or context.authorization_subject_ref != authority.authorization_subject_ref
            or context.delegation_ref != authority.delegation_ref
            or context.tenant_id != authority.tenant_id
            or context.deadline != start.deadline
        ):
            raise ContractValidationError(
                "trusted Task ExecutionContext does not match its Query authority and reservation"
            )


__all__ = ["TaskQueryDispatcher", "TaskRunReservation", "TaskRunContextFactory"]
