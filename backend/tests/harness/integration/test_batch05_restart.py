from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.approval_reviewer import ScriptedApprovalReviewer
from harness_adapters.fakes.models import (
    FakeModelA,
    FakeModelB,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.approval import AutoReviewOutcome
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewResult,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import PermissionMode, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
)
from harness_core.contracts.tools import ToolErrorCategory, ToolInvocation, ToolResult, ToolStatus
from harness_core.runtime.recovery import RecoveryPolicy
from harness_core.state.recovery import RecoveryError


def _worker_command(backend: Path, *args: str) -> tuple[list[str], dict[str, str]]:
    worker = backend / "tests" / "harness" / "fixtures" / "recovery_worker.py"
    env = os.environ.copy()
    import_paths = [str(backend / "src"), str(backend)]
    current_pythonpath = env.get("PYTHONPATH", "")
    if current_pythonpath:
        import_paths.append(current_pythonpath)
    env["PYTHONPATH"] = os.pathsep.join(import_paths)
    return [sys.executable, str(worker), *args], env


def _start_worker_until_marker(command: list[str], env: dict[str, str], marker: Path) -> None:
    process = subprocess.Popen(
        command,
        cwd=Path(command[1]).parents[3],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 15
    while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    if not marker.exists():
        process.kill()
        stdout, stderr = process.communicate(timeout=5)
        pytest.fail(
            "recovery worker did not reach its durable boundary; "
            f"returncode={process.returncode}, stdout={stdout!r}, stderr={stderr!r}"
        )
    process.kill()
    process.communicate(timeout=5)


@pytest.mark.parametrize(
    ("scenario", "expected_model_calls", "expected_tool_calls", "retry_model"),
    [
        ("created", 1, 0, False),
        ("model_completed", 1, 0, False),
        ("tool_result", 2, 1, False),
        ("terminal", 1, 0, False),
        ("model_inflight", 2, 0, True),
        ("tool_inflight", 2, 2, False),
    ],
)
def test_independent_process_kill_and_restart(
    tmp_path, scenario, expected_model_calls, expected_tool_calls, retry_model
):
    backend = Path(__file__).resolve().parents[3]
    journal = tmp_path / f"{scenario}.sqlite3"
    marker = tmp_path / f"{scenario}.ready"
    model_counter = tmp_path / f"{scenario}.models"
    tool_counter = tmp_path / f"{scenario}.tools"
    run_id = f"run-process-{scenario}"
    shared = (
        "--journal",
        str(journal),
        "--marker",
        str(marker),
        "--model-counter",
        str(model_counter),
        "--tool-counter",
        str(tool_counter),
        "--run-id",
        run_id,
    )
    start_command, env = _worker_command(backend, "start", scenario, *shared)
    _start_worker_until_marker(start_command, env, marker)

    resume_args = ["resume", scenario, *shared]
    if retry_model:
        resume_args.append("--retry-model")
    resume_command, env = _worker_command(backend, *resume_args)
    resumed = subprocess.run(
        resume_command,
        cwd=backend,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    outcome = json.loads(resumed.stdout)

    assert outcome["status"] == "succeeded"
    assert outcome["used_model_calls"] == expected_model_calls
    assert outcome["used_tool_calls"] == expected_tool_calls
    assert int(model_counter.read_text(encoding="utf-8")) == expected_model_calls
    actual_tool_calls = (
        int(tool_counter.read_text(encoding="utf-8")) if tool_counter.exists() else 0
    )
    assert actual_tool_calls == (2 if scenario == "tool_inflight" else expected_tool_calls)


class SimulatedProcessStop(BaseException):
    """Stops at a committed Journal boundary without running Runtime cleanup."""


class CrashAfterEventJournal:
    def __init__(self, journal: SQLiteRunJournal, event_type: str) -> None:
        self._journal = journal
        self._event_type = event_type

    def __getattr__(self, name: str):
        return getattr(self._journal, name)

    async def commit(self, commit):
        result = await self._journal.commit(commit)
        if any(event.event_type == self._event_type for event in commit.events):
            raise SimulatedProcessStop(self._event_type)
        return result


class CrashAfterModelCompleted(BaseException):
    """Simulates process loss immediately after a model decision is durable."""


class CrashAfterModelCompletedJournal(SQLiteRunJournal):
    async def commit(self, commit):
        result = await super().commit(commit)
        if any(event.event_type == EventType.MODEL_COMPLETED.value for event in commit.events):
            raise CrashAfterModelCompleted
        return result


class StopDuringModel:
    def __init__(self) -> None:
        self.calls = []
        self.capabilities = fake_model_capabilities()

    async def infer(self, request):
        self.calls.append(request)
        raise SimulatedProcessStop("model request started")

    async def stream_control(self, request):
        self.calls.append(request)
        raise SimulatedProcessStop("model request started")
        yield request  # pragma: no cover

    async def stream(self, request):
        raise AssertionError("Runtime uses stream_control for these tests")
        yield request  # pragma: no cover


class UnknownOutcomeTool:
    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, context) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.UNKNOWN_OUTCOME,
            attempt=invocation.attempt,
            error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
            error_code="adapter_unknown",
        )


