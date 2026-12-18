from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from otakuneko_services.account_sync import AccountConnectorPort
from otakuneko_services.provider_contracts import (
    CatalogImport,
    CatalogLookup,
    ProviderDescriptor,
    ProviderRegistration,
    ProviderRegistryPort,
    SourceDescriptor,
    SourceRegistration,
)


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    provider_id: str
    enabled: bool = False
    base_url: str | None = None
    api_key: str | None = field(default=None, repr=False)
    access_token: str | None = field(default=None, repr=False)
    user_agent: str = "OtakuNeko/0.1 (+https://github.com/otakuneko)"
    language: str | None = None
    archive_paths: tuple[str, ...] = ()
    disabled_source_ids: tuple[str, ...] = ()
    # When set, this is the explicit enable fact for the provider's sources
    # (contract §4.4).  ``None`` keeps the legacy enabled-by-default behaviour.
    enabled_source_ids: tuple[str, ...] | None = None


class ProviderRegistry(ProviderRegistryPort):
    """Explicit static registry; no discovery, hot loading or implicit enabling."""

    def __init__(
        self,
        registrations: Sequence[ProviderRegistration],
        *,
        enabled_provider_ids: frozenset[str],
        disabled_source_ids: frozenset[str] = frozenset(),
        enabled_source_ids: frozenset[str] | None = None,
    ) -> None:
        by_id: dict[str, ProviderRegistration] = {}
        sources: dict[str, SourceRegistration] = {}
        for registration in registrations:
            provider_id = registration.descriptor.provider_id
            if not provider_id or len(provider_id) > 64:
                raise ValueError("provider_id must be 1-64 characters")
            if provider_id in by_id:
                raise ValueError(f"duplicate provider: {provider_id}")
            connector = registration.account_connector
            if connector is not None:
                if "account_connector" not in registration.descriptor.capabilities:
                    raise ValueError(f"provider {provider_id} has an undeclared account connector")
                if cast(AccountConnectorPort, connector).descriptor().provider != provider_id:
                    raise ValueError(f"provider {provider_id} has a mismatched account connector")
            for source_registration in registration.sources:
                source_id = source_registration.source.source_id
                if source_id in sources:
                    raise ValueError(f"duplicate source: {source_id}")
                sources[source_id] = source_registration
            by_id[provider_id] = registration
        unknown = enabled_provider_ids - set(by_id)
        if unknown:
            raise ValueError(f"enabled provider is not registered: {sorted(unknown)}")
        unknown_sources = disabled_source_ids - set(sources)
        if unknown_sources:
            raise ValueError(f"disabled source is not registered: {sorted(unknown_sources)}")
        self._registrations = by_id
        self._sources = sources
        self._disabled_sources = frozenset(disabled_source_ids)
        self._explicit_source_ids = (
            None if enabled_source_ids is None else frozenset(enabled_source_ids)
        )
        if self._explicit_source_ids is not None:
            unknown_explicit = self._explicit_source_ids - set(sources)
            if unknown_explicit:
                raise ValueError(f"enabled source is not registered: {sorted(unknown_explicit)}")
            self._enabled_sources = tuple(
                registration
                for source_id, registration in sources.items()
                if source_id in self._explicit_source_ids
            )
            self._enabled = frozenset(
                registration.source.provider_id for registration in self._enabled_sources
            )
        else:
            self._enabled = frozenset(enabled_provider_ids)
            self._enabled_sources = tuple(
                source
                for source_id, source in sources.items()
                if source.source.enabled_by_default
                and source_id not in self._disabled_sources
                and source.source.provider_id in self._enabled
            )
        self._enabled_source_id_set = frozenset(
            registration.source.source_id for registration in self._enabled_sources
        )

    def enabled_descriptors(self) -> tuple[ProviderDescriptor, ...]:
        return tuple(
            self._registrations[provider_id].descriptor for provider_id in sorted(self._enabled)
        )

    def select(
        self,
        *,
        media_types: frozenset[str] = frozenset(),
        entity_kinds: frozenset[str] = frozenset(),
        language: str | None = None,
        provider_ids: tuple[str, ...] | None = None,
    ) -> tuple[ProviderDescriptor, ...]:
        requested = (
            tuple(item for item in provider_ids if item in self._enabled)
            if provider_ids is not None
            else tuple(sorted(self._enabled))
        )
        selected = []
        for provider_id in requested:
            descriptor = self._registrations[provider_id].descriptor
            if media_types and not (descriptor.media_types & media_types):
                continue
            if entity_kinds and not (descriptor.entity_kinds & entity_kinds):
                continue
            if language and descriptor.languages and language not in descriptor.languages:
                continue
            selected.append(descriptor)
        return tuple(selected)

    def enabled_sources(
        self,
        *,
        media_types: frozenset[str] = frozenset(),
        entity_kinds: frozenset[str] = frozenset(),
        provider_ids: tuple[str, ...] | None = None,
        kinds: frozenset[str] = frozenset(),
        capability: str | None = None,
    ) -> tuple[SourceDescriptor, ...]:
        selected = []
        for registration in self._enabled_sources:
            source = registration.source
            if provider_ids is not None and source.provider_id not in provider_ids:
                continue
            if kinds and source.kind not in kinds:
                continue
            if capability is not None and not source.can(capability):
                continue
            if not source.supports(media_types, entity_kinds):
                continue
            selected.append(source)
        return tuple(sorted(selected, key=lambda item: (item.priority, item.source_id)))

    def sources(self) -> tuple[SourceDescriptor, ...]:
        """All registered sources, including disabled ones (management views need them)."""
        return tuple(
            sorted(
                (registration.source for registration in self._sources.values()),
                key=lambda item: (item.priority, item.source_id),
            )
        )

    def descriptors(self) -> tuple[ProviderDescriptor, ...]:
        """All registered provider descriptors, including disabled ones."""
        return tuple(
            self._registrations[provider_id].descriptor
            for provider_id in sorted(self._registrations)
        )

    @property
    def enabled_source_ids(self) -> frozenset[str]:
        return self._enabled_source_id_set

    def is_source_enabled(self, source_id: str) -> bool:
        return source_id in self._enabled_source_id_set

    def snapshot(self) -> ProviderRegistry:
        return self

    def descriptor(self, provider_id: str) -> ProviderDescriptor | None:
        registration = self._registrations.get(provider_id)
        return registration.descriptor if registration else None

    def is_enabled(self, provider_id: str) -> bool:
        if provider_id in self._enabled:
            return True
        if self._explicit_source_ids is None:
            return False
        # Account connectors are independent of public source enablement (contract §4.4):
        # a registered provider that declares the capability stays usable for account sync.
        registration = self._registrations.get(provider_id)
        return (
            registration is not None and "account_connector" in registration.descriptor.capabilities
        )

    def source(self, source_id: str) -> SourceDescriptor | None:
        registration = self._sources.get(source_id)
        if registration is None:
            return None
        if source_id not in self._enabled_source_id_set:
            return None
        return registration.source

    def lookup(self, provider_id: str) -> CatalogLookup | None:
        if self._explicit_source_ids is None:
            if provider_id not in self._enabled:
                return None
            registration = self._registrations.get(provider_id)
            return registration.lookup if registration else None
        registration = self._registrations.get(provider_id)
        if registration is None:
            return None
        for source_registration in sorted(
            registration.sources, key=lambda item: (item.source.priority, item.source.source_id)
        ):
            if (
                source_registration.source.source_id in self._enabled_source_id_set
                and source_registration.lookup is not None
            ):
                return source_registration.lookup
        return None

    def lookup_source(self, source_id: str) -> CatalogLookup | None:
        source = self.source(source_id)
        if source is None:
            return None
        registration = self._sources[source_id]
        return registration.lookup

    def importer(self, provider_id: str) -> CatalogImport | None:
        if self._explicit_source_ids is None:
            if provider_id not in self._enabled:
                return None
            registration = self._registrations.get(provider_id)
            return registration.importer if registration else None
        registration = self._registrations.get(provider_id)
        if registration is None:
            return None
        for source_registration in sorted(
            registration.sources, key=lambda item: (item.source.priority, item.source.source_id)
        ):
            if (
                source_registration.source.source_id in self._enabled_source_id_set
                and source_registration.importer is not None
            ):
                return source_registration.importer
        return None

    def account_connector(self, provider_id: str) -> AccountConnectorPort | None:
        # Registration + declared capability only: public source enablement must not
        # disable account binding/synchronization.
        registration = self._registrations.get(provider_id)
        if registration is None or "account_connector" not in registration.descriptor.capabilities:
            return None
        return cast(AccountConnectorPort | None, registration.account_connector)


