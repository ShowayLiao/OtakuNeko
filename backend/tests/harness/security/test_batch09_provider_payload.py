"""Provider secrets, raw payloads, and authority-like tool arguments stay contained."""

import asyncio
import json

import httpx
import pytest

from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.errors import ProviderProtocolError, ProviderRequestError
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import ModelRequest
from harness_core.contracts.tools import ToolDefinitionProjection


def request(*, tools=(), stream=False):
    return ModelRequest(
        model_call_id="model-security-1",
        run_id="run-security-1",
        trace_id="trace-sensitive-1",
        messages=(
            ContextMessage(
                role=MessageRole.USER,
                content="hello",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-sensitive"),
            ),
        ),
        tool_definitions=tools,
        required_provider_features=frozenset({"tools"}) if tools else frozenset(),
        stream=stream,
    )


def make_gateway(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(
        config=ChatCompletionsConfig(
            endpoint_url="https://provider.example/v1/chat/completions",
            model="fixture-model",
            provider_id="fixture-provider",
            api_key="private-api-key-canary",
        ),
        feature_profile=ChatCompletionsFeatureProfile(
            supports_tools=True,
            supports_stream=True,
        ),
        client=client,
    )
    return gateway, client


def test_reasoning_secret_and_context_provenance_never_enter_safe_events():
    body = (
        b'data: {"id":"chatcmpl-safe","model":"fixture-model",'
        b'"choices":[{"index":0,"delta":{"content":"answer",'
        b'"reasoning_content":"raw reasoning canary"},"finish_reason":null}]}\n\n'
        b'data: {"id":"chatcmpl-safe","model":"fixture-model",'
        b'"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
        b"data: [DONE]\n\n"
    )

    async def scenario():
        gateway, client = make_gateway(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            )
        )
        try:
            return [event async for event in gateway.stream(request(stream=True))]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    public = str([event.to_dict() for event in events])
    assert "answer" in public
    assert "raw reasoning canary" not in public
    assert "private-api-key-canary" not in public
    assert "trace-sensitive-1" not in public
    assert "input-sensitive" not in public


def test_provider_error_body_and_key_are_not_exposed():
    async def scenario():
        gateway, client = make_gateway(
            lambda _: httpx.Response(400, text="provider raw secret payload canary")
        )
        try:
            with pytest.raises(ProviderRequestError) as captured:
                await gateway.infer(request())
        finally:
            await client.aclose()
        return captured.value

    error = asyncio.run(scenario())
    assert "provider raw secret payload canary" not in str(error)
    assert "private-api-key-canary" not in str(error)


def test_tool_proposal_with_authority_fields_is_rejected():
    definition = ToolDefinitionProjection(
        capability_id="anime-search",
        capability_version="1.2.0",
        action_id="search",
        description="Search",
        input_schema={"type": "object"},
    )
    response = {
        "id": "chatcmpl-authority",
        "model": "fixture-model",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call-authority",
                            "function": {
                                "name": "tool_0",
                                "arguments": json.dumps(
                                    {"query": "x", "tenant_id": "attacker-tenant"}
                                ),
                            },
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
    }

    async def scenario():
        gateway, client = make_gateway(lambda _: httpx.Response(200, json=response))
        try:
            with pytest.raises(ProviderProtocolError):
                await gateway.infer(request(tools=(definition,)))
        finally:
            await client.aclose()

    asyncio.run(scenario())
