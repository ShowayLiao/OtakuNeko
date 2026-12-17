"""Privacy checks for public model stream projections."""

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
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import ModelRequest, ModelStreamEvent, StreamEventKind
from harness_core.contracts.tools import ToolDefinitionProjection


def request() -> ModelRequest:
    tool = ToolDefinitionProjection(
        capability_id="catalog",
        capability_version="1.0.0",
        action_id="search",
        description="Search catalog",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    )
    return ModelRequest(
        model_call_id="model-private-stream",
        run_id="run-private-stream",
        trace_id="trace-private-stream",
        messages=(
            ContextMessage(
                role=MessageRole.USER,
                content="search",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-1"),
            ),
        ),
        tool_definitions=(tool,),
        required_provider_features=frozenset({"stream", "tools"}),
        stream=True,
    )


def gateway_for(body: bytes) -> tuple[ChatCompletionsModelGateway, httpx.AsyncClient]:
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
            model="private-test",
            provider_id="private-provider",
            api_key="CREDENTIAL-CANARY",
        ),
        feature_profile=ChatCompletionsFeatureProfile(
            supports_tools=True,
            supports_stream=True,
        ),
        client=client,
    )
    return gateway, client


def test_public_stream_never_contains_reasoning_tool_arguments_or_provider_payload() -> None:
    chunk = {
        "id": "private-provider-id",
        "provider_secret_payload": "PROVIDER-CANARY",
        "choices": [
            {
                "index": 0,
                "delta": {
                    "reasoning": "REASONING-CANARY",
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "PRIVATE-TOOL-ID",
                            "type": "function",
                            "function": {
                                "name": "tool_0",
                                "arguments": '{"query":"ARGUMENT-CANARY"}',
                            },
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
    }
    body = (f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n").encode()

    async def scenario() -> list[ModelStreamEvent]:
        gateway, client = gateway_for(body)
        try:
            return [event async for event in gateway.stream(request())]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    serialized = json.dumps([event.to_dict() for event in events])

    assert [event.kind for event in events] == [StreamEventKind.COMPLETED]
    assert "ARGUMENT-CANARY" not in serialized
    assert "PRIVATE-TOOL-ID" not in serialized
    assert "REASONING-CANARY" not in serialized
    assert "PROVIDER-CANARY" not in serialized
    assert "CREDENTIAL-CANARY" not in serialized
    assert "proposal_json_chunk" not in serialized


def test_public_stream_failure_contains_only_normalized_error_code() -> None:
    body = b'data: {"message":"PROVIDER-ERROR-CANARY","credential":"CREDENTIAL-CANARY"}\n\n'

    async def scenario() -> list[ModelStreamEvent]:
        gateway, client = gateway_for(body)
        try:
            return [event async for event in gateway.stream(request())]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    serialized = json.dumps([event.to_dict() for event in events])
    assert events[-1].kind is StreamEventKind.FAILED
    assert events[-1].safe_payload == {"error": "provider_protocol_error"}
    assert "PROVIDER-ERROR-CANARY" not in serialized
    assert "CREDENTIAL-CANARY" not in serialized


def test_legacy_proposal_chunk_cannot_be_decoded_as_a_public_event() -> None:
    with pytest.raises(ContractValidationError):
        ModelStreamEvent.from_dict(
            {
                "model_call_id": "model-private-stream",
                "kind": "tool_proposal_delta",
                "ordered_offset": 0,
                "safe_payload": {
                    "format": "proposal-json-ascii-v1",
                    "proposal_index": 0,
                    "chunk_index": 0,
                    "chunk_count": 1,
                    "proposal_json_chunk": '{"arguments":{"query":"PRIVATE"}}',
                },
            }
        )
