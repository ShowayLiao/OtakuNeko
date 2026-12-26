from __future__ import annotations

import logging
from collections.abc import Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

import httpx

from otakuneko_backend.bangumi_oauth import BangumiOAuthFlow
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.web_retrieval_deployment import (
    WebRetrievalDeploymentService,
    load_web_retrieval_cipher,
)
from otakuneko_infrastructure.account_credential_store import (
    AccountCredentialStore,
    account_credential_key_configured,
    load_account_cipher,
)
from otakuneko_infrastructure.account_sync_repository import AccountSyncStore
from otakuneko_infrastructure.archive_dataset_repository import CatalogDatasetRepository
from otakuneko_infrastructure.archive_index import (
    ArchiveIndexLookup,
    ArchiveIndexReader,
    import_archive_zip,
)
from otakuneko_infrastructure.attachment_repository import AttachmentRepository
from otakuneko_infrastructure.business_job_repository import BusinessJobRepository
from otakuneko_infrastructure.database import PostgresDatabase, SqliteDatabase
from otakuneko_infrastructure.media_merge_repository import MediaMergeStore
from otakuneko_infrastructure.provider_registry import (
    ProviderConfig,
    ProviderRegistry,
    ProviderRegistryHolder,
    build_registry,
)
from otakuneko_infrastructure.repository_sets import (
    BaseRepositorySet,
    PostgresRepositorySet,
    SqliteRepositorySet,
)
from otakuneko_infrastructure.source_connection_test_repository import (
    RepositorySourceConnectionTestStore,
)
from otakuneko_infrastructure.source_credential_store import (
    SourceCredentialStore,
    load_source_cipher,
    source_credential_key_configured,
)
from otakuneko_infrastructure.source_settings_repository import RepositorySourceSettingsStore
from otakuneko_infrastructure.trial_repository import TrialRepository
from otakuneko_personal.account_snapshot_evidence import (
    AccountSnapshotEvidenceClient,
    AccountSnapshotItem,
    ActiveAccountConnection,
    CompleteAccountSnapshot,
)
from otakuneko_personal.business_evidence import BusinessEventSourceClient
from otakuneko_personal.outcomes import RunOutcomeService
from otakuneko_personal.proposals import CurrentSourceAuthority
from otakuneko_personal.retrieval import TranscriptSearchPort
from otakuneko_personal.settings import LearningSettingsService
from otakuneko_personal.tasks import AnalysisTaskPlanner
from otakuneko_personal_infrastructure.goal_repository import PersonalGoalRepository
from otakuneko_personal_infrastructure.search import PersonalSearchStore
from otakuneko_personal_infrastructure.task_repository import PersonalLearningRepository
from otakuneko_services.account_state import AccountStateReader
from otakuneko_services.account_sync import AccountSyncService
from otakuneko_services.archive_datasets import ArchiveDatasetService
from otakuneko_services.attachments import AttachmentService
from otakuneko_services.bangumi import BangumiService
from otakuneko_services.business_events import BusinessEventService
from otakuneko_services.business_jobs import BusinessJobService
from otakuneko_services.calendar import CalendarService, MediaPlanService
from otakuneko_services.catalog import CatalogService
from otakuneko_services.collection_sync import CollectionSyncService
from otakuneko_services.identity import IdentityService
from otakuneko_services.interest_foundation import InterestFoundationService
from otakuneko_services.library import LibraryService
from otakuneko_services.library_query import LibraryQueryService
from otakuneko_services.media_collection import MediaCollectionService
from otakuneko_services.media_merge import MediaMergeService
from otakuneko_services.ports import ExternalIdentityVerifier, RepositorySet
from otakuneko_services.progress import ProgressService
from otakuneko_services.provider_contracts import (
    ProviderRegistryPort,
    SourceDescriptor,
    SourceRegistration,
)
from otakuneko_services.provider_management import ProviderManager
from otakuneko_services.provider_settings import (
    BANGUMI_PUBLIC_SCHEMA,
    SourceSettings,
    SourceSettingsService,
)
from otakuneko_services.settings import SettingsService
from otakuneko_services.settings_tools import SettingsEditGrantService
from otakuneko_services.tmdb import TmdbLookupPort, TmdbService, TmdbSourceState
from otakuneko_services.trial import (
    AeadInviteCodeVerifier,
    TrialProfile,
    TrialService,
    TrialSettings,
    load_trial_profiles,
)
from otakuneko_services.users import UserService

