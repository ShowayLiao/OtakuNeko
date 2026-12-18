from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from otakuneko_services.calendar import CalendarService
from otakuneko_services.contracts import ServiceError
from otakuneko_services.identity import IdentityService
from otakuneko_services.library import LibraryService


def _run(awaitable):
    return asyncio.run(awaitable)


def test_plan_event_activity_and_progress_have_separate_lifecycles(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Planned Work",
            media_type="anime",
            entity_kind="work",
            request_key="media-1",
        )
    )
    plans = CalendarService(sqlite_repositories)
    plan = _run(
        plans.create_plan(
            context,
            media.media_id,
            "watch",
            {"frequency": "weekly", "scheduled_date": "2026-11-01"},
            request_key="plan-1",
        )
    )
    updated_plan = _run(
        plans.update_plan(
            context,
            plan.plan_id,
            {"payload": {"frequency": "daily", "scheduled_date": "2026-11-02"}, "status": "active"},
            expected_revision=plan.revision,
            request_key="plan-update-1",
        )
    )
    assert updated_plan.revision == 2
    assert _run(plans.get_plan(context, plan.plan_id)) == updated_plan
    assert _run(plans.list_plans(context, media_id=media.media_id)) == [updated_plan]
    calendar = plans
    event = _run(
        calendar.create_user_event(
            context,
            title="Watch together",
            starts_at="2026-11-01T10:00:00+08:00",
            timezone="Asia/Shanghai",
            media_id=media.media_id,
            media_plan_id=plan.plan_id,
            request_key="event-1",
        )
    )
    activity = _run(
        calendar.record_activity(
            context,
            media.media_id,
            activity_kind="watch",
            occurred_at="2026-11-01T10:00:00+08:00",
            quantity=1,
            unit="episode",
            request_key="watch-event-1",
        )
    )
    assert event.status == "confirmed"
    assert activity.activity_id

    _run(
        plans.delete_plan(
            context,
            plan.plan_id,
            expected_revision=updated_plan.revision,
            request_key="plan-delete-1",
        )
    )
    after_delete = _run(calendar.get_event(context, event.entry_id))
    assert after_delete is not None
    assert after_delete.media_plan_id is None
    assert _run(calendar.list_activities(context, media.media_id)) == [activity]


