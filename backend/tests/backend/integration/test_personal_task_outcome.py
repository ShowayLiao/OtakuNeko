from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from tests.backend.personal_p5_support import (
    FakeSubmitter,
    context,
    coordinator,
    evidence_refs,
    learning,
    make_task,
    seed,
)

from harness_adapters.personal_task_query import task_run_scopes
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.errors import (
    EvidenceConflict,
    IdempotencyConflict,
    PersonalAccessDenied,
)
from otakuneko_personal.learning_contracts import RunOutcomeRecord
from otakuneko_personal.outcomes import RunOutcome, _payload
from otakuneko_personal_infrastructure.repository import PersonalRepository


def _setup(tmp_path):
    database = SqliteDatabase(tmp_path / "personal-outcomes.sqlite3")
    source, evidence = seed(database)
    repository, settings, planner, outcomes = learning(database)
    trusted = context()
    return database, source, evidence, repository, settings, planner, outcomes, trusted


def test_non_terminal_run_outcome_keeps_task_waiting(tmp_path) -> None:
    _, source, evidence, repository, _, planner, outcomes, trusted = _setup(tmp_path)
    task = make_task(planner, trusted, source, evidence[:1])

    updated = outcomes.ingest(
        trusted,
        RunOutcome(run_id="run-waiting", task_id=task.task_id, status="waiting"),
    )

    assert updated.status == "waiting_run"
    persisted = repository.get_task(trusted.tenant_id, trusted.subject_ref, task.task_id)
    assert persisted is not None
    assert persisted.status == "waiting_run"


def test_run_start_gate_rejects_task_after_incremental_revocation(tmp_path) -> None:
    _, source, evidence, repository, settings, planner, _, trusted = _setup(tmp_path)
    authorized = settings.update(
        trusted,
        expected_version=1,
        changes={"incremental_enabled": True},
        operation_key="enable-incremental-for-run-start",
    )
    task_context = context(scopes=trusted.scopes | frozenset({"personal.learning.incremental"}))
    task = make_task(
        planner,
        task_context,
        source,
        evidence[:1],
        trigger_source="event",
        required_scopes=frozenset({"personal.learning.incremental"}),
    )
    task_coordinator = coordinator(repository, FakeSubmitter())

    assert (
        task_coordinator.authorize_run_start(
            task_context,
            task.task_id,
            query_id="query-before-revocation",
        )
        == task
    )
    settings.update(
        trusted,
        expected_version=authorized.version,
        changes={"incremental_enabled": False},
        operation_key="revoke-incremental-before-run-start",
    )

    assert (
        task_coordinator.authorize_run_start(
            task_context,
            task.task_id,
            query_id="query-before-revocation",
        )
        is None
    )


def test_run_start_grants_the_frozen_lane_and_external_source_scopes(tmp_path) -> None:
    _, source, evidence, repository, settings, planner, _, trusted = _setup(tmp_path)
    settings.update(
        trusted,
        expected_version=1,
        changes={"incremental_enabled": True, "external_sources_enabled": True},
        operation_key="enable-external-incremental-for-run-start",
    )
    source_scope = "personal.source.bangumi.account.read"
    planning_context = context(
        scopes=trusted.scopes | frozenset({"personal.learning.incremental", source_scope})
    )
    task = make_task(
        planner,
        planning_context,
        source,
        evidence[:1],
        trigger_source="event",
        required_scopes=frozenset({"personal.learning.incremental", source_scope}),
        requires_external_source=True,
    )
    task_coordinator = coordinator(repository, FakeSubmitter())
    # The run-start factory starts from base Personal scopes, which contain the
    # lane but never a ``personal.source.*`` scope.
    base_context = context(scopes=trusted.scopes | frozenset({"personal.learning.incremental"}))
    assert (
        task_coordinator.authorize_run_start(
            base_context,
            task.task_id,
            query_id="query-external-source",
        )
        is None
    )

    granted = task_run_scopes(task)
    assert granted == frozenset({"personal.learning.incremental", source_scope})
    granted_context = replace(base_context, scopes=frozenset(base_context.scopes | granted))
    assert (
        task_coordinator.authorize_run_start(
            granted_context,
            task.task_id,
            query_id="query-external-source",
        )
        == task
    )


