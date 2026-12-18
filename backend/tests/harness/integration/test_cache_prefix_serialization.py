from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA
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
    ModelResponse,
    ModelStreamFact,
    ModelUsage,
    ProviderCapabilities,
    UsageAvailability,
)
from harness_core.contracts.tools import ToolDefinitionProjection
from harness_core.observability.metrics import project_run_metrics

FIXTURE = Path(__file__).parents[1] / "fixtures/model_protocol/cache_prefix_capture.json"


def _message(role: MessageRole, content: str, ref_id: str) -> ContextMessage:
    return ContextMessage(
        role=role,
        content=content,
        trust=TrustLabel.TRUSTED_INSTRUCTION
        if role is MessageRole.SYSTEM
        else TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(
            kind=SourceKind.INSTRUCTION if role is MessageRole.SYSTEM else SourceKind.USER_INPUT,
            ref_id=ref_id,
        ),
    )


def _request(*, run_id: str = "run-1", suffix: str = "Search the catalog") -> ModelRequest:
    return ModelRequest(
        model_call_id="model-call-1",
        run_id=run_id,
        trace_id="private-trace-id",
        messages=(
            _message(MessageRole.SYSTEM, "Trusted policy prefix", "policy"),
            _message(MessageRole.USER, "Stable reference data", "reference"),
            _message(MessageRole.USER, suffix, "query"),
        ),
        tool_definitions=(
            ToolDefinitionProjection(
                capability_id="anime-search",
                capability_version="1.0.0",
                action_id="search",
                description="Search anime",
                input_schema={
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                    "additionalProperties": False,
                },
            ),
            ToolDefinitionProjection(
                capability_id="schedule-search",
                capability_version="2.0.0",
                action_id="search",
                description="Search schedules",
                input_schema={
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                    "additionalProperties": False,
                },
            ),
        ),
    )


