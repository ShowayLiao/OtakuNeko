"""SQLite persistence tests for Core-P2 Task Query admission."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from tests.harness.support import make_run_state

from harness_adapters.state.schema import (
    SCHEMA_V1,
    SCHEMA_V2,
    SCHEMA_V3,
    SCHEMA_V4,
    SCHEMA_V5,
    SCHEMA_V6,
    SCHEMA_V7,
    SCHEMA_VERSION,
)
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.codec import digest_json, to_jsonable
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryConflictError,
    TaskQueryReceipt,
    TaskQueryRequest,
    TaskQueryStatus,
)
from harness_core.runtime.task_query import TaskQueryAdmission

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "task_query_v1.json"


def _fixture() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_task_query_admission_survives_journal_restart(tmp_path: Path) -> None:
    fixture = _fixture()
    authority = TaskQueryAuthority(**fixture["trusted_producer"])
    request = TaskQueryRequest.from_dict(fixture["request"])
    journal_path = tmp_path / "task-query.db"

    with SQLiteRunJournal(journal_path) as first_journal:
        first_receipt = asyncio.run(
            TaskQueryAdmission(first_journal, id_factory=lambda: "query-durable").submit(
                authority, request
            )
        )

    with SQLiteRunJournal(journal_path) as reopened:
        admission = TaskQueryAdmission(reopened, id_factory=lambda: "query-duplicate")
        replayed = asyncio.run(admission.submit(authority, request))
        reconciled = asyncio.run(admission.get_by_submission(authority, request.submission_key))

    assert first_receipt.query_id == "query-durable"
    assert replayed == first_receipt
    assert reconciled == first_receipt


def test_task_query_restart_rejects_changed_content_for_same_key(tmp_path: Path) -> None:
    fixture = _fixture()
    authority = TaskQueryAuthority(**fixture["trusted_producer"])
    request = TaskQueryRequest.from_dict(fixture["request"])
    journal_path = tmp_path / "task-query-conflict.db"

    with SQLiteRunJournal(journal_path) as journal:
        asyncio.run(
            TaskQueryAdmission(journal, id_factory=lambda: "query-durable").submit(
                authority, request
            )
        )

    changed = TaskQueryRequest.from_dict({**fixture["request"], "profile_version": "2.0"})
    with SQLiteRunJournal(journal_path) as reopened, pytest.raises(TaskQueryConflictError):
        asyncio.run(
            TaskQueryAdmission(reopened, id_factory=lambda: "query-other").submit(
                authority, changed
            )
        )


def test_v6_journal_migrates_without_losing_existing_runs(tmp_path: Path) -> None:
    journal_path = tmp_path / "legacy-v6.db"
    state = make_run_state(run_id="legacy-run")
    connection = sqlite3.connect(journal_path)
    for migration in (SCHEMA_V1, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4, SCHEMA_V5, SCHEMA_V6):
        for statement in migration:
            connection.execute(statement)
    connection.execute(
        "INSERT INTO runs(run_id, state_version, status, state_json) VALUES (?, ?, ?, ?)",
        (state.run_id, state.state_version, state.status.value, json.dumps(state.to_dict())),
    )
    connection.execute("PRAGMA user_version = 6")
    connection.commit()
    connection.close()

    with SQLiteRunJournal(journal_path) as migrated:
        assert asyncio.run(migrated.load_run("legacy-run")) == state
        assert migrated._connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_v7_journal_adds_dispatch_state_columns_without_losing_queries(tmp_path: Path) -> None:
    journal_path = tmp_path / "legacy-v7.db"
    fixture = _fixture()
    authority = TaskQueryAuthority(**fixture["trusted_producer"])
    request = TaskQueryRequest.from_dict(fixture["request"])
    request_digest = digest_json(
        {"authority": authority.digest_fields(), "request": request.to_dict()}
    )
    receipt = TaskQueryReceipt(
        query_id="legacy-query",
        producer_id=authority.producer_id,
        tenant_id=authority.tenant_id,
        authorization_subject_ref=authority.authorization_subject_ref,
        submission_key=request.submission_key,
        request_digest=request_digest,
        status=TaskQueryStatus.ACCEPTED,
    )

    connection = sqlite3.connect(journal_path)
    for migration in (
        SCHEMA_V1,
        SCHEMA_V2,
        SCHEMA_V3,
        SCHEMA_V4,
        SCHEMA_V5,
        SCHEMA_V6,
        SCHEMA_V7,
    ):
        for statement in migration:
            connection.execute(statement)
    connection.execute(
        """INSERT INTO task_queries (
            query_id, tenant_id, producer_id, authorization_subject_ref,
            submission_key, request_digest, status, priority, mutex_key,
            authority_json, request_json, receipt_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            receipt.query_id,
            authority.tenant_id,
            authority.producer_id,
            authority.authorization_subject_ref or "",
            request.submission_key,
            request_digest,
            receipt.status.value,
            request.priority,
            request.mutex_key,
            json.dumps(authority.digest_fields()),
            json.dumps(to_jsonable(request.to_dict())),
            json.dumps(receipt.to_dict()),
        ),
    )
    connection.execute("PRAGMA user_version = 7")
    connection.commit()
    connection.close()

    with SQLiteRunJournal(journal_path) as migrated:
        loaded = asyncio.run(migrated.get_by_id(receipt.query_id))
        assert loaded is not None
        assert loaded.authority == authority
        assert loaded.request == request
        assert loaded.receipt == receipt
        row = migrated._connection.execute(
            "SELECT status_version, failure_code, task_run_start_json "
            "FROM task_queries WHERE query_id = ?",
            (receipt.query_id,),
        ).fetchone()
        assert tuple(row) == (1, None, None)
        assert migrated._connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
