"""P2: synchronous store work never blocks the Agent event loop.

The tests exercise the single-writer store executor directly plus the Journal
adapter seam, because the executor is infrastructure and the Journal only hides
it behind the existing async port methods.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.runtime.store_executor import (
    StoreExecutorClosed,
    StoreExecutorReentry,
    SyncStoreExecutor,
)


def test_executor_uses_one_dedicated_thread() -> None:
    async def scenario() -> list[int]:
        executor = SyncStoreExecutor("test")
        threads: list[int] = []

        async def submit(position: int) -> None:
            threads.append(await executor.run(threading.get_ident))
            assert position == len(threads) - 1

        try:
            for index in range(5):
                await submit(index)
            assert executor.thread_id is not None
            assert threads == [executor.thread_id] * 5
            assert executor.thread_id != threading.get_ident()
            return threads
        finally:
            await executor.aclose()

    threads = asyncio.run(scenario())
    assert len(threads) == 5


def test_executor_does_not_block_the_event_loop() -> None:
    async def scenario() -> int:
        executor = SyncStoreExecutor("test")
        ticks = 0
        running = True

        async def ticker() -> None:
            nonlocal ticks
            while running:
                await asyncio.sleep(0.005)
                ticks += 1

        ticker_task = asyncio.create_task(ticker())
        try:
            await executor.run(lambda: time.sleep(0.15))
            running = False
            await ticker_task
        finally:
            running = False
            await executor.aclose()
        return ticks

    # A blocking call on the loop would allow only a handful of ticks in 150 ms.
    assert asyncio.run(scenario()) >= 5


def test_cancelled_caller_does_not_abort_inflight_work() -> None:
    async def scenario() -> tuple[bool, bool, str]:
        executor = SyncStoreExecutor("test")
        started = threading.Event()
        finished = threading.Event()

        def slow_work() -> str:
            started.set()
            time.sleep(0.2)
            finished.set()
            return "durable"

        try:
            caller = asyncio.create_task(executor.run(slow_work))
            while not started.is_set():
                await asyncio.sleep(0.002)
            caller.cancel()
            with pytest.raises(asyncio.CancelledError):
                await caller
            # The worker keeps running exactly like an interrupted thread inside sqlite3.
            assert finished.is_set() is False
            await asyncio.sleep(0.3)
            assert finished.is_set() is True
            # The executor stays usable and the durable outcome can be read back.
            assert await executor.run(lambda: "recovered") == "recovered"
            return True, True, "recovered"
        finally:
            await executor.aclose()

    assert asyncio.run(scenario()) == (True, True, "recovered")


def test_executor_retries_busy_errors_only() -> None:
    async def scenario() -> int:
        executor = SyncStoreExecutor("test")
        attempts = 0

        def flaky() -> str:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise sqlite3.OperationalError("database is locked")
            return "ok"

        try:
            assert await executor.run(flaky, retry_on_busy=True) == "ok"
            assert attempts == 3

            def integrity_failure() -> None:
                raise sqlite3.IntegrityError("bad")

            def io_failure() -> None:
                raise sqlite3.OperationalError("disk I/O error")

            with pytest.raises(sqlite3.IntegrityError):
                await executor.run(integrity_failure, retry_on_busy=True)
            with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
                await executor.run(io_failure, retry_on_busy=True)
            return attempts
        finally:
            await executor.aclose()

    assert asyncio.run(scenario()) == 3


def test_executor_rejects_reentry_and_rejects_work_after_close() -> None:
    async def scenario() -> str:
        executor = SyncStoreExecutor("test")
        try:
            with pytest.raises(StoreExecutorReentry):
                await executor.run(lambda: asyncio.run(executor.run(lambda: None)))
        finally:
            await executor.aclose()
        with pytest.raises(StoreExecutorClosed):
            await executor.run(lambda: None)
        return "closed"

    assert asyncio.run(scenario()) == "closed"


def test_executor_close_racing_a_submission_still_delivers_the_item() -> None:
    """A close from another thread must never strand a submission admitted before the sentinel."""

    async def scenario() -> str:
        executor = SyncStoreExecutor("test")
        original_put = executor._queue.put_nowait
        closer: threading.Thread | None = None

        def racing_put(item: object) -> None:
            nonlocal closer
            if item is not None:
                # Simulate ``aclose`` running ``close`` on the default executor thread while
                # ``run`` is between its closed check and this enqueue.
                closer = threading.Thread(target=executor.close, name="test-close")
                closer.start()
                time.sleep(0.02)
            original_put(item)

        executor._queue.put_nowait = racing_put  # type: ignore[method-assign]
        try:
            result = await asyncio.wait_for(executor.run(lambda: "delivered"), 2.0)
        finally:
            if closer is not None:
                closer.join(5.0)
            await asyncio.wait_for(executor.aclose(), 5.0)
        return result

    assert asyncio.run(scenario()) == "delivered"


def test_journal_writes_run_off_the_event_loop(tmp_path: Path) -> None:
    journal = SQLiteRunJournal(tmp_path / "journal.db")
    try:
        observed: list[int] = []
        original = journal._sync_purge_run

        def spy(run_id: str) -> int:
            observed.append(threading.get_ident())
            return original(run_id)

        journal._sync_purge_run = spy  # type: ignore[method-assign]

        async def scenario() -> None:
            assert await journal.purge_run("missing") == 0
            assert await journal.purge_run("missing-again") == 0

        asyncio.run(scenario())
        assert len(observed) == 2
        assert observed[0] == observed[1]
        assert observed[0] != threading.get_ident()
    finally:
        journal.close()


def test_slow_store_operation_keeps_the_loop_responsive(tmp_path: Path) -> None:
    journal = SQLiteRunJournal(tmp_path / "journal.db")
    original = journal._sync_purge_run

    def slow_purge(run_id: str) -> int:
        time.sleep(0.15)
        return original(run_id)

    journal._sync_purge_run = slow_purge  # type: ignore[method-assign]

    async def scenario() -> int:
        ticks = 0
        running = True

        async def ticker() -> None:
            nonlocal ticks
            while running:
                await asyncio.sleep(0.005)
                ticks += 1

        ticker_task = asyncio.create_task(ticker())
        started = asyncio.get_running_loop().time()
        try:
            assert await journal.purge_run("missing") == 0
        finally:
            running = False
            await ticker_task
        # The store call took ~150 ms, yet the loop kept scheduling the ticker.
        assert asyncio.get_running_loop().time() - started >= 0.14
        return ticks

    try:
        # Blocking the loop for 150 ms would leave only a couple of ticks.
        assert asyncio.run(scenario()) >= 5
    finally:
        journal.close()
