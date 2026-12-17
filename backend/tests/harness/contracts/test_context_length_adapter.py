"""Provider context-window overflow classification in the Chat Completions adapter."""

import asyncio
import json

import httpx
import pytest

from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.errors import (
    ProviderAuthenticationError,
    ProviderContextLengthExceededError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderRequestInvalidError,
    ProviderUnavailableError,
)
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import (
    ModelRequest,
    ModelStreamFailed,
    ModelStreamOpened,
    UsageAvailability,
)
from harness_core.contracts.reasoning import ReasoningConfig

ENDPOINT = "https://provider.example/v1/chat/completions"


def config() -> ChatCompletionsConfig:
    return ChatCompletionsConfig(
        endpoint_url=ENDPOINT,
        model="fixture-model",
        provider_id="fixture-provider",
        api_key="private-api-key",
    )


def profile() -> ChatCompletionsFeatureProfile:
    return ChatCompletionsFeatureProfile(
        supports_tools=True,
        supports_stream=True,
        usage_availability=UsageAvailability.AVAILABLE,
    )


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


def request(*, stream: bool = False) -> ModelRequest:
    return ModelRequest(
        model_call_id="model-call-1",
        run_id="run-1",
        trace_id="trace-1",
        messages=(system_message(), user_message()),
        stream=stream,
        output_reserve_tokens=64,
        reasoning=ReasoningConfig(),
        continuations=(),
    )


def make_gateway(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(config=config(), feature_profile=profile(), client=client)
    return gateway, client


def handler_returning(*, status: int, body: bytes, content_type: str = "application/json"):
    def handler(_):
        return httpx.Response(status, content=body, headers={"content-type": content_type})

    return handler


def run_infer(*, status: int, body: bytes, content_type: str = "application/json"):
    async def scenario():
        gateway, client = make_gateway(
            handler_returning(status=status, body=body, content_type=content_type)
        )
        try:
            return await gateway.infer(request())
        finally:
            await client.aclose()

    return asyncio.run(scenario())


def run_facts(*, status: int, body: bytes, content_type: str = "application/json"):
    async def scenario():
        gateway, client = make_gateway(
            handler_returning(status=status, body=body, content_type=content_type)
        )
        try:
            return [fact async for fact in gateway.stream_control(request(stream=True))]
        finally:
            await client.aclose()

    return asyncio.run(scenario())


def sse(chunks, *, done: bool = True) -> bytes:
    body = b"".join(f"data: {json.dumps(chunk)}\n\n".encode() for chunk in chunks)
    if done:
        body += b"data: [DONE]\n\n"
    return body


def text_chunk(**delta_overrides):
    delta = {}
    delta.update(delta_overrides)
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]}


def error_chunk(**error_overrides):
    error = {"message": "upstream exploded"}
    error.update(error_overrides)
    return {"error": error, "choices": []}


CONTEXT_LENGTH_BODIES = (
    json.dumps(
        {
            "error": {
                "message": "This model's maximum context length is 128000 tokens.",
                "type": "invalid_request_error",
                "code": "context_length_exceeded",
            }
        }
    ).encode(),
    json.dumps(
        {
            "error": {
                "message": (
                    "This model's maximum context length is 65536 tokens. However, your "
                    "messages resulted in 90000 tokens. Please reduce the length of the "
                    "messages."
                ),
                "type": "invalid_request_error",
            }
        }
    ).encode(),
    json.dumps(
        {
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "message": "prompt is too long: 300000 tokens > 200000 maximum",
            },
        }
    ).encode(),
)


def test_non_stream_400_context_length_is_classified():
    for body in CONTEXT_LENGTH_BODIES:
        with pytest.raises(ProviderContextLengthExceededError) as info:
            run_infer(status=400, body=body)
        assert info.value.safe_code == "context_length_exceeded"
        assert info.value.status_code == 400
        assert str(info.value) == "context_length_exceeded"


def test_non_stream_400_invalid_parameter_is_not_misclassified():
    body = json.dumps(
        {"error": {"message": "bad parameter", "type": "invalid_request_error"}}
    ).encode()
    with pytest.raises(ProviderRequestInvalidError) as info:
        run_infer(status=400, body=body)
    assert info.value.safe_code == "provider_request_invalid"


def test_non_stream_other_4xx_and_5xx_are_not_misclassified():
    cases = (
        (
            401,
            json.dumps({"error": {"message": "invalid api key"}}).encode(),
            ProviderAuthenticationError,
        ),
        (
            403,
            json.dumps({"error": {"message": "forbidden"}}).encode(),
            ProviderAuthenticationError,
        ),
        (
            429,
            json.dumps({"error": {"message": "rate limit reached"}}).encode(),
            ProviderRateLimitError,
        ),
        (
            500,
            json.dumps({"error": {"message": "context length internal failure"}}).encode(),
            ProviderUnavailableError,
        ),
        (400, b"RAW-PROVIDER-SECRET-CANARY-RATE-LIMITED", ProviderRequestError),
        (413, b"payload too large", ProviderRequestError),
        (422, b"unprocessable entity", ProviderRequestError),
    )
    for status, body, expected in cases:
        with pytest.raises(expected) as info:
            run_infer(status=status, body=body)
        assert not isinstance(info.value, ProviderContextLengthExceededError)
        assert "RAW-PROVIDER-SECRET-CANARY" not in str(info.value)
        if status in {400, 413, 422}:
            assert info.value.safe_code == f"provider_http_{status}"


def test_stream_400_context_length_is_mapped_to_stream_fact():
    facts = run_facts(status=400, body=CONTEXT_LENGTH_BODIES[0])
    assert not any(isinstance(fact, ModelStreamOpened) for fact in facts)
    assert isinstance(facts[-1], ModelStreamFailed)
    assert facts[-1].error_code == "context_length_exceeded"


def test_stream_sse_error_frame_before_content_is_context_length():
    body = sse(
        [
            error_chunk(
                message="prompt is too long: 300000 tokens > 200000 maximum",
                type="invalid_request_error",
            )
        ]
    )
    facts = run_facts(status=200, body=body, content_type="text/event-stream")
    assert isinstance(facts[0], ModelStreamOpened)
    assert isinstance(facts[-1], ModelStreamFailed)
    assert facts[-1].error_code == "context_length_exceeded"


def test_stream_sse_error_after_text_keeps_incomplete_fact():
    body = sse(
        [
            text_chunk(content="partial answer"),
            error_chunk(code="context_length_exceeded", message="context length exceeded"),
        ]
    )
    facts = run_facts(status=200, body=body, content_type="text/event-stream")
    assert isinstance(facts[-1], ModelStreamFailed)
    assert facts[-1].error_code == "provider_response_incomplete"


def test_stream_sse_error_after_reasoning_keeps_incomplete_fact():
    body = sse(
        [
            text_chunk(reasoning_content="thinking about the request"),
            error_chunk(code="context_length_exceeded", message="context length exceeded"),
        ]
    )
    facts = run_facts(status=200, body=body, content_type="text/event-stream")
    assert isinstance(facts[-1], ModelStreamFailed)
    assert facts[-1].error_code == "provider_response_incomplete"
