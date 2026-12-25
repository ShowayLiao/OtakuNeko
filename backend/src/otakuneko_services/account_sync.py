from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Mapping
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import uuid4

from otakuneko_services.account_credentials import (
    AccountCredential,
    CredentialVaultPort,
    credential_expiry,
)
from otakuneko_services.context import (
    begin_idempotent_write,
    check_context_access,
    completed_idempotent_write,
    existing_idempotent_write,
    finish_idempotent_write,
)
from otakuneko_services.contracts import (
    ServiceError,
    ServiceRequestContext,
    utc_now,
)
from otakuneko_services.provider_contracts import (
    ProviderDescriptor,
    ProviderEntityRef,
    ProviderError,
)

STATUS_MAP = {
    1: "planned",
    2: "completed",
    3: "in_progress",
    4: "on_hold",
    5: "dropped",
}
STATUS_VALUES = frozenset({"planned", "in_progress", "completed", "on_hold", "dropped"})

PAGE_LIMIT = 50
MAX_PAGES = 500
SNAPSHOT_MAPPING_VERSION = "normalized-collection-v2"
TERMINAL_RUN_STATUSES = frozenset({"completed", "partial"})
_PROVIDER_ERROR_CODES = {
    "unauthorized": "provider_unauthorized",
    "rate_limited": "provider_rate_limited",
    "timeout": "provider_timeout",
    "not_found": "provider_not_found",
    "invalid_response": "provider_invalid_response",
    "unsupported": "unsupported/provider_capability_unavailable",
    "source_disabled": "provider_disabled",
}


def _provider_error_code(kind: str) -> str:
    return _PROVIDER_ERROR_CODES.get(kind, "provider_unavailable")


class SyncStore(Protocol):
    def transaction(self) -> AbstractContextManager[Any]: ...


@dataclass(frozen=True, slots=True)
class ConnectorDescriptor:
    provider: str
    readable_fields: frozenset[str]
    account_scopes: tuple[str, ...] = ("read:collection",)


@dataclass(frozen=True, slots=True)
class RemoteCollectionEntry:
    ref: ProviderEntityRef
    fields: Mapping[str, Any] = field(default_factory=dict)
    remote_version: str | None = None
    remote_updated_at: str | None = None
    deleted: bool = False
    title: str | None = None
    media_type: str | None = None


@dataclass(frozen=True, slots=True)
class RemoteCollectionPage:
    entries: tuple[RemoteCollectionEntry, ...]
    next_cursor: str | None = None
    completeness: str = "complete"


@dataclass(frozen=True, slots=True)
class CollectionPageRequest:
    binding_id: str
    credential: str = field(repr=False)
    external_account_id: str | None
    cursor: str | None
    limit: int = 50
    verified_account_id: str | None = None


class AccountConnectorPort(Protocol):
    def descriptor(self) -> ConnectorDescriptor: ...

    async def verify_credential(self, credential: str) -> str: ...

    async def read_collection_page(
        self, request: CollectionPageRequest
    ) -> RemoteCollectionPage: ...


class AccountConnectorRegistryPort(Protocol):
    def descriptor(self, provider_id: str) -> ProviderDescriptor | None: ...

    def is_enabled(self, provider_id: str) -> bool: ...

    def account_connector(self, provider_id: str) -> AccountConnectorPort | None: ...


class RefreshedToken(Protocol):
    # Read-only properties so immutable grants (frozen dataclasses) satisfy the port.
    @property
    def access_token(self) -> str: ...

    @property
    def expires_in(self) -> int: ...

    @property
    def refresh_token(self) -> str | None: ...


class TokenRefresherPort(Protocol):
    """Exchange a stored refresh token for a new access token."""

    async def refresh(self, refresh_token: str) -> RefreshedToken: ...


AUTHORIZATION_AUTHORIZED = "authorized"
AUTHORIZATION_UNAUTHORIZED = "unauthorized"
AUTHORIZATION_REAUTH_REQUIRED = "reauth_required"
AUTHORIZATION_REVOKED = "revoked"
AUTHORIZATION_UNAVAILABLE = "credential_unavailable"


@dataclass(frozen=True, slots=True)
class BindingView:
    binding_id: str
    provider: str
    external_account_id: str | None
    status: str
    granted_scopes: tuple[str, ...]
    revision: int
    created_at: str
    updated_at: str
    revoked_at: str | None
    authorization_status: str = AUTHORIZATION_UNAUTHORIZED
    credential_expires_at: str | None = None
    profile: Mapping[str, str | None] | None = None


@dataclass(frozen=True, slots=True)
class RemoteSnapshotItem:
    snapshot_item_id: str
    provider: str
    entity_type: str
    external_id: str
    resolved_media_id: str | None
    fields: Mapping[str, Any]
    remote_item_digest: str
    remote_version: str | None
    remote_title: str | None = None
    remote_media_type: str | None = None


@dataclass(frozen=True, slots=True)
class RemoteSnapshot:
    snapshot_id: str
    binding_id: str
    provider: str
    external_account_id: str
    observed_at: str
    content_digest: str
    completeness: str
    mapping_version: str
    remote_cursor: str | None
    entry_count: int
    items: tuple[RemoteSnapshotItem, ...]


