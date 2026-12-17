from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.backend.support.fake_account_sync import (
    FakeConnector,
    entry,
    setup_account_sync,
)

from otakuneko_services.account_sync import RemoteCollectionPage
from otakuneko_services.contracts import ServiceError
from otakuneko_services.library import LibraryService


def _run(awaitable):
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def test_binding_snapshot_is_read_only_and_idempotent(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    connector = FakeConnector(
        pages=[
            RemoteCollectionPage(
                (
                    entry(
                        "subject-1",
                        status="completed",
                        rating=8,
                        notes="remote note",
                        episode_progress=5,
                    ),
                )
            )
        ]
    )
    service, catalog = setup_account_sync(sqlite_repositories, connector)
    _run(catalog.import_public(_maintain(context), "subject-1", title="Remote Work"))
    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            credential="token",
            request_key="f2-test_account_connectors-45-register_binding",
        )
    )

    snapshot = _run(
        service.create_remote_snapshot(
            context,
            binding_id=binding.binding_id,
            credential="token",
            request_key="snapshot-1",
        )
    )
    replay = _run(
        service.create_remote_snapshot(
            context,
            binding_id=binding.binding_id,
            credential="token",
            request_key="snapshot-1",
        )
    )

    assert binding.status == "active"
    assert not hasattr(binding, "credential")
    assert [item.binding_id for item in _run(service.list_bindings(context))] == [
        binding.binding_id
    ]
    assert snapshot == replay
    assert snapshot.completeness == "complete"
    assert snapshot.items[0].fields["rating"] == 8
    assert len(connector.read_requests) == 1
    assert _run(LibraryService(sqlite_repositories).list_items(context)).items == ()
    with sqlite_repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) FROM progress_records").fetchone()[0] == 0


def test_retired_sync_paths_cannot_import_pull_or_push(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    connector = FakeConnector(pages=[RemoteCollectionPage((entry("subject-1"),))])
    service, _ = setup_account_sync(sqlite_repositories, connector)
    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            credential="token",
            request_key="f2-test_account_connectors-82-register_binding",
        )
    )
    calls = (
        service.update_preferences(context, binding_id=binding.binding_id),
        service.import_collection(context, binding_id=binding.binding_id),
        service.plan_sync(context, binding.binding_id),
        service.apply_remote_changes(context, binding_id=binding.binding_id),
        service.resolve_conflict(context, conflict_id="old", resolution="local"),
        service.push_fields(context, binding_id=binding.binding_id),
        service.query_operation(context, "old"),
    )

    for call in calls:
        with pytest.raises(ServiceError, match="unsupported/retired_operation"):
            _run(call)

    assert connector.read_requests == []
    assert connector.pushes == []
    with sqlite_repositories.transaction() as tx:
        for table in ("external_collection_items", "sync_conflicts", "sync_operations"):
            assert tx.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_revoked_binding_stops_future_snapshot_reads(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    connector = FakeConnector(pages=[RemoteCollectionPage((entry("subject-1"),))])
    service, _ = setup_account_sync(sqlite_repositories, connector)
    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            credential="token",
            request_key="f2-test_account_connectors-108-register_binding",
        )
    )
    _run(
        service.revoke_binding(
            context, binding.binding_id, request_key="f2-test_account_connectors-109-revoke_binding"
        )
    )

    with pytest.raises(ServiceError, match="binding_not_active"):
        _run(
            service.create_remote_snapshot(
                context,
                binding_id=binding.binding_id,
                credential="token",
                request_key="snapshot-revoked",
            )
        )
    assert connector.read_requests == []


def test_binding_create_and_revoke_are_idempotent(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    connector = FakeConnector(external_account_id="remote-user")
    service, _ = setup_account_sync(sqlite_repositories, connector)

    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            credential="synthetic-secret-one",
            request_key="binding-create-replay",
        )
    )
    replay = _run(
        service.register_binding(
            context,
            provider="fake",
            credential="synthetic-secret-one",
            request_key="binding-create-replay",
        )
    )
    assert replay == binding
    assert len(_run(service.list_bindings(context))) == 1

    with sqlite_repositories.transaction() as tx:
        result = tx.execute(
            "SELECT result_json FROM idempotency_records "
            "WHERE action='account.binding.create' AND request_key=?",
            ("binding-create-replay",),
        ).fetchone()
    assert result is not None
    assert "synthetic-secret-one" not in str(result["result_json"])

    connector.external_account_id = "remote-user-two"
    with pytest.raises(ServiceError, match="request_key_reused"):
        _run(
            service.register_binding(
                context,
                provider="fake",
                credential="synthetic-secret-two",
                request_key="binding-create-replay",
            )
        )

    second_binding = _run(
        service.register_binding(
            context,
            provider="fake",
            credential="synthetic-secret-two",
            request_key="binding-create-second",
        )
    )
    revoked = _run(
        service.revoke_binding(
            context,
            binding.binding_id,
            request_key="binding-revoke-replay",
        )
    )
    with sqlite_repositories.transaction() as tx:
        after_first_revoke = tx.execute(
            "SELECT revision,updated_at FROM account_bindings WHERE binding_id=?",
            (binding.binding_id,),
        ).fetchone()
    replayed_revoke = _run(
        service.revoke_binding(
            context,
            binding.binding_id,
            request_key="binding-revoke-replay",
        )
    )
    with sqlite_repositories.transaction() as tx:
        after_replay = tx.execute(
            "SELECT revision,updated_at FROM account_bindings WHERE binding_id=?",
            (binding.binding_id,),
        ).fetchone()

    assert revoked == replayed_revoke
    assert after_first_revoke is not None
    assert after_replay is not None
    assert after_replay["revision"] == after_first_revoke["revision"]
    assert after_replay["updated_at"] == after_first_revoke["updated_at"]
    with pytest.raises(ServiceError, match="request_key_reused"):
        _run(
            service.revoke_binding(
                context,
                second_binding.binding_id,
                request_key="binding-revoke-replay",
            )
        )
