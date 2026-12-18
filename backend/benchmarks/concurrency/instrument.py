"""Measurement instrumentation for the multi-run concurrency benchmark.

All instrumentation lives in this package and is attached to *instances* created by
the harness (production code is never modified):

* ``InstrumentedConnection`` / ``_CountingCursor`` proxy a single ``sqlite3.Connection``
  so we can count statements, rows fetched, BEGIN IMMEDIATE / COMMIT / ROLLBACK and
  per-transaction wall time for the journal and transcript connections separately.
* ``instrument_method`` wraps an instance method (``journal.commit``, ``service.list_runs``
  ...) and records call duration + the DB-counter deltas caused by that call.
* ``LoopLagSampler`` samples event-loop scheduling drift (``loop.time()`` drift of a
  ``sleep``) and peak RSS while a cell runs.
* RSS/CPU come from ``time.process_time`` and the Windows PSAPI (no third-party deps).
"""

from __future__ import annotations

import asyncio
import ctypes
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Callable

_READ_PREFIXES = ("SELECT", "PRAGMA", "WITH")
_WRITE_PREFIXES = ("INSERT", "UPDATE", "DELETE", "REPLACE")


def _classify(sql: str) -> str:
    head = sql.lstrip().split(" ", 1)[0].upper()
    if head in _WRITE_PREFIXES:
        return "write"
    if head in _READ_PREFIXES:
        return "read"
    if head == "BEGIN":
        return "begin"
    if head == "COMMIT" or head == "END":
        return "commit"
    if head == "ROLLBACK":
        return "rollback"
    return "other"


@dataclass
class TxnRecord:
    label: str
    duration_ms: float
    statements: int
    rows: int
    writes: int


@dataclass
class MethodRecord:
    bucket: str
    duration_ms: float
    statements: int
    reads: int
    writes: int
    rows: int
    txns: int


class Recorder:
    """Process-local counters shared by every instrumented connection/method."""

    def __init__(self) -> None:
        self.statements = 0
        self.reads = 0
        self.writes = 0
        self.rows_fetched = 0
        self.begin_immediate = 0
        self.txn_commits = 0
        self.txn_rollbacks = 0
        self.commit_without_txn = 0
        self.txns: list[TxnRecord] = []
        self.statements_by_label: dict[str, int] = {}
        self.methods: dict[str, list[MethodRecord]] = {}
        self.committed_at: dict[tuple[str, int], float] = {}
        self.loop_lag_ms: list[float] = []
        self.errors: list[str] = []
        self._open: dict[str, dict[str, float]] = {}

    # -- statement / row accounting -------------------------------------------------
    def statement(self, label: str, sql: str) -> None:
        self.statements += 1
        self.statements_by_label[label] = self.statements_by_label.get(label, 0) + 1
        kind = _classify(sql)
        if kind == "write":
            self.writes += 1
        elif kind == "read":
            self.reads += 1
        txn = self._open.get(label)
        if txn is not None:
            txn["statements"] += 1
            if kind == "write":
                txn["writes"] += 1

    def add_rows(self, label: str, count: int) -> None:
        self.rows_fetched += count
        txn = self._open.get(label)
        if txn is not None:
            txn["rows"] += count

    def begin(self, label: str, sql: str) -> None:
        if sql.lstrip().upper().startswith("BEGIN IMMEDIATE"):
            self.begin_immediate += 1
        self._open[label] = {
            "start": time.perf_counter(),
            "statements": 0,
            "rows": 0,
            "writes": 0,
        }

    def finish_txn(self, label: str, committed: bool) -> None:
        txn = self._open.pop(label, None)
        if txn is None:
            if committed:
                self.commit_without_txn += 1
            return
        duration_ms = (time.perf_counter() - txn["start"]) * 1000.0
        self.txns.append(
            TxnRecord(
                label=label,
                duration_ms=duration_ms,
                statements=int(txn["statements"]),
                rows=int(txn["rows"]),
                writes=int(txn["writes"]),
            )
        )
        if committed:
            self.txn_commits += 1
        else:
            self.txn_rollbacks += 1

    # -- method accounting ----------------------------------------------------------
    def counters(self) -> tuple[int, int, int, int, int, int]:
        return (
            self.statements,
            self.reads,
            self.writes,
            self.rows_fetched,
            self.begin_immediate,
            self.txn_commits,
        )

    def record_method(
        self,
        bucket: str,
        *,
        started: float,
        before: tuple[int, int, int, int, int, int],
    ) -> None:
        after = self.counters()
        self.methods.setdefault(bucket, []).append(
            MethodRecord(
                bucket=bucket,
                duration_ms=(time.perf_counter() - started) * 1000.0,
                statements=after[0] - before[0],
                reads=after[1] - before[1],
                writes=after[2] - before[2],
                rows=after[3] - before[3],
                txns=after[5] - before[5],
            )
        )


