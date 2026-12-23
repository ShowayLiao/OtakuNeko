from __future__ import annotations

import asyncio
import ipaddress
import json
import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import httpx
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, Icon, InputRequiredResult, Tool
from pydantic import AnyHttpUrl, TypeAdapter
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from otakuneko_backend.composition import (
    BackendServices,
    PersonalServiceDependencies,
    apply_personal_dependencies,
    build_services,
)
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.internal_api import (
    collection_sync_plan_payload,
    collection_sync_result_payload,
    internal_api_audience,
    internal_api_base_url_from_env,
)
from otakuneko_backend.mcp.bangumi_tools import (
    BangumiReads,
    LocalBangumiReads,
    register_bangumi_tools,
)
from otakuneko_backend.mcp.business_client import (
    BANGUMI_MCP_SERVICE_ID,
    MEDIA_MCP_SERVICE_ID,
    TMDB_MCP_SERVICE_ID,
    BusinessApiClient,
    RemoteBangumiReads,
    RemoteCalendarWrites,
    RemoteLibrarySync,
    RemoteLibraryWrites,
    RemoteMediaReads,
    RemoteTmdbReads,
)
from otakuneko_backend.mcp.catalog import LocalMediaReads, MediaReads
from otakuneko_backend.mcp.descriptor import (
    BANGUMI_MCP_DESCRIPTION,
    BANGUMI_MCP_ICON,
    BANGUMI_MCP_NAME,
    BANGUMI_MCP_TITLE,
    BANGUMI_MCP_VERSION,
    MEDIA_MCP_DESCRIPTION,
    MEDIA_MCP_ICON,
    MEDIA_MCP_NAME,
    MEDIA_MCP_TITLE,
    MEDIA_MCP_VERSION,
    MEDIA_PROVIDERS_URI,
    PAGE_MANIFEST_URI,
    TMDB_MCP_DESCRIPTION,
    TMDB_MCP_ICON,
    TMDB_MCP_NAME,
    TMDB_MCP_TITLE,
    TMDB_MCP_VERSION,
    media_mcp_manifest,
)
from otakuneko_backend.mcp.identity import (
    MCP_ACCESS_SCOPE,
    SYNC_APPLY_SCOPE,
    SYNC_PREVIEW_SCOPE,
    SYNC_SCOPE_GRANTS,
    WRITE_SCOPE_GRANTS,
    MCPIdentityMapper,
    OAuthIntrospectionConfig,
    OAuthIntrospectionTokenVerifier,
)
from otakuneko_backend.mcp.internal_identity import (
    CompositeTokenVerifier,
    InternalHarnessTokenVerifier,
    require_internal_secret,
)
from otakuneko_backend.mcp.personal_goals import register_personal_goal_tools
from otakuneko_backend.mcp.personal_memory import register_personal_memory_tools
from otakuneko_backend.mcp.sync_tools import LibrarySync, register_sync_tools
from otakuneko_backend.mcp.tmdb_tools import (
    LocalTmdbReads,
    TmdbReads,
    register_tmdb_tools,
)
from otakuneko_backend.mcp.tool_results import error_tool_result
from otakuneko_backend.mcp.tools import MCPBusinessToolFailure, register_read_tools
from otakuneko_backend.mcp.write_tools import (
    CalendarWrites,
    LibraryWrites,
    register_calendar_write_tools,
    register_write_tools,
)
from otakuneko_services.calendar import CalendarService, MediaPlanService
from otakuneko_services.collection_sync import CollectionSyncService
from otakuneko_services.contracts import (
    CALENDAR_EVENT_WRITE_SCOPE,
    LIBRARY_COLLECT_SCOPE,
    LIBRARY_ITEM_WRITE_SCOPE,
    PLAN_WRITE_SCOPE,
    PROGRESS_RECORD_WRITE_SCOPE,
)
from otakuneko_services.identity import IdentityService
from otakuneko_services.library import LibraryService
from otakuneko_services.local_writes import (
    add_library_item,
    cancel_calendar_event,
    collect_library_item,
    create_calendar_event,
    create_media_plan,
    delete_episodic_progress,
    delete_media_plan,
    record_episodic_progress,
    remove_library_item,
    set_progress_units,
    update_calendar_event,
    update_library_item,
    update_media_plan,
)
from otakuneko_services.media_collection import MediaCollectionService
from otakuneko_services.media_reads import MediaReadService
from otakuneko_services.progress import ProgressService


