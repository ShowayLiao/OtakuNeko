"""P3 concurrency semantics: cancellation tree, child budget settlement, lock lifecycle.

These tests pin the contracts introduced in P3:

* every Run owns its own cancellation token, while parent cancellation still
  propagates downward and child cancellation never propagates upward;
* a child's durable consumption is settled against the parent task-tree budget
  exactly once and never exceeds a bounded parent limit;
* per-Run lock containers are reclaimed once no holder or waiter remains;
* tool-scheduler concurrency comes from Host configuration instead of a module
  constant.

The file was rewritten after an editor incident (PowerShell text rewrite joined
all lines); the behaviour and test names are unchanged.
"""

from __future__ import annotations

import asyncio
import hashlib
import pathlib
import threading
from dataclasses import replace

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.integration import test_child_run_recovery as child_support
from tests.harness.support import FIXED_NOW, make_budget, make_context

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry, TranscriptSummary
from harness_core.contracts.context import MessageRole
from harness_core.contracts.execution import TERMINAL_RUN_STATUSES, RunStatus
from harness_core.runtime.budget import RunBudgetTracker
from harness_core.runtime.cancellation import CancellationToken
from harness_core.runtime.ownership import RunExecutionOwnership
from harness_core.tools.scheduler import ToolScheduler
from harness_host.config import HostConfig


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


# ---------------------------------------------------------------------------
# Cancellation tree
# ---------------------------------------------------------------------------


def test_parent_cancel_propagates_to_all_descendants() -> None:
    async def scenario() -> None:
        parent = CancellationToken()
        child = parent.derive()
        grandchild = child.derive()

        parent.cancel()
        await asyncio.wait_for(child.wait(), timeout=1)
        await asyncio.wait_for(grandchild.wait(), timeout=1)

        assert parent.cancelled
        assert child.cancelled
        assert grandchild.cancelled

    asyncio.run(scenario())


def test_child_cancel_does_not_cancel_parent_or_siblings() -> None:
    async def scenario() -> None:
        parent = CancellationToken()
        first = parent.derive()
        second = parent.derive()

        first.cancel()

        assert first.cancelled
        assert not parent.cancelled
        assert not second.cancelled

        second.cancel()
        assert not parent.cancelled

    asyncio.run(scenario())


def test_detached_child_is_no_longer_cancelled_by_parent() -> None:
    async def scenario() -> None:
        parent = CancellationToken()
        child = parent.derive()
        child.detach()

        parent.cancel()

        assert parent.cancelled
        assert not child.cancelled

    asyncio.run(scenario())


def test_deriving_from_a_cancelled_parent_yields_a_cancelled_child() -> None:
    async def scenario() -> None:
        parent = CancellationToken()
        parent.cancel()

        child = parent.derive()

        assert child.cancelled
        # Cancellation is idempotent at every level.
        parent.cancel()
        parent.cancel()
        child.cancel()
        child.cancel()
        await asyncio.wait_for(child.wait(), timeout=1)

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# Child budget settlement
# ---------------------------------------------------------------------------


def test_settle_child_is_clamped_to_the_bounded_parent_limit() -> None:
    parent_budget = make_budget(max_model_calls=4, max_tool_calls=4, max_steps=8)
    tracker = RunBudgetTracker(parent_budget)
    child = replace(
        make_budget(max_model_calls=8, max_tool_calls=8, max_steps=8),
        used_model_calls=6,
        used_tool_calls=6,
        used_steps=6,
    )

    tracker.settle_child(child)

    settled = tracker.budget
    assert settled.used_model_calls == 4
    assert settled.used_tool_calls == 4
    assert settled.used_steps == 6
    # Reservation invariant still holds after settlement.
    assert settled.used_model_calls + settled.reserved_model_calls <= 4


