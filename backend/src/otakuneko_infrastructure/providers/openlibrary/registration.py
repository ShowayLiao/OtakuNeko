from __future__ import annotations

from typing import Any

from otakuneko_services.provider_contracts import (
    ProviderDescriptor,
    ProviderRegistration,
    StoragePolicy,
)

OPENLIBRARY_POLICY = StoragePolicy(
    policy_id="openlibrary-online-v1",
    persist_normalized_fields=False,
    allowed_field_names=frozenset(),
    persist_ratings=False,
    persist_images=False,
    cache_ttl_seconds=0,
    max_retention_days=0,
    attribution_text="Open Library",
    attribution_url="https://openlibrary.org/",
)

OPENLIBRARY_DESCRIPTOR = ProviderDescriptor(
    provider_id="openlibrary",
    provider_version="v1",
    media_types=frozenset({"book"}),
    entity_kinds=frozenset({"work", "edition"}),
    languages=frozenset(),
    capabilities=frozenset({"lookup_search", "lookup_detail"}),
    auth_kind="none",
    storage_policy=OPENLIBRARY_POLICY,
    default_timeout_ms=3000,
    max_results_per_page=20,
)


def register(config: Any, *, http_client: object | None = None) -> ProviderRegistration:
    from otakuneko_infrastructure.providers.openlibrary.lookup import OpenLibraryLookup

    return ProviderRegistration(
        OPENLIBRARY_DESCRIPTOR,
        lookup=OpenLibraryLookup(
            base_url=config.base_url or "https://openlibrary.org",
            user_agent=config.user_agent,
            http_client=http_client,
        ),
        importer=None,
    )
