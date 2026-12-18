"""DeepSeek thinking-mode support in the Chat Completions model adapter."""

import asyncio
import json

import httpx
import pytest

from harness_adapters.model.chat_completions import (
    THINKING_PROTOCOL,
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.errors import (
    ProviderConfigurationError,
    ProviderReasoningContinuationError,
    ProviderRequestError,
    ProviderRequestInvalidError,
    ProviderToolCallError,
    ToolCallErrorReason,
)
from harness_adapters.model.targets import continuation_target_id
from harness_core.contracts.codec import ContractValidationError, to_jsonable
from harness_core.contracts.context import (
    AssistantToolCall,
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import (
    DecisionKind,
    ModelCompleted,
    ModelRequest,
    ModelStreamEvent,
    ModelStreamFailed,
    StreamEventKind,
    ToolProposalReady,
    UsageAvailability,
)
from harness_core.contracts.reasoning import (
    ProviderContinuation,
    ReasoningConfig,
    ReasoningMode,
)
from harness_core.contracts.tools import ToolDefinitionProjection

ENDPOINT = "https://provider.example/v1/chat/completions"


def config(**overrides):
    values = {
        "endpoint_url": ENDPOINT,
        "model": "fixture-model",
        "provider_id": "fixture-provider",
        "api_key": "private-api-key",
    }
    values.update(overrides)
    return ChatCompletionsConfig(**values)


def reasoning_profile(**overrides):
    values = {
        "supports_tools": True,
        "supports_stream": True,
        "usage_availability": UsageAvailability.AVAILABLE,
        "reasoning_protocol": THINKING_PROTOCOL,
        "supports_reasoning": True,
        "reasoning_supported_modes": frozenset(
            {ReasoningMode.AUTO, ReasoningMode.ENABLED, ReasoningMode.DISABLED}
        ),
        "reasoning_default_mode": ReasoningMode.ENABLED,
        "reasoning_efforts": ("low", "high", "max"),
    }
    values.update(overrides)
    return ChatCompletionsFeatureProfile(**values)


def system_message() -> ContextMessage:
    return ContextMessage(
        role=MessageRole.SYSTEM,
        content="System policy",
        trust=TrustLabel.TRUSTED_INSTRUCTION,
        source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="policy"),
    )


def user_message(content: str = "hello") -> ContextMessage:
    return ContextMessage(
        role=MessageRole.USER,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-1"),
    )


def assistant_message(
    content: str = "prior answer",
    *,
    continuation_ref: str | None = None,
    calls: tuple[AssistantToolCall, ...] = (),
) -> ContextMessage:
    return ContextMessage(
        role=MessageRole.ASSISTANT,
        content=content,
        trust=TrustLabel.AUTHORIZED_DATA,
        source=SourceRef(kind=SourceKind.MODEL_OUTPUT, ref_id="model-call-0"),
        assistant_tool_calls=calls,
        continuation_ref=continuation_ref,
    )


def tool_message(content: str = '{"result":"ok"}', call_id: str = "call-1") -> ContextMessage:
    return ContextMessage(
        role=MessageRole.TOOL,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.TOOL_RESULT, ref_id="tool-result-1"),
        tool_call_id=call_id,
    )


def request(*, messages=None, reasoning=None, continuations=(), tools=(), **overrides):
    values = {
        "model_call_id": "model-call-1",
        "run_id": "run-1",
        "trace_id": "trace-private",
        "messages": messages if messages is not None else (system_message(), user_message()),
        "tool_definitions": tools,
        "required_provider_features": frozenset({"tools"}) if tools else frozenset(),
        "output_reserve_tokens": 64,
        "reasoning": reasoning if reasoning is not None else ReasoningConfig(),
        "continuations": continuations,
    }
    values.update(overrides)
    return ModelRequest(**values)


def tool_definition() -> ToolDefinitionProjection:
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


def completion_body(**message_overrides):
    message = {"role": "assistant", "content": "answer"}
    message.update(message_overrides)
    return {
        "id": "chatcmpl-1",
        "model": "fixture-model",
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
    }


