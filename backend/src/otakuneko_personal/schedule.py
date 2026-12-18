"""Authoritative Personal Schedule domain: timezone, deadline, repeat, and receipts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol, cast
from uuid import uuid4

from otakuneko_personal.contracts import TrustedPersonalContext
from otakuneko_personal.errors import (
    IdempotencyConflict,
    InvalidPersonalPayload,
    PersonalNotFound,
)
from otakuneko_personal.goals import (
    AccessAuthority,
    Goal,
    instant_in_zone,
    normalize_instant,
    require_text,
    validate_expected_version,
    validate_identifier,
    validate_operation_key,
    validate_time_zone,
)
from otakuneko_personal.settings import request_hash, require_scope, utc_now
from otakuneko_personal.types import PayloadField, TrustedPersonalTypeDefinition

SCHEDULE_SCHEMA_VERSION = "1.0"
SCHEDULE_READ_SCOPE = "personal.schedule.read"
SCHEDULE_WRITE_SCOPE = "personal.schedule.write"
SCHEDULE_STATUSES = frozenset({"scheduled", "completed", "cancelled"})
SCHEDULE_KINDS = frozenset({"once", "recurring"})
SYNC_TARGETS = frozenset({"media", "calendar"})
DEFAULT_SCHEDULE_LIMIT = 20
MAX_SCHEDULE_LIMIT = 51
DEFAULT_UPCOMING_DAYS = 7
MAX_UPCOMING_DAYS = 31
_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_REPEAT_FREQUENCIES = frozenset({"DAILY", "WEEKLY", "MONTHLY"})
_REPEAT_CLAUSES = ("FREQ", "INTERVAL", "BYDAY", "COUNT", "UNTIL")

SCHEDULE_TYPE = TrustedPersonalTypeDefinition(
    type_id="personal_schedule",
    type_version=1,
    owner_service="schedule",
    payload_schema=(
        PayloadField(name="title", value_type="string"),
        PayloadField(
            name="schedule_kind",
            value_type="string",
            allowed_values=tuple(sorted(SCHEDULE_KINDS)),
        ),
        PayloadField(name="starts_at", value_type="string"),
    ),
    allowed_operations=frozenset({"create", "update", "cancel", "sync"}),
)


class ScheduleRepositoryPort(Protocol):
    def get_goal(self, context: TrustedPersonalContext, goal_id: str) -> Goal | None: ...

    def get_schedule(
        self, context: TrustedPersonalContext, schedule_id: str
    ) -> Schedule | None: ...

    def list_schedules(
        self,
        context: TrustedPersonalContext,
        *,
        limit: int,
        status: str | None = None,
    ) -> tuple[Schedule, ...]: ...

    def list_upcoming_schedules(
        self,
        context: TrustedPersonalContext,
        *,
        starts_after: str,
        starts_before: str,
    ) -> tuple[Schedule, ...]: ...

    def get_schedule_receipt(
        self,
        context: TrustedPersonalContext,
        operation_key: str,
    ) -> ScheduleOperationReceipt | None: ...

    def apply_schedule_change(
        self,
        context: TrustedPersonalContext,
        *,
        schedule: Schedule,
        expected_version: int,
        operation_key: str,
        request_digest: str,
    ) -> ScheduleOperationReceipt: ...

    def get_sync_receipt(
        self,
        context: TrustedPersonalContext,
        operation_key: str,
    ) -> ScheduleSyncReceipt | None: ...

    def record_sync_request(
        self,
        context: TrustedPersonalContext,
        *,
        receipt: ScheduleSyncReceipt,
    ) -> ScheduleSyncReceipt: ...


@dataclass(frozen=True, slots=True)
class Schedule:
    schema_version: str
    schedule_id: str
    tenant_id: str
    subject_ref: str
    title: str
    schedule_kind: str
    starts_at: str
    duration_minutes: int
    time_zone: str
    repeat_rule: str | None
    deadline_at: str | None
    status: str
    goal_id: str | None
    version: int
    created_at: str
    updated_at: str
    audit_ref: str

    def __post_init__(self) -> None:
        if self.schema_version != SCHEDULE_SCHEMA_VERSION:
            raise InvalidPersonalPayload(
                f"unsupported schedule schema version {self.schema_version}"
            )
        if self.schedule_kind not in SCHEDULE_KINDS:
            raise InvalidPersonalPayload(f"unsupported schedule kind {self.schedule_kind}")
        if self.status not in SCHEDULE_STATUSES:
            raise InvalidPersonalPayload(f"unsupported schedule status {self.status}")
        if not 1 <= self.duration_minutes <= 1_440:
            raise InvalidPersonalPayload("duration_minutes must be between 1 and 1440")

    def local_start(self) -> str:
        return instant_in_zone(self.starts_at, self.time_zone)

    def local_deadline(self) -> str | None:
        if self.deadline_at is None:
            return None
        return instant_in_zone(self.deadline_at, self.time_zone)


@dataclass(frozen=True, slots=True)
class ScheduleOperationReceipt:
    schema_version: str
    receipt_id: str
    tenant_id: str
    subject_ref: str
    operation_key: str
    request_hash: str
    effect_id: str
    schedule_id: str
    schedule_version: int
    submitted_at: str
    audit_ref: str


@dataclass(frozen=True, slots=True)
class ScheduleSyncReceipt:
    schema_version: str
    receipt_id: str
    tenant_id: str
    subject_ref: str
    operation_key: str
    request_hash: str
    schedule_id: str
    sync_target: str
    sync_status: str
    requested_at: str
    audit_ref: str


def _parse_instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def validate_repeat_rule(value: object) -> str:
    """Validate the supported RRULE subset and return it in canonical clause order."""

    if not isinstance(value, str) or not value.strip():
        raise InvalidPersonalPayload("repeat_rule must be an RRULE string")
    text = value.strip()
    if not text.startswith("RRULE:"):
        raise InvalidPersonalPayload("repeat_rule must start with RRULE:")
    parts = [part.strip() for part in text[len("RRULE:") :].split(";") if part.strip()]
    if not parts:
        raise InvalidPersonalPayload("repeat_rule must define at least FREQ")
    values: dict[str, str] = {}
    for part in parts:
        name, separator, raw = part.partition("=")
        name = name.strip().upper()
        raw = raw.strip()
        if not separator or not name or not raw:
            raise InvalidPersonalPayload(f"invalid repeat rule clause {part}")
        if name not in _REPEAT_CLAUSES:
            raise InvalidPersonalPayload(f"unsupported repeat rule clause {name}")
        if name in values:
            raise InvalidPersonalPayload(f"duplicate repeat rule clause {name}")
        values[name] = raw
    frequency = values.get("FREQ", "").upper()
    if frequency not in _REPEAT_FREQUENCIES:
        raise InvalidPersonalPayload("repeat rule requires FREQ=DAILY, WEEKLY, or MONTHLY")
    values["FREQ"] = frequency
    if "INTERVAL" in values:
        interval = _bounded_integer(values["INTERVAL"], "INTERVAL", minimum=1, maximum=52)
        values["INTERVAL"] = str(interval)
    if "COUNT" in values and "UNTIL" in values:
        raise InvalidPersonalPayload("repeat rule cannot combine COUNT and UNTIL")
    if "COUNT" in values:
        count = _bounded_integer(values["COUNT"], "COUNT", minimum=1, maximum=1_000)
        values["COUNT"] = str(count)
    if "UNTIL" in values:
        values["UNTIL"] = normalize_instant(values["UNTIL"], "repeat rule UNTIL")
    if "BYDAY" in values:
        if frequency != "WEEKLY":
            raise InvalidPersonalPayload("repeat rule BYDAY requires FREQ=WEEKLY")
        days = [day.strip().upper() for day in values["BYDAY"].split(",") if day.strip()]
        if not days or len(set(days)) != len(days):
            raise InvalidPersonalPayload("repeat rule BYDAY must list unique weekdays")
        for day in days:
            if day not in _WEEKDAYS:
                raise InvalidPersonalPayload(f"invalid repeat rule weekday {day}")
        values["BYDAY"] = ",".join(days)
    canonical = ";".join(f"{name}={values[name]}" for name in _REPEAT_CLAUSES if name in values)
    return "RRULE:" + canonical


def _bounded_integer(value: str, field: str, *, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except ValueError as error:
        raise InvalidPersonalPayload(f"repeat rule {field} must be an integer") from error
    if not minimum <= number <= maximum:
        raise InvalidPersonalPayload(f"repeat rule {field} must be between {minimum} and {maximum}")
    return number


def _validate_duration(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 1_440:
        raise InvalidPersonalPayload("duration_minutes must be an integer between 1 and 1440")
    return value


def _validate_deadline(deadline_at: object, starts_at: str) -> str | None:
    if deadline_at is None:
        return None
    normalized = normalize_instant(deadline_at, "deadline_at")
    if _parse_instant(normalized) < _parse_instant(starts_at):
        raise InvalidPersonalPayload("deadline_at cannot precede starts_at")
    return normalized


class ScheduleService:
    """Owns Personal Schedule authority: create, CAS update, cancel, and sync receipts."""

    def __init__(
        self,
        repository: ScheduleRepositoryPort,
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
        starts_at: object,
        operation_key: object,
        time_zone: object = "UTC",
        duration_minutes: object = 60,
        schedule_kind: object = "once",
        repeat_rule: object = None,
        deadline_at: object = None,
        goal_id: object = None,
        schedule_id: object = None,
    ) -> tuple[Schedule, ScheduleOperationReceipt]:
        self._require(context, SCHEDULE_WRITE_SCOPE)
        key = validate_operation_key(operation_key)
        normalized_title = require_text(title, "title", max_length=200)
        normalized_start = normalize_instant(starts_at, "starts_at")
        normalized_zone = validate_time_zone(time_zone)
        normalized_duration = _validate_duration(duration_minutes)
        normalized_kind = self._validate_kind(schedule_kind)
        normalized_repeat = self._validate_repeat(normalized_kind, repeat_rule)
        normalized_deadline = _validate_deadline(deadline_at, normalized_start)
        normalized_goal = self._resolve_goal(
            context,
            None if goal_id is None else validate_identifier(goal_id, "goal_id"),
        )
        identifier = (
            str(uuid4()) if schedule_id is None else validate_identifier(schedule_id, "schedule_id")
        )
        digest = request_hash(
            {
                "operation": "schedule.create",
                "schedule_id": identifier,
                "title": normalized_title,
                "schedule_kind": normalized_kind,
                "starts_at": normalized_start,
                "duration_minutes": normalized_duration,
                "time_zone": normalized_zone,
                "repeat_rule": normalized_repeat,
                "deadline_at": normalized_deadline,
                "goal_id": normalized_goal,
            }
        )
        replay = self._replay(context, key, digest)
        if replay is not None:
            return self._load(context, replay.schedule_id), replay
        now = utc_now()
        schedule = Schedule(
            schema_version=SCHEDULE_SCHEMA_VERSION,
            schedule_id=identifier,
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            title=normalized_title,
            schedule_kind=normalized_kind,
            starts_at=normalized_start,
            duration_minutes=normalized_duration,
            time_zone=normalized_zone,
            repeat_rule=normalized_repeat,
            deadline_at=normalized_deadline,
            status="scheduled",
            goal_id=normalized_goal,
            version=1,
            created_at=now,
            updated_at=now,
            audit_ref=context.audit_ref,
        )
        receipt = self._repository.apply_schedule_change(
            context,
            schedule=schedule,
            expected_version=0,
            operation_key=key,
            request_digest=digest,
        )
        return schedule, receipt

    def update(
        self,
        context: TrustedPersonalContext,
        *,
        schedule_id: object,
        expected_version: object,
        changes: Mapping[str, object],
        operation_key: object,
    ) -> tuple[Schedule, ScheduleOperationReceipt]:
        self._require(context, SCHEDULE_WRITE_SCOPE)
        key = validate_operation_key(operation_key)
        version = validate_expected_version(expected_version)
        identifier = validate_identifier(schedule_id, "schedule_id")
        current = self._load(context, identifier)
        if current.status != "scheduled":
            raise InvalidPersonalPayload("only scheduled events can be changed")
        normalized = self._normalize_changes(context, current, changes)
        digest = request_hash(
            {
                "operation": "schedule.update",
                "schedule_id": identifier,
                "expected_version": version,
                "changes": normalized,
            }
        )
        replay = self._replay(context, key, digest)
        if replay is not None:
            return self._load(context, replay.schedule_id), replay
        updated = Schedule(
            schema_version=current.schema_version,
            schedule_id=current.schedule_id,
            tenant_id=current.tenant_id,
            subject_ref=current.subject_ref,
            title=cast(str, normalized.get("title", current.title)),
            schedule_kind=cast(str, normalized.get("schedule_kind", current.schedule_kind)),
            starts_at=cast(str, normalized.get("starts_at", current.starts_at)),
            duration_minutes=cast(
                int, normalized.get("duration_minutes", current.duration_minutes)
            ),
            time_zone=cast(str, normalized.get("time_zone", current.time_zone)),
            repeat_rule=cast(str | None, normalized.get("repeat_rule", current.repeat_rule)),
            deadline_at=cast(str | None, normalized.get("deadline_at", current.deadline_at)),
            status=current.status,
            goal_id=cast(str | None, normalized.get("goal_id", current.goal_id)),
            version=version + 1,
            created_at=current.created_at,
            updated_at=utc_now(),
            audit_ref=context.audit_ref,
        )
        receipt = self._repository.apply_schedule_change(
            context,
            schedule=updated,
            expected_version=version,
            operation_key=key,
            request_digest=digest,
        )
        return updated, receipt

    def cancel(
        self,
        context: TrustedPersonalContext,
        *,
        schedule_id: object,
        expected_version: object,
        operation_key: object,
    ) -> tuple[Schedule, ScheduleOperationReceipt]:
        self._require(context, SCHEDULE_WRITE_SCOPE)
        key = validate_operation_key(operation_key)
        version = validate_expected_version(expected_version)
        identifier = validate_identifier(schedule_id, "schedule_id")
        current = self._load(context, identifier)
        if current.status != "scheduled":
            raise InvalidPersonalPayload("only scheduled events can be cancelled")
        digest = request_hash(
            {
                "operation": "schedule.cancel",
                "schedule_id": identifier,
                "expected_version": version,
            }
        )
        replay = self._replay(context, key, digest)
        if replay is not None:
            return self._load(context, replay.schedule_id), replay
        cancelled = replace(
            current,
            status="cancelled",
            version=version + 1,
            updated_at=utc_now(),
            audit_ref=context.audit_ref,
        )
        receipt = self._repository.apply_schedule_change(
            context,
            schedule=cancelled,
            expected_version=version,
            operation_key=key,
            request_digest=digest,
        )
        return cancelled, receipt

    def request_media_calendar_sync(
        self,
        context: TrustedPersonalContext,
        *,
        schedule_id: object,
        target: object,
        operation_key: object,
        explicit_user_action: object = False,
    ) -> ScheduleSyncReceipt:
        self._require(context, SCHEDULE_WRITE_SCOPE)
        if explicit_user_action is not True:
            raise InvalidPersonalPayload(
                "media/calendar synchronization requires an explicit user action"
            )
        key = validate_operation_key(operation_key)
        identifier = validate_identifier(schedule_id, "schedule_id")
        if not isinstance(target, str) or target not in SYNC_TARGETS:
            raise InvalidPersonalPayload(f"unsupported sync target {target}")
        schedule = self._load(context, identifier)
        if schedule.status != "scheduled":
            raise InvalidPersonalPayload("only scheduled events can be synchronized")
        digest = request_hash(
            {
                "operation": "schedule.sync",
                "schedule_id": identifier,
                "target": target,
            }
        )
        existing = self._repository.get_sync_receipt(context, key)
        if existing is not None:
            if existing.request_hash != digest:
                raise IdempotencyConflict("schedule sync key was reused with different content")
            return existing
        receipt = ScheduleSyncReceipt(
            schema_version=SCHEDULE_SCHEMA_VERSION,
            receipt_id=str(uuid4()),
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            operation_key=key,
            request_hash=digest,
            schedule_id=identifier,
            sync_target=target,
            sync_status="requested",
            requested_at=utc_now(),
            audit_ref=context.audit_ref,
        )
        return self._repository.record_sync_request(context, receipt=receipt)

    def get(self, context: TrustedPersonalContext, schedule_id: object) -> Schedule:
        self._require(context, SCHEDULE_READ_SCOPE)
        return self._load(context, validate_identifier(schedule_id, "schedule_id"))

    def list(
        self,
        context: TrustedPersonalContext,
        *,
        limit: object = DEFAULT_SCHEDULE_LIMIT,
        status: object = None,
    ) -> tuple[Schedule, ...]:
        self._require(context, SCHEDULE_READ_SCOPE)
        if (
            not isinstance(limit, int)
            or isinstance(limit, bool)
            or not 1 <= limit <= MAX_SCHEDULE_LIMIT
        ):
            raise InvalidPersonalPayload(f"limit must be between 1 and {MAX_SCHEDULE_LIMIT}")
        if status is not None and (not isinstance(status, str) or status not in SCHEDULE_STATUSES):
            raise InvalidPersonalPayload(f"unsupported schedule status {status}")
        return self._repository.list_schedules(
            context,
            limit=limit,
            status=None if status is None else str(status),
        )

    def upcoming(
        self,
        context: TrustedPersonalContext,
        *,
        now: object = None,
        horizon_days: object = DEFAULT_UPCOMING_DAYS,
    ) -> tuple[Schedule, ...]:
        self._require(context, SCHEDULE_READ_SCOPE)
        if (
            not isinstance(horizon_days, int)
            or isinstance(horizon_days, bool)
            or not 1 <= horizon_days <= MAX_UPCOMING_DAYS
        ):
            raise InvalidPersonalPayload(f"horizon_days must be between 1 and {MAX_UPCOMING_DAYS}")
        instant = utc_now() if now is None else normalize_instant(now, "now")
        cutoff = (_parse_instant(instant) + timedelta(days=horizon_days)).astimezone(UTC)
        return self._repository.list_upcoming_schedules(
            context,
            starts_after=instant,
            starts_before=cutoff.isoformat().replace("+00:00", "Z"),
        )

    def _normalize_changes(
        self,
        context: TrustedPersonalContext,
        current: Schedule,
        changes: Mapping[str, object],
    ) -> dict[str, object]:
        if not isinstance(changes, Mapping) or not changes:
            raise InvalidPersonalPayload("changes must be a non-empty object")
        allowed = {
            "title",
            "schedule_kind",
            "starts_at",
            "duration_minutes",
            "time_zone",
            "repeat_rule",
            "deadline_at",
            "goal_id",
        }
        unknown = set(changes) - allowed
        if unknown:
            raise InvalidPersonalPayload(f"unsupported schedule change: {sorted(unknown)[0]}")
        title = (
            require_text(changes["title"], "title", max_length=200)
            if "title" in changes
            else current.title
        )
        starts_at = (
            normalize_instant(changes["starts_at"], "starts_at")
            if "starts_at" in changes
            else current.starts_at
        )
        time_zone = (
            validate_time_zone(changes["time_zone"])
            if "time_zone" in changes
            else current.time_zone
        )
        duration = (
            _validate_duration(changes["duration_minutes"])
            if "duration_minutes" in changes
            else current.duration_minutes
        )
        kind = (
            self._validate_kind(changes["schedule_kind"])
            if "schedule_kind" in changes
            else current.schedule_kind
        )
        repeat_source: object = changes.get("repeat_rule", current.repeat_rule)
        repeat = self._validate_repeat(kind, repeat_source)
        deadline = _validate_deadline(
            changes.get("deadline_at", current.deadline_at),
            starts_at,
        )
        goal_id = (
            self._resolve_goal(
                context,
                None
                if changes["goal_id"] is None
                else validate_identifier(changes["goal_id"], "goal_id"),
            )
            if "goal_id" in changes
            else current.goal_id
        )
        normalized: dict[str, object] = {
            "title": title,
            "schedule_kind": kind,
            "starts_at": starts_at,
            "duration_minutes": duration,
            "time_zone": time_zone,
            "repeat_rule": repeat,
            "deadline_at": deadline,
            "goal_id": goal_id,
        }
        return normalized

    def _validate_kind(self, value: object) -> str:
        if not isinstance(value, str) or value not in SCHEDULE_KINDS:
            raise InvalidPersonalPayload(f"unsupported schedule kind {value}")
        return value

    def _validate_repeat(self, kind: str, value: object) -> str | None:
        if kind == "recurring":
            if value is None:
                raise InvalidPersonalPayload("recurring schedules require repeat_rule")
            return validate_repeat_rule(value)
        if value is not None:
            raise InvalidPersonalPayload("one-off schedules cannot define repeat_rule")
        return None

    def _resolve_goal(
        self,
        context: TrustedPersonalContext,
        goal_id: str | None,
    ) -> str | None:
        if goal_id is None:
            return None
        if self._repository.get_goal(context, goal_id) is None:
            raise PersonalNotFound(f"goal {goal_id} was not found")
        return goal_id

    def _replay(
        self,
        context: TrustedPersonalContext,
        operation_key: str,
        digest: str,
    ) -> ScheduleOperationReceipt | None:
        receipt = self._repository.get_schedule_receipt(context, operation_key)
        if receipt is None:
            return None
        if receipt.request_hash != digest:
            raise IdempotencyConflict("schedule operation key was reused with different content")
        return receipt

    def _load(self, context: TrustedPersonalContext, schedule_id: str) -> Schedule:
        schedule = self._repository.get_schedule(context, schedule_id)
        if schedule is None:
            raise PersonalNotFound(f"schedule {schedule_id} was not found")
        return schedule

    def _require(self, context: TrustedPersonalContext, scope: str) -> None:
        require_scope(context, scope)
        if self._access_authority is not None:
            self._access_authority.ensure_current(context, scope)


__all__ = [
    "DEFAULT_SCHEDULE_LIMIT",
    "DEFAULT_UPCOMING_DAYS",
    "MAX_SCHEDULE_LIMIT",
    "MAX_UPCOMING_DAYS",
    "SCHEDULE_KINDS",
    "SCHEDULE_READ_SCOPE",
    "SCHEDULE_SCHEMA_VERSION",
    "SCHEDULE_STATUSES",
    "SCHEDULE_TYPE",
    "SCHEDULE_WRITE_SCOPE",
    "SYNC_TARGETS",
    "Schedule",
    "ScheduleOperationReceipt",
    "ScheduleRepositoryPort",
    "ScheduleService",
    "ScheduleSyncReceipt",
    "validate_repeat_rule",
]
