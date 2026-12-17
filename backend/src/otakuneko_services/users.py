from __future__ import annotations

import re
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from otakuneko_services.context import (
    begin_idempotent_write,
    check_context_access,
    finish_idempotent_write,
)
from otakuneko_services.contracts import (
    ServiceError,
    ServiceRequestContext,
    User,
    UserProfile,
    utc_now,
)
from otakuneko_services.ports import RepositorySet


class UserService:
    def __init__(self, repositories: RepositorySet) -> None:
        self.repositories = repositories

    async def get_me(self, context: ServiceRequestContext) -> User:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="profile.read"
            )
            row = tx.get_user(context.tenant_id, owner_id)
        if row is None:
            raise ServiceError("not_found")
        return User(
            str(row["user_id"]), str(row["tenant_id"]), str(row["display_name"]), str(row["status"])
        )

    async def get_profile(self, context: ServiceRequestContext) -> UserProfile:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="profile.read"
            )
            profile = tx.get_user_profile(context.tenant_id, owner_id)
            if profile is None:
                user = tx.get_user(context.tenant_id, owner_id)
                if user is None:
                    raise ServiceError("not_found")
                return UserProfile(
                    context.tenant_id, owner_id, str(user["display_name"]), None, None, 0
                )
        return UserProfile(
            str(profile["tenant_id"]),
            str(profile["owner_id"]),
            str(profile["display_name"]),
            profile["locale"],
            profile["timezone"],
            int(profile["revision"]),
        )

    async def update_profile(
        self,
        context: ServiceRequestContext,
        *,
        display_name: str,
        locale: str | None,
        timezone: str | None,
        expected_revision: int,
        request_key: str,
    ) -> UserProfile:
        name = display_name.strip()
        if not 1 <= len(name) <= 128:
            raise ServiceError("invalid_display_name")
        if locale is not None and not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", locale):
            raise ServiceError("invalid_locale")
        if timezone is not None:
            try:
                ZoneInfo(timezone)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ServiceError("invalid_timezone") from exc
        if expected_revision < 0:
            raise ServiceError("invalid_revision")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {
            "display_name": name,
            "locale": locale,
            "timezone": timezone,
            "expected_revision": expected_revision,
        }
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="profile.write"
            )
            replay = begin_idempotent_write(
                tx, context, action="profile.update", request_key=request_key, arguments=args
            )
            if replay is not None:
                return UserProfile(**replay)
            current = tx.get_user_profile(context.tenant_id, owner_id)
            current_revision = int(current["revision"]) if current else 0
            if expected_revision != current_revision:
                raise ServiceError("revision_mismatch", current_revision=current_revision)
            updated_count = tx.save_user_profile(
                context.tenant_id,
                owner_id,
                name,
                locale,
                timezone,
                expected_revision,
                utc_now().isoformat(),
            )
            if updated_count != 1:
                latest = tx.get_user_profile(context.tenant_id, owner_id)
                current_revision = int(latest["revision"]) if latest is not None else 0
                raise ServiceError("revision_mismatch", current_revision=current_revision)
            updated = tx.get_user_profile(context.tenant_id, owner_id)
            if updated is None:
                raise ServiceError("not_found")
            result = UserProfile(
                context.tenant_id, owner_id, name, locale, timezone, int(updated["revision"])
            )
            finish_idempotent_write(
                tx,
                context,
                action="profile.update",
                request_key=request_key,
                arguments=args,
                result={field: getattr(result, field) for field in result.__dataclass_fields__},
            )
            return result

    async def store_provider_snapshot(
        self,
        context: ServiceRequestContext,
        *,
        provider: str,
        external_account_id: str,
        profile: dict[str, object],
        observed_at: str,
        request_key: str,
    ) -> str:
        """Stores a source snapshot separately; it never writes the local UserProfile."""
        if not provider or not external_account_id or not isinstance(profile, dict):
            raise ServiceError("invalid_profile_snapshot")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {
            "provider": provider,
            "external_account_id": external_account_id,
            "profile": profile,
            "observed_at": observed_at,
        }
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="profile.write"
            )
            replay = begin_idempotent_write(
                tx,
                context,
                action="profile.store_provider_snapshot",
                request_key=request_key,
                arguments=args,
            )
            if replay is not None:
                return str(replay["snapshot_id"])
            snapshot_id = str(uuid4())
            tx.create_provider_profile_snapshot(
                snapshot_id,
                context.tenant_id,
                owner_id,
                provider,
                external_account_id,
                profile,
                observed_at,
                None,
            )
            finish_idempotent_write(
                tx,
                context,
                action="profile.store_provider_snapshot",
                request_key=request_key,
                arguments=args,
                result={"snapshot_id": snapshot_id},
            )
            return snapshot_id
