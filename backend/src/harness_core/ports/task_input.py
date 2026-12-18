"""Trusted resolver for versioned inputs referenced by accepted Task Runs."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.task_query import TaskRunStart


@runtime_checkable
class TaskInputReader(Protocol):
    """Resolve the accepted reference; returned text is untrusted model input only."""

    async def resolve_task_input(
        self,
        start: TaskRunStart,
        *,
        context: ExecutionContext,
    ) -> str | None: ...


__all__ = ["TaskInputReader"]
