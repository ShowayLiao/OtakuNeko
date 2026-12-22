from __future__ import annotations

from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from otakuneko_services.context import (
    begin_idempotent_write,
    check_context_access,
    finish_idempotent_write,
)
from otakuneko_services.contracts import ServiceError, ServiceRequestContext, utc_now
from otakuneko_services.ports import RepositorySet

SETTING_VERSIONS = {
    "language": "1",
    "timezone": "1",
    "week_start": "1",
    "theme": "1",
    "default_media_type": "1",
    "provider_preferences": "1",
    "agent_mcp_services": "1",
    "web_retrieval": "1",
    "privacy": "1",
    "onboarding": "1",
}

_ONBOARDING_ALLOWED_KEYS = frozenset(
    {"dismissed", "completed_at", "skipped_steps", "chat_disclosure_ack_version"}
)
_ONBOARDING_ALLOWED_STEPS = frozenset({"bangumi", "library", "plan", "model"})

SETTING_DEFAULTS = {
    "language": "zh-CN",
    "timezone": "Asia/Shanghai",
    "week_start": 1,
    "theme": "system",
    "default_media_type": "anime",
    "provider_preferences": {},
    "agent_mcp_services": {
        "otakuneko-media": True,
        "otakuneko-bangumi": True,
        "otakuneko-personal": True,
        "otakuneko-tmdb": False,
    },
    "privacy": {"memory": False, "activity": False, "analytics": False},
    "web_retrieval": {"allow_paid_calls": False, "confirm_each_call": True},
    "onboarding": {
        "dismissed": False,
        "completed_at": None,
        "skipped_steps": [],
        "chat_disclosure_ack_version": None,
    },
}


def _validate(key: str, value: Any) -> None:
    if key not in SETTING_VERSIONS:
        raise ServiceError("unknown_setting")
    if key == "language" and (not isinstance(value, str) or not 2 <= len(value) <= 35):
        raise ServiceError("invalid_setting")
    if key == "timezone":
        if not isinstance(value, str):
            raise ServiceError("invalid_setting")
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ServiceError("invalid_setting") from exc
    if key == "week_start" and (
        not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 6
    ):
        raise ServiceError("invalid_setting")
    if key == "theme" and (not isinstance(value, str) or value not in {"system", "light", "dark"}):
        raise ServiceError("invalid_setting")
    if key == "default_media_type" and (
        not isinstance(value, str)
        or value not in {"anime", "manga", "movie", "tv", "book", "game", "music", "other"}
    ):
        raise ServiceError("invalid_setting")
    if key in {"provider_preferences", "privacy"}:
        if not isinstance(value, dict) or len(value) > 32:
            raise ServiceError("invalid_setting")
        if any(not isinstance(name, str) or not 1 <= len(name) <= 64 for name in value):
            raise ServiceError("invalid_setting")
        if key == "provider_preferences" and any(
            not isinstance(enabled, bool) for enabled in value.values()
        ):
            raise ServiceError("invalid_setting")
        if key == "privacy" and (
            set(value) - {"memory", "activity", "analytics"}
            or any(not isinstance(enabled, bool) for enabled in value.values())
        ):
            raise ServiceError("invalid_setting")
    if key == "agent_mcp_services" and (
        not isinstance(value, dict)
        or set(value)
        - {
            "otakuneko-media",
            "otakuneko-bangumi",
            "otakuneko-personal",
            "otakuneko-tmdb",
        }
        or any(not isinstance(enabled, bool) for enabled in value.values())
    ):
        raise ServiceError("invalid_setting")
    if key == "web_retrieval" and (
        not isinstance(value, dict)
        or set(value) != {"allow_paid_calls", "confirm_each_call"}
        or any(not isinstance(enabled, bool) for enabled in value.values())
    ):
        raise ServiceError("invalid_setting")
    if key == "onboarding":
        if not isinstance(value, dict) or set(value) - _ONBOARDING_ALLOWED_KEYS:
            raise ServiceError("invalid_setting")
        if "dismissed" in value and not isinstance(value["dismissed"], bool):
            raise ServiceError("invalid_setting")
        if "completed_at" in value and value["completed_at"] is not None:
            completed_at = value["completed_at"]
            if not isinstance(completed_at, str) or not 1 <= len(completed_at) <= 64:
                raise ServiceError("invalid_setting")
        if "skipped_steps" in value:
            steps = value["skipped_steps"]
            if (
                not isinstance(steps, list)
                or len(steps) > len(_ONBOARDING_ALLOWED_STEPS)
                or any(
                    not isinstance(step, str) or step not in _ONBOARDING_ALLOWED_STEPS
                    for step in steps
                )
                or len(steps) != len(set(steps))
            ):
                raise ServiceError("invalid_setting")
        if "chat_disclosure_ack_version" in value:
            version = value["chat_disclosure_ack_version"]
            if version is not None and (
                not isinstance(version, str) or not 1 <= len(version) <= 32
            ):
                raise ServiceError("invalid_setting")


