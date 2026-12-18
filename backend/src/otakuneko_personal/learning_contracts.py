from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

LEARNING_SETTINGS_SCHEMA_VERSION = "1.0"

LEARNING_SETTING_KEYS = frozenset(
    {
        "online_enabled",
        "incremental_enabled",
        "dreaming_enabled",
        "historical_lookback_enabled",
        "external_sources_enabled",
    }
)


def _normalize_budget(value: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("background budget must be a JSON object")
    return {str(key): item for key, item in value.items()}


@dataclass(frozen=True, slots=True)
class LearningSettings:
    """Persisted per-subject learning switches with an optimistic version."""

    schema_version: str
    tenant_id: str
    subject_ref: str
    online_enabled: bool
    incremental_enabled: bool
    dreaming_enabled: bool
    historical_lookback_enabled: bool
    external_sources_enabled: bool
    informed_at: str | None
    background_budget: Mapping[str, Any]
    version: int
    updated_at: str
    audit_ref: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "background_budget", _normalize_budget(self.background_budget))
        if self.schema_version != LEARNING_SETTINGS_SCHEMA_VERSION or self.version < 1:
            raise ValueError("invalid LearningSettings schema or version")
        for field in ("tenant_id", "subject_ref", "updated_at", "audit_ref"):
            if not str(getattr(self, field)).strip():
                raise ValueError(f"{field} must not be empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "tenant_id": self.tenant_id,
            "subject_ref": self.subject_ref,
            "online_enabled": self.online_enabled,
            "incremental_enabled": self.incremental_enabled,
            "dreaming_enabled": self.dreaming_enabled,
            "historical_lookback_enabled": self.historical_lookback_enabled,
            "external_sources_enabled": self.external_sources_enabled,
            "informed_at": self.informed_at,
            "background_budget": dict(self.background_budget),
            "version": self.version,
            "updated_at": self.updated_at,
            "audit_ref": self.audit_ref,
        }


@dataclass(frozen=True, slots=True)
class LearningSettingReceipt:
    receipt_id: str
    tenant_id: str
    subject_ref: str
    operation_key: str
    request_hash: str
    settings_version: int
    settings_json: Mapping[str, Any]
    submitted_at: str
    audit_ref: str
    schema_version: str = LEARNING_SETTINGS_SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class TaskQuerySubmissionRecord:
    query_key: str
    task_id: str
    query_id: str | None
    request_hash: str


@dataclass(frozen=True, slots=True)
class RunOutcomeRecord:
    run_id: str
    task_id: str
    status: Literal["terminal", "waiting", "unknown"]
    payload: Mapping[str, Any]
    observed_at: str
    audit_ref: str


@dataclass(frozen=True, slots=True)
class EvidenceProgressRecord:
    progress_id: str
    tenant_id: str
    subject_ref: str
    task_id: str
    evidence_id: str
    evidence_version: int
    source_ref_id: str
    analyzed_at: str
    audit_ref: str
