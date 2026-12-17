"""Internal Harness-to-Media-MCP authentication.

The browser Agent Host mints short-lived, HMAC-SHA256 signed bearer tokens from
the trusted Harness ``ExecutionContext``; the Media MCP server verifies them with
the same shared secret.  A token is bound to one MCP resource URL (audience), one
local principal and tenant, the current authorization subject (a live delegation
owner when the Run is delegated), and the Run that requested the tool call.

The MCP server never treats ``127.0.0.1`` or "same process" as authentication:
every call still proves the signature, audience, expiry, principal and scope
claims, and the Business Service re-checks resource access for the mapped
context.  External OAuth remains a separate, unchanged path.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import time
from collections.abc import Iterable
from typing import Any
from uuid import uuid4

from mcp.server.auth.provider import AccessToken, TokenVerifier

from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE

INTERNAL_TOKEN_PREFIX = "otkn-int.v1."
INTERNAL_TOKEN_ISSUER = "otakuneko-harness"
INTERNAL_TOKEN_MAX_LIFETIME_SECONDS = 300
MIN_INTERNAL_SECRET_BYTES = 32
INTERNAL_PRINCIPAL_KINDS = frozenset({"internal_user", "system"})


def require_internal_secret(secret: str) -> str:
    """Validate the shared Host/MCP secret and return it unchanged."""

    if not isinstance(secret, str) or secret != secret.strip():
        raise ValueError("internal MCP secret must be a non-empty string without padding")
    if len(secret.encode("utf-8")) < MIN_INTERNAL_SECRET_BYTES:
        raise ValueError("internal MCP secret must contain at least 32 bytes")
    return secret


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes | None:
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, TypeError):
        return None


def _signature(key: bytes, encoded_payload: str) -> str:
    return _encode(hmac.new(key, encoded_payload.encode("ascii"), hashlib.sha256).digest())


def mint_internal_token(
    *,
    secret: str,
    audience: str,
    principal_id: str,
    principal_kind: str,
    tenant_id: str,
    authorization_subject_ref: str,
    delegation_ref: str | None,
    run_id: str,
    scopes: Iterable[str],
    ttl_seconds: int = 60,
    issued_at: int | None = None,
) -> str:
    """Mint one audience-bound internal bearer token for a Harness tool call."""

    key = require_internal_secret(secret).encode("utf-8")
    if not isinstance(audience, str) or not audience:
        raise ValueError("internal MCP audience is required")
    if principal_kind not in INTERNAL_PRINCIPAL_KINDS:
        raise ValueError("unsupported internal principal kind")
    for name, value in (
        ("principal_id", principal_id),
        ("tenant_id", tenant_id),
        ("authorization_subject_ref", authorization_subject_ref),
        ("run_id", run_id),
    ):
        if not isinstance(value, str) or not value:
            raise ValueError(f"{name} is required")
    if principal_kind == "system" and not delegation_ref:
        raise ValueError("system internal tokens require a delegation")
    if not 1 <= ttl_seconds <= INTERNAL_TOKEN_MAX_LIFETIME_SECONDS:
        raise ValueError("internal token lifetime is out of range")
    scope_values = sorted({scope for scope in scopes if isinstance(scope, str) and scope})
    if not scope_values:
        raise ValueError("internal token requires at least one scope")
    issued = int(time.time()) if issued_at is None else int(issued_at)
    payload = {
        "iss": INTERNAL_TOKEN_ISSUER,
        "aud": audience,
        "iat": issued,
        "exp": issued + ttl_seconds,
        "jti": str(uuid4()),
        "sub": authorization_subject_ref,
        "principal_id": principal_id,
        "principal_kind": principal_kind,
        "tenant_id": tenant_id,
        "delegation_ref": delegation_ref,
        "run_id": run_id,
        "scopes": scope_values,
    }
    encoded = _encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    return f"{INTERNAL_TOKEN_PREFIX}{encoded}.{_signature(key, encoded)}"


class InternalHarnessTokenVerifier(TokenVerifier):
    """Verify bearer tokens minted by the local Harness Host for one audience."""

    def __init__(self, *, secret: str, audience: str) -> None:
        self._key = require_internal_secret(secret).encode("utf-8")
        if not isinstance(audience, str) or not audience:
            raise ValueError("internal MCP audience is required")
        self._audience = audience

    async def verify_token(self, token: str) -> AccessToken | None:
        claims = self._verified_claims(token)
        if claims is None:
            return None
        return AccessToken(
            token=token,
            client_id=INTERNAL_TOKEN_ISSUER,
            scopes=list(claims["scopes"]),
            expires_at=claims["exp"],
            resource=self._audience,
            subject=claims["sub"],
            claims={
                "iss": INTERNAL_TOKEN_ISSUER,
                "auth_method": "internal_harness",
                "principal_kind": claims["principal_kind"],
                "principal_id": claims["principal_id"],
                "tenant_id": claims["tenant_id"],
                "delegation_ref": claims["delegation_ref"],
                "run_id": claims["run_id"],
            },
        )

    def _verified_claims(self, token: str) -> dict[str, Any] | None:
        if not isinstance(token, str) or not 1 <= len(token) <= 8192:
            return None
        if not token.startswith(INTERNAL_TOKEN_PREFIX):
            return None
        rest = token[len(INTERNAL_TOKEN_PREFIX) :]
        encoded_payload, separator, encoded_signature = rest.partition(".")
        if not separator or not encoded_payload or not encoded_signature:
            return None
        if not hmac.compare_digest(_signature(self._key, encoded_payload), encoded_signature):
            return None
        raw_payload = _decode(encoded_payload)
        if raw_payload is None or len(raw_payload) > 8 * 1024:
            return None
        try:
            payload = json.loads(raw_payload)
        except (UnicodeDecodeError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        now = time.time()
        expires_at = payload.get("exp")
        issued_at = payload.get("iat")
        if (
            payload.get("iss") != INTERNAL_TOKEN_ISSUER
            or payload.get("aud") != self._audience
            or isinstance(expires_at, bool)
            or not isinstance(expires_at, int)
            or isinstance(issued_at, bool)
            or not isinstance(issued_at, int)
            or not math.isfinite(expires_at)
            or expires_at <= now
            or issued_at > now + 60
            or expires_at - issued_at > INTERNAL_TOKEN_MAX_LIFETIME_SECONDS
        ):
            return None
        principal_kind = payload.get("principal_kind")
        if principal_kind not in INTERNAL_PRINCIPAL_KINDS:
            return None
        subject = payload.get("sub")
        principal_id = payload.get("principal_id")
        tenant_id = payload.get("tenant_id")
        run_id = payload.get("run_id")
        delegation_ref = payload.get("delegation_ref")
        scopes = payload.get("scopes")
        if (
            not isinstance(subject, str)
            or not subject
            or not isinstance(principal_id, str)
            or not principal_id
            or not isinstance(tenant_id, str)
            or not tenant_id
            or not isinstance(run_id, str)
            or not run_id
            or (delegation_ref is not None and not isinstance(delegation_ref, str))
            or (isinstance(delegation_ref, str) and not delegation_ref)
            or (principal_kind == "system" and delegation_ref is None)
            or not isinstance(scopes, list)
            or not scopes
            or not all(isinstance(scope, str) and scope for scope in scopes)
        ):
            return None
        return {**payload, "scopes": scopes}


class CompositeTokenVerifier(TokenVerifier):
    """Try each configured verifier in order; any rejection falls through."""

    def __init__(self, verifiers: Iterable[TokenVerifier]) -> None:
        self._verifiers = tuple(verifiers)
        if not self._verifiers:
            raise ValueError("at least one token verifier is required")

    async def verify_token(self, token: str) -> AccessToken | None:
        for verifier in self._verifiers:
            verified = await verifier.verify_token(token)
            if verified is not None:
                return verified
        return None


class InternalHarnessTokenProvider:
    """``MCPBearerTokenProvider`` implementation for the internal media tools.

    The Host mints a fresh token per tool invocation from the trusted identity
    binding, so a token can neither outlive its Run nor be reused for another
    principal, tenant, audience or scope set.
    """

    def __init__(self, *, secret: str, audience: str, ttl_seconds: int = 60) -> None:
        require_internal_secret(secret)
        if not 1 <= ttl_seconds <= INTERNAL_TOKEN_MAX_LIFETIME_SECONDS:
            raise ValueError("internal token lifetime is out of range")
        self._secret = secret
        self._audience = audience
        self._ttl_seconds = ttl_seconds

    async def token_for(self, identity: Any) -> str:
        principal_kind = "internal_user" if identity.principal_kind == "user" else "system"
        return mint_internal_token(
            secret=self._secret,
            audience=self._audience,
            principal_id=identity.principal_id,
            principal_kind=principal_kind,
            tenant_id=identity.tenant_id,
            authorization_subject_ref=identity.authorization_subject_ref,
            delegation_ref=identity.delegation_ref,
            run_id=identity.run_id,
            scopes=frozenset(identity.scopes) | {MCP_ACCESS_SCOPE},
            ttl_seconds=self._ttl_seconds,
        )


__all__ = [
    "CompositeTokenVerifier",
    "INTERNAL_TOKEN_ISSUER",
    "INTERNAL_TOKEN_MAX_LIFETIME_SECONDS",
    "INTERNAL_TOKEN_PREFIX",
    "InternalHarnessTokenProvider",
    "InternalHarnessTokenVerifier",
    "MIN_INTERNAL_SECRET_BYTES",
    "mint_internal_token",
    "require_internal_secret",
]