@dataclass(frozen=True, slots=True)
class MCPHTTPSettings:
    issuer_url: str
    resource_server_url: str
    host: str = "127.0.0.1"
    port: int = 8001
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    tls_certfile: str | None = None
    tls_keyfile: str | None = None
    catalog: str = "business"
    internal_secret: str | None = field(default=None, repr=False)
    allow_internal_http: bool = False

    def __post_init__(self) -> None:
        _validate_auth_url(self.issuer_url, "issuer_url")
        if self.catalog not in {"business", "personal", "bangumi", "tmdb"}:
            raise ValueError("MCP catalog must be 'business', 'personal', 'bangumi' or 'tmdb'")
        if self.internal_secret is not None:
            require_internal_secret(self.internal_secret)
        parsed = urlsplit(self.resource_server_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or not parsed.path.endswith("/mcp")
        ):
            raise ValueError("resource_server_url must be an HTTP(S) MCP endpoint ending in /mcp")
        if (
            parsed.scheme != "https"
            and not _loopback(parsed.hostname)
            and not self.allow_internal_http
        ):
            raise ValueError("non-loopback MCP endpoints require HTTPS")
        if (
            not _loopback(self.host)
            and (parsed.scheme != "https" or not self.tls_certfile or not self.tls_keyfile)
            and not self.allow_internal_http
        ):
            raise ValueError("non-loopback MCP binds require HTTPS and a TLS certificate/key")
        if (self.tls_certfile is None) != (self.tls_keyfile is None):
            raise ValueError("MCP TLS certificate and key must be configured together")
        if not 1 <= self.port <= 65535:
            raise ValueError("MCP port must be between 1 and 65535")

    @classmethod
    def from_env(cls) -> MCPHTTPSettings:
        issuer = os.environ.get("OTAKUNEKO_MCP_ISSUER_URL", "").strip()
        resource = os.environ.get("OTAKUNEKO_MCP_RESOURCE_URL", "").strip()
        host = os.environ.get("OTAKUNEKO_MCP_HOST", "127.0.0.1").strip()
        try:
            port = int(os.environ.get("OTAKUNEKO_MCP_PORT", "8001"))
        except ValueError as exc:
            raise ValueError("OTAKUNEKO_MCP_PORT must be an integer") from exc
        allowed_hosts = tuple(
            value.strip()
            for value in os.environ.get("OTAKUNEKO_MCP_ALLOWED_HOSTS", "").split(",")
            if value.strip()
        )
        allowed_origins = tuple(
            value.strip()
            for value in os.environ.get("OTAKUNEKO_MCP_ALLOWED_ORIGINS", "").split(",")
            if value.strip()
        )
        certfile = os.environ.get("OTAKUNEKO_MCP_TLS_CERTFILE", "").strip() or None
        keyfile = os.environ.get("OTAKUNEKO_MCP_TLS_KEYFILE", "").strip() or None
        catalog = os.environ.get("OTAKUNEKO_MCP_CATALOG", "business").strip().lower()
        internal_secret = os.environ.get("OTAKUNEKO_MCP_INTERNAL_SECRET") or None
        if not issuer or not resource or not host:
            raise ValueError("MCP issuer, resource URL and bind host must be configured")
        _validate_auth_url(issuer, "OTAKUNEKO_MCP_ISSUER_URL")
        return cls(
            issuer_url=issuer,
            resource_server_url=resource,
            catalog=catalog,
            host=host,
            port=port,
            allowed_hosts=allowed_hosts,
            allowed_origins=allowed_origins,
            tls_certfile=certfile,
            tls_keyfile=keyfile,
            internal_secret=internal_secret,
            allow_internal_http=_cloud_internal_http_allowed(),
        )

    def transport_security(self) -> TransportSecuritySettings:
        parts = urlsplit(self.resource_server_url)
        origin = f"{parts.scheme}://{parts.netloc}"
        return TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(self.allowed_hosts or (parts.netloc,)),
            allowed_origins=list(self.allowed_origins or (origin,)),
        )