class _CountingCursor:
    def __init__(self, cursor: sqlite3.Cursor, recorder: Recorder, label: str) -> None:
        self._cursor = cursor
        self._recorder = recorder
        self._label = label

    def fetchone(self):
        row = self._cursor.fetchone()
        if row is not None:
            self._recorder.add_rows(self._label, 1)
        return row

    def fetchall(self):
        rows = self._cursor.fetchall()
        self._recorder.add_rows(self._label, len(rows))
        return rows

    def fetchmany(self, size: int = 1):
        rows = self._cursor.fetchmany(size)
        self._recorder.add_rows(self._label, len(rows))
        return rows

    def __iter__(self):
        return self

    def __next__(self):
        row = next(self._cursor)
        self._recorder.add_rows(self._label, 1)
        return row

    def __getattr__(self, name: str):
        return getattr(self._cursor, name)

    def close(self) -> None:
        self._cursor.close()


class InstrumentedConnection:
    """Delegating proxy for one ``sqlite3.Connection`` (harness-local instrumentation)."""

    def __init__(self, connection: sqlite3.Connection, recorder: Recorder, label: str) -> None:
        object.__setattr__(self, "_connection", connection)
        object.__setattr__(self, "_recorder", recorder)
        object.__setattr__(self, "_label", label)

    @property
    def row_factory(self):
        return self._connection.row_factory

    @row_factory.setter
    def row_factory(self, value) -> None:
        self._connection.row_factory = value

    @property
    def in_transaction(self) -> bool:
        return self._connection.in_transaction

    def execute(self, sql: str, parameters=()):  # noqa: ANN001 - mirrors sqlite3 API
        self._recorder.statement(self._label, sql)
        head = sql.lstrip().split(" ", 1)[0].upper()
        if head == "BEGIN":
            self._recorder.begin(self._label, sql)
        if parameters:
            cursor = self._connection.execute(sql, parameters)
        else:
            cursor = self._connection.execute(sql)
        return _CountingCursor(cursor, self._recorder, self._label)

    def executemany(self, sql: str, seq_of_parameters):  # noqa: ANN001
        self._recorder.statement(self._label, sql)
        return self._connection.executemany(sql, seq_of_parameters)

    def commit(self) -> None:
        self._connection.commit()
        self._recorder.finish_txn(self._label, committed=True)

    def rollback(self) -> None:
        self._connection.rollback()
        self._recorder.finish_txn(self._label, committed=False)

    def close(self) -> None:
        self._connection.close()

    def __getattr__(self, name: str):
        return getattr(self._connection, name)


def instrument_method(
    target: Any,
    name: str,
    recorder: Recorder,
    bucket: str,
    *,
    on_result: Callable[[Any], None] | None = None,
) -> Callable[[], None]:
    """Replace ``target.name`` with an async timing wrapper; returns an undo function."""

    original = getattr(target, name)

    async def wrapper(*args, **kwargs):
        before = recorder.counters()
        started = time.perf_counter()
        try:
            result = await original(*args, **kwargs)
        finally:
            recorder.record_method(bucket, started=started, before=before)
        if on_result is not None:
            on_result(result)
        return result

    setattr(target, name, wrapper)
    return lambda: setattr(target, name, original)


def instrument_commit(recorder: Recorder, commit_method) -> Callable[[], None]:
    """Wrap ``journal.commit`` to time it and remember committed event timestamps."""

    async def wrapper(commit):
        before = recorder.counters()
        started = time.perf_counter()
        try:
            result = await commit_method(commit)
        finally:
            recorder.record_method("journal.commit", started=started, before=before)
        finished = time.perf_counter()
        for event in getattr(commit, "events", ()):
            recorder.committed_at[(commit.run_id, int(event.sequence))] = finished
        return result

    return wrapper


# --------------------------------------------------------------------------- loop sampler


class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _read_memory_counters() -> tuple[int | None, int | None]:
    try:  # Windows only; the benchmark host is Windows.
        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        handle = kernel32.GetCurrentProcess()
        if not psapi.GetProcessMemoryInfo(
            handle, ctypes.byref(counters), counters.cb
        ):
            return None, None
        return int(counters.WorkingSetSize), int(counters.PeakWorkingSetSize)
    except Exception:  # pragma: no cover - non-Windows fallback
        return None, None


class LoopLagSampler:
    """Samples event-loop scheduling drift for the duration of one measured cell."""

    def __init__(self, recorder: Recorder, *, interval_s: float = 0.01) -> None:
        self._recorder = recorder
        self._interval_s = interval_s
        self._task: asyncio.Task[None] | None = None
        self._iteration = 0
        self.peak_rss_bytes: int | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        interval = self._interval_s
        while True:
            started = loop.time()
            await asyncio.sleep(interval)
            drift_ms = (loop.time() - started - interval) * 1000.0
            self._recorder.loop_lag_ms.append(max(0.0, drift_ms))
            self._iteration += 1
            if self._iteration % 20 == 0:
                _, peak = _read_memory_counters()
                if peak is not None:
                    self.peak_rss_bytes = max(self.peak_rss_bytes or 0, peak)


def snapshot_rss() -> dict[str, int | None]:
    rss, peak = _read_memory_counters()
    return {"rss_bytes": rss, "peak_rss_bytes": peak}


def process_cpu_seconds() -> float:
    return time.process_time()
