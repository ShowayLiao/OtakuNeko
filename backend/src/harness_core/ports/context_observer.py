"""Trusted Host observer of read-only context lifecycle anchors (Ctx-P6).

An observer is registered by the Host on one of the five ``context.*``
observation points of contract §15. It receives bounded reference facts only
and must not change Run state, budget, the Journal or the context it observes.
Its failures and timeouts never block the Run.

Contract: ``docs/contracts/context-management-v1.md`` §15; ADR-0038 decisions
14–15.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.context_trace import ContextObservation


@runtime_checkable
class ContextObservationObserver(Protocol):
    """A bounded, read-only consumer of context lifecycle observations."""

    observer_id: str
    observer_version: str

    async def observe_context(self, observation: ContextObservation) -> None: ...


__all__ = ["ContextObservationObserver"]
