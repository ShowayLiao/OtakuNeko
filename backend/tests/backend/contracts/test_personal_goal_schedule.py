from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from tests.backend.personal_p5_support import context

from otakuneko_infrastructure.database import PostgresDatabase, SqliteDatabase
from otakuneko_personal.errors import (
    IdempotencyConflict,
    InvalidPersonalPayload,
    PersonalAccessDenied,
    VersionConflict,
)
from otakuneko_personal.goals import GOAL_TYPE, GoalService
from otakuneko_personal.schedule import SCHEDULE_TYPE, ScheduleService
from otakuneko_personal_infrastructure.goal_repository import PersonalGoalRepository
from otakuneko_personal_infrastructure.repository import PersonalRepository

PERSONAL_SCOPES = frozenset(
    {
        "personal.goal.read",
        "personal.goal.write",
        "personal.schedule.read",
        "personal.schedule.write",
    }
)

MEMORY_SCOPES = frozenset({"personal.memory.read", "personal.memory.write"})


def _database(tmp_path: Path) -> SqliteDatabase:
    database = SqliteDatabase(tmp_path / "personal-goals.sqlite3")
    PersonalGoalRepository(database).migrate()
    return database


def _repository(database: SqliteDatabase | PostgresDatabase) -> PersonalGoalRepository:
    return PersonalGoalRepository(database)


def _row_count(database: SqliteDatabase, table: str) -> int:
    with database.transaction() as executor:
        row = executor.execute(f"SELECT COUNT(*) AS total FROM {table}").fetchone()
    return int(row["total"])


def test_goal_revision_cas_and_receipt(tmp_path: Path) -> None:
    database = _database(tmp_path)
    repository = _repository(database)
    goals = GoalService(repository)
    trusted = context(scopes=PERSONAL_SCOPES)
    goal_id = str(uuid4())

    goal, receipt = goals.create(
        trusted,
        goal_id=goal_id,
        title="Ship the Personal-P7 gate",
        operation_key="goal-create-1",
        description="Goal and schedule authority",
        progress=10,
        deadline_at="2026-12-01T00:00:00Z",
        time_zone="Asia/Shanghai",
    )
    assert goal.version == 1
    assert goal.status == "active"
    assert goal.progress == 10
    assert goal.local_deadline() == "2026-12-01T08:00:00+08:00"
    assert receipt.operation_key == "goal-create-1"
    assert receipt.goal_version == 1
    assert receipt.effect_id == f"{goal_id}:1"
    assert repository.get_goal(trusted, goal_id) is not None

    replay_goal, replay_receipt = goals.create(
        trusted,
        goal_id=goal_id,
        title="Ship the Personal-P7 gate",
        operation_key="goal-create-1",
        description="Goal and schedule authority",
        progress=10,
        deadline_at="2026-12-01T00:00:00Z",
        time_zone="Asia/Shanghai",
    )
    assert replay_goal.goal_id == goal.goal_id
    assert replay_goal.version == 1
    assert replay_receipt.receipt_id == receipt.receipt_id

    updated, update_receipt = goals.update(
        trusted,
        goal_id=goal_id,
        expected_version=1,
        changes={"progress": 40, "deadline_at": "2026-12-02T00:00:00Z"},
        operation_key="goal-update-1",
    )
    assert updated.version == 2
    assert updated.progress == 40
    assert updated.deadline_at == "2026-12-02T00:00:00Z"
    assert update_receipt.goal_version == 2
    assert update_receipt.effect_id == f"{goal_id}:2"

    replay_updated, replay_update_receipt = goals.update(
        trusted,
        goal_id=goal_id,
        expected_version=1,
        changes={"progress": 40, "deadline_at": "2026-12-02T00:00:00Z"},
        operation_key="goal-update-1",
    )
    assert replay_updated.version == 2
    assert replay_updated.progress == 40
    assert replay_update_receipt.receipt_id == update_receipt.receipt_id

    with pytest.raises(VersionConflict) as stale:
        goals.update(
            trusted,
            goal_id=goal_id,
            expected_version=1,
            changes={"progress": 60},
            operation_key="goal-update-stale",
        )
    assert stale.value.current_version == 2

    with pytest.raises(IdempotencyConflict):
        goals.update(
            trusted,
            goal_id=goal_id,
            expected_version=2,
            changes={"progress": 70},
            operation_key="goal-update-1",
        )

    archived, archive_receipt = goals.archive(
        trusted,
        goal_id=goal_id,
        expected_version=2,
        operation_key="goal-archive-1",
    )
    assert archived.status == "archived"
    assert archived.version == 3
    assert archive_receipt.goal_version == 3
    assert goals.get(trusted, goal_id).status == "archived"
    assert [item.goal_id for item in goals.list(trusted, status="archived")] == [goal_id]

    rearchived, rearchive_receipt = goals.archive(
        trusted,
        goal_id=goal_id,
        expected_version=3,
        operation_key="goal-archive-2",
    )
    assert rearchived.status == "archived"
    assert rearchived.version == 3
    assert rearchive_receipt.goal_version == 3
    assert rearchive_receipt.effect_id == f"{goal_id}:3"
    assert goals.get(trusted, goal_id).version == 3
    replay_rearchived, replay_rearchive_receipt = goals.archive(
        trusted,
        goal_id=goal_id,
        expected_version=3,
        operation_key="goal-archive-2",
    )
    assert replay_rearchived.version == 3
    assert replay_rearchive_receipt.receipt_id == rearchive_receipt.receipt_id
    with pytest.raises(VersionConflict) as stale_archive:
        goals.archive(
            trusted,
            goal_id=goal_id,
            expected_version=1,
            operation_key="goal-archive-stale",
        )
    assert stale_archive.value.current_version == 3
    assert [item.goal_id for item in goals.list(trusted, status="archived")] == [goal_id]

    with pytest.raises(InvalidPersonalPayload):
        goals.update(
            trusted,
            goal_id=goal_id,
            expected_version=3,
            changes={"status": "active"},
            operation_key="goal-reopen-1",
        )

    overdue, _ = goals.create(
        trusted,
        title="Overdue goal",
        operation_key="goal-overdue-1",
        deadline_at="2026-01-01T00:00:00Z",
    )
    assert [item.goal_id for item in goals.overdue(trusted, now="2026-11-20T00:00:00Z")] == [
        overdue.goal_id
    ]


