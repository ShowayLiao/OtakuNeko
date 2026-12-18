"""Business API client envelope and internal error-status mapping."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace

import httpx
import pytest

from otakuneko_backend.internal_api import _error
from otakuneko_backend.mcp.business_client import BusinessApiClient
from otakuneko_backend.mcp.catalog import MediaReadError

SERVICE_SECRET = "internal-media-secret-with-at-least-32-bytes"


def test_internal_api_maps_business_validation_codes_to_client_errors() -> None:
    assert _error("invalid_media_type").status_code == 400
    assert _error("invalid_status").status_code == 400
    assert _error("invalid_rating").status_code == 400
    assert _error("permission_denied").status_code == 403
    assert _error("upstream_unavailable").status_code == 503
    assert _error("internal_error").status_code == 500


def _request_error(make_response: Callable[[], httpx.Response]) -> MediaReadError:
    def handler(_request: httpx.Request) -> httpx.Response:
        return make_response()

    async def run() -> MediaReadError:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            api = BusinessApiClient(
                base_url="http://127.0.0.1/internal/v1",
                service_secret=SERVICE_SECRET,
                client=client,
            )
            with pytest.raises(MediaReadError) as excinfo:
                await api.request(SimpleNamespace(token="caller-token"), "GET", "/library/stats")
            return excinfo.value

    return asyncio.run(run())


def test_server_failure_envelope_keeps_the_business_error_code() -> None:
    error = _request_error(
        lambda: httpx.Response(500, json={"ok": False, "error": {"code": "invalid_media_type"}})
    )

    assert error.code == "invalid_arguments"


def test_unparseable_server_failure_is_upstream_unavailable() -> None:
    error = _request_error(lambda: httpx.Response(502, text="<html>bad gateway</html>"))

    assert error.code == "upstream_unavailable"


def test_client_error_envelope_keeps_the_normalised_code() -> None:
    error = _request_error(
        lambda: httpx.Response(400, json={"ok": False, "error": {"code": "invalid_status"}})
    )

    assert error.code == "invalid_arguments"
