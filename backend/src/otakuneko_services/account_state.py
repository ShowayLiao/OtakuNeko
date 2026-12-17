"""Synchronous read model for one owner's account binding state.

The provider console renders data-source views synchronously, while
``AccountSyncService`` is asynchronous because it verifies credentials upstream.
This reader exposes the persisted identity/credential state the views need, never
the access token itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from otakuneko_services.account_credentials import AccountCredential, CredentialVaultPort
from otakuneko_services.account_sync import (
    AUTHORIZATION_AUTHORIZED,
    AUTHORIZATION_REAUTH_REQUIRED,
    AUTHORIZATION_REVOKED,
    AUTHORIZATION_UNAUTHORIZED,
    AUTHORIZATION_UNAVAILABLE,
)
from otakuneko_services.contracts import ServiceError

CREDENTIAL_STATUS_VALID = "valid"
CREDENTIAL_STATUS_EXPIRED = "expired"
CREDENTIAL_STATUS_MISSING = "missing"

ACCOUNT_STATE_DISCONNECTED = "disconnected"
ACCOUNT_STATE_CONNECTED = "connected"
ACCOUNT_STATE_EXPIRED = "expired"
ACCOUNT_STATE_INVALID = "invalid"


@dataclass(frozen=True, slots=True)
class AccountBindingState:
    binding_id: str
    provider: str
    external_account_id: str | None
    status: str
    authorization_status: str
    credential_status: str
    credential_method: str | None
    credential_expires_at: str | None
    profile: Mapping[str, str | None] | None
    revision: int

    @property
    def view_status(self) -> str:
        if self.authorization_status == AUTHORIZATION_AUTHORIZED:
            return ACCOUNT_STATE_CONNECTED
        if self.authorization_status == AUTHORIZATION_REAUTH_REQUIRED:
            return ACCOUNT_STATE_EXPIRED
        if self.authorization_status == AUTHORIZATION_REVOKED:
            return ACCOUNT_STATE_INVALID
        if self.authorization_status == AUTHORIZATION_UNAUTHORIZED:
            return ACCOUNT_STATE_INVALID
        if self.authorization_status == AUTHORIZATION_UNAVAILABLE:
            return ACCOUNT_STATE_INVALID
        return ACCOUNT_STATE_DISCONNECTED

    @property
    def connected(self) -> bool:
        return self.authorization_status == AUTHORIZATION_AUTHORIZED


class AccountStateReaderPort(Protocol):
    def get(self, tenant_id: str, owner_id: str, provider: str) -> AccountBindingState | None: ...


def _profile(row: Mapping[str, Any]) -> Mapping[str, str | None] | None:
    raw = row.get("profile_json")
    if isinstance(raw, str):
        import json

        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    return {
        key: raw[key] if isinstance(raw.get(key), str) else None
        for key in ("display_name", "username", "avatar_url", "external_account_id")
    }


def _authorization_status(
    row: Mapping[str, Any],
    credential: AccountCredential | None,
    *,
    credential_error: bool,
) -> str:
    if str(row.get("status") or "") == "revoked":
        return AUTHORIZATION_REVOKED
    if str(row.get("status") or "") == "expired":
        return AUTHORIZATION_REAUTH_REQUIRED
    if not row.get("credential_ref"):
        return AUTHORIZATION_UNAUTHORIZED
    if credential_error:
        return AUTHORIZATION_UNAVAILABLE
    if credential is None:
        return AUTHORIZATION_UNAUTHORIZED
    if credential.is_expired():
        return AUTHORIZATION_REAUTH_REQUIRED
    return AUTHORIZATION_AUTHORIZED


class AccountStateReader:
    """Read binding rows plus the encrypted credential reference (sync)."""

    def __init__(
        self,
        store: Any,
        *,
        credentials: CredentialVaultPort | None = None,
    ) -> None:
        self._store = store
        self._credentials = credentials

    def get(self, tenant_id: str, owner_id: str, provider: str) -> AccountBindingState | None:
        with self._store.transaction() as tx:
            row = tx.get_current_binding(tenant_id, owner_id, provider)
        if row is None:
            return None
        credential: AccountCredential | None = None
        credential_error = False
        credential_ref = row.get("credential_ref")
        if isinstance(credential_ref, str) and credential_ref and self._credentials is not None:
            try:
                credential = self._credentials.load(credential_ref)
            except ServiceError:
                credential = None
                credential_error = True
        if credential_error or credential is None:
            credential_status = CREDENTIAL_STATUS_MISSING
        elif credential.is_expired():
            credential_status = CREDENTIAL_STATUS_EXPIRED
        else:
            credential_status = CREDENTIAL_STATUS_VALID
        return AccountBindingState(
            binding_id=str(row["binding_id"]),
            provider=str(row["provider"]),
            external_account_id=row.get("external_account_id"),
            status=str(row["status"]),
            authorization_status=_authorization_status(
                row, credential, credential_error=credential_error
            ),
            credential_status=credential_status,
            credential_method=(
                "oauth"
                if credential is not None and credential.refresh_token
                else "access_token"
                if credential is not None
                else None
            ),
            credential_expires_at=(credential.expires_at if credential is not None else None),
            profile=_profile(row),
            revision=int(row["revision"]),
        )


__all__ = [
    "ACCOUNT_STATE_CONNECTED",
    "ACCOUNT_STATE_DISCONNECTED",
    "ACCOUNT_STATE_EXPIRED",
    "ACCOUNT_STATE_INVALID",
    "AccountBindingState",
    "AccountStateReader",
    "AccountStateReaderPort",
    "CREDENTIAL_STATUS_EXPIRED",
    "CREDENTIAL_STATUS_MISSING",
    "CREDENTIAL_STATUS_VALID",
]