def _iso(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _normalize_status(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value in STATUS_MAP:
        return STATUS_MAP[value]
    if isinstance(value, str) and value in STATUS_VALUES:
        return value
    return None


def _normalized_collection_text(value: Any, *, max_length: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ServiceError("provider_invalid_response")
    text = value.strip()
    if not 1 <= len(text) <= max_length:
        raise ServiceError("provider_invalid_response")
    return text


def _normalized_remote_fields(
    fields: Mapping[str, Any], readable_fields: frozenset[str]
) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for name, value in fields.items():
        if name not in readable_fields:
            continue
        if name == "status":
            value = _normalize_status(value)
            if value is None:
                raise ServiceError("provider_invalid_response")
        elif name == "rating":
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 10:
                raise ServiceError("provider_invalid_response")
        elif name == "notes":
            if not isinstance(value, str) or len(value) > 16384:
                raise ServiceError("provider_invalid_response")
        elif name in {"episode_progress", "volume_progress"}:
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ServiceError("provider_invalid_response")
        elif name == "tags":
            if not isinstance(value, list):
                raise ServiceError("provider_invalid_response")
            tags: list[str] = []
            for tag in value:
                if not isinstance(tag, str) or not 1 <= len(tag) <= 256:
                    raise ServiceError("provider_invalid_response")
                tags.append(tag)
            value = tags
        elif name in {"updated_at", "collection_created_at"}:
            if not isinstance(value, str) or not 1 <= len(value) <= 64:
                raise ServiceError("provider_invalid_response")
        elif name == "private":
            if not isinstance(value, bool):
                raise ServiceError("provider_invalid_response")
        elif name == "subject_type":
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or value not in {1, 2, 3, 4, 5, 6}
            ):
                raise ServiceError("provider_invalid_response")
        else:
            continue
        normalized[name] = value
    return normalized


def _digest(value: Any) -> str:
    canonical = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _snapshot_item_view(row: dict[str, Any]) -> RemoteSnapshotItem:
    return RemoteSnapshotItem(
        str(row["snapshot_item_id"]),
        str(row["provider"]),
        str(row["entity_type"]),
        str(row["external_id"]),
        str(row["resolved_media_id"]) if row.get("resolved_media_id") else None,
        row["remote_fields"],
        str(row["remote_item_digest"]),
        row.get("remote_version"),
        row.get("remote_title"),
        row.get("remote_media_type"),
    )


def _authorization_status(
    row: dict[str, Any],
    credential: AccountCredential | None,
    *,
    credential_error: bool,
) -> str:
    """Derive the authorization state from the binding row and stored credential.

    An ``active`` binding alone does not prove a usable credential, so the
    credential reference and its expiry are checked as well.
    """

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


def _binding_profile(row: Mapping[str, Any]) -> Mapping[str, str | None] | None:
    raw = row.get("profile_json")
    if isinstance(raw, str):
        import json

        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    profile = {
        key: raw[key] if isinstance(raw.get(key), str) else None
        for key in ("display_name", "username", "avatar_url", "external_account_id")
    }
    return profile


def _binding_view(
    row: dict[str, Any],
    *,
    credential: AccountCredential | None = None,
    credential_error: bool = False,
) -> BindingView:
    granted = row.get("granted_scopes_json") or []
    if isinstance(granted, str):
        import json

        granted = json.loads(granted)
    return BindingView(
        binding_id=str(row["binding_id"]),
        provider=str(row["provider"]),
        external_account_id=row.get("external_account_id"),
        status=str(row["status"]),
        granted_scopes=tuple(str(item) for item in granted),
        revision=int(row["revision"]),
        created_at=_iso(row["created_at"]),
        updated_at=_iso(row["updated_at"]),
        revoked_at=_iso(row["revoked_at"]) if row.get("revoked_at") else None,
        authorization_status=_authorization_status(
            row, credential, credential_error=credential_error
        ),
        credential_expires_at=credential.expires_at if credential is not None else None,
        profile=_binding_profile(row),
    )


class AccountSyncService:
    def __init__(
        self,
        store: SyncStore,
        *,
        providers: AccountConnectorRegistryPort,
        credentials: CredentialVaultPort | None = None,
        refresher: TokenRefresherPort | None = None,
    ) -> None:
        self.store = store
        self.providers = providers
        self.credentials = credentials
        self.refresher = refresher
        self._refresh_locks: dict[str, asyncio.Lock] = {}

    def _connector(self, provider: str) -> AccountConnectorPort:
        self._ensure_account_source_enabled(provider)
        descriptor = self.providers.descriptor(provider)
        if descriptor is None:
            raise ServiceError("unknown_provider")
        if "account_connector" not in descriptor.capabilities:
            raise ServiceError("unsupported/provider_capability_unavailable")
        connector = self.providers.account_connector(provider)
        if connector is None or connector.descriptor().provider != provider:
            raise ServiceError("unsupported/provider_capability_unavailable")
        return connector

    def _ensure_account_source_enabled(self, provider: str) -> None:
        source_id = f"{provider}.account"
        sources = getattr(self.providers, "sources", None)
        enabled = getattr(self.providers, "is_source_enabled", None)
        if not callable(sources):
            return
        try:
            registered = any(item.source_id == source_id for item in sources())
        except Exception:
            registered = False
        if registered and (not callable(enabled) or not enabled(source_id)):
            raise ServiceError("provider_disabled")

    def _stored_credential(
        self, row: Mapping[str, Any]
    ) -> tuple[str | None, AccountCredential | None]:
        """Load the encrypted credential referenced by a binding row, if any."""

        credential_ref = row.get("credential_ref")
        if self.credentials is None or not isinstance(credential_ref, str) or not credential_ref:
            return None, None
        return credential_ref, self.credentials.load(credential_ref)

    def _pending_credential(
        self,
        provider: str,
        access_token: str,
        external_account_id: str,
        authorization: AccountCredential | None,
    ) -> AccountCredential:
        """Normalize the credential a binding is about to store."""

        obtained_at = utc_now().isoformat()
        if authorization is None:
            return AccountCredential(
                provider=provider,
                access_token=access_token,
                external_account_id=external_account_id,
                obtained_at=obtained_at,
            )
        return AccountCredential(
            provider=provider,
            access_token=authorization.access_token,
            refresh_token=authorization.refresh_token,
            token_type=authorization.token_type,
            scopes=authorization.scopes,
            external_account_id=authorization.external_account_id or external_account_id,
            obtained_at=authorization.obtained_at or obtained_at,
            expires_at=authorization.expires_at,
        )

    async def _resolve_access_token(
        self,
        context: ServiceRequestContext,
        binding_id: str,
        binding: Mapping[str, Any],
    ) -> str:
        """Return a usable access token for a binding, refreshing it if needed.

        The stored credential is the normal path, so callers no longer have to
        paste a token after completing OAuth. A missing, unreadable or expired
        credential without refresh support requires reauthorization instead of a
        silent fallback to the anonymous public API.
        """

        try:
            credential_ref, credential = self._stored_credential(binding)
        except ServiceError:
            raise ServiceError("reauth_required") from None
        if credential_ref is None or credential is None:
            raise ServiceError("reauth_required")
        if not credential.is_expired():
            return credential.access_token
        if not credential.refresh_token or self.refresher is None:
            raise ServiceError("reauth_required")
        lock = self._refresh_locks.setdefault(binding_id, asyncio.Lock())
        async with lock:
            # Re-read the binding: it may have been re-authorized or revoked
            # while this request waited for the refresh lock.
            with self.store.transaction() as tx:
                self._access(tx, context, "sync.read")
                fresh = tx.get_binding(binding_id)
            if fresh is None:
                raise ServiceError("reauth_required")
            try:
                credential_ref, current = self._stored_credential(fresh)
            except ServiceError:
                raise ServiceError("reauth_required") from None
            if credential_ref is None or current is None:
                raise ServiceError("reauth_required")
            if not current.is_expired():
                return current.access_token
            refreshed = await self._refresh_credential(context, binding_id, credential_ref, current)
            return refreshed.access_token

    async def _refresh_credential(
        self,
        context: ServiceRequestContext,
        binding_id: str,
        credential_ref: str,
        credential: AccountCredential,
    ) -> AccountCredential:
        self._ensure_account_source_enabled(credential.provider)
        if self.refresher is None or not credential.refresh_token:
            raise ServiceError("reauth_required")
        try:
            grant = await self.refresher.refresh(credential.refresh_token)
        except ServiceError as error:
            if error.code in {
                "oauth_refresh_failed",
                "oauth_exchange_failed",
                "reauth_required",
            }:
                raise ServiceError("reauth_required") from None
            raise
        except Exception:
            raise ServiceError("provider_unavailable") from None
        access_token = getattr(grant, "access_token", None)
        expires_in = getattr(grant, "expires_in", None)
        if not isinstance(access_token, str) or not access_token:
            raise ServiceError("reauth_required")
        if isinstance(expires_in, bool) or not isinstance(expires_in, int) or expires_in <= 0:
            raise ServiceError("reauth_required")
        raw_refresh = getattr(grant, "refresh_token", None)
        refreshed = AccountCredential(
            provider=credential.provider,
            access_token=access_token,
            refresh_token=(
                raw_refresh
                if isinstance(raw_refresh, str) and raw_refresh
                else credential.refresh_token
            ),
            token_type=credential.token_type,
            scopes=credential.scopes,
            external_account_id=credential.external_account_id,
            obtained_at=utc_now().isoformat(),
            expires_at=credential_expiry(expires_in),
        )
        assert self.credentials is not None
        now = utc_now().isoformat()
        for _attempt in range(2):
            with self.store.transaction() as tx:
                owner = self._access(tx, context, "sync.read")
                current_binding = tx.get_binding(binding_id)
                if (
                    current_binding is None
                    or str(current_binding["owner_id"]) != owner
                    or str(current_binding["tenant_id"]) != context.tenant_id
                ):
                    raise ServiceError("reauth_required")
                if str(current_binding["status"]) not in {"pending", "active"}:
                    # Revoked/expired: a late refresh response must not resurrect
                    # the deleted credential nor flip the binding back to active.
                    raise ServiceError("reauth_required")
                current_ref = current_binding.get("credential_ref")
                if current_ref != credential_ref:
                    # The binding now points at another credential (re-authorized
                    # or another refresh won the race). Use the newer value.
                    _, stored = self._stored_credential(current_binding)
                    if stored is None:
                        raise ServiceError("reauth_required")
                    return stored
                revision = current_binding.get("revision")
                updated = tx.set_binding_credential(
                    binding_id,
                    credential_ref,
                    authorization_state_ref=None,
                    now=now,
                    expected_revision=(int(revision) if isinstance(revision, int) else None),
                    expected_credential_ref=credential_ref,
                    bump_revision=True,
                )
                if updated == 1:
                    self.credentials.save(credential_ref, refreshed, executor=tx)
                    return refreshed
            # Lost the compare-and-swap race: re-read and retry once.
        raise ServiceError("reauth_required")

    def _access(self, tx: Any, context: ServiceRequestContext, scope: str) -> str:
        owner = context.authorization_subject_ref or context.principal_id
        check_context_access(
            tx,
            context,
            tenant_id=context.tenant_id,
            owner_id=owner,
            scope=scope,
        )
        return owner

    def _binding(self, tx: Any, context: ServiceRequestContext, binding_id: str) -> dict[str, Any]:
        owner = context.authorization_subject_ref or context.principal_id
        row = tx.get_binding(binding_id)
        if (
            row is None
            or str(row["owner_id"]) != owner
            or str(row["tenant_id"]) != context.tenant_id
        ):
            raise ServiceError("not_found")
        return dict(row)

    def _replay_completed_binding(
        self,
        tx: Any,
        context: ServiceRequestContext,
        *,
        provider: str,
        request_key: str,
    ) -> BindingView | None:
        if not isinstance(request_key, str) or not 1 <= len(request_key) <= 128:
            raise ServiceError("invalid_request_key")
        if context.principal_kind == "user" and not context.session_ref:
            raise ServiceError("authentication_required")
        if context.principal_kind == "system" and not context.delegation_ref:
            raise ServiceError("permission_denied")
        prior = tx.get_idempotency(
            context.tenant_id,
            context.principal_id,
            context.authorization_subject_ref,
            context.delegation_ref,
            "account.binding.create",
            request_key,
        )
        if prior is None:
            return None
        if prior["status"] != "completed" or prior["result_json"] is None:
            raise ServiceError("request_in_progress")
        raw_result = prior["result_json"]
        try:
            result = json.loads(raw_result) if isinstance(raw_result, str) else raw_result
        except (TypeError, ValueError):
            raise ServiceError("invalid_idempotency_result") from None
        if not isinstance(result, dict):
            raise ServiceError("invalid_idempotency_result")
        binding_id = result.get("binding_id")
        if not isinstance(binding_id, str):
            raise ServiceError("invalid_idempotency_result")
        row = self._binding(tx, context, binding_id)
        if row["provider"] != provider:
            raise ServiceError("request_key_reused")
        return _binding_view(row)

    async def register_binding(
        self,
        context: ServiceRequestContext,
        *,
        provider: str,
        request_key: str,
        credential: str | None = None,
        authorization: AccountCredential | None = None,
    ) -> BindingView:
        connector = self._connector(provider)
        access_token = authorization.access_token if authorization is not None else credential
        if not access_token:
            raise ServiceError("invalid_credential")
        with self.store.transaction() as tx:
            self._access(tx, context, "sync.authorize")
        provider_error: ProviderError | None = None
        try:
            self._ensure_account_source_enabled(provider)
            external_account_id = await connector.verify_credential(access_token)
        except ProviderError as error:
            provider_error = error
            external_account_id = ""
        if not external_account_id and provider_error is None:
            provider_error = ProviderError("unauthorized")
        if provider_error is not None:
            with self.store.transaction() as tx:
                self._access(tx, context, "sync.authorize")
                replay = self._replay_completed_binding(
                    tx,
                    context,
                    provider=provider,
                    request_key=request_key,
                )
            if replay is not None:
                return replay
            error_code = {
                "unauthorized": "provider_unauthorized",
                "rate_limited": "provider_rate_limited",
                "timeout": "provider_timeout",
                "not_found": "provider_not_found",
                "invalid_response": "provider_invalid_response",
                "unsupported": "unsupported/provider_capability_unavailable",
                "source_disabled": "provider_disabled",
            }.get(provider_error.kind, "provider_unavailable")
            raise ServiceError(error_code) from None
        binding_id = str(uuid4())
        now = utc_now().isoformat()
        pending = self._pending_credential(
            provider, access_token, external_account_id, authorization
        )
        profile = await self._connector_profile(connector, access_token)
        arguments = {"provider": provider, "external_account_id": external_account_id}
        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.authorize")
            replay_result = begin_idempotent_write(
                tx,
                context,
                action="account.binding.create",
                request_key=request_key,
                arguments=arguments,
            )
            if replay_result is not None:
                replay_binding_id = replay_result.get("binding_id")
                if not isinstance(replay_binding_id, str):
                    raise ServiceError("invalid_idempotency_result")
                row = self._binding(tx, context, replay_binding_id)
                if (
                    row["provider"] != provider
                    or row.get("external_account_id") != external_account_id
                ):
                    raise ServiceError("invalid_idempotency_result")
                try:
                    _, stored = self._stored_credential(row)
                except ServiceError:
                    stored = None
                return _binding_view(row, credential=stored)
            credential_ref = None
            if self.credentials is not None:
                credential_ref = self.credentials.save(None, pending, executor=tx)
            try:
                tx.create_active_binding(
                    binding_id,
                    context.tenant_id,
                    owner,
                    provider,
                    external_account_id,
                    list(connector.descriptor().account_scopes),
                    now,
                    credential_ref=credential_ref,
                    profile_json=dict(profile) if profile is not None else None,
                )
            except Exception as error:
                if "unique" in str(error).lower() or "duplicate" in str(error).lower():
                    raise ServiceError("duplicate_binding") from error
                raise
            row = tx.get_binding(binding_id)
            if row is None:
                raise ServiceError("not_found")
            finish_idempotent_write(
                tx,
                context,
                action="account.binding.create",
                request_key=request_key,
                arguments=arguments,
                result={"binding_id": binding_id},
            )
            return _binding_view(row, credential=pending)

    async def list_bindings(self, context: ServiceRequestContext) -> tuple[BindingView, ...]:
        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.read")
            rows = tx.list_bindings(context.tenant_id, owner)
        views: list[BindingView] = []
        for row in rows:
            try:
                _, stored = self._stored_credential(row)
                views.append(_binding_view(row, credential=stored))
            except ServiceError:
                views.append(_binding_view(row, credential_error=True))
        return tuple(views)

    async def revoke_binding(
        self,
        context: ServiceRequestContext,
        binding_id: str,
        *,
        request_key: str,
    ) -> BindingView:
        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.authorize")
            binding = self._binding(tx, context, binding_id)
            self._lock_account_scope(tx, context.tenant_id, owner, str(binding["provider"]))
            binding = self._binding(tx, context, binding_id)
            return self._revoke_binding_in_transaction(
                tx,
                context,
                binding_id=binding_id,
                request_key=request_key,
                binding=binding,
            )

    def _revoke_binding_in_transaction(
        self,
        tx: Any,
        context: ServiceRequestContext,
        *,
        binding_id: str,
        request_key: str,
        binding: Mapping[str, Any] | None = None,
    ) -> BindingView:
        arguments = {"binding_id": binding_id}
        replay = begin_idempotent_write(
            tx,
            context,
            action="account.binding.revoke",
            request_key=request_key,
            arguments=arguments,
        )
        if replay is not None:
            replay_binding_id = replay.get("binding_id")
            if replay_binding_id != binding_id:
                raise ServiceError("invalid_idempotency_result")
            row = self._binding(tx, context, binding_id)
            return _binding_view(row)
        current = binding if binding is not None else self._binding(tx, context, binding_id)
        if current["status"] != "revoked":
            tx.revoke_binding(binding_id, utc_now().isoformat())
        credential_ref = current.get("credential_ref")
        if self.credentials is not None and isinstance(credential_ref, str) and credential_ref:
            with suppress(ServiceError):
                self.credentials.delete(credential_ref, executor=tx)
            tx.clear_binding_credential(binding_id, utc_now().isoformat())
        row = tx.get_binding(binding_id)
        if row is None:
            raise ServiceError("not_found")
        finish_idempotent_write(
            tx,
            context,
            action="account.binding.revoke",
            request_key=request_key,
            arguments=arguments,
            result={"binding_id": binding_id},
        )
        return _binding_view(row)

    @staticmethod
    def _lock_account_scope(
        tx: Any,
        tenant_id: str,
        owner_id: str,
        provider: str,
    ) -> None:
        lock = getattr(tx, "lock_account_scope", None)
        if callable(lock):
            lock(tenant_id, owner_id, provider)

    async def connect_account(
        self,
        context: ServiceRequestContext,
        *,
        provider: str,
        request_key: str,
        access_token: str,
    ) -> BindingView:
        """Validate a pasted token and bind (or re-bind in place) the account.

        The previous credential is only replaced after the new token has been
        verified upstream, so a rejected token never overwrites a working one.
        Re-authorizing keeps the existing ``binding_id``.
        """

        if not access_token:
            raise ServiceError("invalid_credential")
        # Bind the ledger fingerprint to the submitted credential without storing
        # it in plaintext. Reusing one Idempotency-Key with a different token is
        # a different business intent and must conflict, not replay silently.
        credential_fingerprint = hashlib.sha256(access_token.encode("utf-8")).hexdigest()
        arguments = {"provider": provider, "credential_fingerprint": credential_fingerprint}
        # Identity authorization and the durable intent are both local checks.
        # A completed identical request is replayed before the read-only
        # upstream token verification, so losing the first response cannot
        # turn an already-persisted binding into a misleading provider error.
        with self.store.transaction() as tx:
            self._access(tx, context, "sync.authorize")
            replay_result = completed_idempotent_write(
                tx,
                context,
                action="account.binding.connect",
                request_key=request_key,
                arguments=arguments,
            )
            if replay_result is not None:
                return self._completed_connect_view(tx, context, provider, replay_result)
        connector = self._connector(provider)
        try:
            external_account_id, profile = await self._connector_identity(connector, access_token)
        except ServiceError:
            # A concurrent identical request may have completed while this
            # read-only verification was failing upstream. Prefer its durable
            # success over a now-stale provider error; otherwise surface the
            # original error and leave the key unclaimed for a later retry.
            with self.store.transaction() as tx:
                self._access(tx, context, "sync.authorize")
                replay_result = completed_idempotent_write(
                    tx,
                    context,
                    action="account.binding.connect",
                    request_key=request_key,
                    arguments=arguments,
                )
                if replay_result is not None:
                    return self._completed_connect_view(tx, context, provider, replay_result)
            raise
        scopes = list(connector.descriptor().account_scopes)
        credential = AccountCredential(
            provider=provider,
            access_token=access_token,
            token_type="bearer",
            scopes=tuple(scopes),
            external_account_id=external_account_id,
            obtained_at=utc_now().isoformat(),
        )
        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.authorize")
            self._lock_account_scope(tx, context.tenant_id, owner, provider)
            replay_result = begin_idempotent_write(
                tx,
                context,
                action="account.binding.connect",
                request_key=request_key,
                arguments=arguments,
            )
            if replay_result is not None:
                return self._completed_connect_view(tx, context, provider, replay_result)
            now = utc_now().isoformat()
            existing = tx.get_current_binding(context.tenant_id, owner, provider)
            if existing is not None:
                binding_id = str(existing["binding_id"])
                credential_ref = existing.get("credential_ref")
                ref = credential_ref if isinstance(credential_ref, str) else None
                if self.credentials is not None:
                    ref = self.credentials.save(ref or None, credential, executor=tx)
                row = tx.reconnect_binding(
                    binding_id,
                    external_account_id=external_account_id,
                    credential_ref=ref,
                    granted_scopes=scopes,
                    profile_json=dict(profile) if profile is not None else None,
                    now=now,
                )
                if row is None:
                    raise ServiceError("conflict")
            else:
                binding_id = str(uuid4())
                ref = None
                if self.credentials is not None:
                    ref = self.credentials.save(None, credential, executor=tx)
                tx.create_active_binding(
                    binding_id,
                    context.tenant_id,
                    owner,
                    provider,
                    external_account_id,
                    scopes,
                    now,
                    credential_ref=ref,
                    profile_json=dict(profile) if profile is not None else None,
                )
                row = tx.get_binding(binding_id)
                if row is None:  # pragma: no cover - defensive
                    raise ServiceError("not_found")
            finish_idempotent_write(
                tx,
                context,
                action="account.binding.connect",
                request_key=request_key,
                arguments=arguments,
                result={"binding_id": binding_id},
            )
            return _binding_view(row, credential=credential)

    def _completed_connect_view(
        self,
        tx: Any,
        context: ServiceRequestContext,
        provider: str,
        replay_result: Mapping[str, Any],
    ) -> BindingView:
        replay_binding_id = replay_result.get("binding_id")
        if not isinstance(replay_binding_id, str):
            raise ServiceError("invalid_idempotency_result")
        row = self._binding(tx, context, replay_binding_id)
        if row["provider"] != provider:
            raise ServiceError("invalid_idempotency_result")
        try:
            _, stored = self._stored_credential(row)
        except ServiceError:
            stored = None
        return _binding_view(row, credential=stored)

    async def _connector_identity(
        self,
        connector: AccountConnectorPort,
        access_token: str,
    ) -> tuple[str, Mapping[str, str | None] | None]:
        """Verify a token upstream and return (account id, optional profile)."""

        try:
            self._ensure_account_source_enabled(connector.descriptor().provider)
            external_account_id = await connector.verify_credential(access_token)
            profile: Mapping[str, str | None] | None = None
            reader = getattr(connector, "read_identity", None)
            if callable(reader):
                self._ensure_account_source_enabled(connector.descriptor().provider)
                identity = await reader(access_token)
                profile_builder = getattr(identity, "profile", None)
                profile = profile_builder() if callable(profile_builder) else None
        except ProviderError as error:
            raise ServiceError(
                {
                    "unauthorized": "invalid_credential",
                    "rate_limited": "provider_rate_limited",
                    "timeout": "provider_timeout",
                    "not_found": "provider_not_found",
                    "invalid_response": "provider_invalid_response",
                    "unsupported": "unsupported/provider_capability_unavailable",
                    "source_disabled": "provider_disabled",
                }.get(error.kind, "provider_unavailable")
            ) from None
        except ServiceError:
            raise
        except Exception:
            raise ServiceError("provider_unavailable") from None
        if not isinstance(external_account_id, str) or not external_account_id:
            raise ServiceError("invalid_credential")
        normalized = (
            {key: value for key, value in profile.items() if isinstance(value, str)}
            if isinstance(profile, Mapping)
            else None
        )
        return external_account_id, normalized

    async def _connector_profile(
        self,
        connector: AccountConnectorPort,
        access_token: str,
    ) -> Mapping[str, str | None] | None:
        """Best-effort identity profile; a profile miss never blocks authorization."""

        reader = getattr(connector, "read_identity", None)
        if not callable(reader):
            return None
        self._ensure_account_source_enabled(connector.descriptor().provider)
        try:
            identity = await reader(access_token)
        except Exception:  # noqa: BLE001 - profile is optional metadata
            return None
        builder = getattr(identity, "profile", None)
        profile = builder() if callable(builder) else None
        if not isinstance(profile, Mapping):
            return None
        return {key: value for key, value in profile.items() if isinstance(value, str)}

    async def current_account(
        self, context: ServiceRequestContext, *, provider: str
    ) -> BindingView | None:
        """Return the owner's current (active/expired) binding for a provider."""

        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.read")
            row = tx.get_current_binding(context.tenant_id, owner, provider)
        if row is None:
            return None
        try:
            _, stored = self._stored_credential(row)
            return _binding_view(row, credential=stored)
        except ServiceError:
            return _binding_view(row, credential_error=True)

    async def mark_reauth_required(
        self, context: ServiceRequestContext, *, provider: str
    ) -> BindingView | None:
        """Flag the current binding as expired after an upstream ``unauthorized``."""

        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.authorize")
            row = tx.get_current_binding(context.tenant_id, owner, provider)
            if row is None or str(row["status"]) == "revoked":
                return None
            tx.mark_binding_reauth_required(str(row["binding_id"]), utc_now().isoformat())
            row = tx.get_binding(str(row["binding_id"]))
        if row is None:  # pragma: no cover - defensive
            return None
        return _binding_view(row)

    async def disconnect_account(
        self, context: ServiceRequestContext, *, provider: str, request_key: str
    ) -> BindingView | None:
        """Revoke the owner's current binding for a provider; local data is kept."""

        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.authorize")
            self._lock_account_scope(tx, context.tenant_id, owner, provider)
            # A disconnect is identified by the binding it targeted (or by
            # "no binding was current"). Look up a completed operation before
            # reading today's binding: a delayed retry must neither revoke a
            # binding created afterwards nor treat an already completed revoke
            # as a different request merely because it is no longer current.
            prior_result = existing_idempotent_write(
                tx,
                context,
                action="account.binding.revoke",
                request_key=request_key,
            )
            if prior_result is not None:
                original_binding_id = prior_result.get("binding_id")
                if original_binding_id is None:
                    if prior_result.get("provider") != provider:
                        raise ServiceError("request_key_reused")
                    return None
                if not isinstance(original_binding_id, str):
                    raise ServiceError("invalid_idempotency_result")
                original_row = self._binding(tx, context, original_binding_id)
                if original_row["provider"] != provider:
                    raise ServiceError("request_key_reused")
                current = tx.get_current_binding(context.tenant_id, owner, provider)
                if current is None:
                    return _binding_view(original_row)
                if str(current["binding_id"]) != original_binding_id:
                    raise ServiceError("request_key_reused")
                return _binding_view(current)
            row = tx.get_current_binding(context.tenant_id, owner, provider)
            if row is None:
                arguments = {"provider": provider, "binding_id": None}
                replay = begin_idempotent_write(
                    tx,
                    context,
                    action="account.binding.revoke",
                    request_key=request_key,
                    arguments=arguments,
                )
                if replay is not None:
                    if replay.get("binding_id") is not None or replay.get("provider") != provider:
                        raise ServiceError("invalid_idempotency_result")
                    return None
                finish_idempotent_write(
                    tx,
                    context,
                    action="account.binding.revoke",
                    request_key=request_key,
                    arguments=arguments,
                    result={"provider": provider, "binding_id": None},
                )
                return None
            return self._revoke_binding_in_transaction(
                tx,
                context,
                binding_id=str(row["binding_id"]),
                request_key=request_key,
                binding=row,
            )

    async def access_token_for(
        self, context: ServiceRequestContext, *, provider: str
    ) -> str | None:
        """Return the current binding's access token, refreshing it if possible."""

        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.read")
            row = tx.get_current_binding(context.tenant_id, owner, provider)
        if row is None:
            return None
        try:
            return await self._resolve_access_token(context, str(row["binding_id"]), row)
        except ServiceError:
            return None

    async def create_remote_snapshot(
        self,
        context: ServiceRequestContext,
        *,
        binding_id: str,
        credential: str | None = None,
        request_key: str,
    ) -> RemoteSnapshot:
        if credential is not None and not credential:
            raise ServiceError("invalid_credential")
        if not isinstance(request_key, str) or not 1 <= len(request_key) <= 128:
            raise ServiceError("invalid_request_key")
        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.read")
            binding = self._binding(tx, context, binding_id)
            if binding["status"] != "active":
                raise ServiceError("binding_not_active")
            provider = str(binding["provider"])
            external_account_id = binding.get("external_account_id")
            if not isinstance(external_account_id, str) or not external_account_id:
                raise ServiceError("binding_invalid")
            request_digest = _digest(
                {
                    "action": "account.snapshot.create",
                    "binding_id": binding_id,
                    "provider": provider,
                    "external_account_id": external_account_id,
                    "request_key": request_key,
                }
            )
            run = tx.get_sync_run_by_key(context.tenant_id, owner, binding_id, request_key)
            if run is None:
                prior = tx.get_remote_snapshot_by_key(binding_id, request_key)
                if prior is not None:
                    return self._snapshot_view(tx, prior)
            elif str(run["request_digest"]) != request_digest:
                raise ServiceError("request_key_reused")
            elif str(run["status"]) in TERMINAL_RUN_STATUSES and run.get("snapshot_id") is not None:
                stored = tx.get_remote_snapshot(str(run["snapshot_id"]))
                if stored is not None:
                    return self._snapshot_view(tx, stored)
        self._ensure_account_source_enabled(provider)
        connector = self._connector(provider)
        descriptor = connector.descriptor()
        if "read:collection" not in descriptor.account_scopes:
            raise ServiceError("unsupported/provider_capability_unavailable")
        access_token = credential
        if access_token is None:
            access_token = await self._resolve_access_token(context, binding_id, binding)

        mapping_version = SNAPSHOT_MAPPING_VERSION
        if run is None:
            run_id = str(uuid4())
            snapshot_id = str(uuid4())
            cursor: str | None = None
            page_count = 0
            entry_count = 0
            phase = "fetching"
            completeness = "complete"
            now = utc_now().isoformat()
            staging_snapshot = {
                "snapshot_id": snapshot_id,
                "tenant_id": context.tenant_id,
                "owner_id": owner,
                "binding_id": binding_id,
                "provider": provider,
                "external_account_id": external_account_id,
                "request_key": request_key,
                "content_digest": _digest(
                    {
                        "provider": provider,
                        "external_account_id": external_account_id,
                        "completeness": "partial",
                        "mapping_version": mapping_version,
                        "items": [],
                    }
                ),
                "completeness": "partial",
                "mapping_version": mapping_version,
                "remote_cursor": None,
                "entry_count": 0,
                "observed_at": now,
            }
            run_row = {
                "run_id": run_id,
                "tenant_id": context.tenant_id,
                "owner_id": owner,
                "binding_id": binding_id,
                "request_key": request_key,
                "status": "running",
                "phase": "fetching",
                "cursor": None,
                "page_count": 0,
                "entry_count": 0,
                "completeness": None,
                "snapshot_id": snapshot_id,
                "error_code": None,
                "request_digest": request_digest,
                "created_at": now,
                "updated_at": now,
                "completed_at": None,
            }
            with self.store.transaction() as tx:
                self._access(tx, context, "sync.read")
                self._binding(tx, context, binding_id)
                tx.insert_remote_snapshot(staging_snapshot)
                tx.create_sync_run(run_row)
                stored_run = tx.get_sync_run_by_key(
                    context.tenant_id, owner, binding_id, request_key
                )
                if stored_run is None:
                    raise ServiceError("snapshot_persistence_failed")
                if str(stored_run["run_id"]) != run_id:
                    if (
                        str(stored_run["status"]) in TERMINAL_RUN_STATUSES
                        and stored_run.get("snapshot_id") is not None
                    ):
                        stored = tx.get_remote_snapshot(str(stored_run["snapshot_id"]))
                        if stored is not None:
                            return self._snapshot_view(tx, stored)
                    raise ServiceError("request_in_progress")
        else:
            run_id = str(run["run_id"])
            if run.get("snapshot_id") is None:
                raise ServiceError("snapshot_persistence_failed")
            snapshot_id = str(run["snapshot_id"])
            cursor = run.get("cursor")
            page_count = int(run["page_count"])
            entry_count = int(run["entry_count"])
            phase = str(run.get("phase") or "fetching")
            completeness = str(run.get("completeness") or "complete")
            if str(run["status"]) == "failed":
                with self.store.transaction() as tx:
                    self._access(tx, context, "sync.read")
                    tx.mark_sync_run_running(run_id, utc_now().isoformat())

        verification_stopped = False
        try:
            self._ensure_account_source_enabled(provider)
            verified_account_id = await connector.verify_credential(access_token)
        except ProviderError as error:
            if error.kind == "source_disabled":
                verification_stopped = True
                verified_account_id = None
                completeness = "partial"
            else:
                error_code = _provider_error_code(error.kind)
                await self._fail_sync_run(context, run_id, error_code)
                raise ServiceError(error_code) from None
        except ServiceError as error:
            if error.code == "provider_disabled":
                verification_stopped = True
                verified_account_id = None
                completeness = "partial"
            else:
                raise
        except Exception:
            await self._fail_sync_run(context, run_id, "provider_unavailable")
            raise ServiceError("provider_unavailable") from None
        if verified_account_id is not None and verified_account_id != external_account_id:
            await self._fail_sync_run(context, run_id, "provider_unauthorized")
            raise ServiceError("provider_unauthorized")

        with self.store.transaction() as tx:
            self._access(tx, context, "sync.read")
            staged_rows = tx.list_remote_snapshot_items(snapshot_id)
        staged_keys = {
            (str(row["provider"]), str(row["entity_type"]), str(row["external_id"]))
            for row in staged_rows
        }
        entry_count = len(staged_keys)
        seen_cursors: set[str] = set()
        pages_this_call = 0
        try:
            while phase == "fetching" and not verification_stopped:
                if pages_this_call >= MAX_PAGES:
                    # Budget is per call: the persisted cursor/page_count stays
                    # resumable, so a later call with the same request key can
                    # keep advancing instead of being pinned at the cap forever.
                    break
                try:
                    self._ensure_account_source_enabled(provider)
                except ServiceError as error:
                    if error.code == "provider_disabled":
                        completeness = "partial"
                        break
                    raise
                try:
                    page = await connector.read_collection_page(
                        CollectionPageRequest(
                            binding_id,
                            access_token,
                            external_account_id,
                            cursor,
                            PAGE_LIMIT,
                            verified_account_id=verified_account_id,
                        )
                    )
                except ProviderError as error:
                    if error.kind == "source_disabled":
                        completeness = "partial"
                        break
                    raise
                if page.completeness not in {"complete", "partial"}:
                    raise ServiceError("provider_invalid_response")
                if len(page.entries) > PAGE_LIMIT:
                    raise ServiceError("provider_invalid_response")
                if page.completeness == "partial":
                    completeness = "partial"
                page_observed_at = utc_now().isoformat()
                new_items: list[dict[str, Any]] = []
                page_keys: set[tuple[str, str, str]] = set()
                for item in page.entries:
                    if (
                        item.ref.provider != provider
                        or not item.ref.entity_type
                        or not item.ref.external_id
                    ):
                        raise ServiceError("provider_invalid_response")
                    key = (item.ref.provider, item.ref.entity_type, item.ref.external_id)
                    if key in page_keys:
                        raise ServiceError("provider_invalid_response")
                    if key in staged_keys:
                        # Persisted by an earlier page of this run or by a
                        # concurrent worker: the identity already carries the
                        # row, so re-appending it cannot change the snapshot.
                        continue
                    page_keys.add(key)
                    fields = _normalized_remote_fields(item.fields, descriptor.readable_fields)
                    staged_keys.add(key)
                    if item.deleted:
                        continue
                    canonical = {
                        "provider": item.ref.provider,
                        "entity_type": item.ref.entity_type,
                        "external_id": item.ref.external_id,
                        "fields": dict(fields),
                        "remote_version": item.remote_version,
                    }
                    new_items.append(
                        {
                            "snapshot_item_id": str(uuid4()),
                            "snapshot_id": snapshot_id,
                            "provider": item.ref.provider,
                            "entity_type": item.ref.entity_type,
                            "external_id": item.ref.external_id,
                            "resolved_media_id": None,
                            "remote_title": _normalized_collection_text(item.title, max_length=512),
                            "remote_media_type": _normalized_collection_text(
                                item.media_type, max_length=32
                            ),
                            "remote_fields": canonical["fields"],
                            "remote_item_digest": _digest(canonical),
                            "remote_version": item.remote_version,
                            "observed_at": page_observed_at,
                        }
                    )
                next_cursor = page.next_cursor
                if next_cursor is not None and next_cursor in seen_cursors:
                    raise ServiceError("provider_invalid_response")
                if next_cursor is not None:
                    seen_cursors.add(next_cursor)
                with self.store.transaction() as tx:
                    self._access(tx, context, "sync.read")
                    if new_items:
                        tx.append_remote_snapshot_items(snapshot_id, new_items)
                    entry_count += len(new_items)
                    tx.update_remote_snapshot_staging(
                        snapshot_id, entry_count=entry_count, remote_cursor=next_cursor
                    )
                    tx.update_sync_run_progress(
                        run_id,
                        cursor=next_cursor,
                        page_count=page_count + 1,
                        entry_count=entry_count,
                        now=page_observed_at,
                    )
                    if next_cursor is None:
                        tx.set_sync_run_phase(
                            run_id,
                            phase="resolving",
                            completeness=completeness,
                            now=page_observed_at,
                        )
                page_count += 1
                pages_this_call += 1
                if next_cursor is None:
                    cursor = None
                    phase = "resolving"
                    break
                if next_cursor == cursor:
                    raise ServiceError("provider_invalid_response")
                cursor = next_cursor
        except ServiceError as error:
            await self._fail_sync_run(context, run_id, error.code)
            raise
        except ProviderError as error:
            error_code = _provider_error_code(error.kind)
            await self._fail_sync_run(context, run_id, error_code)
            raise ServiceError(error_code) from None
        except Exception:
            await self._fail_sync_run(context, run_id, "provider_unavailable")
            raise ServiceError("provider_unavailable") from None

        if phase == "fetching":
            with self.store.transaction() as tx:
                self._access(tx, context, "sync.read")
                stored = tx.get_remote_snapshot(snapshot_id)
                if stored is None:
                    raise ServiceError("snapshot_persistence_failed")
                return self._snapshot_view(tx, stored)

        try:
            with self.store.transaction() as tx:
                self._access(tx, context, "sync.read")
                binding = self._binding(tx, context, binding_id)
                if binding["status"] != "active":
                    raise ServiceError("binding_not_active")
                rows = tx.list_remote_snapshot_items(snapshot_id)
                entry_count = len(rows)
                for row in rows:
                    mapping = tx.find_by_external_ref(
                        provider, str(row["entity_type"]), str(row["external_id"])
                    )
                    resolved_media_id = str(mapping["media_id"]) if mapping is not None else None
                    if row.get("resolved_media_id") != resolved_media_id:
                        tx.update_remote_snapshot_item_resolution(
                            str(row["snapshot_item_id"]), resolved_media_id
                        )
                canonical_items = sorted(
                    (
                        {
                            "provider": str(row["provider"]),
                            "entity_type": str(row["entity_type"]),
                            "external_id": str(row["external_id"]),
                            "fields": dict(row["remote_fields"]),
                            "remote_version": row.get("remote_version"),
                        }
                        for row in rows
                    ),
                    key=lambda item: (
                        item["provider"],
                        item["entity_type"],
                        item["external_id"],
                    ),
                )
                content_digest = _digest(
                    {
                        "provider": provider,
                        "external_account_id": external_account_id,
                        "completeness": completeness,
                        "mapping_version": mapping_version,
                        "items": canonical_items,
                    }
                )
                tx.finalize_remote_snapshot(
                    snapshot_id,
                    content_digest=content_digest,
                    completeness=completeness,
                    entry_count=entry_count,
                    remote_cursor=None if completeness == "complete" else cursor,
                )
                completed = tx.complete_sync_run(
                    run_id,
                    status="completed" if completeness == "complete" else "partial",
                    phase="snapshot_created",
                    completeness=completeness,
                    snapshot_id=snapshot_id,
                    now=utc_now().isoformat(),
                )
                if completed != 1:
                    # A concurrent call already finalized this run. Never
                    # overwrite a terminal run, and let the caller re-read it
                    # through the same request key.
                    raise ServiceError("request_in_progress")
                stored = tx.get_remote_snapshot(snapshot_id)
                if stored is None:
                    raise ServiceError("snapshot_persistence_failed")
                return self._snapshot_view(tx, stored)
        except ServiceError as error:
            await self._fail_sync_run(context, run_id, error.code)
            raise

    async def _fail_sync_run(
        self,
        context: ServiceRequestContext,
        run_id: str | None,
        error_code: str,
    ) -> None:
        if run_id is None:
            return
        with self.store.transaction() as tx:
            self._access(tx, context, "sync.read")
            tx.fail_sync_run(run_id, error_code=error_code, now=utc_now().isoformat())

    async def get_remote_snapshot(
        self, context: ServiceRequestContext, snapshot_id: str
    ) -> RemoteSnapshot:
        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.read")
            snapshot = tx.get_remote_snapshot(snapshot_id)
            if (
                snapshot is None
                or snapshot["tenant_id"] != context.tenant_id
                or str(snapshot["owner_id"]) != owner
            ):
                raise ServiceError("not_found")
            binding = self._binding(tx, context, str(snapshot["binding_id"]))
            if binding["status"] != "active":
                raise ServiceError("binding_not_active")
            return self._snapshot_view(tx, snapshot)

    @staticmethod
    def _snapshot_view(tx: Any, row: dict[str, Any]) -> RemoteSnapshot:
        items = tuple(
            _snapshot_item_view(item)
            for item in tx.list_remote_snapshot_items(str(row["snapshot_id"]))
        )
        return RemoteSnapshot(
            str(row["snapshot_id"]),
            str(row["binding_id"]),
            str(row["provider"]),
            str(row["external_account_id"]),
            _iso(row["observed_at"]),
            str(row["content_digest"]),
            str(row["completeness"]),
            str(row["mapping_version"]),
            row.get("remote_cursor"),
            int(row["entry_count"]),
            items,
        )

    async def update_preferences(self, *args: Any, **kwargs: Any) -> None:
        raise ServiceError("unsupported/retired_operation")

    async def import_collection(self, *args: Any, **kwargs: Any) -> None:
        raise ServiceError("unsupported/retired_operation")

    async def plan_sync(self, *args: Any, **kwargs: Any) -> None:
        raise ServiceError("unsupported/retired_operation")

    async def apply_remote_changes(self, *args: Any, **kwargs: Any) -> None:
        raise ServiceError("unsupported/retired_operation")

    async def resolve_conflict(self, *args: Any, **kwargs: Any) -> None:
        raise ServiceError("unsupported/retired_operation")

    async def push_fields(self, *args: Any, **kwargs: Any) -> None:
        raise ServiceError("unsupported/retired_operation")

    async def query_operation(self, *args: Any, **kwargs: Any) -> None:
        raise ServiceError("unsupported/retired_operation")
