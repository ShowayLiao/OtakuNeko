from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from tests.harness.model_acceptance_support import (
    final_response,
    gateway,
    request,
    tool,
    tool_response,
)
from tests.harness.model_enforcement_support import assert_runtime_rejects_arguments

from harness_adapters.model.errors import ProviderProtocolError
from harness_core.contracts.models import DecisionKind
from harness_core.ports.models import ModelCapabilityError

COMPLEX_SCHEMA = {
    "type": "object",
    "properties": {
        "filters": {
            "type": "object",
            "properties": {
                "tags": {"type": "array", "items": {"type": "string"}},
                "mode": {"type": "string", "enum": ["any", "all"]},
            },
            "required": ["tags", "mode"],
            "additionalProperties": False,
        },
        "limit": {"type": "integer", "default": 5, "minimum": 1},
    },
    "required": ["filters"],
    "additionalProperties": False,
}


def _infer(handler, *, tool_definition=None, parallel: bool = False):
    async def scenario():
        cursor, client = gateway(handler, supports_parallel_tool_calls=parallel)
        try:
            return await cursor.infer(
                request(tools=(tool_definition or tool(schema=COMPLEX_SCHEMA),))
            )
        finally:
            await client.aclose()

    return asyncio.run(scenario())


def test_complex_nested_tool_schema_is_parsed():
    arguments = json.dumps(
        {"filters": {"tags": ["sci-fi", "drama"], "mode": "all"}, "limit": 2},
        separators=(",", ":"),
    )
    result = _infer(lambda _: httpx.Response(200, json=tool_response(arguments=arguments)))
    assert result.decision.kind is DecisionKind.INVOKE
    parsed = result.decision.proposals[0].arguments
    assert parsed["filters"]["tags"] == ("sci-fi", "drama")
    assert parsed["filters"]["mode"] == "all"
    assert parsed["limit"] == 2


def test_invalid_nested_tool_arguments_are_rejected():
    result = _infer(
        lambda _: httpx.Response(200, json=tool_response(arguments='{"filters":{"tags":["x"]}}'))
    )
    assert result.decision.kind is DecisionKind.INVOKE
    # Adapter 只做结构解析；缺失嵌套 required 字段必须在 Executor 派发前被拒绝。
    assert_runtime_rejects_arguments(COMPLEX_SCHEMA, result.decision.proposals[0].arguments)


def test_unknown_tool_name_is_rejected():
    with pytest.raises(ProviderProtocolError):
        _infer(lambda _: httpx.Response(200, json=tool_response(name="unknown_tool")))


def test_parallel_tool_calls_are_preserved():
    payload = {
        "id": "chatcmpl-parallel",
        "model": "fixture-model",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "type": "function",
                            "function": {"name": "tool_0", "arguments": '{"query":"one"}'},
                        },
                        {
                            "id": "call-2",
                            "type": "function",
                            "function": {"name": "tool_0", "arguments": '{"query":"two"}'},
                        },
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
    }
    result = _infer(
        lambda _: httpx.Response(200, json=payload),
        tool_definition=tool(),
        parallel=True,
    )
    assert result.decision.kind is DecisionKind.INVOKE
    assert [item.arguments["query"] for item in result.decision.proposals] == ["one", "two"]


def test_structured_output_requires_declared_capability():
    async def scenario():
        cursor, client = gateway(
            lambda _: httpx.Response(200, json=final_response()), supports_structured=False
        )
        try:
            with pytest.raises(ModelCapabilityError):
                await cursor.infer(request(response_schema={"type": "object"}))
        finally:
            await client.aclose()

    asyncio.run(scenario())
