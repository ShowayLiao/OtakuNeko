"""Ctx-P7 / N5：生产 Host 装配下的 ContextObserver 注册与真实 Run E2E。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA
from harness_core.contracts.context_trace import CONTEXT_OBSERVATION_POINTS, ContextObservation
from harness_core.contracts.execution import RunStatus
from harness_core.lifecycle.kernel import LifecycleCallOutcome
from harness_host.composition import HostConfig, build_host

BASE_ANCHORS = frozenset(
    {
        "context.build.before",
        "context.snapshot.created",
        "context.projection.after",
    }
)
ANCHOR_VALUES = frozenset(CONTEXT_OBSERVATION_POINTS)


@dataclass
class RecordingContextObserver:
    observer_id: str = "host-context-recorder"
    observer_version: str = "1.0"
    error: Exception | None = None
    observations: list[ContextObservation] = field(default_factory=list)

    async def observe_context(self, observation: ContextObservation) -> None:
        self.observations.append(observation)
        if self.error is not None:
            raise self.error


def _host(
    tmp_path: Path,
    *,
    token: str,
    observers: tuple[RecordingContextObserver, ...],
) -> object:
    return build_host(
        HostConfig(data_dir=tmp_path / "host", control_token=token),
        model=FakeModelA(),
        context_observers=observers,
    )


def test_host_registers_every_observer_on_all_five_context_anchors(tmp_path: Path) -> None:
    async def scenario() -> None:
        observer = RecordingContextObserver()
        host = _host(tmp_path, token="n" * 40, observers=(observer,))
        try:
            lifecycle = host.runtime._lifecycle  # type: ignore[union-attr]
            assert lifecycle is not None
            for point in ANCHOR_VALUES:
                assert lifecycle.has_point(point), point
            outcome = await host.runtime.run(make_run_request(), make_context())
            assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
            points = [observation.point for observation in observer.observations]
            # FakeModelA 每次 Run 两次模型调用：三个基础锚点各投递一次。
            assert set(points) == BASE_ANCHORS
            assert len(points) == len(BASE_ANCHORS) * 2
            assert all(observation.run_id == "run-1" for observation in observer.observations)
            assert all(observation.model_call_id for observation in observer.observations)
        finally:
            host.close()

    asyncio.run(scenario())


def test_host_observer_failure_is_isolated_from_the_run(tmp_path: Path) -> None:
    async def scenario() -> None:
        failing = RecordingContextObserver(error=RuntimeError("host observer exploded"))
        host = _host(tmp_path, token="f" * 40, observers=(failing,))
        try:
            outcome = await host.runtime.run(make_run_request(), make_context())
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert outcome.final_answer is not None
            assert len(failing.observations) == len(BASE_ANCHORS) * 2
            diagnostics = host.runtime._lifecycle.diagnostics  # type: ignore[union-attr]
            failed = [
                record
                for record in diagnostics
                if record.outcome is LifecycleCallOutcome.FAILED
                and record.point.value in BASE_ANCHORS
            ]
            assert len(failed) == len(BASE_ANCHORS) * 2
        finally:
            host.close()

    asyncio.run(scenario())


def test_host_rejects_an_invalid_context_observer_before_creating_durable_state(
    tmp_path: Path,
) -> None:
    class BrokenObserver:
        observer_id = "broken-observer"
        observer_version = "1.0"

    data_dir = tmp_path / "host"
    with pytest.raises(ValueError, match="invalid lifecycle extension"):
        build_host(
            HostConfig(data_dir=data_dir, control_token="r" * 40),
            context_observers=(BrokenObserver(),),
        )
    assert not data_dir.exists()


def test_rebuilt_host_replays_no_observations_from_committed_runs(tmp_path: Path) -> None:
    async def scenario() -> None:
        first = RecordingContextObserver(observer_id="first-generation")
        host = _host(tmp_path, token="g" * 40, observers=(first,))
        try:
            outcome = await host.runtime.run(make_run_request(), make_context())
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert len(first.observations) == len(BASE_ANCHORS) * 2
        finally:
            host.close()

        second = RecordingContextObserver(observer_id="second-generation")
        rebuilt = _host(tmp_path, token="g" * 40, observers=(second,))
        try:
            # 已提交 Run 的观测不会在重建 Host 时被重放。
            assert second.observations == []
            outcome = await rebuilt.runtime.run(
                make_run_request(client_request_id="n5-second"),
                make_context(run_id="run-2"),
            )
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert second.observations
            assert {observation.run_id for observation in second.observations} == {"run-2"}
        finally:
            rebuilt.close()

    asyncio.run(scenario())
