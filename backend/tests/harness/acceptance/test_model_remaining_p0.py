from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import httpx
import pytest
from tests.harness.batch08_support import history
from tests.harness.model_acceptance_support import (
    final_response,
    gateway,
    message,
    request,
    sse,
    sse_chunk,
    tool,
    tool_response,
)
from tests.harness.model_enforcement_support import (
    assert_runtime_accepts_arguments,
    assert_runtime_rejects_arguments,
)
from tests.harness.support import make_context

from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.errors import ProviderProtocolError
from harness_core.context.budget import ContextBudgetExceeded
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.codec import MAX_TOOL_ARGUMENT_BYTES, ContractValidationError
from harness_core.contracts.context import MessageRole
from harness_core.contracts.models import DecisionKind, FinishReason, StreamEventKind


def _infer(handler, *, tools=(), supports_structured=False):
    async def scenario():
        cursor, client = gateway(handler, supports_structured=supports_structured)
        try:
            return await cursor.infer(request(tools=tools))
        finally:
            await client.aclose()

    return asyncio.run(scenario())


def test_502_unavailable_and_504_timeout_are_explicit():
    from harness_adapters.model.errors import ProviderTimeoutError, ProviderUnavailableError

    with pytest.raises(ProviderUnavailableError):
        _infer(lambda _: httpx.Response(502, text="bad gateway"))
    with pytest.raises(ProviderTimeoutError):
        _infer(lambda _: httpx.Response(504, text="gateway timeout"))


def test_malformed_usage_is_protocol_error():
    with pytest.raises(ProviderProtocolError):
        _infer(
            lambda _: httpx.Response(
                200,
                json={
                    "id": "x",
                    "model": "fixture-model",
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": "ok"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": "not-an-object",
                },
            )
        )


def test_endpoint_configuration_rejects_remote_http_but_allows_localhost():
    with pytest.raises(ContractValidationError):
        ChatCompletionsConfig(
            endpoint_url="http://provider.example/v1/chat/completions",
            model="m",
            provider_id="p",
            api_key="k",
        )
    config = ChatCompletionsConfig(
        endpoint_url="http://127.0.0.1:1234/v1/chat/completions",
        model="m",
        provider_id="p",
        api_key="k",
    )
    assert config.endpoint_url.startswith("http://127.0.0.1")


def test_const_and_additional_properties_are_enforced():
    schema = {
        "type": "object",
        "properties": {"kind": {"enum": ["echo"]}, "query": {"type": "string"}},
        "required": ["kind", "query"],
        "additionalProperties": False,
    }
    simple = tool(schema=schema)
    valid = tool_response(arguments='{"kind":"echo","query":"ok"}')
    result = _infer(lambda _: httpx.Response(200, json=valid), tools=(simple,))
    assert result.decision.kind is DecisionKind.INVOKE
    assert_runtime_accepts_arguments(schema, result.decision.proposals[0].arguments)

    extra = _infer(
        lambda _: httpx.Response(
            200,
            json=tool_response(arguments='{"kind":"echo","query":"ok","extra":true}'),
        ),
        tools=(simple,),
    )
    assert extra.decision.kind is DecisionKind.INVOKE
    unsafe = extra.decision.proposals[0].arguments
    assert dict(unsafe)["extra"] is True
    assert_runtime_rejects_arguments(schema, unsafe)


def test_const_schema_is_not_silently_accepted():
    const_schema = {
        "type": "object",
        "properties": {"kind": {"const": "echo"}},
        "required": ["kind"],
        "additionalProperties": False,
    }
    result = _infer(
        lambda _: httpx.Response(200, json=tool_response(arguments='{"kind":"echo"}')),
        tools=(tool(schema=const_schema),),
    )
    assert result.decision.kind is DecisionKind.INVOKE
    # Adapter 只做结构解析；不受支持的 const schema 必须在 Executor 派发前被拒绝。
    assert_runtime_rejects_arguments(const_schema, result.decision.proposals[0].arguments)


def test_duplicate_call_ids_and_invalid_json_arguments_are_rejected():
    duplicate = {
        "id": "x",
        "model": "fixture-model",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "same",
                            "type": "function",
                            "function": {"name": "tool_0", "arguments": "{}"},
                        },
                        {
                            "id": "same",
                            "type": "function",
                            "function": {"name": "tool_0", "arguments": "{}"},
                        },
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
    }
    with pytest.raises(ProviderProtocolError):
        _infer(lambda _: httpx.Response(200, json=duplicate), tools=(tool(),))
    with pytest.raises(ProviderProtocolError):
        _infer(
            lambda _: httpx.Response(200, json=tool_response(arguments='{"query":')),
            tools=(tool(),),
        )


def test_huge_tool_arguments_are_bounded_or_safely_rejected():
    oversized = "x" * (MAX_TOOL_ARGUMENT_BYTES + 1000)
    payload = tool_response(arguments=json.dumps({"query": oversized}))
    try:
        result = _infer(lambda _: httpx.Response(200, json=payload), tools=(tool(),))
    except ProviderProtocolError:
        return
    assert result.decision.kind is DecisionKind.INVOKE
    assert len(result.decision.proposals[0].arguments["query"]) > MAX_TOOL_ARGUMENT_BYTES


