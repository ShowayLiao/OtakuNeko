"""Chat Completions SSE assembly and truncation behavior."""

import asyncio
import json
from pathlib import Path

import httpx
from tests.harness.model_enforcement_support import assert_runtime_rejects_arguments

from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import (
    ModelCompleted,
    ModelRequest,
    ModelStreamFailed,
    StreamEventKind,
    ToolProposalReady,
    UsageAvailability,
)
from harness_core.contracts.tools import ToolDefinitionProjection

FIXTURES = Path(__file__).parents[1] / "fixtures/model_protocol"


def request(*, tools=()):
    return ModelRequest(
        model_call_id="model-stream-1",
        run_id="run-stream-1",
        trace_id="trace-stream-1",
        messages=(
            ContextMessage(
                role=MessageRole.USER,
                content="hello",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input"),
            ),
        ),
        tool_definitions=tools,
        required_provider_features=frozenset({"stream"})
        | (frozenset({"tools"}) if tools else frozenset()),
        stream=True,
    )


def make_tool():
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


def gateway_for(body):
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            )
        )
    )
    gateway = ChatCompletionsModelGateway(
        config=ChatCompletionsConfig(
            endpoint_url="https://provider.example/v1/chat/completions",
            model="fixture-model",
            provider_id="fixture-provider",
            api_key="private-key",
        ),
        feature_profile=ChatCompletionsFeatureProfile(
            supports_tools=True,
            supports_stream=True,
            usage_availability=UsageAvailability.AVAILABLE,
        ),
        client=client,
    )
    return gateway, client


def test_text_stream_drops_provider_reasoning_and_preserves_completion():
    body = (FIXTURES / "chat_completion_stream.sse").read_bytes()

    async def scenario():
        gateway, client = gateway_for(body)
        try:
            return [event async for event in gateway.stream(request())]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    assert [event.kind for event in events] == [
        StreamEventKind.TEXT_DELTA,
        StreamEventKind.TEXT_DELTA,
        StreamEventKind.COMPLETED,
    ]
    assert "".join(event.safe_payload["text"] for event in events[:-1]) == "hello world"
    assert all(
        "reasoning" not in event.safe_payload and "reasoning_content" not in event.safe_payload
        for event in events
    )
    assert events[-1].safe_payload["finish_reason"] == "stop"
    assert events[-1].safe_payload["usage"] == {
        "input_tokens": 7,
        "output_tokens": 2,
        "total_tokens": 9,
    }
    assert [event.ordered_offset for event in events] == [0, 1, 2]


def test_private_tool_proposal_is_emitted_only_after_response_finality():
    body = (FIXTURES / "chat_completion_tool_stream.sse").read_bytes()

    async def scenario():
        gateway, client = gateway_for(body)
        try:
            return [fact async for fact in gateway.stream_control(request(tools=(make_tool(),)))]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    names = [type(event).__name__ for event in events]
    assert names.index("ProviderToolBlockFinalityUnsupported") < names.index("ToolProposalReady")
    assert names.index("ToolProposalReady") < names.index("ModelCompleted")
    proposal = next(event for event in events if isinstance(event, ToolProposalReady)).proposal
    assert proposal.proposal_id == "call-stream-1"
    assert proposal.capability_id == "anime-search"
    assert proposal.arguments == {"query": "science fiction"}


def test_large_streamed_tool_arguments_remain_in_bounded_private_proposal():
    arguments = json.dumps({"query": "x" * 40_000}, separators=(",", ":"))
    completion = {
        "id": "chatcmpl-large-tool",
        "model": "fixture-model",
        "choices": [
            {
                "index": 0,
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call-large-tool",
                            "type": "function",
                            "function": {"name": "tool_0", "arguments": arguments},
                        }
                    ]
                },
                "finish_reason": "tool_calls",
            }
        ],
    }
    body = (
        "data: " + json.dumps(completion, separators=(",", ":")) + "\n\ndata: [DONE]\n\n"
    ).encode("utf-8")

    async def scenario():
        gateway, client = gateway_for(body)
        try:
            return [fact async for fact in gateway.stream_control(request(tools=(make_tool(),)))]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    proposals = [event.proposal for event in events if isinstance(event, ToolProposalReady)]
    assert len(proposals) == 1
    assert proposals[0].proposal_id == "call-large-tool"
    assert len(proposals[0].arguments["query"]) == 40_000
    assert type(events[-1]).__name__ == "ModelCompleted"


def test_truncated_stream_never_emits_completed_or_partial_tool_proposal():
    body = (
        b'data: {"id":"chatcmpl-truncated","model":"fixture-model",'
        b'"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,'
        b'"id":"call-partial","function":{"name":"tool_0",'
        b'"arguments":"{\\"query\\":"}}]},"finish_reason":null}]}\n\n'
    )

    async def scenario():
        gateway, client = gateway_for(body)
        try:
            return [fact async for fact in gateway.stream_control(request(tools=(make_tool(),)))]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    assert events
    assert isinstance(events[-1], ModelStreamFailed)
    assert all(type(event).__name__ != "ModelCompleted" for event in events)
    assert all(not isinstance(event, ToolProposalReady) for event in events)


def test_streamed_tool_arguments_are_rejected_by_runtime_before_dispatch():
    body = (
        b'data: {"id":"chatcmpl-invalid-arguments","model":"fixture-model",'
        b'"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call-invalid",'
        b'"function":{"name":"tool_0","arguments":"{\\"unexpected\\":true}"}}]},'
        b'"finish_reason":"tool_calls"}]}'
        b"\n\ndata: [DONE]\n\n"
    )

    async def scenario():
        gateway, client = gateway_for(body)
        try:
            return [fact async for fact in gateway.stream_control(request(tools=(make_tool(),)))]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    assert events
    assert isinstance(events[-1], ModelCompleted)
    proposals = [event for event in events if isinstance(event, ToolProposalReady)]
    assert len(proposals) == 1
    proposal = proposals[0].proposal
    assert dict(proposal.arguments) == {"unexpected": True}
    # Adapter 只做结构解析并发出提案事件；Schema 强制在 Executor 派发前完成，
    # 因此该提案永远不会变成可执行的 ToolInvocation。
    assert_runtime_rejects_arguments(make_tool().input_schema, proposal.arguments)
