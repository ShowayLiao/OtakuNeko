from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from otakuneko_services.context import (
    begin_idempotent_write,
    check_context_access,
    finish_idempotent_write,
)
from otakuneko_services.contracts import (
    CalendarEntry,
    CalendarOccurrence,
    ConsumptionActivity,
    MediaPlan,
    ServiceError,
    ServiceRequestContext,
    utc_now,
)
from otakuneko_services.ports import RepositorySet


def _date(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ServiceError("invalid_datetime") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ServiceError("invalid_datetime")
    return result.astimezone(UTC)


def _plan_scheduled_date(value: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ServiceError("invalid_media_plan")
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise ServiceError("invalid_media_plan") from exc
    return value


def _watch_plan_payload(payload: dict[str, Any]) -> None:
    """A watch plan is placed on one day by ``scheduled_date``.

    The weekly viewing plan filters plans by ``payload.scheduled_date``; a watch plan without
    a valid date would be stored but never shown, so it is rejected instead.
    """

    scheduled_date = payload.get("scheduled_date")
    if not isinstance(scheduled_date, str):
        raise ServiceError("invalid_media_plan")
    _plan_scheduled_date(scheduled_date)


def _timezone(value: str) -> None:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ServiceError("invalid_timezone") from exc


def _recurrence(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ServiceError("invalid_recurrence")
    fields = value.split(";")
    parts: dict[str, str] = {}
    for field in fields:
        if "=" not in field:
            raise ServiceError("invalid_recurrence")
        key, item = field.split("=", 1)
        if key in parts:
            raise ServiceError("invalid_recurrence")
        parts[key] = item
    if parts.get("FREQ") != "WEEKLY" or set(parts) - {"FREQ", "BYDAY", "UNTIL", "COUNT"}:
        raise ServiceError("invalid_recurrence")
    if "UNTIL" in parts and "COUNT" in parts:
        raise ServiceError("invalid_recurrence")
    if "BYDAY" in parts:
        days = parts["BYDAY"].split(",")
        if (
            not days
            or any(day not in {"MO", "TU", "WE", "TH", "FR", "SA", "SU"} for day in days)
            or len(set(days)) != len(days)
        ):
            raise ServiceError("invalid_recurrence")
    if "COUNT" in parts and (not parts["COUNT"].isdigit() or int(parts["COUNT"]) <= 0):
        raise ServiceError("invalid_recurrence")
    if "UNTIL" in parts:
        if not re.fullmatch(r"\d{8}T\d{6}Z", parts["UNTIL"]):
            raise ServiceError("invalid_recurrence")
        try:
            datetime.strptime(parts["UNTIL"], "%Y%m%dT%H%M%SZ")
        except ValueError as exc:
            raise ServiceError("invalid_recurrence") from exc
    return value


def _plan(row: dict[str, Any]) -> MediaPlan:
    return MediaPlan(
        str(row["plan_id"]),
        str(row["tenant_id"]),
        str(row["owner_id"]),
        str(row["media_id"]),
        str(row["plan_kind"]),
        row["payload"],
        str(row["status"]),
        int(row["revision"]),
        row["created_at"].isoformat()
        if hasattr(row["created_at"], "isoformat")
        else str(row["created_at"]),
        row["updated_at"].isoformat()
        if hasattr(row["updated_at"], "isoformat")
        else str(row["updated_at"]),
    )


def _plan_result(row: dict[str, Any]) -> MediaPlan:
    return MediaPlan(**row)


def _entry(row: dict[str, Any]) -> CalendarEntry:
    starts = row["starts_at"]
    ends = row["ends_at"]
    confirmed = row["confirmed_at"]
    return CalendarEntry(
        str(row["entry_id"]),
        str(row["tenant_id"]),
        str(row["owner_id"]),
        str(row["media_id"]) if row["media_id"] else None,
        str(row["media_plan_id"]) if row["media_plan_id"] else None,
        str(row["event_kind"]),
        row["title"],
        starts.isoformat() if isinstance(starts, datetime) else str(starts),
        ends.isoformat() if isinstance(ends, datetime) else str(ends) if ends else None,
        str(row["timezone"]),
        row["recurrence_rule"],
        str(row["status"]),
        row["proposal_ref"],
        int(row["revision"]),
        confirmed.isoformat()
        if isinstance(confirmed, datetime)
        else str(confirmed)
        if confirmed
        else None,
    )


def _entry_result(row: dict[str, Any]) -> CalendarEntry:
    value = dict(row)
    value["occurrences"] = tuple(
        item if isinstance(item, CalendarOccurrence) else CalendarOccurrence(**item)
        for item in value.get("occurrences", ())
    )
    return CalendarEntry(**value)


_WEEKDAY = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def _occurrences(
    entry: CalendarEntry, range_start: datetime, range_end: datetime
) -> tuple[CalendarOccurrence, ...]:
    start_utc = _date(entry.starts_at)
    end_utc = _date(entry.ends_at) if entry.ends_at else None
    if entry.recurrence_rule is None:
        if range_start <= start_utc < range_end:
            return (
                CalendarOccurrence(start_utc.isoformat(), end_utc.isoformat() if end_utc else None),
            )
        return ()

    zone = ZoneInfo(entry.timezone)
    start_local = start_utc.astimezone(zone)
    first_monday = start_local.date() - timedelta(days=start_local.weekday())
    local_start_date = range_start.astimezone(zone).date()
    local_end_date = range_end.astimezone(zone).date()
    first_week = max(0, (local_start_date - first_monday).days // 7 - 1)
    last_week = max(0, (local_end_date - first_monday).days // 7 + 1)
    parts = dict(field.split("=", 1) for field in entry.recurrence_rule.split(";"))
    weekdays = sorted({_WEEKDAY[day] for day in parts.get("BYDAY", "").split(",") if day})
    if not weekdays:
        weekdays = [start_local.weekday()]
    until = None
    if "UNTIL" in parts:
        try:
            until = datetime.strptime(parts["UNTIL"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError as exc:
            raise ServiceError("invalid_recurrence") from exc
    count_limit = int(parts["COUNT"]) if "COUNT" in parts else None
    duration = end_utc - start_utc if end_utc else None
    results: list[CalendarOccurrence] = []
    week_zero_dates = [start_local]
    if "BYDAY" in parts:
        for weekday in weekdays:
            candidate_date = first_monday + timedelta(days=weekday)
            candidate = datetime.combine(candidate_date, start_local.timetz(), tzinfo=zone)
            if candidate > start_local:
                week_zero_dates.append(candidate)
    for week in range(first_week, last_week + 1):
        if week == 0:
            candidates = week_zero_dates
            ordinal_before = 0
        else:
            ordinal_before = len(week_zero_dates) + (week - 1) * len(weekdays)
            candidates = [
                datetime.combine(
                    first_monday + timedelta(weeks=week, days=weekday),
                    start_local.timetz(),
                    tzinfo=zone,
                )
                for weekday in weekdays
            ]
        for index, local_start in enumerate(candidates):
            ordinal = ordinal_before + index + 1
            occurrence_start = local_start.astimezone(UTC)
            if count_limit is not None and ordinal > count_limit:
                continue
            if until is not None and occurrence_start > until:
                continue
            if range_start <= occurrence_start < range_end:
                if len(results) >= 366:
                    raise ServiceError("invalid_arguments")
                occurrence_end = occurrence_start + duration if duration is not None else None
                results.append(
                    CalendarOccurrence(
                        occurrence_start.isoformat(),
                        occurrence_end.isoformat() if occurrence_end else None,
                    )
                )
    return tuple(results)


def _activity(row: dict[str, Any]) -> ConsumptionActivity:
    occurred = row["occurred_at"]
    return ConsumptionActivity(
        str(row["activity_id"]),
        str(row["tenant_id"]),
        str(row["owner_id"]),
        str(row["media_id"]),
        str(row["activity_kind"]),
        occurred.isoformat() if isinstance(occurred, datetime) else str(occurred),
        float(row["quantity"]) if row["quantity"] is not None else None,
        str(row["unit"]) if row["unit"] is not None else None,
        str(row["source"]),
        str(row["request_key"]),
    )


def _activity_result(row: dict[str, Any]) -> ConsumptionActivity:
    return ConsumptionActivity(**row)


class MediaPlanService:
    def __init__(self, repositories: RepositorySet) -> None:
        self.repositories = repositories

    async def create(
        self,
        context: ServiceRequestContext,
        media_id: str,
        plan_kind: str,
        payload: dict[str, Any],
        *,
        expected_revision: int = 0,
        request_key: str,
        internal_scope: str | None = None,
    ) -> MediaPlan:
        if expected_revision != 0 or not 1 <= len(plan_kind) <= 64 or not isinstance(payload, dict):
            raise ServiceError("invalid_media_plan")
        if plan_kind == "watch":
            _watch_plan_payload(payload)
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {
            "media_id": media_id,
            "plan_kind": plan_kind,
            "payload": payload,
            "expected_revision": expected_revision,
        }
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.write"
            )
            if tx.get_visible_media(context.tenant_id, owner_id, media_id) is None:
                raise ServiceError("not_found")
            replay = begin_idempotent_write(
                tx,
                context,
                action="plan.create",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return _plan_result(replay)
            now = utc_now().isoformat()
            plan = MediaPlan(
                str(uuid4()),
                context.tenant_id,
                owner_id,
                media_id,
                plan_kind,
                payload,
                "planned",
                1,
                now,
                now,
            )
            tx.create_media_plan(
                plan.plan_id, context.tenant_id, owner_id, media_id, plan_kind, payload, now
            )
            finish_idempotent_write(
                tx,
                context,
                action="plan.create",
                request_key=request_key,
                arguments=args,
                result={field: getattr(plan, field) for field in plan.__dataclass_fields__},
                internal_scope=internal_scope,
            )
            return plan

    async def get(self, context: ServiceRequestContext, plan_id: str) -> MediaPlan:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.read"
            )
            row = tx.get_media_plan(context.tenant_id, owner_id, plan_id)
        if row is None:
            raise ServiceError("not_found")
        return _plan(row)

    async def list_plans(
        self,
        context: ServiceRequestContext,
        *,
        media_id: str | None = None,
        status: str | None = None,
        plan_kind: str | None = None,
        scheduled_from: str | None = None,
        scheduled_to: str | None = None,
        limit: int = 100,
    ) -> list[MediaPlan]:
        statuses = {"planned", "active", "on_hold", "completed", "cancelled"}
        if not 1 <= limit <= 100 or status is not None and status not in statuses:
            raise ServiceError("invalid_media_plan")
        if plan_kind is not None and not 1 <= len(plan_kind) <= 64:
            raise ServiceError("invalid_media_plan")
        if scheduled_from is not None:
            _plan_scheduled_date(scheduled_from)
        if scheduled_to is not None:
            _plan_scheduled_date(scheduled_to)
        if (
            scheduled_from is not None
            and scheduled_to is not None
            and scheduled_from > scheduled_to
        ):
            raise ServiceError("invalid_media_plan")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.read"
            )
            if (
                media_id is not None
                and tx.get_visible_media(context.tenant_id, owner_id, media_id) is None
            ):
                raise ServiceError("not_found")
            rows = tx.list_media_plans(
                context.tenant_id,
                owner_id,
                media_id=media_id,
                status=status,
                plan_kind=plan_kind,
                scheduled_from=scheduled_from,
                scheduled_to=scheduled_to,
                limit=limit,
            )
        return [_plan(row) for row in rows]

    async def update(
        self,
        context: ServiceRequestContext,
        plan_id: str,
        patch: dict[str, Any],
        *,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> MediaPlan:
        if not patch or set(patch) - {"plan_kind", "payload", "status"}:
            raise ServiceError("invalid_media_plan")
        statuses = {"planned", "active", "on_hold", "completed", "cancelled"}
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"plan_id": plan_id, "patch": patch, "expected_revision": expected_revision}
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.write"
            )
            replay = begin_idempotent_write(
                tx,
                context,
                action="plan.update",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return _plan_result(replay)
            current = tx.get_media_plan(context.tenant_id, owner_id, plan_id)
            if current is None:
                raise ServiceError("not_found")
            if int(current["revision"]) != expected_revision:
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            plan_kind = patch.get("plan_kind", current["plan_kind"])
            payload = patch.get("payload", current["payload"])
            status = patch.get("status", current["status"])
            if not isinstance(plan_kind, str) or not 1 <= len(plan_kind) <= 64:
                raise ServiceError("invalid_media_plan")
            if (
                not isinstance(payload, dict)
                or not isinstance(status, str)
                or status not in statuses
            ):
                raise ServiceError("invalid_media_plan")
            if plan_kind == "watch":
                _watch_plan_payload(payload)
            now = utc_now().isoformat()
            if (
                tx.update_media_plan(
                    context.tenant_id,
                    owner_id,
                    plan_id,
                    plan_kind,
                    payload,
                    status,
                    expected_revision,
                    now,
                )
                != 1
            ):
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            row = tx.get_media_plan(context.tenant_id, owner_id, plan_id)
            if row is None:
                raise ServiceError("not_found")
            result = _plan(row)
            finish_idempotent_write(
                tx,
                context,
                action="plan.update",
                request_key=request_key,
                arguments=args,
                result={field: getattr(result, field) for field in result.__dataclass_fields__},
                internal_scope=internal_scope,
            )
            return result

    async def delete(
        self,
        context: ServiceRequestContext,
        plan_id: str,
        *,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> None:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"plan_id": plan_id, "expected_revision": expected_revision}
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.write"
            )
            replay = begin_idempotent_write(
                tx,
                context,
                action="plan.delete",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return
            plan = tx.get_media_plan(context.tenant_id, owner_id, plan_id)
            if plan is None:
                raise ServiceError("not_found")
            if int(plan["revision"]) != expected_revision:
                raise ServiceError("revision_mismatch", current_revision=int(plan["revision"]))
            if tx.delete_media_plan(context.tenant_id, owner_id, plan_id, expected_revision) != 1:
                raise ServiceError("revision_mismatch", current_revision=int(plan["revision"]))
            finish_idempotent_write(
                tx,
                context,
                action="plan.delete",
                request_key=request_key,
                arguments=args,
                result={"deleted": True},
                internal_scope=internal_scope,
            )


class CalendarService:
    def __init__(self, repositories: RepositorySet) -> None:
        self.repositories = repositories
        self.plans = MediaPlanService(repositories)

    async def create_plan(
        self,
        context: ServiceRequestContext,
        media_id: str,
        plan_kind: str,
        payload: dict[str, Any],
        *,
        request_key: str,
        internal_scope: str | None = None,
    ) -> MediaPlan:
        return await self.plans.create(
            context,
            media_id,
            plan_kind,
            payload,
            expected_revision=0,
            request_key=request_key,
            internal_scope=internal_scope,
        )

    async def update_plan(
        self,
        context: ServiceRequestContext,
        plan_id: str,
        patch: dict[str, Any],
        *,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> MediaPlan:
        return await self.plans.update(
            context,
            plan_id,
            patch,
            expected_revision=expected_revision,
            request_key=request_key,
            internal_scope=internal_scope,
        )

    async def list_plans(
        self,
        context: ServiceRequestContext,
        *,
        media_id: str | None = None,
        status: str | None = None,
        plan_kind: str | None = None,
        scheduled_from: str | None = None,
        scheduled_to: str | None = None,
        limit: int = 100,
    ) -> list[MediaPlan]:
        return await self.plans.list_plans(
            context,
            media_id=media_id,
            status=status,
            plan_kind=plan_kind,
            scheduled_from=scheduled_from,
            scheduled_to=scheduled_to,
            limit=limit,
        )

    async def get_plan(self, context: ServiceRequestContext, plan_id: str) -> MediaPlan:
        return await self.plans.get(context, plan_id)

    async def delete_plan(
        self,
        context: ServiceRequestContext,
        plan_id: str,
        *,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> None:
        await self.plans.delete(
            context,
            plan_id,
            expected_revision=expected_revision,
            request_key=request_key,
            internal_scope=internal_scope,
        )

    async def create_entry(
        self,
        context: ServiceRequestContext,
        *,
        event_kind: str,
        title: str | None,
        starts_at: str,
        timezone: str,
        media_id: str | None = None,
        media_plan_id: str | None = None,
        ends_at: str | None = None,
        recurrence_rule: str | None = None,
        proposal_ref: str | None = None,
        request_key: str,
    ) -> CalendarEntry:
        if event_kind == "user_event":
            if title is None:
                raise ServiceError("invalid_calendar_entry")
            return await self.create_user_event(
                context,
                title=title,
                starts_at=starts_at,
                timezone=timezone,
                media_id=media_id,
                media_plan_id=media_plan_id,
                ends_at=ends_at,
                recurrence_rule=recurrence_rule,
                request_key=request_key,
            )
        if event_kind == "agent_proposal":
            return await self.propose_event(
                context,
                title=title,
                starts_at=starts_at,
                timezone=timezone,
                media_id=media_id,
                media_plan_id=media_plan_id,
                ends_at=ends_at,
                recurrence_rule=recurrence_rule,
                proposal_ref=proposal_ref,
                request_key=request_key,
            )
        raise ServiceError("invalid_calendar_entry")

    async def confirm_entry(
        self,
        context: ServiceRequestContext,
        entry_id: str,
        *,
        expected_revision: int,
        decision: str = "accept",
        request_key: str,
    ) -> CalendarEntry:
        return await self.confirm_proposal(
            context,
            entry_id,
            expected_revision=expected_revision,
            decision=decision,
            request_key=request_key,
        )

    async def list_entries(
        self,
        context: ServiceRequestContext,
        starts_at: str,
        ends_at: str,
        *,
        include_proposals: bool = True,
    ) -> list[CalendarEntry]:
        start = _date(starts_at)
        end = _date(ends_at)
        if end <= start or end - start > timedelta(days=366):
            raise ServiceError("invalid_arguments")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.read"
            )
            rows = tx.list_calendar_entries(
                context.tenant_id,
                owner_id,
                start.isoformat(),
                end.isoformat(),
                include_proposals=include_proposals,
            )
        results: list[CalendarEntry] = []
        occurrence_total = 0
        for row in rows:
            entry = _entry(row)
            occurrences = _occurrences(entry, start, end)
            occurrence_total += len(occurrences)
            if occurrence_total > 366:
                raise ServiceError("invalid_arguments")
            if occurrences:
                results.append(replace(entry, occurrences=occurrences))
        results.sort(key=lambda item: (item.occurrences[0].starts_at, item.entry_id))
        return results

    async def update_entry(
        self,
        context: ServiceRequestContext,
        entry_id: str,
        patch: dict[str, Any],
        *,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> CalendarEntry:
        allowed = {
            "title",
            "starts_at",
            "ends_at",
            "timezone",
            "media_id",
            "media_plan_id",
            "recurrence_rule",
        }
        if not patch or set(patch) - allowed:
            raise ServiceError("invalid_calendar_entry")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"entry_id": entry_id, "patch": patch, "expected_revision": expected_revision}
        with self.repositories.transaction() as tx:
            scope = "calendar.propose" if context.delegation_ref else "calendar.write"
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope=scope
            )
            current = tx.get_calendar_entry(context.tenant_id, owner_id, entry_id)
            if current is None:
                raise ServiceError("not_found")
            if context.delegation_ref and current["event_kind"] != "agent_proposal":
                raise ServiceError("not_found")
            replay = begin_idempotent_write(
                tx,
                context,
                action="calendar.update_entry",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return _entry_result(replay)
            if current["event_kind"] not in {"user_event", "agent_proposal"}:
                raise ServiceError("invalid_calendar_transition")
            if current["status"] == "cancelled":
                raise ServiceError("invalid_calendar_transition")
            if int(current["revision"]) != expected_revision:
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            media_id = patch.get("media_id", current["media_id"])
            title = patch.get("title", current["title"])
            if title is not None:
                if not isinstance(title, str):
                    raise ServiceError("invalid_calendar_entry")
                title = title.strip()
                if not title or len(title) > 512:
                    raise ServiceError("invalid_calendar_entry")
            elif current["event_kind"] == "user_event" or media_id is None:
                raise ServiceError("invalid_calendar_entry")
            media_plan_id = patch.get("media_plan_id", current["media_plan_id"])
            if media_id is not None and (
                not isinstance(media_id, str)
                or tx.get_visible_media(context.tenant_id, owner_id, media_id) is None
            ):
                raise ServiceError("not_found")
            if (
                media_plan_id is not None
                and tx.get_media_plan(context.tenant_id, owner_id, media_plan_id) is None
            ):
                raise ServiceError("not_found")
            if media_id is None and not title:
                raise ServiceError("invalid_calendar_entry")
            starts = _date(str(patch.get("starts_at", current["starts_at"])))
            ends_value = patch.get("ends_at", current["ends_at"])
            ends = _date(str(ends_value)) if ends_value is not None else None
            if ends is not None and ends <= starts:
                raise ServiceError("invalid_calendar_entry")
            timezone = patch.get("timezone", current["timezone"])
            if not isinstance(timezone, str):
                raise ServiceError("invalid_timezone")
            _timezone(timezone)
            recurrence = _recurrence(patch.get("recurrence_rule", current["recurrence_rule"]))
            if (
                tx.update_calendar_details(
                    context.tenant_id,
                    owner_id,
                    entry_id,
                    title=title,
                    media_id=media_id,
                    media_plan_id=media_plan_id,
                    starts_at=starts.isoformat(),
                    ends_at=ends.isoformat() if ends else None,
                    timezone=timezone,
                    recurrence_rule=recurrence,
                    expected_revision=expected_revision,
                    now=utc_now().isoformat(),
                )
                != 1
            ):
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            row = tx.get_calendar_entry(context.tenant_id, owner_id, entry_id)
            if row is None:
                raise ServiceError("not_found")
            result = _entry(row)
            finish_idempotent_write(
                tx,
                context,
                action="calendar.update_entry",
                request_key=request_key,
                arguments=args,
                result={field: getattr(result, field) for field in result.__dataclass_fields__},
                internal_scope=internal_scope,
            )
            return result

    async def create_user_event(
        self,
        context: ServiceRequestContext,
        *,
        title: str,
        starts_at: str,
        timezone: str,
        media_id: str | None = None,
        media_plan_id: str | None = None,
        ends_at: str | None = None,
        recurrence_rule: str | None = None,
        request_key: str,
        internal_scope: str | None = None,
    ) -> CalendarEntry:
        clean_title = title.strip()
        if not clean_title or len(clean_title) > 512:
            raise ServiceError("invalid_calendar_entry")
        starts = _date(starts_at)
        ends = _date(ends_at) if ends_at else None
        if ends is not None and ends <= starts:
            raise ServiceError("invalid_calendar_entry")
        _timezone(timezone)
        recurrence = _recurrence(recurrence_rule)
        owner_id = context.authorization_subject_ref
        if (
            not owner_id
            or context.principal_kind != "user"
            or context.principal_id != owner_id
            or context.delegation_ref
        ):
            raise ServiceError("permission_denied")
        args = {
            "title": clean_title,
            "starts_at": starts.isoformat(),
            "ends_at": ends.isoformat() if ends else None,
            "timezone": timezone,
            "media_id": media_id,
            "media_plan_id": media_plan_id,
            "recurrence_rule": recurrence,
        }
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.write"
            )
            if media_id and tx.get_visible_media(context.tenant_id, owner_id, media_id) is None:
                raise ServiceError("not_found")
            if (
                media_plan_id
                and tx.get_media_plan(context.tenant_id, owner_id, media_plan_id) is None
            ):
                raise ServiceError("not_found")
            replay = begin_idempotent_write(
                tx,
                context,
                action="calendar.create_user_event",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return _entry_result(replay)
            now = utc_now().isoformat()
            confirmed = now
            entry = CalendarEntry(
                str(uuid4()),
                context.tenant_id,
                owner_id,
                media_id,
                media_plan_id,
                "user_event",
                clean_title,
                starts.isoformat(),
                ends.isoformat() if ends else None,
                timezone,
                recurrence,
                "confirmed",
                None,
                1,
                confirmed,
            )
            tx.create_calendar_entry(
                entry.entry_id,
                context.tenant_id,
                owner_id,
                media_id,
                media_plan_id,
                entry.event_kind,
                entry.title,
                entry.starts_at,
                entry.ends_at,
                timezone,
                recurrence,
                entry.status,
                None,
                now,
                confirmed,
            )
            finish_idempotent_write(
                tx,
                context,
                action="calendar.create_user_event",
                request_key=request_key,
                arguments=args,
                result={field: getattr(entry, field) for field in entry.__dataclass_fields__},
                internal_scope=internal_scope,
            )
            return entry

    async def propose_event(
        self,
        context: ServiceRequestContext,
        *,
        title: str | None,
        starts_at: str,
        timezone: str,
        media_id: str | None = None,
        media_plan_id: str | None = None,
        ends_at: str | None = None,
        recurrence_rule: str | None = None,
        proposal_ref: str | None = None,
        request_key: str,
    ) -> CalendarEntry:
        if title is not None and not isinstance(title, str):
            raise ServiceError("invalid_calendar_entry")
        clean_title = title.strip() if title is not None else None
        starts = _date(starts_at)
        ends = _date(ends_at) if ends_at else None
        if ends is not None and ends <= starts:
            raise ServiceError("invalid_calendar_entry")
        _timezone(timezone)
        recurrence = _recurrence(recurrence_rule)
        if (
            (clean_title is not None and (not clean_title or len(clean_title) > 512))
            or (media_id is None and clean_title is None)
            or context.delegation_ref is None
        ):
            raise ServiceError("permission_denied")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {
            "title": clean_title,
            "starts_at": starts.isoformat(),
            "timezone": timezone,
            "media_id": media_id,
            "media_plan_id": media_plan_id,
            "ends_at": ends.isoformat() if ends else None,
            "recurrence_rule": recurrence,
            "proposal_ref": proposal_ref,
        }
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner_id,
                scope="calendar.propose",
            )
            if media_id and tx.get_visible_media(context.tenant_id, owner_id, media_id) is None:
                raise ServiceError("not_found")
            if (
                media_plan_id
                and tx.get_media_plan(context.tenant_id, owner_id, media_plan_id) is None
            ):
                raise ServiceError("not_found")
            replay = begin_idempotent_write(
                tx,
                context,
                action="calendar.propose_event",
                request_key=request_key,
                arguments=args,
            )
            if replay is not None:
                return _entry_result(replay)
            now = utc_now().isoformat()
            entry = CalendarEntry(
                str(uuid4()),
                context.tenant_id,
                owner_id,
                media_id,
                media_plan_id,
                "agent_proposal",
                clean_title,
                starts.isoformat(),
                ends.isoformat() if ends else None,
                timezone,
                recurrence,
                "proposed",
                proposal_ref,
                1,
                None,
            )
            tx.create_calendar_entry(
                entry.entry_id,
                context.tenant_id,
                owner_id,
                media_id,
                media_plan_id,
                entry.event_kind,
                entry.title,
                entry.starts_at,
                entry.ends_at,
                timezone,
                recurrence,
                entry.status,
                proposal_ref,
                now,
                None,
            )
            finish_idempotent_write(
                tx,
                context,
                action="calendar.propose_event",
                request_key=request_key,
                arguments=args,
                result={field: getattr(entry, field) for field in entry.__dataclass_fields__},
            )
            return entry

    async def confirm_proposal(
        self,
        context: ServiceRequestContext,
        entry_id: str,
        *,
        expected_revision: int,
        decision: str = "accept",
        request_key: str,
    ) -> CalendarEntry:
        if decision not in {"accept", "reject"}:
            raise ServiceError("invalid_calendar_decision")
        owner_id = context.authorization_subject_ref
        if (
            not owner_id
            or context.principal_kind != "user"
            or context.principal_id != owner_id
            or context.delegation_ref
        ):
            raise ServiceError("permission_denied")
        args = {
            "entry_id": entry_id,
            "expected_revision": expected_revision,
            "decision": decision,
        }
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.write"
            )
            current = tx.get_calendar_entry(context.tenant_id, owner_id, entry_id)
            if current is None:
                raise ServiceError("not_found")
            replay = begin_idempotent_write(
                tx,
                context,
                action="calendar.confirm_proposal",
                request_key=request_key,
                arguments=args,
            )
            if replay is not None:
                return _entry_result(replay)
            if current["event_kind"] != "agent_proposal" or current["status"] != "proposed":
                raise ServiceError("invalid_calendar_transition")
            if int(current["revision"]) != expected_revision:
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            now = utc_now().isoformat()
            accepted = decision == "accept"
            if (
                tx.update_calendar_entry(
                    context.tenant_id,
                    owner_id,
                    entry_id,
                    "agent_confirmed" if accepted else "agent_proposal",
                    "confirmed" if accepted else "cancelled",
                    expected_revision,
                    now,
                    now if accepted else None,
                )
                != 1
            ):
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            updated = tx.get_calendar_entry(context.tenant_id, owner_id, entry_id)
            if updated is None:
                raise ServiceError("not_found")
            result = _entry(updated)
            finish_idempotent_write(
                tx,
                context,
                action="calendar.confirm_proposal",
                request_key=request_key,
                arguments=args,
                result={field: getattr(result, field) for field in result.__dataclass_fields__},
            )
            return result

    async def cancel_entry(
        self,
        context: ServiceRequestContext,
        entry_id: str,
        *,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> CalendarEntry:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"entry_id": entry_id, "expected_revision": expected_revision}
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.write"
            )
            current = tx.get_calendar_entry(context.tenant_id, owner_id, entry_id)
            if current is None:
                raise ServiceError("not_found")
            replay = begin_idempotent_write(
                tx,
                context,
                action="calendar.cancel_entry",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return _entry_result(replay)
            if int(current["revision"]) != expected_revision:
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            now = utc_now().isoformat()
            if (
                current["status"] != "cancelled"
                and tx.cancel_calendar_entry(
                    context.tenant_id, owner_id, entry_id, expected_revision, now
                )
                != 1
            ):
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            updated = tx.get_calendar_entry(context.tenant_id, owner_id, entry_id)
            if updated is None:
                raise ServiceError("not_found")
            result = _entry(updated)
            finish_idempotent_write(
                tx,
                context,
                action="calendar.cancel_entry",
                request_key=request_key,
                arguments=args,
                result={field: getattr(result, field) for field in result.__dataclass_fields__},
                internal_scope=internal_scope,
            )
            return result

    async def get_event(
        self, context: ServiceRequestContext, entry_id: str
    ) -> CalendarEntry | None:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.read"
            )
            row = tx.get_calendar_entry(context.tenant_id, owner_id, entry_id)
        return _entry(row) if row else None

    async def record_activity(
        self,
        context: ServiceRequestContext,
        media_id: str,
        *,
        activity_kind: str,
        occurred_at: str,
        quantity: float | None,
        unit: str | None,
        request_key: str,
    ) -> ConsumptionActivity:
        when = _date(occurred_at)
        if not activity_kind or len(activity_kind) > 64 or quantity is not None and quantity < 0:
            raise ServiceError("invalid_activity")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {
            "media_id": media_id,
            "activity_kind": activity_kind,
            "occurred_at": when.isoformat(),
            "quantity": quantity,
            "unit": unit,
        }
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.write"
            )
            if tx.get_visible_media(context.tenant_id, owner_id, media_id) is None:
                raise ServiceError("not_found")
            replay = begin_idempotent_write(
                tx, context, action="activity.record", request_key=request_key, arguments=args
            )
            if replay is not None:
                return _activity_result(replay)
            existing = tx.get_activity_by_key(context.tenant_id, owner_id, request_key)
            if existing is not None:
                raise ServiceError("request_key_reused")
            digest = (
                __import__("hashlib")
                .sha256(
                    __import__("json")
                    .dumps(args, sort_keys=True, separators=(",", ":"))
                    .encode("utf-8")
                )
                .hexdigest()
            )
            activity_id = str(uuid4())
            source = "local" if context.principal_id == owner_id else "agent"
            now = utc_now().isoformat()
            tx.create_activity(
                activity_id,
                context.tenant_id,
                owner_id,
                media_id,
                activity_kind,
                when.isoformat(),
                quantity,
                unit,
                source,
                request_key,
                digest,
                now,
            )
            row = tx.get_activity_by_key(context.tenant_id, owner_id, request_key)
            if row is None:
                raise ServiceError("not_found")
            result = _activity(row)
            finish_idempotent_write(
                tx,
                context,
                action="activity.record",
                request_key=request_key,
                arguments=args,
                result={field: getattr(result, field) for field in result.__dataclass_fields__},
            )
            return result

    async def list_activities(
        self, context: ServiceRequestContext, media_id: str
    ) -> list[ConsumptionActivity]:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="calendar.read"
            )
            if tx.get_visible_media(context.tenant_id, owner_id, media_id) is None:
                raise ServiceError("not_found")
            rows = tx.list_activities(context.tenant_id, owner_id, media_id)
        return [_activity(row) for row in rows]