def completion_bytes(**message_overrides) -> bytes:
    return json.dumps(completion_body(**message_overrides)).encode()


def sse(chunks, *, done: bool = True) -> bytes:
    body = b"".join(f"data: {json.dumps(chunk)}\n\n".encode() for chunk in chunks)
    if done:
        body += b"data: [DONE]\n\n"
    return body


def text_chunk(**delta_overrides):
    delta = {}
    delta.update(delta_overrides)
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]}


def finish_chunk(finish_reason: str, *, delta=None, usage=None):
    chunk = {
        "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish_reason}],
    }
    if usage is not None:
        chunk["usage"] = usage
    return chunk


def tool_delta(*calls, finish_reason=None):
    return {
        "choices": [
            {
                "index": 0,
                "delta": {"tool_calls": list(calls)},
                "finish_reason": finish_reason,
            }
        ]
    }


def make_gateway(handler, *, profile_value=None, config_value=None):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(
        config=config_value or config(),
        feature_profile=profile_value or reasoning_profile(),
        client=client,
    )
    return gateway, client


def capture_handler(requests, body=None, *, status=200):
    def handler(request_value):
        requests.append(json.loads(request_value.content))
        if status != 200:
            raise AssertionError("handler must not be called")
        return httpx.Response(200, json=body if body is not None else completion_body())

    return handler


def run_infer(handler, request_value, *, profile_value=None):
    async def scenario():
        gateway, client = make_gateway(handler, profile_value=profile_value)
        try:
            return await gateway.infer(request_value)
        finally:
            await client.aclose()

    return asyncio.run(scenario())


def run_events(body, request_value, *, profile_value=None):
    async def scenario():
        gateway, client = make_gateway(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            ),
            profile_value=profile_value,
        )
        try:
            return [event async for event in gateway.stream(request_value)]
        finally:
            await client.aclose()

    return asyncio.run(scenario())


def run_facts(body, request_value, *, profile_value=None):
    async def scenario():
        gateway, client = make_gateway(
            lambda _: httpx.Response(
                200, content=body, headers={"content-type": "text/event-stream"}
            ),
            profile_value=profile_value,
        )
        try:
            return [fact async for fact in gateway.stream_control(request_value)]
        finally:
            await client.aclose()

    return asyncio.run(scenario())


def continuation(
    *,
    ref="continuation-1",
    provider_id=None,
    protocol=THINKING_PROTOCOL,
    content="prior answer",
    reasoning_content="prior reasoning",
    tool_calls=(),
):
    raw_calls = [
        {
            "id": call["id"],
            "type": "function",
            "function": {
                "name": call["function"]["name"],
                "arguments": call["function"]["arguments"],
            },
        }
        for call in tool_calls
    ]
    return ProviderContinuation(
        ref=ref,
        provider_id=provider_id
        or continuation_target_id("fixture-provider", ENDPOINT, "fixture-model"),
        protocol=protocol,
        payload={
            "content": content,
            "reasoning_content": reasoning_content,
            "tool_calls": raw_calls,
        },
        tool_call_ids=tuple(call["id"] for call in raw_calls),
    )


def test_thinking_payload_mapping():
    payloads = {}

    def capture(mode, effort=None):
        requests = []
        handler = capture_handler(requests)
        run_infer(handler, request(reasoning=ReasoningConfig(mode=mode, effort=effort)))
        payloads[(mode, effort)] = requests[0]

    capture(ReasoningMode.AUTO)
    capture(ReasoningMode.ENABLED)
    capture(ReasoningMode.DISABLED)
    capture(ReasoningMode.ENABLED, "high")
    capture(ReasoningMode.AUTO, "minimal")

    assert "thinking" not in payloads[(ReasoningMode.AUTO, None)]
    assert "reasoning_effort" not in payloads[(ReasoningMode.AUTO, None)]
    assert payloads[(ReasoningMode.ENABLED, None)]["thinking"] == {"type": "enabled"}
    assert payloads[(ReasoningMode.DISABLED, None)]["thinking"] == {"type": "disabled"}
    assert payloads[(ReasoningMode.ENABLED, "high")]["reasoning_effort"] == "high"
    assert payloads[(ReasoningMode.AUTO, "minimal")]["reasoning_effort"] == "low"
    assert all("tool_choice" not in payload for payload in payloads.values())