def _gateway(
    handler: Any,
    *,
    profile: ChatCompletionsFeatureProfile | None = None,
) -> tuple[ChatCompletionsModelGateway, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(
        config=ChatCompletionsConfig(
            endpoint_url="https://provider.example/v1/chat/completions",
            model="fixture-model",
            provider_id="fixture-provider",
            api_key="offline-only-key",
        ),
        feature_profile=profile
        or ChatCompletionsFeatureProfile(
            supports_tools=True,
            usage_availability=UsageAvailability.AVAILABLE,
        ),
        client=client,
    )
    return gateway, client


def test_capture_preserves_prefix_order_and_provider_tool_association() -> None:
    captured: dict[str, Any] = {}
    response_body = {
        "choices": [
            {
                "message": {
                    "tool_calls": [
                        {
                            "id": "provider-call-2",
                            "type": "function",
                            "function": {
                                "name": "tool_1",
                                "arguments": '{"query":"today"}',
                            },
                        }
                    ]
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {"prompt_tokens": 80, "completion_tokens": 4},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json=response_body)

    async def scenario() -> None:
        gateway, client = _gateway(handler)
        try:
            response = await gateway.infer(_request())
        finally:
            await client.aclose()
        assert response.decision.proposals[0].capability_id == "schedule-search"
        assert response.decision.proposals[0].action_id == "search"
        assert response.decision.proposals[0].proposal_id == "provider-call-2"

    asyncio.run(scenario())
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert captured["messages"] == fixture["messages"]
    assert captured["messages"][:2] == fixture["stable_prefix"]
    assert [tool["function"]["name"] for tool in captured["tools"]] == fixture["tools"]


def test_cache_key_is_omitted_unless_profile_declares_support() -> None:
    async def payload(
        profile: ChatCompletionsFeatureProfile,
        request: ModelRequest,
    ) -> dict[str, Any]:
        gateway, client = _gateway(lambda _: httpx.Response(500), profile=profile)
        try:
            return await gateway._payload(request, streaming=False)
        finally:
            await client.aclose()

    default_payload = asyncio.run(
        payload(ChatCompletionsFeatureProfile(supports_tools=True), _request())
    )
    assert "prompt_cache_key" not in default_payload

    supported_profile = ChatCompletionsFeatureProfile(
        supports_tools=True,
        supports_prompt_cache_key=True,
    )
    supported_payload = asyncio.run(
        payload(
            supported_profile,
            _request(),
        )
    )
    expected = hashlib.sha256(b"harness-cache-key-v1:run-1").hexdigest()
    assert supported_payload["prompt_cache_key"] == expected
    assert "private-trace-id" not in json.dumps(supported_payload)
    later_request_payload = asyncio.run(payload(supported_profile, _request(suffix="A later turn")))
    assert later_request_payload["prompt_cache_key"] == expected
    assert later_request_payload["messages"][:2] == supported_payload["messages"][:2]
    assert later_request_payload["messages"] != supported_payload["messages"]
    assert (
        asyncio.run(payload(supported_profile, _request(run_id="run-2")))["prompt_cache_key"]
        != expected
    )


def test_usage_decoder_keeps_missing_cache_details_unknown() -> None:
    usage = ChatCompletionsModelGateway._decode_usage(
        {
            "prompt_tokens": 80,
            "completion_tokens": 4,
            "prompt_tokens_details": {"cached_tokens": 12},
        }
    )

    assert usage is not None
    assert usage.input_tokens == 80
    assert usage.output_tokens == 4
    assert usage.cache_read_tokens == 12
    assert usage.cache_write_tokens is None
    assert usage.cache_miss_tokens is None
    assert usage.cost_usd_micros is None


def test_usage_decoder_accepts_explicit_breakdowns_and_cost() -> None:
    usage = ChatCompletionsModelGateway._decode_usage(
        {
            "prompt_tokens": 80,
            "completion_tokens": 4,
            "prompt_tokens_details": {
                "cached_tokens": 12,
                "cache_write_tokens": 8,
                "cache_miss_tokens": 60,
            },
            "cost_usd_micros": 900,
        }
    )

    assert usage is not None
    assert usage.cache_read_tokens == 12
    assert usage.cache_write_tokens == 8
    assert usage.cache_miss_tokens == 60
    assert usage.cost_usd_micros == 900


def test_stream_response_records_first_token_latency_when_observable() -> None:
    body = (
        b'data: {"choices":[{"index":0,"delta":{"content":"x"},"finish_reason":null}]}'
        b'\n\ndata: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}'
        b"\n\ndata: [DONE]\n\n"
    )

    async def scenario() -> ModelResponse:
        gateway, client = _gateway(
            lambda _: httpx.Response(
                200,
                content=body,
                headers={"content-type": "text/event-stream"},
            ),
            profile=ChatCompletionsFeatureProfile(supports_stream=True, supports_tools=True),
        )
        completed: ModelResponse | None = None
        try:
            async for fact in gateway.stream_control(replace(_request(), stream=True)):
                if isinstance(fact, ModelCompleted):
                    completed = fact.response
        finally:
            await client.aclose()
        assert completed is not None
        return completed

    response = asyncio.run(scenario())

    assert response.first_token_latency_ms is not None
    assert response.latency_ms is not None
    assert response.first_token_latency_ms <= response.latency_ms


class _UsageOverlay:
    def __init__(self, usage: ModelUsage) -> None:
        self._delegate = FakeModelA()
        self._usage = usage

    @property
    def provider_id(self) -> str:
        return self._delegate.provider_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._delegate.capabilities

    async def infer(self, request: ModelRequest) -> ModelResponse:
        response = await self._delegate.infer(request)
        return replace(
            response,
            usage=self._usage,
            latency_ms=40,
            first_token_latency_ms=12,
        )

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        async for fact in self._delegate.stream_control(request):
            if isinstance(fact, ModelCompleted):
                fact = replace(
                    fact,
                    response=replace(
                        fact.response,
                        usage=self._usage,
                        latency_ms=40,
                        first_token_latency_ms=12,
                    ),
                )
            yield fact


def test_cache_usage_metrics_do_not_change_offline_tool_execution() -> None:
    async def run(usage: ModelUsage):
        harness = make_runtime(model=_UsageOverlay(usage))
        outcome = await harness.runtime.run(make_run_request(), make_context())
        return outcome, project_run_metrics(outcome)

    plain_usage = ModelUsage(input_tokens=17, output_tokens=4)
    cache_usage = ModelUsage(
        input_tokens=17,
        output_tokens=4,
        cache_read_tokens=6,
        cache_write_tokens=3,
        cache_miss_tokens=8,
        cost_usd_micros=25,
    )
    plain_outcome, plain_metrics = asyncio.run(run(plain_usage))
    cached_outcome, cached_metrics = asyncio.run(run(cache_usage))

    assert cached_outcome.state.status == plain_outcome.state.status
    assert cached_outcome.final_answer == plain_outcome.final_answer
    assert [event.event_type for event in cached_outcome.events] == [
        event.event_type for event in plain_outcome.events
    ]
    assert cached_metrics.model_calls == plain_metrics.model_calls == 2
    assert cached_metrics.tool_calls == plain_metrics.tool_calls == 1
    assert cached_metrics.approval_requests == plain_metrics.approval_requests == 0
    assert cached_metrics.input_tokens == plain_metrics.input_tokens == 34
    assert cached_metrics.output_tokens == plain_metrics.output_tokens == 8
    assert cached_metrics.input_tokens == 34
    assert cached_metrics.cache_read_tokens == 12
    assert cached_metrics.cache_write_tokens == 6
    assert cached_metrics.cache_miss_tokens == 16
    assert cached_metrics.cost_usd_micros == 50
    assert cached_metrics.model_latency_ms_total == 80
    assert cached_metrics.first_token_latency_ms_total == 24
    assert cached_metrics.compaction_count == 0
    assert all(
        event.payload["compaction_count"] == 0
        for event in cached_outcome.events
        if event.event_type == "model.started"
    )
