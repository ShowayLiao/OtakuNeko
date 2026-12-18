from __future__ import annotations

import asyncio
import socket
from collections.abc import Coroutine
from typing import Any

import pytest
from scripts.mcp_dynamic_fixture import DEFAULT_BEARER_TOKEN, run_dynamic_fixture

from harness_adapters.business.remote_discovery import McpAuthMaterial, discover_server_tools
from harness_adapters.business.transport import (
    FORBIDDEN_HEADER_NAMES,
    MAX_CUSTOM_HEADERS,
    MAX_HEADER_VALUE_LENGTH,
    MCP_ENDPOINT_MAX_LENGTH,
    McpEndpointError,
    open_mcp_client,
    resolve_and_validate,
    validate_custom_headers,
    validate_endpoint_url,
)


def _run(coro: Coroutine[Any, Any, None]) -> None:
    asyncio.run(coro)


# --- endpoint matrix ----------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "loopback"),
    (
        ("http://127.0.0.1/mcp", True),
        ("http://127.0.0.1:8000/mcp", True),
        ("http://localhost:8021/mcp", True),
        ("http://[::1]:9000/mcp", True),
        ("https://127.0.0.1/mcp", True),
        ("https://[::1]/mcp", True),
        # A trailing-dot FQDN still resolves to loopback and is allowed for https.
        ("https://127.0.0.1./mcp", True),
        ("https://localhost./mcp", True),
        ("https://example.com/mcp", False),
        ("https://sub.example.com:8443/mcp", False),
        ("https://8.8.8.8/mcp", False),
    ),
)
def test_allowed_endpoint_matrix(url: str, loopback: bool) -> None:
    endpoint = validate_endpoint_url(url)

    assert endpoint.loopback is loopback


@pytest.mark.parametrize(
    ("url", "code"),
    (
        ("ftp://example.com/mcp", "invalid_endpoint"),
        ("file:///etc/passwd", "invalid_endpoint"),
        ("not-a-url", "invalid_endpoint"),
        ("https:///mcp", "invalid_endpoint"),
        ("", "invalid_endpoint"),
        ("https://exa mple.com/mcp", "invalid_endpoint"),
        ("https://example.com:99999/mcp", "invalid_endpoint"),
        ("https://-bad-.com/mcp", "invalid_endpoint"),
        ("https://example.com/mcp?x=1", "invalid_endpoint"),
        ("https://example.com/mcp#fragment", "invalid_endpoint"),
        ("https://user:password@example.com/mcp", "credentials_in_url"),
        # Plain http is loopback-only, so public/private hosts fail on the scheme first.
        ("http://example.com/mcp", "insecure_scheme"),
        ("http://10.0.0.1/mcp", "insecure_scheme"),
        # https may target public hosts, but the address must be publicly routable.
        ("https://10.0.0.1/mcp", "forbidden_address"),
        ("https://172.16.0.1/mcp", "forbidden_address"),
        ("https://192.168.1.1/mcp", "forbidden_address"),
        ("https://169.254.169.254/mcp", "forbidden_address"),
        ("https://169.254.1.1/mcp", "forbidden_address"),
        ("https://100.100.100.200/mcp", "forbidden_address"),
        ("https://0.0.0.0/mcp", "forbidden_address"),
        ("https://224.0.0.1/mcp", "forbidden_address"),
        ("https://240.0.0.1/mcp", "forbidden_address"),
        ("https://255.255.255.255/mcp", "forbidden_address"),
        ("https://192.0.2.1/mcp", "forbidden_address"),
        ("https://[fc00::1]/mcp", "forbidden_address"),
        ("https://[fe80::1]/mcp", "forbidden_address"),
        ("https://[fd00:ec2::254]/mcp", "forbidden_address"),
    ),
)
def test_rejected_endpoint_matrix(url: str, code: str) -> None:
    with pytest.raises(McpEndpointError) as error:
        validate_endpoint_url(url)

    assert error.value.code == code, url


def test_endpoint_length_cap_is_enforced() -> None:
    url = "https://example.com/" + "a" * (MCP_ENDPOINT_MAX_LENGTH + 1)
    with pytest.raises(McpEndpointError) as error:
        validate_endpoint_url(url)
    assert error.value.code == "invalid_endpoint"


def test_endpoint_errors_do_not_echo_embedded_credentials() -> None:
    with pytest.raises(McpEndpointError) as error:
        validate_endpoint_url("https://owner:topsecret@example.com/mcp")

    assert error.value.code == "credentials_in_url"
    assert "topsecret" not in str(error.value)


def test_allow_private_network_extension_is_explicit_and_narrow() -> None:
    endpoint = validate_endpoint_url("https://10.0.0.1/mcp", allow_private_network=True)
    assert endpoint.host == "10.0.0.1"
    assert validate_endpoint_url("https://192.168.1.1/mcp", allow_private_network=True).host
    for url in ("https://169.254.169.254/mcp", "https://100.100.100.200/mcp"):
        with pytest.raises(McpEndpointError) as error:
            validate_endpoint_url(url, allow_private_network=True)
        assert error.value.code == "forbidden_address"


# --- custom header matrix -----------------------------------------------------