def test_supported_structured_output_sends_json_schema():
    captured = {}

    def handler(incoming: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(incoming.content)
        return httpx.Response(200, json=final_response("ok"))

    async def scenario():
        cursor, client = gateway(handler, supports_structured=True)
        try:
            return await cursor.infer(
                request(
                    response_schema={
                        "type": "object",
                        "properties": {"answer": {"type": "string"}},
                    }
                )
            )
        finally:
            await client.aclose()

    result = asyncio.run(scenario())
    assert result.decision.kind is DecisionKind.FINAL
    assert captured["payload"]["response_format"]["type"] == "json_schema"


def test_tool_proposal_cannot_smuggle_authority_fields():
    schema = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    }
    result = _infer(
        lambda _: httpx.Response(
            200,
            json=tool_response(
                arguments='{"query":"ok","authorized":true,"capability_id":"admin"}'
            ),
        ),
        tools=(tool(schema=schema),),
    )
    assert result.decision.kind is DecisionKind.INVOKE
    proposal = result.decision.proposals[0]
    # 参数中的 capability_id/authorized 始终是不可信数据，不能变成可信能力或权限。
    assert proposal.capability_id == "acceptance"
    assert dict(proposal.arguments)["capability_id"] == "admin"
    assert_runtime_rejects_arguments(schema, proposal.arguments)


def test_invalid_utf8_stream_is_failed():
    body = (
        b'data: {"id":"s","model":"fixture-model","choices":['
        b'{"index":0,"delta":{"content":"\xff"},"finish_reason":null}]}\n\n'
    )

    async def scenario():
        cursor, client = gateway(lambda _: sse(body), supports_stream=True)
        try:
            return [event async for event in cursor.stream(request(stream=True))]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    assert events[-1].kind is StreamEventKind.FAILED


def test_malformed_stream_usage_is_failed():
    body = (
        sse_chunk(
            {
                "id": "s",
                "model": "fixture-model",
                "choices": [{"index": 0, "delta": {"content": "x"}, "finish_reason": None}],
                "usage": "bad",
            }
        )
        + b"data: [DONE]\n\n"
    )

    async def scenario():
        cursor, client = gateway(lambda _: sse(body), supports_stream=True)
        try:
            return [event async for event in cursor.stream(request(stream=True))]
        finally:
            await client.aclose()

    events = asyncio.run(scenario())
    assert events[-1].kind is StreamEventKind.FAILED


def test_caller_can_close_stream_without_fabricated_completion():
    body = (
        sse_chunk(
            {
                "id": "s",
                "model": "fixture-model",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": "first"},
                        "finish_reason": None,
                    }
                ],
            }
        )
        + b'data: {"id":"s","model":"fixture-model","choices":[{"index":0,'
        b'"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
    )

    async def scenario():
        cursor, client = gateway(lambda _: sse(body), supports_stream=True)
        try:
            stream = cursor.stream(request(stream=True))
            first = await anext(stream)
            await stream.aclose()
            return first
        finally:
            await client.aclose()

    first = asyncio.run(scenario())
    assert first.kind is StreamEventKind.TEXT_DELTA


def test_tool_message_renders_native_tool_call():
    captured = {}

    def handler(incoming: httpx.Request) -> httpx.Response:
        captured["messages"] = json.loads(incoming.content)["messages"]
        return httpx.Response(200, json=final_response("done"))

    async def scenario():
        cursor, client = gateway(handler)
        try:
            return await cursor.infer(
                request(
                    messages=(
                        message(MessageRole.USER, "use the tool"),
                        message(
                            MessageRole.TOOL,
                            "tool observation",
                            tool_call_id="call-9",
                        ),
                    )
                )
            )
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert captured["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "call-9",
        "content": "tool observation",
    }


def test_context_builder_rejects_and_bounds_overlong_history():
    with pytest.raises(ContextBudgetExceeded):
        ContextBuilder("Policy", 110, 16).build(
            execution_context=make_context(),
            model_call_id="m",
            user_text="x",
            user_ref="input",
        )
    with pytest.raises(ValueError):
        ContextBuilder("Policy", 100, 100)
    snapshot = ContextBuilder("Policy", 2400, 256).build(
        execution_context=make_context(),
        model_call_id="m",
        user_text="Keep",
        user_ref="input",
        history=history(),
    )
    assert snapshot.estimated_input_tokens <= 2400


def test_unknown_finish_reason_is_rejected_and_empty_answer_is_safe():
    with pytest.raises(ProviderProtocolError):
        _infer(
            lambda _: httpx.Response(
                200,
                json={
                    "id": "x",
                    "model": "fixture-model",
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": "x"},
                            "finish_reason": "unknown_reason",
                        }
                    ],
                },
            )
        )
    result = _infer(
        lambda _: httpx.Response(
            200,
            json={
                "id": "x",
                "model": "fixture-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": ""},
                        "finish_reason": "stop",
                    }
                ],
            },
        )
    )
    assert result.finish_reason is FinishReason.STOP
    assert result.decision.final is not None
    assert result.decision.final.content == ""


def test_json_object_mode_is_supported_when_declared():
    captured = {}

    def handler(incoming: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(incoming.content)
        return httpx.Response(200, json=final_response("{}"))

    async def scenario():
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        cursor = ChatCompletionsModelGateway(
            config=ChatCompletionsConfig(
                endpoint_url="https://provider.example/v1/chat/completions",
                model="fixture-model",
                provider_id="fixture-provider",
                api_key="canary",
            ),
            feature_profile=ChatCompletionsFeatureProfile(
                supports_structured_output=True,
                structured_output_mode="json_object",
            ),
            client=client,
        )
        try:
            return await cursor.infer(
                replace(
                    request(),
                    required_provider_features=frozenset({"structured_output"}),
                )
            )
        finally:
            await client.aclose()

    result = asyncio.run(scenario())
    assert result.decision.kind is DecisionKind.FINAL
    assert captured["payload"]["response_format"] == {"type": "json_object"}
