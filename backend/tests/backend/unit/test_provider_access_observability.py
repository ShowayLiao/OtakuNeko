from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx
import pytest

from otakuneko_infrastructure.providers.http import BangumiReadonlyHttpClient
from otakuneko_services.provider_contracts import ProviderError

_SECRET = "SYNTHETIC_PROVIDER_ACCESS_CANARY"


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def _events(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    return [
        record.provider_access for record in caplog.records if hasattr(record, "provider_access")
    ]


def test_public_read_records_source_operation_outcome_and_size(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="otakuneko.provider_access")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": 1, "name": "Synthetic"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    transport = BangumiReadonlyHttpClient(client)
    payload = _run(
        transport.request_json(
            "GET",
            "https://api.bgm.tv/v0/subjects/1",
            source_id="bangumi.public",
            operation="get_subject",
        )
    )

    assert payload == {"id": 1, "name": "Synthetic"}
    events = _events(caplog)
    assert len(events) == 1
    event = events[0]
    assert event["source_id"] == "bangumi.public"
    assert event["operation"] == "get_subject"
    assert event["outcome"] == "ok"
    assert isinstance(event["duration_ms"], float)
    assert event["response_bytes"] == len(b'{"id":1,"name":"Synthetic"}')
    assert _SECRET not in caplog.text
    _run(client.aclose())


def test_managed_failure_records_error_kind_without_payloads(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="otakuneko.provider_access")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"upstream secret payload")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    transport = BangumiReadonlyHttpClient(client)
    with pytest.raises(ProviderError, match="unavailable"):
        _run(
            transport.request_json(
                "GET",
                "https://api.bgm.tv/v0/me",
                headers={"Authorization": f"Bearer {_SECRET}"},
                source_id="bangumi.account",
                operation="read_identity",
            )
        )

    events = _events(caplog)
    assert len(events) == 1
    assert events[0]["source_id"] == "bangumi.account"
    assert events[0]["outcome"] == "error"
    assert events[0]["error_code"] == "unavailable"
    assert _SECRET not in caplog.text
    assert "upstream secret payload" not in caplog.text
    _run(client.aclose())


def test_safety_rejection_records_reason_without_credentials(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="otakuneko.provider_access")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, content=b"unexpected")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    transport = BangumiReadonlyHttpClient(client)
    with pytest.raises(ProviderError, match="unsupported"):
        _run(
            transport.request_bounded(
                "GET",
                "https://attacker.example/v0/me",
                headers={"Authorization": f"Bearer {_SECRET}"},
                max_bytes=64,
                source_id="bangumi.public",
                operation="readonly_endpoint",
            )
        )

    assert calls == []
    events = _events(caplog)
    assert len(events) == 1
    assert events[0]["outcome"] == "rejected"
    assert events[0]["error_code"] == "unsupported"
    assert _SECRET not in caplog.text
    _run(client.aclose())
