from __future__ import annotations

import asyncio
import ipaddress
from collections.abc import Sequence

import httpx2
import pytest

from harness_adapters.business import transport as transport_module
from harness_adapters.business.client import (
    BusinessMCPServer,
    MCPClientError,
    call_business_tool,
)
from harness_adapters.business.definitions import CAPABILITIES_BY_ID
from harness_adapters.business.transport import (
    FORBIDDEN_HEADER_NAMES,
    MAX_CUSTOM_HEADERS,
    MAX_HEADER_VALUE_LENGTH,
    McpEndpointError,
    MCPTransportError,
    open_mcp_client,
    resolve_and_validate,
    valid_mcp_endpoint,
    validate_custom_headers,
    validate_endpoint_url,
)
from otakuneko_backend.mcp.bangumi_capabilities import bangumi_api_definition

_PUBLIC_ADDRESS = ipaddress.ip_address("93.184.216.34")
_POST_REBIND_ADDRESS = ipaddress.ip_address("127.0.0.1")


class _CapturedClient:
    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        raise RuntimeError("captured")


def _capture_client(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    captured: dict[str, object] = {}

    class _Client(_CapturedClient):
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)
            raise RuntimeError("captured")

    monkeypatch.setattr(transport_module, "AsyncClient", _Client)
    return captured


def _probe(
    url: str,
    token: str | None,
    *,
    headers: Sequence[tuple[str, str]] = (),
) -> None:
    async def run() -> None:
        async with open_mcp_client(url, token, headers=headers):
            pass

    asyncio.run(run())


def test_valid_mcp_endpoint_old_semantics_are_preserved() -> None:
    # discovery.py and registry.py still rely on the legacy path/scheme rules.
    assert valid_mcp_endpoint("http://127.0.0.1:8000/mcp")
    assert valid_mcp_endpoint("http://localhost:8000/mcp")
    assert valid_mcp_endpoint("https://example.com/mcp")
    assert valid_mcp_endpoint("https://[::1]:8000/mcp")
    assert not valid_mcp_endpoint("https://example.com/other")
    assert not valid_mcp_endpoint("http://example.com/mcp")
    assert not valid_mcp_endpoint("https://user:pw@example.com/mcp")
    assert not valid_mcp_endpoint("https://example.com/mcp?x=1")


def test_mcp_transport_error_keeps_code_and_cause() -> None:
    cause = RuntimeError("socket refused")
    error = MCPTransportError("upstream_unavailable", cause=cause)

    assert error.code == "upstream_unavailable"
    assert error.cause is cause
    assert str(error) == "upstream_unavailable"
    assert MCPTransportError("authentication_required").cause is None


def test_validate_endpoint_url_classifies_hosts_and_ports() -> None:
    loopback = validate_endpoint_url("http://127.0.0.1:8000/mcp")
    assert (loopback.host, loopback.port, loopback.loopback) == ("127.0.0.1", 8000, True)

    localhost = validate_endpoint_url("http://localhost:9000/mcp")
    assert (localhost.host, localhost.port, localhost.loopback) == ("localhost", 9000, True)

    ipv6 = validate_endpoint_url("https://[::1]/mcp")
    assert (ipv6.host, ipv6.port, ipv6.loopback) == ("::1", None, True)

    public = validate_endpoint_url("https://Example.COM:8443/mcp")
    assert (public.host, public.port, public.loopback) == ("example.com", 8443, False)


def test_private_network_access_requires_an_explicit_extension_flag() -> None:
    with pytest.raises(McpEndpointError) as error:
        validate_endpoint_url("https://10.0.0.1/mcp")
    assert error.value.code == "forbidden_address"

    allowed = validate_endpoint_url("https://10.0.0.1/mcp", allow_private_network=True)
    assert allowed.host == "10.0.0.1"

    # The extension never unlocks cloud metadata endpoints.
    with pytest.raises(McpEndpointError) as metadata:
        validate_endpoint_url("https://169.254.169.254/mcp", allow_private_network=True)
    assert metadata.value.code == "forbidden_address"


def test_validate_custom_headers_accepts_trace_headers_and_deduplicates() -> None:
    headers = validate_custom_headers([("X-Trace-Id", "abc"), ("x-trace-id", "later")])

    assert headers == (("X-Trace-Id", "abc"),)


def test_validate_custom_headers_rejects_transport_managed_fields() -> None:
    for name in sorted(FORBIDDEN_HEADER_NAMES):
        with pytest.raises(McpEndpointError) as error:
            validate_custom_headers({name: "value"})
        assert error.value.code == "invalid_headers", name