def _cloud_internal_http_allowed() -> bool:
    """Only an explicit Cloud multi-user deployment may use private-network HTTP."""

    return os.environ.get(
        "OTAKUNEKO_DEPLOYMENT_MODE", ""
    ).strip() == "server_multi_user" and os.environ.get(
        "OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP", ""
    ).strip().lower() in {"1", "true", "yes", "on"}


class SafeMCPServer(MCPServer):
    async def list_tools(self) -> list[Tool]:
        tools = await super().list_tools()
        for tool in tools:
            tool.input_schema = {**tool.input_schema, "additionalProperties": False}
        return tools

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, object],
        context: Context | None = None,
    ) -> CallToolResult | InputRequiredResult:
        try:
            tool = next((item for item in await self.list_tools() if item.name == name), None)
            if tool is not None:
                schema = tool.input_schema
                properties = schema.get("properties", {})
                if not isinstance(properties, dict) or set(arguments) - set(properties):
                    return error_tool_result("invalid_arguments")
            return await super().call_tool(name, arguments, context)
        except MCPBusinessToolFailure as exc:
            return error_tool_result(exc.code)
        except UnexpectedToolError:
            return error_tool_result("internal_error")
        except ToolError as exc:
            cause = exc.__cause__
            while cause is not None:
                if isinstance(cause, MCPBusinessToolFailure):
                    return error_tool_result(cause.code)
                cause = cause.__cause__
            return error_tool_result("invalid_arguments")
        except Exception:
            return error_tool_result("internal_error")


def _register_business_resources(server: MCPServer, reads: MediaReads) -> None:
    """Advertise OtakuNeko's page extension resources (OtakuNeko-specific protocol)."""

    @server.resource(
        PAGE_MANIFEST_URI,
        name="otakuneko-ui-manifest",
        title="OtakuNeko 页面扩展",
        description="OtakuNeko page extension manifest.",
        mime_type="application/json",
    )
    def ui_manifest() -> str:
        return json.dumps(media_mcp_manifest(), ensure_ascii=False)

    @server.resource(
        MEDIA_PROVIDERS_URI,
        name="otakuneko-media-providers",
        title="媒体数据源",
        description="Registered deployment media sources and their current state.",
        mime_type="application/json",
    )
    async def media_providers() -> str:
        payload = await reads.providers_payload(get_access_token())
        return json.dumps(payload, ensure_ascii=False)


class LocalLibrarySync:
    """In-process Library sync adapter for hosts that already own the services."""

    def __init__(self, service: CollectionSyncService, identity: IdentityService) -> None:
        self._service = service
        self._identity = MCPIdentityMapper(identity)

    async def create_plan(self, token: Any, *, request_key: str) -> dict[str, Any]:
        context = self._identity.context_for(
            token, scope_grants={SYNC_PREVIEW_SCOPE: SYNC_SCOPE_GRANTS[SYNC_PREVIEW_SCOPE]}
        )
        plan = await self._service.create_import_plan(
            context, request_key=request_key, provider="bangumi"
        )
        return collection_sync_plan_payload(plan)

    async def apply_plan(
        self,
        token: Any,
        *,
        preview_id: str,
        plan_digest: str,
        request_key: str,
    ) -> dict[str, Any]:
        context = self._identity.context_for(
            token, scope_grants={SYNC_APPLY_SCOPE: SYNC_SCOPE_GRANTS[SYNC_APPLY_SCOPE]}
        )
        result = await self._service.apply_import_plan(
            context,
            preview_id=preview_id,
            plan_digest=plan_digest,
            request_key=request_key,
        )
        return collection_sync_result_payload(result)


