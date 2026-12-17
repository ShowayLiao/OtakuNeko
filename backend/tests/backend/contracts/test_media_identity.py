from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.backend.support.fake_provider import (
    FakeImporter,
    FakeLookup,
    entity,
    fake_registration,
)

from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.catalog import CatalogSearchRequest, CatalogService
from otakuneko_services.contracts import ServiceError
from otakuneko_services.library import LibraryService
from otakuneko_services.provider_contracts import (
    ProviderEntityRef,
    ProviderField,
    ProviderRelation,
    ProviderTitle,
)


def _run(awaitable):
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def _service(sqlite_repositories, registrations):
    registry = ProviderRegistry(
        registrations,
        enabled_provider_ids=frozenset(item.descriptor.provider_id for item in registrations),
    )
    return CatalogService(sqlite_repositories, registry)


def test_repeated_import_reuses_external_identity(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    service = _service(
        sqlite_repositories,
        [fake_registration("fake", importer=FakeImporter([]))],
    )
    first = entity("subject-1", title="Original Title")
    _run(
        service.import_entities(
            _maintain(context), provider_id="fake", snapshot_version="v1", entities=[first]
        )
    )
    updated = entity("subject-1", title="Updated Title")
    _run(
        service.import_entities(
            _maintain(context), provider_id="fake", snapshot_version="v2", entities=[updated]
        )
    )
    with sqlite_repositories.transaction() as tx:
        rows = tx.execute(
            "SELECT media_id FROM media_items WHERE visibility='public' AND canonical_title=?",
            ("Updated Title",),
        ).fetchall()
    assert len(rows) == 1
    details = _run(service.get_media(context, str(rows[0]["media_id"])))
    assert details.media.title == "Updated Title"
    assert len(details.external_refs) == 1
    assert details.external_refs[0].external_id == "subject-1"


def test_same_confirmed_entity_can_have_multiple_external_refs(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    service = _service(
        sqlite_repositories,
        [
            fake_registration("provider-a", importer=FakeImporter([])),
            fake_registration("provider-b", importer=FakeImporter([])),
        ],
    )
    _run(
        service.import_entities(
            _maintain(context),
            provider_id="provider-a",
            snapshot_version="v1",
            entities=[
                entity(
                    "a-1",
                    provider="provider-a",
                    titles=(ProviderTitle("Shared Work", None, "primary", True),),
                )
            ],
        )
    )
    with sqlite_repositories.transaction() as tx:
        media_id = str(
            tx.execute(
                "SELECT media_id FROM media_external_refs WHERE provider='provider-a'"
            ).fetchone()["media_id"]
        )
    _run(
        service.link_external_ref(
            _maintain(context),
            media_id,
            ProviderEntityRef("provider-b", "subject", "b-1"),
        )
    )
    details = _run(service.get_media(context, media_id))
    assert {ref.provider for ref in details.external_refs} == {"provider-a", "provider-b"}
    library = LibraryService(sqlite_repositories)
    item = _run(library.add(context, media_id, expected_revision=0, request_key="library-1"))
    assert item.media_id == media_id


def test_same_title_from_different_providers_is_not_auto_merged(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    service = _service(
        sqlite_repositories,
        [
            fake_registration("provider-a", importer=FakeImporter([])),
            fake_registration("provider-b", importer=FakeImporter([])),
        ],
    )
    for provider, external_id in (("provider-a", "1"), ("provider-b", "1")):
        _run(
            service.import_entities(
                _maintain(context),
                provider_id=provider,
                snapshot_version="v1",
                entities=[
                    entity(
                        external_id,
                        provider=provider,
                        titles=(ProviderTitle("Same Title", None, "primary", True),),
                    )
                ],
            )
        )
    with sqlite_repositories.transaction() as tx:
        rows = tx.execute(
            "SELECT media_id FROM media_items WHERE canonical_title='Same Title'"
        ).fetchall()
    assert len(rows) == 2
    library = LibraryService(sqlite_repositories)
    for row in rows:
        _run(
            library.add(
                context,
                str(row["media_id"]),
                expected_revision=0,
                request_key=f"library-{row['media_id']}",
            )
        )
    with sqlite_repositories.transaction() as tx:
        count = tx.execute("SELECT count(*) AS n FROM library_items").fetchone()["n"]
    assert count == 2


def test_import_persists_allowed_fields_and_filters_forbidden_fields(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    registration = fake_registration("fake", importer=FakeImporter([]))
    service = _service(sqlite_repositories, [registration])
    from otakuneko_services.provider_contracts import ProviderRating

    _run(
        service.import_entities(
            _maintain(context),
            provider_id="fake",
            snapshot_version="v1",
            entities=[
                entity(
                    "1",
                    fields={
                        "summary": ProviderField("a summary", "string"),
                        "forbidden": ProviderField("secret", "string"),
                    },
                    ratings=(ProviderRating(7.5, 0, 10, 3),),
                )
            ],
        )
    )
    with sqlite_repositories.transaction() as tx:
        media_id = str(
            tx.execute("SELECT media_id FROM media_items LIMIT 1").fetchone()["media_id"]
        )
    details = _run(service.get_media(context, media_id))
    assert [value.field for value in details.source_values] == ["summary"]
    assert details.ratings[0].score == 7.5


def test_import_creates_relations_only_between_existing_entities(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    service = _service(sqlite_repositories, [fake_registration("fake", importer=FakeImporter([]))])
    work = entity("work-1", entity_kind="work", title="Work")
    edition = entity(
        "edition-1",
        entity_kind="edition",
        title="Edition",
        relations=(ProviderRelation("edition_of", ProviderEntityRef("fake", "subject", "work-1")),),
    )
    _run(
        service.import_entities(
            _maintain(context),
            provider_id="fake",
            snapshot_version="v1",
            entities=[work, edition],
        )
    )
    with sqlite_repositories.transaction() as tx:
        relations = tx.execute("SELECT * FROM media_relations").fetchall()
    assert len(relations) == 1
    assert relations[0]["relation_type"] == "edition_of"


def test_import_is_rejected_without_maintenance_scope(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    service = _service(sqlite_repositories, [fake_registration("fake", importer=FakeImporter([]))])
    with pytest.raises(ServiceError, match="permission_denied"):
        _run(
            service.import_entities(
                context,
                provider_id="fake",
                snapshot_version="v1",
                entities=[entity("1")],
            )
        )


def test_unbound_private_media_cannot_receive_external_ref(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Private",
            media_type="book",
            entity_kind="work",
            request_key="local-1",
        )
    )
    service = _service(sqlite_repositories, [fake_registration("fake", importer=FakeImporter([]))])
    with pytest.raises(ServiceError, match="private_media_cannot_hold_external_ref"):
        _run(
            service.link_external_ref(
                _maintain(context),
                media.media_id,
                ProviderEntityRef("fake", "subject", "1"),
            )
        )


def test_catalog_search_does_not_leak_private_results_to_public_scope(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Secret Local",
            media_type="book",
            entity_kind="work",
            request_key="local-1",
        )
    )
    service = _service(sqlite_repositories, [fake_registration("fake", lookup=FakeLookup())])
    public = _run(
        service.search_local(context, CatalogSearchRequest(query="Secret Local", limit=10))
    )
    private = _run(
        service.search_local(
            context,
            CatalogSearchRequest(query="Secret Local", include_private=True, limit=10),
        )
    )
    assert not any(getattr(item, "media_id", None) == media.media_id for item in public.items)
    assert any(getattr(item, "media_id", None) == media.media_id for item in private.items)
