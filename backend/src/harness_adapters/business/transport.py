"""Bounded outbound MCP transport shared by Agent tool calls and catalog discovery.

Both the Agent's tool executor and the UI catalog reach MCP servers through the same
transport rules: endpoint pinning, address classification (DNS-rebinding protection),
credential and custom-header bounds, redirect refusal, and a request timeout. Keeping
the session opening in one place prevents the discovery and execution paths from
drifting.

The module also owns the outbound policy used by server registration probes:
``validate_endpoint_url`` (syntax, scheme, address classification) and
``validate_custom_headers`` (custom header allow-list). ``allow_private_network`` is a
reserved extension point: it is off by default and only exists for explicitly enabled
deployments that must reach an MCP server on a private network.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

from httpx2 import (
    URL,
    AsyncClient,
    AsyncHTTPTransport,
    ConnectError,
    ConnectTimeout,
    InvalidURL,
    Request,
    Response,
    Timeout,
)
from httpx2._utils import URLPattern, get_environment_proxies
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

MAX_BEARER_TOKEN_LENGTH = 8192
DEFAULT_MCP_TIMEOUT_SECONDS = 10.0

MCP_ENDPOINT_MAX_LENGTH = 2048
MAX_CUSTOM_HEADERS = 16
MAX_HEADER_VALUE_LENGTH = 1024

FORBIDDEN_HEADER_NAMES = frozenset(
    {
        "host",
        "content-length",
        "content-type",
        "transfer-encoding",
        "connection",
        "keep-alive",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "upgrade",
        "accept",
        "accept-encoding",
        "user-agent",
    }
)

type McpEndpointErrorCode = Literal[
    "invalid_endpoint",
    "insecure_scheme",
    "forbidden_address",
    "invalid_headers",
    "credentials_in_url",
]

_LOOPBACK_HOSTNAMES = frozenset({"127.0.0.1", "::1", "localhost"})
# Well-known cloud metadata endpoints are rejected even when a private-network
# extension is enabled; they are never a legitimate MCP server target.
_CLOUD_METADATA_ADDRESSES = frozenset({"169.254.169.254", "100.100.100.200", "fd00:ec2::254"})
_IPV4_PRIVATE_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)
_IPV6_PRIVATE_NETWORKS = (ipaddress.IPv6Network("fc00::/7"),)
_HEADER_NAME_PATTERN = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_HOSTNAME_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9._-]{0,251}[a-z0-9])?$")
# httpcore uses this extension for the TLS server name (SNI and certificate
# verification) independently of the address the socket is opened against.
_SNI_EXTENSION = "sni_hostname"

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address


class MCPTransportError(Exception):
    """A bounded, code-carrying failure from the MCP transport boundary.

    ``cause`` keeps the underlying SDK/HTTP exception for in-process classification
    (for example: was the handshake rejected with a JSON-RPC error?), while the
    exception message stays the stable code so it is safe to surface.
    """

    def __init__(self, code: str, *, cause: BaseException | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.cause = cause


class McpEndpointError(ValueError):
    """A rejected MCP endpoint or custom-header configuration.

    ``code`` is one of the contract-level endpoint failure codes so callers can map
    it onto registration/UI errors without parsing English messages.
    """

    def __init__(self, code: McpEndpointErrorCode, message: str | None = None) -> None:
        self.code = code
        self.message = message if message is not None else code
        super().__init__(self.message)


@dataclass(frozen=True, slots=True)
class McpEndpoint:
    """A syntactically valid, address-classified MCP endpoint."""

    url: str
    host: str
    port: int | None
    loopback: bool


@dataclass(frozen=True, slots=True)
class McpHttpObservation:
    """One HTTP response observed while an MCP session was being negotiated."""

    status_code: int
    www_authenticate: str | None = None


@dataclass(slots=True)
class McpHttpObservations:
    """HTTP responses observed while a bounded MCP session was negotiated.

    The MCP SDK hides non-2xx HTTP statuses behind synthetic JSON-RPC errors, so the
    discovery/execution paths classify authentication failures from these observations
    instead of guessing from the SDK error message.
    """

    responses: list[McpHttpObservation] = field(default_factory=list)
    connect_attempted: bool = False
    tcp_connected: bool = False
    tls_connected: bool = False
    scheme: str | None = None

    @property
    def last(self) -> McpHttpObservation | None:
        return self.responses[-1] if self.responses else None

    def record(self, response: Response) -> None:
        self.responses.append(
            McpHttpObservation(
                status_code=response.status_code,
                www_authenticate=response.headers.get("www-authenticate"),
            )
        )

    def record_trace(self, event: str, info: Mapping[str, Any]) -> None:
        del info
        if event.endswith("connect_tcp.started"):
            self.connect_attempted = True
        elif event.endswith("connect_tcp.complete"):
            self.tcp_connected = True
        elif event.endswith("start_tls.complete"):
            self.tls_connected = True

    @property
    def connection_established(self) -> bool:
        if self.scheme == "https":
            return self.tls_connected
        return self.tcp_connected


def valid_mcp_endpoint(url: str) -> bool:
    """Only plain HTTP(S) MCP endpoints, never credentials/query/fragment."""

    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not parsed.path.endswith("/mcp")
    ):
        return False
    return parsed.scheme == "https" or parsed.hostname in {"127.0.0.1", "::1", "localhost"}


def _is_loopback_host(host: str) -> bool:
    if host.lower() in _LOOPBACK_HOSTNAMES:
        return True
    address = _parse_ip(host)
    return address is not None and address.is_loopback


def _parse_ip(host: str) -> Address | None:
    candidate = host.strip("[]")
    if "%" in candidate:
        candidate = candidate.split("%", 1)[0]
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def _is_private_network_address(address: Address) -> bool:
    if isinstance(address, ipaddress.IPv4Address):
        return any(address in network for network in _IPV4_PRIVATE_NETWORKS)
    return any(address in network for network in _IPV6_PRIVATE_NETWORKS)


def _validate_public_address(address: Address, host: str, *, allow_private_network: bool) -> None:
    """Reject addresses that must never be reachable from an outbound MCP session."""

    if str(address) in _CLOUD_METADATA_ADDRESSES:
        raise McpEndpointError(
            "forbidden_address",
            f"MCP endpoint host {host!r} resolves to a cloud metadata address",
        )
    if address.is_unspecified:
        raise McpEndpointError(
            "forbidden_address", f"MCP endpoint host {host!r} resolves to an unspecified address"
        )
    if address.is_loopback:
        raise McpEndpointError(
            "forbidden_address", f"MCP endpoint host {host!r} resolves to a loopback address"
        )
    if address.is_link_local:
        raise McpEndpointError(
            "forbidden_address", f"MCP endpoint host {host!r} resolves to a link-local address"
        )
    if address.is_multicast:
        raise McpEndpointError(
            "forbidden_address", f"MCP endpoint host {host!r} resolves to a multicast address"
        )
    if address.is_reserved:
        raise McpEndpointError(
            "forbidden_address", f"MCP endpoint host {host!r} resolves to a reserved address"
        )
    if _is_private_network_address(address):
        if not allow_private_network:
            raise McpEndpointError(
                "forbidden_address",
                f"MCP endpoint host {host!r} resolves to a private network address",
            )
        return
    if not address.is_global:
        raise McpEndpointError(
            "forbidden_address", f"MCP endpoint host {host!r} resolves to a non-public address"
        )


def validate_endpoint_url(url: str, *, allow_private_network: bool = False) -> McpEndpoint:
    """Validate the outbound shape of an MCP endpoint before any connection.

    Only ``http``/``https`` are accepted. Plain ``http`` is limited to loopback hosts
    (``127.0.0.1``, ``::1``, ``localhost``); ``https`` may target loopback or public
    hosts, and public hostnames are additionally DNS-classified by
    :func:`resolve_and_validate` right before the socket is opened. Credentials, query
    strings, and fragments are never accepted.
    """

    if not isinstance(url, str) or not url:
        raise McpEndpointError("invalid_endpoint", "MCP endpoint must be a non-empty string")
    if len(url) > MCP_ENDPOINT_MAX_LENGTH:
        raise McpEndpointError(
            "invalid_endpoint",
            f"MCP endpoint must be at most {MCP_ENDPOINT_MAX_LENGTH} characters",
        )
    if any(
        ord(character) < 32 or ord(character) == 127 or character.isspace() for character in url
    ):
        raise McpEndpointError(
            "invalid_endpoint",
            "MCP endpoint must not contain whitespace or control characters",
        )
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise McpEndpointError("invalid_endpoint", "MCP endpoint must be an absolute http(s) URL")
    if parsed.username is not None or parsed.password is not None:
        raise McpEndpointError("credentials_in_url", "MCP endpoint must not embed credentials")
    if parsed.query or parsed.fragment:
        raise McpEndpointError(
            "invalid_endpoint", "MCP endpoint must not carry a query string or fragment"
        )
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise McpEndpointError("invalid_endpoint", "MCP endpoint is missing a host")
    try:
        port = parsed.port
    except ValueError:
        raise McpEndpointError("invalid_endpoint", "MCP endpoint has an invalid port") from None
    if port is not None and not 0 < port < 65536:
        raise McpEndpointError("invalid_endpoint", "MCP endpoint has an invalid port")
    loopback = _is_loopback_host(host)
    if parsed.scheme == "http" and not loopback:
        raise McpEndpointError(
            "insecure_scheme", "plain http MCP endpoints are only allowed on loopback hosts"
        )
    address = _parse_ip(host)
    if address is not None:
        if loopback:
            if not address.is_loopback:
                raise McpEndpointError(
                    "forbidden_address", f"MCP endpoint host {host!r} is not a loopback address"
                )
        else:
            _validate_public_address(address, host, allow_private_network=allow_private_network)
    elif not _HOSTNAME_PATTERN.fullmatch(host):
        raise McpEndpointError("invalid_endpoint", "MCP endpoint has an invalid hostname")
    return McpEndpoint(url=url, host=host, port=port, loopback=loopback)


def validate_custom_headers(
    headers: Mapping[str, str] | Sequence[tuple[str, str]],
) -> tuple[tuple[str, str], ...]:
    """Validate operator-supplied MCP headers and return a deduplicated tuple.

    Header names must be RFC 7230 tokens, must not collide with transport-managed
    headers, and are deduplicated case-insensitively (first occurrence wins). Values are
    bounded and must not contain CR/LF or other control characters, which prevents
    header injection. ``Authorization`` is accepted here because the ``headers`` auth
    mode needs it; the bearer token always wins when both are supplied.
    """

    items = list(headers.items()) if isinstance(headers, Mapping) else list(headers)
    if len(items) > MAX_CUSTOM_HEADERS:
        raise McpEndpointError(
            "invalid_headers", f"at most {MAX_CUSTOM_HEADERS} custom headers are allowed"
        )
    validated: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name, value in items:
        if not isinstance(name, str) or not isinstance(value, str):
            raise McpEndpointError("invalid_headers", "custom headers must be string pairs")
        if not name or not _HEADER_NAME_PATTERN.fullmatch(name):
            raise McpEndpointError("invalid_headers", "custom header names must be RFC 7230 tokens")
        lowered = name.lower()
        if lowered in FORBIDDEN_HEADER_NAMES:
            raise McpEndpointError(
                "invalid_headers", f"custom header {lowered!r} is managed by the transport"
            )
        if lowered in seen:
            continue
        if len(value) > MAX_HEADER_VALUE_LENGTH:
            raise McpEndpointError(
                "invalid_headers",
                f"custom header values must be at most {MAX_HEADER_VALUE_LENGTH} characters",
            )
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise McpEndpointError(
                "invalid_headers", "custom header values must not contain control characters"
            )
        seen.add(lowered)
        validated.append((name, value))
    return tuple(validated)


async def _resolve_addresses(host: str, service: int | str) -> tuple[Address, ...]:
    """Resolve ``host`` once and return every address the resolver reported."""

    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, service, type=socket.SOCK_STREAM)
    except OSError:
        raise McpEndpointError(
            "invalid_endpoint", f"MCP endpoint host {host!r} could not be resolved"
        ) from None
    addresses: list[Address] = []
    for info in infos:
        raw_address = str(info[4][0])
        if "%" in raw_address:
            raw_address = raw_address.split("%", 1)[0]
        try:
            addresses.append(ipaddress.ip_address(raw_address))
        except ValueError:
            raise McpEndpointError(
                "invalid_endpoint",
                f"MCP endpoint host {host!r} resolved to an unparsable address",
            ) from None
    return tuple(addresses)


async def resolve_and_validate(
    host: str, port: int | None, *, allow_private_network: bool = False
) -> tuple[Address, ...]:
    """Resolve ``host``, reject off-policy answers, and return the validated addresses.

    Every address returned by the resolver is checked, not just the first one, so a
    hostname that mixes public and loopback/private addresses is rejected. The
    returned addresses are the only ones the caller may connect to: resolving the
    hostname again after this point would reopen the DNS-rebinding window.
    """

    normalized = host.strip().strip("[]").lower().rstrip(".")
    if not normalized:
        raise McpEndpointError("invalid_endpoint", "MCP endpoint is missing a host")
    service = port if port is not None else 443
    loopback_target = _is_loopback_host(normalized)
    addresses = await _resolve_addresses(normalized, service)
    if not addresses:
        raise McpEndpointError(
            "invalid_endpoint", f"MCP endpoint host {normalized!r} did not resolve"
        )
    for address in addresses:
        if loopback_target:
            if not address.is_loopback:
                raise McpEndpointError(
                    "forbidden_address",
                    f"MCP endpoint host {normalized!r} did not resolve to loopback",
                )
        else:
            _validate_public_address(
                address, normalized, allow_private_network=allow_private_network
            )
    return addresses


class _PinnedHTTPTransport(AsyncHTTPTransport):
    """Direct-connection transport that never re-resolves the endpoint hostname.

    ``resolve_and_validate`` has already approved concrete addresses. Rewriting the
    request URL to one of them means the socket is opened against the validated
    address even if a second DNS answer would point elsewhere. The original ``Host``
    header and the TLS ``sni_hostname`` extension are preserved, so virtual hosting
    and certificate verification still use the registered hostname.

    A validated hostname can legitimately resolve to several approved addresses (for
    example dual-stack IPv4/IPv6). Connection errors are retried against the next
    approved address so pinning does not regress happy-eyeballs behaviour; the retry
    only happens before any request bytes are sent, so it cannot duplicate a call.
    """

    def __init__(
        self,
        *,
        host: str,
        addresses: Sequence[Address],
        observations: McpHttpObservations | None = None,
    ) -> None:
        super().__init__()
        self._host = host
        self._addresses = tuple(addresses)
        self._observations = observations

    async def handle_async_request(self, request: Request) -> Response:
        original = request.url
        if self._observations is not None:
            self._observations.scheme = request.url.scheme
            previous_trace = request.extensions.get("trace")

            async def trace(event: str, info: Mapping[str, Any]) -> Any:
                assert self._observations is not None
                self._observations.record_trace(event, info)
                if previous_trace is not None:
                    result = previous_trace(event, info)
                    if hasattr(result, "__await__"):
                        return await result
                    return result
                return None

            request.extensions = {**request.extensions, "trace": trace}
        last_error: Exception | None = None
        for address in self._addresses:
            request.url = original.copy_with(host=address.compressed)
            request.headers.setdefault("host", original.netloc.decode("ascii"))
            request.extensions = {**request.extensions, _SNI_EXTENSION: self._host}
            try:
                return await super().handle_async_request(request)
            except (ConnectError, ConnectTimeout) as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise McpEndpointError(
            "invalid_endpoint", f"MCP endpoint host {self._host!r} had no pinned address"
        )


def _environment_proxy_for(url: str) -> str | None:
    """Return the proxy the environment configures for ``url``, if any.

    Pinning a direct connection must not silently disable ``HTTP(S)_PROXY`` and
    ``NO_PROXY`` handling. When the environment routes this endpoint through an
    operator-configured proxy, the proxy performs its own resolution, so the client
    keeps using it instead of the pinned direct transport. This mirrors how httpx
    itself resolves environment proxies (first matching pattern wins).
    """

    proxy_map = get_environment_proxies()
    if not proxy_map:
        return None
    target = URL(url)
    for pattern in sorted(proxy_map):
        try:
            matches = URLPattern(pattern).matches(target)
        except InvalidURL:  # pragma: no cover - httpx filters unparsable entries itself
            continue
        if matches:
            return proxy_map[pattern]
    return None


def _authorization_header(bearer_token: str | None) -> str | None:
    if bearer_token is None:
        return None
    if (
        not isinstance(bearer_token, str)
        or not bearer_token
        or len(bearer_token) > MAX_BEARER_TOKEN_LENGTH
    ):
        raise MCPTransportError("authentication_required")
    if any(ord(character) < 32 or ord(character) == 127 for character in bearer_token):
        raise MCPTransportError("authentication_required")
    return f"Bearer {bearer_token}"


@asynccontextmanager
async def open_mcp_client(
    url: str,
    bearer_token: str | None,
    *,
    headers: Sequence[tuple[str, str]] = (),
    timeout: float | Timeout = DEFAULT_MCP_TIMEOUT_SECONDS,
    mode: str = "auto",
    follow_redirects: bool = False,
    allow_private_network: bool = False,
    observations: McpHttpObservations | None = None,
    message_handler: Any | None = None,
) -> AsyncIterator[Client]:
    """Open one bounded MCP session against a pinned endpoint.

    ``bearer_token=None`` means the server is registered without bearer authentication,
    so no ``Authorization`` header is sent unless a custom header supplies one.
    Credentials are always supplied by the trusted backend registry, never by the MCP
    server or the UI.

    The endpoint hostname is resolved and classified exactly once, then the socket is
    pinned to the first validated address (with the original ``Host`` and TLS SNI
    preserved). The only exception is an operator-configured environment proxy: that
    proxy resolves the hostname itself, so the pinned direct transport is skipped and
    normal proxy behavior is kept.

    ``mode`` is forwarded to the MCP SDK client: ``"auto"`` first negotiates
    ``server/discover`` and falls back to the ``initialize`` handshake, ``"legacy"``
    forces the handshake. ``observations`` optionally captures the HTTP responses seen
    while negotiating, which is the only reliable way to detect a 401/403 because the
    SDK hides non-2xx statuses behind synthetic JSON-RPC errors.
    """

    endpoint = validate_endpoint_url(url, allow_private_network=allow_private_network)
    authorization = _authorization_header(bearer_token)
    custom_headers = validate_custom_headers(headers) if headers else ()
    addresses = await resolve_and_validate(
        endpoint.host, endpoint.port, allow_private_network=allow_private_network
    )
    request_headers: list[tuple[str, str]] = []
    for name, value in custom_headers:
        if authorization is not None and name.lower() == "authorization":
            # The registry-owned bearer token always wins over operator headers.
            continue
        request_headers.append((name, value))
    if authorization is not None:
        request_headers.append(("Authorization", authorization))
    event_hooks = None
    if observations is not None:

        async def _capture(response: Response) -> None:
            observations.record(response)

        event_hooks = {"response": [_capture]}
    client_options: dict[str, Any] = {
        "headers": request_headers,
        "timeout": timeout,
        "follow_redirects": follow_redirects,
        "event_hooks": event_hooks,
    }
    proxy_url = _environment_proxy_for(url)
    if proxy_url is None:
        # Direct connections are pinned to the first validated address; httpx must not
        # perform a second, attacker-influenceable DNS lookup for this endpoint.
        client_options["transport"] = _PinnedHTTPTransport(
            host=endpoint.host,
            addresses=addresses,
            observations=observations,
        )
    else:
        client_options["proxy"] = proxy_url
    async with AsyncClient(**client_options) as http_client:
        transport = streamable_http_client(url, http_client=http_client)
        session = Client(transport, mode=mode, message_handler=message_handler)
        try:
            client = await session.__aenter__()
        except MCPTransportError:
            raise
        except Exception as exc:
            # A refused connection or failed handshake is an unavailable server,
            # never a protocol/catalogue error. The original exception is kept as
            # the cause for in-process failure classification only.
            raise MCPTransportError("upstream_unavailable", cause=exc) from None
        try:
            yield client
        finally:
            await session.__aexit__(None, None, None)


__all__ = [
    "DEFAULT_MCP_TIMEOUT_SECONDS",
    "FORBIDDEN_HEADER_NAMES",
    "MAX_BEARER_TOKEN_LENGTH",
    "MAX_CUSTOM_HEADERS",
    "MAX_HEADER_VALUE_LENGTH",
    "MCPTransportError",
    "MCP_ENDPOINT_MAX_LENGTH",
    "McpEndpoint",
    "McpEndpointError",
    "McpHttpObservation",
    "McpHttpObservations",
    "open_mcp_client",
    "resolve_and_validate",
    "valid_mcp_endpoint",
    "validate_custom_headers",
    "validate_endpoint_url",
]