def test_settle_child_sums_unbounded_dimensions_truthfully() -> None:
    parent_budget = replace(
        make_budget(),
        schema_version="3.0",
        max_model_calls=None,
        max_tool_calls=None,
        max_steps=None,
        max_input_tokens=None,
        max_output_tokens=None,
    )
    tracker = RunBudgetTracker(parent_budget)
    child = replace(
        make_budget(),
        schema_version="3.0",
        max_model_calls=None,
        max_tool_calls=None,
        max_steps=None,
        used_model_calls=3,
        used_tool_calls=2,
        used_steps=4,
        used_input_tokens=120,
        used_output_tokens=45,
        token_estimator_version="estimate-v1",
    )

    tracker.settle_child(child)

    settled = tracker.budget
    assert settled.used_model_calls == 3
    assert settled.used_tool_calls == 2
    assert settled.used_steps == 4
    assert settled.used_input_tokens == 120
    assert settled.used_output_tokens == 45
    assert settled.token_estimator_version == "estimate-v1"


def test_terminal_run_statuses_are_used_for_settlement_checks() -> None:
    assert {
        RunStatus.SUCCEEDED,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
    } <= set(TERMINAL_RUN_STATUSES)
    assert RunStatus.RUNNING not in TERMINAL_RUN_STATUSES
    assert RunStatus.WAITING_APPROVAL not in TERMINAL_RUN_STATUSES


# ---------------------------------------------------------------------------
# Run lock lifecycle
# ---------------------------------------------------------------------------


def test_ownership_lock_is_reclaimed_after_the_last_holder_leaves() -> None:
    async def scenario() -> None:
        ownership = RunExecutionOwnership()
        async with ownership.hold("run-1"):
            assert ownership.held("run-1")

        assert not ownership.held("run-1")
        assert "run-1" not in ownership._locks
        assert "run-1" not in ownership._waiters

    asyncio.run(scenario())


def test_ownership_keeps_one_lock_while_a_waiter_is_pending() -> None:
    async def scenario() -> None:
        ownership = RunExecutionOwnership()
        holder = ownership.hold("run-1")
        await holder.__aenter__()

        acquired = asyncio.Event()

        async def wait_for_lock() -> None:
            async with ownership.hold("run-1"):
                acquired.set()

        waiter = asyncio.create_task(wait_for_lock())
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        # Release the only holder while a waiter is already queued: the lock
        # object must survive (a granted-but-unresumed waiter is still a waiter).
        await holder.__aexit__(None, None, None)
        assert "run-1" in ownership._locks

        await asyncio.wait_for(acquired.wait(), timeout=1)
        await asyncio.wait_for(waiter, timeout=1)
        assert "run-1" not in ownership._locks

    asyncio.run(scenario())


def test_service_reclaims_run_locks_after_short_runs() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=FakeModelB())
        ids = iter(range(100))
        service = SessionService(
            runtime=harness.runtime,
            journal=harness.journal,
            id_factory=lambda prefix: f"{prefix}-{next(ids)}",
            clock=lambda: FIXED_NOW,
        )
        identity = _identity()
        session_id = service.create_session(identity).session_id

        for index in range(3):
            request = make_run_request(
                text=f"turn {index}",
                session_id=session_id,
                client_request_id=f"p3-key-{index}",
            )
            await service.run(identity, request)

        assert service._run_locks == {}
        assert service._run_lock_waiters == {}
        assert service._tasks == {}

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# Tool-scheduler configuration
# ---------------------------------------------------------------------------


def test_tool_scheduler_concurrency_limit_comes_from_configuration() -> None:
    assert ToolScheduler()._max_active_tools == 4
    assert ToolScheduler(max_active_tools=1)._max_active_tools == 1
    assert ToolScheduler(max_active_tools=7)._max_active_tools == 7
    with pytest.raises(ValueError):
        ToolScheduler(max_active_tools=0)


def test_host_config_accepts_a_tool_scheduler_limit(tmp_path: pathlib.Path) -> None:
    config = HostConfig(data_dir=tmp_path, control_token="x" * 32)
    assert config.tool_scheduler_max_active_tools == 4

    overridden = HostConfig(
        data_dir=tmp_path,
        control_token="x" * 32,
        tool_scheduler_max_active_tools=2,
    )
    assert overridden.tool_scheduler_max_active_tools == 2


