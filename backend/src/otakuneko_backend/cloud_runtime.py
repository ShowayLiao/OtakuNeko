"""Cloud single-process graceful drain gate and uvicorn server wrapper."""

from __future__ import annotations

import asyncio
import signal
import threading
import time
from typing import Any

import uvicorn


class DrainGate:
    """In-process readiness and new Run admission gate used during SIGTERM drain."""

    def __init__(self) -> None:
        self._draining = threading.Event()
        self._started_at: float | None = None

    @property
    def draining(self) -> bool:
        return self._draining.is_set()

    @property
    def started_at(self) -> float | None:
        return self._started_at

    def begin(self) -> bool:
        """Enter drain once; returns False for repeated signals."""

        if self._draining.is_set():
            return False
        self._started_at = time.monotonic()
        self._draining.set()
        return True

    def reset(self) -> None:
        """Reset only for deterministic process-local tests."""

        self._started_at = None
        self._draining.clear()


class DrainAwareServer(uvicorn.Server):
    """Delay uvicorn's graceful stop until the configured drain window ends.

    The first SIGTERM/SIGINT flips readiness to draining so new Run/model task
    admissions receive 503 while existing HTTP/SSE traffic can complete. Only
    after the window does uvicorn stop accepting and close the lifecycle-owned
    PostgreSQL pools; a second signal asks uvicorn to force exit.
    """

    def __init__(
        self,
        config: uvicorn.Config,
        *,
        drain_gate: DrainGate,
        drain_seconds: float = 20.0,
    ) -> None:
        super().__init__(config)
        if drain_seconds < 0:
            raise ValueError("drain_seconds must be non-negative")
        self._drain_gate = drain_gate
        self._drain_seconds = float(drain_seconds)
        self._drain_started = False
        self._drain_timer: asyncio.TimerHandle | None = None

    def handle_exit(self, sig: int, frame: Any) -> None:
        del frame
        self._captured_signals.append(sig)
        if self._drain_started:
            # Repeated termination signal explicitly escalates out of the grace period.
            if sig == signal.SIGINT:
                self.force_exit = True
            self.should_exit = True
            return
        self._drain_started = True
        self._drain_gate.begin()
        if self._drain_seconds == 0:
            self.should_exit = True
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.should_exit = True
            return
        self._drain_timer = loop.call_later(self._drain_seconds, self._finish_drain)

    def _finish_drain(self) -> None:
        self._drain_timer = None
        self.should_exit = True