def test_archiving_an_archived_goal_keeps_the_revision(tmp_path: Path) -> None:
    database = _database(tmp_path)
    repository = _repository(database)
    goals = GoalService(repository)
    trusted = context(scopes=PERSONAL_SCOPES)

    goal, _ = goals.create(
        trusted,
        title="Archive exactly once",
        operation_key="archived-goal-create",
    )
    archived, first_receipt = goals.archive(
        trusted,
        goal_id=goal.goal_id,
        expected_version=1,
        operation_key="archived-goal-archive",
    )
    assert archived.status == "archived"
    assert archived.version == 2
    assert first_receipt.goal_version == 2

    again, again_receipt = goals.archive(
        trusted,
        goal_id=goal.goal_id,
        expected_version=2,
        operation_key="archived-goal-archive-again",
    )
    assert again.status == "archived"
    assert again.version == archived.version
    assert again.updated_at == archived.updated_at
    assert again.audit_ref == archived.audit_ref
    assert again_receipt.goal_version == archived.version
    assert again_receipt.effect_id == f"{goal.goal_id}:{archived.version}"

    replay, replay_receipt = goals.archive(
        trusted,
        goal_id=goal.goal_id,
        expected_version=2,
        operation_key="archived-goal-archive-again",
    )
    assert replay.version == archived.version
    assert replay_receipt.receipt_id == again_receipt.receipt_id
    stored = repository.get_goal(trusted, goal.goal_id)
    assert stored is not None
    assert stored.version == archived.version
    assert stored.updated_at == archived.updated_at
    assert [item.goal_id for item in goals.list(trusted, status="archived")] == [goal.goal_id]


