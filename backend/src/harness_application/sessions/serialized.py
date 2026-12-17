"""Serialize every access to the shared SQLite transcript connection.

The transcript store has one writer thread (``SyncStoreExecutor``) but also keeps
synchronous read/write call sites on the event-loop thread (session creation,
context-projection index/summary persistence, title jobs). A single sqlite3
connection cannot be used from two threads at once and multi-statement
transactions must not interleave, so every method that touches the connection
holds this re-entrant lock for its whole body.

This keeps the durability semantics unchanged (whole transaction inside one
critical section) at the cost of a bounded wait when a loop-thread read lands
while the writer thread is committing. The reads are sub-millisecond; the
longer fsync cost stays off the loop.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable
from typing import Any, cast


def serialized[T](method: Callable[..., T]) -> Callable[..., T]:
    """Hold ``self._lock`` (an ``RLock``) for the whole method body."""

    @functools.wraps(method)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> T:
        with self._lock:
            return method(self, *args, **kwargs)

    return cast(Callable[..., T], wrapper)


def new_lock() -> threading.RLock:
    return threading.RLock()


__all__ = ["new_lock", "serialized"]
