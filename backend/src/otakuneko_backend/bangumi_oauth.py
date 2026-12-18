from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit

import httpx

from otakuneko_infrastructure.providers.http import BangumiReadonlyHttpClient
from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.provider_contracts import ProviderError

_AUTHORIZE_URL = "https://bgm.tv/oauth/authorize"
_TOKEN_URL = "https://bgm.tv/oauth/access_token"
_STATE_TTL = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class BangumiOAuthStart:
    authorization_url: str


@dataclass(frozen=True, slots=True)
class BangumiAccessTokenGrant:
    access_token: str = field(repr=False)
    expires_in: int
    refresh_token: str | None = field(default=None, repr=False)
    scopes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _BoundState:
    principal_id: str
    tenant_id: str
    session_ref: str
    expires_at: datetime


class BangumiOAuthFlow:
    """Session-bound one-use OAuth authorization-code exchange.

    State is process-local and short lived. If it is lost at restart, the user
    starts a new authorization flow; user tokens are never cached here.
    """

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        http_client: httpx.AsyncClient | BangumiReadonlyHttpClient | None = None,
    ) -> None:
        if not client_id or not client_secret:
            raise ValueError("Bangumi OAuth application credentials are required")
        self._validate_redirect_uri(redirect_uri)
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri
        if isinstance(http_client, BangumiReadonlyHttpClient):
            self._http = http_client
        else:
            self._http = BangumiReadonlyHttpClient(http_client)
        self._states: dict[str, _BoundState] = {}
        self._used_codes: dict[str, datetime] = {}

    @staticmethod
    def _validate_redirect_uri(redirect_uri: str) -> None:
        parsed = urlsplit(redirect_uri)
        loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        if (
            not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.fragment
            or (parsed.scheme != "https" and not (parsed.scheme == "http" and loopback))
        ):
            raise ValueError("OAuth redirect URI must use HTTPS or loopback HTTP")

    def start(self, context: ServiceRequestContext) -> BangumiOAuthStart:
        if (
            context.principal_kind != "user"
            or not context.principal_id
            or not context.tenant_id
            or not context.session_ref
            or "sync.authorize" not in context.scopes
        ):
            raise ServiceError("permission_denied")
        now = datetime.now(UTC)
        self._expire(now)
        state = secrets.token_urlsafe(32)
        self._states[state] = _BoundState(
            context.principal_id,
            context.tenant_id,
            context.session_ref,
            now + _STATE_TTL,
        )
        query = urlencode(
            {
                "client_id": self._client_id,
                "response_type": "code",
                "redirect_uri": self._redirect_uri,
                "state": state,
            }
        )
        return BangumiOAuthStart(f"{_AUTHORIZE_URL}?{query}")

    async def complete(
        self,
        context: ServiceRequestContext,
        *,
        state: str,
        code: str,
    ) -> BangumiAccessTokenGrant:
        now = datetime.now(UTC)
        self._expire(now)
        bound = self._states.get(state)
        if bound is None or (
            bound.principal_id != context.principal_id
            or bound.tenant_id != context.tenant_id
            or bound.session_ref != context.session_ref
            or context.principal_kind != "user"
            or "sync.authorize" not in context.scopes
        ):
            raise ServiceError("invalid_oauth_state")
        if not code or len(code) > 1024:
            self._states.pop(state, None)
            raise ServiceError("invalid_oauth_code")
        code_digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
        if code_digest in self._used_codes:
            self._states.pop(state, None)
            raise ServiceError("oauth_code_reused")

        # Consume state and code before the single exchange attempt. An unknown
        # network outcome requires a fresh authorization; this method never retries.
        self._states.pop(state, None)
        self._used_codes[code_digest] = now + _STATE_TTL
        try:
            payload = await self._http.request_json(
                "POST",
                _TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "code": code,
                    "redirect_uri": self._redirect_uri,
                    "state": state,
                },
                headers={"Accept": "application/json"},
                source_id="bangumi.account",
                operation="oauth_exchange",
            )
        except ProviderError:
            raise ServiceError("oauth_exchange_failed") from None
        if not isinstance(payload, dict):
            raise ServiceError("oauth_exchange_failed")
        grant = _token_grant(payload)
        if grant is None:
            raise ServiceError("oauth_exchange_failed")
        return grant

    async def refresh(self, refresh_token: str) -> BangumiAccessTokenGrant:
        """Exchange a stored refresh token for a new access token.

        Refresh is a single attempt: an unknown network outcome leaves the
        previous credential untouched and the caller decides to reauthorize.
        """

        if not refresh_token or len(refresh_token) > 8192:
            raise ServiceError("reauth_required")
        try:
            payload = await self._http.request_json(
                "POST",
                _TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "refresh_token": refresh_token,
                    "redirect_uri": self._redirect_uri,
                },
                headers={"Accept": "application/json"},
                source_id="bangumi.account",
                operation="oauth_refresh",
            )
        except ProviderError:
            raise ServiceError("oauth_refresh_failed") from None
        if not isinstance(payload, dict):
            raise ServiceError("oauth_refresh_failed")
        grant = _token_grant(payload, refresh_token=refresh_token)
        if grant is None:
            raise ServiceError("oauth_refresh_failed")
        return grant

    def _expire(self, now: datetime) -> None:
        self._states = {key: value for key, value in self._states.items() if value.expires_at > now}
        self._used_codes = {
            key: expires_at for key, expires_at in self._used_codes.items() if expires_at > now
        }


def _token_grant(
    payload: dict[str, object], *, refresh_token: str | None = None
) -> BangumiAccessTokenGrant | None:
    """Validate the provider token response and keep only recognized fields."""

    access_token = payload.get("access_token")
    expires_in = payload.get("expires_in")
    if (
        not isinstance(access_token, str)
        or not access_token
        or isinstance(expires_in, bool)
        or not isinstance(expires_in, int)
        or expires_in <= 0
    ):
        return None
    raw_refresh = payload.get("refresh_token")
    if isinstance(raw_refresh, str) and raw_refresh:
        refresh_token = raw_refresh
    raw_scope = payload.get("scope")
    scopes: tuple[str, ...] = ()
    if isinstance(raw_scope, str):
        scopes = tuple(part for part in raw_scope.split() if part)
    elif isinstance(raw_scope, (list, tuple)):
        scopes = tuple(str(part) for part in raw_scope if isinstance(part, str))
    return BangumiAccessTokenGrant(
        access_token=access_token,
        expires_in=expires_in,
        refresh_token=refresh_token,
        scopes=scopes,
    )
