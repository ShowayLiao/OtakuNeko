from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.errors import ProviderRateLimitError, ProviderTimeoutError
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import (
    DecisionKind,
    ModelRequest,
    StreamEventKind,
)
from harness_core.contracts.tools import ToolDefinitionProjection

TOOL = ToolDefinitionProjection(
    capability_id="acceptance",
    capability_version="1.0.0",
    action_id="echo",
    description="Echo a query",
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    },
)


def _message(role: MessageRole, content: str) -> ContextMessage:
    return ContextMessage(
        role=role,
        content=content,
        trust=(
            TrustLabel.UNTRUSTED_DATA
            if role is MessageRole.USER
            else TrustLabel.TRUSTED_INSTRUCTION
        ),
        source=SourceRef(
            kind=SourceKind.USER_INPUT if role is MessageRole.USER else SourceKind.INSTRUCTION,
            ref_id=f"{role.value}-ref",
        ),
    )


def _request(*, messages=None, tools=(), stream=False) -> ModelRequest:
    return ModelRequest(
        model_call_id="acceptance-model-call",
        run_id="acceptance-run",
        trace_id="acceptance-trace",
        messages=messages or (_message(MessageRole.USER, "hello"),),
        tool_definitions=tools,
        required_provider_features=frozenset({"stream"} if stream else set())
        | (frozenset({"tools"}) if tools else frozenset()),
        stream=stream,
    )


def _gateway(handler, *, stream: bool = False):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(
        config=ChatCompletionsConfig(
            endpoint_url="https://provider.example/v1/chat/completions",
            model="fixture-model",
            provider_id="fixture-provider",
            api_key="acceptance-canary-key",
        ),
        feature_profile=ChatCompletionsFeatureProfile(
            supports_tools=True,
            supports_stream=stream,
        ),
        client=client,
    )
    return gateway, client


def test_provider_429_is_typed_and_safe():
    canary = "private-429-detail"

    async def scenario():
        gateway, client = _gateway(lambda _: httpx.Response(429, text=canary))
        try:
            with pytest.raises(ProviderRateLimitError) as captured:
                await gateway.infer(_request())
        finally:
            await client.aclose()
        return captured.value

    error = asyncio.run(scenario())
    assert error.status_code == 429
    assert canary not in str(error)


def test_provider_timeout_is_typed_and_safe():
    canary = "private-timeout-detail"

    def handler(_request):
        raise httpx.ReadTimeout(canary)

    async def scenario():
        gateway, client = _gateway(handler)
        try:
            with pytest.raises(ProviderTimeoutError) as captured:
                await gateway.infer(_request())
        finally:
            await client.aclose()
        return captured.value

    error = asyncio.run(scenario())
    assert canary not in str(error)


def test_tool_call_and_multi_turn_payload():
    captured: list[dict] = []

    def handler(request):
        payload = json.loads(request.content)
        captured.append(payload)
        if len(captured) == 1:
            return httpx.Response(
                200,
                json={
                    "id": "tool-1",
                    "model": "fixture-model",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "id": "call-1",
                                        "type": "function",
                                        "function": {
                                            "name": "tool_0",
                                            "arguments": '{"query":"acceptance"}',
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "final-2",
                "model": "fixture-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "done"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    async def scenario():
        gateway, client = _gateway(handler)
        try:
            first = await gateway.infer(_request(tools=(TOOL,)))
            second = await gateway.infer(
                _request(
                    messages=(
                        _message(MessageRole.USER, "call the tool"),
                        ContextMessage(
                            role=MessageRole.ASSISTANT,
                            content='{"query":"acceptance"}',
                            trust=TrustLabel.UNTRUSTED_DATA,
                            source=SourceRef(kind=SourceKind.MODEL_OUTPUT, ref_id="assistant"),
                        ),
                        _message(MessageRole.USER, "now answer"),
                    )
                )
            )
            return first, second
        finally:
            await client.aclose()

    first, second = asyncio.run(scenario())
    assert first.decision.kind is DecisionKind.INVOKE
    assert first.decision.proposals[0].arguments == {"query": "acceptance"}
    assert second.decision.kind is DecisionKind.FINAL
    assert [message["role"] for message in captured[1]["messages"]] == [
        "user",
        "assistant",
        "user",
    ]


def test_streaming_contract_emits_completed_with_text():
    body = (
        b'data: {"id":"s-1","model":"fixture-model","choices":['
        b'{"index":0,"delta":{"content":"hello"},"finish_reason":null}]}\n\n'
        b'data: {"id":"s-1","model":"fixture-model","choices":['
        b'{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
        b"data: [DONE]\n\n"
    )

    async def scenario():
        gateway, client = _gateway(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            ),
            stream=True,
        )
        try:
            return [event async for event in gateway.stream(_request(stream=True))]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    assert events[-1].kind is StreamEventKind.COMPLETED
    assert (
        "".join(
            event.safe_payload["text"]
            for event in events
            if event.kind is StreamEventKind.TEXT_DELTA
        )
        == "hello"
    )
