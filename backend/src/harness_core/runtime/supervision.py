"""Host supervision of accepted-but-unfinished Runs (CONTRACTS §8.8, ADR-0022).

The supervisor is a Host-level control loop, not a second Run state machine:
it enumerates durable unfinished work, explains or dispatches recovery through
the Runtime's serialized per-Run execution-ownership entry point, and records
bounded automatic-recovery attempts so a restart cannot reset the budget.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from harness_core.contracts.codec import digest_json
from harness_core.contracts.execution import TERMINAL_RUN_STATUSES, RunState, RunStatus
from harness_core.contracts.recovery import (
    RecoveryAttempt,
    RecoveryTrigger,
    WaitBinding,
    WaitingReason,
    wait_binding,
)
from harness_core.ports.admission import AdmissionPhase, AdmissionState
from harness_core.ports.recovery import JournalLease, RunRecoveryStorePort
from harness_core.runtime.ownership import RunExecutionOwnership
from harness_core.runtime.recovery import RecoveryPolicy

__all__ = [
    "RecoveryDecision",
    "RunSupervisor",
    "SupervisionAction",
    "SupervisionHealth",
    "SupervisionLimits",
]

logger = logging.getLogger(__name__)

RecoverCallback = Callable[[str, RecoveryPolicy | None], Awaitable[bool]]
ResolveAdmissionCallback = Callable[[str], Awaitable[str | None]]
AdvanceAdmissionCallback = Callable[[str], Awaitable[bool]]

_ACTIVE_STATUSES = frozenset({RunStatus.RUNNING, RunStatus.INTERRUPTED, RunStatus.RECOVERING})
# An abandon may be recorded but not committed before the process exits; retrying
# it is safe because the Runtime's abandon path is idempotent for a non-terminal Run.
_RETRY_ABANDON_CODES = frozenset({"abandon_dispatched", "recovery_attempts_exhausted"})


def _limit_binding(state: RunState) -> WaitBinding:
    """Bind an unadvanceable Run to the operator-attention recovery trigger."""

    return WaitBinding(
        reason=WaitingReason.RECOVERY_LIMIT,
        related_ref=state.pending_invocation_ref,
        trigger=RecoveryTrigger.OPERATOR_ATTENTION,
    )


class SupervisionAction(StrEnum):
    """What supervision decided for one durable Run."""

    SKIP = "skip"
    WAIT = "wait"
    RECOVER = "recover"
    ABANDON = "abandon"


@dataclass(frozen=True, slots=True)
class SupervisionHealth:
    """Operator/deployment-visible supervision health."""

    healthy: bool
    reason: str
    run_id: str | None = None
    detail: str | None = None
    updated_at: str = ""


@dataclass(frozen=True, slots=True)
class RecoveryDecision:
    """One supervision decision, useful for tests and diagnostics."""

    run_id: str
    action: SupervisionAction
    reason: str
    wait: WaitBinding | None = None
    attempts: int = 0


@dataclass(frozen=True, slots=True)
class SupervisionLimits:
    """Versioned, bounded supervision policy."""

    policy_version: str = "supervision-v1"
    scan_interval_seconds: float = 2.0
    max_journal_backoff_seconds: float = 60.0
    max_recovery_attempts: int = 3
    max_recoveries_per_scan: int = 1
    max_runs_per_scan: int = 32
    stuck_executor_timeout_seconds: float = 600.0
    lease_ttl_seconds: float = 30.0

    def __post_init__(self) -> None:
        if not self.policy_version:
            raise ValueError("policy_version must not be empty")
        if self.scan_interval_seconds <= 0:
            raise ValueError("scan_interval_seconds must be positive")
        if self.max_journal_backoff_seconds < self.scan_interval_seconds:
            raise ValueError("max_journal_backoff_seconds must cover scan_interval_seconds")
        if self.max_recovery_attempts < 1:
            raise ValueError("max_recovery_attempts must be at least one")
        if self.max_recoveries_per_scan < 1:
            raise ValueError("max_recoveries_per_scan must be at least one")
        if self.max_runs_per_scan < 1:
            raise ValueError("max_runs_per_scan must be at least one")
        if self.stuck_executor_timeout_seconds <= 0:
            raise ValueError("stuck_executor_timeout_seconds must be positive")
        if self.lease_ttl_seconds <= 0:
            raise ValueError("lease_ttl_seconds must be positive")


def _default_owner_id() -> str:
    return f"host-{os.getpid()}-{uuid.uuid4().hex[:12]}"


class RunSupervisor:
    """Startup scan plus bounded periodic recovery of unfinished Runs."""

    def __init__(
        self,
        *,
        store: RunRecoveryStorePort,
        ownership: RunExecutionOwnership,
        recover: RecoverCallback,
        resolve_admission: ResolveAdmissionCallback | None = None,
        advance_admission: AdvanceAdmissionCallback | None = None,
        limits: SupervisionLimits | None = None,
        owner_id: str | None = None,
        clock: Callable[[], str] | None = None,
        wall_clock: Callable[[], float] | None = None,
        monotonic: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._store = store
        self._ownership = ownership
        self._recover = recover
        self._resolve_admission = resolve_admission
        self._advance_admission = advance_admission
        self._limits = limits or SupervisionLimits()
        self._owner_id = owner_id or _default_owner_id()
        self._clock = clock or (lambda: datetime.now(UTC).isoformat())
        self._wall = wall_clock or time.time
        self._monotonic = monotonic or time.monotonic
        self._sleep = sleep or asyncio.sleep
        self._lease: JournalLease | None = None
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._last_exit_run_id: str | None = None
        self._health = SupervisionHealth(healthy=True, reason="starting", updated_at=self._clock())
        self._degraded = False
        self._backoff = 0.0
        self._blocked_since: dict[str, float] = {}
        self._cursor = 0
        self._admission_cursor = 0
        self._recoveries = 0
        self._closing = False

    @property
    def health(self) -> SupervisionHealth:
        return self._health

    @property
    def lease(self) -> JournalLease | None:
        return self._lease

    def health_snapshot(self) -> Mapping[str, object]:
        health = self._health
        lease = self._lease
        return {
            "healthy": health.healthy,
            "reason": health.reason,
            "run_id": health.run_id,
            "detail": health.detail,
            "updated_at": health.updated_at,
            "owner_id": self._owner_id,
            "lease_expires_at": lease.expires_at if lease is not None else None,
            "last_exit_run_id": self._last_exit_run_id,
        }

    async def acquire_execution_ownership(self) -> bool:
        """Take the Journal-wide supervision lease if it is free or expired."""

        if self._closing:
            return False
        now = self._wall()
        try:
            lease = await self._store.claim_journal_lease(
                self._owner_id,
                now=now,
                expires_at=now + self._limits.lease_ttl_seconds,
            )
        except Exception as error:  # noqa: BLE001 - Journal availability is a policy input
            self._journal_failure(error)
            return False
        if lease is None:
            self._mark_unhealthy("execution_ownership_unavailable")
            return False
        self._lease = lease
        return True

    def execution_right_held(self) -> bool:
        """Whether this Host may still start new Run execution.

        The Journal lease is time-bounded: another Host may claim it once it
        expires, even before this process has run its next scan.  Local
        execution therefore requires an unexpired lease, not merely a cached
        lease object.
        """

        lease = self._lease
        return lease is not None and not self._closing and lease.expires_at > self._wall()

    async def startup_scan(self) -> tuple[RecoveryDecision, ...]:
        """Recover what the previous process left behind, once."""

        return await self.scan_once()

    async def scan_once(self) -> tuple[RecoveryDecision, ...]:
        """One bounded scan over unfinished Runs and admissions."""

        if self._closing:
            return ()
        if not await self._ensure_lease():
            return ()
        self._degraded = False
        self._recoveries = 0
        try:
            runs = await self._store.list_unfinished_runs()
            admissions = await self._store.list_unfinished_admissions()
        except Exception as error:  # noqa: BLE001 - Journal availability is a policy input
            self._journal_failure(error)
            return ()
        self._backoff = 0.0
        decisions: list[RecoveryDecision] = []
        batch = self._rotate_admissions(admissions)
        await self._settle_admissions(batch)
        await self._advance_admissions(batch)
        ordered = sorted(runs, key=lambda state: (state.updated_at, state.run_id))
        if ordered:
            offset = self._cursor % len(ordered)
            ordered = ordered[offset:] + ordered[:offset]
            self._cursor = (offset + 1) % len(ordered)
        pending_children: dict[str, list[RunState]] = {}
        for child in runs:
            if child.run_kind == "child" and child.parent_run_id is not None:
                pending_children.setdefault(child.parent_run_id, []).append(child)
        unfinished_ids = {state.run_id for state in runs}
        for state in ordered[: self._limits.max_runs_per_scan]:
            decision = self._plan(
                state,
                pending_children=pending_children,
                unfinished_ids=unfinished_ids,
            )
            if decision.action is SupervisionAction.RECOVER:
                decision = await self._attempt_recovery(state)
            decisions.append(decision)
        if not self._degraded:
            self._mark_healthy()
        return tuple(decisions)

    def _rotate_admissions(
        self, admissions: tuple[AdmissionState, ...]
    ) -> tuple[AdmissionState, ...]:
        """Rotate the bounded admission window so starved rows are eventually seen."""

        if not admissions:
            return ()
        offset = self._admission_cursor % len(admissions)
        rotated = admissions[offset:] + admissions[:offset]
        batch = rotated[: self._limits.max_runs_per_scan]
        self._admission_cursor = (offset + len(batch)) % len(admissions)
        return batch

    def notify_exit(self, run_id: str | None = None) -> None:
        """Wake the supervisor because an execution task just exited."""

        self._last_exit_run_id = run_id
        self._wake.set()

    def start(self) -> None:
        """Start bounded periodic scanning on the running event loop."""

        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.get_running_loop().create_task(
            self._serve(), name="harness-run-supervisor"
        )
        self._task.add_done_callback(self._on_supervisor_exit)

    async def stop(self) -> None:
        """Stop supervision so no new recovery may start during shutdown."""

        self._closing = True
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def aclose(self) -> None:
        await self.stop()
        lease, self._lease = self._lease, None
        if lease is not None:
            try:
                await self._store.release_journal_lease(lease)
            except Exception as error:  # noqa: BLE001 - shutdown is best effort
                logger.warning("run supervisor could not release its Journal lease: %s", error)

    async def _serve(self) -> None:
        while True:
            await self._pause()
            try:
                await self.scan_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - keep the loop alive for the Host
                self._mark_unhealthy("supervisor_failed", detail=type(error).__name__)
                logger.exception("run supervisor scan failed")

    async def _pause(self) -> None:
        """Sleep for the bounded cadence unless an execution-exit notification arrives."""

        delay = self._delay()
        if self._wake.is_set():
            self._wake.clear()
            return
        sleeper = asyncio.ensure_future(self._sleep(delay))
        waker = asyncio.ensure_future(self._wake.wait())
        try:
            await asyncio.wait({sleeper, waker}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            sleeper.cancel()
            waker.cancel()
            await asyncio.gather(sleeper, waker, return_exceptions=True)
            self._wake.clear()

    def _on_supervisor_exit(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            self._mark_unhealthy("supervisor_exited", detail=type(error).__name__)
            logger.error("run supervisor exited unexpectedly", exc_info=error)

    def _delay(self) -> float:
        if self._backoff > 0:
            return min(self._limits.max_journal_backoff_seconds, self._backoff)
        return self._limits.scan_interval_seconds

    async def _ensure_lease(self) -> bool:
        if self._lease is None:
            return await self.acquire_execution_ownership()
        now = self._wall()
        try:
            renewed = await self._store.renew_journal_lease(
                self._lease,
                now=now,
                expires_at=now + self._limits.lease_ttl_seconds,
            )
        except Exception as error:  # noqa: BLE001 - Journal availability is a policy input
            self._lease = None
            self._journal_failure(error)
            return False
        if renewed is None:
            self._lease = None
            self._mark_unhealthy("execution_ownership_lost")
            return False
        self._lease = renewed
        return True

    async def _settle_admissions(self, admissions: tuple[AdmissionState, ...]) -> None:
        if self._resolve_admission is None:
            return
        for admission in admissions:
            if admission.phase is AdmissionPhase.ADMISSION_FAILED:
                continue
            try:
                await self._resolve_admission(admission.run_id)
            except Exception as error:  # noqa: BLE001 - one bad admission must not stop the scan
                self._mark_unhealthy(
                    "admission_resolution_failed",
                    run_id=admission.run_id,
                    detail=type(error).__name__,
                )
                logger.exception("run supervisor could not settle admission %s", admission.run_id)

    async def _advance_admissions(self, admissions: tuple[AdmissionState, ...]) -> None:
        if self._advance_admission is None:
            return
        for admission in admissions:
            if admission.phase not in {
                AdmissionPhase.RESERVED,
                AdmissionPhase.USER_RECORDED,
            }:
                continue
            try:
                await self._advance_admission(admission.run_id)
            except Exception as error:  # noqa: BLE001 - one bad admission must not stop the scan
                self._mark_unhealthy(
                    "admission_advance_failed",
                    run_id=admission.run_id,
                    detail=type(error).__name__,
                )
                logger.exception("run supervisor could not advance admission %s", admission.run_id)

    def _plan(
        self,
        state: RunState,
        *,
        pending_children: Mapping[str, list[RunState]] | None = None,
        unfinished_ids: set[str] | None = None,
    ) -> RecoveryDecision:
        run_id = state.run_id
        if state.status in TERMINAL_RUN_STATUSES:
            return RecoveryDecision(run_id, SupervisionAction.SKIP, "terminal")
        if self._ownership.held(run_id):
            since = self._blocked_since.setdefault(run_id, self._monotonic())
            if self._monotonic() - since > self._limits.stuck_executor_timeout_seconds:
                self._mark_unhealthy("executor_stuck", run_id=run_id)
            return RecoveryDecision(run_id, SupervisionAction.SKIP, "executor_active")
        self._blocked_since.pop(run_id, None)
        if state.run_kind == "child":
            if unfinished_ids is not None and state.parent_run_id not in unfinished_ids:
                self._mark_unhealthy("orphan_child_run", run_id=run_id)
            return RecoveryDecision(
                run_id,
                SupervisionAction.WAIT,
                WaitingReason.PARENT_RUN.value,
                WaitBinding(
                    reason=WaitingReason.PARENT_RUN,
                    related_ref=state.parent_run_id,
                    trigger=RecoveryTrigger.PARENT_RECOVERY,
                ),
            )
        if state.status is RunStatus.QUEUED:
            return RecoveryDecision(
                run_id,
                SupervisionAction.WAIT,
                WaitingReason.TASK_DISPATCH.value,
                WaitBinding(
                    reason=WaitingReason.TASK_DISPATCH,
                    related_ref=None,
                    trigger=RecoveryTrigger.TASK_DISPATCH,
                ),
            )
        if state.status is RunStatus.WAITING_CHILD:
            if pending_children is not None and pending_children.get(run_id):
                binding = wait_binding(state)
                return RecoveryDecision(
                    run_id,
                    SupervisionAction.WAIT,
                    WaitingReason.CHILD_RUN.value,
                    binding,
                )
            return RecoveryDecision(run_id, SupervisionAction.RECOVER, "child_recovery")
        binding = wait_binding(state)
        if binding is not None:
            return RecoveryDecision(
                run_id,
                SupervisionAction.WAIT,
                binding.reason.value,
                binding,
            )
        if state.status in _ACTIVE_STATUSES:
            return RecoveryDecision(run_id, SupervisionAction.RECOVER, "restart_recovery")
        return RecoveryDecision(run_id, SupervisionAction.WAIT, "unclassified")

    async def _attempt_recovery(self, state: RunState) -> RecoveryDecision:
        run_id = state.run_id
        if self._recoveries >= self._limits.max_recoveries_per_scan:
            return RecoveryDecision(run_id, SupervisionAction.WAIT, "recovery_deferred")
        try:
            steps = await self._store.count_steps(run_id)
            previous = await self._store.load_recovery_attempt(run_id)
        except Exception as error:  # noqa: BLE001 - Journal availability is a policy input
            self._journal_failure(error)
            return RecoveryDecision(run_id, SupervisionAction.SKIP, "journal_unavailable")
        progress_digest = digest_json({"policy": self._limits.policy_version, "steps": steps})
        progress_changed = previous is None or previous.progress_digest != progress_digest
        attempts = 1 if previous is None or progress_changed else previous.attempts + 1
        if attempts > self._limits.max_recovery_attempts:
            if (
                previous is not None
                and not progress_changed
                and previous.last_error_code is not None
                and previous.last_error_code not in _RETRY_ABANDON_CODES
            ):
                binding = _limit_binding(state)
                self._mark_unhealthy(
                    "recovery_requires_attention",
                    run_id=run_id,
                    detail=previous.last_error_code,
                )
                return RecoveryDecision(
                    run_id,
                    SupervisionAction.WAIT,
                    binding.reason.value,
                    binding,
                    attempts=previous.attempts,
                )
            return await self._abandon(
                state,
                attempts=attempts,
                progress_digest=progress_digest,
            )
        if not await self._save_attempt(run_id, attempts, progress_digest, None):
            return RecoveryDecision(run_id, SupervisionAction.SKIP, "journal_unavailable")
        return await self._dispatch(state, attempts=attempts, progress_digest=progress_digest)

    async def _save_attempt(
        self,
        run_id: str,
        attempts: int,
        progress_digest: str,
        error_code: str | None,
    ) -> bool:
        record = RecoveryAttempt(
            run_id=run_id,
            attempts=attempts,
            max_attempts=self._limits.max_recovery_attempts,
            policy_version=self._limits.policy_version,
            progress_digest=progress_digest,
            last_error_code=error_code,
            updated_at=self._clock(),
        )
        try:
            await self._store.save_recovery_attempt(record)
        except Exception as error:  # noqa: BLE001 - Journal availability is a policy input
            self._journal_failure(error)
            return False
        return True

    async def _abandon(
        self,
        state: RunState,
        *,
        attempts: int,
        progress_digest: str,
    ) -> RecoveryDecision:
        run_id = state.run_id
        if state.status not in _ACTIVE_STATUSES or state.pending_invocation_ref is not None:
            if state.status is RunStatus.WAITING_CHILD:
                # The Runtime can abandon RUNNING/INTERRUPTED/RECOVERING, but a
                # WAITING_CHILD Run that has no unfinished child must first be
                # resumed so it can consume the child result.  Repeated recovery
                # failure therefore needs an explicit operator-attention state,
                # not an invisible wait that grows the attempt counter forever.
                if not await self._save_attempt(
                    run_id,
                    attempts,
                    progress_digest,
                    "child_recovery_exhausted",
                ):
                    return RecoveryDecision(
                        run_id,
                        SupervisionAction.SKIP,
                        "journal_unavailable",
                        attempts=attempts,
                    )
                self._mark_unhealthy(
                    "recovery_requires_attention",
                    run_id=run_id,
                    detail="child_recovery_exhausted",
                )
                limit_binding = _limit_binding(state)
                return RecoveryDecision(
                    run_id,
                    SupervisionAction.WAIT,
                    limit_binding.reason.value,
                    limit_binding,
                    attempts=attempts,
                )
            binding = wait_binding(state)
            if binding is not None:
                return RecoveryDecision(
                    run_id,
                    SupervisionAction.WAIT,
                    binding.reason.value,
                    binding,
                    attempts=attempts,
                )
            self._mark_unhealthy("recovery_attempts_exhausted", run_id=run_id)
            binding = _limit_binding(state)
            return RecoveryDecision(
                run_id,
                SupervisionAction.WAIT,
                binding.reason.value,
                binding,
                attempts=attempts,
            )
        if self._recoveries >= self._limits.max_recoveries_per_scan:
            self._mark_unhealthy("recovery_deferred", run_id=run_id)
            return RecoveryDecision(
                run_id, SupervisionAction.WAIT, "recovery_deferred", attempts=attempts
            )
        abandon_attempt = attempts
        if not await self._save_attempt(
            run_id,
            abandon_attempt,
            progress_digest,
            "recovery_attempts_exhausted",
        ):
            return RecoveryDecision(
                run_id, SupervisionAction.SKIP, "journal_unavailable", attempts=abandon_attempt
            )
        self._recoveries += 1
        try:
            started = await self._recover(
                run_id,
                RecoveryPolicy(abandon_after_exhaustion=True),
            )
        except Exception as error:  # noqa: BLE001 - dispatch failure is a health signal
            await self._save_attempt(run_id, abandon_attempt, progress_digest, type(error).__name__)
            self._mark_unhealthy(
                "recovery_blocked",
                run_id=run_id,
                detail=type(error).__name__,
            )
            logger.exception("run supervisor could not abandon Run %s", run_id)
            return RecoveryDecision(
                run_id, SupervisionAction.WAIT, "recovery_blocked", attempts=abandon_attempt
            )
        if not started:
            await self._save_attempt(run_id, abandon_attempt, progress_digest, "not_recoverable")
            self._mark_unhealthy("recovery_unavailable", run_id=run_id)
            return RecoveryDecision(
                run_id, SupervisionAction.WAIT, "not_recoverable", attempts=abandon_attempt
            )
        await self._save_attempt(run_id, abandon_attempt, progress_digest, "abandon_dispatched")
        return RecoveryDecision(
            run_id,
            SupervisionAction.ABANDON,
            "recovery_attempts_exhausted",
            attempts=abandon_attempt,
        )

    async def _dispatch(
        self,
        state: RunState,
        *,
        attempts: int,
        progress_digest: str,
    ) -> RecoveryDecision:
        run_id = state.run_id
        if self._recoveries >= self._limits.max_recoveries_per_scan:
            return RecoveryDecision(
                run_id, SupervisionAction.WAIT, "recovery_deferred", attempts=attempts
            )
        self._recoveries += 1
        try:
            started = await self._recover(run_id, None)
        except Exception as error:  # noqa: BLE001 - dispatch failure is a health signal
            await self._save_attempt(run_id, attempts, progress_digest, type(error).__name__)
            self._mark_unhealthy(
                "recovery_dispatch_failed",
                run_id=run_id,
                detail=type(error).__name__,
            )
            logger.exception("run supervisor could not dispatch recovery for Run %s", run_id)
            return RecoveryDecision(
                run_id, SupervisionAction.SKIP, "dispatch_failed", attempts=attempts
            )
        if not started:
            await self._save_attempt(run_id, attempts, progress_digest, "not_recoverable")
            self._mark_unhealthy("recovery_unavailable", run_id=run_id)
            return RecoveryDecision(
                run_id, SupervisionAction.SKIP, "not_recoverable", attempts=attempts
            )
        return RecoveryDecision(run_id, SupervisionAction.RECOVER, "dispatched", attempts=attempts)

    def _journal_failure(self, error: Exception) -> None:
        interval = self._limits.scan_interval_seconds
        self._backoff = (
            interval
            if self._backoff <= 0
            else min(self._limits.max_journal_backoff_seconds, self._backoff * 2)
        )
        self._mark_unhealthy("journal_unavailable", detail=type(error).__name__)
        logger.warning(
            "Run Journal unavailable for supervision (%s); retrying with bounded backoff",
            type(error).__name__,
        )

    def _mark_unhealthy(
        self,
        reason: str,
        *,
        run_id: str | None = None,
        detail: str | None = None,
    ) -> None:
        self._degraded = True
        self._health = SupervisionHealth(
            healthy=False,
            reason=reason,
            run_id=run_id,
            detail=detail,
            updated_at=self._clock(),
        )

    def _mark_healthy(self) -> None:
        self._health = SupervisionHealth(healthy=True, reason="healthy", updated_at=self._clock())