class ProviderRegistryHolder(ProviderRegistryPort):
    """Atomically swappable registry snapshot used by long-lived services."""

    def __init__(self, registry: ProviderRegistry) -> None:
        if not isinstance(registry, ProviderRegistry):
            raise TypeError("registry must be a ProviderRegistry")
        self._lock = threading.Lock()
        self._registry = registry

    def snapshot(self) -> ProviderRegistry:
        with self._lock:
            return self._registry

    def publish(self, registry: ProviderRegistry) -> None:
        if not isinstance(registry, ProviderRegistry):
            raise TypeError("registry must be a ProviderRegistry")
        with self._lock:
            self._registry = registry

    # ProviderRegistryPort delegation: one call always observes one snapshot.
    def enabled_descriptors(self) -> tuple[ProviderDescriptor, ...]:
        return self.snapshot().enabled_descriptors()

    def select(
        self,
        *,
        media_types: frozenset[str] = frozenset(),
        entity_kinds: frozenset[str] = frozenset(),
        language: str | None = None,
        provider_ids: tuple[str, ...] | None = None,
    ) -> tuple[ProviderDescriptor, ...]:
        return self.snapshot().select(
            media_types=media_types,
            entity_kinds=entity_kinds,
            language=language,
            provider_ids=provider_ids,
        )

    def enabled_sources(
        self,
        *,
        media_types: frozenset[str] = frozenset(),
        entity_kinds: frozenset[str] = frozenset(),
        provider_ids: tuple[str, ...] | None = None,
        kinds: frozenset[str] = frozenset(),
        capability: str | None = None,
    ) -> tuple[SourceDescriptor, ...]:
        return self.snapshot().enabled_sources(
            media_types=media_types,
            entity_kinds=entity_kinds,
            provider_ids=provider_ids,
            kinds=kinds,
            capability=capability,
        )

    def descriptors(self) -> tuple[ProviderDescriptor, ...]:
        return self.snapshot().descriptors()

    @property
    def enabled_source_ids(self) -> frozenset[str]:
        return self.snapshot().enabled_source_ids

    def is_source_enabled(self, source_id: str) -> bool:
        return self.snapshot().is_source_enabled(source_id)

    def sources(self) -> tuple[SourceDescriptor, ...]:
        return self.snapshot().sources()

    def descriptor(self, provider_id: str) -> ProviderDescriptor | None:
        return self.snapshot().descriptor(provider_id)

    def is_enabled(self, provider_id: str) -> bool:
        return self.snapshot().is_enabled(provider_id)

    def source(self, source_id: str) -> SourceDescriptor | None:
        return self.snapshot().source(source_id)

    def lookup(self, provider_id: str) -> CatalogLookup | None:
        return self.snapshot().lookup(provider_id)

    def lookup_source(self, source_id: str) -> CatalogLookup | None:
        return self.snapshot().lookup_source(source_id)

    def importer(self, provider_id: str) -> CatalogImport | None:
        return self.snapshot().importer(provider_id)

    def account_connector(self, provider_id: str) -> AccountConnectorPort | None:
        return self.snapshot().account_connector(provider_id)


