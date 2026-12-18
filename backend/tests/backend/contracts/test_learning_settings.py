from __future__ import annotations

from dataclasses import replace
from uuid import uuid4

import pytest
from tests.backend.personal_p5_support import context, learning, make_task, seed

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.errors import (
    IdempotencyConflict,
    InvalidPersonalPayload,
    VersionConflict,
)
from otakuneko_personal.learning_contracts import LearningSettingReceipt
from otakuneko_personal.settings import utc_now


def _database(tmp_path) -> SqliteDatabase:
    database = SqliteDatabase(tmp_path / "personal-learning.sqlite3")
    seed(database)
    return database


def test_new_user_defaults_online_on_incremental_off_dreaming_on_when_informed(tmp_path) -> None:
    database = _database(tmp_path)
    repository, settings, _, _ = learning(database)

    result = settings.get_or_initialize(context(), is_new_user=True, informed=True)

    assert result.online_enabled is True
    assert result.incremental_enabled is False
    assert result.dreaming_enabled is True
    assert result.historical_lookback_enabled is False
    assert result.external_sources_enabled is False
    assert result.informed_at is not None
    persisted = repository.get_settings(context().tenant_id, context().subject_ref)
    assert persisted is not None
    assert persisted.version == 1


def test_legacy_user_dreaming_is_not_retroactively_enabled(tmp_path) -> None:
    database = _database(tmp_path)
    _, settings, _, _ = learning(database)
    trusted = context()

    result = settings.get_or_initialize(trusted, is_new_user=False, informed=False)
    assert result.dreaming_enabled is False

    with pytest.raises(InvalidPersonalPayload):
        settings.update(
            trusted,
            expected_version=result.version,
            changes={"dreaming_enabled": True},
            operation_key="legacy-dreaming",
        )


def test_settings_update_requires_expected_version_and_idempotency_key(tmp_path) -> None:
    database = _database(tmp_path)
    _, settings, _, _ = learning(database)
    trusted = context()
    settings.get_or_initialize(trusted)

    with pytest.raises(InvalidPersonalPayload):
        settings.update(
            trusted,
            expected_version=1,
            changes={"online_enabled": False},
            operation_key="",
        )

    with pytest.raises(VersionConflict) as raised:
        settings.update(
            trusted,
            expected_version=2,
            changes={"online_enabled": False},
            operation_key="settings-1",
        )
    assert raised.value.current_version == 1

    updated = settings.update(
        trusted,
        expected_version=1,
        changes={"online_enabled": False},
        operation_key="settings-1",
    )
    assert updated.version == 2
    assert updated.online_enabled is False


def test_settings_replay_is_idempotent_and_conflicts_on_changed_payload(tmp_path) -> None:
    database = _database(tmp_path)
    _, settings, _, _ = learning(database)
    trusted = context()
    settings.get_or_initialize(trusted)

    first = settings.update(
        trusted,
        expected_version=1,
        changes={"incremental_enabled": True},
        operation_key="settings-replay",
    )
    replay = settings.update(
        trusted,
        expected_version=1,
        changes={"incremental_enabled": True},
        operation_key="settings-replay",
    )
    assert replay.to_dict() == first.to_dict()
    assert replay.version == 2

    with pytest.raises(IdempotencyConflict):
        settings.update(
            trusted,
            expected_version=1,
            changes={"incremental_enabled": False},
            operation_key="settings-replay",
        )


def test_background_budget_can_move_within_service_ceilings(tmp_path) -> None:
    database = _database(tmp_path)
    _, settings, _, _ = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted)

    tightened = settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"incremental_enabled": True},
        operation_key="tighten-background-budget",
        background_budget={"max_evidence_items_per_run": 7, "max_runs_per_day": 2},
    )
    assert tightened.background_budget == {
        "max_evidence_items_per_run": 7,
        "max_runs_per_day": 2,
    }

    raised = settings.update(
        trusted,
        expected_version=tightened.version,
        changes={"incremental_enabled": True},
        operation_key="raise-background-budget",
        background_budget={"max_evidence_items_per_run": 21, "max_runs_per_day": 5},
    )
    assert raised.background_budget == {
        "max_evidence_items_per_run": 21,
        "max_runs_per_day": 5,
    }

    with pytest.raises(InvalidPersonalPayload):
        settings.update(
            trusted,
            expected_version=raised.version,
            changes={"incremental_enabled": True},
            operation_key="exceed-background-budget-ceilings",
            background_budget={"max_evidence_items_per_run": 101, "max_runs_per_day": 1001},
        )


