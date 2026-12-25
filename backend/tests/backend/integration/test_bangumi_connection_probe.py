from __future__ import annotations

import asyncio

import httpx
import pytest

from otakuneko_infrastructure.providers.bangumi.lookup import BangumiLookup
from otakuneko_services.provider_contracts import ProviderError


def _lookup(handler, *, gate: bool = True) -> tuple[BangumiLookup, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(recording), trust_env=False, timeout=5)
    lookup = BangumiLookup(
        base_url="https://api.bgm.tv",
        user_agent="OtakuNeko-test",
        http_client=client,
        source_gate=lambda: gate,
    )
    return lookup, seen


def _probe_error(lookup: BangumiLookup) -> ProviderError:
    async def run():
        try:
            await lookup.connection_probe()
        finally:
            await lookup.http._client.aclose() if lookup.http._client is not None else None

    with pytest.raises(ProviderError) as caught:
        asyncio.run(run())
    return caught.value


def test_bangumi_probe_uses_lightweight_fixed_calendar_endpoint() -> None:
    lookup, seen = _lookup(lambda _request: httpx.Response(200, json=[{"weekday": {"id": 1}}]))

    async def run():
        try:
            return await lookup.connection_probe()
        finally:
            await lookup.http._client.aclose()

    assert asyncio.run(run()) == "https://api.bgm.tv"
    assert len(seen) == 1
    assert seen[0].method == "GET"
    assert seen[0].url.path == "/calendar"
    assert seen[0].headers.get("authorization") is None
    assert seen[0].headers.get("cookie") is None


def test_bangumi_probe_rejects_disabled_source_without_network() -> None:
    lookup, seen = _lookup(lambda _request: httpx.Response(200, json=[]), gate=False)
    error = _probe_error(lookup)
    assert error.kind == "source_disabled"
    assert seen == []


@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (httpx.Response(401, json={"message": "unauthorized"}), "unauthorized"),
        (httpx.Response(403, json={"message": "forbidden"}), "unauthorized"),
        (httpx.Response(404, json={"message": "missing"}), "not_found"),
        (httpx.Response(407, json={"message": "proxy required"}), "proxy_error"),
        (httpx.Response(429, json={"message": "slow down"}), "rate_limited"),
        (httpx.Response(500, json={"message": "upstream"}), "unavailable"),
        (httpx.Response(503, text="maintenance"), "unavailable"),
        (httpx.Response(200, content=b"not-json"), "invalid_response"),
        (httpx.Response(200, json={"not": "a calendar"}), "invalid_response"),
        (httpx.Response(200, json=["not-an-object"]), "invalid_response"),
    ],
)
def test_bangumi_probe_classifies_http_and_shape_failures(
    response: httpx.Response, kind: str
) -> None:
    lookup, seen = _lookup(lambda _request: response)
    error = _probe_error(lookup)
    assert error.kind == kind
    assert len(seen) == 1
    # User-facing failures never contain raw upstream bodies.
    assert error.kind not in {"upstream", "maintenance"}


@pytest.mark.parametrize(
    ("raised", "kind"),
    [
        (httpx.ReadTimeout("synthetic read timeout"), "timeout"),
        (httpx.ConnectTimeout("synthetic connect timeout"), "timeout"),
        (httpx.ProxyError("synthetic proxy failure"), "proxy_error"),
        (httpx.ConnectError("synthetic connect failure"), "unavailable"),
        (httpx.ReadError("synthetic read failure"), "unavailable"),
    ],
)
def test_bangumi_probe_classifies_transport_failures_without_leaking_details(
    raised, kind: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise raised

    lookup, seen = _lookup(handler)
    error = _probe_error(lookup)
    assert error.kind == kind
    assert len(seen) == 1
    assert "synthetic" not in error.kind


def test_provider_proxy_explicit_deployment_setting_takes_precedence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from otakuneko_infrastructure.providers.http import _upstream_proxy

    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://ambient.invalid:7890")
    monkeypatch.setenv("OTAKUNEKO_PROVIDER_PROXY", "  http://provider.invalid:8080  ")
    assert _upstream_proxy() == "http://provider.invalid:8080"
    monkeypatch.setenv("OTAKUNEKO_PROVIDER_PROXY", "   ")
    assert _upstream_proxy() is None
    monkeypatch.delenv("OTAKUNEKO_PROVIDER_PROXY", raising=False)
    assert _upstream_proxy() == "http://ambient.invalid:7890"
