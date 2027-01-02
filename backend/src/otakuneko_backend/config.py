from __future__ import annotations

import base64
import binascii
import contextlib
import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast
from urllib.parse import urlsplit

DEFAULT_AGENT_MODEL_ENDPOINTS = (
    "https://api.deepseek.com/chat/completions",
    "https://api.openai.com/v1/chat/completions",
)

# GitHub redirects release asset downloads to its CDN host
# ``release-assets.githubusercontent.com`` (verified 2026-11-30). Keep it in the
# defaults so the archive installer can follow the redirect chain without any
# operator configuration; OTAKUNEKO_CATALOG_ARCHIVE_TRUSTED_HOSTS replaces this
# whole set when set explicitly.
DEFAULT_ARCHIVE_TRUSTED_HOSTS = frozenset(
    {
        "bangumi.github.io",
        "github.com",
        "objects.githubusercontent.com",
        "raw.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)

DEFAULT_ATTACHMENT_MAX_BYTES = 20 * 1024 * 1024
DEFAULT_ATTACHMENT_QUOTA_BYTES = 200 * 1024 * 1024
DEFAULT_CLOUD_ATTACHMENT_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_CLOUD_ATTACHMENT_QUOTA_BYTES = 20 * 1024 * 1024
DEFAULT_CLOUD_ATTACHMENT_GLOBAL_QUOTA_BYTES = 5 * 1024 * 1024 * 1024
DEFAULT_LEGAL_TERMS_VERSION = "2026-12-25.v1"
DEFAULT_LEGAL_PRIVACY_VERSION = "2026-12-25.v1"
DEFAULT_LEGAL_OPERATOR_NAME = "NekoMeow 项目维护者（个人非营利）"
DEPLOYMENT_MODES = frozenset({"local_single_user", "server_multi_user"})


@dataclass(frozen=True, slots=True)
class BackendConfig:
    database_backend: Literal["sqlite", "postgresql"]
    sqlite_path: Path | None
    postgres_dsn: str | None = field(repr=False)
    local_setup_secret: str | None = field(repr=False)
    trusted_issuers: frozenset[str]
    allow_remote_registration: bool
    trusted_system_principals: frozenset[str] = frozenset()
    bangumi_oauth_client_id: str | None = None
    bangumi_oauth_client_secret: str | None = field(default=None, repr=False)
    bangumi_oauth_redirect_uri: str | None = None
    http_host: str = "127.0.0.1"
    http_port: int = 18000
    http_tls_certfile: Path | None = None
    http_tls_keyfile: Path | None = None
    bangumi_enabled: bool = False
    http_cursor_secret: str | None = field(default=None, repr=False)
    public_origin: str | None = None
    frontend_proxy_secret: str | None = field(default=None, repr=False)
    allow_local_auth_via_proxy: bool = False
    agent_data_dir: Path | None = None
    agent_model_endpoints: tuple[str, ...] = DEFAULT_AGENT_MODEL_ENDPOINTS
    # Internal Media MCP endpoint and the Host/MCP shared secret. Configured
    # together; the browser Agent exposes the media read tools only when both are set.
    mcp_internal_url: str | None = None
    mcp_internal_secret: str | None = field(default=None, repr=False)
    # Independent first-party Bangumi MCP endpoint; it shares only the internal
    # service-auth secret with the Media sidecar.
    mcp_bangumi_url: str | None = None
    # First-party Personal MCP endpoint (goals and schedules). It is an independent
    # catalog and shares only the internal service-auth secret with the other sidecars.
    mcp_personal_url: str | None = None
    # Operator-managed third-party MCP registry (JSON file). Servers listed there are
    # discovered live and rendered by the generic UI; the file never grants Agent tools.
    mcp_servers_file: Path | None = None
    # Offline catalog archive (Bangumi Archive) dataset management. The archive is an
    # optional local source: it is never bundled with the application and requires an
    # operator-configured HTTPS URL. Redistribution rights are still unconfirmed.
    catalog_archive_data_root: Path | None = None
    catalog_archive_url: str | None = None
    catalog_archive_trusted_hosts: frozenset[str] = DEFAULT_ARCHIVE_TRUSTED_HOSTS
    catalog_archive_max_download_bytes: int = 2 * 1024 * 1024 * 1024
    catalog_archive_download_timeout_seconds: float = 120.0
    catalog_archive_max_redirects: int = 3
    catalog_archive_checksum_required: bool = False
    # Agent execution budget policy. Unbounded cumulative Run budgets are the
    # default, including production. Set agent_budget_mode="bounded" to restore
    # the finite 12/20/24 browser template. Single-request provider limits and
    # context compaction remain enforced in both modes.
    agent_environment: str = "production"
    agent_budget_mode: str = "unbounded"
    # Interactive GenUI serving switch (ADR-0048/ADR-0049) and independent v3
    # kill-switch (ADR-0052 / OQ-2). Defaults on once Phase C live v3 wiring is
    # complete; turning off v3 removes spec_version 3 from discovery and returns
    # 400 genui_unavailable for explicit v3 requests while keeping v1/v2 untouched.
    genui_enabled: bool = True
    genui_v3_enabled: bool = True
    mcp_issuer_url: str | None = None
    mcp_introspection_url: str | None = None
    mcp_introspection_client_id: str | None = None
    mcp_introspection_client_secret: str | None = field(default=None, repr=False)
    # Managed attachment storage for structured composer messages. The service is
    # only built when a data directory is resolvable (fail-closed otherwise), and
    # the byte limits are enforced per upload and per owner.
    attachment_data_dir: Path | None = None
    attachment_max_bytes: int = DEFAULT_ATTACHMENT_MAX_BYTES
    attachment_quota_bytes: int = DEFAULT_ATTACHMENT_QUOTA_BYTES
    # Read-only TMDB source. TMDB API use is only enabled when the deployment
    # explicitly opts in. Owner-confirmed credential contract:
    # * local_single_user: token saved on the local data-source page (ciphertext),
    #   otherwise this optional deployment-level fallback.
    # * server_multi_user: per-account BYOK only (key tmdb.<principal_id>).
    #   This field is NOT a Cloud fallback; a non-empty env value is ignored and
    #   startup logs a warning containing only the variable name.
    tmdb_read_allowed: bool = False
    tmdb_read_access_token: str | None = field(default=None, repr=False)
    # Agent access to the TMDB read surface is a separate deployment opt-in. It
    # requires the read license above and an independent first-party MCP sidecar
    # URL. Both default to off so an existing deployment never exposes TMDB to
    # the Agent, and the sidecar never receives the API token.
    tmdb_agent_allowed: bool = False
    mcp_tmdb_url: str | None = None
    # Outbound web retrieval for the browser Agent (§WEB-P2, WEB-R1). The
    # feature is registered by default so a normal local install can enable it
    # from the settings page without any environment variable; a deployment can
    # still switch the whole feature off with OTAKUNEKO_WEB_RETRIEVAL_ALLOWED=false.
    # ``web_retrieval_principals`` is an optional deployment restriction: an
    # empty set means "the authorized local user" (the persisted deployment row
    # still binds the key to exactly one principal/tenant). The provider key is
    # entered by the user and stored encrypted; it never lands in this object,
    # events or logs.
    web_retrieval_allowed: bool = True
    web_retrieval_principals: frozenset[str] = frozenset()
    web_retrieval_max_calls_per_run: int = 5
    # Deployment-owned billing facts shown by the GUI (§WEB-P3). They are display
    # labels only: the Host never charges anyone and the provider key stays out of
    # this object. The price string is free-form on purpose so a deployment can
    # state its own currency/unit without the backend inventing a money type.
    web_retrieval_billed_principal: str = "deployment_owner"
    web_retrieval_estimated_unit_price: str | None = None
    # RFC-01 Cloud deployment authority and trusted reverse-proxy channel.
    # ``server_multi_user`` is fail-closed and only accepts credentials through a
    # secret-authenticated HTTPS proxy or a direct TLS endpoint.
    deployment_mode: Literal["local_single_user", "server_multi_user"] = "local_single_user"
    reverse_proxy_secret: str | None = field(default=None, repr=False)
    # RFC-02 connection pools and Harness persistence selection.
    pg_business_pool_min: int = 2
    pg_business_pool_max: int = 12
    pg_harness_pool_min: int = 2
    pg_harness_pool_max: int = 16
    pg_pool_timeout_seconds: float = 5.0
    pg_statement_timeout_ms: int = 10_000
    pg_idle_transaction_timeout_ms: int = 30_000
    harness_db_backend: Literal["sqlite", "postgresql"] = "sqlite"
    harness_postgres_dsn: str | None = field(default=None, repr=False)
    # RFC-03 deployment policy switches. Local defaults preserve unlimited use.
    mcp_dynamic_registration_enabled: bool = True
    personal_background_learning_enabled: bool = True
    conversation_retention_days: int = 0
    max_concurrent_runs_per_user: int | None = None
    max_concurrent_runs_global: int | None = None
    rate_limits_enabled: bool = False
    attachment_global_quota_bytes: int | None = None
    debug_capture_allowed: bool = True
    # RFC-04 managed trial provider. Raw configuration stays repr-hidden because
    # it may contain the upstream sub-key and encryption secret.
    trial_enabled: bool = False
    trial_profiles_json: str | None = field(default=None, repr=False)
    invite_token_secret: str | None = field(default=None, repr=False)
    trial_disconnect_grace_seconds: float = 30.0
    trial_max_codes_per_user: int = 1
    trial_model_api_key: str | None = field(default=None, repr=False)
    # Localhost-only HTTPS development preview of Cloud policy. Never enabled
    # by the production compose file; local auth remains forbidden either way.
    cloud_preview_enabled: bool = False
    # Cloud legal agreement metadata (RFC-67 U5). Published read-only via
    # GET /api/v2/auth/legal and enforced on Cloud login/register only.
    legal_terms_version: str = DEFAULT_LEGAL_TERMS_VERSION
    legal_privacy_version: str = DEFAULT_LEGAL_PRIVACY_VERSION
    legal_operator_name: str = DEFAULT_LEGAL_OPERATOR_NAME
    legal_contact_email: str = ""

    @classmethod
    def from_env(cls, *, personal_sidecar: bool = False) -> BackendConfig:
        backend = os.environ.get("OTAKUNEKO_DB_BACKEND")
        if backend not in {"sqlite", "postgresql"}:
            raise ValueError("OTAKUNEKO_DB_BACKEND must explicitly be sqlite or postgresql")
        deployment_mode = os.environ.get("OTAKUNEKO_DEPLOYMENT_MODE", "local_single_user").strip()
        if deployment_mode not in DEPLOYMENT_MODES:
            raise ValueError(
                "OTAKUNEKO_DEPLOYMENT_MODE must be local_single_user or server_multi_user"
            )
        deployment_literal = cast(
            Literal["local_single_user", "server_multi_user"], deployment_mode
        )
        server_mode = deployment_mode == "server_multi_user"

        def _env_bool(name: str, default: bool) -> bool:
            raw = os.environ.get(name)
            if raw is None:
                return default
            return raw.strip().lower() in {"1", "true", "yes", "on"}

        def _env_positive_int(name: str, default: int) -> int:
            raw = os.environ.get(name)
            try:
                value = default if raw is None or not raw.strip() else int(raw)
            except ValueError as error:
                raise ValueError(f"{name} must be a positive integer") from error
            if value <= 0:
                raise ValueError(f"{name} must be a positive integer")
            return value

        def _decode_cloud_key(name: str, value: str) -> None:
            cleaned = value.strip()
            try:
                raw = base64.urlsafe_b64decode(cleaned + "=" * (-len(cleaned) % 4))
            except (binascii.Error, ValueError):
                raise ValueError(f"{name} must be urlsafe base64") from None
            if len(raw) != 32:
                raise ValueError(f"{name} must decode to exactly 32 bytes")

        cloud_preview_enabled = _env_bool("OTAKUNEKO_CLOUD_PREVIEW", False)
        if cloud_preview_enabled and not server_mode:
            raise ValueError("OTAKUNEKO_CLOUD_PREVIEW requires server_multi_user mode")
        allow_internal_mcp_http = _env_bool("OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP", False)
        if allow_internal_mcp_http and not server_mode:
            raise ValueError("OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP requires server_multi_user mode")

        setup_secret = os.environ.get("OTAKUNEKO_LOCAL_SETUP_SECRET")
        issuers = frozenset(
            item.strip()
            for item in os.environ.get("OTAKUNEKO_TRUSTED_ISSUERS", "").split(",")
            if item.strip()
        )
        system_principals = frozenset(
            item.strip()
            for item in os.environ.get("OTAKUNEKO_TRUSTED_SYSTEM_PRINCIPALS", "").split(",")
            if item.strip()
        )
        registration = (
            os.environ.get("OTAKUNEKO_ALLOW_REMOTE_REGISTRATION", "false").lower() == "true"
        )
        bangumi_enabled = os.environ.get("OTAKUNEKO_BANGUMI_ENABLED", "false").lower() == "true"
        http_host = os.environ.get("OTAKUNEKO_HTTP_HOST", "127.0.0.1").strip()
        try:
            http_port = int(os.environ.get("OTAKUNEKO_HTTP_PORT", "18000"))
        except ValueError as error:
            raise ValueError("OTAKUNEKO_HTTP_PORT must be an integer from 1 to 65535") from error
        if not http_host or not 1 <= http_port <= 65535:
            raise ValueError("OTAKUNEKO_HTTP_HOST and HTTP port must be valid")
        raw_cert = os.environ.get("OTAKUNEKO_HTTP_TLS_CERTFILE")
        raw_key = os.environ.get("OTAKUNEKO_HTTP_TLS_KEYFILE")
        if bool(raw_cert) != bool(raw_key):
            raise ValueError("HTTP TLS certificate and key must be configured together")
        http_cursor_secret = os.environ.get("OTAKUNEKO_HTTP_CURSOR_SECRET")
        if http_cursor_secret is not None and len(http_cursor_secret.encode("utf-8")) < 32:
            raise ValueError("HTTP cursor secret must contain at least 32 bytes")
        frontend_proxy_secret = os.environ.get("OTAKUNEKO_FRONTEND_PROXY_SECRET")
        if frontend_proxy_secret is not None:
            try:
                frontend_proxy_secret_bytes = frontend_proxy_secret.encode("ascii")
            except UnicodeEncodeError as error:
                raise ValueError("OTAKUNEKO_FRONTEND_PROXY_SECRET must be ASCII") from error
            if len(frontend_proxy_secret_bytes) < 32:
                raise ValueError("OTAKUNEKO_FRONTEND_PROXY_SECRET must contain at least 32 bytes")
        reverse_proxy_secret = os.environ.get("OTAKUNEKO_REVERSE_PROXY_SECRET") or None
        if reverse_proxy_secret is not None:
            try:
                reverse_proxy_bytes = reverse_proxy_secret.encode("ascii")
            except UnicodeEncodeError as error:
                raise ValueError("OTAKUNEKO_REVERSE_PROXY_SECRET must be ASCII") from error
            if len(reverse_proxy_bytes) < 32:
                raise ValueError("OTAKUNEKO_REVERSE_PROXY_SECRET must contain at least 32 bytes")
        if server_mode and not personal_sidecar and reverse_proxy_secret is None:
            raise ValueError("OTAKUNEKO_REVERSE_PROXY_SECRET is required in server_multi_user mode")
        raw_public_origin = os.environ.get("OTAKUNEKO_PUBLIC_ORIGIN")
        public_origin: str | None = None
        public_origin_is_loopback = False
        if raw_public_origin:
            parsed_origin = urlsplit(raw_public_origin)
            try:
                _ = parsed_origin.port
            except ValueError as error:
                raise ValueError("OTAKUNEKO_PUBLIC_ORIGIN must be a valid origin") from error
            if (
                parsed_origin.scheme not in {"http", "https"}
                or not parsed_origin.hostname
                or parsed_origin.username
                or parsed_origin.password
                or parsed_origin.path not in {"", "/"}
                or parsed_origin.query
                or parsed_origin.fragment
            ):
                raise ValueError("OTAKUNEKO_PUBLIC_ORIGIN must be a valid HTTP origin")
            public_origin = f"{parsed_origin.scheme}://{parsed_origin.netloc}"
            hostname = parsed_origin.hostname
            public_origin_is_loopback = hostname.lower() == "localhost"
            with contextlib.suppress(ValueError):
                address = ipaddress.ip_address(hostname)
                public_origin_is_loopback = (
                    public_origin_is_loopback
                    or address.is_loopback
                    or (
                        isinstance(address, ipaddress.IPv6Address)
                        and address.ipv4_mapped is not None
                        and address.ipv4_mapped.is_loopback
                    )
                )
            if parsed_origin.scheme == "http" and not public_origin_is_loopback:
                raise ValueError("non-loopback public origin requires HTTPS")
            if server_mode and (
                parsed_origin.scheme != "https"
                or (public_origin_is_loopback and not cloud_preview_enabled)
            ):
                raise ValueError(
                    "server_multi_user requires a non-loopback HTTPS OTAKUNEKO_PUBLIC_ORIGIN"
                )
            if server_mode and cloud_preview_enabled and not public_origin_is_loopback:
                raise ValueError(
                    "OTAKUNEKO_CLOUD_PREVIEW requires a loopback HTTPS OTAKUNEKO_PUBLIC_ORIGIN"
                )
        elif server_mode:
            raise ValueError("OTAKUNEKO_PUBLIC_ORIGIN is required in server_multi_user mode")
        if frontend_proxy_secret is not None and public_origin is None:
            raise ValueError("OTAKUNEKO_PUBLIC_ORIGIN is required with frontend proxy trust")
        if frontend_proxy_secret is not None and not public_origin_is_loopback:
            raise ValueError("frontend proxy trust requires a loopback public origin")
        allow_local_auth_via_proxy = (
            os.environ.get("OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY", "false").lower() == "true"
        )
        if allow_local_auth_via_proxy and frontend_proxy_secret is None:
            raise ValueError("OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY requires frontend proxy trust")
        if server_mode and allow_local_auth_via_proxy:
            raise ValueError(
                "OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY is not permitted in server_multi_user mode"
            )
        loopback_host = http_host.lower() == "localhost"
        with contextlib.suppress(ValueError):
            loopback_host = loopback_host or ipaddress.ip_address(http_host).is_loopback
        if (
            not loopback_host
            and not raw_cert
            and frontend_proxy_secret is None
            and reverse_proxy_secret is None
        ):
            raise ValueError("non-loopback HTTP binding requires a TLS certificate and key")
        raw_agent_data_dir = os.environ.get("OTAKUNEKO_AGENT_DATA_DIR", "").strip()
        raw_attachment_data_dir = os.environ.get("OTAKUNEKO_ATTACHMENT_DATA_DIR", "").strip()
        default_attachment_max = (
            DEFAULT_CLOUD_ATTACHMENT_MAX_BYTES if server_mode else DEFAULT_ATTACHMENT_MAX_BYTES
        )
        default_attachment_quota = (
            DEFAULT_CLOUD_ATTACHMENT_QUOTA_BYTES if server_mode else DEFAULT_ATTACHMENT_QUOTA_BYTES
        )
        try:
            attachment_max_bytes = int(
                os.environ.get("OTAKUNEKO_ATTACHMENT_MAX_BYTES", str(default_attachment_max))
            )
            attachment_quota_bytes = int(
                os.environ.get("OTAKUNEKO_ATTACHMENT_QUOTA_BYTES", str(default_attachment_quota))
            )
            raw_attachment_global = os.environ.get("OTAKUNEKO_ATTACHMENT_GLOBAL_QUOTA_BYTES")
            if raw_attachment_global is not None and raw_attachment_global.strip():
                attachment_global_quota_bytes: int | None = int(raw_attachment_global)
            elif server_mode:
                attachment_global_quota_bytes = DEFAULT_CLOUD_ATTACHMENT_GLOBAL_QUOTA_BYTES
            else:
                attachment_global_quota_bytes = None
        except ValueError as error:
            raise ValueError("attachment byte limits must be integers") from error
        if (
            attachment_max_bytes <= 0
            or attachment_quota_bytes <= 0
            or (attachment_global_quota_bytes is not None and attachment_global_quota_bytes <= 0)
        ):
            raise ValueError("attachment byte limits must be positive")
        if attachment_max_bytes > attachment_quota_bytes:
            raise ValueError("attachment per-file limit cannot exceed per-owner quota")
        # RFC-03 Cloud defaults; every value can be explicitly overridden by the
        # deployment except local-auth paths and forced-off debug capture.
        mcp_dynamic_registration_enabled = _env_bool(
            "OTAKUNEKO_MCP_DYNAMIC_REGISTRATION_ENABLED", not server_mode
        )
        personal_background_learning_enabled = _env_bool(
            "OTAKUNEKO_PERSONAL_BACKGROUND_LEARNING_ENABLED", not server_mode
        )
        rate_limits_enabled = _env_bool("OTAKUNEKO_RATE_LIMITS_ENABLED", server_mode)
        raw_retention = os.environ.get("OTAKUNEKO_CONVERSATION_RETENTION_DAYS")
        try:
            conversation_retention_days = int(
                raw_retention if raw_retention is not None else ("14" if server_mode else "0")
            )
        except ValueError as error:
            raise ValueError(
                "OTAKUNEKO_CONVERSATION_RETENTION_DAYS must be a non-negative integer"
            ) from error
        if conversation_retention_days < 0:
            raise ValueError("OTAKUNEKO_CONVERSATION_RETENTION_DAYS must be non-negative")
        legal_terms_version = os.environ.get(
            "OTAKUNEKO_LEGAL_TERMS_VERSION", DEFAULT_LEGAL_TERMS_VERSION
        ).strip()
        legal_privacy_version = os.environ.get(
            "OTAKUNEKO_LEGAL_PRIVACY_VERSION", DEFAULT_LEGAL_PRIVACY_VERSION
        ).strip()
        for env_name, version_value in (
            ("OTAKUNEKO_LEGAL_TERMS_VERSION", legal_terms_version),
            ("OTAKUNEKO_LEGAL_PRIVACY_VERSION", legal_privacy_version),
        ):
            if (
                not version_value
                or len(version_value) > 64
                or any(ch.isspace() or ord(ch) < 32 for ch in version_value)
            ):
                raise ValueError(
                    f"{env_name} must be a non-empty identifier (<= 64 chars, no whitespace)"
                )
        legal_operator_name = (
            os.environ.get("OTAKUNEKO_LEGAL_OPERATOR_NAME", DEFAULT_LEGAL_OPERATOR_NAME).strip()
            or DEFAULT_LEGAL_OPERATOR_NAME
        )
        if len(legal_operator_name) > 128:
            raise ValueError("OTAKUNEKO_LEGAL_OPERATOR_NAME must be <= 128 characters")
        legal_contact_email = os.environ.get("OTAKUNEKO_LEGAL_CONTACT_EMAIL", "").strip()
        if len(legal_contact_email) > 254:
            raise ValueError("OTAKUNEKO_LEGAL_CONTACT_EMAIL must be <= 254 characters")
        raw_per_user = os.environ.get("OTAKUNEKO_MAX_CONCURRENT_RUNS_PER_USER")
        if raw_per_user is None:
            max_concurrent_runs_per_user: int | None = 1 if server_mode else None
        elif not raw_per_user.strip():
            max_concurrent_runs_per_user = None
        else:
            try:
                max_concurrent_runs_per_user = int(raw_per_user)
            except ValueError as error:
                raise ValueError(
                    "OTAKUNEKO_MAX_CONCURRENT_RUNS_PER_USER must be positive"
                ) from error
            if max_concurrent_runs_per_user <= 0:
                raise ValueError("OTAKUNEKO_MAX_CONCURRENT_RUNS_PER_USER must be positive")
        raw_global_runs = os.environ.get("OTAKUNEKO_MAX_CONCURRENT_RUNS_GLOBAL")
        if raw_global_runs is None:
            max_concurrent_runs_global: int | None = 30 if server_mode else None
        elif not raw_global_runs.strip():
            max_concurrent_runs_global = None
        else:
            try:
                max_concurrent_runs_global = int(raw_global_runs)
            except ValueError as error:
                raise ValueError("OTAKUNEKO_MAX_CONCURRENT_RUNS_GLOBAL must be positive") from error
            if max_concurrent_runs_global <= 0:
                raise ValueError("OTAKUNEKO_MAX_CONCURRENT_RUNS_GLOBAL must be positive")

        raw_harness_backend = os.environ.get("OTAKUNEKO_HARNESS_DB_BACKEND")
        harness_db_backend = raw_harness_backend.strip() if raw_harness_backend else backend
        if harness_db_backend not in {"sqlite", "postgresql"}:
            raise ValueError("OTAKUNEKO_HARNESS_DB_BACKEND must be sqlite or postgresql")
        harness_backend_literal = cast(Literal["sqlite", "postgresql"], harness_db_backend)
        harness_postgres_dsn = os.environ.get("OTAKUNEKO_HARNESS_POSTGRES_DSN") or None
        if harness_db_backend == "postgresql" and backend == "postgresql":
            harness_postgres_dsn = harness_postgres_dsn or os.environ.get("OTAKUNEKO_POSTGRES_DSN")
        if harness_db_backend == "postgresql" and not harness_postgres_dsn:
            raise ValueError(
                "OTAKUNEKO_HARNESS_POSTGRES_DSN or OTAKUNEKO_POSTGRES_DSN is required "
                "for the PostgreSQL Harness backend"
            )
        pg_business_pool_min = _env_positive_int("OTAKUNEKO_PG_BUSINESS_POOL_MIN", 2)
        pg_business_pool_max = _env_positive_int("OTAKUNEKO_PG_BUSINESS_POOL_MAX", 12)
        pg_harness_pool_min = _env_positive_int("OTAKUNEKO_PG_HARNESS_POOL_MIN", 2)
        pg_harness_pool_max = _env_positive_int("OTAKUNEKO_PG_HARNESS_POOL_MAX", 16)
        if pg_business_pool_min > pg_business_pool_max:
            raise ValueError("OTAKUNEKO_PG_BUSINESS_POOL_MIN cannot exceed max")
        if pg_harness_pool_min > pg_harness_pool_max:
            raise ValueError("OTAKUNEKO_PG_HARNESS_POOL_MIN cannot exceed max")
        try:
            pg_pool_timeout_seconds = float(
                os.environ.get("OTAKUNEKO_PG_POOL_TIMEOUT_SECONDS", "5.0")
            )
            pg_statement_timeout_ms = _env_positive_int("OTAKUNEKO_PG_STATEMENT_TIMEOUT_MS", 10_000)
            pg_idle_transaction_timeout_ms = _env_positive_int(
                "OTAKUNEKO_PG_IDLE_TRANSACTION_TIMEOUT_MS", 30_000
            )
        except ValueError as error:
            raise ValueError("PostgreSQL pool timeout settings must be numeric") from error
        if pg_pool_timeout_seconds <= 0:
            raise ValueError("OTAKUNEKO_PG_POOL_TIMEOUT_SECONDS must be positive")

        trial_profiles_json = os.environ.get("OTAKUNEKO_TRIAL_PROFILES_JSON") or None
        invite_token_secret = os.environ.get("OTAKUNEKO_INVITE_TOKEN_SECRET") or None
        account_credential_key = os.environ.get("OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY") or None
        source_credential_key = os.environ.get("OTAKUNEKO_SOURCE_CREDENTIAL_KEY") or None
        web_retrieval_key = os.environ.get("OTAKUNEKO_WEB_RETRIEVAL_KEY") or None
        trial_model_api_key = os.environ.get("OTAKUNEKO_TRIAL_MODEL_API_KEY") or None
        trial_enabled = _env_bool(
            "OTAKUNEKO_TRIAL_ENABLED",
            server_mode and trial_profiles_json is not None and invite_token_secret is not None,
        )
        if server_mode:
            required_cloud_secrets = {
                "OTAKUNEKO_MCP_INTERNAL_SECRET": os.environ.get("OTAKUNEKO_MCP_INTERNAL_SECRET")
                or None,
                "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY": account_credential_key,
            }
            if not personal_sidecar:
                required_cloud_secrets["OTAKUNEKO_HTTP_CURSOR_SECRET"] = http_cursor_secret
            if trial_enabled:
                required_cloud_secrets["OTAKUNEKO_INVITE_TOKEN_SECRET"] = invite_token_secret
                required_cloud_secrets["OTAKUNEKO_TRIAL_MODEL_API_KEY"] = trial_model_api_key
            missing_cloud_secrets = [
                name
                for name, value in required_cloud_secrets.items()
                if not value or not value.strip()
            ]
            if missing_cloud_secrets:
                raise ValueError(
                    "server_multi_user requires external secrets: "
                    + ", ".join(missing_cloud_secrets)
                )
            if account_credential_key is not None:
                _decode_cloud_key("OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY", account_credential_key)
            if source_credential_key is not None:
                _decode_cloud_key("OTAKUNEKO_SOURCE_CREDENTIAL_KEY", source_credential_key)
            if web_retrieval_key is not None:
                _decode_cloud_key("OTAKUNEKO_WEB_RETRIEVAL_KEY", web_retrieval_key)
        try:
            trial_disconnect_grace_seconds = float(
                os.environ.get("OTAKUNEKO_TRIAL_DISCONNECT_GRACE_SECONDS", "30")
            )
        except ValueError as error:
            raise ValueError("OTAKUNEKO_TRIAL_DISCONNECT_GRACE_SECONDS must be numeric") from error
        if trial_disconnect_grace_seconds < 0:
            raise ValueError("OTAKUNEKO_TRIAL_DISCONNECT_GRACE_SECONDS must be non-negative")
        raw_max_codes = os.environ.get("OTAKUNEKO_TRIAL_MAX_CODES_PER_USER", "1")
        try:
            trial_max_codes_per_user = int(raw_max_codes)
        except ValueError as error:
            raise ValueError(
                "OTAKUNEKO_TRIAL_MAX_CODES_PER_USER must be a non-negative integer"
            ) from error
        if trial_max_codes_per_user < 0:
            raise ValueError("OTAKUNEKO_TRIAL_MAX_CODES_PER_USER must be non-negative")
        raw_agent_model_endpoints = os.environ.get("OTAKUNEKO_AGENT_MODEL_ENDPOINTS")
        agent_model_endpoints = (
            tuple(item.strip() for item in raw_agent_model_endpoints.split(",") if item.strip())
            if raw_agent_model_endpoints is not None
            else DEFAULT_AGENT_MODEL_ENDPOINTS
        )
        raw_mcp_internal_url = os.environ.get("OTAKUNEKO_MCP_INTERNAL_URL", "").strip()
        raw_mcp_bangumi_url = os.environ.get("OTAKUNEKO_MCP_BANGUMI_URL", "").strip()
        raw_mcp_personal_url = os.environ.get("OTAKUNEKO_MCP_PERSONAL_URL", "").strip()
        raw_mcp_tmdb_url = os.environ.get("OTAKUNEKO_MCP_TMDB_URL", "").strip()
        mcp_internal_secret = os.environ.get("OTAKUNEKO_MCP_INTERNAL_SECRET") or None
        if bool(
            raw_mcp_internal_url or raw_mcp_bangumi_url or raw_mcp_personal_url or raw_mcp_tmdb_url
        ) != bool(mcp_internal_secret):
            raise ValueError(
                "configure OTAKUNEKO_MCP_INTERNAL_SECRET together with at least one "
                "first-party MCP URL"
            )
        for env_name, raw_mcp_url in (
            ("OTAKUNEKO_MCP_INTERNAL_URL", raw_mcp_internal_url),
            ("OTAKUNEKO_MCP_BANGUMI_URL", raw_mcp_bangumi_url),
            ("OTAKUNEKO_MCP_PERSONAL_URL", raw_mcp_personal_url),
            ("OTAKUNEKO_MCP_TMDB_URL", raw_mcp_tmdb_url),
        ):
            if not raw_mcp_url:
                continue
            parsed_mcp = urlsplit(raw_mcp_url)
            mcp_host = parsed_mcp.hostname
            if (
                parsed_mcp.scheme not in {"http", "https"}
                or not mcp_host
                or parsed_mcp.username is not None
                or parsed_mcp.password is not None
                or parsed_mcp.query
                or parsed_mcp.fragment
                or not parsed_mcp.path.endswith("/mcp")
            ):
                raise ValueError(f"{env_name} must be an HTTP(S) MCP endpoint ending in /mcp")
            if parsed_mcp.scheme != "https" and not (
                mcp_host in {"127.0.0.1", "::1", "localhost"}
                or (server_mode and allow_internal_mcp_http)
            ):
                raise ValueError(f"non-loopback {env_name} URLs require HTTPS")
        if mcp_internal_secret is not None:
            if mcp_internal_secret != mcp_internal_secret.strip():
                raise ValueError("OTAKUNEKO_MCP_INTERNAL_SECRET must not be padded")
            if len(mcp_internal_secret.encode("utf-8")) < 32:
                raise ValueError("OTAKUNEKO_MCP_INTERNAL_SECRET must contain at least 32 bytes")
        mcp_issuer_url = os.environ.get("OTAKUNEKO_MCP_ISSUER_URL", "").strip() or None
        mcp_introspection_url = (
            os.environ.get("OTAKUNEKO_MCP_INTROSPECTION_URL", "").strip() or None
        )
        mcp_introspection_client_id = (
            os.environ.get("OTAKUNEKO_MCP_INTROSPECTION_CLIENT_ID", "").strip() or None
        )
        mcp_introspection_client_secret = (
            os.environ.get("OTAKUNEKO_MCP_INTROSPECTION_CLIENT_SECRET") or None
        )
        # The OAuth introspection credentials are optional (a deployment that only
        # trusts short-lived internal tokens does not need them), but they are a
        # single unit: a partial configuration would silently accept unverified
        # callers, so it is rejected. The issuer is public and may stand alone.
        introspection_values = (
            mcp_introspection_url,
            mcp_introspection_client_id,
            mcp_introspection_client_secret,
        )
        if any(introspection_values) and not all(introspection_values):
            raise ValueError(
                "MCP OAuth issuer and introspection credentials must be configured together"
            )
        if all(introspection_values) and mcp_issuer_url is None:
            raise ValueError(
                "MCP OAuth issuer and introspection credentials must be configured together"
            )
        for oauth2_name, oauth2_value in (
            ("OTAKUNEKO_MCP_ISSUER_URL", mcp_issuer_url),
            ("OTAKUNEKO_MCP_INTROSPECTION_URL", mcp_introspection_url),
        ):
            if oauth2_value is None:
                continue
            parsed_oauth2 = urlsplit(oauth2_value)
            oauth2_loopback = parsed_oauth2.hostname in {"127.0.0.1", "localhost", "::1"}
            if (
                parsed_oauth2.scheme not in {"http", "https"}
                or not parsed_oauth2.hostname
                or parsed_oauth2.username is not None
                or parsed_oauth2.password is not None
                or parsed_oauth2.fragment
            ):
                raise ValueError(f"{oauth2_name} must be a valid HTTP(S) URL")
            if parsed_oauth2.scheme != "https" and not oauth2_loopback:
                raise ValueError(f"{oauth2_name} must use HTTPS outside loopback")
        raw_mcp_servers_file = os.environ.get("OTAKUNEKO_MCP_SERVERS_FILE", "").strip()
        mcp_servers_file = Path(raw_mcp_servers_file) if raw_mcp_servers_file else None
        if mcp_servers_file is not None and not mcp_servers_file.is_file():
            raise ValueError("OTAKUNEKO_MCP_SERVERS_FILE must point to an existing file")
        agent_environment = os.environ.get("OTAKUNEKO_AGENT_ENV", "production").strip()
        if agent_environment not in {"production", "development", "test"}:
            raise ValueError("OTAKUNEKO_AGENT_ENV must be production, development or test")
        agent_budget_mode = os.environ.get(
            "OTAKUNEKO_AGENT_BUDGET_MODE", "bounded" if server_mode else "unbounded"
        ).strip()
        if agent_budget_mode not in {"bounded", "unbounded"}:
            raise ValueError("OTAKUNEKO_AGENT_BUDGET_MODE must be bounded or unbounded")
        # Deployment switch for the interactive GenUI output contract (ADR-0048/ADR-0049)
        # plus independent v3 kill-switch (ADR-0052 / OQ-2).
        # Default on: capability-negotiating clients only; a Run opts in explicitly.
        genui_enabled = os.environ.get("OTAKUNEKO_GENUI_ENABLED", "1").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        genui_v3_enabled = genui_enabled and (
            os.environ.get("OTAKUNEKO_GENUI_V3_ENABLED", "1").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        http_tls_certfile = Path(raw_cert) if raw_cert else None
        http_tls_keyfile = Path(raw_key) if raw_key else None
        oauth_client_id = os.environ.get("OTAKUNEKO_BANGUMI_CLIENT_ID") or None
        oauth_client_secret = os.environ.get("OTAKUNEKO_BANGUMI_CLIENT_SECRET") or None
        oauth_redirect_uri = os.environ.get("OTAKUNEKO_BANGUMI_REDIRECT_URI") or None
        oauth_values = (oauth_client_id, oauth_client_secret, oauth_redirect_uri)
        if any(oauth_values) and not all(oauth_values):
            raise ValueError("Bangumi OAuth client ID, secret and redirect URI must be configured")
        if oauth_redirect_uri:
            parsed_redirect = urlsplit(oauth_redirect_uri)
            loopback = parsed_redirect.hostname in {"127.0.0.1", "localhost", "::1"}
            if (
                parsed_redirect.scheme != "https"
                and not (parsed_redirect.scheme == "http" and loopback)
            ) or (
                not parsed_redirect.hostname or parsed_redirect.username or parsed_redirect.password
            ):
                raise ValueError("Bangumi OAuth redirect URI must use HTTPS or loopback HTTP")
        raw_archive_url = os.environ.get("OTAKUNEKO_CATALOG_ARCHIVE_URL", "").strip() or None
        if raw_archive_url is not None:
            parsed_archive = urlsplit(raw_archive_url)
            if parsed_archive.scheme != "https" or not parsed_archive.hostname:
                raise ValueError("OTAKUNEKO_CATALOG_ARCHIVE_URL must be an HTTPS URL")
        raw_archive_root = os.environ.get("OTAKUNEKO_CATALOG_ARCHIVE_DATA_ROOT", "").strip()
        raw_archive_hosts = os.environ.get("OTAKUNEKO_CATALOG_ARCHIVE_TRUSTED_HOSTS", "")
        archive_hosts = (
            frozenset(item.strip().lower() for item in raw_archive_hosts.split(",") if item.strip())
            if raw_archive_hosts.strip()
            else DEFAULT_ARCHIVE_TRUSTED_HOSTS
        )
        tmdb_read_allowed = os.environ.get("OTAKUNEKO_TMDB_READ_ALLOWED", "false").lower() == "true"
        tmdb_read_access_token = (
            os.environ.get("OTAKUNEKO_TMDB_READ_ACCESS_TOKEN", "").strip() or None
        )
        tmdb_agent_allowed = (
            os.environ.get("OTAKUNEKO_TMDB_AGENT_ALLOWED", "false").lower() == "true"
        )
        if tmdb_agent_allowed and not tmdb_read_allowed:
            raise ValueError("OTAKUNEKO_TMDB_AGENT_ALLOWED requires OTAKUNEKO_TMDB_READ_ALLOWED")
        web_retrieval_allowed = (
            os.environ.get("OTAKUNEKO_WEB_RETRIEVAL_ALLOWED", "true").lower() == "true"
        )
        web_retrieval_principals = frozenset(
            item.strip()
            for item in os.environ.get("OTAKUNEKO_WEB_RETRIEVAL_PRINCIPALS", "").split(",")
            if item.strip()
        )
        try:
            web_retrieval_max_calls_per_run = int(
                os.environ.get("OTAKUNEKO_WEB_RETRIEVAL_MAX_CALLS_PER_RUN", "5")
            )
        except ValueError as error:
            raise ValueError(
                "OTAKUNEKO_WEB_RETRIEVAL_MAX_CALLS_PER_RUN must be an integer"
            ) from error
        # 8 is the frozen contract cap (MAX_RUN_EXTERNAL_CALLS); a deployment may
        # only choose a tighter budget below it.
        if not 1 <= web_retrieval_max_calls_per_run <= 8:
            raise ValueError("OTAKUNEKO_WEB_RETRIEVAL_MAX_CALLS_PER_RUN must be from 1 to 8")
        web_retrieval_billed_principal = (
            os.environ.get("OTAKUNEKO_WEB_RETRIEVAL_BILLED_PRINCIPAL", "").strip()
            or "deployment_owner"
        )
        web_retrieval_estimated_unit_price = (
            os.environ.get("OTAKUNEKO_WEB_RETRIEVAL_ESTIMATED_UNIT_PRICE", "").strip() or None
        )
        if backend == "sqlite":
            raw_path = os.environ.get("OTAKUNEKO_SQLITE_PATH")
            if not raw_path:
                raise ValueError("OTAKUNEKO_SQLITE_PATH must be explicitly configured")
            agent_data_dir = (
                Path(raw_agent_data_dir)
                if raw_agent_data_dir
                else Path(raw_path).parent / "browser-agent"
            )
            attachment_data_dir = (
                Path(raw_attachment_data_dir)
                if raw_attachment_data_dir
                else agent_data_dir / "attachments"
            )
            return cls(
                "sqlite",
                Path(raw_path),
                None,
                setup_secret,
                issuers,
                registration,
                system_principals,
                oauth_client_id,
                oauth_client_secret,
                oauth_redirect_uri,
                http_host,
                http_port,
                http_tls_certfile,
                http_tls_keyfile,
                bangumi_enabled,
                http_cursor_secret,
                public_origin,
                frontend_proxy_secret,
                allow_local_auth_via_proxy,
                agent_data_dir,
                agent_model_endpoints,
                raw_mcp_internal_url or None,
                mcp_internal_secret,
                mcp_bangumi_url=raw_mcp_bangumi_url or None,
                mcp_personal_url=raw_mcp_personal_url or None,
                mcp_servers_file=mcp_servers_file,
                catalog_archive_data_root=(
                    Path(raw_archive_root)
                    if raw_archive_root
                    else Path(raw_path).parent / "catalog-archive"
                ),
                catalog_archive_url=raw_archive_url,
                catalog_archive_trusted_hosts=archive_hosts,
                agent_environment=agent_environment,
                agent_budget_mode=agent_budget_mode,
                genui_enabled=genui_enabled,
                genui_v3_enabled=genui_v3_enabled,
                mcp_issuer_url=mcp_issuer_url,
                mcp_introspection_url=mcp_introspection_url,
                mcp_introspection_client_id=mcp_introspection_client_id,
                mcp_introspection_client_secret=mcp_introspection_client_secret,
                attachment_data_dir=attachment_data_dir,
                attachment_max_bytes=attachment_max_bytes,
                attachment_quota_bytes=attachment_quota_bytes,
                tmdb_read_allowed=tmdb_read_allowed,
                tmdb_read_access_token=tmdb_read_access_token,
                tmdb_agent_allowed=tmdb_agent_allowed,
                mcp_tmdb_url=raw_mcp_tmdb_url or None,
                web_retrieval_allowed=web_retrieval_allowed,
                web_retrieval_principals=web_retrieval_principals,
                web_retrieval_max_calls_per_run=web_retrieval_max_calls_per_run,
                web_retrieval_billed_principal=web_retrieval_billed_principal,
                web_retrieval_estimated_unit_price=web_retrieval_estimated_unit_price,
                deployment_mode=deployment_literal,
                reverse_proxy_secret=reverse_proxy_secret,
                pg_business_pool_min=pg_business_pool_min,
                pg_business_pool_max=pg_business_pool_max,
                pg_harness_pool_min=pg_harness_pool_min,
                pg_harness_pool_max=pg_harness_pool_max,
                pg_pool_timeout_seconds=pg_pool_timeout_seconds,
                pg_statement_timeout_ms=pg_statement_timeout_ms,
                pg_idle_transaction_timeout_ms=pg_idle_transaction_timeout_ms,
                harness_db_backend=harness_backend_literal,
                harness_postgres_dsn=harness_postgres_dsn,
                mcp_dynamic_registration_enabled=mcp_dynamic_registration_enabled,
                personal_background_learning_enabled=personal_background_learning_enabled,
                conversation_retention_days=conversation_retention_days,
                max_concurrent_runs_per_user=max_concurrent_runs_per_user,
                max_concurrent_runs_global=max_concurrent_runs_global,
                rate_limits_enabled=rate_limits_enabled,
                attachment_global_quota_bytes=attachment_global_quota_bytes,
                debug_capture_allowed=(not server_mode) or cloud_preview_enabled,
                trial_enabled=trial_enabled,
                trial_profiles_json=trial_profiles_json,
                invite_token_secret=invite_token_secret,
                trial_disconnect_grace_seconds=trial_disconnect_grace_seconds,
                trial_max_codes_per_user=trial_max_codes_per_user,
                trial_model_api_key=trial_model_api_key,
                cloud_preview_enabled=cloud_preview_enabled,
                legal_terms_version=legal_terms_version,
                legal_privacy_version=legal_privacy_version,
                legal_operator_name=legal_operator_name,
                legal_contact_email=legal_contact_email,
            )
        dsn = os.environ.get("OTAKUNEKO_POSTGRES_DSN")
        if not dsn:
            raise ValueError("OTAKUNEKO_POSTGRES_DSN must be explicitly configured")
        configured_agent_data_dir = Path(raw_agent_data_dir) if raw_agent_data_dir else None
        configured_attachment_data_dir = (
            Path(raw_attachment_data_dir)
            if raw_attachment_data_dir
            else (
                configured_agent_data_dir / "attachments"
                if configured_agent_data_dir is not None
                else None
            )
        )
        return cls(
            "postgresql",
            None,
            dsn,
            setup_secret,
            issuers,
            registration,
            system_principals,
            oauth_client_id,
            oauth_client_secret,
            oauth_redirect_uri,
            http_host,
            http_port,
            http_tls_certfile,
            http_tls_keyfile,
            bangumi_enabled,
            http_cursor_secret,
            public_origin,
            frontend_proxy_secret,
            allow_local_auth_via_proxy,
            configured_agent_data_dir,
            agent_model_endpoints,
            raw_mcp_internal_url or None,
            mcp_internal_secret,
            mcp_bangumi_url=raw_mcp_bangumi_url or None,
            mcp_personal_url=raw_mcp_personal_url or None,
            mcp_servers_file=mcp_servers_file,
            catalog_archive_data_root=Path(raw_archive_root) if raw_archive_root else None,
            catalog_archive_url=raw_archive_url,
            catalog_archive_trusted_hosts=archive_hosts,
            agent_environment=agent_environment,
            agent_budget_mode=agent_budget_mode,
            genui_enabled=genui_enabled,
            genui_v3_enabled=genui_v3_enabled,
            mcp_issuer_url=mcp_issuer_url,
            mcp_introspection_url=mcp_introspection_url,
            mcp_introspection_client_id=mcp_introspection_client_id,
            mcp_introspection_client_secret=mcp_introspection_client_secret,
            attachment_data_dir=configured_attachment_data_dir,
            attachment_max_bytes=attachment_max_bytes,
            attachment_quota_bytes=attachment_quota_bytes,
            tmdb_read_allowed=tmdb_read_allowed,
            tmdb_read_access_token=tmdb_read_access_token,
            tmdb_agent_allowed=tmdb_agent_allowed,
            mcp_tmdb_url=raw_mcp_tmdb_url or None,
            web_retrieval_allowed=web_retrieval_allowed,
            web_retrieval_principals=web_retrieval_principals,
            web_retrieval_max_calls_per_run=web_retrieval_max_calls_per_run,
            web_retrieval_billed_principal=web_retrieval_billed_principal,
            web_retrieval_estimated_unit_price=web_retrieval_estimated_unit_price,
            deployment_mode=deployment_literal,
            reverse_proxy_secret=reverse_proxy_secret,
            pg_business_pool_min=pg_business_pool_min,
            pg_business_pool_max=pg_business_pool_max,
            pg_harness_pool_min=pg_harness_pool_min,
            pg_harness_pool_max=pg_harness_pool_max,
            pg_pool_timeout_seconds=pg_pool_timeout_seconds,
            pg_statement_timeout_ms=pg_statement_timeout_ms,
            pg_idle_transaction_timeout_ms=pg_idle_transaction_timeout_ms,
            harness_db_backend=harness_backend_literal,
            harness_postgres_dsn=harness_postgres_dsn,
            mcp_dynamic_registration_enabled=mcp_dynamic_registration_enabled,
            personal_background_learning_enabled=personal_background_learning_enabled,
            conversation_retention_days=conversation_retention_days,
            max_concurrent_runs_per_user=max_concurrent_runs_per_user,
            max_concurrent_runs_global=max_concurrent_runs_global,
            rate_limits_enabled=rate_limits_enabled,
            attachment_global_quota_bytes=attachment_global_quota_bytes,
            debug_capture_allowed=(not server_mode) or cloud_preview_enabled,
            trial_enabled=trial_enabled,
            trial_profiles_json=trial_profiles_json,
            invite_token_secret=invite_token_secret,
            trial_disconnect_grace_seconds=trial_disconnect_grace_seconds,
            trial_max_codes_per_user=trial_max_codes_per_user,
            trial_model_api_key=trial_model_api_key,
            cloud_preview_enabled=cloud_preview_enabled,
            legal_terms_version=legal_terms_version,
            legal_privacy_version=legal_privacy_version,
            legal_operator_name=legal_operator_name,
            legal_contact_email=legal_contact_email,
        )