def test_task_run_scopes_grants_only_the_frozen_lane_and_source_reads(tmp_path) -> None:
    _, source, evidence, _, _, planner, _, trusted = _setup(tmp_path)
    task = make_task(planner, trusted, source, evidence[:1])
    snapshot = dict(task.budget_snapshot)
    lane_snapshot = dict(snapshot["personal_learning"])
    snapshot["personal_learning"] = lane_snapshot

    lane_snapshot["required_scopes"] = [
        "personal.learning.incremental",
        "personal.source.bangumi.account.read",
        "personal.memory.write",
    ]
    assert task_run_scopes(replace(task, budget_snapshot=snapshot)) == frozenset(
        {"personal.learning.incremental", "personal.source.bangumi.account.read"}
    )

    lane_snapshot["required_scopes"] = [
        "personal.learning.incremental",
        "personal.learning.dreaming",
    ]
    assert task_run_scopes(replace(task, budget_snapshot=snapshot)) is None

    lane_snapshot["required_scopes"] = []
    assert task_run_scopes(replace(task, budget_snapshot=snapshot)) is None

    snapshot["personal_learning"] = "not-a-mapping"
    assert task_run_scopes(replace(task, budget_snapshot=snapshot)) is None


def test_terminal_outcome_without_domain_receipts_does_not_advance_progress(tmp_path) -> None:
    _, source, evidence, repository, _, planner, outcomes, trusted = _setup(tmp_path)
    task = make_task(planner, trusted, source, evidence[:1])

    updated = outcomes.ingest(
        trusted,
        RunOutcome(
            run_id="run-no-receipts",
            task_id=task.task_id,
            status="terminal",
            succeeded=True,
            analyzed_evidence_refs=evidence_refs(*evidence[:1]),
        ),
    )

    assert updated.status == "waiting_run"
    assert repository.list_progress(trusted.tenant_id, trusted.subject_ref, task.task_id) == ()


def test_frozen_evidence_range_survives_restart_and_duplicate_outcome(tmp_path) -> None:
    database, source, evidence, repository, _, planner, outcomes, trusted = _setup(tmp_path)
    task = make_task(planner, trusted, source, evidence[:1])
    outcome = RunOutcome(
        run_id="run-frozen",
        task_id=task.task_id,
        status="terminal",
        succeeded=True,
        result_ref="result-1",
        receipt_refs=("receipt-1",),
        analyzed_evidence_refs=evidence_refs(*evidence[:1]),
    )

    first = outcomes.ingest(trusted, outcome)
    assert first.status == "succeeded"
    assert len(repository.list_progress(trusted.tenant_id, trusted.subject_ref, task.task_id)) == 1

    restarted_repository, _, _, restarted_outcomes = learning(database)
    duplicate = restarted_outcomes.ingest(trusted, outcome)
    assert duplicate.status == "succeeded"
    assert (
        len(
            restarted_repository.list_progress(trusted.tenant_id, trusted.subject_ref, task.task_id)
        )
        == 1
    )

    with pytest.raises(IdempotencyConflict):
        restarted_outcomes.ingest(
            trusted,
            RunOutcome(
                run_id="run-frozen",
                task_id=task.task_id,
                status="terminal",
                succeeded=True,
                result_ref="result-2",
                receipt_refs=("receipt-1",),
                analyzed_evidence_refs=evidence_refs(*evidence[:1]),
            ),
        )


