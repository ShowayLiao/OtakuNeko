from __future__ import annotations

import asyncio

import httpx
import pytest
from tests.harness.model_acceptance_support import gateway, request

from harness_adapters.model.errors import (
    ProviderAuthenticationError,
    ProviderProtocolError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)


def _infer(handler):
    async def scenario():
        cursor, client = gateway(handler)
        try:
            return await cursor.infer(request())
        finally:
            await client.aclose()

    return asyncio.run(scenario())


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ProviderAuthenticationError),
        (403, ProviderAuthenticationError),
        (408, ProviderTimeoutError),
        (504, ProviderTimeoutError),
        (500, ProviderUnavailableError),
        (503, ProviderUnavailableError),
    ],
)
def test_status_mapping_is_typed(status, error):
    with pytest.raises(error):
        _infer(lambda _: httpx.Response(status, text="private-upstream-detail"))


def test_404_is_safe_request_error():
    with pytest.raises(ProviderRequestError) as captured:
        _infer(lambda _: httpx.Response(404, text="private-404-detail"))
    assert captured.value.status_code == 404
    assert "private-404-detail" not in str(captured.value)


def test_429_fails_once_without_hidden_retry():
    calls = 0

    def handler(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "120"}, text="private-rate-detail")

    with pytest.raises(ProviderRateLimitError) as captured:
        _infer(handler)
    assert calls == 1
    assert "private-rate-detail" not in str(captured.value)


def test_malformed_json_and_empty_choices_are_protocol_errors():
    with pytest.raises(ProviderProtocolError):
        _infer(
            lambda _: httpx.Response(
                200, text="not-json", headers={"content-type": "application/json"}
            )
        )
    with pytest.raises(ProviderProtocolError):
        _infer(
            lambda _: httpx.Response(
                200, json={"choices": []}, headers={"content-type": "application/json"}
            )
        )


def test_html_and_redirect_are_protocol_errors():
    with pytest.raises(ProviderProtocolError):
        _infer(
            lambda _: httpx.Response(
                200, text="<html>bad gateway</html>", headers={"content-type": "text/html"}
            )
        )
    with pytest.raises(ProviderProtocolError):
        _infer(
            lambda _: httpx.Response(
                302, text="redirect", headers={"location": "https://elsewhere.example"}
            )
        )


def test_timeout_and_connection_error_are_safe():
    def timeout_handler(_request):
        raise httpx.ReadTimeout("private-timeout-secret")

    with pytest.raises(ProviderTimeoutError):
        _infer(timeout_handler)

    def connect_handler(_request):
        raise httpx.ConnectError("private-connect-secret")

    with pytest.raises(Exception) as captured:
        _infer(connect_handler)
    assert "private-connect-secret" not in str(captured.value)
