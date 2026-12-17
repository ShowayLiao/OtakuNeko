"""Single-writer executors for the Harness SQLite stores.

The agent runs on one asyncio event loop, but SQLite is a blocking, thread-affine
C API. This module owns the boundary between the two:

* every store gets exactly one dedicated worker thread;
* a whole store operation (and therefore a whole SQLite transaction) runs inside
  one work item on that thread, never split across threads;
* the connection is created and configured on the thread that constructs the
  store and is only touched again from the worker afterwards;
* the event loop only awaits a future, so a slow fsync cannot stall unrelated
  coroutines, SSE heartbeats or other Runs.

Cancellation semantics: cancelling the awaiting coroutine cancels only the
future. The work item keeps running on the worker thread exactly like a thread
that is already inside sqlite3 cannot be interrupted; the durable outcome must
be read back from the store. This is the behaviour P2.3 requires.
"""

from __future__ import annotations

import asyncio
import queue
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar, cast

_T = TypeVar("_T")

_CLOSE_TIMEOUT_S = 30.0
_BUSY_RETRY_ATTEMPTS = 3
_BUSY_RETRY_BASE_DELAY_S = 0.01


class StoreExecutorClosed(RuntimeError):
    """Raised when work is submitted after the executor has been closed."""


class StoreExecutorReentry(RuntimeError):
    """Raised when the worker thread tries to schedule work on itself."""


def _is_retryable_busy(error: BaseException) -> bool:
    if not isinstance(error, sqlite3.OperationalError):
        return False
    message = str(error).lower()
    return "locked" in message or "busy" in message


@dataclass(slots=True)
class _WorkItem:
    callback: Callable[[], object]
    loop: asyncio.AbstractEventLoop
    future: asyncio.Future[object]
    retry_on_busy: bool


class SyncStoreExecutor:
    """Run synchronous store callbacks on one dedicated thread."""

    def __init__(self, name: str, *, max_pending: int = 256, retry_on_busy: bool = False) -> None:
        self._name = name
        self._max_pending = max(1, max_pending)
        self._retry_on_busy = retry_on_busy
        self._queue: queue.Queue[_WorkItem | None] = queue.Queue()
        self._closed = threading.Event()
        # Serializes "admit one work item" against "enqueue the stop sentinel". Without it a
        # caller from another thread (``aclose`` runs ``close`` on the default executor) can
        # insert the sentinel between the closed check and the enqueue, so the item is queued
        # behind the sentinel, the worker exits and the caller awaits a future forever.
        self._submit_lock = threading.Lock()
        self._thread = threading.Thread(target=self._serve, name=f"{name}-store", daemon=True)
        self._thread.start()

    @property
    def thread_id(self) -> int | None:
        return self._thread.ident

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    async def run(self, callback: Callable[[], _T], *, retry_on_busy: bool = False) -> _T:
        """Execute ``callback`` on the store thread and return its result.

        ``retry_on_busy`` retries the whole callback a bounded number of times
        when SQLite reports a busy/locked database. The retry re-runs the entire
        transaction, so a partially rolled back attempt is never reused.
        """

        if self._closed.is_set():
            raise StoreExecutorClosed(f"{self._name} store executor is closed")
        if threading.get_ident() == self._thread.ident:
            raise StoreExecutorReentry(
                f"{self._name} store executor cannot be re-entered from its worker"
            )
        while self._queue.qsize() >= self._max_pending:
            # Backpressure without blocking the event loop.
            await asyncio.sleep(0)
        loop = asyncio.get_running_loop()
        future: asyncio.Future[object] = loop.create_future()
        item = _WorkItem(
            callback=callback,
            loop=loop,
            future=future,
            retry_on_busy=retry_on_busy,
        )
        with self._submit_lock:
            if self._closed.is_set():
                raise StoreExecutorClosed(f"{self._name} store executor is closed")
            self._queue.put_nowait(item)
        return await future  # type: ignore[return-value]

    async def aclose(self) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        await asyncio.get_running_loop().run_in_executor(None, self.close)

    def close(self) -> None:
        """Drain queued work, stop the worker and join it."""

        with self._submit_lock:
            self._closed.set()
            if self._thread.is_alive():
                # Every item admitted under the same lock is already ahead of this sentinel,
                # so the worker drains it before observing the stop request.
                self._queue.put_nowait(None)
        if self._thread.is_alive():
            self._thread.join(timeout=_CLOSE_TIMEOUT_S)
            if self._thread.is_alive():
                raise TimeoutError(f"{self._name} store executor did not stop in time")

    def _serve(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            try:
                result = self._run_item(item)
            except BaseException as error:  # noqa: BLE001 - forwarded to the caller
                _deliver(item.loop, _deliver_error, item, error)
            else:
                _deliver(item.loop, _deliver_result, item, result)

    def _run_item(self, item: _WorkItem) -> object:
        retry = item.retry_on_busy or self._retry_on_busy
        attempts = _BUSY_RETRY_ATTEMPTS if retry else 1
        for attempt in range(attempts):
            try:
                return item.callback()
            except BaseException as error:
                if attempt + 1 >= attempts or not _is_retryable_busy(error):
                    raise
                time.sleep(_BUSY_RETRY_BASE_DELAY_S * (attempt + 1))
        raise AssertionError("unreachable")


def _deliver(
    loop: asyncio.AbstractEventLoop,
    callback: Callable[[_WorkItem, object], None],
    item: _WorkItem,
    value: object,
) -> None:
    if loop.is_closed():
        return
    try:
        loop.call_soon_threadsafe(callback, item, value)
    except RuntimeError:
        # The owning loop was closed between the check and the call (shutdown);
        # the caller is gone, so there is nobody to notify.
        return


def _deliver_result(item: _WorkItem, result: object) -> None:
    if not item.future.done():
        item.future.set_result(result)


def _deliver_error(item: _WorkItem, error: object) -> None:
    if not item.future.done():
        item.future.set_exception(cast(BaseException, error))
