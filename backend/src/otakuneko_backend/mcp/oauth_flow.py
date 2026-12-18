"""Strict MCP Client OAuth flow (contract §13).

Discovery follows RFC 9728 / RFC 8414 discovery with SSRF validation on every
URL before any HTTP request; dynamic client registration (RFC 7591) is used when
the authorization server advertises a registration endpoint; authorization uses
PKCE S256 with a single-use, expiring state; tokens are stored encrypted through
:class:`~otakuneko_backend.mcp.credentials.CredentialStore`.

The module deliberately has no dependency on the HTTP API package: callers own
the routes and only call the async methods of :class:`McpOAuthService`.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlencode, urljoin, urlsplit

import httpx2

from harness_adapters.business.transport import (
    McpEndpointError,
    resolve_and_validate,
    validate_endpoint_url,
)
from otakuneko_backend.mcp.credentials import CredentialError, CredentialStore
from otakuneko_backend.mcp.oauth_store import (
    OAUTH_REDIRECT_PATH,
    OAUTH_REFRESH_SKEW_SECONDS,
    OAUTH_TRANSACTION_TTL_SECONDS,
    OAuthAuthorizationServer,
    OAuthAuthorizationStart,
    OAuthCallbackResult,
    OAuthError,
    OAuthErrorCode,
    OAuthStore,
    OAuthTokenEndpointAuthMethod,
    oauth_credential_id,
)

DEFAULT_OAUTH_TIMEOUT_SECONDS = 10.0
DEFAULT_TOKEN_TTL_SECONDS = 3600.0
OAUTH_CLIENT_NAME = "OtakuNeko"
_METADATA_ACCEPT = "application/json"

_HttpMethod = Literal["GET", "POST"]


@dataclass(frozen=True, slots=True)
class _AuthorizationServerMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None
    scopes_supported: tuple[str, ...]
    resource: str
    auth_methods_supported: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _TokenState:
    access_token: str
    refresh_token: str | None
    token_type: str
    scope: str
    expires_at: str


def utcnow() -> datetime:
    """Default clock for :class:`McpOAuthService`."""
    return datetime.now(UTC)


def _format_instant(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _parse_instant(value: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _normalize_url(value: str) -> str:
    parts = urlsplit(value)
    path = parts.path.rstrip("/")
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}"


def _string_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(str(item) for item in value if isinstance(item, str) and item)


def _code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _resource_metadata_url(www_authenticate: str | None, endpoint: str) -> str:
    """Find the resource metadata URL advertised on the MCP endpoint."""
    if www_authenticate:
        marker = "resource_metadata="
        lowered = www_authenticate.lower()
        index = lowered.find(marker)
        if index >= 0:
            remainder = www_authenticate[index + len(marker) :].lstrip()
            if remainder.startswith('"'):
                end = remainder.find('"', 1)
                if end > 1:
                    value = remainder[1:end]
                    if value:
                        return urljoin(endpoint, value)
            else:
                end = len(remainder)
                for separator in (",", " "):
                    position = remainder.find(separator)
                    if position >= 0:
                        end = min(end, position)
                value = remainder[:end].strip()
                if value:
                    return urljoin(endpoint, value)
    parts = urlsplit(endpoint)
    suffix = "" if parts.path in ("", "/") else parts.path
    return f"{parts.scheme}://{parts.netloc}/.well-known/oauth-protected-resource{suffix}"


def _preferred_auth_method(methods: tuple[str, ...]) -> OAuthTokenEndpointAuthMethod:
    if "none" in methods:
        return "none"
    return "client_secret_post"


def _client_compatible(
    client: OAuthAuthorizationServer,
    metadata: _AuthorizationServerMetadata,
    method: OAuthTokenEndpointAuthMethod,
) -> bool:
    return (
        _normalize_url(client.issuer) == _normalize_url(metadata.issuer)
        and client.authorization_endpoint == metadata.authorization_endpoint
        and client.token_endpoint == metadata.token_endpoint
        and client.registration_endpoint == metadata.registration_endpoint
        and client.resource == metadata.resource
        and client.token_endpoint_auth_method == method
    )


class McpOAuthService:
    """Runs MCP Client OAuth flows and owns encrypted token material."""

    def __init__(
        self,
        *,
        store: OAuthStore,
        credentials: CredentialStore,
        redirect_uri: str,
        clock: Callable[[], datetime] = utcnow,
        allow_private_network: bool = False,
        timeout_seconds: float = DEFAULT_OAUTH_TIMEOUT_SECONDS,
    ) -> None:
        self.store = store
        self.credentials = credentials
        self.redirect_uri = _validate_redirect_uri(redirect_uri)
        self.allow_private_network = allow_private_network
        self.timeout_seconds = float(timeout_seconds)
        self._clock = clock
        self._locks: dict[str, asyncio.Lock] = {}

    # -- Discovery ---------------------------------------------------------

    async def discover_authorization_server(
        self, *, server_id: str, endpoint: str
    ) -> OAuthAuthorizationServer:
        """Discover (and if necessary register) the OAuth client for a server."""
        metadata = await self._discover(server_id=server_id, endpoint=endpoint)
        return await self._resolve_client(server_id=server_id, metadata=metadata)

    async def _discover(self, *, server_id: str, endpoint: str) -> _AuthorizationServerMetadata:
        del server_id  # metadata is server independent; kept for a stable call shape
        mcp_url = await self._checked_url(
            endpoint, error_code="oauth_configuration_invalid", purpose="MCP endpoint"
        )
        response = await self._send(
            "GET",
            mcp_url,
            purpose="MCP endpoint",
            error_code="oauth_not_supported",
            headers={"Accept": "application/json, text/event-stream"},
        )
        if response.status_code != 401:
            raise OAuthError(
                "oauth_not_supported",
                "MCP endpoint does not require OAuth authentication "
                f"(status {response.status_code})",
            )
        metadata_url = _resource_metadata_url(response.headers.get("www-authenticate"), mcp_url)
        protected_resource = await self._get_json(
            metadata_url,
            error_code="oauth_metadata_unavailable",
            purpose="OAuth protected resource metadata",
        )
        authorization_servers = protected_resource.get("authorization_servers")
        if (
            not isinstance(authorization_servers, list)
            or not authorization_servers
            or not all(isinstance(item, str) and item for item in authorization_servers)
        ):
            raise OAuthError(
                "oauth_metadata_unavailable",
                "OAuth protected resource metadata does not name an authorization server",
            )
        issuer = str(authorization_servers[0])
        resource = protected_resource.get("resource")
        if not isinstance(resource, str) or not resource:
            raise OAuthError(
                "oauth_metadata_unavailable",
                "OAuth protected resource metadata does not name a resource",
            )
        resource_scopes = _string_tuple(protected_resource.get("scopes_supported"))
        await self._checked_url(
            issuer, error_code="oauth_metadata_unavailable", purpose="OAuth authorization server"
        )
        metadata = await self._authorization_server_metadata(issuer, resource, resource_scopes)
        return metadata

    async def _authorization_server_metadata(
        self, issuer: str, resource: str, resource_scopes: tuple[str, ...]
    ) -> _AuthorizationServerMetadata:
        base = issuer.rstrip("/")
        candidates = (
            f"{base}/.well-known/oauth-authorization-server",
            f"{base}/.well-known/openid-configuration",
        )
        document: Mapping[str, Any] | None = None
        for candidate in candidates:
            try:
                document = await self._get_json(
                    candidate,
                    error_code="oauth_metadata_unavailable",
                    purpose="OAuth authorization server metadata",
                )
            except OAuthError:
                continue
            break
        if document is None:
            raise OAuthError(
                "oauth_metadata_unavailable", "OAuth authorization server metadata is unavailable"
            )
        metadata_issuer = document.get("issuer")
        if not isinstance(metadata_issuer, str) or not metadata_issuer:
            raise OAuthError(
                "oauth_metadata_unavailable", "OAuth authorization server metadata is incomplete"
            )
        if _normalize_url(metadata_issuer) != _normalize_url(issuer):
            raise OAuthError(
                "oauth_metadata_unavailable", "OAuth authorization server issuer does not match"
            )
        authorization_endpoint = document.get("authorization_endpoint")
        token_endpoint = document.get("token_endpoint")
        if not isinstance(authorization_endpoint, str) or not authorization_endpoint:
            raise OAuthError(
                "oauth_metadata_unavailable", "OAuth authorization endpoint is missing"
            )
        if not isinstance(token_endpoint, str) or not token_endpoint:
            raise OAuthError("oauth_metadata_unavailable", "OAuth token endpoint is missing")
        registration_value = document.get("registration_endpoint")
        registration_endpoint: str | None = None
        if isinstance(registration_value, str) and registration_value:
            registration_endpoint = registration_value
        elif registration_value is not None:
            raise OAuthError(
                "oauth_metadata_unavailable", "OAuth registration endpoint is malformed"
            )
        for value, purpose in (
            (authorization_endpoint, "OAuth authorization endpoint"),
            (token_endpoint, "OAuth token endpoint"),
            (registration_endpoint, "OAuth registration endpoint"),
        ):
            if value is not None:
                await self._checked_url(
                    value, error_code="oauth_configuration_invalid", purpose=purpose
                )
        scopes = _string_tuple(document.get("scopes_supported")) or resource_scopes
        auth_methods = _string_tuple(document.get("token_endpoint_auth_methods_supported"))
        return _AuthorizationServerMetadata(
            issuer=issuer,
            authorization_endpoint=authorization_endpoint,
            token_endpoint=token_endpoint,
            registration_endpoint=registration_endpoint,
            scopes_supported=scopes,
            resource=resource,
            auth_methods_supported=auth_methods,
        )

    async def _resolve_client(
        self, *, server_id: str, metadata: _AuthorizationServerMetadata
    ) -> OAuthAuthorizationServer:
        method = _preferred_auth_method(metadata.auth_methods_supported)
        cached = self.store.get_client(server_id)
        if cached is not None and _client_compatible(cached, metadata, method):
            return cached
        return await self._register_client(server_id=server_id, metadata=metadata, method=method)

    async def _register_client(
        self,
        *,
        server_id: str,
        metadata: _AuthorizationServerMetadata,
        method: OAuthTokenEndpointAuthMethod,
    ) -> OAuthAuthorizationServer:
        if metadata.registration_endpoint is None:
            raise OAuthError(
                "oauth_registration_failed",
                "OAuth authorization server does not support dynamic client registration",
            )
        payload: dict[str, Any] = {
            "client_name": OAUTH_CLIENT_NAME,
            "redirect_uris": [self.redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": method,
        }
        if metadata.scopes_supported:
            payload["scope"] = " ".join(metadata.scopes_supported)
        document = await self._post_json(
            metadata.registration_endpoint,
            payload,
            error_code="oauth_registration_failed",
            purpose="OAuth dynamic client registration",
        )
        client_id = document.get("client_id")
        if not isinstance(client_id, str) or not client_id:
            raise OAuthError(
                "oauth_registration_failed", "OAuth dynamic client registration did not succeed"
            )
        client_secret: str | None = None
        if method == "client_secret_post":
            secret_value = document.get("client_secret")
            if not isinstance(secret_value, str) or not secret_value:
                raise OAuthError(
                    "oauth_registration_failed",
                    "OAuth dynamic client registration did not return a client secret",
                )
            client_secret = secret_value
        client = OAuthAuthorizationServer(
            issuer=metadata.issuer,
            authorization_endpoint=metadata.authorization_endpoint,
            token_endpoint=metadata.token_endpoint,
            registration_endpoint=metadata.registration_endpoint,
            scopes_supported=metadata.scopes_supported,
            resource=metadata.resource,
            client_id=client_id,
            client_secret=client_secret,
            token_endpoint_auth_method=method,
        )
        self.store.save_client(server_id=server_id, record=client)
        return client

    # -- Authorization -----------------------------------------------------

    async def begin_authorization(
        self, *, server_id: str, owner_id: str, endpoint: str
    ) -> OAuthAuthorizationStart:
        """Create a single-use PKCE authorization transaction."""
        metadata = await self._discover(server_id=server_id, endpoint=endpoint)
        client = await self._resolve_client(server_id=server_id, metadata=metadata)
        verifier = secrets.token_urlsafe(64)
        challenge = _code_challenge(verifier)
        state = secrets.token_urlsafe(32)
        now = self._now()
        expires_at = _format_instant(now + timedelta(seconds=OAUTH_TRANSACTION_TTL_SECONDS))
        self.store.create_transaction(
            state=state,
            server_id=server_id,
            owner_id=owner_id,
            code_verifier=verifier,
            redirect_uri=self.redirect_uri,
            client=client,
            expires_at=expires_at,
        )
        parameters: list[tuple[str, str]] = [
            ("response_type", "code"),
            ("client_id", client.client_id),
            ("redirect_uri", self.redirect_uri),
        ]
        if client.scopes_supported:
            parameters.append(("scope", " ".join(client.scopes_supported)))
        parameters.extend(
            [
                ("state", state),
                ("code_challenge", challenge),
                ("code_challenge_method", "S256"),
            ]
        )
        if client.resource:
            parameters.append(("resource", client.resource))
        separator = "&" if "?" in client.authorization_endpoint else "?"
        authorization_url = f"{client.authorization_endpoint}{separator}{urlencode(parameters)}"
        return OAuthAuthorizationStart(
            server_id=server_id,
            authorization_url=authorization_url,
            state=state,
            expires_at=expires_at,
        )

    async def complete_authorization(
        self, *, state: str, code: str, error: str | None = None
    ) -> OAuthCallbackResult:
        """Consume the callback transaction and store the encrypted token payload."""
        now = self._now()
        now_text = _format_instant(now)
        transaction = self.store.get_transaction(state)
        if transaction is None:
            raise OAuthError("oauth_state_invalid", "OAuth state is unknown")
        expires_at = _parse_instant(str(transaction["expires_at"]))
        if expires_at is None or expires_at <= now:
            raise OAuthError("oauth_transaction_expired", "OAuth authorization transaction expired")
        if error:
            self._consume_or_raise(state, now_text=now_text)
            raise OAuthError("oauth_authorization_denied", "OAuth authorization was denied")
        if not isinstance(code, str) or not code:
            raise OAuthError(
                "oauth_authorization_denied", "OAuth callback did not include an authorization code"
            )
        self._consume_or_raise(state, now_text=now_text)
        token_endpoint = str(transaction["token_endpoint"])
        server_id = str(transaction["server_id"])
        client_secret = self._transaction_client_secret(transaction)
        form: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": str(transaction["redirect_uri"]),
            "client_id": str(transaction["client_id"]),
        }
        if client_secret is not None:
            form["client_secret"] = client_secret
        form["code_verifier"] = str(transaction["code_verifier"])
        resource = transaction.get("resource")
        if isinstance(resource, str) and resource:
            form["resource"] = resource
        token = await self._authorization_code_request(
            token_endpoint,
            form,
            now=now,
            fallback_scope=" ".join(str(item) for item in transaction["scopes"]),
        )
        credential_ref = oauth_credential_id(server_id)
        cached_client = self.store.get_client(server_id)
        registration_endpoint = (
            cached_client.registration_endpoint if cached_client is not None else None
        )
        payload: dict[str, Any] = {
            "kind": "oauth",
            "server_id": server_id,
            "access_token": token.access_token,
            "refresh_token": token.refresh_token,
            "expires_at": token.expires_at,
            "scope": token.scope,
            "token_type": token.token_type,
            "issuer": str(transaction["issuer"] or ""),
            "client_id": str(transaction["client_id"]),
            "client_secret": client_secret,
            "authorization_endpoint": str(transaction["authorization_endpoint"]),
            "token_endpoint": token_endpoint,
            "resource": resource if isinstance(resource, str) else "",
            "registration_endpoint": registration_endpoint,
            "token_endpoint_auth_method": str(transaction["token_endpoint_auth_method"]),
        }
        saved_ref = self.credentials.save(credential_ref, payload)
        return OAuthCallbackResult(
            server_id=server_id,
            owner_id=str(transaction["owner_id"]),
            credential_ref=saved_ref,
        )

    def _consume_or_raise(self, state: str, *, now_text: str) -> None:
        if not self.store.consume_transaction(state, now=now_text):
            raise OAuthError("oauth_state_invalid", "OAuth state is no longer valid")

    def _transaction_client_secret(self, transaction: Mapping[str, Any]) -> str | None:
        secret_ref = transaction.get("client_secret_ref")
        if not isinstance(secret_ref, str) or not secret_ref:
            return None
        try:
            stored = self.credentials.load(secret_ref)
        except CredentialError:
            raise OAuthError(
                "oauth_token_exchange_failed", "OAuth client secret is unavailable"
            ) from None
        secret = stored.get("client_secret")
        if not isinstance(secret, str) or not secret:
            raise OAuthError("oauth_token_exchange_failed", "OAuth client secret is unavailable")
        return secret

    # -- Token access ------------------------------------------------------

    async def credential_payload(self, server_id: str) -> Mapping[str, Any]:
        """Return the usable OAuth token payload, refreshing it when needed."""
        payload = self._load_payload(server_id)
        if not self._needs_refresh(payload, self._now()):
            return payload
        async with self._lock(server_id):
            payload = self._load_payload(server_id)
            if not self._needs_refresh(payload, self._now()):
                return payload
            try:
                return await self._refresh_locked(server_id=server_id, payload=payload)
            except OAuthError as error:
                if error.code == "oauth_reauth_required":
                    raise
                raise OAuthError(
                    "oauth_reauth_required",
                    "OAuth token refresh failed; the MCP server must be reauthorized",
                ) from None

    async def refresh(self, server_id: str) -> Mapping[str, Any]:
        """Force a refresh token exchange for ``server_id``."""
        async with self._lock(server_id):
            payload = self._load_payload(server_id)
            return await self._refresh_locked(server_id=server_id, payload=payload)

    async def revoke(self, server_id: str) -> None:
        """Delete local OAuth token material (remote revocation is not performed)."""
        self.credentials.delete(oauth_credential_id(server_id))

    def _lock(self, server_id: str) -> asyncio.Lock:
        lock = self._locks.get(server_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[server_id] = lock
        return lock

    def _load_payload(self, server_id: str) -> dict[str, Any]:
        try:
            payload = self.credentials.load(oauth_credential_id(server_id))
        except CredentialError:
            raise OAuthError(
                "oauth_reauth_required", "MCP OAuth credential is unavailable"
            ) from None
        if not isinstance(payload, dict):
            raise OAuthError("oauth_reauth_required", "MCP OAuth credential is invalid")
        access_token = payload.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise OAuthError("oauth_reauth_required", "MCP OAuth credential is invalid")
        return payload

    def _needs_refresh(self, payload: Mapping[str, Any], now: datetime) -> bool:
        expires_value = payload.get("expires_at")
        if not isinstance(expires_value, str) or not expires_value:
            return False
        expires_at = _parse_instant(expires_value)
        if expires_at is None:
            return True
        return (expires_at - now).total_seconds() <= OAUTH_REFRESH_SKEW_SECONDS

    async def _refresh_locked(
        self, *, server_id: str, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        refresh_token = payload.get("refresh_token")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise OAuthError("oauth_reauth_required", "No OAuth refresh token is stored")
        token_endpoint = payload.get("token_endpoint")
        client_id = payload.get("client_id")
        if not isinstance(token_endpoint, str) or not token_endpoint:
            raise OAuthError("oauth_reauth_required", "MCP OAuth credential is incomplete")
        if not isinstance(client_id, str) or not client_id:
            raise OAuthError("oauth_reauth_required", "MCP OAuth credential is incomplete")
        method = payload.get("token_endpoint_auth_method")
        if method not in ("none", "client_secret_post"):
            raise OAuthError("oauth_reauth_required", "MCP OAuth credential is incomplete")
        client_secret = payload.get("client_secret")
        form: dict[str, str] = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
        }
        if method == "client_secret_post":
            if not isinstance(client_secret, str) or not client_secret:
                raise OAuthError("oauth_reauth_required", "MCP OAuth credential is incomplete")
            form["client_secret"] = client_secret
        resource = payload.get("resource")
        if isinstance(resource, str) and resource:
            form["resource"] = resource
        now = self._now()
        scope_value = payload.get("scope")
        fallback_scope = scope_value if isinstance(scope_value, str) else ""
        token = await self._refresh_token_request(
            token_endpoint,
            form,
            now=now,
            fallback_scope=fallback_scope,
            fallback_refresh=refresh_token,
        )
        refreshed: dict[str, Any] = dict(payload)
        refreshed.update(
            {
                "access_token": token.access_token,
                "refresh_token": token.refresh_token,
                "expires_at": token.expires_at,
                "scope": token.scope,
                "token_type": token.token_type,
            }
        )
        self.credentials.save(oauth_credential_id(server_id), refreshed)
        return refreshed

    # -- HTTP helpers ------------------------------------------------------

    def _now(self) -> datetime:
        moment = self._clock()
        if not isinstance(moment, datetime):
            raise TypeError("OAuth clock must return a datetime")
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.astimezone(UTC)

    async def _checked_url(self, url: str, *, error_code: OAuthErrorCode, purpose: str) -> str:
        try:
            endpoint = validate_endpoint_url(url, allow_private_network=self.allow_private_network)
            await resolve_and_validate(
                endpoint.host,
                endpoint.port,
                allow_private_network=self.allow_private_network,
            )
        except (McpEndpointError, ValueError):
            raise OAuthError(error_code, f"{purpose} URL is not allowed") from None
        return endpoint.url

    async def _send(
        self,
        method: _HttpMethod,
        url: str,
        *,
        purpose: str,
        error_code: OAuthErrorCode,
        headers: Mapping[str, str] | None = None,
        content: bytes | None = None,
    ) -> httpx2.Response:
        try:
            request_endpoint = validate_endpoint_url(
                url, allow_private_network=self.allow_private_network
            )
            await resolve_and_validate(
                request_endpoint.host,
                request_endpoint.port,
                allow_private_network=self.allow_private_network,
            )
        except (McpEndpointError, ValueError):
            raise OAuthError(error_code, f"{purpose} URL is not allowed") from None
        request_headers = {"Accept": _METADATA_ACCEPT}
        if headers is not None:
            request_headers.update(headers)
        try:
            async with httpx2.AsyncClient(
                timeout=self.timeout_seconds, follow_redirects=False
            ) as client:
                return await client.request(
                    method, request_endpoint.url, headers=request_headers, content=content
                )
        except httpx2.TimeoutException:
            raise OAuthError(error_code, f"{purpose} request timed out") from None
        except httpx2.HTTPError:
            raise OAuthError(error_code, f"{purpose} request failed") from None

    async def _get_json(
        self,
        url: str,
        *,
        error_code: OAuthErrorCode,
        purpose: str,
        accept: str = "application/json",
    ) -> Mapping[str, Any]:
        checked_url = await self._checked_url(url, error_code=error_code, purpose=purpose)
        response = await self._send(
            "GET", checked_url, purpose=purpose, error_code=error_code, headers={"Accept": accept}
        )
        return _decode_json_object(response, error_code=error_code, purpose=purpose)

    async def _post_json(
        self,
        url: str,
        payload: Mapping[str, Any],
        *,
        error_code: OAuthErrorCode,
        purpose: str,
    ) -> Mapping[str, Any]:
        checked_url = await self._checked_url(url, error_code=error_code, purpose=purpose)
        content = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        response = await self._send(
            "POST",
            checked_url,
            purpose=purpose,
            error_code=error_code,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            content=content,
        )
        return _decode_json_object(response, error_code=error_code, purpose=purpose)

    async def _post_form(
        self,
        url: str,
        form: Mapping[str, str],
        *,
        error_code: OAuthErrorCode,
        purpose: str,
    ) -> httpx2.Response:
        checked_url = await self._checked_url(url, error_code=error_code, purpose=purpose)
        content = urlencode(list(form.items())).encode("utf-8")
        return await self._send(
            "POST",
            checked_url,
            purpose=purpose,
            error_code=error_code,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            content=content,
        )

    async def _authorization_code_request(
        self, token_endpoint: str, form: Mapping[str, str], *, now: datetime, fallback_scope: str
    ) -> _TokenState:
        response = await self._post_form(
            token_endpoint,
            form,
            error_code="oauth_token_exchange_failed",
            purpose="OAuth token exchange",
        )
        document = _decode_json_object(
            response, error_code="oauth_token_exchange_failed", purpose="OAuth token exchange"
        )
        return _token_state(
            document,
            now=now,
            error_code="oauth_token_exchange_failed",
            purpose="OAuth token exchange",
            fallback_refresh=None,
            fallback_scope=fallback_scope,
        )

    async def _refresh_token_request(
        self,
        token_endpoint: str,
        form: Mapping[str, str],
        *,
        now: datetime,
        fallback_scope: str,
        fallback_refresh: str,
    ) -> _TokenState:
        response = await self._post_form(
            token_endpoint,
            form,
            error_code="oauth_refresh_failed",
            purpose="OAuth token refresh",
        )
        document: Mapping[str, Any] | None = None
        try:
            decoded = response.json()
        except ValueError:
            decoded = None
        if isinstance(decoded, dict):
            document = decoded
        if (
            response.status_code == 400
            and document is not None
            and document.get("error") == "invalid_grant"
        ):
            raise OAuthError("oauth_reauth_required", "OAuth refresh token is no longer valid")
        if document is None or not 200 <= response.status_code < 300:
            raise OAuthError(
                "oauth_refresh_failed",
                f"OAuth token refresh failed (status {response.status_code})",
            )
        return _token_state(
            document,
            now=now,
            error_code="oauth_refresh_failed",
            purpose="OAuth token refresh",
            fallback_refresh=fallback_refresh,
            fallback_scope=fallback_scope,
        )


def _validate_redirect_uri(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise OAuthError("oauth_configuration_invalid", "OAuth redirect URI is not configured")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https"):
        raise OAuthError("oauth_configuration_invalid", "OAuth redirect URI must use HTTP")
    if not parts.netloc or parts.username or parts.password:
        raise OAuthError("oauth_configuration_invalid", "OAuth redirect URI is invalid")
    if parts.query or parts.fragment:
        raise OAuthError(
            "oauth_configuration_invalid", "OAuth redirect URI must not have a query or fragment"
        )
    if parts.path != OAUTH_REDIRECT_PATH:
        raise OAuthError(
            "oauth_configuration_invalid", "OAuth redirect URI does not use the callback path"
        )
    return value


def _decode_json_object(
    response: httpx2.Response, *, error_code: OAuthErrorCode, purpose: str
) -> Mapping[str, Any]:
    if not 200 <= response.status_code < 300:
        raise OAuthError(error_code, f"{purpose} failed with status {response.status_code}")
    try:
        document = response.json()
    except ValueError:
        raise OAuthError(error_code, f"{purpose} returned an invalid response") from None
    if not isinstance(document, dict):
        raise OAuthError(error_code, f"{purpose} returned an invalid response")
    return document


def _parse_expires_in(value: Any, *, error_code: OAuthErrorCode, purpose: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OAuthError(error_code, f"{purpose} returned an invalid token lifetime")
    seconds = float(value)
    if seconds <= 0:
        raise OAuthError(error_code, f"{purpose} returned an invalid token lifetime")
    return seconds


def _token_state(
    document: Mapping[str, Any],
    *,
    now: datetime,
    error_code: OAuthErrorCode,
    purpose: str,
    fallback_refresh: str | None,
    fallback_scope: str,
) -> _TokenState:
    access_token = document.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise OAuthError(error_code, f"{purpose} did not return an access token")
    token_type_value = document.get("token_type")
    token_type = "Bearer" if token_type_value is None else str(token_type_value)
    if token_type.lower() != "bearer":
        raise OAuthError(error_code, f"{purpose} returned an unsupported token type")
    refresh_token = fallback_refresh
    refresh_value = document.get("refresh_token")
    if isinstance(refresh_value, str):
        if refresh_value:
            refresh_token = refresh_value
    elif refresh_value is not None:
        raise OAuthError(error_code, f"{purpose} returned an invalid refresh token")
    expires_in = _parse_expires_in(
        document.get("expires_in"), error_code=error_code, purpose=purpose
    )
    ttl = DEFAULT_TOKEN_TTL_SECONDS if expires_in is None else expires_in
    scope_value = document.get("scope")
    scope = fallback_scope
    if isinstance(scope_value, str):
        if scope_value.strip():
            scope = scope_value.strip()
    elif scope_value is not None:
        raise OAuthError(error_code, f"{purpose} returned an invalid scope")
    return _TokenState(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type=token_type,
        scope=scope,
        expires_at=_format_instant(now + timedelta(seconds=ttl)),
    )


__all__ = [
    "DEFAULT_OAUTH_TIMEOUT_SECONDS",
    "DEFAULT_TOKEN_TTL_SECONDS",
    "McpOAuthService",
    "OAUTH_CLIENT_NAME",
    "OAUTH_REDIRECT_PATH",
    "OAUTH_REFRESH_SKEW_SECONDS",
    "OAUTH_TRANSACTION_TTL_SECONDS",
    "OAuthAuthorizationServer",
    "OAuthAuthorizationStart",
    "OAuthCallbackResult",
    "OAuthError",
    "OAuthErrorCode",
    "OAuthStore",
    "utcnow",
]
