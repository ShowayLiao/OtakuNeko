"""Local MCP + OAuth authorization server fixture (contract §13.5).

The fixture is a real HTTP server: an MCP streamable-HTTP endpoint protected by a
Bearer token plus the minimal OAuth 2.1 authorization-server surface needed for
discovery, dynamic client registration, PKCE authorization and token refresh.
Nothing leaves the loopback interface.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import hashlib
import json
import secrets
import socket
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

DEFAULT_SCOPE = "mcp.read"
DEFAULT_ACCESS_TOKEN_TTL_SECONDS = 3600.0


@dataclass(slots=True)
class FixtureClient:
    client_id: str
    redirect_uris: tuple[str, ...]
    token_endpoint_auth_method: str
    client_secret: str | None = field(repr=False)


@dataclass(slots=True)
class FixtureCode:
    client_id: str
    redirect_uri: str
    code_challenge: str
    scope: str
    resource: str | None


@dataclass(slots=True)
class FixtureRefreshToken:
    client_id: str
    scope: str
    resource: str | None


def _new_counters() -> dict[str, int]:
    return {
        "registration_requests": 0,
        "authorize_requests": 0,
        "authorize_grants": 0,
        "authorize_errors": 0,
        "token_requests": 0,
        "authorization_code_requests": 0,
        "refresh_requests": 0,
    }


@dataclass(slots=True)
class OAuthFixtureState:
    """Mutable knobs and observed traffic for the fixture server."""

    issuer: str
    resource_url: str
    scopes_supported: tuple[str, ...] = (DEFAULT_SCOPE,)
    auth_methods_supported: tuple[str, ...] = ("none",)
    include_resource_metadata: bool = True
    resource_metadata_override: str | None = None
    authorization_servers_override: tuple[str, ...] | None = None
    registration_enabled: bool = True
    prm_status: int = 200
    authorization_server_status: int = 200
    openid_configuration_status: int = 200
    authorize_error: str | None = None
    token_error_status: int | None = None
    refresh_error_status: int | None = None
    refresh_invalid_grant: bool = False
    access_token_ttl: float = DEFAULT_ACCESS_TOKEN_TTL_SECONDS
    clients: dict[str, FixtureClient] = field(default_factory=dict)
    codes: dict[str, FixtureCode] = field(default_factory=dict)
    access_tokens: dict[str, float] = field(default_factory=dict)
    refresh_tokens: dict[str, FixtureRefreshToken] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=_new_counters)
    token_requests: list[dict[str, Any]] = field(default_factory=list)

    # -- Token helpers -----------------------------------------------------

    def issue_access_token(self, ttl: float | None = None) -> str:
        token = "at-" + secrets.token_urlsafe(24)
        lifetime = self.access_token_ttl if ttl is None else ttl
        self.access_tokens[token] = time.monotonic() + lifetime
        return token

    def issue_refresh_token(self, client_id: str, scope: str, resource: str | None) -> str:
        token = "rt-" + secrets.token_urlsafe(24)
        self.refresh_tokens[token] = FixtureRefreshToken(
            client_id=client_id, scope=scope, resource=resource
        )
        return token

    def valid_access_token(self, token: str) -> bool:
        expires_at = self.access_tokens.get(token)
        if expires_at is None:
            return False
        if time.monotonic() >= expires_at:
            self.access_tokens.pop(token, None)
            return False
        return True

    def challenge_header(self) -> str:
        if not self.include_resource_metadata:
            return "Bearer"
        metadata_url = (
            self.resource_metadata_override or f"{self.issuer}/.well-known/oauth-protected-resource"
        )
        return f'Bearer resource_metadata="{metadata_url}"'


class BearerAuthMiddleware:
    """Require a Bearer token for the MCP endpoint; advertise resource metadata."""

    def __init__(self, app: ASGIApp, *, state: OAuthFixtureState) -> None:
        self.app = app
        self.state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") == "http" and scope.get("path") == "/mcp":
            headers = {key.lower(): value for key, value in scope.get("headers", [])}
            raw = headers.get(b"authorization", b"").decode("latin-1")
            token = ""
            prefix = "bearer "
            if raw.lower().startswith(prefix):
                token = raw[len(prefix) :].strip()
            if not token or not self.state.valid_access_token(token):
                response = JSONResponse(
                    {"error": "unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": self.state.challenge_header()},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


@dataclass(frozen=True, slots=True)
class McpOAuthFixture:
    app: Starlette
    resource_url: str
    issuer: str
    state: OAuthFixtureState


def _s256_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _string(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _error_redirect(redirect_uri: str, state_value: str, error: str) -> RedirectResponse:
    query = urlencode({"error": error, "state": state_value})
    return RedirectResponse(f"{redirect_uri}?{query}", status_code=302)


def build_fixture(
    port: int,
    *,
    auth_methods: tuple[str, ...] = ("none",),
    include_resource_metadata: bool = True,
    registration_enabled: bool = True,
) -> McpOAuthFixture:
    """Build the fixture ASGI app for ``http://127.0.0.1:{port}``."""
    issuer = f"http://127.0.0.1:{port}"
    resource_url = f"{issuer}/mcp"
    state = OAuthFixtureState(
        issuer=issuer,
        resource_url=resource_url,
        auth_methods_supported=auth_methods,
        include_resource_metadata=include_resource_metadata,
        registration_enabled=registration_enabled,
    )

    mcp = MCPServer("otakuneko-oauth-fixture")

    @mcp.tool()
    def ping() -> str:
        """Return a fixed health value."""
        return "pong"

    app = mcp.streamable_http_app(stateless_http=True, host="127.0.0.1")
    app.add_middleware(BearerAuthMiddleware, state=state)

    async def protected_resource_metadata(request: Request) -> Response:
        del request
        if state.prm_status != 200:
            return JSONResponse({"error": "server_error"}, status_code=state.prm_status)
        servers = (
            list(state.authorization_servers_override)
            if state.authorization_servers_override is not None
            else [state.issuer]
        )
        return JSONResponse(
            {
                "resource": state.resource_url,
                "authorization_servers": servers,
                "scopes_supported": list(state.scopes_supported),
                "bearer_methods_supported": ["header"],
            }
        )

    def authorization_server_document() -> dict[str, Any]:
        document: dict[str, Any] = {
            "issuer": state.issuer,
            "authorization_endpoint": f"{state.issuer}/authorize",
            "token_endpoint": f"{state.issuer}/token",
            "scopes_supported": list(state.scopes_supported),
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": list(state.auth_methods_supported),
        }
        if state.registration_enabled:
            document["registration_endpoint"] = f"{state.issuer}/register"
        return document

    async def authorization_server_metadata(request: Request) -> Response:
        del request
        if state.authorization_server_status != 200:
            return JSONResponse(
                {"error": "server_error"}, status_code=state.authorization_server_status
            )
        return JSONResponse(authorization_server_document())

    async def openid_configuration(request: Request) -> Response:
        del request
        if state.openid_configuration_status != 200:
            return JSONResponse(
                {"error": "server_error"}, status_code=state.openid_configuration_status
            )
        return JSONResponse(authorization_server_document())

    async def register(request: Request) -> Response:
        state.counters["registration_requests"] += 1
        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse({"error": "invalid_client_metadata"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"error": "invalid_client_metadata"}, status_code=400)
        redirect_uris = payload.get("redirect_uris")
        if (
            not isinstance(redirect_uris, list)
            or not redirect_uris
            or not all(isinstance(item, str) and item for item in redirect_uris)
        ):
            return JSONResponse({"error": "invalid_redirect_uri"}, status_code=400)
        requested_method = payload.get("token_endpoint_auth_method", "client_secret_post")
        if requested_method not in state.auth_methods_supported:
            return JSONResponse({"error": "invalid_client_metadata"}, status_code=400)
        method = str(requested_method)
        client_id = "fixture-client-" + secrets.token_urlsafe(8)
        client_secret = (
            "fixture-secret-" + secrets.token_urlsafe(16)
            if method == "client_secret_post"
            else None
        )
        state.clients[client_id] = FixtureClient(
            client_id=client_id,
            redirect_uris=tuple(str(item) for item in redirect_uris),
            token_endpoint_auth_method=method,
            client_secret=client_secret,
        )
        document: dict[str, Any] = {
            "client_id": client_id,
            "redirect_uris": list(redirect_uris),
            "token_endpoint_auth_method": method,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        }
        if client_secret is not None:
            document["client_secret"] = client_secret
        return JSONResponse(document, status_code=201)

    async def authorize(request: Request) -> Response:
        state.counters["authorize_requests"] += 1
        params = {key: str(value) for key, value in request.query_params.items()}
        redirect_uri = params.get("redirect_uri", "")
        state_value = params.get("state", "")
        client = state.clients.get(params.get("client_id", ""))
        if client is None or redirect_uri not in client.redirect_uris:
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        if len(state_value) < 16 or len(state_value) > 128:
            return _error_redirect(redirect_uri, state_value, "invalid_state")
        if params.get("response_type") != "code":
            return _error_redirect(redirect_uri, state_value, "unsupported_response_type")
        challenge = params.get("code_challenge", "")
        if not challenge or params.get("code_challenge_method") != "S256":
            return _error_redirect(redirect_uri, state_value, "invalid_request")
        scope = params.get("scope", "")
        requested_scopes = [item for item in scope.split(" ") if item]
        if not set(requested_scopes).issubset(set(state.scopes_supported)):
            return _error_redirect(redirect_uri, state_value, "invalid_scope")
        resource = params.get("resource") or None
        if resource is not None and resource != state.resource_url:
            return _error_redirect(redirect_uri, state_value, "invalid_target")
        if state.authorize_error is not None:
            state.counters["authorize_errors"] += 1
            return _error_redirect(redirect_uri, state_value, state.authorize_error)
        code = secrets.token_urlsafe(32)
        state.codes[code] = FixtureCode(
            client_id=client.client_id,
            redirect_uri=redirect_uri,
            code_challenge=challenge,
            scope=" ".join(requested_scopes) or DEFAULT_SCOPE,
            resource=resource,
        )
        state.counters["authorize_grants"] += 1
        query = urlencode({"code": code, "state": state_value})
        return RedirectResponse(f"{redirect_uri}?{query}", status_code=302)

    def resolve_client(form: Mapping[str, Any]) -> FixtureClient | None:
        client = state.clients.get(_string(form.get("client_id")))
        if client is None:
            return None
        if client.token_endpoint_auth_method == "client_secret_post" and _string(
            form.get("client_secret")
        ) != (client.client_secret or ""):
            return None
        return client

    def token_document(client: FixtureClient, scope: str, resource: str | None) -> dict[str, Any]:
        access_token = state.issue_access_token()
        refresh_token = state.issue_refresh_token(client.client_id, scope, resource)
        return {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": int(state.access_token_ttl),
            "refresh_token": refresh_token,
            "scope": scope,
        }

    async def token(request: Request) -> Response:
        state.counters["token_requests"] += 1
        form = await request.form()
        grant_type = _string(form.get("grant_type"))
        state.token_requests.append(
            {
                "grant_type": grant_type,
                "client_id": _string(form.get("client_id")),
                "redirect_uri": _string(form.get("redirect_uri")),
                "has_client_secret": bool(form.get("client_secret")),
                "has_code_verifier": bool(form.get("code_verifier")),
                "has_refresh_token": bool(form.get("refresh_token")),
                "has_resource": bool(form.get("resource")),
            }
        )
        if grant_type == "authorization_code":
            state.counters["authorization_code_requests"] += 1
            if state.token_error_status is not None:
                return JSONResponse({"error": "server_error"}, status_code=state.token_error_status)
            client = resolve_client(form)
            if client is None:
                return JSONResponse({"error": "invalid_client"}, status_code=401)
            entry = state.codes.pop(_string(form.get("code")), None)
            if entry is None or entry.client_id != client.client_id:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            if entry.redirect_uri != _string(form.get("redirect_uri")):
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            verifier = _string(form.get("code_verifier"))
            if not verifier or _s256_challenge(verifier) != entry.code_challenge:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            return JSONResponse(token_document(client, entry.scope, entry.resource))
        if grant_type == "refresh_token":
            state.counters["refresh_requests"] += 1
            if state.refresh_invalid_grant:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            if state.refresh_error_status is not None:
                return JSONResponse(
                    {"error": "server_error"}, status_code=state.refresh_error_status
                )
            client = resolve_client(form)
            if client is None:
                return JSONResponse({"error": "invalid_client"}, status_code=401)
            entry_refresh = state.refresh_tokens.pop(_string(form.get("refresh_token")), None)
            if entry_refresh is None or entry_refresh.client_id != client.client_id:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
            return JSONResponse(token_document(client, entry_refresh.scope, entry_refresh.resource))
        return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)

    routes = [
        Route(
            "/.well-known/oauth-protected-resource",
            protected_resource_metadata,
            methods=["GET"],
        ),
        Route(
            "/.well-known/oauth-protected-resource/{resource_path:path}",
            protected_resource_metadata,
            methods=["GET"],
        ),
        Route(
            "/.well-known/oauth-authorization-server",
            authorization_server_metadata,
            methods=["GET"],
        ),
        Route("/.well-known/openid-configuration", openid_configuration, methods=["GET"]),
        Route("/register", register, methods=["POST"]),
        Route("/authorize", authorize, methods=["GET"]),
        Route("/token", token, methods=["POST"]),
    ]
    app.router.routes.extend(routes)  # type: ignore[attr-defined]
    return McpOAuthFixture(app=app, resource_url=resource_url, issuer=issuer, state=state)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextlib.asynccontextmanager
