"""Host-side Run admission policy: simultaneous Run limits and structured rejection.

This module is intentionally small and framework-free. It counts admitted,
non-terminal Runs and enforces Host concurrency limits. It never queues,
schedules or preempts: when a limit is reached it raises
:class:`RunCapacityExceeded`, and the HTTP / Control API surface turns that into
an explicit structured response instead of an unbounded wait.

All limits are *simultaneous* bounds. They are never cumulative per-Run call
budgets (those live in ``RunBudget``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal

RunKind = Literal["interactive", "background"]


class RunCapacityExceeded(Exception):
    """Raised when admitting a Run would exceed a Host concurrency limit."""

    code = "run_capacity_exceeded"

    def __init__(self, *, capacity: str, limit: int, active: int) -> None:
        super().__init__(f"{capacity} concurrency limit {limit} reached (active={active})")
        self.capacity = capacity
        self.limit = limit
        self.active = active

    def to_body(self) -> dict[str, int | str]:
        return {
            "code": self.code,
            "capacity": self.capacity,
            "limit": self.limit,
            "active": self.active,
        }


@dataclass(frozen=True, slots=True)
class RunCapacitySnapshot:
    interactive: int
    background: int
    max_active_root_runs: int | None
    max_active_interactive_runs: int | None
    max_active_background_runs: int | None

    @property
    def total(self) -> int:
        return self.interactive + self.background

    def to_dict(self) -> dict[str, int | None]:
        return {
            "interactive": self.interactive,
            "background": self.background,
            "total": self.total,
            "max_active_root_runs": self.max_active_root_runs,
            "max_active_interactive_runs": self.max_active_interactive_runs,
            "max_active_background_runs": self.max_active_background_runs,
        }


def _validated(name: str, value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer or None")
    return value


class RunAdmissionController:
    """Counts admitted non-terminal Runs and enforces Host concurrency limits."""

    def __init__(
        self,
        *,
        max_active_root_runs: int | None = None,
        max_active_interactive_runs: int | None = None,
        max_active_background_runs: int | None = None,
    ) -> None:
        self._max_root = _validated("max_active_root_runs", max_active_root_runs)
        self._max_interactive = _validated(
            "max_active_interactive_runs", max_active_interactive_runs
        )
        self._max_background = _validated("max_active_background_runs", max_active_background_runs)
        self._interactive = 0
        self._background = 0

    @property
    def total(self) -> int:
        return self._interactive + self._background

    def check(self, kind: RunKind) -> None:
        """Raise when ``kind`` cannot be admitted right now; never mutates."""

        if kind == "interactive":
            if self._max_interactive is not None and self._interactive >= self._max_interactive:
                raise RunCapacityExceeded(
                    capacity="interactive",
                    limit=self._max_interactive,
                    active=self._interactive,
                )
        elif self._max_background is not None and self._background >= self._max_background:
            raise RunCapacityExceeded(
                capacity="background",
                limit=self._max_background,
                active=self._background,
            )
        if self._max_root is not None and self.total >= self._max_root:
            raise RunCapacityExceeded(capacity="root", limit=self._max_root, active=self.total)

    def reserve(self, kind: RunKind) -> None:
        """Atomically check and count one admitted Run (single-threaded loop)."""

        self.check(kind)
        if kind == "interactive":
            self._interactive += 1
        else:
            self._background += 1

    def release(self, kind: RunKind) -> None:
        if kind == "interactive":
            self._interactive = max(self._interactive - 1, 0)
        else:
            self._background = max(self._background - 1, 0)

    @asynccontextmanager
    async def admit(self, kind: RunKind) -> AsyncIterator[None]:
        self.reserve(kind)
        try:
            yield
        finally:
            self.release(kind)

    def snapshot(self) -> RunCapacitySnapshot:
        return RunCapacitySnapshot(
            interactive=self._interactive,
            background=self._background,
            max_active_root_runs=self._max_root,
            max_active_interactive_runs=self._max_interactive,
            max_active_background_runs=self._max_background,
        )


__all__ = [
    "RunAdmissionController",
    "RunCapacityExceeded",
    "RunCapacitySnapshot",
    "RunKind",
]