def test_validate_custom_headers_bounds_injection_and_values() -> None:
    too_many_headers = {f"X-H-{index}": "value" for index in range(MAX_CUSTOM_HEADERS + 1)}
    with pytest.raises(McpEndpointError) as too_many:
        validate_custom_headers(too_many_headers)
    assert too_many.value.code == "invalid_headers"

    with pytest.raises(McpEndpointError) as long_value:
        validate_custom_headers({"X-Long": "a" * (MAX_HEADER_VALUE_LENGTH + 1)})
    assert long_value.value.code == "invalid_headers"

    with pytest.raises(McpEndpointError) as injection:
        validate_custom_headers({"X-Trace": "value\r\nX-Injected: yes"})
    assert injection.value.code == "invalid_headers"

    with pytest.raises(McpEndpointError) as bad_name:
        validate_custom_headers({"bad header": "value"})
    assert bad_name.value.code == "invalid_headers"


def test_open_mcp_client_rejects_bad_bearer_tokens_before_connecting() -> None:
    for token in ("", "a" * 8193, "bad\r\ntoken"):
        with pytest.raises(MCPTransportError) as error:
            _probe("http://127.0.0.1:1/mcp", token)
        assert error.value.code == "authentication_required", repr(token)


def test_open_mcp_client_rejects_invalid_endpoints_before_connecting() -> None:
    cases = (
        ("http://example.com/mcp", "insecure_scheme"),
        ("https://10.0.0.1/mcp", "forbidden_address"),
        ("https://169.254.169.254/mcp", "forbidden_address"),
        ("https://user:pw@example.com/mcp", "credentials_in_url"),
        ("https://example.com/mcp?x=1", "invalid_endpoint"),
        ("not-an-url", "invalid_endpoint"),
    )
    for url, code in cases:
        with pytest.raises(McpEndpointError) as error:
            _probe(url, None)
        assert error.value.code == code, url


def test_open_mcp_client_pins_headers_redirects_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class _RecordingAsyncClient:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)
            raise RuntimeError("captured")

    monkeypatch.setattr(transport_module, "AsyncClient", _RecordingAsyncClient)

    async def probe() -> None:
        async with open_mcp_client(
            "http://127.0.0.1:8000/mcp",
            "registry-token",
            headers=(("Authorization", "Bearer operator"), ("X-Trace-Id", "abc")),
            timeout=7.0,
        ):
            pass

    with pytest.raises(RuntimeError):
        asyncio.run(probe())

    assert captured["follow_redirects"] is False
    assert captured["timeout"] == 7.0
    assert captured["headers"] == [
        ("X-Trace-Id", "abc"),
        ("Authorization", "Bearer registry-token"),
    ]


@pytest.mark.parametrize(
    ("tool_name", "expected_read_timeout"),
    [
        ("library_sync_preview", 120.0),
        ("library_sync_apply", 120.0),
        ("library_stats", 10.0),
        ("library_add", 15.0),
        ("library_update", 15.0),
        ("library_remove", 15.0),
        ("progress_record", 15.0),
        ("progress_set_units", 15.0),
        ("progress_delete", 15.0),
        ("plan_create", 15.0),
        ("plan_update", 15.0),
        ("plan_delete", 15.0),
        ("calendar_create", 15.0),
        ("calendar_update", 15.0),
        ("calendar_cancel", 15.0),
    ],
)
def test_first_party_mcp_extends_only_library_sync_read_timeouts(
    monkeypatch: pytest.MonkeyPatch, tool_name: str, expected_read_timeout: float
) -> None:
    captured = _capture_client(monkeypatch)
    definition = CAPABILITIES_BY_ID[f"otakuneko.{tool_name}"]
    server = BusinessMCPServer("media", "http://127.0.0.1:8000/mcp", (definition,))

    with pytest.raises(MCPClientError, match="upstream_unavailable"):
        asyncio.run(
            call_business_tool(server, tool_name=tool_name, arguments={}, bearer_token="test")
        )

    timeout = httpx2.Timeout(captured["timeout"])
    assert timeout.read == expected_read_timeout
    assert timeout.connect == timeout.write == timeout.pool == 10.0


def test_business_mcp_honors_capability_read_timeout_above_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _capture_client(monkeypatch)
    definition = bangumi_api_definition()
    server = BusinessMCPServer(
        "bangumi",
        "http://127.0.0.1:8000/mcp",
        (definition,),
        wire_tool_names={"bangumi.api": "bangumi_api"},
    )

    with pytest.raises(MCPClientError, match="upstream_unavailable"):
        asyncio.run(
            call_business_tool(
                server,
                tool_name="bangumi_api",
                arguments={"endpoint": "search_subjects", "params": {}},
                bearer_token="test",
            )
        )

    timeout = httpx2.Timeout(captured["timeout"])
    assert timeout.read == 15.0
    assert timeout.connect == timeout.write == timeout.pool == 10.0


