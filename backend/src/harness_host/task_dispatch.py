"""Background dispatch loop wiring reserved Task Runs to Session execution.

The dispatcher owns the durable handoff from a queued Task Query to a reserved,
QUEUED Task Run.  This coordinator is the Host-side consumer of that handoff: it
asks the dispatcher for new reservations and asks ``SessionService`` to start
each reserved Run through the shared recovery binding.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext

from harness_application.sessions.service import SessionService
from harness_core.runtime.dispatch import TaskQueryDispatcher, TaskRunReservation

logger = logging.getLogger(__name__)


class TaskDispatchCoordinator:
    """Poll the Task Query dispatcher and start each newly reserved Run."""

    def __init__(
        self,
        dispatcher: TaskQueryDispatcher,
        sessions: SessionService,
        *,
        poll_interval_s: float = 0.05,
        run_scope: Callable[[TaskRunReservation], AbstractContextManager[object]] | None = None,
    ) -> None:
        if isinstance(poll_interval_s, bool) or poll_interval_s <= 0:
            raise ValueError("poll_interval_s must be a positive number")
        self._dispatcher = dispatcher
        self._sessions = sessions
        self._poll_interval_s = poll_interval_s
        self._run_scope = run_scope or (lambda _reservation: nullcontext())
        self._wake = asyncio.Event()
        self._stopping = False
        self._task: asyncio.Task[None] | None = None

    async def dispatch_once(self) -> int:
        """Reserve dispatchable Task Queries and start their reserved Runs.

        Returns how many reservations were handed to Session execution.
        """

        # A durable reservation can remain QUEUED when a temporary host scope
        # (for example process-local BYOK authorization) is unavailable. Retry
        # that same Query/Run after the scope becomes available; do not admit a
        # second Run for it.
        recoveries = await self._dispatcher.recover_pending_bound()
        reservations = await self._dispatcher.dispatch_available()
        started = 0
        for reservation in (*recoveries, *reservations):
            try:
                with self._run_scope(reservation):
                    started_run = await self._sessions.start_reserved_task_run(reservation.run_id)
            except Exception:  # noqa: BLE001 - one bad Run must not stop the loop
                logger.exception("could not start reserved Task Run %s", reservation.run_id)
                continue
            if started_run is False:
                continue
            started += 1
        return started

    async def start(self) -> None:
        """Start the background dispatch loop on the running event loop."""

        if self._task is not None and not self._task.done():
            return
        self._stopping = False
        self._wake.clear()
        self._task = asyncio.get_running_loop().create_task(
            self._serve(), name="harness-task-dispatch"
        )
        self._task.add_done_callback(self._on_exit)

    async def stop(self) -> None:
        """Stop dispatch so no new Task Run starts during shutdown."""

        self._stopping = True
        self._wake.set()
        task, self._task = self._task, None
        if task is not None:
            await task
        self._wake.clear()

    async def _serve(self) -> None:
        while not self._stopping:
            try:
                await self.dispatch_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the loop alive for the Host
                logger.exception("task dispatch iteration failed")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self._poll_interval_s)
            except TimeoutError:
                continue
            else:
                self._wake.clear()

    @staticmethod
    def _on_exit(task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error("task dispatch loop exited unexpectedly", exc_info=error)


__all__ = ["TaskDispatchCoordinator"]