class LocalLibraryWrites:
    """In-process controlled local-write adapter for hosts that own the services."""

    def __init__(
        self,
        library: LibraryService,
        progress: ProgressService,
        identity: IdentityService,
        media_collection: MediaCollectionService,
    ) -> None:
        self._library = library
        self._progress = progress
        self._identity = MCPIdentityMapper(identity)
        self._collection = media_collection

    def _context(self, token: Any, scope: str) -> Any:
        return self._identity.context_for(token, scope_grants={scope: WRITE_SCOPE_GRANTS[scope]})

    async def add(
        self,
        token: Any,
        *,
        media_id: str,
        status: str,
        rating: int | None,
        notes: str | None,
        tags: list[str] | None,
        request_key: str,
    ) -> dict[str, Any]:
        return await add_library_item(
            self._library,
            self._context(token, LIBRARY_ITEM_WRITE_SCOPE),
            media_id=media_id,
            status=status,
            rating=rating,
            notes=notes,
            tags=tags,
            request_key=request_key,
        )

    async def collect(
        self,
        token: Any,
        *,
        provider: str,
        entity_type: str,
        external_id: str,
        status: str,
        rating: int | None,
        notes: str | None,
        tags: list[str] | None,
        request_key: str,
    ) -> dict[str, Any]:
        return await collect_library_item(
            self._collection,
            self._context(token, LIBRARY_COLLECT_SCOPE),
            provider=provider,
            entity_type=entity_type,
            external_id=external_id,
            status=status,
            rating=rating,
            notes=notes,
            tags=tags,
            request_key=request_key,
        )

    async def update(
        self,
        token: Any,
        *,
        media_id: str,
        status: str | None,
        rating: int | None,
        notes: str | None,
        tags: list[str] | None,
        custom_title: str | None,
        pinned: bool | None,
        request_key: str,
    ) -> dict[str, Any]:
        patch: dict[str, Any] = {}
        if status is not None:
            patch["status"] = status
        if rating is not None:
            patch["rating"] = rating
        if notes is not None:
            patch["notes"] = notes
        if tags is not None:
            patch["tags"] = tags
        if custom_title is not None:
            patch["custom_title"] = custom_title
        if pinned is not None:
            patch["pinned"] = pinned
        return await update_library_item(
            self._library,
            self._context(token, LIBRARY_ITEM_WRITE_SCOPE),
            media_id=media_id,
            patch=patch,
            request_key=request_key,
        )

    async def remove(self, token: Any, *, media_id: str, request_key: str) -> dict[str, Any]:
        return await remove_library_item(
            self._library,
            self._context(token, LIBRARY_ITEM_WRITE_SCOPE),
            media_id=media_id,
            request_key=request_key,
        )

    async def record_progress(
        self,
        token: Any,
        *,
        media_id: str,
        watched_count: int,
        unit_kind: str,
        total_units: int | None,
        request_key: str,
    ) -> dict[str, Any]:
        return await record_episodic_progress(
            self._progress,
            self._context(token, PROGRESS_RECORD_WRITE_SCOPE),
            media_id=media_id,
            watched_count=watched_count,
            unit_kind=unit_kind,
            total_units=total_units,
            request_key=request_key,
        )

    async def set_unit_states(
        self,
        token: Any,
        *,
        media_id: str,
        unit_kind: str,
        units: list[dict[str, Any]],
        request_key: str,
    ) -> dict[str, Any]:
        return await set_progress_units(
            self._progress,
            self._context(token, PROGRESS_RECORD_WRITE_SCOPE),
            media_id=media_id,
            unit_kind=unit_kind,
            units=units,
            request_key=request_key,
        )

    async def delete_progress(
        self, token: Any, *, media_id: str, unit_kind: str, request_key: str
    ) -> dict[str, Any]:
        return await delete_episodic_progress(
            self._progress,
            self._context(token, PROGRESS_RECORD_WRITE_SCOPE),
            media_id=media_id,
            unit_kind=unit_kind,
            request_key=request_key,
        )


