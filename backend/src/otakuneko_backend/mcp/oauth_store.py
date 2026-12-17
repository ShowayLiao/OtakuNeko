"""Persistent OAuth client and transaction state for MCP servers.

This module implements the storage half of the strict MCP Client OAuth contract
(``docs/plans/2026-11-23-mcp-dynamic-registration-contract.md`` §13.2).  Only
the two tables shipped by migration ``0014_mcp_dynamic_registration`` are used:
``mcp_oauth_clients`` and ``mcp_oauth_transactions``.

Secrets never reach the database in plaintext: the OAuth client secret is stored
through :class:`~otakuneko_backend.mcp.credentials.CredentialStore` and the
client row only keeps a deterministic reference to it.  The credential id of the
authorized token payload is derived from the MCP server id as well, so a fresh
:class:`~otakuneko_backend.mcp.oauth_flow.McpOAuthService` instance (or a new
process) can recover it from the server id alone.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from otakuneko_backend.mcp.credentials import CredentialError, CredentialStore
from otakuneko_infrastructure.database import (
    PostgresDatabase,
    SqlExecutor,
    SqliteDatabase,
)

OAUTH_REDIRECT_PATH = "/api/v2/mcp/oauth/callback"
OAUTH_TRANSACTION_TTL_SECONDS = 600.0
OAUTH_REFRESH_SKEW_SECONDS = 60.0

OAUTH_CLIENT_SECRET_ID_PREFIX = "mcpoauthsec_"
OAUTH_CREDENTIAL_ID_PREFIX = "mcpoauthcred_"
OAUTH_CLIENT_SECRET_KIND = "oauth_client"

OAuthErrorCode = Literal[
    "oauth_not_supported",
    "oauth_metadata_unavailable",
    "oauth_registration_failed",
    "oauth_configuration_invalid",
    "oauth_authorization_denied",
    "oauth_state_invalid",
    "oauth_transaction_expired",
    "oauth_token_exchange_failed",
    "oauth_refresh_failed",
    "oauth_reauth_required",
]

OAuthTokenEndpointAuthMethod = Literal["none", "client_secret_post"]

_OAUTH_TOKEN_ENDPOINT_AUTH_METHODS: frozenset[str] = frozenset({"none", "client_secret_post"})


class OAuthError(Exception):
    """A display-safe OAuth failure.

    ``message`` is safe to show to a user and in logs.  It must never contain an
    access token, refresh token, authorization code, client secret or PKCE
    verifier.
    """

    def __init__(self, code: OAuthErrorCode, message: str | None = None) -> None:
        self.code: OAuthErrorCode = code
        self.message: str = message or code
        super().__init__(self.message)


@dataclass(frozen=True, slots=True)
class OAuthAuthorizationServer:
    """Resolved OAuth authorization server plus the registered client."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None
    scopes_supported: tuple[str, ...]
    resource: str
    client_id: str
    client_secret: str | None = field(repr=False)
    token_endpoint_auth_method: OAuthTokenEndpointAuthMethod


@dataclass(frozen=True, slots=True)
class OAuthAuthorizationStart:
    """Pending authorization the user agent must visit."""

    server_id: str
    authorization_url: str
    state: str = field(repr=False)
    expires_at: str


@dataclass(frozen=True, slots=True)
class OAuthCallbackResult:
    """Outcome of consuming an authorization callback."""

    server_id: str
    owner_id: str
    credential_ref: str


def _format_instant(value: str | datetime) -> str:
    """Normalize an instant to a UTC ISO-8601 string with microseconds.

    SQLite stores timestamps as text, so every stored instant is normalized to
    the same width; lexical comparison of two normalized instants then matches
    chronological order.
    """
    if isinstance(value, datetime):
        moment = value
    else:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _server_digest(server_id: str) -> str:
    if not isinstance(server_id, str) or not server_id:
        raise ValueError("MCP server id must be a non-empty string")
    return hashlib.sha256(server_id.encode("utf-8")).hexdigest()[:20]


def oauth_client_secret_ref(server_id: str) -> str:
    """Deterministic credential id holding the OAuth client secret."""
    return f"{OAUTH_CLIENT_SECRET_ID_PREFIX}{_server_digest(server_id)}"


def oauth_credential_id(server_id: str) -> str:
    """Deterministic credential id holding the authorized token payload."""
    return f"{OAUTH_CREDENTIAL_ID_PREFIX}{_server_digest(server_id)}"


def _optional_text(row: Mapping[str, Any] | Any, key: str) -> str | None:
    value = row[key]
    if value is None:
        return None
    return str(value)


def _scopes_from(executor: SqlExecutor, value: Any) -> tuple[str, ...]:
    decoded = executor.json_result(value)
    if not isinstance(decoded, list):
        return ()
    return tuple(str(item) for item in decoded)