def test_schedule_timezone_deadline_and_repeat_rules(tmp_path: Path) -> None:
    database = _database(tmp_path)
    repository = _repository(database)
    schedules = ScheduleService(repository)
    trusted = context(scopes=PERSONAL_SCOPES)

    schedule, receipt = schedules.create(
        trusted,
        title="Weekly planning",
        starts_at="2026-11-20T01:00:00Z",
        operation_key="schedule-create-1",
        time_zone="Asia/Shanghai",
        duration_minutes=45,
        schedule_kind="recurring",
        repeat_rule="RRULE:INTERVAL=2;FREQ=WEEKLY;BYDAY=MO,WE",
        deadline_at="2026-11-20T02:00:00Z",
    )
    assert schedule.version == 1
    assert schedule.local_start() == "2026-11-20T09:00:00+08:00"
    assert schedule.local_deadline() == "2026-11-20T10:00:00+08:00"
    assert schedule.repeat_rule == "RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE"
    assert receipt.schedule_version == 1

    with pytest.raises(InvalidPersonalPayload):
        schedules.create(
            trusted,
            title="Bad zone",
            starts_at="2026-11-20T01:00:00Z",
            operation_key="bad-zone",
            time_zone="Mars/Olympus",
        )
    with pytest.raises(InvalidPersonalPayload):
        schedules.create(
            trusted,
            title="Naive start",
            starts_at="2026-11-20T09:00:00",
            operation_key="naive-start",
        )
    with pytest.raises(InvalidPersonalPayload):
        schedules.create(
            trusted,
            title="Deadline before start",
            starts_at="2026-11-20T01:00:00Z",
            operation_key="bad-deadline",
            deadline_at="2026-11-20T00:00:00Z",
        )
    with pytest.raises(InvalidPersonalPayload):
        schedules.create(
            trusted,
            title="Missing repeat",
            starts_at="2026-11-20T01:00:00Z",
            operation_key="missing-repeat",
            schedule_kind="recurring",
        )
    with pytest.raises(InvalidPersonalPayload):
        schedules.create(
            trusted,
            title="Unexpected repeat",
            starts_at="2026-11-20T01:00:00Z",
            operation_key="extra-repeat",
            repeat_rule="RRULE:FREQ=DAILY",
        )
    with pytest.raises(InvalidPersonalPayload):
        schedules.create(
            trusted,
            title="BYDAY with DAILY",
            starts_at="2026-11-20T01:00:00Z",
            operation_key="bad-byday",
            schedule_kind="recurring",
            repeat_rule="RRULE:FREQ=DAILY;BYDAY=MO",
        )
    with pytest.raises(InvalidPersonalPayload):
        schedules.create(
            trusted,
            title="COUNT and UNTIL",
            starts_at="2026-11-20T01:00:00Z",
            operation_key="bad-until",
            schedule_kind="recurring",
            repeat_rule="RRULE:FREQ=DAILY;COUNT=2;UNTIL=2026-12-01T00:00:00Z",
        )

    with pytest.raises(InvalidPersonalPayload):
        schedules.update(
            trusted,
            schedule_id=schedule.schedule_id,
            expected_version=1,
            changes={"starts_at": "2026-11-20T03:00:00Z"},
            operation_key="schedule-move-past-deadline",
        )

    moved, moved_receipt = schedules.update(
        trusted,
        schedule_id=schedule.schedule_id,
        expected_version=1,
        changes={"starts_at": "2026-11-20T03:00:00Z", "deadline_at": "2026-11-20T04:00:00Z"},
        operation_key="schedule-move-1",
    )
    assert moved.version == 2
    assert moved.starts_at == "2026-11-20T03:00:00Z"
    assert moved.deadline_at == "2026-11-20T04:00:00Z"
    assert moved_receipt.schedule_version == 2

    replay_moved, replay_moved_receipt = schedules.update(
        trusted,
        schedule_id=schedule.schedule_id,
        expected_version=1,
        changes={"starts_at": "2026-11-20T03:00:00Z", "deadline_at": "2026-11-20T04:00:00Z"},
        operation_key="schedule-move-1",
    )
    assert replay_moved.version == 2
    assert replay_moved_receipt.receipt_id == moved_receipt.receipt_id

    near, _ = schedules.create(
        trusted,
        title="Near term",
        starts_at="2026-11-21T01:00:00Z",
        operation_key="schedule-near",
    )
    schedules.create(
        trusted,
        title="Far term",
        starts_at="2026-12-30T01:00:00Z",
        operation_key="schedule-far",
    )
    past, _ = schedules.create(
        trusted,
        title="Already started",
        starts_at="2026-11-18T01:00:00Z",
        operation_key="schedule-past-start",
    )
    upcoming = schedules.upcoming(trusted, now="2026-11-19T00:00:00Z", horizon_days=7)
    assert [item.schedule_id for item in upcoming] == [schedule.schedule_id, near.schedule_id]
    assert past.schedule_id not in {item.schedule_id for item in upcoming}

    cancelled, cancelled_receipt = schedules.cancel(
        trusted,
        schedule_id=near.schedule_id,
        expected_version=1,
        operation_key="schedule-cancel-near",
    )
    assert cancelled.status == "cancelled"
    assert cancelled.version == 2
    assert cancelled_receipt.schedule_version == 2
    with pytest.raises(InvalidPersonalPayload):
        schedules.cancel(
            trusted,
            schedule_id=near.schedule_id,
            expected_version=2,
            operation_key="schedule-cancel-again",
        )

    assert _row_count(database, "calendar_entries") == 0
    assert _row_count(database, "media_plans") == 0
    with pytest.raises(InvalidPersonalPayload):
        schedules.request_media_calendar_sync(
            trusted,
            schedule_id=schedule.schedule_id,
            target="calendar",
            operation_key="implicit-calendar-sync",
        )
    with pytest.raises(InvalidPersonalPayload):
        schedules.request_media_calendar_sync(
            trusted,
            schedule_id=schedule.schedule_id,
            target="email",
            operation_key="unsupported-target-sync",
            explicit_user_action=True,
        )

    calendar_receipt = schedules.request_media_calendar_sync(
        trusted,
        schedule_id=schedule.schedule_id,
        target="calendar",
        operation_key="explicit-calendar-sync",
        explicit_user_action=True,
    )
    assert calendar_receipt.sync_status == "requested"
    assert calendar_receipt.sync_target == "calendar"
    replay_sync = schedules.request_media_calendar_sync(
        trusted,
        schedule_id=schedule.schedule_id,
        target="calendar",
        operation_key="explicit-calendar-sync",
        explicit_user_action=True,
    )
    assert replay_sync.receipt_id == calendar_receipt.receipt_id
    with pytest.raises(IdempotencyConflict):
        schedules.request_media_calendar_sync(
            trusted,
            schedule_id=schedule.schedule_id,
            target="media",
            operation_key="explicit-calendar-sync",
            explicit_user_action=True,
        )
    assert _row_count(database, "calendar_entries") == 0
    assert _row_count(database, "media_plans") == 0
    stored = schedules.get(trusted, schedule.schedule_id)
    assert stored.status == "scheduled"
    assert stored.version == 2


