"""Port for the durable application event source.

The Journal adapter owns the Run state outbox, so it implements this port.  The
application layer reads owner-scoped events for the global event API and records
result-readable events once a terminal Run's answer is durably readable in the
transcript store.

Events from different durable sources must never share a sequence space; the
journal adapter only exposes its own outbox position.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, runtime_checkable

from harness_core.contracts.application_events import ApplicationEvent, RunActivityProjection
from harness_core.contracts.execution import RunState
from harness_core.contracts.session import CommandActor


@runtime_checkable
class RunProjectionReader(Protocol):
    """Batch Run/owner projection used for authoritative status reconciliation.

    Implemented by the Journal adapter so a reconciliation round needs two
    indexed queries instead of one query per known Run.
    """

    async def load_runs(self, run_ids: tuple[str, ...]) -> Mapping[str, RunState]: ...

    async def owners_for_runs(self, run_ids: tuple[str, ...]) -> Mapping[str, CommandActor]: ...

    async def latest_runs_for_sessions(
        self, *, tenant_id: str, principal_id: str, session_ids: tuple[str, ...]
    ) -> Mapping[str, RunActivityProjection]:
        """Return the most recently updated Run per requested Session."""
        ...


@runtime_checkable
class ApplicationEventSource(Protocol):
    """Owner-scoped, resumable read/write access to durable application events."""

    async def list_application_events(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        after_sequence: int,
        limit: int,
        session_id: str | None = None,
    ) -> tuple[ApplicationEvent, ...]:
        """Return committed events with ``sequence > after_sequence``.

        A normal gap in the sequence space is expected when events are filtered
        by owner; it must not be interpreted as loss.
        """
        ...

    async def application_event_position(self, *, tenant_id: str, principal_id: str) -> int:
        """Return the highest committed sequence visible to this owner."""
        ...

    async def application_event_earliest_position(
        self, *, tenant_id: str, principal_id: str
    ) -> int:
        """Return the oldest retained sequence visible to this owner (0 if none)."""
        ...

    async def record_result_readable(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        session_id: str,
        run_id: str,
        position: int,
        state_version: int,
        occurred_at: str,
    ) -> ApplicationEvent | None:
        """Record that a terminal Run's result is durably readable.

        Idempotent: repeating the same run/position returns the existing event.
        """
        ...


__all__ = ["ApplicationEventSource", "RunProjectionReader"]
