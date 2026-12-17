"""CONTRACTS §8.8 / ADR-0022: execution ownership, supervision, and bounded recovery."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from tests.harness.support import make_run_state

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.execution import RunRequest, RunState, RunStatus, UserInput
from harness_core.contracts.recovery import RecoveryAttempt, RecoveryTrigger, WaitingReason
from harness_core.contracts.session import MessageRole
from harness_core.ports.admission import AdmissionPhase, AdmissionState
from harness_core.ports.recovery import JournalLease
from harness_core.runtime.ownership import RunExecutionOwnership
from harness_core.runtime.recovery import RecoveryPolicy
from harness_core.runtime.supervision import (
    RunSupervisor,
    SupervisionAction,
    SupervisionLimits,
)
from harness_host.composition import HostConfig, build_host

FIXED_NOW = "2026-01-01T00:00:00+00:00"


class SimulatedProcessStop(BaseException):
    """Abrupt process-style stop that skips Runtime cleanup."""


class CrashingModel:
    def __init__(self) -> None:
        self.capabilities = fake_model_capabilities()
        self.calls = 0

    async def infer(self, request):
        self.calls += 1
        raise SimulatedProcessStop("model request started")

    async def stream_control(self, request):
        self.calls += 1
        raise SimulatedProcessStop("model request started")
        yield request  # pragma: no cover

    async def stream(self, request):
        raise AssertionError("Runtime uses stream_control for these tests")
        yield request  # pragma: no cover


class FakeRecoveryStore:
    """Deterministic in-memory RunRecoveryStorePort for supervision tests."""

    def __init__(self) -> None:
        self.states: dict[str, RunState] = {}
        self.admissions: list[AdmissionState] = []
        self.steps: dict[str, int] = {}
        self.attempts: dict[str, RecoveryAttempt] = {}
        self.lease: JournalLease | None = None
        self.unavailable = False
        self.recoveries: list[tuple[str, RecoveryPolicy | None]] = []
        self.settled: list[str] = []
        self.advanced: list[str] = []

    async def list_unfinished_runs(self):
        if self.unavailable:
            raise OSError("journal unavailable")
        return tuple(self.states.values())

    async def list_unfinished_admissions(self):
        if self.unavailable:
            raise OSError("journal unavailable")
        return tuple(self.admissions)

    async def count_steps(self, run_id: str) -> int:
        return self.steps.get(run_id, 0)

    async def load_recovery_attempt(self, run_id: str) -> RecoveryAttempt | None:
        return self.attempts.get(run_id)

    async def save_recovery_attempt(self, attempt: RecoveryAttempt) -> None:
        self.attempts[attempt.run_id] = attempt

    async def claim_journal_lease(
        self,
        owner_id: str,
        *,
        now: float,
        expires_at: float,
    ) -> JournalLease | None:
        current = self.lease
        if current is not None and current.owner_id != owner_id and current.expires_at > now:
            return None
        claimed_at = current.claimed_at if current is not None else now
        version = 1 if current is None else current.version + 1
        self.lease = JournalLease(
            name="run-execution",
            owner_id=owner_id,
            claimed_at=claimed_at,
            expires_at=expires_at,
            version=version,
        )
        return self.lease

    async def renew_journal_lease(
        self,
        lease: JournalLease,
        *,
        now: float,
        expires_at: float,
    ) -> JournalLease | None:
        current = self.lease
        if current is None or current.owner_id != lease.owner_id:
            return None
        if current.version != lease.version or current.expires_at <= now:
            return None
        self.lease = replace(current, expires_at=expires_at, version=current.version + 1)
        return self.lease

    async def release_journal_lease(self, lease: JournalLease) -> None:
        if self.lease is not None and self.lease.owner_id == lease.owner_id:
            self.lease = None

    async def recover(self, run_id: str, policy: RecoveryPolicy | None) -> bool:
        self.recoveries.append((run_id, policy))
        return True

    async def resolve_admission(self, run_id: str) -> str | None:
        self.settled.append(run_id)
        return "run_created"

    async def advance_admission(self, run_id: str) -> bool:
        self.advanced.append(run_id)
        return True


def _supervisor(
    store: FakeRecoveryStore,
    ownership: RunExecutionOwnership,
    *,
    limits: SupervisionLimits | None = None,
    monotonic=None,
    sleep=None,
    wall_clock=None,
) -> RunSupervisor:
    return RunSupervisor(
        store=store,
        ownership=ownership,
        recover=store.recover,
        resolve_admission=store.resolve_admission,
        advance_admission=store.advance_admission,
        limits=limits or SupervisionLimits(max_recoveries_per_scan=8),
        owner_id="owner-a",
        clock=lambda: FIXED_NOW,
        wall_clock=wall_clock or (lambda: 100.0),
        monotonic=monotonic or (lambda: 100.0),
        sleep=sleep or _no_sleep,
    )


async def _no_sleep(_: float) -> None:
    # The supervisor expects its sleep hook to yield to the event loop; a
    # no-op would spin the scan loop without a cancellation point.
    await asyncio.sleep(0)


def test_execution_ownership_serializes_and_is_reentrant_for_one_task() -> None:
    async def scenario() -> list[str]:
        ownership = RunExecutionOwnership()
        order: list[str] = []

        async def worker(name: str) -> None:
            async with ownership.hold("run-1"):
                assert ownership.held("run-1")
                order.append(f"{name}:start")
                await asyncio.sleep(0.01)
                async with ownership.hold("run-1"):
                    assert ownership.held_by_current_task("run-1")
                    order.append(f"{name}:nested")
                order.append(f"{name}:end")
            assert not ownership.held("run-1")

        async def other_run() -> None:
            async with ownership.hold("run-2"):
                order.append("other")

        await asyncio.gather(worker("a"), worker("b"), other_run())
        return order

    order = asyncio.run(scenario())
    assert order.count("a:start") == 1 and order.count("b:start") == 1
    assert order.index("a:end") < order.index("b:start") or order.index("b:end") < order.index(
        "a:start"
    )
    assert order.count("other") == 1
    assert "a:nested" in order and "b:nested" in order


def test_supervisor_dispatches_recovery_and_persists_attempt_before_dispatch() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.states["run-1"] = make_run_state(
            run_id="run-1", status=RunStatus.RUNNING, run_kind="conversation"
        )
        supervisor = _supervisor(store, RunExecutionOwnership())

        decisions = await supervisor.scan_once()

        assert decisions[0].action is SupervisionAction.RECOVER
        assert store.recoveries == [("run-1", None)]
        attempt = store.attempts["run-1"]
        assert attempt.attempts == 1
        assert attempt.policy_version == "supervision-v1"
        assert supervisor.lease is not None
        assert supervisor.health.healthy

    asyncio.run(scenario())


def test_supervisor_waits_for_human_boundaries_and_parent_child_binding() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.states["run-approval"] = make_run_state(
            run_id="run-approval",
            status=RunStatus.WAITING_APPROVAL,
            pending_approval_ref="approval-1",
        )
        store.states["run-child"] = make_run_state(
            run_id="run-child",
            status=RunStatus.WAITING_CHILD,
            pending_child_intent_ref="intent-1",
        )
        store.states["run-child-owned"] = make_run_state(
            run_id="run-child-owned",
            status=RunStatus.RUNNING,
            run_kind="child",
            parent_run_id="run-parent",
            parent_step_id="step-parent",
            child_depth=1,
        )
        supervisor = _supervisor(store, RunExecutionOwnership())

        decisions = {item.run_id: item for item in await supervisor.scan_once()}

        assert decisions["run-approval"].action is SupervisionAction.WAIT
        assert decisions["run-approval"].wait is not None
        assert decisions["run-approval"].wait.related_ref == "approval-1"
        assert decisions["run-child"].action is SupervisionAction.RECOVER
        assert decisions["run-child-owned"].action is SupervisionAction.WAIT
        assert decisions["run-child-owned"].wait is not None
        assert decisions["run-child-owned"].wait.related_ref == "run-parent"
        assert store.recoveries == [("run-child", None)]

    asyncio.run(scenario())


def test_supervisor_does_not_recover_a_parent_whose_child_is_active() -> None:
    async def scenario() -> None:
        ownership = RunExecutionOwnership()
        store = FakeRecoveryStore()
        store.states["run-parent"] = make_run_state(
            run_id="run-parent",
            status=RunStatus.WAITING_CHILD,
            pending_child_intent_ref="intent-1",
        )
        store.states["run-child"] = make_run_state(
            run_id="run-child",
            status=RunStatus.RUNNING,
            run_kind="child",
            parent_run_id="run-parent",
            parent_step_id="step-parent",
            child_depth=1,
        )
        supervisor = _supervisor(store, ownership)

        lease = ownership.hold("run-child")
        await lease.__aenter__()
        try:
            decisions = {item.run_id: item for item in await supervisor.scan_once()}
        finally:
            await lease.__aexit__(None, None, None)
        assert decisions["run-parent"].action is SupervisionAction.WAIT
        assert decisions["run-parent"].wait is not None
        assert decisions["run-parent"].wait.reason is WaitingReason.CHILD_RUN
        assert store.recoveries == []

    asyncio.run(scenario())


def test_supervisor_retries_an_abandon_that_did_not_commit_a_terminal_state() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.states["run-1"] = make_run_state(run_id="run-1", status=RunStatus.RUNNING)
        limits = SupervisionLimits(max_recovery_attempts=1)
        supervisor = _supervisor(store, RunExecutionOwnership(), limits=limits)

        await supervisor.scan_once()
        abandoned = await supervisor.scan_once()
        assert abandoned[0].action is SupervisionAction.ABANDON
        dispatch = store.recoveries[-1]
        marker = store.attempts["run-1"]
        assert marker.last_error_code == "abandon_dispatched"

        # Simulate the process exiting after recording the dispatch but before the
        # terminal state committed: a fresh supervisor must retry, not wait forever.
        restarted = _supervisor(store, RunExecutionOwnership(), limits=limits)
        retried = await restarted.scan_once()

        assert retried[0].action is SupervisionAction.ABANDON
        assert store.recoveries[-1] == dispatch
        assert store.attempts["run-1"].last_error_code == "abandon_dispatched"

        # Once the Run is terminal the abandon is not repeated.
        store.states["run-1"] = replace(store.states["run-1"], status=RunStatus.FAILED)
        final = await restarted.scan_once()
        assert final[0].action is SupervisionAction.SKIP
        assert final[0].reason == "terminal"
        assert store.recoveries[-1] == dispatch

    asyncio.run(scenario())


def test_supervisor_waits_for_operator_when_abandon_cannot_start() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.states["run-1"] = make_run_state(run_id="run-1", status=RunStatus.RUNNING)
        limits = SupervisionLimits(max_recovery_attempts=1)
        supervisor = _supervisor(store, RunExecutionOwnership(), limits=limits)

        await supervisor.scan_once()

        async def unavailable(_: str, __: RecoveryPolicy | None) -> bool:
            store.recoveries.append(("run-1", None))
            return False

        supervisor = RunSupervisor(
            store=store,
            ownership=RunExecutionOwnership(),
            recover=unavailable,
            limits=limits,
            owner_id="owner-a",
            clock=lambda: FIXED_NOW,
            wall_clock=lambda: 100.0,
            monotonic=lambda: 100.0,
            sleep=_no_sleep,
        )
        first = await supervisor.scan_once()
        assert first[0].action is SupervisionAction.WAIT
        assert first[0].reason == "not_recoverable"
        second = await supervisor.scan_once()

        assert second[0].action is SupervisionAction.WAIT
        assert second[0].reason == WaitingReason.RECOVERY_LIMIT.value
        assert second[0].wait is not None
        assert second[0].wait.trigger is RecoveryTrigger.OPERATOR_ATTENTION
        assert supervisor.health.reason == "recovery_requires_attention"

    asyncio.run(scenario())


def test_supervisor_escalates_an_exhausted_child_wait_instead_of_looping_silently() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.states["run-parent"] = make_run_state(
            run_id="run-parent",
            status=RunStatus.WAITING_CHILD,
            pending_child_intent_ref="child-intent-1",
        )
        supervisor = _supervisor(
            store,
            RunExecutionOwnership(),
            limits=SupervisionLimits(max_recovery_attempts=1),
        )

        first = await supervisor.scan_once()
        assert first[0].action is SupervisionAction.RECOVER

        second = await supervisor.scan_once()
        assert second[0].action is SupervisionAction.WAIT
        assert second[0].reason == WaitingReason.RECOVERY_LIMIT.value
        assert second[0].wait is not None
        assert second[0].wait.trigger is RecoveryTrigger.OPERATOR_ATTENTION
        assert supervisor.health.reason == "recovery_requires_attention"
        assert store.attempts["run-parent"].last_error_code == "child_recovery_exhausted"
        # No abandon dispatch was attempted for a status the Runtime cannot abandon.
        assert len(store.recoveries) == 1

    asyncio.run(scenario())


def test_supervisor_flags_a_child_whose_parent_is_no_longer_unfinished() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.states["run-orphan"] = make_run_state(
            run_id="run-orphan",
            status=RunStatus.RUNNING,
            run_kind="child",
            parent_run_id="run-gone",
            parent_step_id="step-parent",
            child_depth=1,
        )
        supervisor = _supervisor(store, RunExecutionOwnership())

        decisions = await supervisor.scan_once()

        assert decisions[0].action is SupervisionAction.WAIT
        assert decisions[0].reason == "parent_run"
        assert supervisor.health.reason == "orphan_child_run"
        assert store.recoveries == []

    asyncio.run(scenario())


def test_supervisor_bounds_repeated_failure_then_abandons_explicitly() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.states["run-1"] = make_run_state(run_id="run-1", status=RunStatus.RUNNING)
        supervisor = _supervisor(
            store,
            RunExecutionOwnership(),
            limits=SupervisionLimits(
                max_recovery_attempts=2,
                max_recoveries_per_scan=8,
            ),
        )

        first = await supervisor.scan_once()
        second = await supervisor.scan_once()
        third = await supervisor.scan_once()

        assert first[0].action is SupervisionAction.RECOVER
        assert first[0].attempts == 1
        assert second[0].action is SupervisionAction.RECOVER
        assert second[0].attempts == 2
        assert third[0].action is SupervisionAction.ABANDON
        assert store.attempts["run-1"].attempts == 3
        assert store.attempts["run-1"].last_error_code == "abandon_dispatched"
        assert store.recoveries[-1] == (
            "run-1",
            RecoveryPolicy(abandon_after_exhaustion=True),
        )
        assert store.recoveries[:-1] == [("run-1", None), ("run-1", None)]

    asyncio.run(scenario())


def test_supervisor_resets_attempt_budget_only_after_durable_execution_progress() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.states["run-1"] = make_run_state(run_id="run-1", status=RunStatus.RUNNING)
        supervisor = _supervisor(store, RunExecutionOwnership())

        await supervisor.scan_once()
        await supervisor.scan_once()
        assert store.attempts["run-1"].attempts == 2

        store.steps["run-1"] = 1
        await supervisor.scan_once()
        assert store.attempts["run-1"].attempts == 1
        assert store.attempts["run-1"].progress_digest != ""

    asyncio.run(scenario())


def test_supervisor_reports_journal_unavailability_with_bounded_backoff() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.unavailable = True
        limits = SupervisionLimits(scan_interval_seconds=1.0, max_journal_backoff_seconds=8.0)
        supervisor = _supervisor(store, RunExecutionOwnership(), limits=limits)

        assert await supervisor.scan_once() == ()
        assert supervisor.health.healthy is False
        assert supervisor.health.reason == "journal_unavailable"
        assert supervisor._delay() == 1.0

        assert await supervisor.scan_once() == ()
        assert supervisor._delay() == 2.0

        assert await supervisor.scan_once() == ()
        assert supervisor._delay() == 4.0

        store.unavailable = False
        store.states["run-1"] = make_run_state(run_id="run-1", status=RunStatus.RUNNING)
        await supervisor.scan_once()
        assert supervisor.health.healthy is True
        assert supervisor._delay() == limits.scan_interval_seconds

    asyncio.run(scenario())


def test_supervisor_reports_stuck_executor_after_timeout() -> None:
    async def scenario() -> None:
        clock = {"now": 100.0}
        store = FakeRecoveryStore()
        store.states["run-1"] = make_run_state(run_id="run-1", status=RunStatus.RUNNING)
        ownership = RunExecutionOwnership()
        supervisor = _supervisor(
            store,
            ownership,
            limits=SupervisionLimits(stuck_executor_timeout_seconds=5.0),
            monotonic=lambda: clock["now"],
        )
        lease = ownership.hold("run-1")
        await lease.__aenter__()
        try:
            decisions = await supervisor.scan_once()
            assert decisions[0].action is SupervisionAction.SKIP
            assert decisions[0].reason == "executor_active"
            assert supervisor.health.healthy is True

            clock["now"] = 106.0
            decisions = await supervisor.scan_once()
            assert decisions[0].action is SupervisionAction.SKIP
            assert supervisor.health.healthy is False
            assert supervisor.health.reason == "executor_stuck"
        finally:
            await lease.__aexit__(None, None, None)
        assert not ownership.held("run-1")

    asyncio.run(scenario())


def test_supervisor_settles_incomplete_admissions_first() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.admissions = [
            AdmissionState(run_id="run-reserved", phase=AdmissionPhase.RESERVED),
            AdmissionState(run_id="run-failed", phase=AdmissionPhase.ADMISSION_FAILED),
        ]
        supervisor = _supervisor(store, RunExecutionOwnership())

        await supervisor.scan_once()

        assert store.settled == ["run-reserved"]
        assert store.advanced == ["run-reserved"]

    asyncio.run(scenario())


def test_supervisor_advances_user_recorded_admissions_with_their_run_id() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.admissions = [
            AdmissionState(run_id="run-recorded", phase=AdmissionPhase.USER_RECORDED),
            AdmissionState(run_id="run-created", phase=AdmissionPhase.RUN_CREATED),
        ]
        supervisor = _supervisor(store, RunExecutionOwnership())

        await supervisor.scan_once()

        assert store.advanced == ["run-recorded"]

    asyncio.run(scenario())


def test_execution_right_requires_an_unexpired_journal_lease() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        wall = [100.0]
        supervisor = _supervisor(store, RunExecutionOwnership(), wall_clock=lambda: wall[0])

        assert await supervisor.acquire_execution_ownership() is True
        assert supervisor.execution_right_held() is True

        wall[0] = 100.0 + SupervisionLimits().lease_ttl_seconds
        assert supervisor.execution_right_held() is False

        await supervisor.aclose()

    asyncio.run(scenario())


def test_supervisor_rotates_admission_scans_beyond_the_page_size() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.admissions = [
            AdmissionState(run_id=f"run-{index:02d}", phase=AdmissionPhase.USER_RECORDED)
            for index in range(40)
        ]
        supervisor = _supervisor(
            store,
            RunExecutionOwnership(),
            limits=SupervisionLimits(max_runs_per_scan=32),
        )

        await supervisor.scan_once()
        assert store.advanced == [f"run-{index:02d}" for index in range(32)]

        await supervisor.scan_once()
        assert store.advanced[32:40] == [f"run-{index:02d}" for index in range(32, 40)]
        assert set(store.advanced) == {f"run-{index:02d}" for index in range(40)}

        await supervisor.aclose()

    asyncio.run(scenario())


def test_journal_lease_admits_one_supervisor_at_a_time() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        first = RunSupervisor(
            store=store,
            ownership=RunExecutionOwnership(),
            recover=store.recover,
            owner_id="owner-a",
            wall_clock=lambda: 100.0,
        )
        second = RunSupervisor(
            store=store,
            ownership=RunExecutionOwnership(),
            recover=store.recover,
            owner_id="owner-b",
            wall_clock=lambda: 100.0,
        )

        assert await first.acquire_execution_ownership() is True
        assert await second.acquire_execution_ownership() is False
        assert second.health.healthy is False
        assert second.health.reason == "execution_ownership_unavailable"

        await first.aclose()
        assert await second.acquire_execution_ownership() is True
        await second.aclose()

    asyncio.run(scenario())


def test_supervisor_start_and_aclose_keep_health_and_release_lease() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.states["run-1"] = make_run_state(run_id="run-1", status=RunStatus.RUNNING)
        supervisor = _supervisor(store, RunExecutionOwnership())

        await supervisor.acquire_execution_ownership()
        supervisor.start()
        await asyncio.sleep(0)
        assert supervisor.health.healthy is True
        await supervisor.aclose()
        assert store.lease is None

    asyncio.run(scenario())


def test_supervisor_wakes_when_an_execution_task_exits() -> None:
    async def scenario() -> None:
        store = FakeRecoveryStore()
        store.states["run-1"] = make_run_state(run_id="run-1", status=RunStatus.RUNNING)
        release = asyncio.Event()

        async def blocking_sleep(_: float) -> None:
            await release.wait()

        supervisor = _supervisor(store, RunExecutionOwnership(), sleep=blocking_sleep)
        await supervisor.acquire_execution_ownership()
        supervisor.start()
        await asyncio.sleep(0)
        assert store.recoveries == []

        supervisor.notify_exit("run-1")
        for _ in range(100):
            if store.recoveries:
                break
            await asyncio.sleep(0)
        assert store.recoveries == [("run-1", None)]
        await supervisor.aclose()

    asyncio.run(scenario())


def test_host_startup_recovers_crashed_run_without_manual_resume(tmp_path: Path) -> None:
    config = HostConfig(data_dir=tmp_path, control_token="s" * 40)
    host = build_host(config, model=CrashingModel())
    session = host.sessions.create_session(host.identity)
    request = RunRequest(
        session_id=session.session_id,
        input=UserInput(text="recover this conversation"),
        agent_profile_ref="harness-local-v1",
        client_request_id="supervision-crash-1",
    )

    async def crash() -> None:
        with pytest.raises(SimulatedProcessStop):
            await host.sessions.run(host.identity, request)

    try:
        asyncio.run(crash())
    finally:
        host.close()

    unfinished = asyncio.run(_unfinished_run_ids(config.data_dir / "run-journal.sqlite3"))
    assert len(unfinished) == 1
    run_id = unfinished[0]

    recovered = build_host(config)

    async def scenario() -> None:
        try:
            await recovered.startup()
            state = await _wait_for_terminal(recovered.journal, run_id, timeout=15.0)
            assert state.run_id == run_id
            assert state.status in {RunStatus.FAILED, RunStatus.TIMED_OUT}
            assert state.terminal_error is not None
            admission = await _wait_for_admission(
                recovered.journal, run_id, AdmissionPhase.RUN_CREATED, timeout=5.0
            )
            assert admission.phase is AdmissionPhase.RUN_CREATED
            response = await recovered.control_api.dispatch("GET", "/v1/health", None)
            assert response.status_code == 200
            assert response.body["healthy"] is True
        finally:
            await recovered.aclose()

    asyncio.run(scenario())


def test_host_startup_advances_an_admission_without_a_run_state(tmp_path: Path) -> None:
    config = HostConfig(data_dir=tmp_path, control_token="a" * 40)
    host = build_host(config)
    session = host.sessions.create_session(host.identity)
    request = RunRequest(
        session_id=session.session_id,
        input=UserInput(text="advance my accepted run"),
        agent_profile_ref="harness-local-v1",
        client_request_id="supervision-admission-1",
    )

    async def crash_before_run_state() -> None:
        original = host.runtime.run

        async def crash(*_args: object, **_kwargs: object) -> None:
            raise SimulatedProcessStop("admission accepted, RunState not committed")

        host.runtime.run = crash  # type: ignore[method-assign]
        try:
            with pytest.raises(SimulatedProcessStop):
                await host.sessions.run(host.identity, request)
        finally:
            host.runtime.run = original  # type: ignore[method-assign]

    try:
        asyncio.run(crash_before_run_state())
    finally:
        host.close()

    admissions = asyncio.run(_unfinished_admissions(config.data_dir / "run-journal.sqlite3"))
    assert len(admissions) == 1
    run_id = admissions[0].run_id
    assert admissions[0].phase is AdmissionPhase.USER_RECORDED

    recovered = build_host(config)

    async def scenario() -> None:
        try:
            await recovered.startup()
            state = await _wait_for_terminal(recovered.journal, run_id, timeout=15.0)
            assert state.status is RunStatus.SUCCEEDED
            # Run terminal state and admission compensation commit separately; the
            # recovery task must finish its admission/transcript compensation before
            # the assertions below are meaningful.
            admission = await _wait_for_admission(
                recovered.journal, run_id, AdmissionPhase.RUN_CREATED, timeout=5.0
            )
            assert admission.phase is AdmissionPhase.RUN_CREATED
            assistant = [
                entry
                for entry in recovered.transcript.snapshot(session.session_id)
                if entry.run_id == run_id and entry.role is MessageRole.ASSISTANT
            ]
            assert len(assistant) == 1
        finally:
            await recovered.aclose()

    asyncio.run(scenario())


def test_host_supervision_leaves_approval_waits_for_the_operator(tmp_path: Path) -> None:
    config = HostConfig(data_dir=tmp_path, control_token="w" * 40, model_profile="fake-write")
    host = build_host(config)
    session = host.sessions.create_session(host.identity)

    async def scenario() -> None:
        try:
            await host.startup()
            response = await host.control_api.dispatch(
                "POST",
                "/v1/runs",
                {
                    "session_id": session.session_id,
                    "client_request_id": "supervision-approval-1",
                    "input": "write one synthetic record",
                },
            )
            assert response.body["status"] == RunStatus.WAITING_APPROVAL.value
            run_id = response.body["run_id"]
            await asyncio.sleep(0.15)
            state = await host.journal.load_run(run_id)
            assert state is not None and state.status is RunStatus.WAITING_APPROVAL
            assert state.pending_approval_ref is not None
        finally:
            await host.aclose()

    asyncio.run(scenario())


async def _unfinished_run_ids(journal_path: Path) -> tuple[str, ...]:
    journal = SQLiteRunJournal(journal_path)
    try:
        return tuple(state.run_id for state in await journal.list_unfinished_runs())
    finally:
        journal.close()


async def _unfinished_admissions(journal_path: Path) -> tuple[AdmissionState, ...]:
    journal = SQLiteRunJournal(journal_path)
    try:
        return await journal.list_unfinished_admissions()
    finally:
        journal.close()


async def _wait_for_admission(
    journal: SQLiteRunJournal,
    run_id: str,
    phase: AdmissionPhase,
    *,
    timeout: float,
) -> AdmissionState:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        admission = await journal.get_admission(run_id)
        if admission is not None and admission.phase is phase:
            return admission
        await asyncio.sleep(0.02)
    admission = await journal.get_admission(run_id)
    assert admission is not None and admission.phase is phase, (
        f"admission {run_id} did not reach {phase.value}: {admission}"
    )
    return admission


async def _wait_for_terminal(
    journal: SQLiteRunJournal,
    run_id: str,
    *,
    timeout: float,
) -> RunState:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        state = await journal.load_run(run_id)
        if state is not None and state.status in {
            RunStatus.SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.TIMED_OUT,
        }:
            return state
        await asyncio.sleep(0.02)
    raise AssertionError(f"Run {run_id!r} did not reach a terminal status")