def test_agent_proposal_requires_user_confirmation(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Proposed Work",
            media_type="anime",
            entity_kind="work",
            request_key="media-1",
        )
    )
    identity = IdentityService(sqlite_repositories, trusted_system_principals={"system:scheduler"})
    grant = identity.grant_delegation(
        context,
        delegate_principal_id="system:scheduler",
        scopes={"calendar.propose"},
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    agent = identity.create_system_context(
        "system:scheduler", context.tenant_id, grant.delegation_id
    )
    calendar = CalendarService(sqlite_repositories)
    proposal = _run(
        calendar.propose_event(
            agent,
            title="Suggested episode",
            starts_at="2026-11-02T18:00:00+08:00",
            timezone="Asia/Shanghai",
            media_id=media.media_id,
            request_key="proposal-1",
        )
    )
    assert proposal.status == "proposed"
    assert _run(calendar.get_event(context, proposal.entry_id)).status == "proposed"

    confirmed = _run(
        calendar.confirm_proposal(
            context, proposal.entry_id, expected_revision=proposal.revision, request_key="confirm-1"
        )
    )
    assert confirmed.status == "confirmed"
    assert confirmed.event_kind == "agent_confirmed"


def test_calendar_entry_can_be_cancelled_and_proposal_rejected(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Calendar Work",
            media_type="movie",
            entity_kind="work",
            request_key="media-1",
        )
    )
    calendar = CalendarService(sqlite_repositories)
    event = _run(
        calendar.create_user_event(
            context,
            title="Screening",
            starts_at="2026-11-05T18:00:00+08:00",
            timezone="Asia/Shanghai",
            media_id=media.media_id,
            request_key="event-1",
        )
    )
    cancelled = _run(
        calendar.cancel_entry(
            context,
            event.entry_id,
            expected_revision=event.revision,
            request_key="cancel-1",
        )
    )

    identity = IdentityService(sqlite_repositories, trusted_system_principals={"system:scheduler"})
    grant = identity.grant_delegation(
        context,
        delegate_principal_id="system:scheduler",
        scopes={"calendar.propose"},
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    agent = identity.create_system_context(
        "system:scheduler", context.tenant_id, grant.delegation_id
    )
    proposal = _run(
        calendar.propose_event(
            agent,
            title="Suggested screening",
            starts_at="2026-11-06T18:00:00+08:00",
            timezone="Asia/Shanghai",
            media_id=media.media_id,
            request_key="proposal-1",
        )
    )
    rejected = _run(
        calendar.confirm_proposal(
            context,
            proposal.entry_id,
            expected_revision=proposal.revision,
            decision="reject",
            request_key="reject-1",
        )
    )

    assert cancelled.status == "cancelled"
    assert rejected.status == "cancelled"
    assert rejected.event_kind == "agent_proposal"


def test_calendar_update_and_weekly_occurrences(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    calendar = CalendarService(sqlite_repositories)
    entry = _run(
        calendar.create_entry(
            context,
            event_kind="user_event",
            title="Weekly reading",
            starts_at="2026-11-04T10:00:00+08:00",
            ends_at="2026-11-04T11:00:00+08:00",
            timezone="Asia/Shanghai",
            recurrence_rule="FREQ=WEEKLY;BYDAY=WE,SU;COUNT=4",
            request_key="weekly-event-1",
        )
    )
    listed = _run(
        calendar.list_entries(
            context,
            "2026-11-01T00:00:00+08:00",
            "2026-11-30T00:00:00+08:00",
        )
    )
    assert len(listed) == 1
    assert [occurrence.starts_at[:10] for occurrence in listed[0].occurrences] == [
        "2026-11-04",
        "2026-11-08",
        "2026-11-11",
        "2026-11-15",
    ]

    updated = _run(
        calendar.update_entry(
            context,
            entry.entry_id,
            {
                "title": "Weekly study",
                "starts_at": "2026-11-05T10:00:00+08:00",
                "ends_at": "2026-11-05T11:00:00+08:00",
            },
            expected_revision=entry.revision,
            request_key="weekly-event-update-1",
        )
    )
    assert updated.title == "Weekly study"
    assert updated.revision == 2
    assert updated.status == "confirmed"


def test_list_plans_filters_by_plan_kind_and_scheduled_range(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Filtered Plan Work",
            media_type="anime",
            entity_kind="work",
            request_key="media-2",
        )
    )
    plans = CalendarService(sqlite_repositories)

    def create(request_key: str, payload: dict[str, object], plan_kind: str = "watch"):
        return _run(
            plans.create_plan(
                context,
                media.media_id,
                plan_kind,
                payload,
                request_key=request_key,
            )
        )

    monday = create("plan-filter-1", {"scheduled_date": "2026-11-23"})
    tuesday = create("plan-filter-2", {"scheduled_date": "2026-11-24"})
    rewatch = create("plan-filter-3", {"scheduled_date": "2026-11-25"}, plan_kind="rewatch")
    create("plan-filter-4", {"scheduled_date": "2026-12-10"})

    week = _run(
        plans.list_plans(
            context,
            media_id=media.media_id,
            plan_kind="watch",
            scheduled_from="2026-11-23",
            scheduled_to="2026-11-24",
        )
    )
    assert {plan.plan_id for plan in week} == {monday.plan_id, tuesday.plan_id}

    rewatch_only = _run(plans.list_plans(context, media_id=media.media_id, plan_kind="rewatch"))
    assert [plan.plan_id for plan in rewatch_only] == [rewatch.plan_id]

    outside = _run(
        plans.list_plans(
            context,
            media_id=media.media_id,
            scheduled_from="2026-11-26",
            scheduled_to="2026-11-30",
        )
    )
    assert outside == []

    for invalid in ("2026-11-31", "20261123", "not-a-date", "2026-11-23T00:00:00"):
        with pytest.raises(ServiceError, match="invalid_media_plan"):
            _run(plans.list_plans(context, scheduled_from=invalid))
        with pytest.raises(ServiceError, match="invalid_media_plan"):
            _run(plans.list_plans(context, scheduled_to=invalid))
    with pytest.raises(ServiceError, match="invalid_media_plan"):
        _run(
            plans.list_plans(
                context,
                scheduled_from="2026-11-30",
                scheduled_to="2026-11-23",
            )
        )
    with pytest.raises(ServiceError, match="invalid_media_plan"):
        _run(plans.list_plans(context, plan_kind=""))


def test_watch_plan_payload_must_carry_a_valid_scheduled_date(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Watch Payload Work",
            media_type="anime",
            entity_kind="work",
            request_key="media-watch-payload",
        )
    )
    plans = CalendarService(sqlite_repositories)

    invalid_payloads: list[dict[str, object]] = [
        {},
        {"start_date": "2026-12-05", "end_date": "2026-12-06"},
        {"scheduled_date": "2026-12-32"},
        {"scheduled_date": "2026-13-01"},
        {"scheduled_date": "20261205"},
        {"scheduled_date": 20261205},
        {"scheduled_date": None},
    ]
    for index, payload in enumerate(invalid_payloads):
        with pytest.raises(ServiceError, match="invalid_media_plan"):
            _run(
                plans.create_plan(
                    context,
                    media.media_id,
                    "watch",
                    payload,
                    request_key=f"plan-watch-invalid-{index}",
                )
            )
    assert _run(plans.list_plans(context, media_id=media.media_id)) == []

    plan = _run(
        plans.create_plan(
            context,
            media.media_id,
            "watch",
            {"scheduled_date": "2026-12-05", "period": "待定", "episode": 2, "unit": "episode"},
            request_key="plan-watch-valid",
        )
    )
    assert plan.payload["scheduled_date"] == "2026-12-05"

    schedule_plan = _run(
        plans.create_plan(
            context,
            media.media_id,
            "schedule",
            {"frequency": "weekly"},
            request_key="plan-schedule-no-date",
        )
    )
    assert schedule_plan.payload == {"frequency": "weekly"}

    with pytest.raises(ServiceError, match="invalid_media_plan"):
        _run(
            plans.update_plan(
                context,
                plan.plan_id,
                {"payload": {"frequency": "daily"}},
                expected_revision=plan.revision,
                request_key="plan-watch-update-invalid",
            )
        )

    moved = _run(
        plans.update_plan(
            context,
            plan.plan_id,
            {"payload": {"scheduled_date": "2026-12-06", "period": "晚上"}, "status": "active"},
            expected_revision=plan.revision,
            request_key="plan-watch-update-valid",
        )
    )
    assert moved.payload["scheduled_date"] == "2026-12-06"
    assert moved.status == "active"

    completed = _run(
        plans.update_plan(
            context,
            plan.plan_id,
            {"status": "completed"},
            expected_revision=moved.revision,
            request_key="plan-watch-status-only",
        )
    )
    assert completed.status == "completed"