def test_effort_alias_and_unsupported_effort():
    requests = []
    handler = capture_handler(requests)
    run_infer(
        handler,
        request(reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED, effort="ultra")),
    )
    assert requests[0]["reasoning_effort"] == "max"

    def unused_handler(_):
        raise AssertionError("invalid effort must not reach the provider")

    with pytest.raises(ProviderConfigurationError) as raised:
        run_infer(unused_handler, request(reasoning=ReasoningConfig(effort="none")))
    assert raised.value.safe_code == "provider_configuration_error"


def test_non_reasoning_profile_does_not_send_thinking():
    requests = []
    profile = ChatCompletionsFeatureProfile()
    run_infer(capture_handler(requests), request(), profile_value=profile)
    assert "thinking" not in requests[0]

    with pytest.raises(ProviderConfigurationError):
        run_infer(
            capture_handler([]),
            request(reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED)),
            profile_value=profile,
        )
    with pytest.raises(ProviderConfigurationError):
        run_infer(
            capture_handler([]),
            request(reasoning=ReasoningConfig(effort="high")),
            profile_value=profile,
        )


def test_no_tool_choice_is_introduced_for_tool_requests():
    requests = []
    run_infer(
        capture_handler(requests),
        request(
            tools=(tool_definition(),),
            reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED),
        ),
    )
    assert "tools" in requests[0]
    assert "tool_choice" not in requests[0]


def test_non_stream_captures_private_reasoning_continuation():
    body = completion_body(content="answer", reasoning_content="private reasoning canary")
    response = run_infer(
        lambda _: httpx.Response(200, content=json.dumps(body)),
        request(reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED)),
    )
    stored = response.provider_continuation
    assert stored is not None
    assert stored.ref == "model-call-1"
    assert stored.provider_id == continuation_target_id(
        "fixture-provider", ENDPOINT, "fixture-model"
    )
    assert stored.protocol == THINKING_PROTOCOL
    assert stored.payload["content"] == "answer"
    assert stored.payload["reasoning_content"] == "private reasoning canary"
    assert stored.payload["tool_calls"] == ()
    assert stored.tool_call_ids == ()
    assert "private reasoning canary" not in json.dumps(response.to_dict())


def test_non_stream_reasoning_null_absent_and_empty_string():
    cases = [
        (completion_body(), None),
        (completion_body(reasoning_content=None), None),
        (completion_body(reasoning_content=""), ""),
    ]
    for body, expected in cases:
        response = run_infer(
            lambda _, body=body: httpx.Response(200, content=json.dumps(body)),
            request(reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED)),
        )
        assert response.provider_continuation is not None
        assert response.provider_continuation.payload["reasoning_content"] == expected


def test_non_stream_tool_call_continuation_uses_proposal_order():
    body = completion_body(
        content="",
        reasoning_content="plan",
        tool_calls=[
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "tool_0", "arguments": '{"query":"x"}'},
            }
        ],
    )
    body["choices"][0]["finish_reason"] = "tool_calls"
    response = run_infer(
        lambda _: httpx.Response(200, content=json.dumps(body)),
        request(tools=(tool_definition(),)),
    )
    assert response.decision.kind is DecisionKind.INVOKE
    stored = response.provider_continuation
    assert stored is not None
    assert stored.tool_call_ids == ("call-1",)
    assert stored.payload["content"] == ""
    assert stored.payload["reasoning_content"] == "plan"
    assert to_jsonable(stored.payload["tool_calls"]) == [
        {
            "id": "call-1",
            "type": "function",
            "function": {"name": "tool_0", "arguments": '{"query":"x"}'},
        }
    ]


def test_no_continuation_when_thinking_is_disabled():
    disabled_by_request = run_infer(
        capture_handler([], body=completion_body()),
        request(reasoning=ReasoningConfig(mode=ReasoningMode.DISABLED)),
    )
    assert disabled_by_request.provider_continuation is None

    disabled_profile = reasoning_profile(reasoning_default_mode=ReasoningMode.DISABLED)
    enabled_by_default = run_infer(
        capture_handler([], body=completion_body()),
        request(reasoning=ReasoningConfig(mode=ReasoningMode.AUTO)),
        profile_value=disabled_profile,
    )
    assert enabled_by_default.provider_continuation is None


