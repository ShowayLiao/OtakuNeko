"""Runtime 入口的 Batch02 验收：Fake A/B、Snapshot、取消/超时/预算与隐私。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from tests.harness.batch02_support import RuntimeHarness, make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import FakeModelA, FakeModelB
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.codec import PayloadTooLargeError, format_utc
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    ModelCompleted,
    ModelRequest,
    ModelResponse,
    ModelStreamEvent,
    ModelStreamFact,
    ModelStreamFailed,
    ModelStreamOpened,
    ProviderCapabilities,
)
from harness_core.contracts.tools import (
    ToolErrorCategory,
    ToolResult,
    ToolStatus,
)
from harness_core.ports.models import ModelCapabilityError, ModelGateway
from harness_core.runtime.cancellation import CancellationToken
from harness_core.runtime.engine import RunAlreadyExists, RunOutcome

CANARY = "CANARY-BATCH02-REASONING-9f4c"


class _CancellingModel:
    def __init__(self, inner: ModelGateway, token: CancellationToken) -> None:
        self._inner = inner
        self._token = token

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._inner.capabilities

    async def infer(self, request: ModelRequest) -> ModelResponse:
        response = await self._inner.infer(request)
        self._token.cancel()
        return response

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        async for fact in self._inner.stream_control(request):
            if isinstance(fact, ModelCompleted):
                self._token.cancel()
            yield fact

    def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        return self._inner.stream(request)


class _RaisingModel:
    def __init__(self, error: Exception) -> None:
        self._error = error
        self.calls = 0

    @property
    def capabilities(self) -> ProviderCapabilities:
        return FakeModelB().capabilities

    async def infer(self, request: ModelRequest) -> ModelResponse:
        self.calls += 1
        raise self._error

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        self.calls += 1
        if request.stream:
            raise self._error
        yield ModelStreamFailed(
            model_call_id=request.model_call_id,
            error_code="unexpected_nonstream_request",
            ordered_offset=0,
        )

    def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        return FakeModelB().stream(request)


class _InvalidCallIdModel:
    def __init__(self) -> None:
        self._inner = FakeModelB()

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._inner.capabilities

    async def infer(self, request: ModelRequest) -> ModelResponse:
        response = await self._inner.infer(request)
        return ModelResponse(
            model_call_id="wrong-call-id",
            provider_id=response.provider_id,
            model_id=response.model_id,
            decision=response.decision,
            finish_reason=response.finish_reason,
            usage=response.usage,
            latency_ms=response.latency_ms,
            safe_error=response.safe_error,
        )

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        yield ModelStreamOpened(
            model_call_id="wrong-call-id",
            provider_id="fake-b",
            ordered_offset=0,
        )

    def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        return self._inner.stream(request)


class _FailingTool:
    def __init__(self) -> None:
        self.invocations: list[object] = []

    async def invoke(self, invocation: object, context: object) -> ToolResult:
        self.invocations.append(invocation)
        invocation_id = invocation.invocation_id
        return ToolResult(
            invocation_id=invocation_id,
            status=ToolStatus.FAILED,
            error_category=ToolErrorCategory.PROVIDER_ERROR,
            error_code="fake_failure",
        )


class _RaisingTool:
    def __init__(self, error: Exception) -> None:
        self.invocations: list[object] = []
        self._error = error

    async def invoke(self, invocation: object, context: object) -> ToolResult:
        self.invocations.append(invocation)
        raise self._error


class _LargeOutputTool:
    def __init__(self) -> None:
        self.invocations: list[object] = []
        self._output: dict[str, object] = {"query": "科幻", "items": ["x" * 100_000]}

    async def invoke(self, invocation: object, context: object) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output=self._output,
        )


class _CanaryTool:
    def __init__(self) -> None:
        self.invocations: list[object] = []
        self.output = {
            "query": "科幻",
            "items": [{"title": "星际牛仔"}],
            "reasoning_content": CANARY,
            "api_key": "sk-batch02-canary",
        }

    async def invoke(self, invocation: object, context: object) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output=self.output,
        )


class _CancellingTool:
    def __init__(self, token: CancellationToken) -> None:
        self.invocations: list[object] = []
        self._token = token

    async def invoke(self, invocation: object, context: object) -> ToolResult:
        self.invocations.append(invocation)
        self._token.cancel()
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"query": "科幻", "items": []},
        )


class _BlockingModel:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self._inner = FakeModelB()

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._inner.capabilities

    async def infer(self, request: ModelRequest) -> ModelResponse:
        self.started.set()
        await asyncio.Future()
        raise AssertionError("unreachable")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        if request.stream:
            self.started.set()
            await asyncio.Future()
        yield ModelStreamFailed(
            model_call_id=request.model_call_id,
            error_code="unexpected_nonstream_request",
            ordered_offset=0,
        )

    def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        return self._inner.stream(request)


class _BlockingTool:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.invocations: list[object] = []

    async def invoke(self, invocation: object, context: object) -> ToolResult:
        self.invocations.append(invocation)
        self.started.set()
        await asyncio.Future()
        raise AssertionError("unreachable")


def _run(
    model: ModelGateway,
    *,
    definitions: object = None,
    tool: object | None = None,
    budget: object | None = None,
    context: object | None = None,
    clock: object | None = None,
) -> tuple[RunOutcome, RuntimeHarness]:
    harness = make_runtime(
        model=model,
        definitions=((FAKE_SEARCH_CAPABILITY,) if definitions is None else definitions),  # type: ignore[arg-type]
        tool=tool,  # type: ignore[arg-type]
        budget=budget,  # type: ignore[arg-type]
        clock=clock,  # type: ignore[arg-type]
    )
    outcome = asyncio.run(
        harness.runtime.run(
            make_run_request(),
            context or make_context(),  # type: ignore[arg-type]
        )
    )
    return outcome, harness


def _event_types(outcome: RunOutcome) -> set[str]:
    return {event.event_type for event in outcome.events}


def _assert_snapshots(outcome: RunOutcome) -> None:
    assert len(outcome.model_requests) == len(outcome.snapshots)
    for request, snapshot in zip(outcome.model_requests, outcome.snapshots, strict=True):
        assert request.context_snapshot_ref == snapshot.snapshot_id
        assert snapshot.snapshot_hash == ContextBuilder.hash_inputs(
            snapshot.blocks,
            snapshot.projected_tool_definitions,
            snapshot.reserved_output_tokens,
            source_versions=snapshot.source_versions,
        )
        assert request.messages == ContextBuilder.messages_from_snapshot(snapshot)
        assert request.tool_definitions == snapshot.projected_tool_definitions


def test_fake_model_a_completes_search_and_final_answer() -> None:
    model = FakeModelA()
    tool = FakeReadOnlySearchTool()
    outcome, harness = _run(model, tool=tool)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert outcome.result.status is RunStatus.SUCCEEDED
    assert outcome.final_answer is not None
    assert len(model.requests) == 2
    assert len(tool.invocations) == 1
    assert len(outcome.steps) == 3
    assert [step.kind.value for step in outcome.steps] == ["model", "tool", "model"]
    assert all(step.status.value == "succeeded" for step in outcome.steps)

    types = _event_types(outcome)
    assert EventType.RUN_STARTED.value in types
    assert EventType.MODEL_STARTED.value in types
    assert EventType.MODEL_COMPLETED.value in types
    assert EventType.TOOL_INTENT.value in types
    assert EventType.TOOL_COMPLETED.value in types
    assert EventType.RUN_COMPLETED.value in types

    _assert_snapshots(outcome)
    assert "星际牛仔" in outcome.model_requests[1].messages[-1].content
    assert outcome.observations[0].status is ToolStatus.SUCCEEDED

    invocation_event = next(
        event for event in outcome.events if event.event_type == EventType.TOOL_INTENT.value
    )
    assert invocation_event.invocation_id is not None
    intent = asyncio.run(harness.journal.load_invocation(invocation_event.invocation_id))
    result = asyncio.run(harness.journal.load_result(invocation_event.invocation_id))
    assert intent is not None
    assert result is not None
    assert intent.trusted_principal_id == "user-1"
    assert result.status is ToolStatus.SUCCEEDED


def test_fake_model_b_replaces_model_without_loop_change() -> None:
    model = FakeModelB()
    outcome, _ = _run(model)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(model.requests) == 1
    assert len(outcome.steps) == 1
    assert [event.event_type for event in outcome.events].count(EventType.TOOL_INTENT.value) == 0
    _assert_snapshots(outcome)


def test_cancel_before_start_makes_no_calls() -> None:
    model = FakeModelA()
    tool = FakeReadOnlySearchTool()
    harness = make_runtime(model=model, tool=tool)
    token = CancellationToken()
    token.cancel()

    outcome = asyncio.run(
        harness.runtime.run(make_run_request(), make_context(), cancellation=token)
    )

    assert outcome.state.status is RunStatus.CANCELLED
    assert model.requests == ()
    assert tool.invocations == ()
    assert EventType.RUN_CANCELLED.value in _event_types(outcome)


def test_cancel_during_model_prevents_tool_dispatch() -> None:
    token = CancellationToken()
    model = _CancellingModel(FakeModelA(), token)
    tool = FakeReadOnlySearchTool()
    harness = make_runtime(model=model, tool=tool)

    outcome = asyncio.run(
        harness.runtime.run(make_run_request(), make_context(), cancellation=token)
    )

    assert outcome.state.status is RunStatus.CANCELLED
    assert tool.invocations == ()
    assert len(outcome.model_requests) == 1
    assert EventType.TOOL_INTENT.value not in _event_types(outcome)


def test_runtime_cancel_interrupts_a_blocked_model_call() -> None:
    async def scenario() -> tuple[RunOutcome, RuntimeHarness]:
        model = _BlockingModel()
        harness = make_runtime(model=model)
        request = make_run_request()
        context = make_context()
        running = asyncio.create_task(harness.runtime.run(request, context))
        await asyncio.wait_for(model.started.wait(), timeout=1)
        await harness.runtime.cancel(context.run_id)
        return await asyncio.wait_for(running, timeout=1), harness

    outcome, harness = asyncio.run(scenario())

    assert outcome.state.status is RunStatus.CANCELLED
    assert asyncio.run(harness.journal.load_run(outcome.state.run_id)) == outcome.state
    assert outcome.steps[0].status.value == "cancelled"
    assert EventType.RUN_CANCELLED.value in _event_types(outcome)


def test_run_deadline_interrupts_a_blocked_model_call() -> None:
    async def scenario() -> tuple[RunOutcome, RuntimeHarness]:
        model = _BlockingModel()
        harness = make_runtime(model=model)
        request = make_run_request()
        deadline = format_utc(datetime.now(UTC) + timedelta(milliseconds=40))
        context = make_context(deadline=deadline)
        outcome = await asyncio.wait_for(harness.runtime.run(request, context), timeout=1)
        return outcome, harness

    outcome, harness = asyncio.run(scenario())

    assert outcome.state.status is RunStatus.TIMED_OUT
    assert asyncio.run(harness.journal.load_run(outcome.state.run_id)) == outcome.state
    assert outcome.steps[0].status.value == "timed_out"
    assert EventType.RUN_TIMED_OUT.value in _event_types(outcome)


def test_external_task_cancel_terminalizes_a_blocked_model_run() -> None:
    async def scenario() -> tuple[object, RuntimeHarness]:
        model = _BlockingModel()
        harness = make_runtime(model=model)
        context = make_context()
        running = asyncio.create_task(harness.runtime.run(make_run_request(), context))
        await asyncio.wait_for(model.started.wait(), timeout=1)
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        state = await harness.journal.load_run(context.run_id)
        return state, harness

    state, _ = asyncio.run(scenario())

    assert state is not None
    assert state.status is RunStatus.CANCELLED
    assert state.budget_snapshot.reserved_model_calls == 0


def test_external_task_cancel_records_a_blocked_tool_result() -> None:
    async def scenario() -> tuple[object, RuntimeHarness, _BlockingTool, str]:
        model = FakeModelA()
        tool = _BlockingTool()
        harness = make_runtime(model=model, tool=tool)
        context = make_context()
        running = asyncio.create_task(harness.runtime.run(make_run_request(), context))
        await asyncio.wait_for(tool.started.wait(), timeout=1)
        invocation_id = tool.invocations[0].invocation_id
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        state = await harness.journal.load_run(context.run_id)
        return state, harness, tool, invocation_id

    state, harness, _, invocation_id = asyncio.run(scenario())

    assert state is not None
    assert state.status is RunStatus.CANCELLED
    assert state.budget_snapshot.reserved_tool_calls == 0
    result = asyncio.run(harness.journal.load_result(invocation_id))
    assert result is not None
    assert result.status is ToolStatus.CANCELLED


def test_tool_timeout_interrupts_the_call_and_records_its_result() -> None:
    model = FakeModelA()
    tool = _BlockingTool()
    definition = replace(
        FAKE_SEARCH_CAPABILITY,
        timeout_seconds=0.02,
    )
    outcome, harness = _run(model, tool=tool, definitions=(definition,))

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(outcome.model_requests) == 2
    assert outcome.observations[0].status is ToolStatus.TIMED_OUT
    assert outcome.steps[1].status.value == "timed_out"
    assert EventType.TOOL_FAILED.value in _event_types(outcome)
    invocation = asyncio.run(harness.journal.load_invocation(tool.invocations[0].invocation_id))
    result = asyncio.run(harness.journal.load_result(tool.invocations[0].invocation_id))
    assert invocation is not None
    assert result is not None
    assert result.status is ToolStatus.TIMED_OUT


def test_runtime_cancel_interrupts_a_blocked_tool_without_next_model_call() -> None:
    async def scenario() -> tuple[RunOutcome, RuntimeHarness, _BlockingTool]:
        token = CancellationToken()
        model = FakeModelA()
        tool = _BlockingTool()
        harness = make_runtime(model=model, tool=tool)
        request = make_run_request()
        context = make_context()
        running = asyncio.create_task(harness.runtime.run(request, context, cancellation=token))
        await asyncio.wait_for(tool.started.wait(), timeout=1)
        token.cancel()
        outcome = await asyncio.wait_for(running, timeout=1)
        return outcome, harness, tool

    outcome, harness, tool = asyncio.run(scenario())

    assert outcome.state.status is RunStatus.CANCELLED
    assert len(outcome.model_requests) == 1
    result = asyncio.run(harness.journal.load_result(tool.invocations[0].invocation_id))
    assert result is not None
    assert result.status is ToolStatus.CANCELLED
    assert EventType.RUN_CANCELLED.value in _event_types(outcome)


def test_cancel_during_tool_prevents_next_model_call() -> None:
    token = CancellationToken()
    model = FakeModelA()
    tool = _CancellingTool(token)
    harness = make_runtime(model=model, tool=tool)
    outcome = asyncio.run(
        harness.runtime.run(make_run_request(), make_context(), cancellation=token)
    )

    assert outcome.state.status is RunStatus.CANCELLED
    assert len(tool.invocations) == 1
    assert len(outcome.model_requests) == 1
    assert EventType.TOOL_COMPLETED.value in _event_types(outcome)


def test_deadline_expired_before_model_call_times_out() -> None:
    model = FakeModelA()
    context = make_context(deadline="2000-01-01T00:00:00Z")
    outcome, _ = _run(model, context=context)

    assert outcome.state.status is RunStatus.TIMED_OUT
    assert model.requests == ()
    assert EventType.RUN_TIMED_OUT.value in _event_types(outcome)


def test_tool_budget_exhausted_before_dispatch() -> None:
    model = FakeModelA()
    tool = FakeReadOnlySearchTool()
    outcome, _ = _run(model, tool=tool, budget=make_budget(max_tool_calls=0))

    # 工具硬额度为 0：提案按未执行拒绝，Runtime 保留 Step 让模型收尾。
    assert outcome.state.status is RunStatus.SUCCEEDED
    assert tool.invocations == ()
    assert len(model.requests) == 2
    rejections = [
        event.payload for event in outcome.events if event.event_type == EventType.TOOL_FAILED.value
    ]
    assert len(rejections) == 1
    assert rejections[0]["status"] == ToolStatus.REJECTED.value
    assert rejections[0]["error_code"] == "budget_exhausted"
    assert rejections[0]["error_category"] == ToolErrorCategory.BUDGET.value


def test_model_capability_error_fails_without_tool_call() -> None:
    model = _RaisingModel(ModelCapabilityError("unsupported"))
    tool = FakeReadOnlySearchTool()
    outcome, _ = _run(model, tool=tool)

    assert outcome.state.status is RunStatus.FAILED
    assert outcome.result.safe_error_code == "model_capability_unsupported"
    assert tool.invocations == ()
    assert EventType.MODEL_FAILED.value in _event_types(outcome)
    assert EventType.RUN_FAILED.value in _event_types(outcome)


def test_invalid_model_response_fails_without_tool_call() -> None:
    model = _InvalidCallIdModel()
    tool = FakeReadOnlySearchTool()
    outcome, _ = _run(model, tool=tool)

    assert outcome.state.status is RunStatus.FAILED
    assert outcome.result.safe_error_code == "invalid_model_response"
    assert outcome.steps[0].status.value == "failed"
    assert tool.invocations == ()


def test_tool_failure_becomes_untrusted_observation_then_final() -> None:
    model = FakeModelA()
    tool = _FailingTool()
    outcome, _ = _run(model, tool=tool)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(tool.invocations) == 1
    assert outcome.observations[0].status is ToolStatus.FAILED
    assert EventType.TOOL_FAILED.value in _event_types(outcome)
    assert outcome.final_answer is not None


def test_oversized_tool_adapter_result_is_normalized() -> None:
    model = FakeModelA()
    tool = _RaisingTool(PayloadTooLargeError("too large"))
    outcome, _ = _run(model, tool=tool)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(tool.invocations) == 1
    failed_event = next(
        event for event in outcome.events if event.event_type == EventType.TOOL_FAILED.value
    )
    assert failed_event.payload["error_code"] == "output_too_large"
    assert outcome.observations[0].status is ToolStatus.FAILED


def test_large_tool_output_is_explicitly_compacted_within_context_capacity() -> None:
    model = FakeModelA()
    tool = _LargeOutputTool()
    tool._output["items"] = [{"title": "x" * 100_000}]
    outcome, _ = _run(model, tool=tool)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert outcome.snapshots[-1].truncation_actions
    assert "lossy_context_compaction" in outcome.snapshots[-1].warnings
    assert len(tool.invocations) == 1
    assert len(outcome.model_requests) == 2


def test_terminal_state_cannot_be_rewritten() -> None:
    harness = make_runtime(model=FakeModelB())
    request = make_run_request()
    context = make_context()
    outcome = asyncio.run(harness.runtime.run(request, context))
    before = outcome.state

    after_cancel = asyncio.run(harness.runtime.cancel(context.run_id))
    assert after_cancel == before
    with pytest.raises(RunAlreadyExists):
        asyncio.run(harness.runtime.run(request, context))
    assert asyncio.run(harness.journal.load_run(context.run_id)) == before


def test_sensitive_tool_output_canary_is_removed_before_observation_and_events() -> None:
    model = FakeModelA()
    tool = _CanaryTool()
    outcome, _ = _run(model, tool=tool)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert CANARY not in outcome.observations[0].content
    assert CANARY not in outcome.model_requests[1].messages[-1].content
    serialized = json.dumps(
        [event.to_dict() for event in outcome.events],
        ensure_ascii=False,
    )
    assert CANARY not in serialized
    assert "sk-batch02-canary" not in serialized