class SettingsService:
    def __init__(self, repositories: RepositorySet) -> None:
        self.repositories = repositories

    async def get(self, context: ServiceRequestContext, key: str) -> Any:
        if key not in SETTING_VERSIONS:
            raise ServiceError("unknown_setting")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="settings.read"
            )
            row = tx.get_setting(context.tenant_id, owner_id, key)
        return row["value"] if row else SETTING_DEFAULTS[key]

    def get_for_authorization(self, context: ServiceRequestContext, key: str) -> Any:
        """Read this trusted context's setting for an authorization decision.

        The caller is a backend policy or presentation projection. It derives the
        owner from the already verified context and cannot select another owner.
        """

        if key not in SETTING_VERSIONS:
            raise ServiceError("unknown_setting")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            row = tx.get_setting(context.tenant_id, owner_id, key)
        return row["value"] if row else SETTING_DEFAULTS[key]

    async def set(
        self, context: ServiceRequestContext, key: str, value: Any, *, request_key: str
    ) -> Any:
        _validate(key, value)
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"key": key, "value": value}
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="settings.write"
            )
            replay = begin_idempotent_write(
                tx, context, action="settings.set", request_key=request_key, arguments=args
            )
            if replay is not None:
                return replay["value"]
            tx.save_setting(
                context.tenant_id,
                owner_id,
                key,
                value,
                SETTING_VERSIONS[key],
                utc_now().isoformat(),
            )
            finish_idempotent_write(
                tx,
                context,
                action="settings.set",
                request_key=request_key,
                arguments=args,
                result={"value": value},
            )
            return value

    async def get_settings(self, context: ServiceRequestContext) -> dict[str, Any]:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="settings.read"
            )
            rows = tx.list_settings(context.tenant_id, owner_id)
        settings = dict(SETTING_DEFAULTS)
        revisions = {key: None for key in SETTING_VERSIONS}
        for row in rows:
            settings[str(row["setting_key"])] = row["value"]
            revisions[str(row["setting_key"])] = row["updated_at"]
        return {"settings": settings, "revisions": revisions}

    async def update_settings(
        self,
        context: ServiceRequestContext,
        settings: dict[str, Any],
        *,
        request_key: str,
    ) -> dict[str, Any]:
        if not isinstance(settings, dict) or not settings:
            raise ServiceError("invalid_setting")
        for key, value in settings.items():
            _validate(key, value)
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"settings": settings}
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="settings.write"
            )
            replay = begin_idempotent_write(
                tx, context, action="settings.update", request_key=request_key, arguments=args
            )
            if replay is not None:
                return dict(replay["settings"])
            now = utc_now().isoformat()
            for key, value in settings.items():
                tx.save_setting(context.tenant_id, owner_id, key, value, SETTING_VERSIONS[key], now)
            finish_idempotent_write(
                tx,
                context,
                action="settings.update",
                request_key=request_key,
                arguments=args,
                result={"settings": settings},
            )
            return settings

    async def set_agent_mcp_service_enabled(
        self,
        context: ServiceRequestContext,
        server_id: str,
        enabled: bool,
        *,
        request_key: str,
    ) -> bool:
        """Atomically update one first-party MCP Run grant without replacing others."""

        allowed_ids = {
            "otakuneko-media",
            "otakuneko-bangumi",
            "otakuneko-personal",
            "otakuneko-tmdb",
        }
        if server_id not in allowed_ids or type(enabled) is not bool:
            raise ServiceError("invalid_setting")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"server_id": server_id, "enabled": enabled}
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner_id,
                scope="settings.write",
            )
            replay = begin_idempotent_write(
                tx,
                context,
                action="settings.agent_mcp_service.set",
                request_key=request_key,
                arguments=args,
            )
            if replay is not None:
                return bool(replay["enabled"])
            row = tx.get_setting(context.tenant_id, owner_id, "agent_mcp_services")
            current = dict(cast(dict[str, bool], SETTING_DEFAULTS["agent_mcp_services"]))
            if row is not None:
                stored = row.get("value")
                if not isinstance(stored, dict):
                    raise ServiceError("invalid_setting")
                _validate("agent_mcp_services", stored)
                current.update(stored)
            current[server_id] = enabled
            now = utc_now().isoformat()
            tx.save_setting(
                context.tenant_id,
                owner_id,
                "agent_mcp_services",
                current,
                SETTING_VERSIONS["agent_mcp_services"],
                now,
            )
            finish_idempotent_write(
                tx,
                context,
                action="settings.agent_mcp_service.set",
                request_key=request_key,
                arguments=args,
                result={"enabled": enabled},
            )
        return enabled