def test_replay_renders_reasoning_content_and_tool_pairing():
    stored = continuation(
        reasoning_content="prior reasoning",
        tool_calls=[
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "tool_0", "arguments": '{"query":"x"}'},
            }
        ],
    )
    requests = []
    run_infer(
        capture_handler(requests),
        request(
            messages=(
                system_message(),
                user_message(),
                assistant_message(
                    content="prior answer",
                    continuation_ref="continuation-1",
                    calls=(AssistantToolCall(call_id="call-1", capability_id="anime-search"),),
                ),
                tool_message(call_id="call-1"),
            ),
            continuations=(stored,),
            tools=(tool_definition(),),
        ),
    )
    messages = requests[0]["messages"]
    assert messages[0] == {"role": "system", "content": "System policy"}
    assert messages[1] == {"role": "user", "content": "hello"}
    assert messages[2] == {
        "role": "assistant",
        "content": "prior answer",
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "tool_0", "arguments": '{"query":"x"}'},
            }
        ],
        "reasoning_content": "prior reasoning",
    }
    assert messages[3] == {
        "role": "tool",
        "tool_call_id": "call-1",
        "content": '{"result":"ok"}',
    }


def test_replay_omits_null_reasoning_and_preserves_empty_string():
    requests_missing = []
    run_infer(
        capture_handler(requests_missing),
        request(
            messages=(
                system_message(),
                user_message(),
                assistant_message(continuation_ref="continuation-1"),
            ),
            continuations=(continuation(reasoning_content=None),),
        ),
    )
    assert "reasoning_content" not in requests_missing[0]["messages"][2]

    requests_empty = []
    run_infer(
        capture_handler(requests_empty),
        request(
            messages=(
                system_message(),
                user_message(),
                assistant_message(continuation_ref="continuation-1"),
            ),
            continuations=(continuation(reasoning_content=""),),
        ),
    )
    assert requests_empty[0]["messages"][2]["reasoning_content"] == ""


def test_incompatible_continuation_degrades_to_legacy_assistant_message():
    requests = []
    run_infer(
        capture_handler(requests),
        request(
            messages=(
                system_message(),
                user_message(),
                assistant_message(continuation_ref="continuation-1"),
            ),
            continuations=(
                continuation(protocol="other.v1"),
                continuation(ref="continuation-2", provider_id="other-provider"),
            ),
        ),
    )
    assert requests[0]["messages"][2] == {"role": "assistant", "content": "prior answer"}


def test_assistant_tool_calls_require_compatible_continuation():
    with pytest.raises(ProviderToolCallError) as raised:
        run_infer(
            capture_handler([]),
            request(
                messages=(
                    system_message(),
                    user_message(),
                    assistant_message(
                        content="",
                        calls=(AssistantToolCall(call_id="call-1", capability_id="anime-search"),),
                    ),
                ),
                tools=(tool_definition(),),
            ),
        )
    assert raised.value.safe_code == "provider_tool_call_invalid"


def test_continuation_tool_pairing_mismatch_is_rejected():
    stored = continuation(
        tool_calls=[
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "tool_0", "arguments": '{"query":"x"}'},
            }
        ]
    )
    with pytest.raises(ProviderToolCallError):
        run_infer(
            capture_handler([]),
            request(
                messages=(
                    system_message(),
                    user_message(),
                    assistant_message(
                        content="",
                        continuation_ref="continuation-1",
                        calls=(AssistantToolCall(call_id="call-2", capability_id="anime-search"),),
                    ),
                ),
                continuations=(stored,),
                tools=(tool_definition(),),
            ),
        )