def build_registry(
    configs: Sequence[ProviderConfig],
    *,
    http_client: object | None = None,
    additional_sources: Sequence[SourceRegistration] = (),
    enabled_source_ids: frozenset[str] | None = None,
    source_configurations: Mapping[str, Mapping[str, Any]] | None = None,
    source_enabled: Callable[[str], bool] | None = None,
    tmdb_token_provider: Callable[[], str | None] | None = None,
    tmdb_language: str | None = None,
) -> ProviderRegistry:
    """Build the default provider set. Providers are inert unless explicitly enabled."""
    from otakuneko_infrastructure.providers.bangumi.registration import (
        register as register_bangumi,
    )
    from otakuneko_infrastructure.providers.openlibrary.registration import (
        register as register_openlibrary,
    )
    from otakuneko_infrastructure.providers.tmdb.registration import register as register_tmdb

    by_id = {config.provider_id: config for config in configs}
    registrations = []
    provider_ids = ("bangumi", "tmdb", "openlibrary")
    source_configurations = source_configurations or {}
    for provider_id in provider_ids:
        config = by_id.get(provider_id, ProviderConfig(provider_id=provider_id))
        if provider_id == "bangumi":
            registrations.append(
                register_bangumi(
                    config,
                    http_client=http_client,
                    public_source_config=source_configurations.get("bangumi.public", {}),
                    public_source_gate=(
                        None if source_enabled is None else lambda: source_enabled("bangumi.public")
                    ),
                    account_source_gate=(
                        None
                        if source_enabled is None
                        else lambda: source_enabled("bangumi.account")
                    ),
                )
            )
        elif provider_id == "tmdb":
            registrations.append(
                register_tmdb(
                    config,
                    http_client=http_client,
                    token_provider=tmdb_token_provider,
                    source_gate=(
                        None if source_enabled is None else lambda: source_enabled("tmdb.api")
                    ),
                    language=tmdb_language,
                )
            )
        else:
            registrations.append(register_openlibrary(config, http_client=http_client))
    unknown = set(by_id) - set(provider_ids)
    if unknown:
        raise ValueError(f"unknown provider config: {sorted(unknown)}")
    if additional_sources:
        extras: dict[str, list[SourceRegistration]] = {}
        for source_registration in additional_sources:
            provider_id = source_registration.source.provider_id
            extras.setdefault(provider_id, []).append(source_registration)
        known_providers = {item.descriptor.provider_id for item in registrations}
        unknown_providers = set(extras) - known_providers
        if unknown_providers:
            raise ValueError(
                f"additional source targets an unknown provider: {sorted(unknown_providers)}"
            )
        registrations = [
            registration.with_sources(tuple(extras.get(registration.descriptor.provider_id, ())))
            for registration in registrations
        ]
    enabled = frozenset(config.provider_id for config in configs if config.enabled)
    disabled_sources = frozenset(
        source_id for config in configs for source_id in config.disabled_source_ids
    )
    if enabled_source_ids is None:
        explicit_sets = [
            config.enabled_source_ids for config in configs if config.enabled_source_ids is not None
        ]
        if explicit_sets:
            enabled_source_ids = frozenset(
                source_id for source_ids in explicit_sets for source_id in source_ids
            )
    return ProviderRegistry(
        registrations,
        enabled_provider_ids=enabled,
        disabled_source_ids=disabled_sources,
        enabled_source_ids=enabled_source_ids,
    )
