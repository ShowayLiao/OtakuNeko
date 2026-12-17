from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from otakuneko_personal.contracts import TrustedPersonalContext
from otakuneko_personal.errors import (
    IdempotencyConflict,
    InvalidPersonalPayload,
    PersonalAccessDenied,
    VersionConflict,
)
from otakuneko_personal.learning_contracts import (
    LEARNING_SETTING_KEYS,
    LEARNING_SETTINGS_SCHEMA_VERSION,
    LearningSettingReceipt,
    LearningSettings,
)

if TYPE_CHECKING:
    from otakuneko_personal_infrastructure.task_repository import PersonalLearningRepository

DEFAULT_BACKGROUND_BUDGET: dict[str, Any] = {
    "max_evidence_items_per_run": 20,
    "max_runs_per_day": 4,
}
# Deployment ceilings for the per-account background budget. The default account
# budget stays conservative; the local single-machine deployment lets the owner
# raise it up to these service-owned bounds.
BACKGROUND_BUDGET_LIMITS: dict[str, int] = {
    "max_evidence_items_per_run": 100,
    "max_runs_per_day": 1000,
}

READ_SCOPE = "personal.learning.read"
WRITE_SCOPE = "personal.learning.write"


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def request_hash(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _validated_budget_entries(value: Mapping[str, Any]) -> dict[str, int]:
    if not isinstance(value, Mapping):
        raise InvalidPersonalPayload("background_budget must be a JSON object")
    if set(value) - set(BACKGROUND_BUDGET_LIMITS):
        raise InvalidPersonalPayload("background_budget contains unsupported fields")
    validated: dict[str, int] = {}
    for key, maximum in BACKGROUND_BUDGET_LIMITS.items():
        if key not in value:
            continue
        item = value[key]
        if isinstance(item, bool) or not isinstance(item, int) or not 1 <= item <= maximum:
            raise InvalidPersonalPayload(f"background_budget.{key} must be between 1 and {maximum}")
        validated[key] = item
    return validated


def normalize_background_budget(
    value: Mapping[str, Any],
    *,
    base: Mapping[str, Any] | None = None,
) -> dict[str, int]:
    """Resolve a complete budget, layering provided values over ``base`` or defaults."""

    validated = _validated_budget_entries(value)
    resolved: dict[str, int] = {}
    for key, maximum in BACKGROUND_BUDGET_LIMITS.items():
        fallback = (base or DEFAULT_BACKGROUND_BUDGET).get(key)
        resolved[key] = (
            fallback
            if isinstance(fallback, int)
            and not isinstance(fallback, bool)
            and 1 <= fallback <= maximum
            else maximum
        )
    resolved.update(validated)
    return resolved


def require_scope(context: TrustedPersonalContext, scope: str) -> None:
    if not isinstance(context, TrustedPersonalContext):
        raise TypeError("Personal service requires a trusted host context")
    if scope not in context.scopes:
        raise PersonalAccessDenied(f"missing required scope {scope}")


def default_settings(
    context: TrustedPersonalContext,
    *,
    is_new_user: bool,
    informed: bool,
    now: str,
) -> LearningSettings:
    informed_at = now if informed else None
    return LearningSettings(
        schema_version=LEARNING_SETTINGS_SCHEMA_VERSION,
        tenant_id=context.tenant_id,
        subject_ref=context.subject_ref,
        online_enabled=True,
        incremental_enabled=False,
        dreaming_enabled=is_new_user and informed,
        historical_lookback_enabled=False,
        external_sources_enabled=False,
        informed_at=informed_at,
        background_budget=dict(DEFAULT_BACKGROUND_BUDGET),
        version=1,
        updated_at=now,
        audit_ref=context.audit_ref,
    )


class LearningSettingsService:
    """Read and update the consent-gated Personal learning switches."""

    def __init__(self, repository: PersonalLearningRepository) -> None:
        self._repository = repository

    def get_or_initialize(
        self,
        context: TrustedPersonalContext,
        *,
        is_new_user: bool = False,
        informed: bool = False,
    ) -> LearningSettings:
        require_scope(context, READ_SCOPE)
        return self._get_or_initialize(context, is_new_user=is_new_user, informed=informed)

    def update(
        self,
        context: TrustedPersonalContext,
        *,
        expected_version: int,
        changes: Mapping[str, bool],
        operation_key: str,
        informed: bool = False,
        background_budget: Mapping[str, Any] | None = None,
    ) -> LearningSettings:
        require_scope(context, WRITE_SCOPE)
        if not operation_key:
            raise InvalidPersonalPayload("learning settings update requires an operation key")
        if expected_version < 1:
            raise InvalidPersonalPayload("expected_version must be positive")
        if background_budget is not None and not isinstance(background_budget, Mapping):
            raise InvalidPersonalPayload("background_budget must be a JSON object")
        provided_budget = (
            _validated_budget_entries(background_budget) if background_budget is not None else None
        )
        invalid_keys = set(changes) - LEARNING_SETTING_KEYS
        if invalid_keys or (not changes and not provided_budget):
            raise InvalidPersonalPayload("unsupported learning settings change")
        if any(not isinstance(value, bool) for value in changes.values()):
            raise InvalidPersonalPayload("learning settings changes must be booleans")

        request = {
            "tenant_id": context.tenant_id,
            "subject_ref": context.subject_ref,
            "expected_version": expected_version,
            "changes": {key: changes[key] for key in sorted(changes)},
            "informed": informed,
            "background_budget": provided_budget,
        }
        digest = request_hash(request)
        receipt = self._repository.get_setting_receipt(
            context.tenant_id, context.subject_ref, operation_key
        )
        if receipt is not None:
            if receipt.request_hash != digest:
                raise IdempotencyConflict(
                    "learning settings operation key was reused with different content"
                )
            return LearningSettings(**dict(receipt.settings_json))

        current = self._get_or_initialize(context, is_new_user=False, informed=False)
        if current.version != expected_version:
            raise VersionConflict(current_version=current.version)
        if changes.get("dreaming_enabled") is True and not (
            informed or current.informed_at is not None
        ):
            raise InvalidPersonalPayload("dreaming learning requires informed consent")

        now = utc_now()
        updated = replace(
            current,
            online_enabled=changes.get("online_enabled", current.online_enabled),
            incremental_enabled=changes.get("incremental_enabled", current.incremental_enabled),
            dreaming_enabled=changes.get("dreaming_enabled", current.dreaming_enabled),
            historical_lookback_enabled=changes.get(
                "historical_lookback_enabled", current.historical_lookback_enabled
            ),
            external_sources_enabled=changes.get(
                "external_sources_enabled", current.external_sources_enabled
            ),
            informed_at=(
                current.informed_at
                if current.informed_at is not None
                else (now if informed else None)
            ),
            background_budget=(
                normalize_background_budget(provided_budget, base=current.background_budget)
                if provided_budget is not None
                else dict(current.background_budget)
            ),
            version=current.version + 1,
            updated_at=now,
            audit_ref=context.audit_ref,
        )
        persisted = self._repository.apply_settings_update(
            updated,
            expected_version=expected_version,
            revoke_lanes=tuple(
                lane
                for key, lane in (
                    ("incremental_enabled", "incremental"),
                    ("dreaming_enabled", "dreaming"),
                )
                if changes.get(key) is False
            ),
            receipt=LearningSettingReceipt(
                receipt_id=str(uuid4()),
                tenant_id=context.tenant_id,
                subject_ref=context.subject_ref,
                operation_key=operation_key,
                request_hash=digest,
                settings_version=updated.version,
                settings_json=updated.to_dict(),
                submitted_at=now,
                audit_ref=context.audit_ref,
            ),
        )
        return persisted

    def _get_or_initialize(
        self,
        context: TrustedPersonalContext,
        *,
        is_new_user: bool,
        informed: bool,
    ) -> LearningSettings:
        existing = self._repository.get_settings(context.tenant_id, context.subject_ref)
        if existing is not None:
            return existing
        return self._repository.insert_settings(
            default_settings(context, is_new_user=is_new_user, informed=informed, now=utc_now())
        )