def test_upcoming_excludes_past_starts_with_the_default_now(tmp_path: Path) -> None:
    database = _database(tmp_path)
    repository = _repository(database)
    schedules = ScheduleService(repository)
    trusted = context(scopes=PERSONAL_SCOPES)
    now = datetime.now(UTC)

    already_started, _ = schedules.create(
        trusted,
        title="Already started",
        starts_at=(now - timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
        operation_key="upcoming-default-now-past",
        duration_minutes=180,
    )
    within_horizon, _ = schedules.create(
        trusted,
        title="Within the horizon",
        starts_at=(now + timedelta(days=2)).isoformat().replace("+00:00", "Z"),
        operation_key="upcoming-default-now-future",
    )

    upcoming = schedules.upcoming(trusted)
    ids = {item.schedule_id for item in upcoming}
    assert already_started.schedule_id not in ids
    assert within_horizon.schedule_id in ids


def test_goal_and_schedule_are_not_memory_authority(tmp_path: Path) -> None:
    database = _database(tmp_path)
    repository = _repository(database)
    goals = GoalService(repository)
    schedules = ScheduleService(repository)
    trusted = context(scopes=PERSONAL_SCOPES)

    goal, _ = goals.create(trusted, title="Not a memory", operation_key="authority-goal")
    schedule, _ = schedules.create(
        trusted,
        title="Not a memory either",
        starts_at="2026-11-20T01:00:00Z",
        operation_key="authority-schedule",
    )

    personal = PersonalRepository(database)
    assert personal.list_memories(trusted.tenant_id, trusted.subject_ref) == ()
    assert (
        personal.search_memories(trusted.tenant_id, trusted.subject_ref, ("goal",), limit=10) == ()
    )
    with database.transaction() as executor:
        memories = executor.execute("SELECT COUNT(*) AS total FROM personal_memories").fetchone()
        receipts = executor.execute(
            "SELECT COUNT(*) AS total FROM personal_operation_receipts"
        ).fetchone()
    assert int(memories["total"]) == 0
    assert int(receipts["total"]) == 0

    memory_only = context(scopes=MEMORY_SCOPES)
    with pytest.raises(PersonalAccessDenied):
        goals.create(memory_only, title="Denied", operation_key="memory-goal")
    with pytest.raises(PersonalAccessDenied):
        goals.get(memory_only, goal.goal_id)
    with pytest.raises(PersonalAccessDenied):
        schedules.create(
            memory_only,
            title="Denied",
            starts_at="2026-11-20T01:00:00Z",
            operation_key="memory-schedule",
        )
    with pytest.raises(PersonalAccessDenied):
        schedules.get(memory_only, schedule.schedule_id)

    assert GOAL_TYPE.type_id == "personal_goal"
    assert SCHEDULE_TYPE.type_id == "personal_schedule"
    assert GOAL_TYPE.owner_service != SCHEDULE_TYPE.owner_service


def test_goal_schedule_postgresql_contract(isolated_postgres_repository_set) -> None:
    database = isolated_postgres_repository_set.database
    repository = _repository(database)
    goals = GoalService(repository)
    schedules = ScheduleService(repository)
    trusted = context(scopes=PERSONAL_SCOPES)
    goal_id = str(uuid4())

    goal, receipt = goals.create(
        trusted,
        goal_id=goal_id,
        title="PostgreSQL goal",
        operation_key="pg-goal-create",
        deadline_at="2026-12-01T00:00:00Z",
        time_zone="Asia/Shanghai",
    )
    assert goal.schema_version == "1.0"
    assert goal.version == 1
    assert receipt.goal_version == 1
    assert receipt.effect_id == f"{goal_id}:1"

    updated, update_receipt = goals.update(
        trusted,
        goal_id=goal_id,
        expected_version=1,
        changes={"progress": 25},
        operation_key="pg-goal-update",
    )
    assert updated.version == 2
    assert updated.progress == 25
    assert update_receipt.goal_version == 2

    with pytest.raises(VersionConflict) as stale:
        goals.update(
            trusted,
            goal_id=goal_id,
            expected_version=1,
            changes={"progress": 50},
            operation_key="pg-goal-stale",
        )
    assert stale.value.current_version == 2

    replay_updated, replay_update_receipt = goals.update(
        trusted,
        goal_id=goal_id,
        expected_version=1,
        changes={"progress": 25},
        operation_key="pg-goal-update",
    )
    assert replay_updated.version == 2
    assert replay_update_receipt.receipt_id == update_receipt.receipt_id
    assert repository.get_goal(trusted, goal_id) is not None

    archived, archive_receipt = goals.archive(
        trusted,
        goal_id=goal_id,
        expected_version=2,
        operation_key="pg-goal-archive",
    )
    assert archived.status == "archived"
    assert archived.version == 3
    assert archive_receipt.goal_version == 3
    rearchived, rearchive_receipt = goals.archive(
        trusted,
        goal_id=goal_id,
        expected_version=3,
        operation_key="pg-goal-archive-again",
    )
    assert rearchived.version == 3
    assert rearchive_receipt.goal_version == 3
    assert repository.get_goal(trusted, goal_id).version == 3

    schedule, schedule_receipt = schedules.create(
        trusted,
        title="PostgreSQL schedule",
        starts_at="2026-11-20T01:00:00Z",
        operation_key="pg-schedule-create",
        time_zone="Europe/Berlin",
        schedule_kind="recurring",
        repeat_rule="RRULE:FREQ=WEEKLY;BYDAY=FR",
        deadline_at="2026-11-20T02:00:00Z",
    )
    assert schedule.schedule_kind == "recurring"
    assert schedule.local_start() == "2026-11-20T02:00:00+01:00"
    assert schedule_receipt.schedule_version == 1
    past, _ = schedules.create(
        trusted,
        title="PostgreSQL past schedule",
        starts_at="2026-11-18T01:00:00Z",
        operation_key="pg-schedule-past-start",
    )
    upcoming = schedules.upcoming(trusted, now="2026-11-19T00:00:00Z", horizon_days=7)
    assert [item.schedule_id for item in upcoming] == [schedule.schedule_id]
    assert past.schedule_id not in {item.schedule_id for item in upcoming}

    sync_receipt = schedules.request_media_calendar_sync(
        trusted,
        schedule_id=schedule.schedule_id,
        target="media",
        operation_key="pg-schedule-sync",
        explicit_user_action=True,
    )
    assert sync_receipt.sync_status == "requested"
    assert sync_receipt.sync_target == "media"
    assert repository.list_schedules(trusted, limit=10)[0].schedule_id == schedule.schedule_id