def test_tool_adapter_unknown_outcome_stops_run_for_reconciliation() -> None:
    async def scenario() -> None:
        tool = UnknownOutcomeTool()
        model = FakeModelA()
        harness = make_runtime(model=model, tool=tool)
        request = make_run_request(client_request_id="adapter-unknown-tool")
        context = make_context(run_id="run-adapter-unknown-tool")

        with pytest.raises(RecoveryError, match="requires reconciliation"):
            await harness.runtime.run(request, context)

        state = await harness.journal.load_run(context.run_id)
        assert state is not None
        assert state.status is RunStatus.WAITING_RECONCILIATION
        assert len(tool.invocations) == 1
        assert state.pending_invocation_ref == tool.invocations[0].invocation_id
        assert state.budget_snapshot.used_tool_calls == 1
        assert state.budget_snapshot.reserved_tool_calls == 0
        events = await harness.journal.list_events(context.run_id)
        assert sum(event.event_type == EventType.MODEL_STARTED for event in events) == 1
        assert any(event.event_type == EventType.TOOL_UNKNOWN_OUTCOME for event in events)
        result = await harness.journal.load_result(tool.invocations[0].invocation_id)
        assert result is not None and result.status is ToolStatus.UNKNOWN_OUTCOME

    asyncio.run(scenario())


def final_model(answer: str) -> ScriptedModel:
    return ScriptedModel(
        provider_id="recovery-fake",
        model_id="recovery-model",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content=answer),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


def test_restart_after_model_response_uses_checkpointed_decision_without_repeating_model(
    tmp_path,
) -> None:
    async def scenario() -> None:
        path = tmp_path / "journal.sqlite3"
        request = make_run_request(client_request_id="restart-after-model")
        context = make_context(run_id="run-after-model")
        first_model = FakeModelA()
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(
                model=first_model,
                journal=CrashAfterEventJournal(journal, EventType.MODEL_COMPLETED),
            ).runtime
            with pytest.raises(SimulatedProcessStop):
                await runtime.run(request, context)
        assert len(first_model.requests) == 1

        replacement_model = final_model("recovered after model response")
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(model=replacement_model, journal=journal).runtime
            outcome = await runtime.resume(
                request,
                make_context(run_id="run-after-model", trace_id="fresh-trace"),
            )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "recovered after model response"
        assert len(replacement_model.requests) == 1

    asyncio.run(scenario())


