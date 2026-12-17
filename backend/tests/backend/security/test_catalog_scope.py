from __future__ import annotations

import asyncio
import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from tests.backend.support.fake_provider import FakeImporter, entity, fake_registration

from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.catalog import CatalogSearchRequest, CatalogService
from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.library import LibraryService
from otakuneko_services.provider_contracts import ProviderEntityRef


def _run(awaitable):
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def _service(sqlite_repositories):
    registry = ProviderRegistry(
        [fake_registration("fake", importer=FakeImporter([]))],
        enabled_provider_ids=frozenset({"fake"}),
    )
    return CatalogService(sqlite_repositories, registry)


def _other_user_context(sqlite_repositories, tenant_id: str, owner_id: str):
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
        scopes=frozenset({"catalog.read"}),
        auth_method="test",
        session_ref=session_id,
        authorization_subject_ref=owner_id,
        request_id="other-request",
    )


def test_private_media_is_not_visible_to_another_owner(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Private Work",
            media_type="book",
            entity_kind="work",
            request_key="private-1",
        )
    )
    other = _other_user_context(sqlite_repositories, context.tenant_id, str(uuid4()))
    service = _service(sqlite_repositories)
    with pytest.raises(ServiceError, match="not_found"):
        _run(service.get_media(other, media.media_id))
    result = _run(
        service.search_local(
            other,
            CatalogSearchRequest(query="Private Work", include_private=True, limit=10),
        )
    )
    assert result.items == ()


def test_catalog_read_scope_is_required(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    without_read = replace(context, scopes=context.scopes - {"catalog.read"})
    with pytest.raises(ServiceError, match="permission_denied"):
        _run(
            _service(sqlite_repositories).search_local(
                without_read, CatalogSearchRequest(query="anything")
            )
        )


def test_maintenance_scope_is_required_for_import_and_link(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    service = _service(sqlite_repositories)
    with pytest.raises(ServiceError, match="permission_denied"):
        _run(
            service.import_entities(
                context,
                provider_id="fake",
                snapshot_version="v1",
                entities=[entity("1")],
            )
        )
    with pytest.raises(ServiceError, match="permission_denied"):
        _run(
            service.link_external_ref(
                context,
                str(uuid4()),
                ProviderEntityRef("fake", "subject", "1"),
            )
        )
