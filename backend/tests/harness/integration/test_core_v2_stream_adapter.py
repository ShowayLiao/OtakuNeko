"""Provider and Runtime behavior for the W4 model control stream."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA, FakeModelB
from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.streaming import iter_sse_data
from harness_core.contracts.codec import MAX_EVENT_PAYLOAD_BYTES, payload_size
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    ModelCompleted,
    ModelRequest,
    ModelResponse,
    ModelStreamEvent,
    ModelStreamFact,
    ModelStreamFailed,
    ModelStreamOpened,
    ModelTextDelta,
    ModelToolCallChunk,
    StreamEventKind,
    ToolProposalReady,
)
from harness_core.contracts.tools import ToolDefinitionProjection
from harness_core.ports.models import ModelGateway

FIXTURES = Path(__file__).parents[1] / "fixtures/model_protocol"


def request(*, stream: bool, tools: tuple[ToolDefinitionProjection, ...] = ()) -> ModelRequest:
    required = frozenset({"stream"}) if stream else frozenset()
    if tools:
        required |= frozenset({"tools"})
    return ModelRequest(
        model_call_id="model-stream-1",
        run_id="run-stream-1",
        trace_id="trace-stream-1",
        messages=(
            ContextMessage(
                role=MessageRole.USER,
                content="search",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-1"),
            ),
        ),
        tool_definitions=tools,
        required_provider_features=required,
        stream=stream,
    )


def make_tool() -> ToolDefinitionProjection:
    return ToolDefinitionProjection(
        capability_id="anime-search",
        capability_version="1.2.0",
        action_id="search",
        description="Search anime",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    )


def sse_body(*payloads: dict[str, object]) -> bytes:
    frames = [f"data: {json.dumps(payload)}\n\n" for payload in payloads]
    return ("".join(frames) + "data: [DONE]\n\n").encode()


def gateway_for(
    handler,
    *,
    supports_parallel_tool_calls: bool = False,
    max_stream_content_bytes: int | None = None,
    max_stream_frames: int | None = None,
) -> tuple[ChatCompletionsModelGateway, httpx.AsyncClient]:
    stream_limits: dict[str, int] = {}
    if max_stream_content_bytes is not None:
        stream_limits["max_stream_content_bytes"] = max_stream_content_bytes
    if max_stream_frames is not None:
        stream_limits["max_stream_frames"] = max_stream_frames
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(
        config=ChatCompletionsConfig(
            endpoint_url="https://provider.example/v1/chat/completions",
            model="fixture-model",
            provider_id="fixture-provider",
            api_key="private-key",
            **stream_limits,
        ),
        feature_profile=ChatCompletionsFeatureProfile(
            supports_tools=True,
            supports_stream=True,
            supports_parallel_tool_calls=supports_parallel_tool_calls,
        ),
        client=client,
    )
    return gateway, client


def test_chat_completions_defers_tool_readiness_until_response_finality() -> None:
    body = (FIXTURES / "chat_completion_tool_stream.sse").read_bytes()

    async def scenario() -> list[ModelStreamFact]:
        gateway, client = gateway_for(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            )
        )
        try:
            return [
                fact
                async for fact in gateway.stream_control(request(stream=True, tools=(make_tool(),)))
            ]
        finally:
            await client.aclose()

    facts = asyncio.run(scenario())
    names = [type(fact).__name__ for fact in facts]
    unsupported = names.index("ProviderToolBlockFinalityUnsupported")
    ready = names.index("ToolProposalReady")
    completed = names.index("ModelCompleted")

    assert names[0] == "ModelStreamOpened"
    assert unsupported < ready < completed
    assert "ModelToolCallBlockClosed" not in names
    proposal = next(fact for fact in facts if isinstance(fact, ToolProposalReady))
    assert proposal.proposal.arguments == {"query": "science fiction"}
    terminal = facts[completed]
    assert terminal.response.decision.proposals == (proposal.proposal,)


def test_streamed_terminal_semantics_match_non_streamed_inference() -> None:
    stream_body = (FIXTURES / "chat_completion_tool_stream.sse").read_bytes()
    infer_body = json.loads((FIXTURES / "chat_completion_tool.json").read_text(encoding="utf-8"))
    infer_body["choices"][0]["message"]["tool_calls"][0]["id"] = "call-stream-1"

    def handler(request_message: httpx.Request) -> httpx.Response:
        if json.loads(request_message.content).get("stream"):
            return httpx.Response(
                200, content=stream_body, headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(200, json=infer_body)

    async def scenario():
        gateway, client = gateway_for(handler)
        try:
            expected = await gateway.infer(request(stream=False, tools=(make_tool(),)))
            facts = [
                fact
                async for fact in gateway.stream_control(request(stream=True, tools=(make_tool(),)))
            ]
            terminal = next(fact for fact in facts if type(fact).__name__ == "ModelCompleted")
            return expected, terminal.response
        finally:
            await client.aclose()

    expected, actual = asyncio.run(scenario())
    assert actual.model_call_id == expected.model_call_id
    assert actual.provider_id == expected.provider_id
    assert actual.model_id == expected.model_id
    assert actual.decision == expected.decision
    assert actual.finish_reason is expected.finish_reason
    assert actual.usage == expected.usage


def test_public_text_deltas_are_split_under_the_safe_payload_limit() -> None:
    content = ("\x00雪🙂") * 8_000
    body = sse_body(
        {"choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    )

    async def scenario() -> list[ModelStreamEvent]:
        gateway, client = gateway_for(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            )
        )
        try:
            return [event async for event in gateway.stream(request(stream=True))]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    text_events = [event for event in events if event.kind is StreamEventKind.TEXT_DELTA]
    assert len(text_events) > 1
    assert "".join(event.safe_payload["text"] for event in text_events) == content
    assert all(len(event.safe_payload["text"].encode("utf-8")) <= 4_096 for event in text_events)
    assert all(payload_size(event.safe_payload) <= MAX_EVENT_PAYLOAD_BYTES for event in text_events)


def test_chat_completions_bounds_total_model_stream_buffer() -> None:
    large_delta = "x" * 600_000
    body = sse_body(
        {"choices": [{"index": 0, "delta": {"content": large_delta}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {"content": large_delta}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    )

    async def scenario() -> list[ModelStreamFact]:
        gateway, client = gateway_for(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            ),
            max_stream_content_bytes=1_048_576,
        )
        try:
            return [fact async for fact in gateway.stream_control(request(stream=True))]
        finally:
            await client.aclose()

    facts = asyncio.run(scenario())
    assert isinstance(facts[-1], ModelStreamFailed)
    assert facts[-1].error_code == "provider_stream_limit_exceeded"
    assert facts[-1].limit == "bytes"
    assert facts[-1].frames == 2
    assert facts[-1].content_bytes == 1_200_000
    assert not any(isinstance(fact, ModelCompleted) for fact in facts)


def test_chat_completions_bounds_stream_frame_count() -> None:
    body = sse_body(*({"choices": []} for _ in range(4_097)))

    async def scenario() -> list[ModelStreamFact]:
        gateway, client = gateway_for(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            ),
            max_stream_frames=4_096,
        )
        try:
            return [fact async for fact in gateway.stream_control(request(stream=True))]
        finally:
            await client.aclose()

    facts = asyncio.run(scenario())
    assert isinstance(facts[-1], ModelStreamFailed)
    assert facts[-1].error_code == "provider_stream_limit_exceeded"
    assert facts[-1].limit == "frames"
    assert facts[-1].frames == 4_097
    assert not any(isinstance(fact, ModelCompleted) for fact in facts)


def test_chat_completions_accepts_content_over_previous_one_mib_cap() -> None:
    large_delta = "x" * 600_000
    body = sse_body(
        {"choices": [{"index": 0, "delta": {"content": large_delta}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {"content": large_delta}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    )

    async def scenario() -> list[ModelStreamFact]:
        gateway, client = gateway_for(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            )
        )
        try:
            return [fact async for fact in gateway.stream_control(request(stream=True))]
        finally:
            await client.aclose()

    facts = asyncio.run(scenario())
    completed = next(fact for fact in facts if isinstance(fact, ModelCompleted))
    final = completed.response.decision.final
    assert final is not None
    assert len(final.content) == 1_200_000
    assert not any(isinstance(fact, ModelStreamFailed) for fact in facts)


def test_chat_completions_accepts_more_than_previous_frame_count() -> None:
    body = sse_body(
        {"choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": None}]},
        *({"choices": []} for _ in range(4_999)),
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    )

    async def scenario() -> list[ModelStreamFact]:
        gateway, client = gateway_for(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            )
        )
        try:
            return [fact async for fact in gateway.stream_control(request(stream=True))]
        finally:
            await client.aclose()

    facts = asyncio.run(scenario())
    completed = next(fact for fact in facts if isinstance(fact, ModelCompleted))
    final = completed.response.decision.final
    assert final is not None
    assert final.content == "ok"
    assert not any(isinstance(fact, ModelStreamFailed) for fact in facts)


def test_chat_completions_bounds_tool_proposal_count() -> None:
    tool_calls = [
        {
            "index": index,
            "id": f"call-{index}",
            "type": "function",
            "function": {"name": "tool_0", "arguments": '{"query":"x"}'},
        }
        for index in range(65)
    ]
    body = sse_body(
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {"tool_calls": tool_calls},
                    "finish_reason": "tool_calls",
                }
            ]
        }
    )

    async def scenario() -> list[ModelStreamFact]:
        gateway, client = gateway_for(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            ),
            supports_parallel_tool_calls=True,
        )
        try:
            return [
                fact
                async for fact in gateway.stream_control(request(stream=True, tools=(make_tool(),)))
            ]
        finally:
            await client.aclose()

    facts = asyncio.run(scenario())
    assert isinstance(facts[-1], ModelStreamFailed)
    assert not any(isinstance(fact, ModelCompleted) for fact in facts)


class _GatedSSEStream(httpx.AsyncByteStream):
    def __init__(self, release_terminal: asyncio.Event) -> None:
        self._release_terminal = release_terminal

    async def __aiter__(self) -> AsyncIterator[bytes]:
        text_chunk = {
            "choices": [{"index": 0, "delta": {"content": "hello"}, "finish_reason": None}]
        }
        terminal_chunk = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
        yield f"data: {json.dumps(text_chunk)}\n\n".encode()
        await self._release_terminal.wait()
        yield f"data: {json.dumps(terminal_chunk)}\n\n".encode()
        yield b"data: [DONE]\n\n"

    async def aclose(self) -> None:
        return None


def test_runtime_model_text_is_available_before_terminal_fact() -> None:
    async def scenario():
        release_terminal = asyncio.Event()
        gateway, client = gateway_for(
            lambda _: httpx.Response(
                200,
                stream=_GatedSSEStream(release_terminal),
                headers={"content-type": "text/event-stream"},
            )
        )
        stream = gateway.stream_control(request(stream=True))
        try:
            opened = await asyncio.wait_for(anext(stream), timeout=1)
            delta = await asyncio.wait_for(anext(stream), timeout=1)
            assert type(opened).__name__ == "ModelStreamOpened"
            assert isinstance(delta, ModelTextDelta)
            assert delta.text == "hello"
            assert not release_terminal.is_set()
            release_terminal.set()
            remaining = [fact async for fact in stream]
            assert type(remaining[-1]).__name__ == "ModelCompleted"
        finally:
            release_terminal.set()
            await stream.aclose()
            await client.aclose()

    asyncio.run(scenario())


def test_runtime_receives_chat_adapter_progress_before_provider_completion() -> None:
    async def scenario() -> None:
        release_terminal = asyncio.Event()
        gateway, client = gateway_for(
            lambda _: httpx.Response(
                200,
                stream=_GatedSSEStream(release_terminal),
                headers={"content-type": "text/event-stream"},
            )
        )
        harness = make_runtime(model=gateway)
        received: list[ModelStreamEvent] = []
        progress_received = asyncio.Event()

        async def progress_sink(event: ModelStreamEvent) -> None:
            received.append(event)
            progress_received.set()

        try:
            run = asyncio.create_task(
                harness.runtime.run(
                    make_run_request(),
                    make_context(),
                    progress_sink=progress_sink,
                )
            )
            await asyncio.wait_for(progress_received.wait(), timeout=1)
            assert received[0].safe_payload == {"text": "hello"}
            assert not run.done()

            release_terminal.set()
            outcome = await asyncio.wait_for(run, timeout=1)
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert outcome.final_answer is not None
            assert outcome.final_answer.content == "hello"
        finally:
            release_terminal.set()
            await client.aclose()

    asyncio.run(scenario())


class _PauseAfterProposal:
    def __init__(self, inner: ModelGateway) -> None:
        self._inner = inner
        self.proposal_ready = asyncio.Event()
        self.release = asyncio.Event()
        self._paused = False

    @property
    def capabilities(self):
        return self._inner.capabilities

    async def infer(self, request: ModelRequest):
        raise AssertionError("Runtime must use the internal control stream")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        async for fact in self._inner.stream_control(request):
            yield fact
            if isinstance(fact, ToolProposalReady) and not self._paused:
                self._paused = True
                self.proposal_ready.set()
                await self.release.wait()

    def stream(self, request: ModelRequest):
        return self._inner.stream(request)


def test_runtime_never_dispatches_a_ready_proposal_before_model_completed() -> None:
    async def scenario() -> None:
        model = _PauseAfterProposal(FakeModelA())
        harness = make_runtime(model=model)
        context = make_context()
        run = asyncio.create_task(harness.runtime.run(make_run_request(), context))

        await asyncio.wait_for(model.proposal_ready.wait(), timeout=1)
        assert harness.tool.invocations == ()
        model.release.set()
        outcome = await asyncio.wait_for(run, timeout=2)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(harness.tool.invocations) == 1
        assert all(request.stream for request in outcome.model_requests)

    asyncio.run(scenario())


class _ReadyWithoutBlockCloseModel:
    def __init__(self) -> None:
        self._delegate = FakeModelA()

    @property
    def capabilities(self):
        return self._delegate.capabilities

    async def infer(self, request: ModelRequest):
        raise AssertionError("Runtime must use the internal control stream")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        response = await self._delegate.infer(request)
        proposal = response.decision.proposals[0]
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id=response.provider_id,
            ordered_offset=0,
        )
        yield ModelToolCallChunk(
            model_call_id=request.model_call_id,
            proposal_index=0,
            provider_tool_id=proposal.proposal_id,
            tool_name_delta=proposal.action_id,
            arguments_delta=json.dumps(
                dict(proposal.arguments), ensure_ascii=False, separators=(",", ":")
            ),
            ordered_offset=1,
        )
        yield ToolProposalReady(
            model_call_id=request.model_call_id,
            proposal_index=0,
            proposal=proposal,
            provider_tool_id=proposal.proposal_id,
            ordered_offset=2,
        )
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=response,
            ordered_offset=3,
        )

    def stream(self, request: ModelRequest):
        return self._delegate.stream(request)


def test_runtime_rejects_ready_proposal_without_protocol_block_close() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=_ReadyWithoutBlockCloseModel())
        outcome = await harness.runtime.run(make_run_request(), make_context())

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.result.safe_error_code == "model_protocol_conflict"
        assert harness.tool.invocations == ()

    asyncio.run(scenario())


class _CompletedThenFailureModel:
    def __init__(self) -> None:
        self._delegate = FakeModelB()

    @property
    def capabilities(self):
        return self._delegate.capabilities

    async def infer(self, request: ModelRequest):
        raise AssertionError("Runtime must use the internal control stream")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        response = await self._delegate.infer(request)
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id=response.provider_id,
            ordered_offset=0,
        )
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=response,
            ordered_offset=1,
        )
        yield ModelStreamFailed(
            model_call_id=request.model_call_id,
            error_code="provider_protocol_error",
            ordered_offset=2,
        )

    def stream(self, request: ModelRequest):
        return self._delegate.stream(request)


def test_runtime_rejects_facts_after_model_completed() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=_CompletedThenFailureModel())
        outcome = await harness.runtime.run(make_run_request(), make_context())

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.final_answer is None
        assert outcome.result.safe_error_code == "model_protocol_conflict"

    asyncio.run(scenario())


class _StreamLimitFailureModel:
    def __init__(self) -> None:
        self._delegate = FakeModelB()

    @property
    def capabilities(self):
        return self._delegate.capabilities

    async def infer(self, request: ModelRequest):
        raise AssertionError("Runtime must use the internal control stream")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="limit-failure",
            ordered_offset=0,
        )
        yield ModelStreamFailed(
            model_call_id=request.model_call_id,
            error_code="provider_stream_limit_exceeded",
            ordered_offset=1,
            limit="bytes",
            frames=3,
            content_bytes=99,
        )

    def stream(self, request: ModelRequest):
        return self._delegate.stream(request)


def test_runtime_reports_stream_limit_diagnostics() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=_StreamLimitFailureModel())
        outcome = await harness.runtime.run(make_run_request(), make_context())

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.result.safe_error_code == "provider_stream_limit_exceeded"
        failures = [event for event in outcome.events if event.event_type == "model.failed"]
        assert failures
        payload = failures[-1].payload
        assert payload["error_code"] == "provider_stream_limit_exceeded"
        assert payload["limit"] == "bytes"
        assert payload["frames"] == 3
        assert payload["content_bytes"] == 99

    asyncio.run(scenario())


def test_sse_parser_bounds_each_accumulated_provider_frame() -> None:
    async def lines() -> AsyncIterator[str]:
        yield "data: " + ("x" * (1_048_576 + 1))
        yield ""

    async def scenario() -> None:
        with pytest.raises(ValueError, match="SSE data frame exceeds"):
            _ = [frame async for frame in iter_sse_data(lines())]

    asyncio.run(scenario())


class _PausedTextModel:
    def __init__(self) -> None:
        self._delegate = FakeModelB()
        self.delta_sent = asyncio.Event()
        self.release_terminal = asyncio.Event()

    @property
    def capabilities(self):
        return self._delegate.capabilities

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("Runtime must consume the control stream")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="paused-text",
            ordered_offset=0,
        )
        yield ModelTextDelta(
            model_call_id=request.model_call_id,
            text="temporary progress",
            ordered_offset=1,
        )
        self.delta_sent.set()
        await self.release_terminal.wait()
        response = await self._delegate.infer(request)
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=response,
            ordered_offset=2,
        )

    def stream(self, request: ModelRequest):
        return self._delegate.stream(request)


def test_runtime_publishes_safe_progress_without_waiting_for_slow_subscriber() -> None:
    async def scenario() -> None:
        model = _PausedTextModel()
        harness = make_runtime(model=model)
        context = make_context()
        received: list[ModelStreamEvent] = []
        sink_started = asyncio.Event()
        release_sink = asyncio.Event()

        async def slow_sink(event: ModelStreamEvent) -> None:
            received.append(event)
            sink_started.set()
            await release_sink.wait()

        try:
            run = asyncio.create_task(
                harness.runtime.run(
                    make_run_request(),
                    context,
                    progress_sink=slow_sink,
                )
            )
            await asyncio.wait_for(model.delta_sent.wait(), timeout=1)
            await asyncio.wait_for(sink_started.wait(), timeout=1)
            assert received[0].kind is StreamEventKind.TEXT_DELTA
            assert received[0].safe_payload == {"text": "temporary progress"}
            assert not run.done()

            model.release_terminal.set()
            outcome = await asyncio.wait_for(run, timeout=1)
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert outcome.final_answer is not None
            assert outcome.final_answer.content == "建议先看看《攻壳机动队》。"
            assert all(event.event_type != "model.progress" for event in outcome.events)
        finally:
            model.release_terminal.set()
            release_sink.set()

    asyncio.run(scenario())


def test_runtime_progress_subscriber_disconnect_does_not_cancel_run() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=FakeModelB())

        async def disconnected_sink(_event: ModelStreamEvent) -> None:
            raise RuntimeError("subscriber disconnected")

        outcome = await harness.runtime.run(
            make_run_request(),
            make_context(),
            progress_sink=disconnected_sink,
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.final_answer is not None

    asyncio.run(scenario())