def test_restart_after_tool_result_does_not_repeat_completed_tool_step(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "journal.sqlite3"
        request = make_run_request(client_request_id="restart-after-tool")
        context = make_context(run_id="run-after-tool")
        first_model = FakeModelA()
        with SQLiteRunJournal(path) as journal:
            first_runtime = make_runtime(
                model=first_model,
                journal=CrashAfterEventJournal(journal, EventType.TOOL_COMPLETED),
            )
            with pytest.raises(SimulatedProcessStop):
                await first_runtime.runtime.run(request, context)
        assert len(first_model.requests) == 1
        assert len(first_runtime.tool.invocations) == 1

        replacement_model = final_model("recovered after tool result")
        with SQLiteRunJournal(path) as journal:
            replacement = make_runtime(model=replacement_model, journal=journal)
            outcome = await replacement.runtime.resume(
                request,
                make_context(run_id="run-after-tool", trace_id="fresh-trace"),
            )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.state.budget_snapshot.used_tool_calls == 1
        assert replacement.tool.invocations == ()
        assert len(replacement_model.requests) == 1

    asyncio.run(scenario())


def test_restart_after_model_decision_preserves_auto_permission_mode_and_review(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        path = tmp_path / "auto-review-recovery.sqlite3"
        request = replace(
            make_run_request(client_request_id="restart-auto-review"),
            permission_mode=PermissionMode.AUTO,
        )
        context = make_context(run_id="run-restart-auto-review")
        first_model = FakeModelA()
        approval_capability = replace(
            FAKE_SEARCH_CAPABILITY,
            approval_policy_ref="approval-restart-test",
        )
        with CrashAfterModelCompletedJournal(path) as journal:
            runtime = make_runtime(
                model=first_model,
                definitions=(approval_capability,),
                journal=journal,
                budget=make_budget(max_steps=20),
            ).runtime
            with pytest.raises(CrashAfterModelCompleted):
                await runtime.run(request, context)

        with SQLiteRunJournal(path) as journal:
            pending_state = await journal.load_run(context.run_id)
            assert pending_state is not None
            assert pending_state.permission_mode is PermissionMode.AUTO

            reviewer = ScriptedApprovalReviewer(
                results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
            )
            replacement_model = final_model("completed after automatic review")
            restarted = make_runtime(
                model=replacement_model,
                definitions=(approval_capability,),
                journal=journal,
                budget=make_budget(max_steps=20),
                approval_reviewer=reviewer,
            )
            outcome = await restarted.runtime.resume(
                request,
                make_context(run_id=context.run_id, trace_id="fresh-recovery-trace"),
            )
            assert len(restarted.tool.invocations) == 1
            persisted_invocation = await journal.load_invocation(
                restarted.tool.invocations[0].invocation_id
            )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.state.permission_mode is PermissionMode.AUTO
        assert len(reviewer.requests) == 1
        assert len(restarted.tool.invocations) == 1
        assert persisted_invocation is not None
        assert persisted_invocation.approval_review is not None
        assert persisted_invocation == restarted.tool.invocations[0]

    asyncio.run(scenario())


def test_restart_with_committed_review_started_settles_conservatively_without_reviewing(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        path = tmp_path / "review-started-recovery.sqlite3"
        request = replace(
            make_run_request(client_request_id="restart-review-started"),
            permission_mode=PermissionMode.AUTO,
        )
        context = make_context(run_id="run-restart-review-started")
        approval_capability = replace(
            FAKE_SEARCH_CAPABILITY,
            approval_policy_ref="approval-restart-test",
        )
        reviewer = ScriptedApprovalReviewer(
            results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
        )
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(
                model=FakeModelA(),
                definitions=(approval_capability,),
                journal=CrashAfterEventJournal(journal, EventType.APPROVAL_REVIEW_STARTED.value),
                budget=make_budget(max_steps=20),
                approval_reviewer=reviewer,
            ).runtime
            with pytest.raises(SimulatedProcessStop):
                await runtime.run(request, context)

        with SQLiteRunJournal(path) as journal:
            restarted = make_runtime(
                model=final_model("completed without reviewing twice"),
                definitions=(approval_capability,),
                journal=journal,
                budget=make_budget(max_steps=20),
                approval_reviewer=reviewer,
            )
            outcome = await restarted.runtime.resume(
                request,
                make_context(run_id=context.run_id, trace_id="fresh-review-started-trace"),
            )
            approval_id = outcome.state.pending_approval_ref
            assert isinstance(approval_id, str)
            approval = await journal.load_approval(approval_id)

        assert outcome.state.status is RunStatus.WAITING_APPROVAL
        assert len(reviewer.requests) == 0
        assert restarted.tool.invocations == ()
        assert approval is not None
        assert approval.review is not None
        assert approval.review.outcome is AutoReviewOutcome.FAILED
        assert approval.review.reason == "review_outcome_unknown"
        assert outcome.state.budget_snapshot.used_model_calls == 2
        assert outcome.state.budget_snapshot.estimated_unknown_input_tokens > 0
        assert outcome.state.budget_snapshot.estimated_unknown_output_tokens > 0

    asyncio.run(scenario())


def test_restart_with_committed_review_resolved_reuses_evidence(tmp_path: Path) -> None:
    async def scenario() -> None:
        path = tmp_path / "review-resolved-recovery.sqlite3"
        request = replace(
            make_run_request(client_request_id="restart-review-resolved"),
            permission_mode=PermissionMode.AUTO,
        )
        context = make_context(run_id="run-restart-review-resolved")
        approval_capability = replace(
            FAKE_SEARCH_CAPABILITY,
            approval_policy_ref="approval-restart-test",
        )
        reviewer = ScriptedApprovalReviewer(
            results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
        )
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(
                model=FakeModelA(),
                definitions=(approval_capability,),
                journal=CrashAfterEventJournal(journal, EventType.APPROVAL_REVIEW_RESOLVED.value),
                budget=make_budget(max_steps=20),
                approval_reviewer=reviewer,
            ).runtime
            with pytest.raises(SimulatedProcessStop):
                await runtime.run(request, context)
        assert len(reviewer.requests) == 1

        with SQLiteRunJournal(path) as journal:
            restarted = make_runtime(
                model=final_model("completed after reusing committed review"),
                definitions=(approval_capability,),
                journal=journal,
                budget=make_budget(max_steps=20),
                approval_reviewer=reviewer,
            )
            outcome = await restarted.runtime.resume(
                request,
                make_context(run_id=context.run_id, trace_id="fresh-review-resolved-trace"),
            )
            assert len(restarted.tool.invocations) == 1
            persisted_invocation = await journal.load_invocation(
                restarted.tool.invocations[0].invocation_id
            )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(reviewer.requests) == 1
        assert persisted_invocation is not None
        assert persisted_invocation.approval_review is not None
        assert persisted_invocation == restarted.tool.invocations[0]
        assert outcome.state.budget_snapshot.used_model_calls == 3
        assert outcome.state.budget_snapshot.estimated_unknown_input_tokens > 0
        assert outcome.state.budget_snapshot.reserved_model_calls == 0

    asyncio.run(scenario())


def test_unknown_model_call_consumes_budget_and_uses_a_new_id_only_when_allowed(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "journal.sqlite3"
        request = make_run_request(client_request_id="retry-unknown-model")
        context = make_context(run_id="run-unknown-model")
        stopped_model = StopDuringModel()
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(model=stopped_model, journal=journal).runtime
            with pytest.raises(SimulatedProcessStop):
                await runtime.run(request, context)
        assert len(stopped_model.calls) == 1

        replacement_model = FakeModelB()
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(model=replacement_model, journal=journal).runtime
            outcome = await runtime.resume(
                request,
                make_context(run_id="run-unknown-model", trace_id="fresh-trace"),
                policy=RecoveryPolicy(retry_unknown_model_call=True),
            )
            events = await journal.list_events("run-unknown-model")

        model_ids = [
            event.model_call_id for event in events if event.event_type == EventType.MODEL_STARTED
        ]
        assert len(model_ids) == 2
        assert model_ids[0] != model_ids[1]
        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.state.budget_snapshot.used_model_calls == 2
        assert outcome.state.budget_snapshot.reserved_model_calls == 0

    asyncio.run(scenario())


def test_restart_after_terminal_commit_returns_existing_result_without_calls(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "journal.sqlite3"
        request = make_run_request(client_request_id="restart-after-terminal")
        context = make_context(run_id="run-after-terminal")
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(
                model=FakeModelB(),
                journal=CrashAfterEventJournal(journal, EventType.RUN_COMPLETED),
            ).runtime
            with pytest.raises(SimulatedProcessStop):
                await runtime.run(request, context)

        unused_model = StopDuringModel()
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(model=unused_model, journal=journal).runtime
            outcome = await runtime.resume(
                request,
                make_context(run_id="run-after-terminal", trace_id="fresh-trace"),
            )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert unused_model.calls == []

    asyncio.run(scenario())


def test_second_inflight_model_call_can_be_recovered(tmp_path) -> None:
    class StopAtSecondModel:
        def __init__(self) -> None:
            self.inner = FakeModelA()
            self.capabilities = self.inner.capabilities
            self.calls = 0

        async def infer(self, request):
            self.calls += 1
            if self.calls == 2:
                raise SimulatedProcessStop("second model call started")
            return await self.inner.infer(request)

        async def stream_control(self, request):
            self.calls += 1
            if self.calls == 2:
                raise SimulatedProcessStop("second model call started")
            async for fact in self.inner.stream_control(request):
                yield fact

        async def stream(self, request):
            raise AssertionError("Runtime uses stream_control for these tests")
            yield request  # pragma: no cover

    async def scenario() -> None:
        path = tmp_path / "journal.sqlite3"
        request = make_run_request(client_request_id="second-inflight-model")
        context = make_context(run_id="run-second-inflight-model")
        first_model = StopAtSecondModel()
        budget = make_budget(max_input_tokens=8192)
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(model=first_model, journal=journal, budget=budget).runtime
            with pytest.raises(SimulatedProcessStop):
                await runtime.run(request, context)

        replacement_model = FakeModelB()
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(model=replacement_model, journal=journal, budget=budget).runtime
            outcome = await runtime.resume(
                request,
                make_context(run_id="run-second-inflight-model", trace_id="fresh-trace"),
                policy=RecoveryPolicy(retry_unknown_model_call=True),
            )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.state.budget_snapshot.used_model_calls == 3
        assert outcome.state.budget_snapshot.reserved_model_calls == 0
        assert len(replacement_model.requests) == 1

    asyncio.run(scenario())


def test_recovery_crash_after_unknown_model_settlement_does_not_retry_by_default(
    tmp_path,
) -> None:
    class CrashAfterModelFailedJournal(CrashAfterEventJournal):
        async def load_checkpoint(self, run_id: str):
            return await self._journal.load_checkpoint(run_id)

    async def scenario() -> None:
        path = tmp_path / "journal.sqlite3"
        request = make_run_request(client_request_id="crash-after-model-settlement")
        context = make_context(run_id="run-crash-after-model-settlement")
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(model=StopDuringModel(), journal=journal).runtime
            with pytest.raises(SimulatedProcessStop):
                await runtime.run(request, context)

        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(
                model=FakeModelB(),
                journal=CrashAfterModelFailedJournal(journal, EventType.MODEL_FAILED),
            ).runtime
            with pytest.raises(SimulatedProcessStop):
                await runtime.resume(
                    request,
                    make_context(
                        run_id="run-crash-after-model-settlement",
                        trace_id="recovery-one",
                    ),
                )

        unused_model = final_model("must not retry")
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(model=unused_model, journal=journal).runtime
            outcome = await runtime.resume(
                request,
                make_context(
                    run_id="run-crash-after-model-settlement",
                    trace_id="recovery-two",
                ),
            )

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.state.budget_snapshot.used_model_calls == 1
        assert outcome.state.budget_snapshot.reserved_model_calls == 0
        assert unused_model.requests == ()

    asyncio.run(scenario())
