"""Cloud-only in-process rate limiting, run concurrency guards, and TTL helpers."""

from __future__ import annotations

import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

DEFAULT_CLOUD_BUCKETS: dict[str, int] = {
    "auth_ip": 30,
    "auth_account": 10,
    "trial_redeem": 10,
    "agent_byok": 20,
    "agent_trial": 6,
    "external_sync_user": 60,
    "external_sync_global": 120,
    "business_crud": 120,
}


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    allowed: bool
    retry_after_seconds: int = 0
    remaining: int = 0


class RateLimiter:
    """Thread-safe sliding-window limiter used only when Cloud policy enables it."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        window_seconds: float = 60.0,
    ) -> None:
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self._clock = clock
        self._window = window_seconds
        self._events: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, bucket: str, key: str, *, limit: int) -> RateLimitDecision:
        """Consume one slot if available; never consume a rejected request."""

        if limit <= 0:
            return RateLimitDecision(False, max(1, math.ceil(self._window)), 0)
        now = self._clock()
        cutoff = now - self._window
        with self._lock:
            events = self._events[(bucket, key)]
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= limit:
                retry = max(1, math.ceil((events[0] + self._window) - now))
                return RateLimitDecision(False, retry, 0)
            events.append(now)
            remaining = max(0, limit - len(events))
            return RateLimitDecision(True, 0, remaining)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


@dataclass(frozen=True, slots=True)
class ConcurrencyLease:
    lease_id: int
    user_id: str


class CloudConcurrencyExceeded(Exception):
    """Safe 429-compatible rejection; no Run is created on denial."""

    code = "rate_limited"

    def __init__(self, reason: str, *, retry_after_seconds: int = 1) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after_seconds = retry_after_seconds


class RunConcurrencyGuard:
    """Process-local precise active-Run counting with try/finally release."""

    def __init__(
        self,
        *,
        max_per_user: int | None,
        max_global: int | None,
        clock: Callable[[], float] = time.monotonic,
        lease_ttl_seconds: float = 6 * 60 * 60,
    ) -> None:
        for value in (max_per_user, max_global):
            if value is not None and value <= 0:
                raise ValueError("concurrency limits must be positive")
        if lease_ttl_seconds <= 0:
            raise ValueError("lease_ttl_seconds must be positive")
        self._max_per_user = max_per_user
        self._max_global = max_global
        self._ttl = lease_ttl_seconds
        self._clock = clock
        self._leases: dict[int, tuple[str, float]] = {}
        self._by_user: dict[str, set[int]] = defaultdict(set)
        self._by_run: dict[str, ConcurrencyLease] = {}
        self._next_id = 1
        self._lock = threading.Lock()

    @property
    def active_count(self) -> int:
        with self._lock:
            self._prune_locked()
            return len(self._leases)

    def active_for_user(self, user_id: str) -> int:
        with self._lock:
            self._prune_locked()
            return len(self._by_user.get(user_id, ()))

    def _prune_locked(self) -> None:
        now = self._clock()
        stale = [
            lease_id for lease_id, (_, expires_at) in self._leases.items() if expires_at <= now
        ]
        for lease_id in stale:
            self._release_locked(lease_id)

    def _release_locked(self, lease_id: int) -> None:
        lease = self._leases.pop(lease_id, None)
        if lease is None:
            return
        user_id, _ = lease
        user_leases = self._by_user.get(user_id)
        if user_leases is None:
            return
        user_leases.discard(lease_id)
        if not user_leases:
            self._by_user.pop(user_id, None)
        for run_id, bound in list(self._by_run.items()):
            if bound.lease_id == lease_id:
                self._by_run.pop(run_id, None)

    def acquire(self, user_id: str) -> ConcurrencyLease:
        if not user_id:
            raise ValueError("user_id is required")
        with self._lock:
            self._prune_locked()
            if self._max_global is not None and len(self._leases) >= self._max_global:
                raise CloudConcurrencyExceeded("global_limit")
            if (
                self._max_per_user is not None
                and len(self._by_user.get(user_id, ())) >= self._max_per_user
            ):
                raise CloudConcurrencyExceeded("per_user_limit")
            lease_id = self._next_id
            self._next_id += 1
            self._leases[lease_id] = (user_id, self._clock() + self._ttl)
            self._by_user[user_id].add(lease_id)
            return ConcurrencyLease(lease_id, user_id)

    def bind_run(self, run_id: str, lease: ConcurrencyLease) -> None:
        with self._lock:
            current = self._leases.get(lease.lease_id)
            if current is None or current[0] != lease.user_id:
                return
            self._by_run[run_id] = lease

    def release_run(self, run_id: str) -> None:
        with self._lock:
            bound = self._by_run.pop(run_id, None)
            if bound is not None:
                self._release_locked(bound.lease_id)

    def reconcile_user_runs(
        self, user_id: str, active_run_ids: set[str] | frozenset[str]
    ) -> int:
        """Release one user's run-bound leases whose runs are no longer active."""

        released = 0
        with self._lock:
            stale_runs = [
                run_id
                for run_id, bound in self._by_run.items()
                if bound.user_id == user_id and run_id not in active_run_ids
            ]
            for run_id in stale_runs:
                bound = self._by_run.pop(run_id, None)
                if bound is not None:
                    self._release_locked(bound.lease_id)
                    released += 1
        return released

    def reconcile_active_runs(self, active_run_ids: set[str] | frozenset[str]) -> int:
        """Release any run-bound leases whose runs are no longer active."""

        released = 0
        with self._lock:
            stale_runs = [run_id for run_id in self._by_run if run_id not in active_run_ids]
            for run_id in stale_runs:
                bound = self._by_run.pop(run_id, None)
                if bound is not None:
                    self._release_locked(bound.lease_id)
                    released += 1
        return released

    def release(self, lease: ConcurrencyLease) -> None:
        with self._lock:
            current = self._leases.get(lease.lease_id)
            if current is not None and current[0] == lease.user_id:
                self._release_locked(lease.lease_id)

    @contextmanager
    def hold(self, user_id: str) -> Iterator[ConcurrencyLease]:
        lease = self.acquire(user_id)
        try:
            yield lease
        finally:
            self.release(lease)


def _as_utc(value: datetime | str) -> datetime:
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        parsed = value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def conversation_expired(last_active: datetime | str, now: datetime, retention_days: int) -> bool:
    """Rolling read-time TTL: 0 disables expiry; boundary is inclusive."""

    if retention_days <= 0:
        return False
    cutoff = now.astimezone(UTC) - timedelta(days=retention_days)
    return _as_utc(last_active) <= cutoff


def retention_cutoff(now: datetime, retention_days: int) -> datetime | None:
    if retention_days <= 0:
        return None
    return now.astimezone(UTC) - timedelta(days=retention_days)


def safe_error_retry_after(error: Any) -> int:
    value = getattr(error, "retry_after_seconds", 1)
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return 1
