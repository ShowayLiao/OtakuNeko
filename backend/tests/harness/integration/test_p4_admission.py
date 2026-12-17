"""P4: Host concurrency admission, active-Run projection and provider request limiting."""

from __future__ import annotations

import asyncio
import pathlib
from typing import Any

import pytest
from tests.harness.batch02_support import make_runtime
from tests.harness.support import FIXED_NOW

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.model.gate import ModelRequestLimiter
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.run_admission import (
    RunAdmissionController,
    RunCapacityExceeded,
)
from harness_application.sessions.service import SessionService
from harness_core.contracts.execution import RunRequest, UserInput
from harness_host.config import HostConfig, HostConfigError


def _identity(principal: str = "user-1") -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal,
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _service(harness: Any, controller: RunAdmissionController | None) -> SessionService:
    ids = iter(range(1000))
    return SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        id_factory=lambda prefix: f"{prefix}-{next(ids)}",
        clock=lambda: FIXED_NOW,
        run_admission=controller,
    )


def _request(session_id: str, text: str) -> RunRequest:
    return RunRequest(
        session_id=session_id,
        input=UserInput(text=text),
        agent_profile_ref="anime-assistant-v1",
        client_request_id=f"p4-{text}",
    )


class _GateModel:
    """Delegates to FakeModelB and blocks the first model call until released."""

    def __init__(self) -> None:
        self._inner = FakeModelB()
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    @property
    def provider_id(self) -> str:
        return self._inner.provider_id

    @property
    def capabilities(self) -> Any:
        return self._inner.capabilities

    async def infer(self, request: Any) -> Any:
        self.started.set()
        await self.release.wait()
        return await self._inner.infer(request)

    def stream_control(self, request: Any) -> Any:
        return self._gated_stream_control(request)

    def stream(self, request: Any) -> Any:
        return self._gated_stream(request)

    async def _gated_stream(self, request: Any) -> Any:
        self.started.set()
        await self.release.wait()
        async for event in self._inner.stream(request):
            yield event

    async def _gated_stream_control(self, request: Any) -> Any:
        self.started.set()
        await self.release.wait()
        async for fact in self._inner.stream_control(request):
            yield fact

    async def aclose(self) -> None:
        closer = getattr(self._inner, "aclose", None)
        if closer is not None:
            await closer()


def test_run_admission_controller_enforces_per_kind_limits() -> None:
    async def scenario() -> None:
        controller = RunAdmissionController(
            max_active_interactive_runs=1,
            max_active_background_runs=1,
        )
        controller.reserve("interactive")
        with pytest.raises(RunCapacityExceeded) as interactive:
            controller.reserve("interactive")
        assert interactive.value.capacity == "interactive"
        controller.reserve("background")
        with pytest.raises(RunCapacityExceeded):
            controller.reserve("background")
        controller.release("interactive")
        controller.release("background")
        assert controller.snapshot().total == 0

    asyncio.run(scenario())


def test_run_admission_controller_root_cap_counts_both_kinds() -> None:
    async def scenario() -> None:
        controller = RunAdmissionController(max_active_root_runs=2)
        controller.reserve("interactive")
        controller.reserve("background")
        with pytest.raises(RunCapacityExceeded) as exceeded:
            controller.reserve("interactive")
        assert exceeded.value.capacity == "root"
        assert exceeded.value.to_body()["code"] == "run_capacity_exceeded"
        assert controller.snapshot().total == 2

    asyncio.run(scenario())


def test_run_admission_controller_validates_limits() -> None:
    with pytest.raises(ValueError):
        RunAdmissionController(max_active_root_runs=0)
    with pytest.raises(ValueError):
        RunAdmissionController(max_active_interactive_runs=-1)
    assert RunAdmissionController().snapshot().max_active_root_runs is None


def test_interactive_capacity_rejects_second_active_run() -> None:
    async def scenario() -> None:
        model = _GateModel()
        harness = make_runtime(model=model)
        controller = RunAdmissionController(max_active_interactive_runs=1)
        service = _service(harness, controller)
        identity = _identity()
        first = service.create_session(identity).session_id
        second = service.create_session(identity).session_id

        task = asyncio.create_task(service.run(identity, _request(first, "a")))
        await asyncio.wait_for(model.started.wait(), timeout=5)
        with pytest.raises(RunCapacityExceeded):
            await service.run(identity, _request(second, "b"))
        assert controller.snapshot().interactive == 1

        model.release.set()
        await asyncio.wait_for(task, timeout=10)
        assert controller.snapshot().total == 0
        accepted = await service.run(identity, _request(second, "c"))
        assert accepted.state is not None

    asyncio.run(scenario())