async def run_fixture(port: int = 0, **kwargs: Any) -> AsyncIterator[McpOAuthFixture]:
    """Serve the fixture on loopback until the context exits."""
    if port == 0:
        port = _free_port()
    fixture = build_fixture(port, **kwargs)
    config = UvicornConfig(
        fixture.app, host="127.0.0.1", port=port, log_config=None, access_log=False
    )
    server = UvicornServer(config)
    task = asyncio.create_task(server.serve())
    deadline = time.monotonic() + 10.0
    try:
        while not server.started:
            if task.done():
                await task
            if time.monotonic() > deadline:
                raise RuntimeError("MCP OAuth fixture failed to start")
            await asyncio.sleep(0.02)
        yield fixture
    finally:
        server.should_exit = True
        with contextlib.suppress(Exception):
            await asyncio.wait_for(task, timeout=10.0)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a loopback MCP OAuth fixture")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)
    port = args.port or _free_port()
    fixture = build_fixture(port)
    print(
        json.dumps(
            {
                "resource_url": fixture.resource_url,
                "issuer": fixture.issuer,
                "redirect_uri": "http://127.0.0.1/api/v2/mcp/oauth/callback",
            }
        ),
        flush=True,
    )
    server = UvicornServer(
        UvicornConfig(fixture.app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    )
    with contextlib.suppress(KeyboardInterrupt):
        server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
