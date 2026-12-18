from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from otakuneko_services.provider_contracts import (
    AccountSourceCapability,
    ProviderDescriptor,
    ProviderRegistration,
    SourceDescriptor,
    SourceRegistration,
    StoragePolicy,
)

PUBLIC_SOURCE_ID = "bangumi.public"
ACCOUNT_SOURCE_ID = "bangumi.account"

_ACCOUNT_CAPABILITIES: tuple[AccountSourceCapability, ...] = (
    "account.identity.read",
    "collection.read",
    "progress.read",
    "collection.write",
)

BANGUMI_POLICY = StoragePolicy(
    policy_id="bangumi-archive-v1",
    persist_normalized_fields=True,
    allowed_field_names=frozenset(
        {"summary", "date", "platform", "eps", "volumes", "tags", "rank"}
    ),
    persist_ratings=True,
    persist_images=True,
    cache_ttl_seconds=86_400,
    max_retention_days=None,
    attribution_text="Bangumi",
    attribution_url="https://bgm.tv/",
)

BANGUMI_DESCRIPTOR = ProviderDescriptor(
    provider_id="bangumi",
    provider_version="archive-v1",
    media_types=frozenset({"anime", "manga", "book", "tv", "music", "game", "other"}),
    entity_kinds=frozenset({"work", "series", "season", "episode"}),
    languages=frozenset(),
    capabilities=frozenset(
        {"lookup_search", "lookup_detail", "catalog_import", "account_connector"}
    ),
    auth_kind="oauth_user",
    storage_policy=BANGUMI_POLICY,
    default_timeout_ms=3000,
    max_results_per_page=20,
    min_account_scopes=("read:collection",),
)


def register(
    config: Any,
    *,
    http_client: object | None = None,
    public_source_config: Mapping[str, Any] | None = None,
    public_source_gate: Callable[[], bool] | None = None,
    account_source_gate: Callable[[], bool] | None = None,
) -> ProviderRegistration:
    from otakuneko_infrastructure.providers.bangumi.account_connector import (
        BangumiAccountConnector,
    )
    from otakuneko_infrastructure.providers.bangumi.archive import BangumiArchiveImporter
    from otakuneko_infrastructure.providers.bangumi.lookup import BangumiLookup

    public_values = public_source_config or {}
    public_base_url = public_values.get("base_url") or config.base_url or "https://api.bgm.tv"
    public_language = public_values.get("language") or config.language
    if public_language is not None and not isinstance(public_language, str):
        raise ValueError("Bangumi public language must be a string")
    lookup = BangumiLookup(
        base_url=public_base_url,
        user_agent=config.user_agent,
        http_client=http_client,
        language=public_language,
        source_gate=public_source_gate,
    )
    importer = BangumiArchiveImporter(config.archive_paths) if config.archive_paths else None
    descriptor = BANGUMI_DESCRIPTOR
    if importer is None:
        descriptor = replace(
            descriptor,
            capabilities=descriptor.capabilities - frozenset({"catalog_import"}),
        )
    public_source = SourceRegistration(
        SourceDescriptor(
            source_id=PUBLIC_SOURCE_ID,
            provider_id="bangumi",
            kind="online_api",
            capabilities=frozenset({"lookup_search", "lookup_detail"}),
            media_types=descriptor.media_types,
            entity_kinds=descriptor.entity_kinds,
            priority=100,
            label="Bangumi 公开 API",
        ),
        lookup=lookup,
    )
    account_source = SourceRegistration(
        SourceDescriptor(
            source_id=ACCOUNT_SOURCE_ID,
            provider_id="bangumi",
            kind="online_api",
            capabilities=frozenset(),
            media_types=descriptor.media_types,
            entity_kinds=descriptor.entity_kinds,
            priority=110,
            default_ttl_seconds=0,
            label="Bangumi 账户 API",
            auth_kind="account",
            account_capabilities=_ACCOUNT_CAPABILITIES,
        )
    )
    return ProviderRegistration(
        descriptor,
        lookup=lookup,
        importer=importer,
        account_connector=BangumiAccountConnector(
            # Source Settings for the public API must never configure private account
            # authorization or change the credential-bearing request origin.
            base_url=config.base_url or "https://api.bgm.tv",
            user_agent=config.user_agent,
            http_client=http_client,
            source_gate=account_source_gate,
        ),
        sources=(public_source, account_source),
    )
