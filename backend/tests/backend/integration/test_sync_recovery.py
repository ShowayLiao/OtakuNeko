from __future__ import annotations

import asyncio

import pytest
from tests.backend.support.fake_account_sync import FakeConnector, setup_account_sync

from otakuneko_services.contracts import ServiceError


def _run(awaitable):
    return asyncio.run(awaitable)


def test_retired_provider_operations_cannot_be_replayed_or_queried(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    connector = FakeConnector()
    service, _ = setup_account_sync(sqlite_repositories, connector)

    for call in (
        service.push_fields(context, binding_id="binding", credential="token"),
        service.query_operation(context, "historical-operation", credential="token"),
    ):
        with pytest.raises(ServiceError, match="unsupported/retired_operation"):
            _run(call)

    assert connector.read_requests == []
    assert connector.pushes == []
    with sqlite_repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) FROM sync_operations").fetchone()[0] == 0