def test_partial_success_keeps_unprocessed_evidence(tmp_path) -> None:
    _, source, evidence, repository, _, planner, outcomes, trusted = _setup(tmp_path)
    task = make_task(planner, trusted, source, evidence)

    updated = outcomes.ingest(
        trusted,
        RunOutcome(
            run_id="run-partial",
            task_id=task.task_id,
            status="terminal",
            succeeded=True,
            receipt_refs=("receipt-a",),
            analyzed_evidence_refs=evidence_refs(*evidence[:1]),
            partial=True,
        ),
    )

    assert updated.status == "queued"
    assert updated.receipt_refs == ("receipt-a",)
    progress = repository.list_progress(trusted.tenant_id, trusted.subject_ref, task.task_id)
    assert {(item.evidence_id, item.evidence_version) for item in progress} == {
        (evidence[0].evidence_id, evidence[0].version)
    }


def test_new_evidence_during_run_is_not_consumed_by_current_task(tmp_path) -> None:
    _, source, evidence, _, _, planner, outcomes, trusted = _setup(tmp_path)
    task = make_task(planner, trusted, source, evidence[:1])

    with pytest.raises(EvidenceConflict):
        outcomes.ingest(
            trusted,
            RunOutcome(
                run_id="run-new-evidence",
                task_id=task.task_id,
                status="terminal",
                succeeded=True,
                receipt_refs=("receipt-1",),
                analyzed_evidence_refs=evidence_refs(evidence[1]),
            ),
        )


def test_unknown_submission_reconciled_by_original_key(tmp_path) -> None:
    database = SqliteDatabase(tmp_path / "personal-submission.sqlite3")
    source, evidence = seed(database)
    repository, _, planner, _ = learning(database)
    trusted = context()
    task = make_task(planner, trusted, source, evidence[:1])
    submitter = FakeSubmitter(unknown_first=True)
    tasks = coordinator(repository, submitter)

    first = asyncio.run(tasks.dispatch(trusted, task.task_id))
    assert first.status == "queued"
    first_submission = repository.get_submission(
        trusted.tenant_id, trusted.subject_ref, "personal-task:" + task.task_id
    )
    assert first_submission is not None
    assert first_submission.query_id is None

    second = asyncio.run(tasks.dispatch(trusted, task.task_id))
    assert second.status == "waiting_run"
    assert second.linked_query_id is not None
    assert len(submitter.submissions) == 2
    assert submitter.submissions[0].request_hash == submitter.submissions[1].request_hash


def test_incremental_off_with_dreaming_on_only_ingests_authorized_range(tmp_path) -> None:
    database = SqliteDatabase(tmp_path / "personal-lane.sqlite3")
    source, evidence = seed(database)
    _, settings, planner, _ = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted, is_new_user=True, informed=True)
    assert initialized.incremental_enabled is False
    assert initialized.dreaming_enabled is True

    with pytest.raises(PersonalAccessDenied):
        make_task(
            planner,
            trusted,
            source,
            evidence[:1],
            trigger_source="event",
            lane="incremental",
        )

    dreamed = make_task(
        planner,
        trusted,
        source,
        evidence,
        trigger_source="event",
        lane="dreaming",
    )
    assert dreamed.status == "queued"
    assert dreamed.trigger_source == "event"


def test_online_off_does_not_revoke_separately_authorized_incremental_lane(tmp_path) -> None:
    database = SqliteDatabase(tmp_path / "personal-online-lane.sqlite3")
    source, evidence = seed(database)
    _, settings, planner, _ = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted)
    updated = settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"online_enabled": False, "incremental_enabled": True},
        operation_key="disable-online-enable-incremental",
    )
    assert updated.online_enabled is False
    assert updated.incremental_enabled is True

    task = make_task(
        planner,
        trusted,
        source,
        evidence[:1],
        trigger_source="event",
        lane="incremental",
    )

    assert task.status == "queued"


