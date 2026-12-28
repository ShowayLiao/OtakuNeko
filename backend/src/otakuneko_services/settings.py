from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from otakuneko_services.context import (
    begin_idempotent_write,
    check_context_access,
    finish_idempotent_write,
)
from otakuneko_services.contracts import ServiceError, ServiceRequestContext, utc_now
from otakuneko_services.ports import RepositorySet

PRIMARY_COLOR_PRESETS = frozenset(
    {"geekblue", "purple", "green", "orange", "gold", "red", "magenta", "volcano"}
)
_HEX_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?")

# Maps persisted user_settings keys to acceptable SettingsEditGrant field names.
_SETTING_KEY_TO_GRANT_FIELDS: dict[str, frozenset[str]] = {
    "theme": frozenset({"theme", "appearance"}),
    "primary_color": frozenset({"primary_color", "primaryColor"}),
}


class SettingsConflictError(ServiceError):
    """Raised when expected_revisions does not match persisted user_settings."""

    def __init__(
        self,
        *,
        current_settings: dict[str, Any],
        current_revisions: dict[str, str | None],
    ) -> None:
        super().__init__("settings_conflict")
        self.current_settings = current_settings
        self.current_revisions = current_revisions


SETTING_VERSIONS = {
    "language": "1",
    "timezone": "1",
    "week_start": "1",
    "theme": "1",
    "primary_color": "1",
    "default_media_type": "1",
    "provider_preferences": "1",
    "agent_mcp_services": "1",
    "web_retrieval": "1",
    "privacy": "1",
    "onboarding": "1",
}

_ONBOARDING_V1_KEYS = frozenset(
    {"dismissed", "completed_at", "skipped_steps", "chat_disclosure_ack_version"}
)
_ONBOARDING_V2_KEYS = frozenset({"schema_version", "phase", "current_step", "steps"})
_ONBOARDING_ALLOWED_KEYS = _ONBOARDING_V1_KEYS | _ONBOARDING_V2_KEYS
_ONBOARDING_ALLOWED_STEPS = frozenset({"bangumi", "library", "plan", "model"})
_ONBOARDING_V2_PHASES = frozenset({"not_started", "in_progress", "paused", "completed"})
_ONBOARDING_V2_STEPS = frozenset({"appearance", "bangumi", "tmdb", "web_search", "memory"})
_ONBOARDING_V2_STATUSES = frozenset(
    {
        "pending",
        "saved",
        "kept_current",
        "skipped",
        "unavailable",
        "failed",
        "unverified",
        "dismissed",
    }
)
_ONBOARDING_V2_TERMINAL_STATUSES = frozenset({"saved", "kept_current", "skipped", "unavailable"})
_ONBOARDING_V2_STEP_ENTRY_KEYS = frozenset({"status", "updated_at", "source"})
_ONBOARDING_V2_SOURCES = frozenset({"user", "server", "legacy"})

