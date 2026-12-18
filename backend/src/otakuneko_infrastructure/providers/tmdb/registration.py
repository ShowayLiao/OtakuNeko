from __future__ import annotations

from collections.abc import Callable
from typing import Any

from otakuneko_services.provider_contracts import (
    ProviderDescriptor,
    ProviderRegistration,
    StoragePolicy,
)

TMDB_POLICY = StoragePolicy(
    policy_id="tmdb-online-v1",
    persist_normalized_fields=True,
    allowed_field_names=frozenset(
        {"summary", "release_date", "runtime", "first_air_date", "last_air_date"}
    ),
    catalog_persistence_allowed=False,
    explicit_import_allowed=True,
    persist_ratings=True,
    persist_images=True,
    cache_ttl_seconds=2_592_000,
    max_retention_days=180,
    attribution_text="This product uses the TMDB API but is not endorsed or certified by TMDB.",
    attribution_url="https://www.themoviedb.org/",
)

TMDB_DESCRIPTOR = ProviderDescriptor(
    provider_id="tmdb",
    provider_version="v3",
    media_types=frozenset({"movie", "tv"}),
    entity_kinds=frozenset({"work", "series"}),
    languages=frozenset({"en", "zh", "ja"}),
    capabilities=frozenset({"lookup_search", "lookup_detail"}),
    auth_kind="api_key",
    storage_policy=TMDB_POLICY,
    default_timeout_ms=2000,
    max_results_per_page=20,
)


def register(
    config: Any,
    *,
    http_client: object | None = None,
    token_provider: Callable[[], str | None] | None = None,
    source_gate: Callable[[], bool] | None = None,
    language: str | None = None,
) -> ProviderRegistration:
    from otakuneko_infrastructure.providers.tmdb.lookup import TmdbLookup

    return ProviderRegistration(
        TMDB_DESCRIPTOR,
        lookup=TmdbLookup(
            base_url=config.base_url or "https://api.themoviedb.org/3",
            api_key=config.api_key,
            access_token=config.access_token,
            language=language or config.language or "en-US",
            http_client=http_client,
            token_provider=token_provider,
            source_gate=source_gate,
        ),
        importer=None,
    )