def test_background_budget_reserves_once_and_blocks_dispatch_after_daily_limit(tmp_path) -> None:
    database = SqliteDatabase(tmp_path / "personal-budget.sqlite3")
    source, evidence = seed(database)
    repository, settings, planner, _ = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted)
    settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"incremental_enabled": True},
        operation_key="enable-single-daily-run",
        background_budget={"max_evidence_items_per_run": 2, "max_runs_per_day": 1},
    )
    first_task = make_task(
        planner, trusted, source, evidence[:1], trigger_source="event", lane="incremental"
    )
    second_task = make_task(
        planner, trusted, source, evidence[1:], trigger_source="event", lane="incremental"
    )
    submitter = FakeSubmitter(unknown_first=True)
    tasks = coordinator(repository, submitter)

    first_attempt = asyncio.run(tasks.dispatch(trusted, first_task.task_id))
    assert first_attempt.status == "queued"
    assert len(submitter.submissions) == 1

    replay = asyncio.run(tasks.dispatch(trusted, first_task.task_id))
    assert replay.status == "waiting_run"
    assert len(submitter.submissions) == 2

    with pytest.raises(PersonalAccessDenied, match="daily background run budget"):
        asyncio.run(tasks.dispatch(trusted, second_task.task_id))
    assert len(submitter.submissions) == 2


def test_raising_daily_limit_dispatches_tasks_queued_under_previous_budget(tmp_path) -> None:
    database = SqliteDatabase(tmp_path / "personal-raised-budget.sqlite3")
    source, evidence = seed(database)
    repository, settings, planner, _ = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted)
    tight = settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"incremental_enabled": True},
        operation_key="enable-tight-daily-budget",
        background_budget={"max_evidence_items_per_run": 20, "max_runs_per_day": 1},
    )
    first_task = make_task(
        planner, trusted, source, evidence[:1], trigger_source="event", lane="incremental"
    )
    second_task = make_task(
        planner, trusted, source, evidence[1:], trigger_source="event", lane="incremental"
    )
    tasks = coordinator(repository, FakeSubmitter())

    assert asyncio.run(tasks.dispatch(trusted, first_task.task_id)).status == "waiting_run"

    settings.update(
        trusted,
        expected_version=tight.version,
        changes={},
        operation_key="raise-daily-budget",
        background_budget={"max_runs_per_day": 3},
    )

    # The second task still carries the tighter frozen snapshot; the raise applies.
    assert asyncio.run(tasks.dispatch(trusted, second_task.task_id)).status == "waiting_run"
    assert (
        repository.background_dispatch_count(
            trusted.tenant_id,
            trusted.subject_ref,
            datetime.now(UTC).date().isoformat(),
        )
        == 2
    )


def test_dispatch_rechecks_only_the_task_lane_that_was_revoked(tmp_path) -> None:
    database = SqliteDatabase(tmp_path / "personal-lane-dispatch.sqlite3")
    source, evidence = seed(database)
    repository, settings, planner, _ = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted, is_new_user=True, informed=True)
    enabled = settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"incremental_enabled": True, "dreaming_enabled": True},
        operation_key="enable-independent-lanes",
        informed=True,
    )
    incremental = make_task(
        planner, trusted, source, evidence[:1], trigger_source="event", lane="incremental"
    )
    dreaming = make_task(
        planner, trusted, source, evidence[1:], trigger_source="schedule", lane="dreaming"
    )
    settings.update(
        trusted,
        expected_version=enabled.version,
        changes={"incremental_enabled": False},
        operation_key="revoke-only-incremental",
    )
    submitter = FakeSubmitter()
    tasks = coordinator(repository, submitter)

    cancelled_incremental = asyncio.run(tasks.dispatch(trusted, incremental.task_id))
    dispatched_dreaming = asyncio.run(tasks.dispatch(trusted, dreaming.task_id))

    assert cancelled_incremental.status == "cancelled"
    assert cancelled_incremental.result_ref == "authorization_revoked"
    assert dispatched_dreaming.status == "waiting_run"
    assert len(submitter.submissions) == 1