def test_stream_reasoning_is_never_public_but_is_captured():
    body = sse(
        [
            text_chunk(reasoning_content="thin"),
            text_chunk(reasoning_content="king", content="answer"),
            finish_chunk(
                "stop",
                usage={"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
            ),
        ]
    )
    events = run_events(body, request(stream=True))
    serialized = json.dumps([event.to_dict() for event in events])
    assert '"reasoning"' not in serialized.casefold()
    assert '"reasoning_content"' not in serialized.casefold()
    assert "thinking" not in serialized
    assert [event.kind for event in events] == [
        StreamEventKind.TEXT_DELTA,
        StreamEventKind.COMPLETED,
    ]
    assert events[0].safe_payload["text"] == "answer"
    response = events[-1].safe_payload
    assert response["finish_reason"] == "stop"

    facts = run_facts(body, request(stream=True))
    completed = next(fact for fact in facts if isinstance(fact, ModelCompleted))
    stored = completed.response.provider_continuation
    assert stored is not None
    assert stored.protocol == THINKING_PROTOCOL
    assert stored.payload["content"] == "answer"
    assert stored.payload["reasoning_content"] == "thinking"


def test_stream_reasoning_with_tool_calls_builds_private_continuation():
    body = sse(
        [
            text_chunk(reasoning_content="plan"),
            tool_delta(
                {
                    "index": 0,
                    "id": "call-stream-1",
                    "type": "function",
                    "function": {"name": "tool_0", "arguments": '{"query":"science'},
                }
            ),
            tool_delta(
                {
                    "index": 0,
                    "function": {"arguments": ' fiction"}'},
                },
                finish_reason="tool_calls",
            ),
        ]
    )
    facts = run_facts(body, request(stream=True, tools=(tool_definition(),)))
    completed = next(fact for fact in facts if isinstance(fact, ModelCompleted))
    stored = completed.response.provider_continuation
    assert stored is not None
    assert stored.payload["reasoning_content"] == "plan"
    assert stored.payload["tool_calls"][0]["id"] == "call-stream-1"
    assert stored.payload["tool_calls"][0]["function"]["arguments"] == '{"query":"science fiction"}'
    assert stored.tool_call_ids == ("call-stream-1",)
    proposals = [fact for fact in facts if isinstance(fact, ToolProposalReady)]
    assert len(proposals) == 1
    assert proposals[0].proposal.arguments == {"query": "science fiction"}


def _tool_call_body(name: str, arguments: str, *, call_id: str = "call-1"):
    body = completion_body(
        content="",
        reasoning_content="plan",
        tool_calls=[
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": arguments},
            }
        ],
    )
    body["choices"][0]["finish_reason"] = "tool_calls"
    return body


def test_stream_tool_arguments_outside_schema_are_not_fatal():
    body = sse(
        [
            tool_delta(
                {
                    "index": 0,
                    "id": "call-schema-1",
                    "type": "function",
                    "function": {"name": "tool_0", "arguments": '{"unexpected":"value"}'},
                },
                finish_reason="tool_calls",
            ),
        ]
    )
    facts = run_facts(body, request(stream=True, tools=(tool_definition(),)))
    assert not any(isinstance(fact, ModelStreamFailed) for fact in facts)
    proposals = [fact for fact in facts if isinstance(fact, ToolProposalReady)]
    assert len(proposals) == 1
    assert proposals[0].proposal.arguments == {"unexpected": "value"}
    completed = next(fact for fact in facts if isinstance(fact, ModelCompleted))
    assert completed.response.decision.kind is DecisionKind.INVOKE


def test_non_stream_tool_arguments_outside_schema_are_not_fatal():
    response = run_infer(
        capture_handler([], body=_tool_call_body("tool_0", '{"unexpected":"value"}')),
        request(tools=(tool_definition(),)),
    )
    assert response.decision.kind is DecisionKind.INVOKE
    assert response.decision.proposals[0].arguments == {"unexpected": "value"}


def test_non_stream_unknown_tool_name_reports_reason():
    with pytest.raises(ProviderToolCallError) as raised:
        run_infer(
            capture_handler([], body=_tool_call_body("tool_7", '{"query":"x"}')),
            request(tools=(tool_definition(),)),
        )
    assert raised.value.reason is ToolCallErrorReason.NAME_INVALID
    assert raised.value.safe_code == "provider_tool_call_invalid"


