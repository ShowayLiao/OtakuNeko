from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import httpx
import pytest

from harness_adapters.model.targets import ModelTarget
from harness_host.model_probe import (
    PROBE_CONNECT_TIMEOUT_SECONDS,
    PROBE_TIMEOUT_SECONDS,
    ModelProbeError,
    probe_model_target,
)

_TARGET = ModelTarget("https://api.example.com/v1", "fixture-model")
_CREDENTIAL = "SYNTHETIC_PROBE_CREDENTIAL"
_UPSTREAM_CANARY = "UPSTREAM_PROVIDER_BODY_CANARY"

_Handler = Callable[[httpx.Request], httpx.Response]


def _probe(handler: _Handler, *, credential: str = _CREDENTIAL) -> None:
    async def scenario() -> None:
        transport = httpx.MockTransport(handler)
        await probe_model_target(_TARGET, credential, transport=transport)

    asyncio.run(scenario())


def _probe_error(handler: _Handler) -> ModelProbeError:
    with pytest.raises(ModelProbeError) as excinfo:
        _probe(handler)
    return excinfo.value


def test_probe_sends_the_minimal_openai_compatible_request() -> None:
    recorded: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        recorded["method"] = request.method
        recorded["url"] = str(request.url)
        recorded["authorization"] = request.headers["authorization"]
        recorded["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]})

    _probe(handler)

    assert recorded["method"] == "POST"
    assert recorded["url"] == "https://api.example.com/v1/chat/completions"
    assert recorded["authorization"] == f"Bearer {_CREDENTIAL}"
    assert recorded["body"] == {
        "model": "fixture-model",
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 8,
        "stream": False,
    }


@pytest.mark.parametrize(
    ("status_code", "expected_code", "expected_status"),
    [
        (401, "provider_authentication_failed", 401),
        (403, "provider_authentication_failed", 401),
        (400, "model_not_available", 400),
        (404, "model_not_available", 400),
        (422, "model_not_available", 400),
        (429, "provider_unavailable", 503),
        (500, "provider_unavailable", 503),
        (503, "provider_unavailable", 503),
        (418, "provider_unavailable", 503),
        (307, "provider_unavailable", 503),
    ],
)
def test_probe_maps_upstream_statuses_to_safe_codes(
    status_code: int, expected_code: str, expected_status: int
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            json={"error": {"message": _UPSTREAM_CANARY}},
            headers={"Location": "https://redirect.example/elsewhere"},
        )

    error = _probe_error(handler)
    assert (error.code, error.status) == (expected_code, expected_status)
    assert _UPSTREAM_CANARY not in str(error)
    assert _CREDENTIAL not in str(error)


def test_probe_rejects_a_success_response_without_choices() -> None:
    error = _probe_error(lambda request: httpx.Response(200, json={"id": "response-1"}))
    assert (error.code, error.status) == ("model_not_available", 400)

    empty = _probe_error(lambda request: httpx.Response(200, json={"choices": []}))
    assert (empty.code, empty.status) == ("model_not_available", 400)


def test_probe_rejects_a_non_json_success_response() -> None:
    error = _probe_error(
        lambda request: httpx.Response(
            200,
            text=f"<html>{_UPSTREAM_CANARY}</html>",
            headers={"Content-Type": "text/html"},
        )
    )
    assert (error.code, error.status) == ("model_not_available", 400)
    assert _UPSTREAM_CANARY not in str(error)
    assert _CREDENTIAL not in str(error)


def test_probe_maps_connection_failures_to_provider_network_failed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("synthetic connection failure", request=request)

    error = _probe_error(handler)
    assert (error.code, error.status) == ("provider_network_failed", 502)
    assert _CREDENTIAL not in str(error)


def test_probe_maps_timeouts_to_provider_network_failed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    error = _probe_error(handler)
    assert (error.code, error.status) == ("provider_network_failed", 502)


def test_probe_does_not_follow_redirects() -> None:
    requests_seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(str(request.url))
        return httpx.Response(
            307,
            headers={"Location": "https://redirect.example/chat/completions"},
        )

    error = _probe_error(handler)
    assert (error.code, error.status) == ("provider_unavailable", 503)
    assert requests_seen == ["https://api.example.com/v1/chat/completions"]


def test_probe_timeout_defaults_split_connect_and_read() -> None:
    assert PROBE_CONNECT_TIMEOUT_SECONDS == 10.0
    assert PROBE_TIMEOUT_SECONDS == 30.0


def test_probe_warning_log_omits_credential(caplog: pytest.LogCaptureFixture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timeout with {_CREDENTIAL}", request=request)

    with caplog.at_level("WARNING", logger="harness_host.model_probe"):
        error = _probe_error(handler)

    assert (error.code, error.status) == ("provider_network_failed", 502)
    assert any("ReadTimeout" in record.getMessage() for record in caplog.records)
    assert all(_CREDENTIAL not in record.getMessage() for record in caplog.records)