class LocalCalendarWrites:
    """In-process controlled local-write adapter for Media Plans and Calendar events."""

    def __init__(
        self,
        plans: MediaPlanService,
        calendar: CalendarService,
        identity: IdentityService,
    ) -> None:
        self._plans = plans
        self._calendar = calendar
        self._identity = MCPIdentityMapper(identity)

    def _context(self, token: Any, scope: str) -> Any:
        return self._identity.context_for(token, scope_grants={scope: WRITE_SCOPE_GRANTS[scope]})

    async def create_plan(
        self,
        token: Any,
        *,
        media_id: str,
        plan_kind: str,
        payload: dict[str, Any],
        request_key: str,
    ) -> dict[str, Any]:
        return await create_media_plan(
            self._plans,
            self._context(token, PLAN_WRITE_SCOPE),
            media_id=media_id,
            plan_kind=plan_kind,
            payload=payload,
            request_key=request_key,
        )

    async def update_plan(
        self,
        token: Any,
        *,
        plan_id: str,
        patch: dict[str, Any],
        request_key: str,
    ) -> dict[str, Any]:
        return await update_media_plan(
            self._plans,
            self._context(token, PLAN_WRITE_SCOPE),
            plan_id=plan_id,
            patch=patch,
            request_key=request_key,
        )

    async def delete_plan(self, token: Any, *, plan_id: str, request_key: str) -> dict[str, Any]:
        return await delete_media_plan(
            self._plans,
            self._context(token, PLAN_WRITE_SCOPE),
            plan_id=plan_id,
            request_key=request_key,
        )

    async def create_event(
        self,
        token: Any,
        *,
        title: str,
        starts_at: str,
        timezone: str,
        media_id: str | None,
        media_plan_id: str | None,
        ends_at: str | None,
        recurrence_rule: str | None,
        request_key: str,
    ) -> dict[str, Any]:
        return await create_calendar_event(
            self._calendar,
            self._context(token, CALENDAR_EVENT_WRITE_SCOPE),
            title=title,
            starts_at=starts_at,
            timezone=timezone,
            media_id=media_id,
            media_plan_id=media_plan_id,
            ends_at=ends_at,
            recurrence_rule=recurrence_rule,
            request_key=request_key,
        )

    async def update_event(
        self,
        token: Any,
        *,
        entry_id: str,
        patch: dict[str, Any],
        request_key: str,
    ) -> dict[str, Any]:
        return await update_calendar_event(
            self._calendar,
            self._context(token, CALENDAR_EVENT_WRITE_SCOPE),
            entry_id=entry_id,
            patch=patch,
            request_key=request_key,
        )

    async def cancel_event(self, token: Any, *, entry_id: str, request_key: str) -> dict[str, Any]:
        return await cancel_calendar_event(
            self._calendar,
            self._context(token, CALENDAR_EVENT_WRITE_SCOPE),
            entry_id=entry_id,
            request_key=request_key,
        )


def _local_reads(services: BackendServices) -> MediaReads:
    """In-process backend used by tests and by hosts that already own services."""

    return LocalMediaReads(
        MediaReadService(
            catalog=services.catalog,
            library=services.library,
            library_query=services.library_query,
            business_events=services.business_events,
            progress=services.progress,
        ),
        MCPIdentityMapper(services.identity),
        services.provider_manager,
    )


