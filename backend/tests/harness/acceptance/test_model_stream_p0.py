from __future__ import annotations

import asyncio

from tests.harness.model_acceptance_support import gateway, request, sse, sse_chunk, tool

from harness_core.contracts.models import StreamEventKind


def _stream(handler, *, tools=()):
    async def scenario():
        cursor, client = gateway(handler, supports_stream=True)
        try:
            return [event async for event in cursor.stream(request(tools=tools, stream=True))]
        finally:
            await client.aclose()

    return asyncio.run(scenario())


def test_stream_without_done_and_without_finish_is_failed():
    body = sse_chunk(
        {
            "id": "s-1",
            "model": "fixture-model",
            "choices": [{"index": 0, "delta": {"content": "partial"}, "finish_reason": None}],
        }
    )
    events = _stream(lambda _: sse(body))
    assert events[-1].kind is StreamEventKind.FAILED
    assert all(event.kind is not StreamEventKind.COMPLETED for event in events)


def test_stream_invalid_json_chunk_is_failed():
    body = b'data: {"id":"s-1","choices":[}\n\ndata: [DONE]\n\n'
    events = _stream(lambda _: sse(body))
    assert events[-1].kind is StreamEventKind.FAILED


def test_stream_partial_tool_arguments_never_emit_proposal():
    body = sse_chunk(
        {
            "id": "s-1",
            "model": "fixture-model",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call-partial",
                                "function": {
                                    "name": "tool_0",
                                    "arguments": '{"query":"partial',
                                },
                            }
                        ]
                    },
                }
            ],
        }
    )
    events = _stream(lambda _: sse(body), tools=(tool(),))
    assert events[-1].kind is StreamEventKind.FAILED
    assert all(event.kind is not StreamEventKind.TOOL_PROPOSAL_DELTA for event in events)
    assert all(event.kind is not StreamEventKind.COMPLETED for event in events)


def test_stream_missing_done_with_finish_stop_is_failed():
    body = sse_chunk(
        {
            "id": "s-1",
            "model": "fixture-model",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
    )
    events = _stream(lambda _: sse(body))
    assert events[-1].kind is StreamEventKind.FAILED
    assert all(event.kind is not StreamEventKind.COMPLETED for event in events)
    assert all(event.kind is not StreamEventKind.TOOL_PROPOSAL_DELTA for event in events)