def test_interactive_slot_is_released_after_each_terminal_run() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=FakeModelB())
        controller = RunAdmissionController(max_active_interactive_runs=1)
        service = _service(harness, controller)
        identity = _identity()
        session_id = service.create_session(identity).session_id

        for index in range(3):
            await service.run(identity, _request(session_id, f"turn-{index}"))
        assert controller.snapshot().total == 0

    asyncio.run(scenario())


def test_list_active_runs_is_owner_scoped_and_live_only() -> None:
    async def scenario() -> None:
        model = _GateModel()
        harness = make_runtime(model=model)
        service = _service(harness, RunAdmissionController())
        owner = _identity("user-1")
        other = _identity("user-2")
        session_id = service.create_session(owner).session_id
        service.create_session(other)

        task = asyncio.create_task(service.run(owner, _request(session_id, "a")))
        await asyncio.wait_for(model.started.wait(), timeout=5)

        active = await service.list_active_runs(owner)
        assert [view.run_id for view in active]
        assert all(view.state is not None for view in active)
        assert await service.list_active_runs(other) == ()

        model.release.set()
        await asyncio.wait_for(task, timeout=10)
        assert await service.list_active_runs(owner) == ()

    asyncio.run(scenario())


class _RecordingInner:
    """Tiny ModelGateway stand-in that records in-flight concurrency."""

    provider_id = "recording"
    capabilities = FakeModelB().capabilities

    def __init__(self, *, fail: bool = False) -> None:
        self.calls = 0
        self.in_flight = 0
        self.peak = 0
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.fail = fail

    async def infer(self, request: Any) -> Any:
        self.calls += 1
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        self.entered.set()
        try:
            await self.release.wait()
            if self.fail:
                raise RuntimeError("provider failure")
            return "ok"
        finally:
            self.in_flight -= 1

    def stream_control(self, request: Any) -> Any:
        raise AssertionError("unused")

    def stream(self, request: Any) -> Any:
        raise AssertionError("unused")


def test_model_request_limiter_bounds_in_flight_calls() -> None:
    async def scenario() -> None:
        inner = _RecordingInner()
        limiter = ModelRequestLimiter(inner, max_in_flight_calls=1)  # type: ignore[arg-type]

        first = asyncio.create_task(limiter.infer(object()))  # type: ignore[arg-type]
        await asyncio.wait_for(inner.entered.wait(), timeout=5)
        second = asyncio.create_task(limiter.infer(object()))  # type: ignore[arg-type]
        await asyncio.sleep(0.05)
        assert inner.peak == 1
        assert inner.calls == 1

        inner.release.set()
        assert await asyncio.wait_for(first, timeout=5) == "ok"
        assert await asyncio.wait_for(second, timeout=5) == "ok"
        assert limiter.peak_in_flight == 1

    asyncio.run(scenario())


def test_model_request_limiter_releases_slot_on_failure_without_retry() -> None:
    async def scenario() -> None:
        inner = _RecordingInner(fail=True)
        limiter = ModelRequestLimiter(inner, max_in_flight_calls=1)  # type: ignore[arg-type]
        inner.release.set()

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await limiter.infer(object())  # type: ignore[arg-type]
        assert inner.calls == 2
        assert limiter.peak_in_flight == 1

    asyncio.run(scenario())


def test_host_config_accepts_concurrency_limits(tmp_path: pathlib.Path) -> None:
    defaults = HostConfig(data_dir=tmp_path, control_token="x" * 32)
    assert defaults.max_active_root_runs is None
    assert defaults.max_active_interactive_runs is None
    assert defaults.max_active_background_runs is None
    assert defaults.max_in_flight_model_calls is None
    assert defaults.max_in_flight_tool_calls is None

    tuned = HostConfig(
        data_dir=tmp_path,
        control_token="x" * 32,
        max_active_root_runs=8,
        max_active_interactive_runs=4,
        max_active_background_runs=4,
        max_in_flight_model_calls=16,
        max_in_flight_tool_calls=8,
    )
    assert tuned.max_active_root_runs == 8
    assert tuned.max_in_flight_model_calls == 16

    with pytest.raises(HostConfigError):
        HostConfig(data_dir=tmp_path, control_token="x" * 32, max_active_root_runs=0)
    with pytest.raises(HostConfigError):
        HostConfig(data_dir=tmp_path, control_token="x" * 32, max_in_flight_model_calls=-3)