class OAuthStore:
    """Database access for OAuth clients and pending transactions."""

    def __init__(
        self,
        database: SqliteDatabase | PostgresDatabase,
        *,
        credentials: CredentialStore | None = None,
    ) -> None:
        self.database = database
        self.credentials = credentials

    # -- OAuth clients -----------------------------------------------------

    def save_client(self, *, server_id: str, record: OAuthAuthorizationServer) -> None:
        """Insert or replace the OAuth client registered for ``server_id``."""
        if record.token_endpoint_auth_method not in _OAUTH_TOKEN_ENDPOINT_AUTH_METHODS:
            raise OAuthError(
                "oauth_configuration_invalid", "OAuth token endpoint authentication is unsupported"
            )
        if record.client_secret is not None and self.credentials is None:
            raise OAuthError(
                "oauth_configuration_invalid", "OAuth client secret storage is not configured"
            )
        now = _format_instant(datetime.now(UTC))
        secret_ref = oauth_client_secret_ref(server_id) if record.client_secret else None
        with self.database.transaction() as executor:
            if record.client_secret is not None:
                assert self.credentials is not None  # guarded above
                self.credentials.save(
                    secret_ref,
                    {
                        "kind": OAUTH_CLIENT_SECRET_KIND,
                        "server_id": server_id,
                        "client_id": record.client_id,
                        "issuer": record.issuer,
                        "client_secret": record.client_secret,
                    },
                    executor=executor,
                )
            elif self.credentials is not None:
                self.credentials.delete(oauth_client_secret_ref(server_id), executor=executor)
            executor.execute(
                """
                INSERT INTO mcp_oauth_clients (
                    server_id, issuer, client_id, client_secret_ref,
                    authorization_endpoint, token_endpoint, registration_endpoint,
                    token_endpoint_auth_method, scopes, resource, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (server_id) DO UPDATE SET
                    issuer = excluded.issuer,
                    client_id = excluded.client_id,
                    client_secret_ref = excluded.client_secret_ref,
                    authorization_endpoint = excluded.authorization_endpoint,
                    token_endpoint = excluded.token_endpoint,
                    registration_endpoint = excluded.registration_endpoint,
                    token_endpoint_auth_method = excluded.token_endpoint_auth_method,
                    scopes = excluded.scopes,
                    resource = excluded.resource,
                    updated_at = excluded.updated_at
                """,
                (
                    server_id,
                    record.issuer,
                    record.client_id,
                    secret_ref,
                    record.authorization_endpoint,
                    record.token_endpoint,
                    record.registration_endpoint,
                    record.token_endpoint_auth_method,
                    executor.json_value(list(record.scopes_supported)),
                    record.resource or None,
                    executor.date_value(now),
                    executor.date_value(now),
                ),
            )

    def get_client(self, server_id: str) -> OAuthAuthorizationServer | None:
        """Load the registered OAuth client, decrypting its secret if present."""
        with self.database.transaction() as executor:
            row = executor.execute(
                """
                SELECT issuer, client_id, client_secret_ref, authorization_endpoint,
                       token_endpoint, registration_endpoint, token_endpoint_auth_method,
                       scopes, resource
                FROM mcp_oauth_clients
                WHERE server_id = ?
                """,
                (server_id,),
            ).fetchone()
            if row is None:
                return None
            secret = self._load_client_secret(_optional_text(row, "client_secret_ref"))
            method = str(row["token_endpoint_auth_method"])
            if method not in _OAUTH_TOKEN_ENDPOINT_AUTH_METHODS:
                raise OAuthError(
                    "oauth_configuration_invalid",
                    "Stored OAuth token endpoint authentication is unsupported",
                )
            return OAuthAuthorizationServer(
                issuer=str(row["issuer"]),
                authorization_endpoint=str(row["authorization_endpoint"]),
                token_endpoint=str(row["token_endpoint"]),
                registration_endpoint=_optional_text(row, "registration_endpoint"),
                scopes_supported=_scopes_from(executor, row["scopes"]),
                resource=str(row["resource"] or ""),
                client_id=str(row["client_id"]),
                client_secret=secret,
                token_endpoint_auth_method=method,  # type: ignore[arg-type]
            )

    def _load_client_secret(self, secret_ref: str | None) -> str | None:
        if secret_ref is None:
            return None
        if self.credentials is None:
            raise OAuthError(
                "oauth_configuration_invalid", "OAuth client secret storage is not configured"
            )
        try:
            stored = self.credentials.load(secret_ref)
        except CredentialError:
            raise OAuthError(
                "oauth_configuration_invalid", "Stored OAuth client secret is unavailable"
            ) from None
        secret = stored.get("client_secret")
        if not isinstance(secret, str) or not secret:
            raise OAuthError(
                "oauth_configuration_invalid", "Stored OAuth client secret is unavailable"
            )
        return secret

    def delete_client(self, server_id: str) -> None:
        """Remove the registered OAuth client and its encrypted secret."""
        with self.database.transaction() as executor:
            executor.execute("DELETE FROM mcp_oauth_clients WHERE server_id = ?", (server_id,))
            if self.credentials is not None:
                self.credentials.delete(oauth_client_secret_ref(server_id), executor=executor)

    # -- Authorization transactions ---------------------------------------

    def create_transaction(
        self,
        *,
        state: str,
        server_id: str,
        owner_id: str,
        code_verifier: str,
        redirect_uri: str,
        client: OAuthAuthorizationServer,
        expires_at: str,
    ) -> None:
        """Persist a pending authorization transaction."""
        now = _format_instant(datetime.now(UTC))
        secret_ref = oauth_client_secret_ref(server_id) if client.client_secret else None
        with self.database.transaction() as executor:
            executor.execute(
                """
                INSERT INTO mcp_oauth_transactions (
                    state, server_id, owner_id, code_verifier, redirect_uri, issuer,
                    authorization_endpoint, token_endpoint, client_id, client_secret_ref,
                    token_endpoint_auth_method, resource, scopes, expires_at, consumed_at,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    state,
                    server_id,
                    owner_id,
                    code_verifier,
                    redirect_uri,
                    client.issuer,
                    client.authorization_endpoint,
                    client.token_endpoint,
                    client.client_id,
                    secret_ref,
                    client.token_endpoint_auth_method,
                    client.resource or None,
                    executor.json_value(list(client.scopes_supported)),
                    executor.date_value(_format_instant(expires_at)),
                    executor.date_value(now),
                ),
            )

    def get_transaction(self, state: str) -> Mapping[str, Any] | None:
        """Return a transaction snapshot or ``None`` when the state is unknown."""
        with self.database.transaction() as executor:
            row = executor.execute(
                """
                SELECT state, server_id, owner_id, code_verifier, redirect_uri, issuer,
                       authorization_endpoint, token_endpoint, client_id, client_secret_ref,
                       token_endpoint_auth_method, resource, scopes, expires_at, consumed_at,
                       created_at
                FROM mcp_oauth_transactions
                WHERE state = ?
                """,
                (state,),
            ).fetchone()
            if row is None:
                return None
            return {
                "state": str(row["state"]),
                "server_id": str(row["server_id"]),
                "owner_id": str(row["owner_id"]),
                "code_verifier": str(row["code_verifier"]),
                "redirect_uri": str(row["redirect_uri"]),
                "issuer": _optional_text(row, "issuer"),
                "authorization_endpoint": str(row["authorization_endpoint"]),
                "token_endpoint": str(row["token_endpoint"]),
                "client_id": str(row["client_id"]),
                "client_secret_ref": _optional_text(row, "client_secret_ref"),
                "token_endpoint_auth_method": str(row["token_endpoint_auth_method"]),
                "resource": _optional_text(row, "resource"),
                "scopes": _scopes_from(executor, row["scopes"]),
                "expires_at": _format_instant(str(row["expires_at"])),
                "consumed_at": _optional_text(row, "consumed_at"),
                "created_at": _format_instant(str(row["created_at"])),
            }

    def consume_transaction(self, state: str, *, now: str) -> bool:
        """Atomically mark an unused, unexpired transaction as consumed."""
        moment = _format_instant(now)
        with self.database.transaction() as executor:
            cursor = executor.execute(
                """
                UPDATE mcp_oauth_transactions
                SET consumed_at = ?
                WHERE state = ? AND consumed_at IS NULL AND expires_at > ?
                """,
                (executor.date_value(moment), state, executor.date_value(moment)),
            )
            return int(cursor.rowcount or 0) == 1

    def purge_expired(self, *, before: str) -> int:
        """Delete transactions that expired or were consumed before ``before``."""
        threshold = _format_instant(before)
        with self.database.transaction() as executor:
            cursor = executor.execute(
                """
                DELETE FROM mcp_oauth_transactions
                WHERE expires_at < ?
                   OR (consumed_at IS NOT NULL AND consumed_at < ?)
                """,
                (executor.date_value(threshold), executor.date_value(threshold)),
            )
            return int(cursor.rowcount or 0)


__all__ = [
    "OAUTH_CLIENT_SECRET_ID_PREFIX",
    "OAUTH_CLIENT_SECRET_KIND",
    "OAUTH_CREDENTIAL_ID_PREFIX",
    "OAUTH_REDIRECT_PATH",
    "OAUTH_REFRESH_SKEW_SECONDS",
    "OAUTH_TRANSACTION_TTL_SECONDS",
    "OAuthAuthorizationServer",
    "OAuthAuthorizationStart",
    "OAuthCallbackResult",
    "OAuthError",
    "OAuthErrorCode",
    "OAuthStore",
    "OAuthTokenEndpointAuthMethod",
    "oauth_client_secret_ref",
    "oauth_credential_id",
]
