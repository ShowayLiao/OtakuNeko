from __future__ import annotations

import asyncio
import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from tests.backend.support.fake_account_sync import (
    FakeConnector,
    RemoteCollectionPage,
    entry,
    setup_account_sync,
)

from otakuneko_services.contracts import ServiceError, ServiceRequestContext

SECRET = "oauth-canary-user-secret-82c1"


def _run(awaitable):
    return asyncio.run(awaitable)


def _other_user_context(sqlite_repositories, tenant_id: str) -> ServiceRequestContext:
    owner_id = str(uuid4())
    session_id = str(uuid4())
    now = datetime.now(UTC)
    with sqlite_repositories.transaction() as tx:
        tx.create_user(owner_id, tenant_id, "Other", now.isoformat())
        tx.create_auth_session(
            session_id,
            owner_id,
            hashlib.sha256(session_id.encode()).hexdigest(),
            "test",
            now.isoformat(),
            (now + timedelta(hours=1)).isoformat(),
        )
    return ServiceRequestContext(
        principal_id=owner_id,
        principal_kind="user",
        tenant_id=tenant_id,
        scopes=frozenset({"sync.read", "sync.write", "sync.authorize"}),
        auth_method="test",
        session_ref=session_id,
        authorization_subject_ref=owner_id,
        request_id="other-sync-request",
    )


def test_snapshot_is_owner_scoped_and_requires_read_scope(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    connector = FakeConnector(pages=[RemoteCollectionPage((entry("subject-1"),))])
    service, _ = setup_account_sync(sqlite_repositories, connector)
    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            credential=SECRET,
            request_key="f2-test_account_scope-56-register_binding",
        )
    )
    other = _other_user_context(sqlite_repositories, context.tenant_id)

    assert _run(service.list_bindings(other)) == ()
    with pytest.raises(ServiceError, match="not_found"):
        _run(
            service.create_remote_snapshot(
                other,
                binding_id=binding.binding_id,
                credential="other-token",
                request_key="other-snapshot",
            )
        )
    without_read = replace(context, scopes=context.scopes - {"sync.read"})
    with pytest.raises(ServiceError, match="permission_denied"):
        _run(
            service.create_remote_snapshot(
                without_read,
                binding_id=binding.binding_id,
                credential=SECRET,
                request_key="missing-scope",
            )
        )
    with pytest.raises(ServiceError, match="invalid_credential"):
        _run(
            service.create_remote_snapshot(
                context,
                binding_id=binding.binding_id,
                credential="",
                request_key="missing-credential",
            )
        )
    snapshot = _run(
        service.create_remote_snapshot(
            context,
            binding_id=binding.binding_id,
            credential=SECRET,
            request_key="authorized-snapshot",
        )
    )
    assert snapshot.external_account_id == "remote-user"
    assert len(connector.read_requests) == 1
    assert SECRET not in repr(connector.read_requests[0])

    with pytest.raises(ServiceError, match="unsupported/retired_operation"):
        _run(service.import_collection(context, binding_id=binding.binding_id))
    with pytest.raises(ServiceError, match="unsupported/retired_operation"):
        _run(service.push_fields(context, binding_id=binding.binding_id))
    with pytest.raises(ServiceError, match="unsupported/retired_operation"):
        _run(service.query_operation(context, "old-operation"))
    without_authorize = replace(context, scopes=context.scopes - {"sync.authorize"})
    with pytest.raises(ServiceError, match="permission_denied"):
        _run(
            service.revoke_binding(
                without_authorize,
                binding.binding_id,
                request_key="f2-test_account_scope-108-revoke_binding",
            )
        )

    assert connector.pushes == []
    with sqlite_repositories.transaction() as tx:
        rows = tx.execute(
            "SELECT credential_ref FROM account_bindings WHERE binding_id=?",
            (binding.binding_id,),
        ).fetchall()
    assert rows and all(row["credential_ref"] is None for row in rows)
    assert all(SECRET not in repr(dict(row)) for row in rows)
