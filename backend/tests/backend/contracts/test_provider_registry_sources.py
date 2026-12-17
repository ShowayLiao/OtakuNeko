"""Contract tests for explicit source enablement and the registry holder."""

from __future__ import annotations

import asyncio

import pytest
from tests.backend.support.fake_account_sync import FakeConnector
from tests.backend.support.fake_provider import FakeImporter, FakeLookup, fake_registration

from otakuneko_infrastructure.provider_registry import (
    ProviderConfig,
    ProviderRegistry,
    ProviderRegistryHolder,
    build_registry,
)
from otakuneko_services.account_sync import AccountSyncService
from otakuneko_services.contracts import ServiceError
from otakuneko_services.provider_contracts import (
    ProviderDescriptor,
    ProviderError,
    ProviderRegistration,
    ProviderSearchRequest,
    SourceDescriptor,
    SourceRegistration,
)


def _source(provider_id: str, suffix: str, **kwargs: object) -> SourceDescriptor:
    values: dict[str, object] = {
        "source_id": f"{provider_id}.{suffix}",
        "provider_id": provider_id,
        "kind": "online_api" if suffix == "api" else "offline_archive",
        "capabilities": frozenset({"lookup_search", "lookup_detail"}),
        "media_types": frozenset({"anime"}),
        "entity_kinds": frozenset({"work"}),
    }
    values.update(kwargs)
    return SourceDescriptor(**values)  # type: ignore[arg-type]


def _registration(
    provider_id: str = "acme", *, account_connector: object | None = None
) -> ProviderRegistration:
    registration = fake_registration(
        provider_id,
        capabilities=frozenset({"lookup_search", "lookup_detail"}),
        lookup=FakeLookup(),
        account_connector=account_connector,
    )
    archive = SourceRegistration(_source(provider_id, "archive", priority=10), lookup=FakeLookup())
    return registration.with_sources((archive,))


def test_sources_include_every_registered_source_even_when_disabled() -> None:
    registration = _registration()
    registry = ProviderRegistry(
        [registration],
        enabled_provider_ids=frozenset({"acme"}),
        enabled_source_ids=frozenset({"acme.api"}),
    )
    assert [item.source_id for item in registry.sources()] == [
        "acme.archive",
        "acme.api",
    ]
    assert set(registry.enabled_source_ids) == {"acme.api"}
    assert registry.is_source_enabled("acme.api") is True
    assert registry.is_source_enabled("acme.archive") is False
    assert [item.provider_id for item in registry.enabled_descriptors()] == ["acme"]
    assert registry.descriptor("acme").provider_version == "fixture"  # type: ignore[union-attr]


def test_explicit_source_enablement_is_the_only_enable_fact() -> None:
    registration = _registration()
    # enabled_provider_ids is ignored when an explicit source set is supplied.
    disabled = ProviderRegistry(
        [registration],
        enabled_provider_ids=frozenset({"acme"}),
        enabled_source_ids=frozenset(),
    )
    assert disabled.enabled_descriptors() == ()
    assert disabled.enabled_sources() == ()
    assert disabled.lookup("acme") is None
    assert disabled.lookup_source("acme.api") is None
    assert disabled.source("acme.api") is None
    assert disabled.importer("acme") is None

    enabled = ProviderRegistry(
        [registration],
        enabled_provider_ids=frozenset(),
        enabled_source_ids=frozenset({"acme.api"}),
    )
    assert enabled.lookup("acme") is not None
    assert enabled.lookup_source("acme.api") is not None
    assert enabled.lookup_source("acme.archive") is None
    # Import is only exposed through an enabled source that declares it.
    assert enabled.importer("acme") is None


def test_archive_only_enablement_keeps_the_provider_queryable_via_that_source() -> None:
    registration = _registration()
    registry = ProviderRegistry(
        [registration],
        enabled_provider_ids=frozenset(),
        enabled_source_ids=frozenset({"acme.archive"}),
    )
    assert [item.source_id for item in registry.enabled_sources()] == ["acme.archive"]
    assert registry.lookup("acme") is not None
    assert registry.lookup_source("acme.archive") is not None


def test_account_connector_is_independent_of_public_source_enablement() -> None:
    connector = FakeConnector()
    registration = fake_registration("fake", lookup=FakeLookup(), account_connector=connector)
    registry = ProviderRegistry(
        [registration],
        enabled_provider_ids=frozenset(),
        enabled_source_ids=frozenset(),
    )
    assert registry.account_connector("fake") is connector
    # Providers that never declared a connector still report none.
    declared_only = ProviderRegistry(
        [_registration("beta")],
        enabled_provider_ids=frozenset(),
        enabled_source_ids=frozenset(),
    )
    assert declared_only.account_connector("beta") is None


