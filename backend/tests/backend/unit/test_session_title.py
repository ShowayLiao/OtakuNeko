from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import httpx
import pytest

from harness_adapters.model.targets import ModelTarget
from harness_host.session_title import (
    MAX_TITLE_CHARACTERS,
    TITLE_TIMEOUT_SECONDS,
    SessionTitleError,
    generate_session_title,
)

_TARGET = ModelTarget("https://api.example.com/v1", "fixture-model")
_CREDENTIAL = "SYNTHETIC_TITLE_CREDENTIAL"
_UPSTREAM_CANARY = "UPSTREAM_PROVIDER_BODY_CANARY"
_USER_TEXT = "帮我安排今天的动画观看顺序"
_ASSISTANT_TEXT = "可以先看短篇，再看剧场版。"

_Handler = Callable[[httpx.Request], httpx.Response]


def _generate(handler: _Handler) -> str:
    async def scenario() -> str:
        transport = httpx.MockTransport(handler)
        return await generate_session_title(
            _TARGET,
            _CREDENTIAL,
            user_text=_USER_TEXT,
            assistant_text=_ASSISTANT_TEXT,
            transport=transport,
        )

    return asyncio.run(scenario())


def _generate_error(handler: _Handler) -> SessionTitleError:
    with pytest.raises(SessionTitleError) as excinfo:
        _generate(handler)
    return excinfo.value


def test_title_generation_sends_the_first_turn_with_the_browser_credential() -> None:
    recorded: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        recorded["method"] = request.method
        recorded["url"] = str(request.url)
        recorded["authorization"] = request.headers["authorization"]
        recorded["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "动画观看顺序"}}]})

    title = _generate(handler)

    assert title == "动画观看顺序"
    assert recorded["method"] == "POST"
    assert recorded["url"] == "https://api.example.com/v1/chat/completions"
    assert recorded["authorization"] == f"Bearer {_CREDENTIAL}"
    body = recorded["body"]
    assert body["model"] == "fixture-model"
    assert body["stream"] is False
    assert body["max_tokens"] == 256
    assert [message["role"] for message in body["messages"]] == ["system", "user"]
    assert _USER_TEXT in body["messages"][1]["content"]
    assert _ASSISTANT_TEXT in body["messages"][1]["content"]


def test_title_generation_cleans_prefixes_quotes_and_extra_lines() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "标题：“动画观看顺序”\n这是解释，不应保留。"}}]
            },
        )

    assert _generate(handler) == "动画观看顺序"


def test_title_generation_truncates_to_the_bounded_title_length() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "标" * 80}}]})

    title = _generate(handler)
    assert len(title) == MAX_TITLE_CHARACTERS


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
def test_title_generation_maps_upstream_statuses_to_safe_codes(
    status_code: int, expected_code: str, expected_status: int
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            json={"error": {"message": _UPSTREAM_CANARY}},
            headers={"Location": "https://redirect.example/elsewhere"},
        )

    error = _generate_error(handler)
    assert (error.code, error.status) == (expected_code, expected_status)
    assert _UPSTREAM_CANARY not in str(error)
    assert _CREDENTIAL not in str(error)


def test_title_generation_rejects_empty_or_malformed_success_responses() -> None:
    empty_choices = _generate_error(lambda request: httpx.Response(200, json={"choices": []}))
    assert (empty_choices.code, empty_choices.status) == ("title_generation_failed", 502)

    blank_content = _generate_error(
        lambda request: httpx.Response(200, json={"choices": [{"message": {"content": "   "}}]})
    )
    assert (blank_content.code, blank_content.status) == ("title_generation_failed", 502)

    non_json = _generate_error(
        lambda request: httpx.Response(
            200,
            text=f"<html>{_UPSTREAM_CANARY}</html>",
            headers={"Content-Type": "text/html"},
        )
    )
    assert (non_json.code, non_json.status) == ("title_generation_failed", 502)
    assert _UPSTREAM_CANARY not in str(non_json)
    assert _CREDENTIAL not in str(non_json)


def test_title_generation_maps_connection_failures_and_timeouts() -> None:
    def connection_failure(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("synthetic connection failure", request=request)

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    connection_error = _generate_error(connection_failure)
    assert (connection_error.code, connection_error.status) == (
        "provider_network_failed",
        502,
    )
    assert _CREDENTIAL not in str(connection_error)
    timeout_error = _generate_error(timeout)
    assert (timeout_error.code, timeout_error.status) == (
        "provider_network_failed",
        502,
    )


def test_title_generation_does_not_follow_redirects() -> None:
    requests_seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(str(request.url))
        return httpx.Response(
            307, headers={"Location": "https://redirect.example/chat/completions"}
        )

    error = _generate_error(handler)
    assert (error.code, error.status) == ("provider_unavailable", 503)
    assert requests_seen == ["https://api.example.com/v1/chat/completions"]


def test_title_generation_timeout_default_is_fifteen_seconds() -> None:
    assert TITLE_TIMEOUT_SECONDS == 15.0


def test_title_client_keeps_the_environment_proxy_when_no_proxy_is_malformed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import harness_host.session_title as session_title

    calls: list[dict[str, object]] = []

    class FakeAsyncClient:
        def __init__(self, **kwargs: object) -> None:
            calls.append(kwargs)
            if len(calls) == 1:
                raise httpx.InvalidURL("Invalid port: ':1]'")

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setattr(session_title.httpx, "AsyncClient", FakeAsyncClient)

    client = session_title._create_client(transport=None, timeout=15.0)

    assert isinstance(client, FakeAsyncClient)
    assert calls == [
        {"timeout": 15.0},
        {"timeout": 15.0, "proxy": "http://127.0.0.1:7890", "trust_env": False},
    ]
