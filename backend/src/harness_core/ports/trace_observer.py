"""Trusted Host observer of committed Run events (Standard Trace, P8).

An Observer is registered by the Host on the ``event.committed`` trigger point
and receives already-committed Journal facts through the lifecycle kernel. It
must be read-only: it cannot change Run state, budget, the Journal or other
extensions, and its failures never block the Run.

Contract: ``docs/contracts/harness-lifecycle-extensions-v1.md`` §6.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.events import EventEnvelope


@runtime_checkable
class TraceObserver(Protocol):
    """A bounded, read-only consumer of committed Run events."""

    observer_id: str
    observer_version: str

    async def observe(self, event: EventEnvelope) -> None: ...


__all__ = ["TraceObserver"]