def create_mcp_app(
    services: BackendServices | None,
    settings: MCPHTTPSettings,
    token_verifier: TokenVerifier,
    *,
    personal_dependencies: PersonalServiceDependencies | None = None,
    reads: MediaReads | BangumiReads | None = None,
    sync: LibrarySync | None = None,
    writes: LibraryWrites | None = None,
    calendar_writes: CalendarWrites | None = None,
    tmdb_reads: TmdbReads | None = None,
) -> Starlette:
    auth = AuthSettings(
        issuer_url=TypeAdapter(AnyHttpUrl).validate_python(settings.issuer_url),
        resource_server_url=TypeAdapter(AnyHttpUrl).validate_python(settings.resource_server_url),
        required_scopes=[MCP_ACCESS_SCOPE],
        validate_token_resource=True,
    )
    is_personal = settings.catalog == "personal"
    is_bangumi = settings.catalog == "bangumi"
    is_tmdb = settings.catalog == "tmdb"
    if is_personal:
        if services is None:
            raise ValueError("personal MCP catalog requires composed business services")
        services = apply_personal_dependencies(services, personal_dependencies)
        server = SafeMCPServer(
            name="OtakuNeko Personal Memory",
            title="OtakuNeko Personal Memory",
            version="0.1.0",
            instructions="Authenticated read-only access to the caller's Personal memory.",
            token_verifier=token_verifier,
            auth=auth,
        )
        register_personal_memory_tools(server, services)
        register_personal_goal_tools(server, services)
    elif is_bangumi:
        bangumi_reads: BangumiReads
        if reads is None:
            if services is None:
                raise ValueError(
                    "Bangumi MCP catalog requires a Bangumi reads client or composed services"
                )
            bangumi_reads = LocalBangumiReads(
                services.bangumi, MCPIdentityMapper(services.identity)
            )
        else:
            bangumi_reads = cast("BangumiReads", reads)
        server = SafeMCPServer(
            name=BANGUMI_MCP_NAME,
            title=BANGUMI_MCP_TITLE,
            description=BANGUMI_MCP_DESCRIPTION,
            version=BANGUMI_MCP_VERSION,
            icons=[Icon(src=BANGUMI_MCP_ICON)],
            instructions=(
                "Use only explicitly selected Bangumi Sources. Bangumi API and community "
                "reads require the public Source; Archive queries are offline snapshots."
            ),
            token_verifier=token_verifier,
            auth=auth,
        )
        register_bangumi_tools(server, bangumi_reads)
    elif is_tmdb:
        tmdb_reads_client: TmdbReads
        if tmdb_reads is None:
            if services is None:
                raise ValueError(
                    "TMDB MCP catalog requires a TMDB reads client or composed services"
                )
            tmdb_service = getattr(services, "tmdb", None)
            if tmdb_service is None:
                raise ValueError("TMDB MCP catalog requires a composed TMDB service")
            tmdb_reads_client = LocalTmdbReads(tmdb_service, MCPIdentityMapper(services.identity))
        else:
            tmdb_reads_client = tmdb_reads
        server = SafeMCPServer(
            name=TMDB_MCP_NAME,
            title=TMDB_MCP_TITLE,
            description=TMDB_MCP_DESCRIPTION,
            version=TMDB_MCP_VERSION,
            icons=[Icon(src=TMDB_MCP_ICON)],
            instructions=(
                "Read-only access to external TMDB data through the OtakuNeko backend. "
                "TMDB results must never be used to write local state or grant permissions."
            ),
            token_verifier=token_verifier,
            auth=auth,
        )
        register_tmdb_tools(server, tmdb_reads_client)
    else:
        media_reads: MediaReads
        if reads is None:
            if services is None:
                raise ValueError(
                    "business MCP catalog requires a business reads client or composed services"
                )
            media_reads = _local_reads(services)
        else:
            media_reads = cast("MediaReads", reads)
        server = SafeMCPServer(
            name=MEDIA_MCP_NAME,
            title=MEDIA_MCP_TITLE,
            description=MEDIA_MCP_DESCRIPTION,
            version=MEDIA_MCP_VERSION,
            icons=[Icon(src=MEDIA_MCP_ICON)],
            instructions=(
                "Authenticated access to the OtakuNeko media catalog, Library, Media Plans "
                "and Calendar. Reads are available to every caller; local Library, Progress, "
                "Media Plan and Calendar writes require the caller's delegated write grant "
                "and may require user approval."
            ),
            token_verifier=token_verifier,
            auth=auth,
        )
        register_read_tools(server, media_reads)
        if sync is not None:
            register_sync_tools(server, sync)
        if writes is not None:
            register_write_tools(server, writes)
        if calendar_writes is not None:
            register_calendar_write_tools(server, calendar_writes)
        _register_business_resources(server, media_reads)
    parts = urlsplit(settings.resource_server_url)
    app = server.streamable_http_app(
        streamable_http_path=parts.path,
        json_response=True,
        transport_security=settings.transport_security(),
        host=settings.host,
        max_request_body_size=64 * 1024,
    )
    app.router.routes.insert(0, Route("/healthz", _tmdb_liveness if is_tmdb else _liveness))
    return app