def test_revoked_background_authorization_cancels_result_without_advancing_progress(
    tmp_path,
) -> None:
    database = SqliteDatabase(tmp_path / "personal-revoked-result.sqlite3")
    source, evidence = seed(database)
    repository, settings, planner, outcomes = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted)
    enabled = settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"incremental_enabled": True},
        operation_key="enable-before-run-result",
    )
    task = make_task(
        planner, trusted, source, evidence[:1], trigger_source="event", lane="incremental"
    )
    task = asyncio.run(coordinator(repository, FakeSubmitter()).dispatch(trusted, task.task_id))
    assert task.status == "waiting_run"
    settings.update(
        trusted,
        expected_version=enabled.version,
        changes={"incremental_enabled": False},
        operation_key="disable-before-run-result",
    )

    result = outcomes.ingest(
        trusted,
        RunOutcome(
            run_id="run-after-revocation",
            task_id=task.task_id,
            status="terminal",
            succeeded=True,
            receipt_refs=("receipt-after-revocation",),
            analyzed_evidence_refs=evidence_refs(*evidence[:1]),
        ),
    )

    assert result.status == "cancelled"
    assert result.result_ref == "authorization_revoked"
    assert repository.list_progress(trusted.tenant_id, trusted.subject_ref, task.task_id) == ()


def test_background_dispatch_reservation_is_atomic_idempotent_and_utc_scoped(tmp_path) -> None:
    database = SqliteDatabase(tmp_path / "personal-budget-recovery.sqlite3")
    source, evidence = seed(database)
    repository, settings, planner, _ = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted)
    enabled = settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"incremental_enabled": True},
        operation_key="enable-budget-recovery",
        background_budget={"max_evidence_items_per_run": 2, "max_runs_per_day": 1},
    )
    first_task = make_task(
        planner, trusted, source, evidence[:1], trigger_source="event", lane="incremental"
    )
    second_task = make_task(
        planner, trusted, source, evidence[1:], trigger_source="event", lane="incremental"
    )

    def reserve(task, utc_date: str) -> bool:
        return repository.reserve_background_dispatch(
            task,
            utc_date=utc_date,
            max_runs_per_day=1,
            settings_version=enabled.version,
            reserved_at=f"{utc_date}T23:59:59Z",
            audit_ref=trusted.audit_ref,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        duplicate_results = list(pool.map(lambda _: reserve(first_task, "2026-11-26"), range(2)))
    assert duplicate_results == [True, True]
    assert (
        repository.background_dispatch_count(trusted.tenant_id, trusted.subject_ref, "2026-11-26")
        == 1
    )

    restarted_repository, _, _, _ = learning(database)
    assert (
        restarted_repository.reserve_background_dispatch(
            first_task,
            utc_date="2026-11-27",
            max_runs_per_day=1,
            settings_version=enabled.version,
            reserved_at="2026-11-27T00:00:01Z",
            audit_ref=trusted.audit_ref,
        )
        is True
    )
    assert (
        restarted_repository.background_dispatch_count(
            trusted.tenant_id, trusted.subject_ref, "2026-11-27"
        )
        == 0
    )
    assert (
        restarted_repository.reserve_background_dispatch(
            second_task,
            utc_date="2026-11-27",
            max_runs_per_day=1,
            settings_version=enabled.version,
            reserved_at="2026-11-27T00:00:02Z",
            audit_ref=trusted.audit_ref,
        )
        is True
    )
    assert (
        restarted_repository.background_dispatch_count(
            trusted.tenant_id, trusted.subject_ref, "2026-11-27"
        )
        == 1
    )


def test_outcome_replay_after_crash_between_outcome_and_task_update(tmp_path) -> None:
    _, source, evidence, repository, _, planner, outcomes, trusted = _setup(tmp_path)
    task = make_task(planner, trusted, source, evidence[:1])
    outcome = RunOutcome(
        run_id="run-crash-window",
        task_id=task.task_id,
        status="terminal",
        succeeded=True,
        result_ref="result-crash",
        receipt_refs=("receipt-crash",),
        analyzed_evidence_refs=evidence_refs(*evidence[:1]),
    )

    # Simulate a crash after the durable outcome row was written but before the
    # task transition committed; the retry must heal the task instead of
    # returning the stale queued task.
    repository.add_outcome(
        trusted.tenant_id,
        trusted.subject_ref,
        RunOutcomeRecord(
            run_id=outcome.run_id,
            task_id=task.task_id,
            status="terminal",
            payload=_payload(outcome),
            observed_at="2026-11-22T12:00:00Z",
            audit_ref=trusted.audit_ref,
        ),
    )

    healed = outcomes.ingest(trusted, outcome)

    assert healed.status == "succeeded"
    assert healed.linked_run_id == "run-crash-window"
    assert len(repository.list_progress(trusted.tenant_id, trusted.subject_ref, task.task_id)) == 1


def test_task_input_unavailable_skips_task_and_releases_dispatch(tmp_path) -> None:
    database = SqliteDatabase(tmp_path / "personal-skip-release.sqlite3")
    source, evidence = seed(database)
    repository, settings, planner, outcomes = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted)
    settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"incremental_enabled": True},
        operation_key="enable-skip-release",
        background_budget={"max_evidence_items_per_run": 2, "max_runs_per_day": 1},
    )
    task = make_task(
        planner, trusted, source, evidence[:1], trigger_source="event", lane="incremental"
    )
    submitter = FakeSubmitter()
    tasks = coordinator(repository, submitter)
    dispatched = asyncio.run(tasks.dispatch(trusted, task.task_id))
    assert dispatched.status == "waiting_run"
    today = datetime.now(UTC).date().isoformat()
    assert repository.background_dispatch_count(trusted.tenant_id, trusted.subject_ref, today) == 1

    updated = outcomes.ingest(
        trusted,
        RunOutcome(
            run_id="run-evidence-gone",
            task_id=task.task_id,
            status="terminal",
            succeeded=False,
            failure_code="task_input_unavailable",
        ),
    )

    assert updated.status == "skipped"
    assert updated.result_ref == "evidence_unavailable"
    assert repository.background_dispatch_count(trusted.tenant_id, trusted.subject_ref, today) == 0