def test_stream_error_chunk_maps_to_private_incomplete_error():
    body = sse([{"error": {"message": "upstream exploded"}, "choices": []}])
    facts = run_facts(body, request(stream=True))
    assert isinstance(facts[-1], ModelStreamFailed)
    assert facts[-1].error_code == "provider_response_incomplete"


def test_stream_truncation_maps_to_private_incomplete_error():
    missing_finish = sse([text_chunk(content="partial")])
    missing_done = sse([text_chunk(content="partial"), finish_chunk("stop")], done=False)
    aborted = sse([finish_chunk("aborted")])
    for body in (missing_finish, missing_done, aborted):
        facts = run_facts(body, request(stream=True))
        assert isinstance(facts[-1], ModelStreamFailed)
        assert facts[-1].error_code == "provider_response_incomplete"


def test_stream_malformed_json_frame_maps_to_stream_protocol_error():
    body = b"data: {not-json\n\ndata: [DONE]\n\n"
    facts = run_facts(body, request(stream=True))
    assert isinstance(facts[-1], ModelStreamFailed)
    assert facts[-1].error_code == "provider_stream_protocol_error"


def test_bad_request_400_classification():
    def run_with_body(body, content_type):
        async def scenario():
            gateway, client = make_gateway(
                lambda _: httpx.Response(400, content=body, headers={"content-type": content_type})
            )
            try:
                return await gateway.infer(request())
            finally:
                await client.aclose()

        return asyncio.run(scenario())

    replay_body = json.dumps(
        {
            "error": {
                "message": "reasoning_content must be passed back with tool calls",
                "type": "invalid_request_error",
            }
        }
    ).encode()
    with pytest.raises(ProviderReasoningContinuationError) as replay:
        run_with_body(replay_body, "application/json")
    assert replay.value.safe_code == "provider_reasoning_continuation_incomplete"

    invalid_body = json.dumps(
        {"error": {"message": "bad parameter", "type": "invalid_request_error"}}
    ).encode()
    with pytest.raises(ProviderRequestInvalidError) as invalid:
        run_with_body(invalid_body, "application/json")
    assert invalid.value.safe_code == "provider_request_invalid"

    raw_canary = b"RAW-PROVIDER-SECRET-CANARY"
    with pytest.raises(ProviderRequestError) as generic:
        run_with_body(raw_canary, "text/plain")
    assert generic.value.safe_code == "provider_http_400"
    assert "RAW-PROVIDER-SECRET-CANARY" not in str(generic.value)


def test_stream_400_continuation_error_is_mapped_to_stream_fact():
    body = json.dumps(
        {
            "error": {
                "message": "reasoning_content was not passed back",
                "type": "invalid_request_error",
            }
        }
    ).encode()

    async def scenario():
        gateway, client = make_gateway(
            lambda _: httpx.Response(
                400, content=body, headers={"content-type": "application/json"}
            )
        )
        try:
            return [fact async for fact in gateway.stream_control(request(stream=True))]
        finally:
            await client.aclose()

    facts = asyncio.run(scenario())
    assert isinstance(facts[-1], ModelStreamFailed)
    assert facts[-1].error_code == "provider_reasoning_continuation_incomplete"


def test_tool_delta_null_id_name_and_type_are_tolerated():
    body = sse(
        [
            tool_delta(
                {
                    "index": 0,
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "tool_0", "arguments": '{"query":"science'},
                }
            ),
            tool_delta(
                {
                    "index": 0,
                    "id": None,
                    "type": None,
                    "function": {"name": None, "arguments": ' fiction"}'},
                },
                finish_reason="tool_calls",
            ),
        ]
    )
    facts = run_facts(body, request(stream=True, tools=(tool_definition(),)))
    proposal = next(fact for fact in facts if isinstance(fact, ToolProposalReady))
    assert proposal.proposal.proposal_id == "call-1"
    assert proposal.proposal.arguments == {"query": "science fiction"}


