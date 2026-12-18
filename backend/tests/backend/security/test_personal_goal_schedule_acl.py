from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from otakuneko_backend.personal_context import ServicePersonalAccessAuthority, personal_context
from otakuneko_infrastructure.auth import VerifiedExternalIdentity
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.errors import (
    IdempotencyConflict,
    InvalidPersonalPayload,
    PersonalAccessDenied,
    PersonalNotFound,
)
from otakuneko_personal.goals import GoalService
from otakuneko_personal.schedule import ScheduleService
from otakuneko_personal_infrastructure.goal_repository import PersonalGoalRepository
from otakuneko_services.context import ServiceRequestContext
from otakuneko_services.identity import IdentityService

PERSONAL_SCOPES = frozenset(
    {
        "personal.goal.read",
        "personal.goal.write",
        "personal.schedule.read",
        "personal.schedule.write",
    }
)


def _identity(repositories, verifier) -> IdentityService:
    return IdentityService(
        repositories,
        trusted_issuers={"https://id.example"},
        allow_remote_registration=True,
        identity_verifier=verifier,
    )


def _sign_in(identity: IdentityService, verifier, suffix: str, *, display_name: str):
    credential = f"{suffix}-proof"
    verifier.add(
        credential,
        VerifiedExternalIdentity("https://id.example", f"{suffix}-subject", "oidc"),
    )
    identity.register_external_user(credential, tenant_id="tenant-test", display_name=display_name)
    return identity.context_from_session(identity.issue_session_for_identity(credential))


def _delegated_context(
    identity: IdentityService,
    credential: str,
    delegation_ref: str,
) -> ServiceRequestContext:
    return identity.context_from_session(
        identity.issue_session_for_identity(credential),
        delegation_ref=delegation_ref,
    )


def _row_count(database: SqliteDatabase, table: str) -> int:
    with database.transaction() as executor:
        row = executor.execute(f"SELECT COUNT(*) AS total FROM {table}").fetchone()
    return int(row["total"])


def test_cross_user_goal_and_schedule_denied(sqlite_repositories, fake_identity_verifier) -> None:
    identity = _identity(sqlite_repositories, fake_identity_verifier)
    owner_context = _sign_in(identity, fake_identity_verifier, "owner", display_name="Owner")
    stranger_context = _sign_in(
        identity, fake_identity_verifier, "stranger", display_name="Stranger"
    )
    repository = PersonalGoalRepository(sqlite_repositories.database)
    owner_personal = personal_context(owner_context)
    stranger_personal = personal_context(stranger_context)
    owner_goals = GoalService(
        repository,
        access_authority=ServicePersonalAccessAuthority(sqlite_repositories, owner_context),
    )
    owner_schedules = ScheduleService(
        repository,
        access_authority=ServicePersonalAccessAuthority(sqlite_repositories, owner_context),
    )
    stranger_goals = GoalService(
        repository,
        access_authority=ServicePersonalAccessAuthority(sqlite_repositories, stranger_context),
    )
    stranger_schedules = ScheduleService(
        repository,
        access_authority=ServicePersonalAccessAuthority(sqlite_repositories, stranger_context),
    )

    goal, _ = owner_goals.create(
        owner_personal,
        title="Owner only goal",
        operation_key="owner-goal-create",
    )
    schedule, _ = owner_schedules.create(
        owner_personal,
        title="Owner only schedule",
        starts_at="2026-11-20T01:00:00Z",
        operation_key="owner-schedule-create",
    )

    assert stranger_goals.list(stranger_personal) == ()
    assert stranger_schedules.list(stranger_personal) == ()
    with pytest.raises(PersonalNotFound):
        stranger_goals.get(stranger_personal, goal.goal_id)
    with pytest.raises(PersonalNotFound):
        stranger_goals.update(
            stranger_personal,
            goal_id=goal.goal_id,
            expected_version=1,
            changes={"progress": 5},
            operation_key="stranger-goal-update",
        )
    with pytest.raises(PersonalNotFound):
        stranger_goals.archive(
            stranger_personal,
            goal_id=goal.goal_id,
            expected_version=1,
            operation_key="stranger-goal-archive",
        )
    with pytest.raises(PersonalNotFound):
        stranger_schedules.get(stranger_personal, schedule.schedule_id)
    with pytest.raises(PersonalNotFound):
        stranger_schedules.update(
            stranger_personal,
            schedule_id=schedule.schedule_id,
            expected_version=1,
            changes={"title": "Hijacked"},
            operation_key="stranger-schedule-update",
        )
    with pytest.raises(PersonalNotFound):
        stranger_schedules.cancel(
            stranger_personal,
            schedule_id=schedule.schedule_id,
            expected_version=1,
            operation_key="stranger-schedule-cancel",
        )
    with pytest.raises(PersonalNotFound):
        stranger_schedules.request_media_calendar_sync(
            stranger_personal,
            schedule_id=schedule.schedule_id,
            target="calendar",
            operation_key="stranger-schedule-sync",
            explicit_user_action=True,
        )

    assert owner_goals.get(owner_personal, goal.goal_id).version == 1
    assert owner_schedules.get(owner_personal, schedule.schedule_id).version == 1


