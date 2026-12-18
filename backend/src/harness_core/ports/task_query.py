"""Persistence boundary for accepted, scoped Task Queries."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.events import EventEnvelope
from harness_core.contracts.execution import RunState
from harness_core.contracts.task_query import (
    TaskQueryKey,
    TaskQueryRecord,
    TaskQueryStatus,
    TaskRunStart,
)
from harness_core.state.checkpoint import RunCheckpoint


@runtime_checkable
class TaskQueryPort(Protocol):
    async def accept(
        self,
        record: TaskQueryRecord,
        *,
        queue_capacity: int = 100,
    ) -> TaskQueryRecord: ...

    async def get_by_submission(self, scope_key: TaskQueryKey) -> TaskQueryRecord | None: ...

    async def get_by_id(self, query_id: str) -> TaskQueryRecord | None: ...


@runtime_checkable
class TaskQueryQueuePort(TaskQueryPort, Protocol):
    async def list_dispatch_candidates(self) -> tuple[TaskQueryRecord, ...]: ...

    async def list_run_bound(self) -> tuple[TaskQueryRecord, ...]: ...

    async def load_run_start(self, query_id: str) -> TaskRunStart | None: ...

    async def update_status(
        self,
        query_id: str,
        status: TaskQueryStatus,
        *,
        failure_code: str | None = None,
    ) -> TaskQueryRecord: ...

    async def reserve_run(
        self,
        *,
        query_id: str,
        run_id: str,
        start: TaskRunStart,
        state: RunState,
        checkpoint: RunCheckpoint,
        event: EventEnvelope,
        max_active_runs: int,
        now: str,
    ) -> TaskQueryRecord | None: ...


__all__ = ["TaskQueryPort", "TaskQueryQueuePort"]