async def _liveness(_request: Request) -> JSONResponse:
    """MCP protocol process liveness (business readiness is reported by the backend)."""

    return JSONResponse({"status": "ok", "service": "media-mcp"})


async def _tmdb_liveness(_request: Request) -> JSONResponse:
    """TMDB MCP protocol process liveness (TMDB readiness is reported by the backend)."""

    return JSONResponse({"status": "ok", "service": "tmdb-mcp"})


def _configure_mcp_app(
    settings: MCPHTTPSettings,
    resources: AsyncExitStack,
    *,
    services: BackendServices | None = None,
    personal_dependencies: PersonalServiceDependencies | None = None,
    reads: MediaReads | BangumiReads | None = None,
    tmdb_reads: TmdbReads | None = None,
) -> Starlette:
    """Compose the MCP catalog and register the clients it owns for shutdown.

    The Media MCP process is a protocol adapter, not a second business backend: for
    the media catalog it talks to the running business backend through the trusted
    internal API instead of composing ``BackendServices`` itself. Hosts that already
    own a composed service graph (tests, the embedded harness) may still inject
    ``services``/``reads``; the Personal catalog keeps its standalone composition
    until the Personal service is hosted by the business backend.
    """

    introspection_url = os.environ.get("OTAKUNEKO_MCP_INTROSPECTION_URL", "").strip()
    client_id = os.environ.get("OTAKUNEKO_MCP_INTROSPECTION_CLIENT_ID", "").strip()
    client_secret = os.environ.get("OTAKUNEKO_MCP_INTROSPECTION_CLIENT_SECRET", "")
    verifiers: list[TokenVerifier] = []
    if settings.internal_secret is not None:
        # The local Harness Host is trusted by its short-lived signed token, not by
        # loopback reachability; the verifier pins signature, audience and expiry.
        verifiers.append(
            InternalHarnessTokenVerifier(
                secret=settings.internal_secret,
                audience=settings.resource_server_url,
            )
        )
    if introspection_url or client_id or client_secret:
        if not introspection_url or not client_id or not client_secret:
            raise ValueError("MCP OAuth introspection endpoint credentials must be configured")
        _validate_auth_url(introspection_url, "OTAKUNEKO_MCP_INTROSPECTION_URL")
        verifier_config = OAuthIntrospectionConfig(
            issuer_url=settings.issuer_url,
            introspection_url=introspection_url,
            resource_server_url=settings.resource_server_url,
            client_id=client_id,
            client_secret=client_secret,
        )
        client = httpx.AsyncClient(timeout=httpx.Timeout(5.0), follow_redirects=False)
        resources.push_async_callback(client.aclose)
        verifiers.append(OAuthIntrospectionTokenVerifier(verifier_config, client))
    if not verifiers:
        raise ValueError(
            "MCP requires OAuth introspection credentials or OTAKUNEKO_MCP_INTERNAL_SECRET"
        )
    verifier: TokenVerifier = (
        verifiers[0] if len(verifiers) == 1 else CompositeTokenVerifier(verifiers)
    )
    business_client: BusinessApiClient | None = None
    if settings.catalog in {"business", "bangumi", "tmdb"}:
        if services is None and reads is None and tmdb_reads is None:
            # No database settings are read here: the sidecar only needs the
            # business HTTP endpoint. The business backend owns all runtime state.
            if settings.internal_secret is None:
                raise ValueError(
                    "the first-party MCP requires OTAKUNEKO_MCP_INTERNAL_URL and "
                    "OTAKUNEKO_MCP_INTERNAL_SECRET to reach the business backend"
                )
            business_client = BusinessApiClient(
                base_url=internal_api_base_url_from_env(),
                service_secret=settings.internal_secret,
                audience=internal_api_audience(),
                service_id={
                    "bangumi": BANGUMI_MCP_SERVICE_ID,
                    "tmdb": TMDB_MCP_SERVICE_ID,
                }.get(settings.catalog, MEDIA_MCP_SERVICE_ID),
            )
            resources.push_async_callback(business_client.aclose)
            if settings.catalog == "tmdb":
                tmdb_reads = cast("TmdbReads", RemoteTmdbReads(business_client))
            elif settings.catalog == "bangumi":
                reads = cast("MediaReads | BangumiReads", RemoteBangumiReads(business_client))
            else:
                reads = cast("MediaReads | BangumiReads", RemoteMediaReads(business_client))
    elif services is None:
        services = build_services(
            BackendConfig.from_env(personal_sidecar=settings.catalog == "personal")
        )
    library_sync: LibrarySync | None = None
    library_writes: LibraryWrites | None = None
    calendar_writes: CalendarWrites | None = None
    if settings.catalog == "business":
        if services is not None:
            library_sync = LocalLibrarySync(services.collection_sync, services.identity)
            library_writes = LocalLibraryWrites(
                services.library,
                services.progress,
                services.identity,
                media_collection=services.media_collection,
            )
            calendar_writes = LocalCalendarWrites(
                services.plans, services.calendar, services.identity
            )
        elif business_client is not None:
            library_sync = RemoteLibrarySync(business_client)
            library_writes = RemoteLibraryWrites(business_client)
            calendar_writes = RemoteCalendarWrites(business_client)
    app_kwargs: dict[str, Any] = {
        "personal_dependencies": personal_dependencies,
        "reads": reads,
        "sync": library_sync,
        "writes": library_writes,
        "calendar_writes": calendar_writes,
    }
    if tmdb_reads is not None:
        app_kwargs["tmdb_reads"] = tmdb_reads
    return create_mcp_app(services, settings, verifier, **app_kwargs)


