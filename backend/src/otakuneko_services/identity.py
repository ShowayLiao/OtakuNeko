from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any
from uuid import uuid4

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError

from otakuneko_services.context import check_context_access, require_scope
from otakuneko_services.contracts import (
    USER_SCOPES,
    AuthenticatedPrincipal,
    DelegationGrant,
    ExternalIdentityAssertion,
    ServiceError,
    ServiceRequestContext,
    User,
    utc_now,
)
from otakuneko_services.ports import ExternalIdentityVerifier, RepositorySet

_USERNAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{1,30}[A-Za-z0-9]")
_PASSWORD_MIN_LENGTH = 8
_PASSWORD_MAX_LENGTH = 128
_PASSWORD_MAX_BYTES = 128
_SLIDING_REFRESH_INTERVAL = timedelta(hours=1)
_DEPLOYMENT_MODES = frozenset({"local_single_user", "server_multi_user"})
_PASSWORD_HASHER = PasswordHasher(
    time_cost=2,
    memory_cost=19456,
    parallelism=1,
    type=Type.ID,
)


@lru_cache(maxsize=1)
def _dummy_password_hash() -> str:
    return _PASSWORD_HASHER.hash("otakuneko-dummy-password-not-a-credential")


def _hash_password(password: str) -> str:
    return _PASSWORD_HASHER.hash(password)


def _verify_password(password_hash: str, password: str) -> bool:
    try:
        return _PASSWORD_HASHER.verify(password_hash, password)
    except (VerificationError, ValueError, TypeError):
        return False


def _hash_recovery_code(recovery_code: str) -> str:
    return hashlib.sha256(recovery_code.encode("utf-8")).hexdigest()


def _validate_username(username: object) -> tuple[str, str]:
    if not isinstance(username, str):
        raise ServiceError("invalid_username")
    trimmed = username.strip()
    if _USERNAME_PATTERN.fullmatch(trimmed) is None:
        raise ServiceError("invalid_username")
    return trimmed, trimmed.lower()


def _validate_password(password: object) -> str:
    if not isinstance(password, str):
        raise ServiceError("invalid_password")
    if not _PASSWORD_MIN_LENGTH <= len(password) <= _PASSWORD_MAX_LENGTH:
        raise ServiceError("invalid_password")
    try:
        encoded = password.encode("utf-8")
    except UnicodeEncodeError:
        raise ServiceError("invalid_password") from None
    if len(encoded) > _PASSWORD_MAX_BYTES:
        raise ServiceError("invalid_password")
    return password


def _validate_display_name(display_name: object | None, default: str) -> str:
    if display_name is None:
        return default
    if not isinstance(display_name, str):
        raise ServiceError("invalid_display_name")
    if not display_name.strip() or len(display_name) > 128:
        raise ServiceError("invalid_display_name")
    return display_name.strip()


def _is_unique_violation(exc: BaseException) -> bool:
    if getattr(exc, "sqlstate", None) == "23505":
        return True
    message = str(exc).lower()
    return "unique constraint" in message or "duplicate key" in message


