from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from tests.harness.model_acceptance_support import final_response, request

from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.errors import (
    ProviderError,
    ProviderProtocolError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from harness_core.contracts.models import StreamEventKind


class _Upstream:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.flaky_count = 0
        self.slow_count = 0


@contextmanager
def _server() -> Iterator[tuple[str, _Upstream]]:
    state = _Upstream()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _format: str, *_args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            if self.path == "/flaky":
                with state.lock:
                    state.flaky_count += 1
                    first = state.flaky_count == 1
                if first:
                    body = b'{"error":"rate limited"}'
                    self.send_response(429)
                    self.send_header("Retry-After", "60")
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
            if self.path == "/slow-once":
                with state.lock:
                    state.slow_count += 1
                    first = state.slow_count == 1
                if first:
                    time.sleep(0.2)
            if self.path == "/slow":
                time.sleep(0.3)
            if self.path == "/html":
                body = b"<html>not a chat completion</html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/fast")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.path == "/stream-cut":
                body = (
                    b'data: {"id":"cut","model":"fixture-model","choices":['
                    b'{"index":0,"delta":{"content":"partial"},"finish_reason":null}]}\n\n'
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", "10000")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                self.close_connection = True
                return
            if self.path == "/stream-slow":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                chunks = [
                    b'data: {"id":"slow","model":"fixture-model","choices":['
                    b'{"index":0,"delta":{"content":"slow-"},"finish_reason":null}]}\n\n',
                    b'data: {"id":"slow","model":"fixture-model","choices":['
                    b'{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n',
                    b"data: [DONE]\n\n",
                ]
                for chunk in chunks:
                    self.wfile.write(f"{len(chunk):X}\r\n".encode() + chunk + b"\r\n")
                    self.wfile.flush()
                    time.sleep(0.01)
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
                return
            text = "large-" * 5000 if self.path == "/large" else "OK"
            body = json.dumps(final_response(text), separators=(",", ":")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _gateway(base: str, path: str, *, timeout: float = 5.0, stream: bool = False):
    # Loopback fixture: never let host proxy env (e.g. NODE_USE_ENV_PROXY) break URL parsing.
    client = httpx.AsyncClient(trust_env=False)
    gateway = ChatCompletionsModelGateway(
        config=ChatCompletionsConfig(
            endpoint_url=f"{base}{path}",
            model="fixture-model",
            provider_id="local-fault",
            api_key="local-canary-key",
            timeout_seconds=timeout,
        ),
        feature_profile=ChatCompletionsFeatureProfile(supports_tools=False, supports_stream=stream),
        client=client,
    )
    return gateway, client


def test_429_then_manual_retry_succeeds(allow_loopback_connections: None):
    with _server() as (base, _):

        async def scenario():
            cursor, client = _gateway(base, "/flaky")
            try:
                with pytest.raises(ProviderRateLimitError):
                    await cursor.infer(request())
                return await cursor.infer(request())
            finally:
                await client.aclose()

        response = asyncio.run(scenario())
        assert response.decision.final is not None
        assert response.decision.final.content == "OK"


def test_timeout_then_manual_retry_succeeds(allow_loopback_connections: None):
    with _server() as (base, _):

        async def scenario():
            cursor, client = _gateway(base, "/slow-once", timeout=0.05)
            try:
                with pytest.raises(ProviderTimeoutError):
                    await cursor.infer(request())
                return await cursor.infer(request())
            finally:
                await client.aclose()

        response = asyncio.run(scenario())
        assert response.decision.final is not None


def test_stream_connection_cut_fails_without_completed(allow_loopback_connections: None):
    with _server() as (base, _):

        async def scenario():
            cursor, client = _gateway(base, "/stream-cut", stream=True)
            try:
                return [event async for event in cursor.stream(request(stream=True))]
            finally:
                await client.aclose()

        events = asyncio.run(scenario())
        assert events
        assert all(event.kind is not StreamEventKind.COMPLETED for event in events)
        assert events[-1].kind is StreamEventKind.FAILED


def test_slow_chunked_stream_completes(allow_loopback_connections: None):
    with _server() as (base, _):

        async def scenario():
            cursor, client = _gateway(base, "/stream-slow", stream=True)
            try:
                return [event async for event in cursor.stream(request(stream=True))]
            finally:
                await client.aclose()

        events = asyncio.run(scenario())
        assert events[-1].kind is StreamEventKind.COMPLETED
        text = "".join(
            event.safe_payload["text"]
            for event in events
            if event.kind is StreamEventKind.TEXT_DELTA
        )
        assert "slow-" in text


def test_large_response_is_bounded_by_contract_not_truncated_silently(
    allow_loopback_connections: None,
):
    with _server() as (base, _):

        async def scenario():
            cursor, client = _gateway(base, "/large")
            try:
                return await cursor.infer(request())
            finally:
                await client.aclose()

        response = asyncio.run(scenario())
        assert response.decision.final is not None
        assert len(response.decision.final.content) == 30_000


def test_local_server_handles_concurrent_requests(allow_loopback_connections: None):
    with _server() as (base, _):

        async def scenario():
            cursor, client = _gateway(base, "/fast")
            try:
                return await asyncio.gather(*(cursor.infer(request()) for _ in range(4)))
            finally:
                await client.aclose()

        responses = asyncio.run(scenario())
        assert len(responses) == 4
        assert all(item.decision.final is not None for item in responses)


def test_local_html_and_redirect_are_protocol_errors(allow_loopback_connections: None):
    with _server() as (base, _):

        async def scenario(path: str) -> None:
            cursor, client = _gateway(base, path)
            try:
                with pytest.raises(ProviderProtocolError):
                    await cursor.infer(request())
            finally:
                await client.aclose()

        asyncio.run(scenario("/html"))
        asyncio.run(scenario("/redirect"))


def test_connection_refused_is_safe_transport_error(allow_loopback_connections: None):
    async def scenario():
        cursor, client = _gateway("http://127.0.0.1:1", "/chat/completions")
        try:
            with pytest.raises(ProviderError) as captured:
                await cursor.infer(request())
            return captured.value
        finally:
            await client.aclose()

    error = asyncio.run(scenario())
    assert "127.0.0.1" not in str(error)
