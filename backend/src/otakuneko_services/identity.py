from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from otakuneko_services.context import check_context_access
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
    ) -> None:
        self.repositories = repositories
        self.trusted_issuers = frozenset(trusted_issuers)
        self.local_setup_secret = local_setup_secret
        self.allow_remote_registration = allow_remote_registration
        self.session_lifetime = session_lifetime
        self.trusted_system_principals = frozenset(trusted_system_principals)
        self.identity_verifier = identity_verifier

    def initialize_local_owner(self, setup_secret: str, *, display_name: str) -> User:
        if self.local_setup_secret is None or not hmac.compare_digest(
            setup_secret, self.local_setup_secret
        ):
            raise ServiceError("authentication_required")
        if not display_name.strip() or len(display_name) > 128:
            raise ServiceError("invalid_display_name")
        now = utc_now().isoformat()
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
        now = utc_now().isoformat()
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
        now = utc_now()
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
        if not token:
            raise ServiceError("authentication_required")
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
            if _instant(session["expires_at"]) <= utc_now():
                raise ServiceError("authentication_required")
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
                auth_method=str(session["auth_method"]),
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
        now = utc_now().isoformat()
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
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=context.principal_id,
                scope="identity.read",
            )
            tx.revoke_session(context.session_ref, utc_now().isoformat())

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
        now = utc_now()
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
            tx.revoke_delegation(delegation_id, utc_now().isoformat())

    def disable_user(self, context: ServiceRequestContext) -> None:
        if context.authorization_subject_ref != context.principal_id or context.delegation_ref:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=context.principal_id,
                scope="identity.manage",
            )
            tx.disable_user(context.tenant_id, context.principal_id, utc_now().isoformat())
            tx.revoke_user_sessions(context.principal_id, utc_now().isoformat())
