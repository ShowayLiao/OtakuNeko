"""Contract coverage for the Chat Completions ModelGateway adapter."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.errors import (
    ProviderAuthenticationError,
    ProviderProtocolError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderTransportError,
)
from harness_core.contracts.codec import MAX_TOOL_ARGUMENT_BYTES
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinishReason,
    ModelRequest,
    UsageAvailability,
)
from harness_core.contracts.tools import ToolDefinitionProjection
from harness_core.ports.models import ModelCapabilityError

FIXTURES = Path(__file__).parents[1] / "fixtures/model_protocol"


def request(**overrides):
    values = {
        "model_call_id": "model-call-1",
        "run_id": "run-1",
        "trace_id": "trace-private",
        "messages": (
            ContextMessage(
                role=MessageRole.SYSTEM,
                content="System policy",
                trust=TrustLabel.TRUSTED_INSTRUCTION,
                source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="policy"),
            ),
            ContextMessage(
                role=MessageRole.USER,
                content="hello",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-1"),
            ),
        ),
        "output_reserve_tokens": 64,
    }
    values.update(overrides)
    return ModelRequest(**values)


def tool_definition():
    return ToolDefinitionProjection(
        capability_id="anime-search",
        capability_version="1.2.0",
        action_id="search",
        description="Search for anime",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    )


def config(**overrides):
    values = {
        "endpoint_url": "https://provider.example/v1/chat/completions",
        "model": "fixture-model",
        "provider_id": "fixture-provider",
        "api_key": "private-api-key",
    }
    values.update(overrides)
    return ChatCompletionsConfig(**values)


def read_fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def make_gateway(handler, *, profile=None, config_value=None):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(
        config=config_value or config(),
        feature_profile=profile
        or ChatCompletionsFeatureProfile(
            supports_tools=True,
            supports_stream=True,
            usage_availability=UsageAvailability.AVAILABLE,
        ),
        client=client,
    )
    return gateway, client


def test_infer_maps_request_auth_tools_and_completion_usage():
    captured = {}

    def handler(incoming):
        captured["request"] = incoming
        return httpx.Response(200, json=json.loads(read_fixture("chat_completion_text.json")))

    async def scenario():
        gateway, client = make_gateway(handler)
        try:
            response = await gateway.infer(request(tool_definitions=(tool_definition(),)))
        finally:
            await client.aclose()
        return response

    response = asyncio.run(scenario())
    sent = captured["request"]
    payload = json.loads(sent.content)
    assert sent.url == "https://provider.example/v1/chat/completions"
    assert sent.headers["authorization"] == "Bearer private-api-key"
    assert payload["model"] == "fixture-model"
    assert payload["max_completion_tokens"] == 64
    assert payload["messages"] == [
        {"role": "system", "content": "System policy"},
        {"role": "user", "content": "hello"},
    ]
    assert payload["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "tool_0",
                "description": "Search for anime",
                "parameters": tool_definition().to_dict()["input_schema"],
            },
        }
    ]
    assert payload["parallel_tool_calls"] is False
    assert response.model_call_id == "model-call-1"
    assert response.provider_id == "fixture-provider"
    assert response.model_id == "fixture-model"
    assert response.decision.kind is DecisionKind.FINAL
    assert response.decision.final.content == "fixture answer"
    assert response.finish_reason is FinishReason.STOP
    assert response.usage.input_tokens == 12
    assert response.usage.output_tokens == 4


def test_tool_arguments_are_fully_parsed_and_bound_to_visible_definition():
    async def scenario():
        gateway, client = make_gateway(
            lambda _: httpx.Response(
                200, json=json.loads(read_fixture("chat_completion_tool.json"))
            )
        )
        try:
            return await gateway.infer(request(tool_definitions=(tool_definition(),)))
        finally:
            await client.aclose()

    response = asyncio.run(scenario())
    assert response.decision.kind is DecisionKind.INVOKE
    proposal = response.decision.proposals[0]
    assert proposal.proposal_id == "call-search-1"
    assert proposal.capability_id == "anime-search"
    assert proposal.capability_version == "1.2.0"
    assert proposal.action_id == "search"
    assert proposal.arguments == {"query": "science fiction"}
    assert response.finish_reason is FinishReason.TOOL_PROPOSALS
    assert response.usage is None


def test_tool_arguments_may_omit_required_fields_with_schema_defaults():
    definition = ToolDefinitionProjection(
        capability_id="anime-search",
        capability_version="1.2.0",
        action_id="search",
        description="Search for anime",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string", "default": "science"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    )
    payload = {
        "id": "chatcmpl-default-argument",
        "model": "fixture-model",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call-default-argument",
                            "type": "function",
                            "function": {"name": "tool_0", "arguments": "{}"},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
    }

    async def scenario():
        gateway, client = make_gateway(lambda _: httpx.Response(200, json=payload))
        try:
            return await gateway.infer(request(tool_definitions=(definition,)))
        finally:
            await client.aclose()

    response = asyncio.run(scenario())
    assert response.decision.proposals[0].arguments == {}


def test_compatibility_endpoint_can_omit_parallel_tool_calls_parameter():
    captured = {}
    profile = ChatCompletionsFeatureProfile(
        supports_tools=True,
        supports_parallel_tool_calls_parameter=False,
    )

    def handler(incoming):
        captured.update(json.loads(incoming.content))
        return httpx.Response(200, json=json.loads(read_fixture("chat_completion_text.json")))

    async def scenario():
        gateway, client = make_gateway(handler, profile=profile)
        try:
            await gateway.infer(request(tool_definitions=(tool_definition(),)))
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert "parallel_tool_calls" not in captured


def test_parallel_tool_calls_parameter_is_enabled_when_profile_allows_parallel_calls():
    captured = {}
    profile = ChatCompletionsFeatureProfile(
        supports_tools=True,
        supports_parallel_tool_calls=True,
    )

    def handler(incoming):
        captured.update(json.loads(incoming.content))
        return httpx.Response(200, json=json.loads(read_fixture("chat_completion_text.json")))

    async def scenario():
        gateway, client = make_gateway(handler, profile=profile)
        try:
            await gateway.infer(request(tool_definitions=(tool_definition(),)))
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert captured["parallel_tool_calls"] is True


def test_refusal_and_length_finish_reasons_are_preserved():
    async def infer(payload):
        gateway, client = make_gateway(lambda _: httpx.Response(200, json=payload))
        try:
            return await gateway.infer(request())
        finally:
            await client.aclose()

    refusal = asyncio.run(infer(json.loads(read_fixture("chat_completion_refusal.json"))))
    assert refusal.decision.final.disposition is Disposition.REFUSED
    assert refusal.finish_reason is FinishReason.STOP

    truncated_payload = {
        "id": "chatcmpl-length",
        "model": "fixture-model",
        "choices": [
            {
                "message": {"role": "assistant", "content": "partial"},
                "finish_reason": "length",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 8},
    }
    truncated = asyncio.run(infer(truncated_payload))
    assert truncated.decision.final.content == "partial"
    assert truncated.finish_reason is FinishReason.LENGTH
    assert truncated.usage.input_tokens == 5
    assert truncated.usage.output_tokens == 8


@pytest.mark.parametrize(
    ("status_code", "exception"),
    [(401, ProviderAuthenticationError), (429, ProviderRateLimitError)],
)
def test_http_errors_are_classified_without_echoing_provider_body(status_code, exception):
    async def scenario():
        gateway, client = make_gateway(
            lambda _: httpx.Response(status_code, text="private-provider-error-canary")
        )
        try:
            with pytest.raises(exception) as captured:
                await gateway.infer(request())
        finally:
            await client.aclose()
        return captured.value

    error = asyncio.run(scenario())
    assert "private-provider-error-canary" not in str(error)
    assert "private-api-key" not in str(error)


def test_rate_limit_is_not_retried():
    calls = 0

    def handler(_):
        nonlocal calls
        calls += 1
        return httpx.Response(429, text="private rate limit detail")

    async def scenario():
        gateway, client = make_gateway(handler)
        try:
            with pytest.raises(ProviderRateLimitError):
                await gateway.infer(request())
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert calls == 1


def test_timeout_and_invalid_payload_have_safe_typed_errors():
    async def timeout_scenario():
        def handler(_):
            raise httpx.ReadTimeout("private timeout detail")

        gateway, client = make_gateway(handler)
        try:
            with pytest.raises(ProviderTimeoutError) as captured:
                await gateway.infer(request())
        finally:
            await client.aclose()
        assert "private timeout detail" not in str(captured.value)

    async def invalid_payload_scenario():
        gateway, client = make_gateway(lambda _: httpx.Response(200, json={"choices": []}))
        try:
            with pytest.raises(ProviderProtocolError):
                await gateway.infer(request())
        finally:
            await client.aclose()

    asyncio.run(timeout_scenario())
    asyncio.run(invalid_payload_scenario())


def test_unsupported_required_features_fail_before_http_request():
    requests = []
    profile = ChatCompletionsFeatureProfile(supports_tools=False)

    async def scenario():
        gateway, client = make_gateway(lambda incoming: requests.append(incoming), profile=profile)
        try:
            with pytest.raises(ModelCapabilityError):
                await gateway.infer(
                    request(
                        tool_definitions=(tool_definition(),),
                        required_provider_features=frozenset({"tools"}),
                    )
                )
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert not requests


def test_default_profile_does_not_assume_endpoint_features():
    requests = []
    profile = ChatCompletionsFeatureProfile()
    assert not profile.capabilities.supports_tools
    assert not profile.capabilities.supports_stream

    async def scenario():
        gateway, client = make_gateway(lambda incoming: requests.append(incoming), profile=profile)
        try:
            with pytest.raises(ModelCapabilityError):
                await gateway.infer(request(tool_definitions=(tool_definition(),)))
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert not requests


def test_stream_usage_is_requested_only_when_profile_declares_availability():
    captured = {}
    body = b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'

    def handler(incoming):
        captured.update(json.loads(incoming.content))
        return httpx.Response(
            200,
            content=body,
            headers={"content-type": "text/event-stream"},
        )

    async def scenario():
        gateway, client = make_gateway(
            handler,
            profile=ChatCompletionsFeatureProfile(supports_stream=True),
        )
        try:
            async for _ in gateway.stream(request(stream=True)):
                pass
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert captured["stream"] is True
    assert "stream_options" not in captured


def test_transport_disconnect_is_typed_and_not_retried():
    calls = 0

    def handler(_):
        nonlocal calls
        calls += 1
        raise httpx.ReadError("private disconnect detail")

    async def scenario():
        gateway, client = make_gateway(handler)
        try:
            with pytest.raises(ProviderTransportError) as captured:
                await gateway.infer(request())
        finally:
            await client.aclose()
        return captured.value

    error = asyncio.run(scenario())
    assert calls == 1
    assert "private disconnect detail" not in str(error)


def test_legacy_output_limit_and_model_policy_require_explicit_profile():
    profile = ChatCompletionsFeatureProfile(
        max_output_tokens_parameter="max_tokens",
        supported_model_parameters=frozenset({"temperature"}),
    )
    captured = {}

    def handler(incoming):
        captured.update(json.loads(incoming.content))
        return httpx.Response(200, json=json.loads(read_fixture("chat_completion_text.json")))

    async def scenario():
        gateway, client = make_gateway(handler, profile=profile)
        try:
            return await gateway.infer(request(model_policy={"temperature": 0.2}))
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert captured["max_tokens"] == 64
    assert "max_completion_tokens" not in captured
    assert captured["temperature"] == 0.2

    async def unsupported_scenario():
        gateway, client = make_gateway(lambda _: pytest.fail("request must not be sent"))
        try:
            with pytest.raises(ModelCapabilityError):
                await gateway.infer(request(model_policy={"temperature": 0.2}))
        finally:
            await client.aclose()

    asyncio.run(unsupported_scenario())


def test_structured_output_is_sent_only_when_feature_profile_declares_it():
    captured = {}
    profile = ChatCompletionsFeatureProfile(supports_structured_output=True)

    def handler(incoming):
        captured.update(json.loads(incoming.content))
        return httpx.Response(200, json=json.loads(read_fixture("chat_completion_text.json")))

    async def scenario():
        gateway, client = make_gateway(handler, profile=profile)
        try:
            await gateway.infer(
                request(
                    response_schema={
                        "type": "object",
                        "properties": {"answer": {"type": "string"}},
                    },
                    required_provider_features=frozenset({"structured_output"}),
                )
            )
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert captured["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "response",
            "strict": True,
            "schema": {"type": "object", "properties": {"answer": {"type": "string"}}},
        },
    }


def test_json_object_mode_rejects_a_schema_it_cannot_enforce():
    requests = []
    profile = ChatCompletionsFeatureProfile(
        supports_structured_output=True,
        structured_output_mode="json_object",
    )

    async def scenario():
        def handler(incoming):
            requests.append(incoming)
            return httpx.Response(200, json=json.loads(read_fixture("chat_completion_text.json")))

        gateway, client = make_gateway(
            handler,
            profile=profile,
        )
        try:
            with pytest.raises(ModelCapabilityError):
                await gateway.infer(
                    request(
                        response_schema={
                            "type": "object",
                            "required": ["answer"],
                            "properties": {"answer": {"type": "string"}},
                        },
                        required_provider_features=frozenset({"structured_output"}),
                    )
                )
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert not requests


def test_json_object_mode_sends_generic_format_when_required_without_schema():
    captured = {}
    profile = ChatCompletionsFeatureProfile(
        supports_structured_output=True,
        structured_output_mode="json_object",
    )

    def handler(incoming):
        captured.update(json.loads(incoming.content))
        return httpx.Response(200, json=json.loads(read_fixture("chat_completion_text.json")))

    async def scenario():
        gateway, client = make_gateway(handler, profile=profile)
        try:
            await gateway.infer(
                request(required_provider_features=frozenset({"structured_output"}))
            )
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert captured["response_format"] == {"type": "json_object"}


def test_json_schema_mode_requires_a_schema_when_structured_output_is_required():
    requests = []
    profile = ChatCompletionsFeatureProfile(supports_structured_output=True)

    async def scenario():
        def handler(incoming):
            requests.append(incoming)
            return httpx.Response(200, json=json.loads(read_fixture("chat_completion_text.json")))

        gateway, client = make_gateway(handler, profile=profile)
        try:
            with pytest.raises(ModelCapabilityError):
                await gateway.infer(
                    request(required_provider_features=frozenset({"structured_output"}))
                )
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert not requests


def test_duplicate_tool_argument_keys_are_deferred_to_runtime():
    """重复 key 只做 JSON 解析（后者胜出）；schema 由 Runtime 的 prepare() 判定。

    适配器不再因为参数内容不合法而让整个 Run 失败——违规会被 ToolExecutor
    变成可恢复的 REJECTED 工具结果回灌给模型。
    """
    payload = {
        "id": "chatcmpl-duplicate",
        "model": "fixture-model",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "function": {
                                "name": "tool_0",
                                "arguments": '{"query":"first","query":"second"}',
                            },
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
    }

    async def scenario():
        gateway, client = make_gateway(lambda _: httpx.Response(200, json=payload))
        try:
            return await gateway.infer(request(tool_definitions=(tool_definition(),)))
        finally:
            await client.aclose()

    response = asyncio.run(scenario())
    assert response.decision.kind is DecisionKind.INVOKE
    assert response.decision.proposals[0].arguments == {"query": "second"}


def test_tool_arguments_must_match_the_declared_schema():
    """schema 违规不再在适配器致命：提案照常产出，交由 Runtime 拒绝。

    修复前的行为是抛 ProviderProtocolError，导致一次参数失误作废整个 Run
    （对应 run-890d43 / run-53cc8 的 provider_tool_call_invalid）。
    """
    payload = {
        "id": "chatcmpl-invalid-arguments",
        "model": "fixture-model",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call-invalid",
                            "function": {
                                "name": "tool_0",
                                "arguments": '{"query":"ok","unexpected":true}',
                            },
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
    }

    async def scenario():
        gateway, client = make_gateway(lambda _: httpx.Response(200, json=payload))
        try:
            return await gateway.infer(request(tool_definitions=(tool_definition(),)))
        finally:
            await client.aclose()

    response = asyncio.run(scenario())
    assert response.decision.kind is DecisionKind.INVOKE
    assert response.decision.proposals[0].arguments == {"query": "ok", "unexpected": True}


def test_raw_tool_argument_size_limit_is_checked_before_json_decode():
    payload = {
        "id": "chatcmpl-oversized-arguments",
        "model": "fixture-model",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call-oversized",
                            "function": {
                                "name": "tool_0",
                                "arguments": (
                                    " " * (MAX_TOOL_ARGUMENT_BYTES + 1) + '{"query":"x"}'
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
        gateway, client = make_gateway(lambda _: httpx.Response(200, json=payload))
        try:
            with pytest.raises(ProviderProtocolError):
                await gateway.infer(request(tool_definitions=(tool_definition(),)))
        finally:
            await client.aclose()

    asyncio.run(scenario())


def test_request_timeout_refuses_an_expired_deadline():
    gateway, client = make_gateway(lambda _: httpx.Response(200))

    async def scenario():
        try:
            expired = (datetime.now(UTC) - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
            with pytest.raises(ProviderTimeoutError):
                await gateway.infer(request(deadline=expired))
        finally:
            await client.aclose()

    asyncio.run(scenario())


def test_request_timeout_is_capped_by_the_remaining_deadline():
    gateway, client = make_gateway(lambda _: httpx.Response(200))

    async def scenario():
        try:
            soon = (datetime.now(UTC) + timedelta(seconds=5)).isoformat().replace("+00:00", "Z")
            return gateway._request_timeout(request(deadline=soon))
        finally:
            await client.aclose()

    assert 0 < asyncio.run(scenario()) <= 5


def test_payload_merges_leading_system_messages_into_one():
    captured = {}

    def handler(incoming):
        captured["request"] = incoming
        return httpx.Response(200, json=json.loads(read_fixture("chat_completion_text.json")))

    composed = request(
        messages=(
            ContextMessage(
                role=MessageRole.SYSTEM,
                content="Core policy",
                trust=TrustLabel.TRUSTED_INSTRUCTION,
                source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="policy"),
            ),
            ContextMessage(
                role=MessageRole.SYSTEM,
                content="Profile policy",
                trust=TrustLabel.TRUSTED_INSTRUCTION,
                source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="profile"),
            ),
            ContextMessage(
                role=MessageRole.USER,
                content="hello",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-1"),
            ),
        )
    )

    async def scenario():
        gateway, client = make_gateway(handler)
        try:
            await gateway.infer(composed)
        finally:
            await client.aclose()

    asyncio.run(scenario())
    payload = json.loads(captured["request"].content)
    assert payload["messages"] == [
        {"role": "system", "content": "Core policy\n\nProfile policy"},
        {"role": "user", "content": "hello"},
    ]


def test_payload_keeps_a_single_system_message_byte_identical():
    captured = {}

    def handler(incoming):
        captured["request"] = incoming
        return httpx.Response(200, json=json.loads(read_fixture("chat_completion_text.json")))

    async def scenario():
        gateway, client = make_gateway(handler)
        try:
            await gateway.infer(request())
        finally:
            await client.aclose()

    asyncio.run(scenario())
    payload = json.loads(captured["request"].content)
    assert payload["messages"] == [
        {"role": "system", "content": "System policy"},
        {"role": "user", "content": "hello"},
    ]
