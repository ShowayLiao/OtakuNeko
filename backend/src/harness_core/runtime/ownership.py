"""Per-Run execution ownership (CONTRACTS §8.8, ADR-0022).

Every path that executes or advances a Run -- start, notification-driven
recovery, periodic scan, manual Resume, and command continuation -- must pass
through this single per-Run-ID entry point.  Holding it means the current
``asyncio`` task is the Run's unique active executor; a second task waits (or
the supervisor skips the Run) until the first releases it.

The entry point is re-entrant for the task that already holds a Run, so a
command that owns a Run may call into a Runtime path that re-validates and
resumes the same Run.
"""

from __future__ import annotations

import asyncio
from typing import Any

__all__ = ["RunExecutionLease", "RunExecutionOwnership"]


class RunExecutionLease:
    """Context manager returned by :meth:`RunExecutionOwnership.hold`."""

    __slots__ = ("_ownership", "_run_id", "_acquired")

    def __init__(self, ownership: RunExecutionOwnership, run_id: str) -> None:
        self._ownership = ownership
        self._run_id = run_id
        self._acquired = False

    async def __aenter__(self) -> RunExecutionLease:
        await self._ownership._acquire(self._run_id)
        self._acquired = True
        return self

    async def __aexit__(self, *_exc_info: object) -> None:
        if self._acquired:
            self._acquired = False
            self._ownership._release(self._run_id)


class RunExecutionOwnership:
    """Serialized execution ownership keyed by Run ID."""

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._holders: dict[str, list[Any]] = {}
        # Number of tasks currently waiting for a Run's lock. A lock is removed
        # only when it has no holder and no waiter, so we never mint a second
        # Lock object for the same Run (which would break mutual exclusion).
        self._waiters: dict[str, int] = {}

    def hold(self, run_id: str) -> RunExecutionLease:
        """Return the execution-ownership entry for ``run_id``."""

        return RunExecutionLease(self, run_id)

    def held(self, run_id: str) -> bool:
        """Whether any task currently holds execution ownership of the Run."""

        return run_id in self._holders

    def held_by_current_task(self, run_id: str) -> bool:
        """Whether the calling task is the Run's current executor."""

        holder = self._holders.get(run_id)
        return holder is not None and holder[0] is asyncio.current_task()

    async def _acquire(self, run_id: str) -> None:
        holder = self._holders.get(run_id)
        if holder is not None and holder[0] is asyncio.current_task():
            holder[1] += 1
            return
        lock = self._locks.setdefault(run_id, asyncio.Lock())
        self._waiters[run_id] = self._waiters.get(run_id, 0) + 1
        acquired = False
        try:
            await lock.acquire()
            acquired = True
        finally:
            self._leave_wait_queue(run_id)
        if not acquired:  # pragma: no cover - cancellation path re-raises
            raise RuntimeError(f"Run {run_id!r} execution ownership was not acquired")
        self._holders[run_id] = [asyncio.current_task(), 1]

    def _leave_wait_queue(self, run_id: str) -> None:
        remaining = self._waiters.get(run_id, 1) - 1
        if remaining <= 0:
            self._waiters.pop(run_id, None)
        else:
            self._waiters[run_id] = remaining

    def _release(self, run_id: str) -> None:
        holder = self._holders.get(run_id)
        if holder is None or holder[0] is not asyncio.current_task():
            raise RuntimeError(f"Run {run_id!r} execution ownership was not acquired here")
        holder[1] -= 1
        if holder[1] == 0:
            del self._holders[run_id]
            lock = self._locks.get(run_id)
            if lock is not None:
                lock.release()
            if not self._waiters.get(run_id):
                # No holder and no waiter: reclaim the per-Run lock object.
                self._locks.pop(run_id, None)