def _instant(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.astimezone(UTC)


def _user(row: dict[str, object]) -> User:
    return User(
        str(row["user_id"]), str(row["tenant_id"]), str(row["display_name"]), str(row["status"])
    )


def _absolute_expiry(session: dict[str, Any]) -> datetime:
    value = session.get("absolute_expires_at")
    return _instant(value if value is not None else session["expires_at"])


class IdentityService:
    """Identity lifecycle; OAuth protocol validation remains in the configured Auth adapter."""

    def __init__(
        self,
        repositories: RepositorySet,
        *,
        trusted_issuers: set[str] | frozenset[str] = frozenset(),
        trusted_system_principals: set[str] | frozenset[str] = frozenset(),
        identity_verifier: ExternalIdentityVerifier | None = None,
        local_setup_secret: str | None = None,
        allow_remote_registration: bool = False,
        session_lifetime: timedelta = timedelta(hours=12),
        deployment_mode: str = "local_single_user",
        sliding_ttl: timedelta = timedelta(days=7),
        absolute_ttl: timedelta = timedelta(days=30),
        failed_login_limit: int = 5,
        login_lock_seconds: int = 300,
        legal_terms_version: str | None = None,
        legal_privacy_version: str | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if deployment_mode not in _DEPLOYMENT_MODES:
            raise ValueError("unsupported deployment mode")
        if failed_login_limit < 1 or login_lock_seconds < 1:
            raise ValueError("login throttling values must be positive")
        self.repositories = repositories
        self.trusted_issuers = frozenset(trusted_issuers)
        self.local_setup_secret = local_setup_secret
        self.allow_remote_registration = allow_remote_registration
        self.session_lifetime = session_lifetime
        self.trusted_system_principals = frozenset(trusted_system_principals)
        self.identity_verifier = identity_verifier
        self.deployment_mode = deployment_mode
        self.sliding_ttl = sliding_ttl
        self.absolute_ttl = absolute_ttl
        self.failed_login_limit = failed_login_limit
        self.login_lock_seconds = login_lock_seconds
        self.legal_terms_version = legal_terms_version
        self.legal_privacy_version = legal_privacy_version
        self._clock = now or utc_now

    def validate_legal_consent(
        self,
        *,
        accepted: object,
        terms_version: object,
        privacy_version: object,
    ) -> tuple[str, str]:
        """Validate explicit Cloud legal agreement consent and current versions."""
        if accepted is not True:
            raise ServiceError("legal_consent_required")
        if (
            not isinstance(terms_version, str)
            or not terms_version.strip()
            or not isinstance(privacy_version, str)
            or not privacy_version.strip()
        ):
            raise ServiceError("legal_consent_required")
        if (
            self.legal_terms_version is None
            or self.legal_privacy_version is None
            or terms_version != self.legal_terms_version
            or privacy_version != self.legal_privacy_version
        ):
            raise ServiceError("legal_version_outdated")
        return terms_version, privacy_version

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def _server_mode(self) -> bool:
        return self.deployment_mode == "server_multi_user"

    def initialize_local_owner(self, setup_secret: str, *, display_name: str) -> User:
        if self._server_mode():
            raise ServiceError("local_auth_disabled")
        if self.local_setup_secret is None or not hmac.compare_digest(
            setup_secret, self.local_setup_secret
        ):
            raise ServiceError("authentication_required")
        if not display_name.strip() or len(display_name) > 128:
            raise ServiceError("invalid_display_name")
        now = self._now().isoformat()
        user_id = str(uuid4())
        tenant_id = str(uuid4())
        with self.repositories.transaction() as tx:
            if tx.get_local_owner() is not None:
                raise ServiceError("setup_already_completed")
            tx.create_local_owner(user_id, tenant_id, display_name.strip(), now)
        return User(user_id, tenant_id, display_name.strip())

    def get_local_owner(self) -> User:
        with self.repositories.transaction() as tx:
            row = tx.get_local_owner()
        if row is None:
            raise ServiceError("local_owner_not_initialized")
        return _user(row)

    def register_external_user(
        self,
        credential: str,
        *,
        tenant_id: str,
        display_name: str,
    ) -> User:
        if not self.allow_remote_registration:
            raise ServiceError("registration_disabled")
        assertion = self._verify_external_credential(credential)
        if not display_name.strip() or len(display_name) > 128:
            raise ServiceError("invalid_display_name")
        existing = self._find_external_identity(assertion.issuer, assertion.stable_subject)
        if existing is not None:
            raise ServiceError("external_identity_in_use")
        user_id = str(uuid4())
        now = self._now().isoformat()
        with self.repositories.transaction() as tx:
            tx.create_user(user_id, tenant_id, display_name.strip(), now)
            try:
                tx.create_external_identity(
                    str(uuid4()), user_id, assertion.issuer, assertion.stable_subject, now
                )
            except Exception as exc:
                if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                    raise ServiceError("external_identity_in_use") from exc
                raise
        return User(user_id, tenant_id, display_name.strip())

    def login_with_username(self, username: str, password: str) -> None:
        del username, password
        if self._server_mode():
            raise ServiceError("local_auth_disabled")
        raise ServiceError("authentication_required")

    def register_with_password(
        self,
        username: str,
        password: str,
        display_name: str | None = None,
        *,
        legal_consent: tuple[str, str] | None = None,
    ) -> tuple[User, str, str]:
        if not self.allow_remote_registration:
            raise ServiceError("registration_disabled")
        trimmed_username, normalized_username = _validate_username(username)
        password = _validate_password(password)
        resolved_display_name = _validate_display_name(display_name, trimmed_username)
        password_hash = _hash_password(password)
        recovery_code = secrets.token_urlsafe(24)
        recovery_code_hash = _hash_recovery_code(recovery_code)
        raw_session_token = secrets.token_urlsafe(32)
        token_digest = hashlib.sha256(raw_session_token.encode("utf-8")).hexdigest()
        user_id = str(uuid4())
        tenant_id = str(uuid4())
        credential_id = str(uuid4())
        session_id = str(uuid4())
        consent_id = str(uuid4())
        now = self._now()
        now_iso = now.isoformat()
        try:
            with self.repositories.transaction() as tx:
                tx.create_user(user_id, tenant_id, resolved_display_name, now_iso)
                tx.create_password_credential(
                    credential_id,
                    user_id,
                    trimmed_username,
                    normalized_username,
                    password_hash,
                    recovery_code_hash,
                    now_iso,
                )
                tx.create_auth_session(
                    session_id,
                    user_id,
                    token_digest,
                    "password",
                    now_iso,
                    (now + self.sliding_ttl).isoformat(),
                    absolute_expires_at=(now + self.absolute_ttl).isoformat(),
                    last_seen_at=now_iso,
                )
                if legal_consent is not None:
                    terms_version, privacy_version = legal_consent
                    tx.record_legal_consent(
                        consent_id,
                        user_id,
                        terms_version,
                        privacy_version,
                        now_iso,
                        "register",
                    )
        except Exception as exc:
            if _is_unique_violation(exc):
                raise ServiceError("username_already_taken") from None
            raise
        return (
            User(user_id, tenant_id, resolved_display_name, "active"),
            raw_session_token,
            recovery_code,
        )

    def login_with_password(
        self,
        username: str,
        password: str,
        *,
        legal_consent: tuple[str, str] | None = None,
    ) -> str:
        _, normalized_username = _validate_username(username)
        with self.repositories.transaction() as tx:
            initial = tx.get_password_credential_by_username(normalized_username)
        if initial is None:
            _verify_password(_dummy_password_hash(), password if isinstance(password, str) else "")
            raise ServiceError("invalid_credentials")
        user_id = str(initial["user_id"])
        now = self._now()
        now_iso = now.isoformat()
        rate_limited: int | None = None
        raw_session_token: str | None = None
        session_id = str(uuid4())
        token = secrets.token_urlsafe(32)
        token_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with self.repositories.transaction() as tx:
            tx.lock_user_for_update(user_id)
            credential = tx.get_password_credential_by_user_id(user_id)
            if credential is None:
                _verify_password(
                    _dummy_password_hash(), password if isinstance(password, str) else ""
                )
            elif credential.get("user_status") != "active":
                _verify_password(
                    str(credential["password_hash"]),
                    password if isinstance(password, str) else "",
                )
            else:
                locked_until = credential.get("locked_until")
                if locked_until is not None:
                    locked_at = _instant(locked_until)
                    if locked_at > now:
                        rate_limited = max(1, math.ceil((locked_at - now).total_seconds()))
                if rate_limited is None:
                    valid = isinstance(password, str) and _verify_password(
                        str(credential["password_hash"]), password
                    )
                    if valid:
                        tx.reset_password_login_failures(str(credential["credential_id"]), now_iso)
                        tx.create_auth_session(
                            session_id,
                            user_id,
                            token_digest,
                            "password",
                            now_iso,
                            (now + self.sliding_ttl).isoformat(),
                            absolute_expires_at=(now + self.absolute_ttl).isoformat(),
                            last_seen_at=now_iso,
                        )
                        if legal_consent is not None:
                            terms_version, privacy_version = legal_consent
                            tx.record_legal_consent(
                                str(uuid4()),
                                user_id,
                                terms_version,
                                privacy_version,
                                now_iso,
                                "login",
                            )
                        raw_session_token = token
                    else:
                        attempts = int(credential.get("failed_attempts") or 0) + 1
                        locked_until_value = None
                        if attempts >= self.failed_login_limit:
                            locked_until_value = (
                                now + timedelta(seconds=self.login_lock_seconds)
                            ).isoformat()
                        tx.record_password_login_failure(
                            str(credential["credential_id"]),
                            attempts,
                            locked_until_value,
                            now_iso,
                        )
        if raw_session_token is not None:
            return raw_session_token
        if rate_limited is not None:
            raise ServiceError("rate_limited", retry_after_seconds=rate_limited)
        raise ServiceError("invalid_credentials")

    def change_password(
        self,
        context: ServiceRequestContext,
        current_password: str,
        new_password: str,
    ) -> None:
        if context.principal_kind != "user" or context.session_ref is None:
            raise ServiceError("authentication_required")
        if (
            context.authorization_subject_ref != context.principal_id
            or context.delegation_ref is not None
        ):
            raise ServiceError("permission_denied")
        require_scope(context, "identity.manage")
        new_password = _validate_password(new_password)
        new_password_hash = _hash_password(new_password)
        now = self._now()
        now_iso = now.isoformat()
        with self.repositories.transaction() as tx:
            tx.lock_user_for_update(context.principal_id)
            self._require_session_context(tx, context, now)
            credential = tx.get_password_credential_by_user_id(context.principal_id)
            if credential is None:
                if isinstance(current_password, str):
                    _verify_password(_dummy_password_hash(), current_password)
                raise ServiceError("invalid_credentials")
            if not isinstance(current_password, str) or not _verify_password(
                str(credential["password_hash"]), current_password
            ):
                raise ServiceError("invalid_credentials")
            tx.update_password_hash(str(credential["credential_id"]), new_password_hash, now_iso)
            tx.revoke_other_user_sessions(context.principal_id, str(context.session_ref), now_iso)

    def recover_with_password(self, username: str, recovery_code: str, new_password: str) -> str:
        _, normalized_username = _validate_username(username)
        new_password = _validate_password(new_password)
        if not isinstance(recovery_code, str) or not recovery_code:
            raise ServiceError("invalid_recovery_code")
        with self.repositories.transaction() as tx:
            initial = tx.get_password_credential_by_username(normalized_username)
        if initial is None:
            raise ServiceError("invalid_recovery_code")
        user_id = str(initial["user_id"])
        old_recovery_hash = _hash_recovery_code(recovery_code)
        new_password_hash = _hash_password(new_password)
        new_recovery_code = secrets.token_urlsafe(24)
        new_recovery_hash = _hash_recovery_code(new_recovery_code)
        now = self._now()
        now_iso = now.isoformat()
        with self.repositories.transaction() as tx:
            tx.lock_user_for_update(user_id)
            credential = tx.get_password_credential_by_user_id(user_id)
            if (
                credential is None
                or credential.get("user_status") != "active"
                or credential.get("recovery_code_hash") is None
            ):
                raise ServiceError("invalid_recovery_code")
            stored_hash = str(credential["recovery_code_hash"])
            if not hmac.compare_digest(stored_hash, old_recovery_hash):
                raise ServiceError("invalid_recovery_code")
            consumed = tx.recover_password_credential(
                str(credential["credential_id"]),
                stored_hash,
                new_password_hash,
                new_recovery_hash,
                now_iso,
            )
            if not consumed:
                raise ServiceError("invalid_recovery_code")
            tx.revoke_user_sessions(user_id, now_iso)
        return new_recovery_code

    def logout_all_sessions(self, context: ServiceRequestContext) -> None:
        if context.principal_kind != "user" or context.session_ref is None:
            raise ServiceError("authentication_required")
        if (
            context.authorization_subject_ref != context.principal_id
            or context.delegation_ref is not None
        ):
            raise ServiceError("permission_denied")
        require_scope(context, "identity.read")
        now = self._now()
        with self.repositories.transaction() as tx:
            tx.lock_user_for_update(context.principal_id)
            self._require_session_context(tx, context, now)
            tx.revoke_user_sessions(context.principal_id, now.isoformat())

    def _require_self_cloud_manage(self, context: ServiceRequestContext) -> datetime:
        if not self._server_mode():
            raise ServiceError("not_found")
        if context.principal_kind != "user" or context.session_ref is None:
            raise ServiceError("authentication_required")
        if (
            context.authorization_subject_ref != context.principal_id
            or context.delegation_ref is not None
        ):
            raise ServiceError("permission_denied")
        require_scope(context, "identity.manage")
        return self._now()

    def _check_password_credential(self, tx: Any, user_id: str, current_password: str) -> None:
        credential = tx.get_password_credential_by_user_id(user_id)
        if credential is None:
            if isinstance(current_password, str):
                _verify_password(_dummy_password_hash(), current_password)
            raise ServiceError("invalid_credentials")
        if not isinstance(current_password, str) or not _verify_password(
            str(credential["password_hash"]), current_password
        ):
            raise ServiceError("invalid_credentials")

    def verify_current_password(
        self, context: ServiceRequestContext, current_password: str
    ) -> None:
        """Re-verify the active Cloud user's current password for sensitive actions."""

        now = self._require_self_cloud_manage(context)
        with self.repositories.transaction() as tx:
            tx.lock_user_for_update(context.principal_id)
            self._require_session_context(tx, context, now)
            self._check_password_credential(tx, context.principal_id, current_password)

    def clear_account_data(self, context: ServiceRequestContext) -> None:
        """Erase one Cloud user's business data while preserving identity and preferences.

        Must only be invoked after verifying and consuming a single-use server-issued
        confirmation token bound to this session and action.
        """

        now = self._require_self_cloud_manage(context)
        with self.repositories.transaction() as tx:
            tx.lock_user_for_update(context.principal_id)
            self._require_session_context(tx, context, now)
            tx.clear_user_data(context.tenant_id, context.principal_id)

    def delete_account(self, context: ServiceRequestContext, current_password: str) -> None:
        """Permanently erase a Cloud account after password re-authentication.

        Business rows and the identity are removed in one transaction; the
        trial redemption cid is retained by ON DELETE SET NULL. Attachment
        bytes and Harness stores are cleaned by their owning application
        services after this commit.
        """

        now = self._require_self_cloud_manage(context)
        now_iso = now.isoformat()
        with self.repositories.transaction() as tx:
            tx.lock_user_for_update(context.principal_id)
            self._require_session_context(tx, context, now)
            self._check_password_credential(tx, context.principal_id, current_password)
            if not tx.delete_user_account(context.tenant_id, context.principal_id, now_iso):
                raise ServiceError("authentication_required")

    def delete_account_with_verified_confirmation(self, context: ServiceRequestContext) -> None:
        """Permanently erase a Cloud account after consuming a server confirmation token.

        Callers MUST have already re-verified the user's password via `confirm-action`
        and atomically consumed the single-use `delete_account` confirmation token
        bound to this exact tenant, user, session, and scope_version.
        """

        now = self._require_self_cloud_manage(context)
        now_iso = now.isoformat()
        with self.repositories.transaction() as tx:
            tx.lock_user_for_update(context.principal_id)
            self._require_session_context(tx, context, now)
            if not tx.delete_user_account(context.tenant_id, context.principal_id, now_iso):
                raise ServiceError("authentication_required")

    def _require_session_context(
        self, tx: Any, context: ServiceRequestContext, now: datetime
    ) -> None:
        if context.session_ref is None:
            raise ServiceError("authentication_required")
        session = tx.get_auth_session(context.session_ref)
        if (
            session is None
            or str(session["user_id"]) != context.principal_id
            or str(session["tenant_id"]) != context.tenant_id
            or session["revoked_at"] is not None
            or session["user_status"] != "active"
        ):
            raise ServiceError("authentication_required")
        if self._server_mode() and str(session["auth_method"]) == "local_setup":
            raise ServiceError("authentication_required")
        if _instant(session["expires_at"]) <= now or _absolute_expiry(session) <= now:
            raise ServiceError("authentication_required")

    def resolve_external_identity(self, credential: str) -> User | None:
        assertion = self._verify_external_credential(credential)
        return self._find_external_identity(assertion.issuer, assertion.stable_subject)

    def resolve_verified_external_identity(
        self, assertion: ExternalIdentityAssertion
    ) -> User | None:
        """Map claims already verified by a trusted authentication adapter."""
        return self._find_external_identity(assertion.issuer, assertion.stable_subject)

    def _find_external_identity(self, issuer: str, stable_subject: str) -> User | None:
        if issuer not in self.trusted_issuers or not stable_subject.strip():
            return None
        with self.repositories.transaction() as tx:
            row = tx.get_identity(issuer, stable_subject)
        if row is None or row["status"] != "active":
            return None
        return User(str(row["user_id"]), str(row["tenant_id"]), "", str(row["status"]))

    def issue_local_session(self) -> str:
        if self._server_mode():
            raise ServiceError("local_auth_disabled")
        owner = self.get_local_owner()
        return self._issue_session(owner.user_id, "local_setup")

    def issue_session_for_identity(self, credential: str) -> str:
        assertion = self._verify_external_credential(credential)
        user = self._find_external_identity(assertion.issuer, assertion.stable_subject)
        if user is None:
            raise ServiceError("authentication_required")
        return self._issue_session(user.user_id, assertion.auth_method)

    def login_external_credential(self, credential: str) -> str:
        return self.issue_session_for_identity(credential)

    def _verify_external_credential(self, credential: str) -> ExternalIdentityAssertion:
        if self.identity_verifier is None:
            raise ServiceError("remote_authentication_disabled")
        if not isinstance(credential, str) or not credential:
            raise ServiceError("authentication_required")
        try:
            assertion = self.identity_verifier.verify(credential)
        except (TypeError, ValueError) as exc:
            raise ServiceError("authentication_required") from exc
        if (
            not isinstance(assertion.issuer, str)
            or assertion.issuer not in self.trusted_issuers
            or not isinstance(assertion.stable_subject, str)
            or not assertion.stable_subject.strip()
            or not isinstance(assertion.auth_method, str)
            or not assertion.auth_method.strip()
        ):
            raise ServiceError("invalid_identity_assertion")
        return assertion

    def _issue_session(self, user_id: str, auth_method: str) -> str:
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = self._now()
        session_id = str(uuid4())
        with self.repositories.transaction() as tx:
            user = tx.get_user_by_id(user_id)
            if user is None or user["status"] != "active":
                raise ServiceError("authentication_required")
            tx.create_auth_session(
                session_id,
                user_id,
                digest,
                auth_method,
                now.isoformat(),
                (now + self.session_lifetime).isoformat(),
            )
        return token

    def principal_from_session(
        self, token: str, *, delegation_ref: str | None = None
    ) -> AuthenticatedPrincipal:
        if not isinstance(token, str) or not token:
            raise ServiceError("authentication_required")
        now = self._now()
        with self.repositories.transaction() as tx:
            session = tx.get_auth_session_by_digest(
                hashlib.sha256(token.encode("utf-8")).hexdigest()
            )
            if (
                session is None
                or session["revoked_at"] is not None
                or session["user_status"] != "active"
            ):
                raise ServiceError("authentication_required")
            auth_method = str(session["auth_method"])
            if self._server_mode() and auth_method == "local_setup":
                raise ServiceError("authentication_required")
            absolute_expires_at = _absolute_expiry(session)
            if _instant(session["expires_at"]) <= now or absolute_expires_at <= now:
                raise ServiceError("authentication_required")
            if auth_method == "password":
                last_seen = session.get("last_seen_at") or session["issued_at"]
                if now - _instant(last_seen) > _SLIDING_REFRESH_INTERVAL:
                    refreshed_expiry = min(now + self.sliding_ttl, absolute_expires_at)
                    tx.touch_auth_session(
                        str(session["session_id"]),
                        now.isoformat(),
                        refreshed_expiry.isoformat(),
                    )
            principal_id = str(session["user_id"])
            subject = principal_id
            effective_scopes = USER_SCOPES
            if delegation_ref is not None:
                grant = tx.get_delegation(delegation_ref)
                if (
                    grant is None
                    or grant["delegate_principal_id"] != principal_id
                    or grant["tenant_id"] != session["tenant_id"]
                    or grant["revoked_at"] is not None
                    or grant["expired"]
                ):
                    raise ServiceError("permission_denied")
                subject = str(grant["owner_id"])
                effective_scopes = USER_SCOPES & frozenset(grant["scopes"])
            return AuthenticatedPrincipal(
                principal_id=principal_id,
                principal_kind="user",
                tenant_id=str(session["tenant_id"]),
                scopes=effective_scopes,
                auth_method=auth_method,
                session_ref=str(session["session_id"]),
                authorization_subject_ref=subject,
                delegation_ref=delegation_ref,
            )

    def context_from_session(
        self, token: str, *, delegation_ref: str | None = None
    ) -> ServiceRequestContext:
        principal = self.principal_from_session(token, delegation_ref=delegation_ref)
        return ServiceRequestContext(
            principal_id=principal.principal_id,
            principal_kind=principal.principal_kind,
            tenant_id=principal.tenant_id,
            scopes=principal.scopes,
            auth_method=principal.auth_method,
            session_ref=principal.session_ref,
            authorization_subject_ref=principal.authorization_subject_ref,
            delegation_ref=principal.delegation_ref,
            request_id=str(uuid4()),
        )

    def create_system_context(
        self, principal_id: str, tenant_id: str, delegation_ref: str
    ) -> ServiceRequestContext:
        if principal_id not in self.trusted_system_principals:
            raise ServiceError("authentication_required")
        with self.repositories.transaction() as tx:
            grant = tx.get_delegation(delegation_ref)
            if (
                grant is None
                or grant["tenant_id"] != tenant_id
                or grant["delegate_principal_id"] != principal_id
                or grant["revoked_at"] is not None
                or grant["expired"]
            ):
                raise ServiceError("permission_denied")
            return ServiceRequestContext(
                principal_id=principal_id,
                principal_kind="system",
                tenant_id=tenant_id,
                scopes=USER_SCOPES & frozenset(grant["scopes"]),
                auth_method="system_identity",
                session_ref=None,
                authorization_subject_ref=str(grant["owner_id"]),
                delegation_ref=delegation_ref,
                request_id=str(uuid4()),
            )

    def context_for_internal_principal(
        self,
        principal_id: str,
        tenant_id: str,
        *,
        delegation_ref: str | None = None,
        auth_method: str = "internal_harness",
    ) -> ServiceRequestContext:
        """Build the trusted context for an internal Host call about a local principal.

        The caller must already have authenticated as a trusted internal Host (the
        Media MCP server verifies the internal bearer token before reaching this
        method).  The local account status and any delegation grant are re-read from
        the database here, exactly like the browser-session path.
        """

        if not principal_id or not tenant_id:
            raise ServiceError("authentication_required")
        with self.repositories.transaction() as tx:
            user = tx.get_user(tenant_id, principal_id)
            if user is None or user["status"] != "active":
                raise ServiceError("authentication_required")
            subject = principal_id
            effective_scopes = USER_SCOPES
            if delegation_ref is not None:
                grant = tx.get_delegation(delegation_ref)
                if (
                    grant is None
                    or grant["delegate_principal_id"] != principal_id
                    or grant["tenant_id"] != tenant_id
                    or grant["revoked_at"] is not None
                    or grant["expired"]
                ):
                    raise ServiceError("permission_denied")
                subject = str(grant["owner_id"])
                effective_scopes = USER_SCOPES & frozenset(grant["scopes"])
            return ServiceRequestContext(
                principal_id=principal_id,
                principal_kind="user",
                tenant_id=tenant_id,
                scopes=effective_scopes,
                auth_method=auth_method,
                session_ref=None,
                authorization_subject_ref=subject,
                delegation_ref=delegation_ref,
                request_id=f"internal-{uuid4()}",
            )

    def link_external_identity(self, context: ServiceRequestContext, credential: str) -> str:
        if context.authorization_subject_ref != context.principal_id or context.delegation_ref:
            raise ServiceError("permission_denied")
        assertion = self._verify_external_credential(credential)
        now = self._now().isoformat()
        identity_id = str(uuid4())
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=context.principal_id,
                scope="identity.manage",
            )
            if tx.get_identity(assertion.issuer, assertion.stable_subject) is not None:
                raise ServiceError("external_identity_in_use")
            try:
                tx.create_external_identity(
                    identity_id,
                    context.principal_id,
                    assertion.issuer,
                    assertion.stable_subject,
                    now,
                )
            except Exception as exc:
                if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                    raise ServiceError("external_identity_in_use") from exc
                raise
        return identity_id

    def unlink_external_identity(self, context: ServiceRequestContext, identity_id: str) -> None:
        if context.authorization_subject_ref != context.principal_id or context.delegation_ref:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            tx.lock_user_for_update(context.principal_id)
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=context.principal_id,
                scope="identity.manage",
            )
            identity = tx.get_identity_by_id(identity_id)
            if identity is None or str(identity["user_id"]) != context.principal_id:
                raise ServiceError("not_found")
            if tx.count_user_identities(context.principal_id) <= 1:
                raise ServiceError("recovery_method_required")
            tx.delete_external_identity(identity_id)

    def revoke_session(self, context: ServiceRequestContext) -> None:
        if context.session_ref is None or context.principal_kind != "user":
            raise ServiceError("authentication_required")
        if (
            context.authorization_subject_ref != context.principal_id
            or context.delegation_ref is not None
        ):
            raise ServiceError("permission_denied")
        require_scope(context, "identity.read")
        now = self._now()
        with self.repositories.transaction() as tx:
            self._require_session_context(tx, context, now)
            tx.revoke_session(context.session_ref, now.isoformat())

    def grant_delegation(
        self,
        context: ServiceRequestContext,
        *,
        delegate_principal_id: str,
        scopes: set[str] | frozenset[str],
        expires_at: datetime,
    ) -> DelegationGrant:
        if context.authorization_subject_ref != context.principal_id or context.delegation_ref:
            raise ServiceError("permission_denied")
        if not scopes or not frozenset(scopes) <= (USER_SCOPES - {"identity.manage"}):
            raise ServiceError("invalid_delegation_scope")
        now = self._now()
        expires = _instant(expires_at)
        if expires <= now:
            raise ServiceError("invalid_delegation_expiry")
        delegation_id = str(uuid4())
        audit_id = str(uuid4())
        authorization_source = context.auth_method
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=context.principal_id,
                scope="identity.manage",
            )
            if not delegate_principal_id.startswith("system:"):
                delegate = tx.get_user(context.tenant_id, delegate_principal_id)
                if delegate is None or delegate["status"] != "active":
                    raise ServiceError("invalid_delegate")
            tx.create_delegation(
                delegation_id,
                context.tenant_id,
                context.principal_id,
                delegate_principal_id,
                scopes,
                authorization_source,
                audit_id,
                expires.isoformat(),
                now.isoformat(),
            )
        return DelegationGrant(
            delegation_id,
            context.tenant_id,
            context.principal_id,
            delegate_principal_id,
            frozenset(scopes),
            authorization_source,
            audit_id,
            expires.isoformat(),
        )

    def revoke_delegation(self, context: ServiceRequestContext, delegation_id: str) -> None:
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=context.principal_id,
                scope="identity.manage",
            )
            grant = tx.get_delegation(delegation_id)
            if grant is None or grant["owner_id"] != context.principal_id:
                raise ServiceError("not_found")
            tx.revoke_delegation(delegation_id, self._now().isoformat())

    def disable_user(self, context: ServiceRequestContext) -> None:
        if context.session_ref is None or context.principal_kind != "user":
            raise ServiceError("authentication_required")
        if context.authorization_subject_ref != context.principal_id or context.delegation_ref:
            raise ServiceError("permission_denied")
        require_scope(context, "identity.manage")
        now = self._now()
        with self.repositories.transaction() as tx:
            tx.lock_user_for_update(context.principal_id)
            self._require_session_context(tx, context, now)
            tx.disable_user(context.tenant_id, context.principal_id, now.isoformat())
            tx.revoke_user_sessions(context.principal_id, now.isoformat())