if TYPE_CHECKING:
    from otakuneko_backend.browser_agent import BrowserAgentComposition, build_browser_agent

__all__ = [
    "BackendServices",
    "BrowserAgentComposition",
    "PersonalServiceDependencies",
    "apply_personal_dependencies",
    "build_browser_agent",
    "build_services",
]


def __getattr__(name: str) -> object:
    """Load Browser Agent composition only when an Agent host is assembled.

    The standalone business wheel does not package the ``harness_*`` distribution
    dependencies, so importing them at module import time would break every
    consumer of ``build_services`` (for example the MCP server entry point).
    """

    if name in {"BrowserAgentComposition", "build_browser_agent"}:
        from otakuneko_backend import browser_agent

        return getattr(browser_agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@dataclass(frozen=True, slots=True)
class BackendServices:
    repositories: BaseRepositorySet
    identity: IdentityService
    library: LibraryService
    progress: ProgressService
    plans: MediaPlanService
    calendar: CalendarService
    users: UserService
    settings: SettingsService
    settings_grants: SettingsEditGrantService
    catalog: CatalogService
    bangumi: BangumiService
    providers: ProviderRegistryPort
    account_sync: AccountSyncService
    media_merge: MediaMergeService
    collection_sync: CollectionSyncService
    library_query: LibraryQueryService
    business_events: BusinessEventService
    media_collection: MediaCollectionService
    business_jobs: BusinessJobService
    archive_lookup: ArchiveIndexLookup
    archive_datasets: ArchiveDatasetService
    provider_manager: ProviderManager
    source_settings: SourceSettingsService
    business_evidence: BusinessEventSourceClient
    account_snapshots: AccountSnapshotEvidenceClient
    interest_foundation: InterestFoundationService
    bangumi_oauth: BangumiOAuthFlow | None
    personal_search: PersonalSearchStore
    personal_learning: PersonalLearningRepository
    personal_learning_settings: LearningSettingsService
    personal_analysis_tasks: AnalysisTaskPlanner
    personal_task_outcomes: RunOutcomeService
    personal_goals: PersonalGoalRepository
    personal_source_authority: CurrentSourceAuthority | None = None
    personal_transcript: TranscriptSearchPort | None = None
    attachments: AttachmentService | None = None
    source_credentials: SourceCredentialStore | None = None
    web_retrieval_deployments: WebRetrievalDeploymentService | None = None
    tmdb: TmdbService | None = None
    trial: TrialService | None = None


@dataclass(frozen=True, slots=True)
class PersonalServiceDependencies:
    """Trusted Session-backed dependencies a host can hand to the Personal service.

    The business distribution must not import the ``harness_*`` packages, so a host
    that also runs the Session/Memory harness injects protocol-compatible adapters
    explicitly instead of the business package reaching into the harness. When both
    dependencies are absent the documented standalone behavior is preserved: sourced
    memories and evidence stay fail-closed and conversation search is unavailable
    (see ``docs/reports/Personal-P4.md`` and ``docs/reports/Personal-P8.md``).
    """

    source_authority: CurrentSourceAuthority | None = None
    transcript: TranscriptSearchPort | None = None


def apply_personal_dependencies(
    services: BackendServices, dependencies: PersonalServiceDependencies | None
) -> BackendServices:
    """Fill missing trusted Personal dependencies without overriding explicit ones.

    Values already present on ``services`` win, so callers that pass a composed
    ``BackendServices`` keep their behavior. ``None`` leaves the services untouched,
    which is how the default standalone entrypoints stay fail-closed when no Session
    harness is available.
    """

    if dependencies is None:
        return services
    authority = (
        services.personal_source_authority
        if services.personal_source_authority is not None
        else dependencies.source_authority
    )
    transcript = (
        services.personal_transcript
        if services.personal_transcript is not None
        else dependencies.transcript
    )
    if (
        authority is services.personal_source_authority
        and transcript is services.personal_transcript
    ):
        return services
    return replace(
        services,
        personal_source_authority=authority,
        personal_transcript=transcript,
    )


class _BusinessEventRowReader:
    """Expose business-event rows to the Personal evidence adapter."""

    def __init__(self, repositories: RepositorySet) -> None:
        self._repositories = repositories

    def list_business_events(
        self,
        tenant_id: str,
        owner_id: str,
        *,
        after_sequence: int,
        limit: int,
    ) -> tuple[list[dict[str, object]], None]:
        with self._repositories.transaction() as tx:
            rows = tx.list_business_events(
                tenant_id,
                owner_id,
                after_sequence=after_sequence,
                limit=limit,
            )
        return rows, None


def _snapshot_timestamp(value: object) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return str(value)


class _AccountSnapshotRowReader:
    """Expose persisted account-snapshot rows to the Personal evidence adapter."""

    def __init__(self, repositories: RepositorySet) -> None:
        self._repositories = repositories
        # Account-sync SQL lives in AccountSyncRepository; the repository set's
        # transaction yields CatalogRepository, which does not expose it.
        self._account_sync = AccountSyncStore(repositories)

    def active_connection(
        self, tenant_id: str, owner_id: str, provider: str
    ) -> ActiveAccountConnection | None:
        with self._account_sync.transaction() as tx:
            row = tx.get_active_binding(tenant_id, owner_id, provider)
        if row is None or row.get("external_account_id") is None:
            return None
        return ActiveAccountConnection(
            binding_id=str(row["binding_id"]),
            provider=str(row["provider"]),
            external_account_id=str(row["external_account_id"]),
        )

    def latest_complete_snapshot(
        self, connection: ActiveAccountConnection
    ) -> CompleteAccountSnapshot | None:
        with self._account_sync.transaction() as tx:
            row = tx.latest_complete_snapshot(connection.binding_id)
        if row is None or str(row["provider"]) != connection.provider:
            return None
        return CompleteAccountSnapshot(
            snapshot_id=str(row["snapshot_id"]),
            binding_id=str(row["binding_id"]),
            provider=str(row["provider"]),
            content_digest=str(row["content_digest"]),
            observed_at=_snapshot_timestamp(row["observed_at"]),
        )

    def snapshot_items(self, snapshot: CompleteAccountSnapshot) -> tuple[AccountSnapshotItem, ...]:
        with self._account_sync.transaction() as tx:
            rows = tx.list_remote_snapshot_items(snapshot.snapshot_id)
        return tuple(
            AccountSnapshotItem(
                snapshot_item_id=str(row["snapshot_item_id"]),
                entity_type=str(row["entity_type"]),
                external_id=str(row["external_id"]),
                remote_item_digest=str(row["remote_item_digest"]),
                observed_at=_snapshot_timestamp(row["observed_at"]),
            )
            for row in rows
        )


def _archive_data_root(config: BackendConfig) -> Path:
    if config.catalog_archive_data_root is not None:
        return config.catalog_archive_data_root
    if config.sqlite_path is not None:
        return config.sqlite_path.parent / "catalog-archive"
    if config.agent_data_dir is not None:
        return config.agent_data_dir.parent / "catalog-archive"
    return Path("catalog-archive")


def _account_credential_dir(config: BackendConfig) -> Path | None:
    """Directory holding the account credential encryption key, if any."""

    if config.agent_data_dir is not None:
        return Path(config.agent_data_dir)
    if config.sqlite_path is not None:
        return Path(config.sqlite_path).parent
    return None


def _archive_source_registrations(
    lookup: ArchiveIndexLookup,
) -> tuple[SourceRegistration, ...]:
    """Register the offline Bangumi archive source independently of the online API.

    The archive source shares the ``bangumi`` provider identity namespace. Its
    registration and enablement are owned by the persisted source settings, so it
    must stay registered even when the online API source is disabled.
    """

    from otakuneko_infrastructure.providers.bangumi.registration import BANGUMI_DESCRIPTOR

    return (
        SourceRegistration(
            SourceDescriptor(
                source_id="bangumi.archive",
                provider_id="bangumi",
                kind="offline_archive",
                capabilities=frozenset({"lookup_search", "lookup_detail"}),
                media_types=BANGUMI_DESCRIPTOR.media_types,
                entity_kinds=BANGUMI_DESCRIPTOR.entity_kinds,
                priority=200,
                default_ttl_seconds=0,
                label="Bangumi Archive",
            ),
            lookup=lookup,
        ),
    )


_logger = logging.getLogger(__name__)

tmdb_owner: ContextVar[str | None] = ContextVar("tmdb_owner", default=None)


def build_services(
    config: BackendConfig,
    *,
    identity_verifier: ExternalIdentityVerifier | None = None,
    provider_configs: Sequence[ProviderConfig] | None = None,
    provider_http_client: httpx.AsyncClient | None = None,
    migrate: bool = True,
    personal_source_authority: CurrentSourceAuthority | None = None,
    personal_transcript: TranscriptSearchPort | None = None,
) -> BackendServices:
    if config.deployment_mode == "server_multi_user" and config.tmdb_read_access_token:
        # Owner-confirmed contract: Cloud uses per-account BYOK TMDB credentials
        # only. Warn by variable name; never log the value.
        _logger.warning(
            "OTAKUNEKO_TMDB_READ_ACCESS_TOKEN is ignored in server_multi_user mode; "
            "each Cloud account must save its own TMDB credential in the tool."
        )
    database: SqliteDatabase | PostgresDatabase
    if config.database_backend == "sqlite":
        if config.sqlite_path is None:
            raise ValueError("SQLite database path is required")
        database = SqliteDatabase(config.sqlite_path)
        repositories: BaseRepositorySet = SqliteRepositorySet(database)
    elif config.database_backend == "postgresql":
        if config.postgres_dsn is None:
            raise ValueError("PostgreSQL DSN is required")
        database = PostgresDatabase(
            config.postgres_dsn,
            min_connections=config.pg_business_pool_min,
            max_connections=config.pg_business_pool_max,
            pool_timeout_seconds=config.pg_pool_timeout_seconds,
            statement_timeout_ms=config.pg_statement_timeout_ms,
            transaction_timeout_ms=config.pg_idle_transaction_timeout_ms,
            pool_name="otakuneko-business",
        )
        repositories = PostgresRepositorySet(database)
    else:
        raise ValueError("unsupported database backend")
    if migrate:
        repositories.migrate()
    identity = IdentityService(
        repositories,
        trusted_issuers=config.trusted_issuers,
        trusted_system_principals=config.trusted_system_principals,
        identity_verifier=identity_verifier,
        local_setup_secret=config.local_setup_secret,
        allow_remote_registration=config.allow_remote_registration,
        deployment_mode=config.deployment_mode,
        legal_terms_version=config.legal_terms_version,
        legal_privacy_version=config.legal_privacy_version,
    )
    if provider_configs is None:
        # Registration is always available so the account connector keeps working
        # independently from the public lookup source.
        provider_configs = (ProviderConfig(provider_id="bangumi", enabled=True),)
    jobs = BusinessJobService(repositories, BusinessJobRepository)
    archive_lookup = ArchiveIndexLookup()
    archive_sources = _archive_source_registrations(archive_lookup)
    configured_providers = {item.provider_id: item for item in provider_configs}
    registry_holder: ProviderRegistryHolder | None = None

    def _build_snapshot(effective: Sequence[SourceSettings]) -> ProviderRegistry:
        """Publish one consistent registry snapshot for the effective source settings."""

        settings_by_id = {item.source_id: item for item in effective}
        public_settings = settings_by_id.get("bangumi.public")
        deployment_public = configured_providers.get(
            "bangumi", ProviderConfig(provider_id="bangumi")
        )
        public_configuration: dict[str, object] = {}
        for field in BANGUMI_PUBLIC_SCHEMA.fields:
            persisted_value = (
                public_settings.configuration.get(field.key)
                if public_settings is not None
                else None
            )
            deployment_value = getattr(deployment_public, field.key, None)
            value = persisted_value or deployment_value or field.default
            if value is not None:
                public_configuration[field.key] = value

        enabled_source_ids = frozenset(
            source_settings.source_id for source_settings in effective if source_settings.enabled
        )

        # Register the read-only TMDB provider only when the deployment confirms
        # the upstream terms; an explicit caller configuration always wins.
        snapshot_configs = list(provider_configs)
        if config.tmdb_read_allowed and not any(
            configured.provider_id == "tmdb" for configured in snapshot_configs
        ):
            snapshot_configs.append(ProviderConfig(provider_id="tmdb", enabled=True))
        tmdb_settings = settings_by_id.get("tmdb.api")
        tmdb_language: str | None = None
        if tmdb_settings is not None:
            configured_language = tmdb_settings.configuration.get("language")
            if isinstance(configured_language, str) and configured_language:
                tmdb_language = configured_language

        def source_is_enabled(source_id: str) -> bool:
            if registry_holder is not None:
                return registry_holder.is_source_enabled(source_id)
            return source_id in enabled_source_ids

        return build_registry(
            snapshot_configs,
            http_client=provider_http_client,
            additional_sources=archive_sources,
            source_configurations={"bangumi.public": public_configuration},
            source_enabled=source_is_enabled,
            enabled_source_ids=enabled_source_ids,
            tmdb_token_provider=_tmdb_token,
            tmdb_language=tmdb_language,
        )

    # Deployment defaults for the built-in sources. ``OTAKUNEKO_BANGUMI_ENABLED``
    # seeds the public/archive initial values only: a persisted user setting always
    # wins, so a restart never overrides an explicit choice. The account source is
    # independent from the public API and stays available for authorization.
    source_defaults = (
        SourceSettings("bangumi.public", enabled=config.bangumi_enabled),
        SourceSettings("bangumi.account", enabled=True),
        SourceSettings("bangumi.archive", enabled=config.bangumi_enabled),
        # TMDB read access is opt-in: the deployment confirms the upstream terms
        # with OTAKUNEKO_TMDB_READ_ALLOWED, and the owner supplies the API Read
        # Access Token on the data-source settings page.
        SourceSettings(
            "tmdb.api",
            enabled=config.deployment_mode == "server_multi_user" and config.tmdb_read_allowed,
        ),
    )
    forced_disabled_sources = frozenset(
        source_id
        for provider_config in provider_configs
        for source_id in provider_config.disabled_source_ids
    ) | (frozenset() if config.tmdb_read_allowed else frozenset({"tmdb.api"}))
    credential_dir = _account_credential_dir(config)
    # A PostgreSQL-only deployment may not have a data directory at all. When the
    # matching encryption key is configured such a deployment can still store
    # account and source credentials, so binding/sync and the settings page stay
    # assembled together.
    account_credentials = (
        AccountCredentialStore(database, lambda: load_account_cipher(credential_dir))
        if credential_dir is not None or account_credential_key_configured()
        else None
    )
    source_credentials = (
        SourceCredentialStore(database, lambda: load_source_cipher(credential_dir))
        if credential_dir is not None or source_credential_key_configured()
        else None
    )
    web_retrieval_deployments = (
        WebRetrievalDeploymentService(
            database,
            cipher_factory=lambda: load_web_retrieval_cipher(credential_dir),
        )
        if config.web_retrieval_allowed
        else None
    )

    def _tmdb_token() -> str | None:
        """Resolve the token by deployment contract.

        Cloud (server_multi_user): per-account encrypted BYOK only; the deployment
        environment token and the local-owner tmdb.api record are never read.
        Local (local_single_user): encrypted tmdb.api record first, then the
        optional deployment fallback.
        """

        if config.deployment_mode == "server_multi_user":
            owner = tmdb_owner.get()
            return (
                source_credentials.token("tmdb." + owner) if owner and source_credentials else None
            )
        stored = source_credentials.token("tmdb.api") if source_credentials is not None else None
        return stored or config.tmdb_read_access_token

    def _secrets_configured(source_id: str) -> bool:
        """Whether the source owns usable credential material (store or deployment)."""

        if source_id != "tmdb.api":
            return False
        if config.deployment_mode == "server_multi_user":
            return bool(_tmdb_token())
        if source_credentials is not None and source_credentials.configured("tmdb.api"):
            return True
        return bool(config.tmdb_read_access_token)

    providers = ProviderRegistryHolder(_build_snapshot(source_defaults))
    registry_holder = providers
    source_settings = SourceSettingsService(
        store=RepositorySourceSettingsStore(repositories),
        holder=providers,
        build_snapshot=_build_snapshot,
        defaults=source_defaults,
        forced_disabled_source_ids=forced_disabled_sources,
        secret_writer=source_credentials,
        secret_probe=_secrets_configured,
    )
    source_settings.apply_persisted()
    archive_datasets = ArchiveDatasetService(
        repositories,
        jobs,
        _archive_data_root(config),
        lookup=archive_lookup,
        import_archive_zip=import_archive_zip,
        reader_factory=ArchiveIndexReader,
        dataset_repository_factory=CatalogDatasetRepository,
        trusted_archive_hosts=config.catalog_archive_trusted_hosts,
        max_download_bytes=config.catalog_archive_max_download_bytes,
        download_timeout_seconds=config.catalog_archive_download_timeout_seconds,
        max_redirects=config.catalog_archive_max_redirects,
        checksum_required=config.catalog_archive_checksum_required,
        default_archive_url=config.catalog_archive_url,
    )
    library = LibraryService(repositories)
    progress = ProgressService(repositories)
    catalog = CatalogService(repositories, providers)
    bangumi = BangumiService(providers, archive_datasets=archive_datasets)
    client_id = config.bangumi_oauth_client_id
    client_secret = config.bangumi_oauth_client_secret
    redirect_uri = config.bangumi_oauth_redirect_uri
    oauth_values = (client_id, client_secret, redirect_uri)
    if any(value is not None for value in oauth_values) and not all(
        value is not None for value in oauth_values
    ):
        raise ValueError("Bangumi OAuth configuration must be complete")
    bangumi_oauth = None
    if client_id is not None and client_secret is not None and redirect_uri is not None:
        bangumi_oauth = BangumiOAuthFlow(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            http_client=provider_http_client,
        )
    # Only a deployment with a working OAuth client can offer the interactive
    # ``authorize`` action on the data-source page. Authorization is independent
    # from whether the public search source is enabled.
    authorizable = frozenset({"bangumi"}) if bangumi_oauth is not None else frozenset()
    account_sync = AccountSyncService(
        AccountSyncStore(repositories),
        providers=providers,
        credentials=account_credentials,
        refresher=bangumi_oauth,
    )
    account_state = AccountStateReader(
        AccountSyncStore(repositories), credentials=account_credentials
    )
    connection_tests = RepositorySourceConnectionTestStore(repositories)
    provider_manager = ProviderManager(
        registry=providers,
        archive_datasets=archive_datasets,
        authorizable=authorizable,
        settings=source_settings,
        oauth_configured=bangumi_oauth is not None,
        accounts=account_sync,
        account_state=account_state,
        connection_tests=connection_tests,
        source_secrets=_secrets_configured,
    )
    learning_repository = PersonalLearningRepository(database)
    learning_settings = LearningSettingsService(learning_repository)

    def _tmdb_lookup() -> TmdbLookupPort | None:
        """Resolve the TMDB lookup from the currently published registry snapshot."""

        return cast("TmdbLookupPort | None", providers.lookup_source("tmdb.api"))

    def _tmdb_source_state() -> TmdbSourceState:
        """Project the owner-controlled source settings into the service state."""

        settings = source_settings.get("tmdb.api")
        language: str | None = None
        if settings is not None:
            configured_language = settings.configuration.get("language")
            if isinstance(configured_language, str) and configured_language:
                language = configured_language
        return TmdbSourceState(
            enabled=settings.enabled if settings is not None else False,
            deployment_locked="tmdb.api" in forced_disabled_sources,
            configured=_secrets_configured("tmdb.api"),
            language=language,
        )

    tmdb = TmdbService(
        lookup=_tmdb_lookup,
        state=_tmdb_source_state,
        # One upstream round trip, sized below the sidecar read timeout (8s) and
        # the tmdb capability budget (10s) while leaving room for proxy latency.
        timeout_seconds=5.0,
    )
    goal_repository = PersonalGoalRepository(database)
    library_query = LibraryQueryService(repositories)
    business_events = BusinessEventService(repositories)
    media_merge = MediaMergeService(
        MediaMergeStore(repositories), materializer=catalog.materialize_external_ref
    )
    # Managed attachments stay fail-closed: without a resolvable data directory
    # the HTTP surface answers 503 instead of falling back to a shared location.
    attachments = (
        AttachmentService(
            AttachmentRepository(database),
            config.attachment_data_dir,
            max_bytes=config.attachment_max_bytes,
            quota_bytes=config.attachment_quota_bytes,
            global_quota_bytes=config.attachment_global_quota_bytes,
        )
        if config.attachment_data_dir is not None
        else None
    )
    trial: TrialService | None = None
    if config.deployment_mode == "server_multi_user":
        profiles: dict[str, TrialProfile] = {}
        verifier: AeadInviteCodeVerifier | None = None
        if config.trial_enabled:
            if config.invite_token_secret is None or config.trial_profiles_json is None:
                raise ValueError(
                    "managed trial requires OTAKUNEKO_INVITE_TOKEN_SECRET and "
                    "OTAKUNEKO_TRIAL_PROFILES_JSON"
                )
            profiles = dict(
                load_trial_profiles(
                    config.trial_profiles_json,
                    default_upstream_api_key=config.trial_model_api_key,
                )
            )
            if config.trial_model_api_key is not None:
                profiles = {
                    profile_id: replace(profile, upstream_api_key=config.trial_model_api_key)
                    for profile_id, profile in profiles.items()
                }
            verifier = AeadInviteCodeVerifier(config.invite_token_secret)
        trial = TrialService(
            repositories,
            TrialRepository,
            verifier=verifier,
            profiles=profiles,
            settings=TrialSettings(
                max_codes_per_user=config.trial_max_codes_per_user,
                disconnect_grace_seconds=config.trial_disconnect_grace_seconds,
            ),
            enabled=config.trial_enabled,
        )
    return BackendServices(
        repositories=repositories,
        identity=identity,
        library=library,
        progress=progress,
        plans=MediaPlanService(repositories),
        calendar=CalendarService(repositories),
        users=UserService(repositories),
        settings=SettingsService(repositories),
        settings_grants=SettingsEditGrantService(repositories),
        catalog=catalog,
        bangumi=bangumi,
        providers=providers,
        account_sync=account_sync,
        media_merge=media_merge,
        collection_sync=CollectionSyncService(account_sync, media_merge),
        business_events=business_events,
        media_collection=MediaCollectionService(catalog, library),
        business_jobs=jobs,
        archive_lookup=archive_lookup,
        archive_datasets=archive_datasets,
        provider_manager=provider_manager,
        source_settings=source_settings,
        source_credentials=source_credentials,
        web_retrieval_deployments=web_retrieval_deployments,
        tmdb=tmdb,
        library_query=library_query,
        business_evidence=BusinessEventSourceClient(_BusinessEventRowReader(repositories)),
        account_snapshots=AccountSnapshotEvidenceClient(_AccountSnapshotRowReader(repositories)),
        interest_foundation=InterestFoundationService(
            library_query,
            business_events,
            catalog,
        ),
        bangumi_oauth=bangumi_oauth,
        personal_search=PersonalSearchStore(database),
        personal_learning=learning_repository,
        personal_learning_settings=learning_settings,
        personal_analysis_tasks=AnalysisTaskPlanner(learning_repository, learning_settings),
        personal_task_outcomes=RunOutcomeService(learning_repository),
        personal_goals=goal_repository,
        personal_source_authority=personal_source_authority,
        personal_transcript=personal_transcript,
        attachments=attachments,
        trial=trial,
    )
