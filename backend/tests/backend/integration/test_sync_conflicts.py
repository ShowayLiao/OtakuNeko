from __future__ import annotations

import asyncio

import pytest
from tests.backend.support.fake_account_sync import FakeConnector, setup_account_sync

from otakuneko_services.contracts import ServiceError


def _run(awaitable):
    return asyncio.run(awaitable)


def test_v1_import_pull_and_conflict_apis_are_retired(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    connector = FakeConnector()
    service, _ = setup_account_sync(sqlite_repositories, connector)
    calls = (
        service.import_collection(context, binding_id="binding", credential="token"),
        service.plan_sync(context, "binding"),
        service.apply_remote_changes(context, binding_id="binding", request_key="pull"),
        service.resolve_conflict(context, conflict_id="conflict", resolution="local"),
        service.update_preferences(context, binding_id="binding", pull_fields=("rating",)),
    )

    for call in calls:
        with pytest.raises(ServiceError, match="unsupported/retired_operation"):
            _run(call)

    assert connector.read_requests == []
    with sqlite_repositories.transaction() as tx:
        for table in (
            "external_collection_items",
            "sync_baselines",
            "sync_conflicts",
            "sync_operations",
        ):
            assert tx.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