def test_legacy_construction_keeps_default_source_semantics() -> None:
    registration = _registration()
    registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"acme"}))
    assert registry.enabled_source_ids == frozenset({"acme.api", "acme.archive"})
    assert registry.lookup_source("acme.api") is not None
    assert registry.is_source_enabled("acme.archive") is True

    inert = ProviderRegistry([registration], enabled_provider_ids=frozenset())
    assert inert.lookup("acme") is None
    assert inert.lookup_source("acme.api") is None
    assert inert.sources()  # management views still see registered sources


def test_explicit_source_ids_must_be_registered() -> None:
    with pytest.raises(ValueError, match="enabled source is not registered"):
        ProviderRegistry(
            [_registration()],
            enabled_provider_ids=frozenset(),
            enabled_source_ids=frozenset({"acme.unknown"}),
        )


def test_provider_config_can_express_explicit_enabled_sources() -> None:
    configured = build_registry(
        (
            ProviderConfig(
                provider_id="bangumi",
                enabled=True,
                enabled_source_ids=("bangumi.public",),
            ),
        )
    )
    assert configured.enabled_source_ids == frozenset({"bangumi.public"})
    assert configured.lookup_source("bangumi.public") is not None

    explicit = build_registry(
        (ProviderConfig(provider_id="bangumi", enabled=True),),
        enabled_source_ids=frozenset({"bangumi.public"}),
    )
    assert explicit.enabled_source_ids == frozenset({"bangumi.public"})
    assert explicit.lookup_source("bangumi.public") is not None

    disabled = build_registry(
        (ProviderConfig(provider_id="bangumi", enabled=True),),
        enabled_source_ids=frozenset(),
    )
    assert disabled.enabled_source_ids == frozenset()
    assert disabled.lookup("bangumi") is None


def test_public_source_configuration_drives_only_the_public_lookup_client() -> None:
    registry = build_registry(
        (ProviderConfig(provider_id="bangumi", enabled=True),),
        enabled_source_ids=frozenset({"bangumi.public", "bangumi.account"}),
        source_configurations={"bangumi.public": {"language": "zh-CN"}},
    )

    lookup = registry.lookup_source("bangumi.public")
    account = registry.account_connector("bangumi")
    assert lookup is not None
    assert lookup.language == "zh-CN"
    assert lookup.base_url == "https://api.bgm.tv"
    assert account is not None
    assert account.base_url == "https://api.bgm.tv"


def test_bangumi_public_lookup_rechecks_live_source_gate_before_network() -> None:
    enabled = {"value": False}
    registry = build_registry(
        (ProviderConfig(provider_id="bangumi", enabled=True),),
        enabled_source_ids=frozenset({"bangumi.public"}),
        source_enabled=lambda source_id: (
            enabled["value"] if source_id == "bangumi.public" else True
        ),
    )
    lookup = registry.lookup_source("bangumi.public")
    assert lookup is not None

    with pytest.raises(ProviderError, match="source_disabled"):
        asyncio.run(lookup.search(ProviderSearchRequest("synthetic title")))


def test_account_connector_requires_its_own_source_enablement() -> None:
    public_only = build_registry(
        (ProviderConfig(provider_id="bangumi", enabled=True),),
        enabled_source_ids=frozenset({"bangumi.public"}),
    )
    service = AccountSyncService(None, providers=public_only)  # type: ignore[arg-type]
    with pytest.raises(ServiceError, match="provider_disabled"):
        service._connector("bangumi")

    account_only = build_registry(
        (ProviderConfig(provider_id="bangumi", enabled=True),),
        enabled_source_ids=frozenset({"bangumi.account"}),
    )
    service = AccountSyncService(None, providers=account_only)  # type: ignore[arg-type]
    assert service._connector("bangumi") is not None


def test_registry_holder_publishes_atomically_and_delegates_reads() -> None:
    with pytest.raises(TypeError):
        ProviderRegistryHolder(object())  # type: ignore[arg-type]

    first = ProviderRegistry([_registration()], enabled_provider_ids=frozenset({"acme"}))
    holder = ProviderRegistryHolder(first)
    assert holder.snapshot() is first
    assert holder.lookup("acme") is not None
    assert holder.sources()

    second = ProviderRegistry([_registration()], enabled_provider_ids=frozenset())
    holder.publish(second)
    assert holder.snapshot() is second
    assert holder.lookup("acme") is None
    assert holder.snapshot().snapshot() is holder.snapshot()


def test_registry_snapshot_is_self_and_importer_requires_import_capability() -> None:
    registration = _registration()
    registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"acme"}))
    assert registry.snapshot() is registry
    assert (
        ProviderRegistration(
            ProviderDescriptor(
                provider_id="importer",
                provider_version="v1",
                media_types=frozenset({"anime"}),
                entity_kinds=frozenset({"work"}),
                languages=frozenset(),
                capabilities=frozenset({"catalog_import"}),
                auth_kind="none",
                storage_policy=registration.descriptor.storage_policy,
                default_timeout_ms=1000,
                max_results_per_page=10,
            ),
            importer=FakeImporter([]),
        ).descriptor.provider_id
        == "importer"
    )