# ---------------------------------------------------------------------------
# Runtime-level cancellation isolation and transcript serialization
# ---------------------------------------------------------------------------


class _GateChildModel:
    """Delegates to the scripted model but blocks the child Run's first model call."""

    def __init__(self, inner, parent_run_id: str) -> None:
        self._inner = inner
        self._parent_run_id = parent_run_id
        self.child_started = asyncio.Event()
        self.release = asyncio.Event()

    @property
    def provider_id(self) -> str:
        return self._inner.provider_id

    @property
    def capabilities(self):
        return self._inner.capabilities

    @property
    def requests(self):
        return self._inner.requests

    async def _wait_for_child(self, run_id: str) -> None:
        if run_id != self._parent_run_id:
            self.child_started.set()
            await self.release.wait()

    async def infer(self, request):
        await self._wait_for_child(request.run_id)
        return await self._inner.infer(request)

    def stream_control(self, request):
        return self._inner.stream_control(request)

    def stream(self, request):
        return self._inner.stream(request)


def test_cancelling_only_the_child_leaves_the_parent_running() -> None:
    async def scenario() -> None:
        profiles, parent_profile, _child_profile = child_support._profile_registry()
        parent_run_id = "parent-run"
        context = make_context(run_id=parent_run_id)
        request = make_run_request()
        journal = InMemoryRunJournal()
        model = _GateChildModel(child_support._model(), parent_run_id)
        runtime = child_support._runtime(journal, model, profiles)

        run_task = asyncio.create_task(runtime.run(request, context, profile=parent_profile))
        await asyncio.wait_for(model.child_started.wait(), timeout=5)
        events = await journal.list_events(parent_run_id)
        child_id = next(
            event.payload["child_run_id"]
            for event in events
            if event.event_type == "child.run.requested"
        )

        await runtime.cancel(child_id)
        model.release.set()
        outcome = await asyncio.wait_for(run_task, timeout=10)

        assert outcome.state.status is RunStatus.SUCCEEDED
        child_state = await journal.load_run(child_id)
        assert child_state is not None
        assert child_state.status is RunStatus.CANCELLED

    asyncio.run(scenario())


def test_transcript_connection_access_is_serialized_across_threads(
    tmp_path: pathlib.Path,
) -> None:
    """The transcript connection is shared by the store thread and loop call sites.

    B3 exposed ``cannot start a transaction within a transaction`` because a
    loop-thread ``save_summary``/``save_index`` could interleave with a writer
    transaction on the same connection. Every connection access now holds the
    transcript lock, so concurrent use must stay error-free and ordered.
    """

    transcript = SQLiteTranscript(pathlib.Path(str(tmp_path)) / "transcript.sqlite3")
    digest = "sha256:" + hashlib.sha256(b"p3-transcript").hexdigest()
    try:
        transcript.create_session("p3-session", owner_ref="user-1", tenant_id="tenant-1")
        errors: list[BaseException] = []

        def writer() -> None:
            try:
                for index in range(40):
                    transcript.append_committed(
                        "p3-session",
                        TranscriptEntry(
                            entry_id=f"p3-entry-{index}",
                            run_id=f"p3-run-{index}",
                            role=MessageRole.USER,
                            content=f"turn {index}",
                        ),
                        committed_at="2026-11-25T00:00:00Z",
                        ensure_title_job=True,
                    )
            except BaseException as error:  # noqa: BLE001 - surfaced by the assertion
                errors.append(error)

        thread = threading.Thread(target=writer, name="p3-transcript-writer")
        thread.start()
        try:
            while thread.is_alive():
                transcript.save_summary(
                    TranscriptSummary(
                        session_id="p3-session",
                        text="summary",
                        version=1,
                        source_version=digest,
                        covered_entry_refs=("p3-entry-0",),
                        model_call_id="p3-model-call",
                    )
                )
                transcript.session_title("p3-session")
        finally:
            thread.join()

        assert errors == []
        assert len(transcript.snapshot("p3-session")) == 40
    finally:
        transcript.close()