SETTING_DEFAULTS = {
    "language": "zh-CN",
    "timezone": "Asia/Shanghai",
    "week_start": 1,
    "theme": "system",
    "primary_color": "#0072F5",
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


def validate_setting(key: str, value: Any) -> None:
    _validate(key, value)


def _parse_grant_expiry(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ServiceError("grant_invalid")
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _setting_key_allowed_by_grant(key: str, allowed_fields: set[str]) -> bool:
    aliases = _SETTING_KEY_TO_GRANT_FIELDS.get(key)
    if aliases is not None:
        return bool(aliases & allowed_fields)
    return key in allowed_fields


def _setting_change_allowed_by_grant(
    key: str,
    value: Any,
    current_settings: dict[str, Any],
    allowed_fields: set[str],
) -> bool:
    if key == "privacy":
        if "privacy" in allowed_fields:
            return True
        allowed_subkeys = {
            field[len("privacy.") :] for field in allowed_fields if field.startswith("privacy.")
        }
        if not allowed_subkeys or not isinstance(value, dict):
            return False
        defaults = cast(dict[str, bool], SETTING_DEFAULTS["privacy"])
        current = current_settings.get("privacy")
        current_map = current if isinstance(current, dict) else defaults
        for subkey, default_val in defaults.items():
            if (
                value.get(subkey, default_val) != current_map.get(subkey, default_val)
                and subkey not in allowed_subkeys
            ):
                return False
        return True
    if key == "web_retrieval":
        if "web_retrieval" in allowed_fields:
            return True
        allowed_subkeys = allowed_fields & {"allow_paid_calls", "confirm_each_call"}
        if not allowed_subkeys or not isinstance(value, dict):
            return False
        defaults = cast(dict[str, bool], SETTING_DEFAULTS["web_retrieval"])
        current = current_settings.get("web_retrieval")
        current_map = current if isinstance(current, dict) else defaults
        for subkey, default_val in defaults.items():
            if (
                value.get(subkey, default_val) != current_map.get(subkey, default_val)
                and subkey not in allowed_subkeys
            ):
                return False
        return True
    return _setting_key_allowed_by_grant(key, allowed_fields)


def _build_settings_snapshot(
    rows: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, str | None]]:
    settings = dict(SETTING_DEFAULTS)
    revisions: dict[str, str | None] = {key: None for key in SETTING_VERSIONS}
    for row in rows:
        key = str(row["setting_key"])
        settings[key] = row["value"]
        updated = row.get("updated_at")
        revisions[key] = None if updated is None else str(updated)
    return settings, revisions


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
    if key == "primary_color" and (
        not isinstance(value, str)
        or (value not in PRIMARY_COLOR_PRESETS and _HEX_COLOR_RE.fullmatch(value) is None)
    ):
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
        _validate_onboarding(value)


def _validate_onboarding(value: Any) -> None:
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
                not isinstance(step, str) or step not in _ONBOARDING_ALLOWED_STEPS for step in steps
            )
            or len(steps) != len(set(steps))
        ):
            raise ServiceError("invalid_setting")
    if "chat_disclosure_ack_version" in value:
        version = value["chat_disclosure_ack_version"]
        if version is not None and (not isinstance(version, str) or not 1 <= len(version) <= 32):
            raise ServiceError("invalid_setting")
    if "schema_version" in value:
        schema_version = value["schema_version"]
        if (
            not isinstance(schema_version, int)
            or isinstance(schema_version, bool)
            or schema_version not in {1, 2}
        ):
            raise ServiceError("invalid_setting")
    if "phase" in value:
        phase = value["phase"]
        if not isinstance(phase, str) or phase not in _ONBOARDING_V2_PHASES:
            raise ServiceError("invalid_setting")
    if "current_step" in value:
        current_step = value["current_step"]
        if current_step is not None and (
            not isinstance(current_step, str) or current_step not in _ONBOARDING_V2_STEPS
        ):
            raise ServiceError("invalid_setting")
    if "steps" in value:
        v2_steps = value["steps"]
        if not isinstance(v2_steps, dict) or set(v2_steps) - _ONBOARDING_V2_STEPS:
            raise ServiceError("invalid_setting")
        for entry in v2_steps.values():
            if (
                not isinstance(entry, dict)
                or set(entry) - _ONBOARDING_V2_STEP_ENTRY_KEYS
                or "status" not in entry
            ):
                raise ServiceError("invalid_setting")
            status = entry["status"]
            if not isinstance(status, str) or status not in _ONBOARDING_V2_STATUSES:
                raise ServiceError("invalid_setting")
            if "updated_at" in entry and entry["updated_at"] is not None:
                updated_at = entry["updated_at"]
                if not isinstance(updated_at, str) or not 1 <= len(updated_at) <= 64:
                    raise ServiceError("invalid_setting")
            if "source" in entry and entry["source"] is not None:
                source = entry["source"]
                if not isinstance(source, str) or source not in _ONBOARDING_V2_SOURCES:
                    raise ServiceError("invalid_setting")
    is_v2_completed = value.get("phase") == "completed" or (
        value.get("schema_version") == 2 and value.get("completed_at") is not None
    )
    if is_v2_completed:
        v2_steps = value.get("steps")
        if not isinstance(v2_steps, dict) or set(v2_steps) != _ONBOARDING_V2_STEPS:
            raise ServiceError("invalid_setting")
        if any(
            v2_steps[step]["status"] not in _ONBOARDING_V2_TERMINAL_STATUSES
            for step in _ONBOARDING_V2_STEPS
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
        settings, revisions = _build_settings_snapshot(rows)
        return {"settings": settings, "revisions": revisions}

    async def update_settings(
        self,
        context: ServiceRequestContext,
        settings: dict[str, Any],
        *,
        request_key: str,
        expected_revisions: dict[str, str | None] | None = None,
        grant_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(settings, dict) or not settings:
            raise ServiceError("invalid_setting")
        for key, value in settings.items():
            _validate(key, value)
        if expected_revisions is not None:
            if not isinstance(expected_revisions, dict):
                raise ServiceError("invalid_arguments")
            for key, rev in expected_revisions.items():
                if key not in SETTING_VERSIONS:
                    raise ServiceError("unknown_setting")
                if rev is not None and not isinstance(rev, str):
                    raise ServiceError("invalid_arguments")
        if grant_id is not None and (not isinstance(grant_id, str) or not grant_id):
            raise ServiceError("invalid_arguments")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args: dict[str, Any] = {"settings": settings}
        if expected_revisions is not None:
            args["expected_revisions"] = expected_revisions
        if grant_id is not None:
            args["grant_id"] = grant_id
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="settings.write"
            )
            replay = begin_idempotent_write(
                tx, context, action="settings.update", request_key=request_key, arguments=args
            )
            if replay is not None:
                return dict(replay["settings"])
            now_dt = utc_now()
            now = now_dt.isoformat()
            current_settings: dict[str, Any] | None = None
            if expected_revisions is not None:
                rows = tx.list_settings(context.tenant_id, owner_id)
                current_settings, current_revisions = _build_settings_snapshot(rows)
                for key, expected_rev in expected_revisions.items():
                    if current_revisions.get(key) != expected_rev:
                        raise SettingsConflictError(
                            current_settings=current_settings,
                            current_revisions=current_revisions,
                        )
            if grant_id is not None:
                grant = tx.get_settings_edit_grant(grant_id)
                if (
                    grant is None
                    or str(grant["tenant_id"]) != context.tenant_id
                    or str(grant["owner_ref"]) != owner_id
                ):
                    raise ServiceError("grant_invalid")
                if grant.get("revoked_at") is not None:
                    raise ServiceError("grant_revoked")
                if grant.get("consumed_at") is not None:
                    raise ServiceError("grant_consumed")
                if _parse_grant_expiry(grant["expires_at"]) <= now_dt:
                    raise ServiceError("grant_expired")
                allowed_fields = set(grant.get("allowed_fields") or ())
                if current_settings is None and (
                    "privacy" in settings or "web_retrieval" in settings
                ):
                    rows = tx.list_settings(context.tenant_id, owner_id)
                    current_settings, _ = _build_settings_snapshot(rows)
                snapshot = current_settings if current_settings is not None else {}
                if any(
                    not _setting_change_allowed_by_grant(key, value, snapshot, allowed_fields)
                    for key, value in settings.items()
                ):
                    raise ServiceError("grant_field_not_allowed")
            for key, value in settings.items():
                tx.save_setting(context.tenant_id, owner_id, key, value, SETTING_VERSIONS[key], now)
            if grant_id is not None:
                consumed = tx.consume_settings_edit_grant(
                    grant_id, context.tenant_id, owner_id, now
                )
                if not consumed:
                    raise ServiceError("grant_invalid")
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
