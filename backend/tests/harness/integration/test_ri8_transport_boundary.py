"""RI8b: transport boundary observations are safe, accurate and non-invasive."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Sequence
from dataclasses import replace

import httpx
import pytest
from tests.harness.model_acceptance_support import request as model_request

from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
    TransportBoundaryObservation,
)
from harness_adapters.model.errors import ProviderUnavailableError
from harness_core.contracts.models import ModelRequest, ModelStreamEvent, ModelStreamFact

_CANARY = "hello"
_SSE_CHUNK = {
    "id": "chatcmpl-stream",
    "model": "fixture-model",
    "choices": [{"index": 0, "delta": {"content": "hi"}, "finish_reason": None}],
}


def _request(*, stream: bool = False) -> ModelRequest:
    return replace(
        model_request(stream=stream),
        model_call_id="model-call-transport",
        run_id="run-transport",
        trace_id="trace-transport",
    )


def _build(
    handler,
    records: list[TransportBoundaryObservation],
) -> tuple[ChatCompletionsModelGateway, httpx.AsyncClient]:
    async def _observe(observation: TransportBoundaryObservation) -> None:
        records.append(observation)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(
        config=ChatCompletionsConfig(
            endpoint_url="https://provider.example/v1/chat/completions",
            model="fixture-model",
            provider_id="fixture-provider",
            api_key="sk-test-secret-key",
        ),
        feature_profile=ChatCompletionsFeatureProfile(
            supports_tools=True,
            supports_stream=True,
            supports_structured_output=True,
            supports_parallel_tool_calls=False,
        ),
        client=client,
        observer=_observe,
    )
    return gateway, client


def _final_body() -> bytes:
    return json.dumps(
        {
            "id": "chatcmpl-final",
            "model": "fixture-model",
            "choices": [
                {
                    "message": {"role": "assistant", "content": "hello"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        },
        separators=(",", ":"),
    ).encode()


def _stream_body() -> bytes:
    done = {"id": "chatcmpl-stream", "choices": [{"index": 0, "finish_reason": "stop"}]}
    return (
        f"data: {json.dumps(_SSE_CHUNK, separators=(',', ':'))}\n\n"
        f"data: {json.dumps(done, separators=(',', ':'))}\n\n"
        "data: [DONE]\n\n"
    ).encode()


def test_infer_reports_handoff_and_response_metadata() -> None:
    received: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        received["body"] = request.content
        received["url"] = str(request.url)
        received["authorization"] = request.headers.get("authorization")
        return httpx.Response(
            200, content=_final_body(), headers={"content-type": "application/json"}
        )

    records: list[TransportBoundaryObservation] = []
    gateway, client = _build(handler, records)

    async def scenario() -> None:
        try:
            response = await gateway.infer(_request())
            assert response.model_id == "fixture-model"
            await client.aclose()
        except BaseException:
            await client.aclose()
            raise

    asyncio.run(scenario())

    phases = [record.phase for record in records]
    assert phases == ["request_handoff", "response_received"]
    handoff, received_response = records
    body = received["body"]
    assert isinstance(body, bytes)
    assert handoff.run_id == "run-transport"
    assert handoff.model_call_id == "model-call-transport"
    assert handoff.endpoint_host == "provider.example"
    assert handoff.model == "fixture-model"
    assert handoff.request_bytes == len(body)
    assert handoff.request_digest == hashlib.sha256(body).hexdigest()
    assert handoff.http_status is None
    assert received_response.http_status == 200
    assert received_response.response_digest == hashlib.sha256(_final_body()).hexdigest()
    assert received_response.response_bytes == len(_final_body())
    # The canary and the API key stay out of the observation records.
    serialized = repr(records)
    assert _CANARY not in serialized
    assert "sk-test-secret-key" not in serialized
    assert received["authorization"] == "Bearer sk-test-secret-key"
    assert received["url"] == "https://provider.example/v1/chat/completions"


def test_stream_reports_started_and_finished_boundaries() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=_stream_body(), headers={"content-type": "text/event-stream"}
        )

    records: list[TransportBoundaryObservation] = []
    gateway, client = _build(handler, records)

    async def scenario() -> Sequence[ModelStreamFact | ModelStreamEvent]:
        events = [event async for event in gateway.stream(_request(stream=True))]
        await client.aclose()
        return events

    events = asyncio.run(scenario())

    phases = [record.phase for record in records]
    assert phases == ["request_handoff", "response_received", "stream_started", "stream_finished"]
    finished = records[-1]
    assert finished.http_status == 200
    assert finished.stream_frames is not None and finished.stream_frames > 0
    kinds = [event.to_dict()["kind"] for event in events]
    assert "text_delta" in kinds and "completed" in kinds


def test_observer_failure_never_changes_the_model_outcome() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=_final_body(), headers={"content-type": "application/json"}
        )

    async def _failing_observer(observation: TransportBoundaryObservation) -> None:
        raise RuntimeError(f"observer exploded for {observation.phase}")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(
        config=ChatCompletionsConfig(
            endpoint_url="https://provider.example/v1/chat/completions",
            model="fixture-model",
            provider_id="fixture-provider",
            api_key="sk-test-secret-key",
        ),
        feature_profile=ChatCompletionsFeatureProfile(
            supports_tools=True,
            supports_stream=False,
            supports_structured_output=True,
            supports_parallel_tool_calls=False,
        ),
        client=client,
        observer=_failing_observer,
    )

    async def scenario() -> None:
        try:
            response = await gateway.infer(_request())
            assert response.model_id == "fixture-model"
            assert response.decision is not None
            await client.aclose()
        except BaseException:
            await client.aclose()
            raise

    asyncio.run(scenario())


def test_error_response_is_observed_with_safe_category() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, content=b"upstream unavailable")

    records: list[TransportBoundaryObservation] = []
    gateway, client = _build(handler, records)

    async def scenario() -> None:
        try:
            with pytest.raises(ProviderUnavailableError):
                await gateway.infer(_request())
            await client.aclose()
        except BaseException:
            await client.aclose()
            raise

    asyncio.run(scenario())

    phases = [record.phase for record in records]
    assert phases == ["request_handoff", "response_received", "error"]
    error = records[-1]
    assert error.http_status == 503
    assert error.error_category == "provider_unavailable"
    assert "upstream unavailable" not in repr(records)