def test_revoked_delegation_cannot_read_or_write(
    sqlite_repositories, fake_identity_verifier
) -> None:
    identity = _identity(sqlite_repositories, fake_identity_verifier)
    owner_context = _sign_in(identity, fake_identity_verifier, "owner", display_name="Owner")
    delegate_context = _sign_in(
        identity, fake_identity_verifier, "delegate", display_name="Delegate"
    )
    grant = identity.grant_delegation(
        owner_context,
        delegate_principal_id=delegate_context.principal_id,
        scopes=PERSONAL_SCOPES,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    delegated_context = _delegated_context(identity, "delegate-proof", grant.delegation_id)
    repository = PersonalGoalRepository(sqlite_repositories.database)
    owner_personal = personal_context(owner_context)
    delegated_personal = personal_context(delegated_context)
    assert delegated_personal.subject_ref == owner_personal.subject_ref
    assert delegated_personal.actor_ref == delegate_context.principal_id
    delegated_goals = GoalService(
        repository,
        access_authority=ServicePersonalAccessAuthority(sqlite_repositories, delegated_context),
    )
    delegated_schedules = ScheduleService(
        repository,
        access_authority=ServicePersonalAccessAuthority(sqlite_repositories, delegated_context),
    )

    goal, _ = delegated_goals.create(
        delegated_personal,
        title="Delegated goal",
        operation_key="delegated-goal-create",
    )
    schedule, _ = delegated_schedules.create(
        delegated_personal,
        title="Delegated schedule",
        starts_at="2026-11-20T01:00:00Z",
        operation_key="delegated-schedule-create",
    )
    assert delegated_goals.get(delegated_personal, goal.goal_id).goal_id == goal.goal_id

    identity.revoke_delegation(owner_context, grant.delegation_id)

    with pytest.raises(PersonalAccessDenied):
        delegated_goals.get(delegated_personal, goal.goal_id)
    with pytest.raises(PersonalAccessDenied):
        delegated_goals.list(delegated_personal)
    with pytest.raises(PersonalAccessDenied):
        delegated_goals.update(
            delegated_personal,
            goal_id=goal.goal_id,
            expected_version=1,
            changes={"progress": 90},
            operation_key="revoked-goal-update",
        )
    with pytest.raises(PersonalAccessDenied):
        delegated_schedules.get(delegated_personal, schedule.schedule_id)
    with pytest.raises(PersonalAccessDenied):
        delegated_schedules.cancel(
            delegated_personal,
            schedule_id=schedule.schedule_id,
            expected_version=1,
            operation_key="revoked-schedule-cancel",
        )
    assert repository.get_goal(owner_personal, goal.goal_id).version == 1


def test_media_calendar_and_personal_schedule_do_not_cross_write_implicitly(
    sqlite_repositories, fake_identity_verifier
) -> None:
    identity = _identity(sqlite_repositories, fake_identity_verifier)
    owner_context = _sign_in(identity, fake_identity_verifier, "owner", display_name="Owner")
    owner_personal = personal_context(owner_context)
    database = sqlite_repositories.database
    repository = PersonalGoalRepository(database)
    schedules = ScheduleService(
        repository,
        access_authority=ServicePersonalAccessAuthority(sqlite_repositories, owner_context),
    )
    schedule, _ = schedules.create(
        owner_personal,
        title="Record a podcast",
        starts_at="2026-11-20T01:00:00Z",
        operation_key="cross-write-create",
    )

    assert _row_count(database, "calendar_entries") == 0
    assert _row_count(database, "media_plans") == 0
    with pytest.raises(InvalidPersonalPayload):
        schedules.request_media_calendar_sync(
            owner_personal,
            schedule_id=schedule.schedule_id,
            target="calendar",
            operation_key="implicit-calendar-sync",
        )
    with pytest.raises(InvalidPersonalPayload):
        schedules.request_media_calendar_sync(
            owner_personal,
            schedule_id=schedule.schedule_id,
            target="unsupported",
            operation_key="unsupported-target-sync",
            explicit_user_action=True,
        )
    assert _row_count(database, "calendar_entries") == 0
    assert _row_count(database, "media_plans") == 0

    calendar_receipt = schedules.request_media_calendar_sync(
        owner_personal,
        schedule_id=schedule.schedule_id,
        target="calendar",
        operation_key="explicit-calendar-sync",
        explicit_user_action=True,
    )
    media_receipt = schedules.request_media_calendar_sync(
        owner_personal,
        schedule_id=schedule.schedule_id,
        target="media",
        operation_key="explicit-media-sync",
        explicit_user_action=True,
    )
    assert calendar_receipt.sync_status == "requested"
    assert media_receipt.sync_status == "requested"
    assert calendar_receipt.sync_target == "calendar"
    assert media_receipt.sync_target == "media"
    assert _row_count(database, "calendar_entries") == 0
    assert _row_count(database, "media_plans") == 0

    stored = schedules.get(owner_personal, schedule.schedule_id)
    assert stored.status == "scheduled"
    assert stored.version == schedule.version
    with pytest.raises(IdempotencyConflict):
        schedules.request_media_calendar_sync(
            owner_personal,
            schedule_id=schedule.schedule_id,
            target="media",
            operation_key="explicit-calendar-sync",
            explicit_user_action=True,
        )
