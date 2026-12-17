"""Ctx-P6 tests: read-only context observation anchors at the lifecycle kernel.

Covers registration typing, ordering, replay dedupe, failure/timeout isolation,
no-match/reentrance outcomes and cancellation propagation. Observers never get
to fail a Run and never mutate the observation they receive.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import pytest

from harness_core.contracts.context_trace import ContextObservation
from harness_core.lifecycle.kernel import LifecycleCallOutcome, LifecycleKernel
from harness_core.lifecycle.registry import (
    CONTEXT_OBSERVATION_EXTENSION_POINTS,
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
    LifecycleRegistrationError,
)

RUN_ID = "run-1"
POINT = ExtensionPoint.CONTEXT_BUILD_BEFORE


@dataclass
class _Observer:
    observer_id: str
    observer_version: str = "1.0"
    delay: float = 0.0
    error: BaseException | None = None
    observations: list[ContextObservation] = field(default_factory=list)

    async def observe_context(self, observation: ContextObservation) -> None:
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        self.observations.append(observation)


def _observation(
    point: ExtensionPoint = POINT,
    *,
    observation_id: str = "obs-1",
    run_id: str = RUN_ID,
) -> ContextObservation:
    return ContextObservation(
        observation_id=observation_id,
        point=point.value,
        run_id=run_id,
        refs=("step-1",),
        entry_count=1,
        facts={"call_kind": "main"},
    )


def _kernel(
    entries: list[tuple[ExtensionPoint, object, int, int]],
) -> LifecycleKernel:
    registry = ExtensionRegistry()
    for point, handler, order, timeout_ms in entries:
        registry.register(
            ExtensionRegistration(
                extension_id=handler.observer_id,
                version=getattr(handler, "observer_version", "1.0"),
                point=point,
                order=order,
                timeout_ms=timeout_ms,
                singleton=False,
                handler=handler,
            )
        )
    return LifecycleKernel(registry.freeze())


def _five_points_registered() -> tuple[LifecycleKernel, dict[str, _Observer]]:
    observers: dict[str, _Observer] = {}
    entries: list[tuple[ExtensionPoint, object, int, int]] = []
    for index, point in enumerate(sorted(CONTEXT_OBSERVATION_EXTENSION_POINTS, key=str)):
        observer = _Observer(observer_id=f"observer-{index}")
        observers[point.value] = observer
        entries.append((point, observer, index, 10_000))
    return _kernel(entries), observers


def test_all_five_context_observation_points_exist() -> None:
    assert {point.value for point in CONTEXT_OBSERVATION_EXTENSION_POINTS} == {
        "context.build.before",
        "context.projection.after",
        "context.snapshot.created",
        "context.compaction.before",
        "context.compaction.after",
    }
    assert all(point in ExtensionPoint for point in CONTEXT_OBSERVATION_EXTENSION_POINTS)


def test_non_observer_handler_is_rejected_at_registration_time() -> None:
    registry = ExtensionRegistry()
    registry.register(
        ExtensionRegistration(
            extension_id="not-an-observer",
            version="1.0",
            point=POINT,
            timeout_ms=1_000,
            singleton=False,
            handler=object(),
        )
    )

    with pytest.raises(LifecycleRegistrationError, match="ContextObservationObserver"):
        LifecycleKernel(registry.freeze())


def test_observations_are_delivered_per_point_in_order() -> None:
    async def run() -> None:
        kernel, observers = _five_points_registered()
        for point in sorted(CONTEXT_OBSERVATION_EXTENSION_POINTS, key=str):
            outcome = await kernel.observe_context(
                point,
                _observation(point, observation_id=f"obs:{point.value}"),
                run_kind="conversation",
            )
            assert outcome is LifecycleCallOutcome.RETURNED

        for point in sorted(CONTEXT_OBSERVATION_EXTENSION_POINTS, key=str):
            received = observers[point.value].observations
            assert [item.observation_id for item in received] == [f"obs:{point.value}"]

    asyncio.run(run())


def test_observer_failure_is_isolated_and_diagnosed() -> None:
    async def run() -> None:
        broken = _Observer(observer_id="broken", error=RuntimeError("boom"))
        healthy = _Observer(observer_id="healthy")
        kernel = _kernel([(POINT, broken, 0, 10_000), (POINT, healthy, 1, 10_000)])

        outcome = await kernel.observe_context(POINT, _observation(), run_kind="conversation")

        assert outcome is LifecycleCallOutcome.FAILED
        assert healthy.observations
        diagnostics = [record for record in kernel.diagnostics if record.point is POINT]
        assert {record.outcome for record in diagnostics} == {
            LifecycleCallOutcome.FAILED,
            LifecycleCallOutcome.RETURNED,
        }

    asyncio.run(run())


def test_observer_timeout_is_isolated() -> None:
    async def run() -> None:
        slow = _Observer(observer_id="slow", delay=0.05)
        kernel = _kernel([(POINT, slow, 0, 1)])

        outcome = await kernel.observe_context(POINT, _observation(), run_kind="conversation")

        assert outcome is LifecycleCallOutcome.TIMED_OUT
        assert not slow.observations
        assert kernel.diagnostics[-1].outcome is LifecycleCallOutcome.TIMED_OUT

    asyncio.run(run())


def test_replayed_observation_is_delivered_at_most_once() -> None:
    async def run() -> None:
        observer = _Observer(observer_id="single")
        kernel = _kernel([(POINT, observer, 0, 10_000)])

        first = await kernel.observe_context(POINT, _observation(), run_kind="conversation")
        second = await kernel.observe_context(POINT, _observation(), run_kind="conversation")

        assert first is LifecycleCallOutcome.RETURNED
        assert second is LifecycleCallOutcome.RETURNED
        assert len(observer.observations) == 1
        # A replay is skipped before delivery, so it adds no second diagnostic.
        outcomes = [record.outcome for record in kernel.diagnostics]
        assert outcomes == [LifecycleCallOutcome.RETURNED]

    asyncio.run(run())


def test_unmatched_point_reports_not_matched_without_delivery() -> None:
    async def run() -> None:
        kernel = LifecycleKernel(ExtensionRegistry().freeze())

        outcome = await kernel.observe_context(POINT, _observation(), run_kind="conversation")

        assert outcome is LifecycleCallOutcome.NOT_MATCHED
        assert kernel.diagnostics[-1].outcome is LifecycleCallOutcome.NOT_MATCHED

    asyncio.run(run())


def test_reentrant_observation_is_rejected() -> None:
    async def run() -> None:
        kernel: LifecycleKernel

        class _Reentrant:
            observer_id = "reentrant"
            observer_version = "1.0"
            inner: LifecycleCallOutcome | None = None

            async def observe_context(self, observation: ContextObservation) -> None:
                self.inner = await kernel.observe_context(
                    POINT,
                    _observation(observation_id="obs-inner"),
                    run_kind="conversation",
                )

        observer = _Reentrant()
        kernel = _kernel([(POINT, observer, 0, 10_000)])

        outcome = await kernel.observe_context(POINT, _observation(), run_kind="conversation")

        assert outcome is LifecycleCallOutcome.RETURNED
        assert observer.inner is LifecycleCallOutcome.REENTRANT

    asyncio.run(run())


def test_cancellation_propagates_to_the_caller() -> None:
    async def run() -> None:
        kernel: LifecycleKernel

        class _Canceller:
            observer_id = "canceller"
            observer_version = "1.0"

            async def observe_context(self, observation: ContextObservation) -> None:
                raise asyncio.CancelledError

        kernel = _kernel([(POINT, _Canceller(), 0, 10_000)])

        with pytest.raises(asyncio.CancelledError):
            await kernel.observe_context(POINT, _observation(), run_kind="conversation")

    asyncio.run(run())


def test_point_and_observation_must_agree() -> None:
    async def run() -> None:
        kernel = _kernel([(POINT, _Observer(observer_id="o"), 0, 10_000)])

        with pytest.raises(LifecycleRegistrationError):
            await kernel.observe_context(
                ExtensionPoint.CONTEXT_SNAPSHOT_CREATED,
                _observation(),
                run_kind="conversation",
            )
        with pytest.raises(LifecycleRegistrationError):
            await kernel.observe_context(
                ExtensionPoint.EVENT_COMMITTED,
                _observation(),
                run_kind="conversation",
            )
        with pytest.raises(TypeError):
            await kernel.observe_context(POINT, object(), run_kind="conversation")  # type: ignore[arg-type]

    asyncio.run(run())


def test_observer_cannot_mutate_frozen_observation() -> None:
    observation = _observation()

    with pytest.raises(AttributeError):
        observation.reason = "mutated"  # type: ignore[misc]

    assert observation.reason == "context_observed"
