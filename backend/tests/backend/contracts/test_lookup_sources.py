from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.backend.support.fake_provider import (
    FakeLookup,
    fake_registration,
    search_item,
)

from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.catalog import CatalogService
from otakuneko_services.contracts import ServiceError
from otakuneko_services.provider_contracts import ProviderError


def _run(awaitable):
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def _service(sqlite_repositories, registrations, *, enabled=("fake",)):
    registry = ProviderRegistry(list(registrations), enabled_provider_ids=frozenset(enabled))
    return CatalogService(sqlite_repositories, registry), registry


def test_lookup_sources_lists_only_enabled_online_search_sources(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    service, _ = _service(
        sqlite_repositories,
        [
            fake_registration("fake", lookup=FakeLookup()),
            fake_registration(
                "detail-only",
                capabilities=frozenset({"lookup_search"}),
                lookup=FakeLookup(),
            ),
            fake_registration(
                "archive-only",
                capabilities=frozenset({"lookup_search"}),
                lookup=FakeLookup(),
            ),
        ],
    )

    directory = _run(service.lookup_sources(context))

    assert [item.source_id for item in directory.items] == ["fake.api"]
    source = directory.items[0]
    assert source.provider_id == "fake"
    assert source.label == "online api"
    assert source.priority == 100
    assert source.media_types
    assert source.catalog_persistence_allowed is True
    assert source.attribution_text == "Fake"
    assert directory.fetched_at


def test_lookup_sources_skips_a_disabled_provider(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    service, _ = _service(
        sqlite_repositories,
        [fake_registration("fake", lookup=FakeLookup())],
        enabled=(),
    )

    directory = _run(service.lookup_sources(context))

    assert directory.items == ()


def test_search_source_queries_the_provider_port_and_maps_candidates(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    lookup = FakeLookup(
        search_items=(
            search_item(
                "42",
                provider="fake",
                title="化物语",
                cover_url="https://example.test/cover.jpg",
                media_type="anime",
            ),
        )
    )
    service, _ = _service(sqlite_repositories, [fake_registration("fake", lookup=lookup)])

    result = _run(service.search_source(context, source_id="fake.api", query=" 化物语 ", limit=10))

    request = lookup.calls[0]
    assert request.query == "化物语"
    assert request.limit == 10
    assert request.deadline_ms == 50
    assert result.source_id == "fake.api"
    assert result.query == "化物语"
    assert result.catalog_persistence_allowed is True
    assert result.attribution_text == "Fake"
    item = result.items[0]
    assert item.title == "化物语"
    assert item.external_id == "42"
    assert item.entity_type == "subject"
    assert item.media_type == "anime"
    assert item.cover_url == "https://example.test/cover.jpg"
    assert result.fetched_at


def test_search_source_rejects_invalid_input(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    service, _ = _service(sqlite_repositories, [fake_registration("fake", lookup=FakeLookup())])

    with pytest.raises(ServiceError, match="invalid_query"):
        _run(service.search_source(context, source_id="fake.api", query="   "))
    with pytest.raises(ServiceError, match="invalid_limit"):
        _run(service.search_source(context, source_id="fake.api", query="化物语", limit=999))


def test_search_source_reports_unknown_and_disabled_sources(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    service, _ = _service(sqlite_repositories, [fake_registration("fake", lookup=FakeLookup())])
    with pytest.raises(ServiceError, match="unknown_source"):
        _run(service.search_source(context, source_id="nope.api", query="化物语"))

    disabled_service, _ = _service(
        sqlite_repositories,
        [fake_registration("fake", lookup=FakeLookup())],
        enabled=(),
    )
    with pytest.raises(ServiceError, match="provider_disabled"):
        _run(disabled_service.search_source(context, source_id="fake.api", query="化物语"))


def test_search_source_surfaces_provider_errors(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    service, _ = _service(
        sqlite_repositories,
        [fake_registration("fake", lookup=FakeLookup(error=ProviderError("timeout")))],
    )

    with pytest.raises(ServiceError, match="timeout"):
        _run(service.search_source(context, source_id="fake.api", query="化物语"))
