from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, is_dataclass
from datetime import UTC, datetime
from typing import Any, Protocol


class ServiceError(Exception):
    def __init__(
        self,
        code: str,
        *,
        current_revision: int | None = None,
        message: str | None = None,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.current_revision = current_revision
        self.message = message
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    principal_id: str
    principal_kind: str
    tenant_id: str
    scopes: frozenset[str]
    auth_method: str
    session_ref: str
    authorization_subject_ref: str | None = None
    delegation_ref: str | None = None


class ExternalIdentityAssertion(Protocol):
    issuer: str
    stable_subject: str
    auth_method: str


@dataclass(frozen=True, slots=True)
class ServiceRequestContext:
    principal_id: str
    principal_kind: str
    tenant_id: str
    scopes: frozenset[str]
    auth_method: str
    session_ref: str | None
    authorization_subject_ref: str | None
    request_id: str
    delegation_ref: str | None = None


@dataclass(frozen=True, slots=True)
class User:
    user_id: str
    tenant_id: str
    display_name: str
    status: str = "active"


@dataclass(frozen=True, slots=True)
class UserProfile:
    tenant_id: str
    owner_id: str
    display_name: str
    locale: str | None
    timezone: str | None
    revision: int


@dataclass(frozen=True, slots=True)
class DelegationGrant:
    delegation_id: str
    tenant_id: str
    owner_id: str
    delegate_principal_id: str
    scopes: frozenset[str]
    authorization_source: str
    audit_id: str
    expires_at: str


@dataclass(frozen=True, slots=True)
class LocalMedia:
    media_id: str
    tenant_id: str
    owner_id: str
    title: str
    media_type: str
    entity_kind: str
    revision: int


@dataclass(frozen=True, slots=True)
class LibraryProgressSummary:
    """Compact progress digest for a Library poster card."""

    kind: str
    unit_kind: str
    current: int | float
    total: int | None


@dataclass(frozen=True, slots=True)
class LibraryCommunityRating:
    """Community score shown on a Library poster card."""

    score: float
    scale_min: float
    scale_max: float
    provider: str
    vote_count: int | None


@dataclass(frozen=True, slots=True)
class LibraryItem:
    library_item_id: str
    tenant_id: str
    owner_id: str
    media_id: str
    status: str
    rating: int | None
    notes: str | None
    source: str
    revision: int
    tags: tuple[str, ...] = ()
    created_at: str = ""
    updated_at: str = ""
    media_title: str = ""
    media_type: str = "other"
    entity_kind: str = "work"
    custom_title: str | None = None
    media_title_source: str | None = None
    cover_url: str | None = None
    progress: LibraryProgressSummary | None = None
    community_rating: LibraryCommunityRating | None = None
    display_title: str | None = None
    bangumi_id: str | None = None
    pinned: bool = False


@dataclass(frozen=True, slots=True)
class LibraryPage:
    items: tuple[LibraryItem, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class LibraryLookupEntry:
    """Lightweight collection state for one media id."""

    media_id: str
    library_item_id: str
    status: str


@dataclass(frozen=True, slots=True)
class LibraryLookupResult:
    """Batch collection-state lookup used by search result cards."""

    items: tuple[LibraryLookupEntry, ...]


@dataclass(frozen=True, slots=True)
class CoverBackfillResult:
    """Outcome of a controlled missing-cover backfill run."""

    checked: int
    refreshed: int
    failed: int
    remaining: int


@dataclass(frozen=True, slots=True)
class ProgressRecord:
    progress_id: str
    tenant_id: str
    owner_id: str
    media_id: str
    kind: str
    unit_kind: str
    payload: Any
    revision: int
    last_source: str
    updated_at: str = ""


@dataclass(frozen=True, slots=True)
class ProgressUnitState:
    unit_media_id: str
    unit_kind: str
    state: str
    position: Any | None
    updated_at: str


@dataclass(frozen=True, slots=True)
class ProgressView:
    media_id: str
    records: tuple[ProgressRecord, ...]
    unit_states: tuple[ProgressUnitState, ...]
    episodic_episode_watched: int | None
    episodic_volume_watched: int | None


@dataclass(frozen=True, slots=True)
class MediaPlan:
    plan_id: str
    tenant_id: str
    owner_id: str
    media_id: str
    plan_kind: str
    payload: dict[str, Any]
    status: str
    revision: int
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True, slots=True)
class CalendarOccurrence:
    starts_at: str
    ends_at: str | None


@dataclass(frozen=True, slots=True)
class CalendarEntry:
    entry_id: str
    tenant_id: str
    owner_id: str
    media_id: str | None
    media_plan_id: str | None
    event_kind: str
    title: str | None
    starts_at: str
    ends_at: str | None
    timezone: str
    recurrence_rule: str | None
    status: str
    proposal_ref: str | None
    revision: int
    confirmed_at: str | None
    occurrences: tuple[CalendarOccurrence, ...] = ()


@dataclass(frozen=True, slots=True)
class ConsumptionActivity:
    activity_id: str
    tenant_id: str
    owner_id: str
    media_id: str
    activity_kind: str
    occurred_at: str
    quantity: float | None
    unit: str | None
    source: str
    request_key: str


# These grants come from the internal sync tool, never from the local user role.
SYNC_PREVIEW_SCOPE = "library.sync.preview"
SYNC_APPLY_SCOPE = "library.sync.apply"
# Tool-scoped local write grants. They are never part of ``USER_SCOPES``: the internal
# Harness adapter adds one only when the matching MCP tool grant is present, and every
# write Service call passes it as ``internal_scope`` so an internal identity cannot
# write without its own explicit grant.
LIBRARY_ITEM_WRITE_SCOPE = "library.item.write"
# Collection resolves an external provider identity and may materialize a Catalog
# row before adding the Library item, so it carries its own delegated grant. It is
# only minted for the matching MCP tool, never for a plain browser session.
LIBRARY_COLLECT_SCOPE = "library.collect"
PROGRESS_RECORD_WRITE_SCOPE = "progress.record.write"
PLAN_WRITE_SCOPE = "calendar.plan.write"
CALENDAR_EVENT_WRITE_SCOPE = "calendar.event.write"

USER_SCOPES = frozenset(
    {
        "catalog.read",
        "catalog.local.write",
        "library.read",
        "library.write",
        "sync.read",
        "sync.write",
        "sync.authorize",
        "progress.read",
        "progress.write",
        "calendar.read",
        "calendar.write",
        "calendar.propose",
        "profile.read",
        "profile.write",
        "settings.read",
        "settings.write",
        "identity.read",
        "identity.manage",
        "personal.memory.read",
        "personal.memory.write",
        "personal.memory.write.user_asserted",
        "personal.memory.confirm",
        "personal.memory.forget",
        "personal.memory.search",
        "personal.learning.read",
        "personal.learning.write",
        "personal.learning.incremental",
        "personal.learning.dreaming",
        "personal.task.read",
        "session:read",
        "personal.goal.read",
        "personal.goal.write",
        "personal.schedule.read",
        "personal.schedule.write",
    }
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def request_digest(value: Any) -> str:
    canonical = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def result_json(value: Any) -> str:
    def normalize(item: Any) -> Any:
        if is_dataclass(item) and not isinstance(item, type):
            return normalize(asdict(item))
        if isinstance(item, dict):
            return {str(key): normalize(entry) for key, entry in item.items()}
        if isinstance(item, (list, tuple)):
            return [normalize(entry) for entry in item]
        return item

    return json.dumps(
        normalize(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def parse_result(value: str) -> dict[str, Any]:
    decoded = json.loads(value)
    if not isinstance(decoded, dict):
        raise ServiceError("invalid_idempotency_result")
    return decoded


def as_iso(value: datetime | str) -> str:
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat()