def create_configured_mcp_app() -> Starlette:
    """Worker factory used by the local reloader."""
    resources = AsyncExitStack()
    app = _configure_mcp_app(MCPHTTPSettings.from_env(), resources)
    mcp_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[Any]:
        async with resources, mcp_lifespan(app) as state:
            yield state

    app.router.lifespan_context = lifespan
    return app


async def _serve(
    *,
    services: BackendServices | None = None,
    personal_dependencies: PersonalServiceDependencies | None = None,
    reads: MediaReads | BangumiReads | None = None,
    tmdb_reads: TmdbReads | None = None,
) -> None:
    settings = MCPHTTPSettings.from_env()
    async with AsyncExitStack() as resources:
        app = _configure_mcp_app(
            settings,
            resources,
            services=services,
            personal_dependencies=personal_dependencies,
            reads=reads,
            tmdb_reads=tmdb_reads,
        )
        server = UvicornServer(
            UvicornConfig(
                app,
                host=settings.host,
                port=settings.port,
                ssl_certfile=settings.tls_certfile,
                ssl_keyfile=settings.tls_keyfile,
                log_level="info",
            )
        )
        await server.serve()


def main() -> int:
    if os.environ.get("OTAKUNEKO_DEV_RELOAD") == "1":
        from otakuneko_backend.dev_reload import run_dev_reload

        settings = MCPHTTPSettings.from_env()
        run_dev_reload(
            UvicornConfig(
                "otakuneko_backend.mcp.server:create_configured_mcp_app",
                host=settings.host,
                port=settings.port,
                ssl_certfile=settings.tls_certfile,
                ssl_keyfile=settings.tls_keyfile,
                factory=True,
                workers=1,
                timeout_graceful_shutdown=5,
            ),
            Path(__file__).resolve().parents[2],
        )
    else:
        asyncio.run(_serve())
    return 0


def _validate_auth_url(value: str, name: str) -> None:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise ValueError(f"{name} must be a valid HTTP(S) URL")
    if parsed.scheme != "https" and not _loopback(parsed.hostname):
        raise ValueError(f"{name} must use HTTPS outside loopback")


def _loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


if __name__ == "__main__":
    raise SystemExit(main())