def test_resolve_and_validate_returns_the_validated_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def resolver(host: str, service: int | str) -> tuple[ipaddress.IPv4Address, ...]:
        assert (host, service) == ("mcp.example.com", 8443)
        return (_PUBLIC_ADDRESS,)

    monkeypatch.setattr(transport_module, "_resolve_addresses", resolver)

    addresses = asyncio.run(resolve_and_validate("mcp.example.com", 8443))

    assert addresses == (_PUBLIC_ADDRESS,)


def test_open_mcp_client_pins_the_validated_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolutions: list[str] = []

    async def resolver(host: str, service: int | str) -> tuple[ipaddress.IPv4Address, ...]:
        resolutions.append(host)
        # A rebinding resolver: the first (validated) answer is public, every later
        # answer points at loopback. The connection must never ask again.
        return (_PUBLIC_ADDRESS,) if len(resolutions) == 1 else (_POST_REBIND_ADDRESS,)

    monkeypatch.setattr(transport_module, "_resolve_addresses", resolver)
    monkeypatch.setattr(transport_module, "_environment_proxy_for", lambda url: None)
    captured = _capture_client(monkeypatch)

    async def probe() -> None:
        async with open_mcp_client("https://mcp.example.com:8443/mcp", None):
            pass

    with pytest.raises(RuntimeError):
        asyncio.run(probe())

    transport = captured["transport"]
    assert isinstance(transport, transport_module._PinnedHTTPTransport)
    assert resolutions == ["mcp.example.com"]

    seen: list[httpx2.Request] = []

    async def fake_handle(_transport: object, request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200)

    monkeypatch.setattr(transport_module.AsyncHTTPTransport, "handle_async_request", fake_handle)

    request = httpx2.Request("POST", "https://mcp.example.com:8443/mcp")
    asyncio.run(transport.handle_async_request(request))

    pinned = seen[0]
    assert pinned.url.host == str(_PUBLIC_ADDRESS)
    assert pinned.headers["host"] == "mcp.example.com:8443"
    assert pinned.extensions["sni_hostname"] == "mcp.example.com"


def test_pinned_transport_falls_back_to_the_next_validated_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unreachable = ipaddress.ip_address("93.184.216.34")
    reachable = ipaddress.ip_address("93.184.216.35")
    attempts: list[str] = []

    async def fake_handle(_transport: object, request: httpx2.Request) -> httpx2.Response:
        attempts.append(request.url.host)
        if request.url.host == str(unreachable):
            raise httpx2.ConnectError("unreachable")
        return httpx2.Response(200)

    monkeypatch.setattr(transport_module.AsyncHTTPTransport, "handle_async_request", fake_handle)
    transport = transport_module._PinnedHTTPTransport(
        host="mcp.example.com", addresses=(unreachable, reachable)
    )
    request = httpx2.Request("POST", "https://mcp.example.com:8443/mcp")

    response = asyncio.run(transport.handle_async_request(request))

    assert response.status_code == 200
    assert attempts == [str(unreachable), str(reachable)]
    assert request.url.host == str(reachable)
    assert request.headers["host"] == "mcp.example.com:8443"
    assert request.extensions["sni_hostname"] == "mcp.example.com"


def test_open_mcp_client_keeps_environment_proxy_semantics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def resolver(host: str, service: int | str) -> tuple[ipaddress.IPv4Address, ...]:
        return (_PUBLIC_ADDRESS,)

    monkeypatch.setattr(transport_module, "_resolve_addresses", resolver)
    monkeypatch.setattr(
        transport_module,
        "_environment_proxy_for",
        lambda url: "http://proxy.internal:3128",
    )
    captured = _capture_client(monkeypatch)

    async def probe() -> None:
        async with open_mcp_client("https://mcp.example.com/mcp", None):
            pass

    with pytest.raises(RuntimeError):
        asyncio.run(probe())

    assert captured["proxy"] == "http://proxy.internal:3128"
    assert "transport" not in captured


def test_environment_proxy_helper_mirrors_httpx_matching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        transport_module,
        "get_environment_proxies",
        lambda: {"https://": "http://proxy.internal:3128"},
    )
    assert (
        transport_module._environment_proxy_for("https://mcp.example.com/mcp")
        == "http://proxy.internal:3128"
    )

    # NO_PROXY entries win because httpx matches the first sorted pattern.
    monkeypatch.setattr(
        transport_module,
        "get_environment_proxies",
        lambda: {
            "all://*mcp.example.com": None,
            "https://": "http://proxy.internal:3128",
        },
    )
    assert transport_module._environment_proxy_for("https://mcp.example.com/mcp") is None
