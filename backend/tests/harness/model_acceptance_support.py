"""Shared small builders for model-provider acceptance tests."""

from __future__ import annotations

import json
from typing import Any

import httpx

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
from harness_core.contracts.models import ModelRequest
from harness_core.contracts.tools import ToolDefinitionProjection

DEFAULT_KEY = "acceptance-canary-key"


def message(
    role: MessageRole,
    content: str,
    *,
    tool_call_id: str | None = None,
) -> ContextMessage:
    if role is MessageRole.SYSTEM:
        source = SourceRef(kind=SourceKind.INSTRUCTION, ref_id="system-ref")
        trust = TrustLabel.TRUSTED_INSTRUCTION
    elif role is MessageRole.ASSISTANT:
        source = SourceRef(kind=SourceKind.MODEL_OUTPUT, ref_id="assistant-ref")
        trust = TrustLabel.UNTRUSTED_DATA
    elif role is MessageRole.TOOL:
        source = SourceRef(kind=SourceKind.TOOL_RESULT, ref_id="tool-ref")
        trust = TrustLabel.UNTRUSTED_DATA
    else:
        source = SourceRef(kind=SourceKind.USER_INPUT, ref_id="user-ref")
        trust = TrustLabel.UNTRUSTED_DATA
    return ContextMessage(
        role=role,
        content=content,
        trust=trust,
        source=source,
        tool_call_id=(tool_call_id or "acceptance-tool-call") if role is MessageRole.TOOL else None,
    )


def request(
    *,
    messages: tuple[ContextMessage, ...] | None = None,
    tools: tuple[ToolDefinitionProjection, ...] = (),
    stream: bool = False,
    response_schema: dict[str, Any] | None = None,
) -> ModelRequest:
    returned = messages or (message(MessageRole.USER, "hello"),)
    required = set()
    if tools:
        required.add("tools")
    if stream:
        required.add("stream")
    if response_schema is not None:
        required.add("structured_output")
    return ModelRequest(
        model_call_id="acceptance-model-call",
        run_id="acceptance-run",
        trace_id="acceptance-trace",
        messages=returned,
        tool_definitions=tools,
        required_provider_features=frozenset(required),
        response_schema=response_schema,
        stream=stream,
    )


def tool(
    *,
    capability_id: str = "acceptance",
    action_id: str = "echo",
    schema: dict[str, Any] | None = None,
) -> ToolDefinitionProjection:
    return ToolDefinitionProjection(
        capability_id=capability_id,
        capability_version="1.0.0",
        action_id=action_id,
        description="Acceptance tool",
        input_schema=schema
        or {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    )


def gateway(
    handler,
    *,
    supports_tools: bool = True,
    supports_stream: bool = False,
    supports_structured: bool = False,
    supports_parallel_tool_calls: bool = False,
    key: str = DEFAULT_KEY,
) -> tuple[ChatCompletionsModelGateway, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return (
        ChatCompletionsModelGateway(
            config=ChatCompletionsConfig(
                endpoint_url="https://provider.example/v1/chat/completions",
                model="fixture-model",
                provider_id="fixture-provider",
                api_key=key,
            ),
            feature_profile=ChatCompletionsFeatureProfile(
                supports_tools=supports_tools,
                supports_stream=supports_stream,
                supports_structured_output=supports_structured,
                supports_parallel_tool_calls=supports_parallel_tool_calls,
            ),
            client=client,
        ),
        client,
    )


def final_response(text: str = "OK") -> dict[str, Any]:
    return {
        "id": "chatcmpl-final",
        "model": "fixture-model",
        "choices": [
            {
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def tool_response(
    *,
    name: str = "tool_0",
    arguments: str = '{"query":"acceptance"}',
    call_id: str = "call-1",
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-tool",
        "model": "fixture-model",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": arguments},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
    }


def sse(content: bytes) -> httpx.Response:
    return httpx.Response(200, content=content, headers={"content-type": "text/event-stream"})


def sse_chunk(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload, separators=(',', ':'))}\n\n".encode()
