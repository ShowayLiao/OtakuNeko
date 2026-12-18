from __future__ import annotations

import asyncio

import pytest
from tests.backend.personal_p5_support import (
    FakeSubmitter,
    context,
    coordinator,
    learning,
    make_task,
    seed,
)

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.errors import PersonalAccessDenied


def _setup(tmp_path):
    database = SqliteDatabase(tmp_path / "personal-grants.sqlite3")
    source, evidence = seed(database)
    repository, settings, planner, _ = learning(database)
    return source, evidence, settings, planner, repository


def test_delegation_cannot_exceed_granted_learning_scopes(tmp_path) -> None:
    source, evidence, _, planner, _ = _setup(tmp_path)
    delegated = context(
        scopes=frozenset({"personal.learning.write", "personal.task.read"}),
        delegation_ref="delegation-limited",
    )
    with pytest.raises(PersonalAccessDenied):
        make_task(
            planner,
            delegated,
            source,
            evidence[:1],
            required_scopes=frozenset({"personal.learning.admin"}),
        )


def test_revoked_delegation_cannot_dispatch_task_query(tmp_path) -> None:
    source, evidence, _, planner, repository = _setup(tmp_path)
    trusted = context()
    task = make_task(planner, trusted, source, evidence[:1])

    revoked = context(
        scopes=frozenset({"personal.task.read"}),
        delegation_ref="delegation-revoked",
    )
    submitter = FakeSubmitter()
    tasks = coordinator(repository, submitter)

    with pytest.raises(PersonalAccessDenied):
        asyncio.run(tasks.dispatch(revoked, task.task_id))
    assert submitter.submissions == []


def test_historical_lookback_requires_separate_authorization(tmp_path) -> None:
    source, evidence, settings, planner, _ = _setup(tmp_path)
    trusted = context()
    initialized = settings.get_or_initialize(trusted)
    assert initialized.historical_lookback_enabled is False

    with pytest.raises(PersonalAccessDenied):
        make_task(
            planner,
            trusted,
            source,
            evidence[:1],
            requires_historical_lookback=True,
        )

    settings.update(
        trusted,
        expected_version=initialized.version,
        changes={"historical_lookback_enabled": True},
        operation_key="historical-lookback-grant",
    )
    task = make_task(
        planner,
        trusted,
        source,
        evidence[:1],
        requires_historical_lookback=True,
    )
    assert task.status == "queued"
