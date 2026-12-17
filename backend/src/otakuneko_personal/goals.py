"""Authoritative Personal Goal domain: CAS mutations, receipts, and scope checks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from otakuneko_personal.contracts import TrustedPersonalContext
from otakuneko_personal.errors import (
    IdempotencyConflict,
    InvalidPersonalPayload,
    PersonalNotFound,
    VersionConflict,
)
from otakuneko_personal.settings import request_hash, require_scope, utc_now
from otakuneko_personal.types import PayloadField, TrustedPersonalTypeDefinition

GOAL_SCHEMA_VERSION = "1.0"
GOAL_READ_SCOPE = "personal.goal.read"
GOAL_WRITE_SCOPE = "personal.goal.write"
GOAL_STATUSES = frozenset({"active", "paused", "completed", "archived"})
TERMINAL_GOAL_STATUSES = frozenset({"completed", "archived"})
GOAL_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    "active": frozenset({"paused", "completed", "archived"}),
    "paused": frozenset({"active", "completed", "archived"}),
    "completed": frozenset({"archived"}),
    "archived": frozenset(),
}
DEFAULT_GOAL_LIMIT = 20
MAX_GOAL_LIMIT = 51

GOAL_TYPE = TrustedPersonalTypeDefinition(
    type_id="personal_goal",
    type_version=1,
    owner_service="goal",
    payload_schema=(
        PayloadField(name="title", value_type="string"),
        PayloadField(
            name="status",
            value_type="string",
            allowed_values=tuple(sorted(GOAL_STATUSES)),
        ),
        PayloadField(name="progress", value_type="integer"),
    ),
    allowed_operations=frozenset({"create", "update", "archive"}),
)


class AccessAuthority(Protocol):
    """Live re-authorization check shared by the Goal and Schedule services."""

    def ensure_current(self, context: TrustedPersonalContext, scope: str) -> None: ...


class GoalRepositoryPort(Protocol):
    def get_goal(self, context: TrustedPersonalContext, goal_id: str) -> Goal | None: ...

    def list_goals(
        self,
        context: TrustedPersonalContext,
        *,
        limit: int,
        status: str | None = None,
    ) -> tuple[Goal, ...]: ...

    def list_overdue_goals(
        self,
        context: TrustedPersonalContext,
        *,
        now: str,
    ) -> tuple[Goal, ...]: ...

    def get_goal_receipt(
        self,
        context: TrustedPersonalContext,
        operation_key: str,
    ) -> GoalOperationReceipt | None: ...

    def apply_goal_change(
        self,
        context: TrustedPersonalContext,
        *,
        goal: Goal,
        expected_version: int,
        operation_key: str,
        request_digest: str,
    ) -> GoalOperationReceipt: ...


@dataclass(frozen=True, slots=True)
class Goal:
    schema_version: str
    goal_id: str
    tenant_id: str
    subject_ref: str
    title: str
    description: str
    status: str
    progress: int
    deadline_at: str | None
    time_zone: str
    version: int
    created_at: str
    updated_at: str
    audit_ref: str

    def __post_init__(self) -> None:
        if self.schema_version != GOAL_SCHEMA_VERSION:
            raise InvalidPersonalPayload(f"unsupported goal schema version {self.schema_version}")
        if self.status not in GOAL_STATUSES:
            raise InvalidPersonalPayload(f"unsupported goal status {self.status}")
        if not 0 <= self.progress <= 100:
            raise InvalidPersonalPayload("goal progress must be between 0 and 100")

    def local_deadline(self) -> str | None:
        if self.deadline_at is None:
            return None
        return instant_in_zone(self.deadline_at, self.time_zone)


@dataclass(frozen=True, slots=True)
class GoalOperationReceipt:
    schema_version: str
    receipt_id: str
    tenant_id: str
    subject_ref: str
    operation_key: str
    request_hash: str
    effect_id: str
    goal_id: str
    goal_version: int
    submitted_at: str
    audit_ref: str


def normalize_instant(value: object, field: str) -> str:
    """Validate an ISO-8601 instant and normalize it to UTC with a ``Z`` suffix."""

    if not isinstance(value, str) or not value.strip():
        raise InvalidPersonalPayload(f"{field} must be an ISO-8601 instant")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as error:
        raise InvalidPersonalPayload(f"{field} must be an ISO-8601 instant") from error
    if parsed.tzinfo is None:
        raise InvalidPersonalPayload(f"{field} must include a UTC offset")
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def validate_time_zone(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidPersonalPayload("time_zone must be an IANA time zone")
    name = value.strip()
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise InvalidPersonalPayload(f"unknown time zone {name}") from error
    return name


def instant_in_zone(instant: str, time_zone: str) -> str:
    parsed = datetime.fromisoformat(instant.replace("Z", "+00:00")).astimezone(ZoneInfo(time_zone))
    return parsed.isoformat()


def validate_progress(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
        raise InvalidPersonalPayload("goal progress must be an integer between 0 and 100")
    return value


def validate_identifier(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidPersonalPayload(f"{field} must be a UUID")
    try:
        return str(UUID(value.strip()))
    except ValueError as error:
        raise InvalidPersonalPayload(f"{field} must be a UUID") from error


def require_text(value: object, field: str, *, max_length: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidPersonalPayload(f"{field} must be a non-empty string")
    text = value.strip()
    if len(text) > max_length:
        raise InvalidPersonalPayload(f"{field} must be at most {max_length} characters")
    return text


def optional_text(value: object, field: str, *, max_length: int) -> str:
    if not isinstance(value, str):
        raise InvalidPersonalPayload(f"{field} must be a string")
    text = value.strip()
    if len(text) > max_length:
        raise InvalidPersonalPayload(f"{field} must be at most {max_length} characters")
    return text


def validate_operation_key(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidPersonalPayload("operation_key must be a non-empty string")
    if len(value) > 128:
        raise InvalidPersonalPayload("operation_key must be at most 128 characters")
    return value


def validate_expected_version(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise InvalidPersonalPayload("expected_version must be an integer greater than zero")
    return value


class GoalService:
    """Owns Personal Goal authority: create, CAS update, archive, and read views."""

    def __init__(
        self,
        repository: GoalRepositoryPort,
        *,
        access_authority: AccessAuthority | None = None,
    ) -> None:
        self._repository = repository
        self._access_authority = access_authority

    def create(
        self,
        context: TrustedPersonalContext,
        *,
        title: object,
        operation_key: object,
        description: object = "",
        progress: object = 0,
        deadline_at: object = None,
        time_zone: object = "UTC",
        goal_id: object = None,
    ) -> tuple[Goal, GoalOperationReceipt]:
        self._require(context, GOAL_WRITE_SCOPE)
        key = validate_operation_key(operation_key)
        normalized_title = require_text(title, "title", max_length=200)
        normalized_description = optional_text(description, "description", max_length=4_000)
        normalized_progress = validate_progress(progress)
        normalized_deadline = (
            None if deadline_at is None else normalize_instant(deadline_at, "deadline_at")
        )
        normalized_zone = validate_time_zone(time_zone)
        identifier = str(uuid4()) if goal_id is None else validate_identifier(goal_id, "goal_id")
        digest = request_hash(
            {
                "operation": "goal.create",
                "goal_id": identifier,
                "title": normalized_title,
                "description": normalized_description,
                "progress": normalized_progress,
                "deadline_at": normalized_deadline,
                "time_zone": normalized_zone,
            }
        )
        replay = self._replay(context, key, digest)
        if replay is not None:
            return self._load(context, replay.goal_id), replay
        now = utc_now()
        goal = Goal(
            schema_version=GOAL_SCHEMA_VERSION,
            goal_id=identifier,
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            title=normalized_title,
            description=normalized_description,
            status="active",
            progress=normalized_progress,
            deadline_at=normalized_deadline,
            time_zone=normalized_zone,
            version=1,
            created_at=now,
            updated_at=now,
            audit_ref=context.audit_ref,
        )
        receipt = self._repository.apply_goal_change(
            context,
            goal=goal,
            expected_version=0,
            operation_key=key,
            request_digest=digest,
        )
        return goal, receipt

    def update(
        self,
        context: TrustedPersonalContext,
        *,
        goal_id: object,
        expected_version: object,
        changes: Mapping[str, object],
        operation_key: object,
    ) -> tuple[Goal, GoalOperationReceipt]:
        self._require(context, GOAL_WRITE_SCOPE)
        key = validate_operation_key(operation_key)
        version = validate_expected_version(expected_version)
        identifier = validate_identifier(goal_id, "goal_id")
        current = self._load(context, identifier)
        normalized = self._normalize_changes(current, changes)
        digest = request_hash(
            {
                "operation": "goal.update",
                "goal_id": identifier,
                "expected_version": version,
                "changes": normalized,
            }
        )
        replay = self._replay(context, key, digest)
        if replay is not None:
            return self._load(context, replay.goal_id), replay
        now = utc_now()
        updated = Goal(
            schema_version=current.schema_version,
            goal_id=current.goal_id,
            tenant_id=current.tenant_id,
            subject_ref=current.subject_ref,
            title=cast(str, normalized.get("title", current.title)),
            description=cast(str, normalized.get("description", current.description)),
            status=cast(str, normalized.get("status", current.status)),
            progress=cast(int, normalized.get("progress", current.progress)),
            deadline_at=cast(str | None, normalized.get("deadline_at", current.deadline_at)),
            time_zone=cast(str, normalized.get("time_zone", current.time_zone)),
            version=version + 1,
            created_at=current.created_at,
            updated_at=now,
            audit_ref=context.audit_ref,
        )
        receipt = self._repository.apply_goal_change(
            context,
            goal=updated,
            expected_version=version,
            operation_key=key,
            request_digest=digest,
        )
        return updated, receipt

    def archive(
        self,
        context: TrustedPersonalContext,
        *,
        goal_id: object,
        expected_version: object,
        operation_key: object,
    ) -> tuple[Goal, GoalOperationReceipt]:
        self._require(context, GOAL_WRITE_SCOPE)
        key = validate_operation_key(operation_key)
        version = validate_expected_version(expected_version)
        identifier = validate_identifier(goal_id, "goal_id")
        current = self._load(context, identifier)
        if current.status != "archived":
            return self.update(
                context,
                goal_id=identifier,
                expected_version=version,
                changes={"status": "archived"},
                operation_key=key,
            )
        # Archiving an archived goal is a no-op: keep the revision unchanged.
        digest = request_hash(
            {
                "operation": "goal.update",
                "goal_id": identifier,
                "expected_version": version,
                "changes": {"status": "archived"},
            }
        )
        replay = self._replay(context, key, digest)
        if replay is not None:
            return self._load(context, replay.goal_id), replay
        if version != current.version:
            raise VersionConflict(current_version=current.version)
        receipt = self._repository.apply_goal_change(
            context,
            goal=current,
            expected_version=version,
            operation_key=key,
            request_digest=digest,
        )
        return current, receipt

    def get(self, context: TrustedPersonalContext, goal_id: object) -> Goal:
        self._require(context, GOAL_READ_SCOPE)
        return self._load(context, validate_identifier(goal_id, "goal_id"))

    def list(
        self,
        context: TrustedPersonalContext,
        *,
        limit: object = DEFAULT_GOAL_LIMIT,
        status: object = None,
    ) -> tuple[Goal, ...]:
        self._require(context, GOAL_READ_SCOPE)
        if (
            not isinstance(limit, int)
            or isinstance(limit, bool)
            or not 1 <= limit <= MAX_GOAL_LIMIT
        ):
            raise InvalidPersonalPayload(f"limit must be between 1 and {MAX_GOAL_LIMIT}")
        if status is not None and (not isinstance(status, str) or status not in GOAL_STATUSES):
            raise InvalidPersonalPayload(f"unsupported goal status {status}")
        return self._repository.list_goals(
            context,
            limit=limit,
            status=None if status is None else str(status),
        )

    def overdue(self, context: TrustedPersonalContext, *, now: object = None) -> tuple[Goal, ...]:
        self._require(context, GOAL_READ_SCOPE)
        instant = utc_now() if now is None else normalize_instant(now, "now")
        return self._repository.list_overdue_goals(context, now=instant)

    def _normalize_changes(
        self,
        current: Goal,
        changes: Mapping[str, object],
    ) -> dict[str, object]:
        if not isinstance(changes, Mapping) or not changes:
            raise InvalidPersonalPayload("changes must be a non-empty object")
        allowed = {"title", "description", "status", "progress", "deadline_at", "time_zone"}
        unknown = set(changes) - allowed
        if unknown:
            raise InvalidPersonalPayload(f"unsupported goal change: {sorted(unknown)[0]}")
        normalized: dict[str, object] = {}
        for name, value in changes.items():
            if name == "title":
                normalized[name] = require_text(value, "title", max_length=200)
            elif name == "description":
                normalized[name] = optional_text(value, "description", max_length=4_000)
            elif name == "status":
                if not isinstance(value, str) or value not in GOAL_STATUSES:
                    raise InvalidPersonalPayload(f"unsupported goal status {value}")
                if value != current.status and value not in GOAL_STATUS_TRANSITIONS[current.status]:
                    raise InvalidPersonalPayload(
                        f"goal status cannot move from {current.status} to {value}"
                    )
                normalized[name] = value
            elif name == "progress":
                normalized[name] = validate_progress(value)
            elif name == "deadline_at":
                normalized[name] = (
                    None if value is None else normalize_instant(value, "deadline_at")
                )
            elif name == "time_zone":
                normalized[name] = validate_time_zone(value)
        return normalized

    def _replay(
        self,
        context: TrustedPersonalContext,
        operation_key: str,
        digest: str,
    ) -> GoalOperationReceipt | None:
        receipt = self._repository.get_goal_receipt(context, operation_key)
        if receipt is None:
            return None
        if receipt.request_hash != digest:
            raise IdempotencyConflict("goal operation key was reused with different content")
        return receipt

    def _load(self, context: TrustedPersonalContext, goal_id: str) -> Goal:
        goal = self._repository.get_goal(context, goal_id)
        if goal is None:
            raise PersonalNotFound(f"goal {goal_id} was not found")
        return goal

    def _require(self, context: TrustedPersonalContext, scope: str) -> None:
        require_scope(context, scope)
        if self._access_authority is not None:
            self._access_authority.ensure_current(context, scope)


__all__ = [
    "AccessAuthority",
    "DEFAULT_GOAL_LIMIT",
    "GOAL_READ_SCOPE",
    "GOAL_SCHEMA_VERSION",
    "GOAL_STATUSES",
    "GOAL_STATUS_TRANSITIONS",
    "GOAL_TYPE",
    "GOAL_WRITE_SCOPE",
    "Goal",
    "GoalOperationReceipt",
    "GoalRepositoryPort",
    "GoalService",
    "MAX_GOAL_LIMIT",
    "TERMINAL_GOAL_STATUSES",
    "instant_in_zone",
    "normalize_instant",
    "optional_text",
    "require_text",
    "validate_expected_version",
    "validate_identifier",
    "validate_operation_key",
    "validate_progress",
    "validate_time_zone",
]