def test_tool_delta_protocol_errors_are_safe_coded():
    cases = [
        # Missing id on the first chunk for an index.
        sse(
            [
                tool_delta(
                    {
                        "index": 0,
                        "function": {"name": "tool_0", "arguments": '{"query":"x"}'},
                    },
                    finish_reason="tool_calls",
                )
            ]
        ),
        # Missing index on a continuation chunk.
        sse(
            [
                tool_delta(
                    {
                        "index": 0,
                        "id": "call-1",
                        "function": {"name": "tool_0", "arguments": "{"},
                    }
                ),
                tool_delta(
                    {"id": None, "function": {"arguments": "}"}},
                    finish_reason="tool_calls",
                ),
            ]
        ),
        # Out-of-order new index.
        sse(
            [
                tool_delta(
                    {
                        "index": 1,
                        "id": "call-1",
                        "function": {"name": "tool_0", "arguments": '{"query":"x"}'},
                    },
                    finish_reason="tool_calls",
                )
            ]
        ),
        # Duplicate id across indices.
        sse(
            [
                tool_delta(
                    {
                        "index": 0,
                        "id": "call-1",
                        "function": {"name": "tool_0", "arguments": '{"query":"x"}'},
                    },
                    {
                        "index": 1,
                        "id": "call-1",
                        "function": {"name": "tool_0", "arguments": '{"query":"y"}'},
                    },
                    finish_reason="tool_calls",
                )
            ]
        ),
        # Missing name at completion.
        sse(
            [
                tool_delta(
                    {"index": 0, "id": "call-1", "function": {"arguments": '{"query":"x"}'}},
                    finish_reason="tool_calls",
                )
            ]
        ),
    ]
    profile = reasoning_profile(supports_parallel_tool_calls=True)
    for body in cases:
        facts = run_facts(
            body, request(stream=True, tools=(tool_definition(),)), profile_value=profile
        )
        assert isinstance(facts[-1], ModelStreamFailed)
        assert facts[-1].error_code == "provider_tool_call_invalid"


def test_new_adapter_error_codes_are_safe_stream_codes():
    for code in (
        "provider_request_invalid",
        "provider_reasoning_continuation_incomplete",
        "provider_stream_protocol_error",
        "provider_tool_call_invalid",
        "provider_response_incomplete",
    ):
        fact = ModelStreamFailed(
            model_call_id="model-call-1",
            error_code=code,
            ordered_offset=0,
        )
        event = ModelStreamEvent.project(fact, ordered_offset=0)
        assert event is not None
        assert event.safe_payload == {"error": code}


def test_profile_reasoning_capabilities_and_validation():
    profile = reasoning_profile()
    reasoning = profile.capabilities.reasoning
    assert reasoning.supported is True
    assert reasoning.supported_modes == frozenset(
        {ReasoningMode.AUTO, ReasoningMode.ENABLED, ReasoningMode.DISABLED}
    )
    assert reasoning.default_mode is ReasoningMode.ENABLED
    assert reasoning.supports_effort is True
    assert reasoning.supported_efforts == ("low", "high", "max")
    assert reasoning.continuation_protocol == THINKING_PROTOCOL
    assert reasoning.requires_continuation_with_tools is True
    assert reasoning.supports_public_reasoning_summary is False

    legacy = ChatCompletionsFeatureProfile()
    legacy_reasoning = legacy.capabilities.reasoning
    assert legacy_reasoning.supported is False
    assert legacy_reasoning.supported_modes == frozenset()
    assert legacy_reasoning.default_mode is ReasoningMode.DISABLED
    assert legacy_reasoning.supports_effort is False
    assert legacy_reasoning.requires_continuation_with_tools is False

    with pytest.raises(ContractValidationError):
        ChatCompletionsFeatureProfile(supports_reasoning=True)
    with pytest.raises(ContractValidationError):
        reasoning_profile(reasoning_default_mode=ReasoningMode.AUTO)
    with pytest.raises(ContractValidationError):
        ChatCompletionsFeatureProfile(reasoning_efforts=("low",))
    with pytest.raises(ContractValidationError):
        reasoning_profile(reasoning_efforts=("LOW",))
    with pytest.raises(ContractValidationError):
        reasoning_profile(reasoning_protocol="")