def test_background_budget_can_be_updated_without_switching_lanes(tmp_path) -> None:
    database = _database(tmp_path)
    _, settings, _, _ = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted)

    updated = settings.update(
        trusted,
        expected_version=initialized.version,
        changes={},
        operation_key="budget-only-update",
        background_budget={"max_evidence_items_per_run": 8, "max_runs_per_day": 1},
    )
    assert updated.version == initialized.version + 1
    assert updated.background_budget == {
        "max_evidence_items_per_run": 8,
        "max_runs_per_day": 1,
    }
    assert updated.incremental_enabled is False

    with pytest.raises(InvalidPersonalPayload):
        settings.update(
            trusted,
            expected_version=updated.version,
            changes={},
            operation_key="budget-only-without-budget",
        )


def test_first_informed_timestamp_is_preserved_across_settings_updates(tmp_path) -> None:
    database = _database(tmp_path)
    _, settings, _, _ = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted, informed=True)
    original_informed_at = initialized.informed_at
    assert original_informed_at is not None

    updated = settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"incremental_enabled": True},
        operation_key="preserve-first-informed-time",
        informed=True,
    )

    assert updated.informed_at == original_informed_at


def test_task_creation_rejects_evidence_over_the_current_per_run_limit(tmp_path) -> None:
    database = _database(tmp_path)
    source, evidence = seed(database)
    _, settings, planner, _ = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted)
    settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"incremental_enabled": True},
        operation_key="tighten-evidence-budget",
        background_budget={"max_evidence_items_per_run": 1},
    )

    with pytest.raises(InvalidPersonalPayload, match="1-evidence per-run limit"):
        make_task(
            planner,
            trusted,
            source,
            evidence,
            trigger_source="event",
            lane="incremental",
        )


def test_personal_task_postgresql_contract(isolated_postgres_repository_set) -> None:
    database = isolated_postgres_repository_set.database
    seed(database)
    _, settings, planner, _ = learning(database)
    trusted = context()

    settings.get_or_initialize(trusted)
    updated = settings.update(
        trusted,
        expected_version=1,
        changes={"dreaming_enabled": True},
        operation_key="pg-settings-1",
        informed=True,
    )
    assert updated.version == 2
    assert updated.dreaming_enabled is True
    assert planner.list_tasks(trusted) == ((), None)


def test_settings_update_rolls_back_when_receipt_conflicts(tmp_path) -> None:
    database = _database(tmp_path)
    repository, settings, _, _ = learning(database)
    trusted = context()
    current = settings.get_or_initialize(trusted)
    repository.add_setting_receipt(
        LearningSettingReceipt(
            receipt_id=str(uuid4()),
            tenant_id=trusted.tenant_id,
            subject_ref=trusted.subject_ref,
            operation_key="atomic-key",
            request_hash="a" * 64,
            settings_version=current.version,
            settings_json=current.to_dict(),
            submitted_at=utc_now(),
            audit_ref=trusted.audit_ref,
        )
    )
    updated = replace(
        current,
        online_enabled=False,
        version=current.version + 1,
        updated_at=utc_now(),
        audit_ref=trusted.audit_ref,
    )

    with pytest.raises(IdempotencyConflict):
        repository.apply_settings_update(
            updated,
            expected_version=current.version,
            receipt=LearningSettingReceipt(
                receipt_id=str(uuid4()),
                tenant_id=trusted.tenant_id,
                subject_ref=trusted.subject_ref,
                operation_key="atomic-key",
                request_hash="b" * 64,
                settings_version=updated.version,
                settings_json=updated.to_dict(),
                submitted_at=utc_now(),
                audit_ref=trusted.audit_ref,
            ),
        )

    persisted = repository.get_settings(trusted.tenant_id, trusted.subject_ref)
    assert persisted is not None
    assert persisted.version == current.version
    assert persisted.online_enabled is True
