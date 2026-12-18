"""Journal-side port for Host supervision (CONTRACTS §8.8).

The Runtime-owned :class:`~harness_core.ports.journal.RunJournalPort` answers
per-Run questions.  Supervision additionally needs cross-Run enumeration of
unfinished work, durable recovery-attempt bookkeeping, and the Journal-wide
execution lease that makes one Host the supervisor of a Journal.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from harness_core.contracts.execution import RunState
from harness_core.contracts.recovery import RecoveryAttempt
from harness_core.ports.admission import AdmissionState

__all__ = ["JournalLease", "RunRecoveryStorePort"]


@dataclass(frozen=True, slots=True)
class JournalLease:
    """Exclusive Host supervision claim over one Journal."""

    name: str
    owner_id: str
    claimed_at: float
    expires_at: float
    version: int


@runtime_checkable
class RunRecoveryStorePort(Protocol):
    """Cross-Run recovery surface implemented by durable Journal adapters."""

    async def list_unfinished_runs(self) -> tuple[RunState, ...]:
        """Enumerate non-terminal Runs, including waiting Runs."""

    async def list_unfinished_admissions(self) -> tuple[AdmissionState, ...]:
        """Enumerate admissions that have not reached a settled phase."""

    async def count_steps(self, run_id: str) -> int:
        """Count durable execution steps; repeated scans do not change it."""

    async def load_recovery_attempt(self, run_id: str) -> RecoveryAttempt | None:
        """Load the persisted automatic-recovery attempt record."""

    async def save_recovery_attempt(self, attempt: RecoveryAttempt) -> RecoveryAttempt:
        """Persist the attempt record before executing the recovery."""

    async def claim_journal_lease(
        self,
        owner_id: str,
        *,
        now: float,
        expires_at: float,
    ) -> JournalLease | None:
        """Take the Journal supervision lease when it is free or expired."""

    async def renew_journal_lease(
        self,
        lease: JournalLease,
        *,
        now: float,
        expires_at: float,
    ) -> JournalLease | None:
        """Extend a held lease; returns ``None`` when the lease was taken."""

    async def release_journal_lease(self, lease: JournalLease) -> None:
        """Release a held supervision lease."""
