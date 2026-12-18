"""P8: lifecycle kernel fan-out of the ``event.committed`` trigger point."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest
from tests.harness.support import FIXED_NOW

from harness_core.contracts.events import EventDurability, EventEnvelope
from harness_core.lifecycle.kernel import LifecycleCallOutcome, LifecycleKernel
from harness_core.lifecycle.registry import (
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
    LifecycleRegistrationError,
)


def _event(event_id: str = "evt-1", *, sequence: int = 1) -> EventEnvelope:
    return EventEnvelope(
        event_id=event_id,
        run_id="run-1",
        occurred_at=FIXED_NOW,
        event_type="run.started",
        payload_type="RunStarted",
        durability=EventDurability.DURABLE_FACT,
        payload={"status": "running"},
        sequence=sequence,
    )


@dataclass
class _Observer:
    observer_id: str
    observer_version: str = "1.0"
    delay: float = 0.0
    error: BaseException | None = None
    events: list[str] | None = None

    def __post_init__(self) -> None:
        self.events = [] if self.events is None else self.events

    async def observe(self, event: EventEnvelope) -> None:
        assert self.events is not None
        self.events.append(event.event_id)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error


def _kernel(
    entries: list[tuple[_Observer, dict[str, Any]]],
) -> LifecycleKernel:
    registry = ExtensionRegistry()
    for observer, overrides in entries:
        registry.register(
            ExtensionRegistration(
                extension_id=observer.observer_id,
                version=observer.observer_version,
                point=ExtensionPoint.EVENT_COMMITTED,
                order=overrides.pop("order", 0),
                timeout_ms=overrides.pop("timeout_ms", 10_000),
                singleton=False,
                handler=observer,
                **overrides,
            )
        )
    return LifecycleKernel(registry.freeze())


def test_kernel_rejects_a_handler_that_is_not_an_observer() -> None:
    class NotAnObserver:
        observer_id = "nope"
        observer_version = "1.0"

    registry = ExtensionRegistry()
    registry.register(
        ExtensionRegistration(
            extension_id=NotAnObserver.observer_id,
            version=NotAnObserver.observer_version,
            point=ExtensionPoint.EVENT_COMMITTED,
            singleton=False,
            handler=NotAnObserver(),
        )
    )
    with pytest.raises(LifecycleRegistrationError, match="event.committed handler"):
        LifecycleKernel(registry.freeze())


def test_observers_receive_events_in_registration_order() -> None:
    first = _Observer("first")
    second = _Observer("second")
    kernel = _kernel(
        [
            (second, {"order": 5}),
            (first, {"order": 1}),
        ]
    )

    outcome = asyncio.run(kernel.observe_event(_event(), run_kind="task"))

    assert outcome is LifecycleCallOutcome.RETURNED
    assert second.events == ["evt-1"]
    assert first.events == ["evt-1"]


def test_replayed_event_is_not_delivered_twice() -> None:
    observer = _Observer("dedupe")
    kernel = _kernel([(observer, {})])
    event = _event()

    asyncio.run(kernel.observe_event(event, run_kind="task"))
    asyncio.run(kernel.observe_event(event, run_kind="task"))

    assert observer.events == ["evt-1"]
    assert [
        record.outcome
        for record in kernel.diagnostics
        if record.point is ExtensionPoint.EVENT_COMMITTED
    ] == [LifecycleCallOutcome.RETURNED]


def test_observer_failure_is_isolated_and_recorded() -> None:
    failing = _Observer("failing", error=RuntimeError("boom"))
    working = _Observer("working")
    kernel = _kernel([(failing, {"order": 0}), (working, {"order": 1})])

    outcome = asyncio.run(kernel.observe_event(_event(), run_kind="task"))

    assert outcome is LifecycleCallOutcome.FAILED
    assert failing.events == ["evt-1"]
    assert working.events == ["evt-1"]
    recorded = [
        record for record in kernel.diagnostics if record.point is ExtensionPoint.EVENT_COMMITTED
    ]
    assert [record.outcome for record in recorded] == [
        LifecycleCallOutcome.FAILED,
        LifecycleCallOutcome.RETURNED,
    ]


def test_observer_timeout_is_isolated() -> None:
    slow = _Observer("slow", delay=0.05)
    kernel = _kernel([(slow, {"timeout_ms": 1})])

    outcome = asyncio.run(kernel.observe_event(_event(), run_kind="task"))

    assert outcome is LifecycleCallOutcome.TIMED_OUT


def test_missing_match_is_reported_without_delivery() -> None:
    kernel = LifecycleKernel(ExtensionRegistry().freeze())

    outcome = asyncio.run(kernel.observe_event(_event(), run_kind="task"))

    assert outcome is LifecycleCallOutcome.NOT_MATCHED


def test_reentrant_delivery_is_rejected() -> None:
    holder: list[LifecycleKernel] = []
    inner: list[LifecycleCallOutcome] = []

    class Reentrant:
        observer_id = "reentrant"
        observer_version = "1.0"

        async def observe(self, event: EventEnvelope) -> None:
            inner.append(await holder[0].observe_event(event, run_kind="task"))

    kernel = _kernel([(Reentrant(), {})])
    holder.append(kernel)

    outcome = asyncio.run(kernel.observe_event(_event(), run_kind="task"))

    assert outcome is LifecycleCallOutcome.RETURNED
    assert inner == [LifecycleCallOutcome.REENTRANT]


def test_cancellation_propagates_from_an_observer() -> None:
    cancelled = _Observer("cancelled", error=asyncio.CancelledError())
    kernel = _kernel([(cancelled, {})])

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(kernel.observe_event(_event(), run_kind="task"))