@pytest.mark.parametrize("name", sorted(FORBIDDEN_HEADER_NAMES))
def test_transport_managed_headers_are_rejected(name: str) -> None:
    with pytest.raises(McpEndpointError) as error:
        validate_custom_headers({name: "value"})

    assert error.value.code == "invalid_headers"


@pytest.mark.parametrize(
    "headers",
    (
        {"X-Trace": "value\r\nX-Injected: yes"},
        {"X-Trace": "value\nnext"},
        {"X-Trace": "value\rnext"},
        {"X-Trace": "value\tnext"},
        {"X-Trace": "value\x00next"},
        {"X-Trace": "value" + "a" * MAX_HEADER_VALUE_LENGTH},
        {"bad header": "value"},
        {"X-Trace:": "value"},
        {"": "value"},
        {f"X-H-{index}": "value" for index in range(MAX_CUSTOM_HEADERS + 1)},
    ),
)
def test_invalid_custom_headers_are_rejected(headers: dict[str, str]) -> None:
    with pytest.raises(McpEndpointError) as error:
        validate_custom_headers(headers)

    assert error.value.code == "invalid_headers"


def test_valid_custom_headers_are_deduplicated_case_insensitively() -> None:
    headers = validate_custom_headers(
        [("X-Trace-Id", "abc"), ("x-trace-id", "def"), ("X-Tenant", "t1")]
    )

    assert headers == (("X-Trace-Id", "abc"), ("X-Tenant", "t1"))


def test_authorization_is_allowed_for_header_auth_mode() -> None:
    # The "headers" auth mode may carry an operator-managed Authorization value; the
    # registry bearer token still wins when both are configured (covered below).
    assert validate_custom_headers({"Authorization": "Bearer operator"}) == (
        ("Authorization", "Bearer operator"),
    )


# --- DNS rebinding guard ------------------------------------------------------


def _install_fake_dns(
    monkeypatch: pytest.MonkeyPatch,
    addresses: tuple[str, ...] = (),
    *,
    error: OSError | None = None,
) -> None:
    def fake_getaddrinfo(
        host: str,
        port: object,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> list[tuple[object, ...]]:
        del host, family, type, proto, flags
        if error is not None:
            raise error
        resolved_port = port if isinstance(port, int) else 443
        return [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, resolved_port))
            for address in addresses
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def test_resolve_and_validate_accepts_public_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_dns(monkeypatch, ("93.184.216.34",))

    _run(resolve_and_validate("example.com", 443))


def test_resolve_and_validate_rejects_dns_rebinding_to_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_dns(monkeypatch, ("93.184.216.34", "127.0.0.1"))

    with pytest.raises(McpEndpointError) as error:
        _run(resolve_and_validate("example.com", 443))
    assert error.value.code == "forbidden_address"


def test_resolve_and_validate_rejects_private_and_metadata_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for address in ("10.0.0.1", "192.168.1.20", "169.254.169.254", "100.100.100.200", "0.0.0.0"):
        _install_fake_dns(monkeypatch, (address,))
        with pytest.raises(McpEndpointError) as error:
            _run(resolve_and_validate("example.com", 443))
        assert error.value.code == "forbidden_address", address


def test_resolve_and_validate_requires_loopback_targets_to_stay_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_dns(monkeypatch, ("10.0.0.1",))
    with pytest.raises(McpEndpointError) as error:
        _run(resolve_and_validate("localhost", 8000))
    assert error.value.code == "forbidden_address"

    _install_fake_dns(monkeypatch, ("127.0.0.1", "::1"))
    _run(resolve_and_validate("localhost", 8000))


def test_resolve_and_validate_unresolvable_host_is_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_dns(monkeypatch, error=socket.gaierror("no such host"))

    with pytest.raises(McpEndpointError) as error:
        _run(resolve_and_validate("missing.example.com", 443))
    assert error.value.code == "invalid_endpoint"


def test_resolve_and_validate_allows_private_networks_only_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_dns(monkeypatch, ("10.0.0.1",))
    with pytest.raises(McpEndpointError):
        _run(resolve_and_validate("internal.example.com", 443))
    _run(resolve_and_validate("internal.example.com", 443, allow_private_network=True))

    _install_fake_dns(monkeypatch, ("169.254.169.254",))
    with pytest.raises(McpEndpointError) as error:
        _run(resolve_and_validate("metadata.example.com", 443, allow_private_network=True))
    assert error.value.code == "forbidden_address"


def test_open_mcp_client_resolves_before_opening_a_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_dns(monkeypatch, ("10.0.0.1",))

    async def probe() -> None:
        async with open_mcp_client("https://example.com/mcp", None):
            pass

    with pytest.raises(McpEndpointError) as error:
        _run(probe())
    assert error.value.code == "forbidden_address"


# --- outbound header precedence ----------------------------------------------


def test_operator_authorization_header_cannot_override_the_registry_bearer() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture(auth_mode="bearer") as fixture:
            result = await discover_server_tools(
                fixture.url,
                McpAuthMaterial(
                    auth_type="bearer",
                    bearer_token=DEFAULT_BEARER_TOKEN,
                    headers=(("Authorization", "Bearer attacker-supplied"),),
                ),
                timeout_seconds=5.0,
            )

            assert [tool.name for tool in result.tools] == ["echo", "add"]

    _run(exercise())