def test_stale_evidence_task_is_skipped_before_dispatch(tmp_path) -> None:
    database = SqliteDatabase(tmp_path / "personal-stale-skip.sqlite3")
    source, evidence = seed(database)
    repository, settings, planner, _ = learning(database)
    trusted = context()
    initialized = settings.get_or_initialize(trusted)
    settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"incremental_enabled": True},
        operation_key="enable-stale-skip",
        background_budget={"max_evidence_items_per_run": 2, "max_runs_per_day": 1},
    )
    task = make_task(
        planner, trusted, source, evidence[:1], trigger_source="event", lane="incremental"
    )
    submitter = FakeSubmitter()
    tasks = coordinator(repository, submitter)
    PersonalRepository(database).invalidate_source_version_evidence(
        source.tenant_id,
        source.subject_ref,
        source.owner_service,
        source.source_kind,
        source.source_id,
        source.source_version,
        audit_ref="test-evidence-invalidated",
    )

    with pytest.raises(EvidenceConflict):
        asyncio.run(tasks.dispatch(trusted, task.task_id))
    today = datetime.now(UTC).date().isoformat()
    assert repository.background_dispatch_count(trusted.tenant_id, trusted.subject_ref, today) == 0
    assert submitter.submissions == []

    skipped = tasks.skip_if_evidence_is_stale(trusted, task.task_id)
    assert skipped is not None
    assert skipped.status == "skipped"
    assert skipped.result_ref == "evidence_unavailable"

    replayed = tasks.skip_if_evidence_is_stale(trusted, task.task_id)
    assert replayed is not None
    assert replayed.status == "skipped"
