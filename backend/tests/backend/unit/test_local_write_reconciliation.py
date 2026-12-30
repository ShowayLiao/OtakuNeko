"""Local write outcomes are reconciled from their committed idempotency receipt.

A local write claims its idempotency reservation in the same transaction that
commits the effect, so the receipt is authoritative after a lost tool outcome:
no receipt means "not applied", a completed one can replay the same envelope.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass

from harness_adapters.business.definitions import (
    BUSINESS_WRITE_CAPABILITY_IDS,
    CAPABILITIES_BY_ID,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.tools import ReconciliationMode, ToolInvocation
from otakuneko_backend.local_write_reconciliation import (
    _COLLECT_LIBRARY_ITEM_FIELDS,
    LocalWriteReconciler,
)
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet

_TENANT = "tenant-reconciliation"
_USER = "user-reconciliation"
_DIGEST = "sha256:" + "0" * 64


@dataclass(frozen=True)
class _Case:
    context: ExecutionContext
    invocation: ToolInvocation


def _case(
    capability_id: str,
    *,
    arguments: dict[str, object],
    scopes: frozenset[str] | None = None,
) -> _Case:
    definition = CAPABILITIES_BY_ID[capability_id]
    scope = definition.permission_requirements[0]
    granted = frozenset({scope}) if scopes is None else scopes
    invocation = ToolInvocation(
        invocation_id="invocation-reconciliation",
        run_id="run-reconciliation",
        step_id="step-reconciliation",
        model_call_id="model-reconciliation",
        capability_id=capability_id,
        capability_version=definition.capability_version,
        action_id=definition.action_id,
        arguments=arguments,
        trusted_principal_id=_USER,
        trusted_tenant_id=_TENANT,
        trusted_scopes=granted,
        idempotency_key="idempotency-reconciliation",
    )
    context = ExecutionContext(
        principal_id=_USER,
        principal_kind="user",
        tenant_id=_TENANT,
        roles=frozenset(),
        scopes=granted,
        run_id="run-reconciliation",
        trace_id="trace-reconciliation",
        session_id="session-reconciliation",
        capability_allowlist=frozenset({capability_id}),
        policy_version="policy-v1",
        authorization_subject_ref=invocation.trusted_authorization_subject_ref,
    )
    return _Case(context=context, invocation=invocation)


def _query(
    repositories: SqliteRepositorySet,
    case: _Case,
) -> ReconciliationObservation:
    return asyncio.run(
        LocalWriteReconciler(repositories).query_outcome(case.invocation, case.context)
    )


def _claim(repositories: SqliteRepositorySet, *, action: str, request_key: str) -> None:
    with repositories.transaction() as transaction:
        assert transaction.claim_idempotency(
            _TENANT, _USER, _USER, None, action, request_key, _DIGEST
        )


def _complete(
    repositories: SqliteRepositorySet,
    *,
    action: str,
    request_key: str,
    result: object,
) -> None:
    _claim(repositories, action=action, request_key=request_key)
    with repositories.transaction() as transaction:
        assert (
            transaction.complete_idempotency(
                _TENANT,
                _USER,
                _USER,
                None,
                action,
                request_key,
                _DIGEST,
                json.dumps(result),
            )
            == 1
        )


def test_all_local_writes_declare_query_reconciliation() -> None:
    for capability_id in BUSINESS_WRITE_CAPABILITY_IDS:
        assert CAPABILITIES_BY_ID[capability_id].reconciliation_mode is ReconciliationMode.QUERY


def test_completed_calendar_receipt_replays_the_tool_envelope(
    sqlite_repositories: SqliteRepositorySet,
) -> None:
    entry = {
        "entry_id": "entry-1",
        "title": "Episode 1",
        "starts_at": "2026-12-05T20:00:00+08:00",
        "revision": 1,
    }
    _complete(
        sqlite_repositories,
        action="calendar.create_user_event",
        request_key="cal-watch-test-01",
        result=entry,
    )
    case = _case(
        "otakuneko.calendar_create",
        arguments={
            "request_key": "cal-watch-test-01",
            "title": "Episode 1",
            "starts_at": "2026-12-05T20:00:00+08:00",
            "timezone": "Asia/Shanghai",
            "media_id": "media-1",
        },
    )

    observation = _query(sqlite_repositories, case)

    assert observation.invocation_id == "invocation-reconciliation"
    assert observation.outcome is ReconciliationOutcome.CONFIRMED_SUCCEEDED
    assert observation.output == {
        "ok": True,
        "data": {"calendar_entry": entry},
        "error": None,
    }


def test_completed_library_collect_receipt_replays_the_collect_envelope(
    sqlite_repositories: SqliteRepositorySet,
) -> None:
    item = {
        "library_item_id": "library-item-1",
        "media_id": "media-1",
        "status": "planned",
        "rating": None,
        "revision": 1,
        "tags": ["plan-to-watch"],
    }
    _complete(
        sqlite_repositories,
        action="library.add_or_update",
        request_key="collect-tmdb-1391021-20261204-a1",
        result=item,
    )
    case = _case(
        "otakuneko.library_collect",
        arguments={
            "request_key": "collect-tmdb-1391021-20261204-a1",
            "provider": "tmdb",
            "entity_type": "movie",
            "external_id": "1391021",
            "status": "planned",
        },
    )

    observation = _query(sqlite_repositories, case)

    assert observation.outcome is ReconciliationOutcome.CONFIRMED_SUCCEEDED
    output = observation.output
    assert output is not None
    assert output["ok"] is True
    data = output["data"]
    assert data["media_id"] == "media-1"
    assert data["library_item_id"] == "library-item-1"
    item_projection = data["library_item"]
    assert item_projection["library_item_id"] == "library-item-1"
    assert item_projection["media_id"] == "media-1"
    assert item_projection["status"] == "planned"
    assert list(item_projection["tags"]) == ["plan-to-watch"]
    assert item_projection["revision"] == 1
    assert item_projection["media_title"] is None
    assert item_projection["pinned"] is None
    assert set(item_projection) == set(_COLLECT_LIBRARY_ITEM_FIELDS)


def test_missing_receipt_reports_not_applied(
    sqlite_repositories: SqliteRepositorySet,
) -> None:
    case = _case(
        "otakuneko.calendar_create",
        arguments={
            "request_key": "cal-watch-missing",
            "title": "Episode 1",
            "starts_at": "2026-12-05T20:00:00+08:00",
            "timezone": "Asia/Shanghai",
        },
    )

    observation = _query(sqlite_repositories, case)

    assert observation.outcome is ReconciliationOutcome.CONFIRMED_NOT_APPLIED
    assert observation.output is None


def test_in_progress_receipt_stays_unknown(
    sqlite_repositories: SqliteRepositorySet,
) -> None:
    _claim(sqlite_repositories, action="calendar.create_user_event", request_key="cal-claimed")
    case = _case(
        "otakuneko.calendar_create",
        arguments={"request_key": "cal-claimed"},
    )

    observation = _query(sqlite_repositories, case)

    assert observation.outcome is ReconciliationOutcome.UNKNOWN


def test_invocation_without_the_capability_scope_stays_unknown(
    sqlite_repositories: SqliteRepositorySet,
) -> None:
    case = _case(
        "otakuneko.calendar_create",
        arguments={"request_key": "cal-scope"},
        scopes=frozenset(),
    )

    observation = _query(sqlite_repositories, case)

    assert observation.outcome is ReconciliationOutcome.UNKNOWN


def test_library_removal_echoes_the_media_identifier(
    sqlite_repositories: SqliteRepositorySet,
) -> None:
    _complete(
        sqlite_repositories,
        action="library.remove",
        request_key="library-remove-1",
        result={"removed": True},
    )
    case = _case(
        "otakuneko.library_remove",
        arguments={"request_key": "library-remove-1", "media_id": "media-1"},
    )

    observation = _query(sqlite_repositories, case)

    assert observation.outcome is ReconciliationOutcome.CONFIRMED_SUCCEEDED
    assert observation.output == {
        "ok": True,
        "data": {"removed": True, "media_id": "media-1"},
        "error": None,
    }


def test_receipt_without_a_confirmed_effect_stays_unknown(
    sqlite_repositories: SqliteRepositorySet,
) -> None:
    _complete(
        sqlite_repositories,
        action="library.remove",
        request_key="library-remove-2",
        result={"removed": False},
    )
    case = _case(
        "otakuneko.library_remove",
        arguments={"request_key": "library-remove-2", "media_id": "media-1"},
    )

    observation = _query(sqlite_repositories, case)

    assert observation.outcome is ReconciliationOutcome.UNKNOWN


def test_non_uuid_media_lookup_returns_none_on_postgresql_dialect() -> None:
    from otakuneko_infrastructure.database import SqlExecutor
    from otakuneko_infrastructure.repositories import BusinessRepositories

    class _NoQueryConnection:
        def execute(self, sql: str, parameters: object = ()) -> object:
            raise AssertionError(f"unexpected SQL executed: {sql} {parameters}")

    repos = BusinessRepositories(SqlExecutor(_NoQueryConnection(), "postgresql"))
    owner = "00000000-0000-0000-0000-000000000001"
    assert repos.get_visible_media("tenant", owner, "400602") is None
    assert repos.get_library_item("tenant", owner, "400602") is None
    assert repos.get_library_item_by_id("tenant", owner, "not-a-uuid") is None
