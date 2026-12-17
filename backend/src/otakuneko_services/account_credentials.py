"""Encrypted at-rest storage for external account credentials.

External account authorization (currently Bangumi OAuth) produces tokens that
must survive a process restart and must never leave the backend in plaintext.
This module is the business-facing credential shape plus the storage port; the
SQLite/PostgreSQL implementation lives in
:mod:`otakuneko_infrastructure.account_credential_store`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from otakuneko_services.contracts import ServiceError

# Access tokens are treated as expired slightly early so a request cannot start
# with a token that dies in flight.
EXPIRY_SKEW = timedelta(seconds=60)
MAX_ACCESS_TOKEN_LENGTH = 8192
MAX_REFRESH_TOKEN_LENGTH = 8192


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


@dataclass(frozen=True, slots=True)
class AccountCredential:
    """One provider credential bound to one account binding."""

    provider: str
    access_token: str = field(repr=False)
    refresh_token: str | None = field(default=None, repr=False)
    token_type: str = "bearer"
    scopes: tuple[str, ...] = ()
    external_account_id: str | None = None
    obtained_at: str | None = None
    expires_at: str | None = None

    def is_expired(self, *, now: datetime | None = None) -> bool:
        if self.expires_at is None:
            return False
        moment = now or datetime.now(UTC)
        try:
            expires = datetime.fromisoformat(self.expires_at)
        except ValueError:
            # An unparseable expiry cannot be trusted; force reauthorization.
            return True
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        return expires - EXPIRY_SKEW <= moment

    def to_payload(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "token_type": self.token_type,
            "scopes": list(self.scopes),
            "external_account_id": self.external_account_id,
            "obtained_at": self.obtained_at,
            "expires_at": self.expires_at,
        }

    @classmethod
    def from_payload(cls, payload: Any) -> AccountCredential:
        if not isinstance(payload, dict):
            raise ServiceError("credential_unavailable")
        provider = payload.get("provider")
        access_token = payload.get("access_token")
        if not isinstance(provider, str) or not provider:
            raise ServiceError("credential_unavailable")
        if (
            not isinstance(access_token, str)
            or not access_token
            or len(access_token) > MAX_ACCESS_TOKEN_LENGTH
        ):
            raise ServiceError("credential_unavailable")
        refresh_token = payload.get("refresh_token")
        if refresh_token is not None and (
            not isinstance(refresh_token, str)
            or not refresh_token
            or len(refresh_token) > MAX_REFRESH_TOKEN_LENGTH
        ):
            raise ServiceError("credential_unavailable")
        raw_scopes = payload.get("scopes")
        scopes: tuple[str, ...] = ()
        if isinstance(raw_scopes, (list, tuple)):
            scopes = tuple(str(item) for item in raw_scopes if isinstance(item, str))
        external_account_id = payload.get("external_account_id")
        if external_account_id is not None and not isinstance(external_account_id, str):
            external_account_id = None
        token_type = payload.get("token_type")
        return cls(
            provider=provider,
            access_token=access_token,
            refresh_token=refresh_token,
            token_type=token_type if isinstance(token_type, str) and token_type else "bearer",
            scopes=scopes,
            external_account_id=external_account_id,
            obtained_at=_iso(payload.get("obtained_at")),
            expires_at=_iso(payload.get("expires_at")),
        )


class CredentialVaultPort(Protocol):
    """Storage boundary for encrypted account credentials.

    ``executor`` lets the caller join an existing business transaction so a
    binding row and its credential can be written atomically.
    """

    def save(
        self,
        credential_id: str | None,
        credential: AccountCredential,
        *,
        executor: Any | None = None,
    ) -> str: ...

    def load(self, credential_id: str, *, executor: Any | None = None) -> AccountCredential: ...

    def delete(self, credential_id: str, *, executor: Any | None = None) -> None: ...


def credential_expiry(expires_in: int, *, now: datetime | None = None) -> str:
    moment = now or datetime.now(UTC)
    return (moment + timedelta(seconds=max(0, int(expires_in)))).isoformat()


__all__ = [
    "AccountCredential",
    "CredentialVaultPort",
    "EXPIRY_SKEW",
    "credential_expiry",
]
