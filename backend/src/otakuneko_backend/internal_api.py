"""Trusted internal business API for the Media MCP sidecar.

The business backend owns every piece of runtime business state (provider
registry, datasets, catalog, Library, accounts). The Media MCP process is an
independent protocol adapter, so in production it must not compose a second copy
of that state. Instead it forwards the caller's already verified token here and
this module re-verifies both identities before running the same business use
cases as the browser API:

* ``Authorization: Bearer <caller token>`` — the delegated principal (user or
  system) whose data the call may touch. The token must carry the Media MCP
  audience/scope; it is never trusted just because the request is loopback.
* ``X-Otakuneko-Service: <short-lived token>`` — the service identity (the Media
  MCP itself), proving the call comes from the trusted adapter rather than an
  arbitrary local process.

Responses use the same payload projections as the Media MCP wire contract
(:mod:`otakuneko_services.media_reads`), and controlled local writes reuse the
same use cases as the browser API. The only write routes are Library item,
Progress record, Media Plan and Calendar event writes; there is no route that
manages data sources, datasets or credentials.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from otakuneko_services.contracts import ServiceError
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
from otakuneko_services.media_reads import MediaReadService
from otakuneko_services.read_errors import safe_error_code

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from otakuneko_backend.composition import BackendServices
    from otakuneko_services.collection_sync import (
        CollectionSyncDifference,
        CollectionSyncPlan,
        CollectionSyncPlanItem,
        CollectionSyncResult,
    )
    from otakuneko_services.contracts import ServiceRequestContext

_MAX_MCP_ID_LENGTH = 128
_PLAN_SAMPLE_LIMIT = 10


def collection_sync_plan_payload(
    plan: CollectionSyncPlan, *, sample_limit: int = _PLAN_SAMPLE_LIMIT
) -> dict[str, Any]:
    """Project an import plan for the Media MCP wire contract.

    The plan can hold hundreds of entries, so only counts and a bounded sample of
    each section cross the MCP boundary; the browser API keeps the paged view.
    """

    return {
        "preview_id": plan.preview_id,
        "snapshot_id": plan.snapshot_id,
        "preview_digest": plan.preview_digest,
        "plan_digest": plan.plan_digest,
        "strategy": plan.strategy,
        "completeness": plan.completeness,
        "summary": {
            "importable_items": plan.summary.importable_items,
            "existing_items": plan.summary.existing_items,
            "manual_items": plan.summary.manual_items,
            "unchanged_fields": plan.summary.unchanged_fields,
        },
        "samples": {
            "importable": [_plan_item_payload(item) for item in plan.importable[:sample_limit]],
            "differences": [
                _plan_difference_payload(difference)
                for difference in plan.differences[:sample_limit]
            ],
            "manual": [_plan_item_payload(item) for item in plan.manual[:sample_limit]],
        },
    }


def collection_sync_result_payload(result: CollectionSyncResult) -> dict[str, Any]:
    return {
        "operation_id": result.operation_id,
        "preview_id": result.preview_id,
        "status": result.status,
        "imported_items": result.imported_items,
        "skipped_items": result.skipped_items,
        "failed_items": result.failed_items,
        "pending_items": result.pending_items,
        "total_items": result.total_items,
    }


def _plan_item_payload(item: CollectionSyncPlanItem) -> dict[str, Any]:
    return {
        "item_id": item.item_id,
        "snapshot_item_id": item.snapshot_item_id,
        "media_id": item.media_id,
        "title": item.title,
        "fields": list(item.fields),
        "reasons": list(item.reasons),
    }


def _plan_difference_payload(difference: CollectionSyncDifference) -> dict[str, Any]:
    return {
        "item_id": difference.item_id,
        "snapshot_item_id": difference.snapshot_item_id,
        "media_id": difference.media_id,
        "title": difference.title,
        "field": difference.field,
        "classification": difference.classification,
        "local_value": difference.local_value,
        "remote_value": difference.remote_value,
    }


INTERNAL_API_PREFIX = "/internal/v1"
INTERNAL_API_AUDIENCE = "otakuneko-internal-api"
SERVICE_IDENTITY_HEADER = "x-otakuneko-service"
MAX_REQUEST_BODY_BYTES = 64 * 1024
MEDIA_ID_MAX_LENGTH = 128
CURSOR_MAX_LENGTH = 512

_STATUS_BY_CODE = {
    "authentication_required": 401,
    "permission_denied": 403,
    "reauth_required": 403,
    "not_found": 404,
    "invalid_arguments": 400,
    "unsupported": 400,
    "conflict": 409,
    "account_not_connected": 409,
    "binding_ambiguous": 409,
    "result_too_large": 413,
    "upstream_unavailable": 503,
    "source_disabled": 503,
    "source_needs_configuration": 503,
    "source_deployment_locked": 503,
    "rate_limited": 429,
    "upstream_timeout": 504,
}


def _internal_origin(config: Any) -> str:
    scheme = "https" if config.http_tls_certfile is not None else "http"
    host = str(config.http_host)
    if host.lower() in {"0.0.0.0", "::"}:
        host = "127.0.0.1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{scheme}://{host}:{int(config.http_port)}"


def internal_api_base_url(config: Any) -> str:
    """Loopback-reachable base URL of the trusted internal business API."""

    host = str(config.http_host)
    loopback_target = host.lower() in {"0.0.0.0", "::", "127.0.0.1", "::1", "localhost"}
    if config.http_tls_certfile is None and not loopback_target:
        raise ValueError("internal business API must use HTTPS outside loopback")
    return f"{_internal_origin(config)}{INTERNAL_API_PREFIX}"


_DEFAULT_HTTP_HOST = "127.0.0.1"
_DEFAULT_HTTP_PORT = 18000
_LOOPBACK_HOSTS = frozenset({"0.0.0.0", "::", "127.0.0.1", "::1", "localhost"})


def internal_api_base_url_from_env() -> str:
    """Loopback base URL of the business backend, read without a database config.

    The Media MCP process is a protocol adapter: it needs the business HTTP
    endpoint, not the business database settings. Reading only the HTTP
    deployment variables keeps the sidecar runnable without a DB configuration.
    """

    host = os.environ.get("OTAKUNEKO_HTTP_HOST", _DEFAULT_HTTP_HOST).strip() or _DEFAULT_HTTP_HOST
    raw_port = os.environ.get("OTAKUNEKO_HTTP_PORT", str(_DEFAULT_HTTP_PORT)).strip()
    try:
        port = int(raw_port)
    except ValueError:
        raise ValueError("OTAKUNEKO_HTTP_PORT must be an integer from 1 to 65535") from None
    if not 1 <= port <= 65535:
        raise ValueError("OTAKUNEKO_HTTP_PORT must be an integer from 1 to 65535")
    tls_certfile = os.environ.get("OTAKUNEKO_HTTP_TLS_CERTFILE", "").strip() or None
    cloud_internal_http = os.environ.get(
        "OTAKUNEKO_DEPLOYMENT_MODE", ""
    ).strip() == "server_multi_user" and os.environ.get(
        "OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP", ""
    ).strip().lower() in {"1", "true", "yes", "on"}
    if tls_certfile is None and host.lower() not in _LOOPBACK_HOSTS and not cloud_internal_http:
        raise ValueError("internal business API must use HTTPS outside loopback")
    bound = "127.0.0.1" if host.lower() in {"0.0.0.0", "::"} else host
    if ":" in bound and not bound.startswith("["):
        bound = f"[{bound}]"
    scheme = "https" if tls_certfile is not None else "http"
    return f"{scheme}://{bound}:{port}{INTERNAL_API_PREFIX}"


def internal_api_audience() -> str:
    """Token audience for calls into the internal business API.

    A logical audience (not host/port) so both processes agree even when the
    backend binds ``0.0.0.0`` while the sidecar dials ``127.0.0.1``.
    """

    return INTERNAL_API_AUDIENCE


def _json(payload: dict[str, Any], *, status_code: int = 200) -> Response:
    return JSONResponse(
        payload,
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


def _error(code: str) -> Response:
    status_code = _STATUS_BY_CODE.get(code)
    if status_code is None:
        # Business validation codes are narrower than this API's status map;
        # normalise through the shared read vocabulary so a rejected argument
        # is reported as a 4xx instead of an opaque 500.
        status_code = _STATUS_BY_CODE.get(safe_error_code(code), 500)
    return _json(
        {"ok": False, "error": {"code": code}},
        status_code=status_code,
    )


async def _json_body(request: Request, *, allowed: frozenset[str]) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > MAX_REQUEST_BODY_BYTES:
        raise ServiceError("invalid_arguments")
    try:
        payload = json.loads(raw) if raw else {}
    except ValueError as exc:
        raise ServiceError("invalid_arguments") from exc
    if not isinstance(payload, dict) or set(payload) - allowed:
        raise ServiceError("invalid_arguments")
    return payload


def _required_str(payload: dict[str, Any], key: str, *, maximum: int) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise ServiceError("invalid_arguments")
    if not 1 <= len(value) <= maximum:
        raise ServiceError("invalid_arguments")
    return value


def _optional_str(payload: dict[str, Any], key: str, *, maximum: int) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > maximum:
        raise ServiceError("invalid_arguments")
    return value


def _optional_int(payload: dict[str, Any], key: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ServiceError("invalid_arguments")
    return value


def _optional_bool(payload: dict[str, Any], key: str) -> bool:
    value = payload.get(key)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ServiceError("invalid_arguments")
    return value


def _string_list(
    payload: dict[str, Any], key: str, *, maximum: int, item_maximum: int
) -> list[str] | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > maximum:
        raise ServiceError("invalid_arguments")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or len(item) > item_maximum:
            raise ServiceError("invalid_arguments")
        items.append(item)
    return items


def _json_objects(payload: dict[str, Any], key: str, *, maximum: int) -> list[dict[str, Any]]:
    value = payload.get(key)
    if not isinstance(value, list) or len(value) > maximum:
        raise ServiceError("invalid_arguments")
    objects: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise ServiceError("invalid_arguments")
        objects.append(item)
    return objects


def _media_id(request: Request) -> str:
    value = request.path_params.get("media_id")
    if not isinstance(value, str) or not 1 <= len(value) <= MEDIA_ID_MAX_LENGTH:
        raise ServiceError("invalid_arguments")
    return value


def _query_int(request: Request, key: str, *, default: int) -> int:
    raw = request.query_params.get(key)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ServiceError("invalid_arguments") from exc


def _tmdb_ref_entity_type(entity_type: Any, media_type: Any) -> Any:
    """Map a catalog entity kind onto the provider reference type.

    TMDB provider references use the media type (``movie``/``tv``); the read
    DTOs keep the catalog entity kind (``work``/``series``) for local
    persistence. Agent tool callers copy ``entity_type`` straight from these
    payloads into ``library_collect``, so the internal wire payload must expose
    the provider reference type instead of the catalog kind.
    """

    if entity_type in {"work", "series"} and isinstance(media_type, str):
        return media_type
    return entity_type


def _normalize_tmdb_ref_types(value: Any) -> None:
    if isinstance(value, dict):
        if "entity_type" in value:
            value["entity_type"] = _tmdb_ref_entity_type(
                value["entity_type"], value.get("media_type")
            )
        for item in value.values():
            _normalize_tmdb_ref_types(item)
    elif isinstance(value, (list, tuple)):
        # ``dataclasses.asdict`` keeps tuples (the TMDB DTOs store items as
        # tuples), so the walker must descend into both container kinds.
        for item in value:
            _normalize_tmdb_ref_types(item)


def _tmdb_payload(value: Any) -> dict[str, Any]:
    """Project a read-only TMDB DTO onto the internal wire payload."""

    from dataclasses import asdict, is_dataclass

    if not is_dataclass(value) or isinstance(value, type):
        raise ServiceError("internal_error")
    payload: dict[str, Any] = asdict(value)
    _normalize_tmdb_ref_types(payload)
    return payload


def create_internal_routes(
    *,
    services: BackendServices,
    context_resolver: Callable[[Request], Awaitable[ServiceRequestContext]],
    provider_manager: Any | None = None,
) -> list[Route]:
    """Build the internal routes on top of the shared business services."""

    media_reads = MediaReadService(
        catalog=services.catalog,
        library=services.library,
        library_query=services.library_query,
        business_events=services.business_events,
        progress=services.progress,
    )
    manager = provider_manager if provider_manager is not None else services.provider_manager

    async def dispatch(
        request: Request,
        operation: Callable[[ServiceRequestContext], Awaitable[dict[str, Any]]],
    ) -> Response:
        try:
            context = await context_resolver(request)
            return _json({"ok": True, "data": await operation(context)})
        except ServiceError as exc:
            return _error(exc.code)
        except Exception:
            return _error("internal_error")

    async def search(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset({"query", "media_types", "limit", "cursor"}),
            )
            return await media_reads.search(
                context,
                _required_str(payload, "query", maximum=200),
                media_types=_string_list(payload, "media_types", maximum=5, item_maximum=32),
                limit=_optional_int(payload, "limit") or 20,
                cursor=_optional_str(payload, "cursor", maximum=CURSOR_MAX_LENGTH),
            )

        return await dispatch(request, run)

    async def media_detail(request: Request) -> Response:
        return await dispatch(
            request, lambda context: media_reads.get_detail(context, _media_id(request))
        )

    async def media_relations(request: Request) -> Response:
        return await dispatch(
            request, lambda context: media_reads.get_relations(context, _media_id(request))
        )

    async def media_broadcasts(request: Request) -> Response:
        return await dispatch(
            request, lambda context: media_reads.get_broadcasts(context, _media_id(request))
        )

    async def library_items(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            params = request.query_params
            status = params.get("status")
            query = params.get("query")
            after = params.get("after")
            if status is not None and len(status) > 32:
                raise ServiceError("invalid_arguments")
            if query is not None and len(query) > 200:
                raise ServiceError("invalid_arguments")
            if after is not None and len(after) > CURSOR_MAX_LENGTH:
                raise ServiceError("invalid_arguments")
            return await media_reads.list_library(
                context,
                status=status,
                query=query,
                limit=_query_int(request, "limit", default=20),
                after=after,
            )

        return await dispatch(request, run)

    async def library_query(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset(
                    {
                        "statuses",
                        "tags",
                        "min_rating",
                        "max_rating",
                        "media_types",
                        "created_from",
                        "created_to",
                        "updated_from",
                        "updated_to",
                        "limit",
                        "after",
                    }
                ),
            )
            return await media_reads.query_library(
                context,
                statuses=_string_list(payload, "statuses", maximum=5, item_maximum=32),
                tags=_string_list(payload, "tags", maximum=32, item_maximum=64),
                min_rating=_optional_int(payload, "min_rating"),
                max_rating=_optional_int(payload, "max_rating"),
                media_types=_string_list(payload, "media_types", maximum=8, item_maximum=32),
                created_from=_optional_str(payload, "created_from", maximum=64),
                created_to=_optional_str(payload, "created_to", maximum=64),
                updated_from=_optional_str(payload, "updated_from", maximum=64),
                updated_to=_optional_str(payload, "updated_to", maximum=64),
                limit=_optional_int(payload, "limit") or 50,
                after=_optional_str(payload, "after", maximum=CURSOR_MAX_LENGTH),
            )

        return await dispatch(request, run)

    async def library_stats(_request: Request) -> Response:
        return await dispatch(_request, media_reads.library_stats)

    async def library_media_batch(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(request, allowed=frozenset({"media_ids"}))
            media_ids = _string_list(payload, "media_ids", maximum=50, item_maximum=64)
            if not media_ids:
                raise ServiceError("invalid_arguments")
            return await media_reads.media_batch(context, media_ids)

        return await dispatch(request, run)

    async def library_history(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            params = request.query_params
            media_id = params.get("media_id")
            if media_id is not None and len(media_id) > MEDIA_ID_MAX_LENGTH:
                raise ServiceError("invalid_arguments")
            raw_types = params.get("event_types")
            event_types = tuple(item for item in raw_types.split(",") if item) if raw_types else ()
            if len(event_types) > 16 or any(len(item) > 64 for item in event_types):
                raise ServiceError("invalid_arguments")
            return await media_reads.history(
                context,
                media_id=media_id,
                after_sequence=_query_int(request, "after_sequence", default=0),
                limit=_query_int(request, "limit", default=50),
                event_types=event_types,
            )

        return await dispatch(request, run)

    async def progress(request: Request) -> Response:
        return await dispatch(
            request, lambda context: media_reads.progress(context, _media_id(request))
        )

    async def providers(request: Request) -> Response:
        async def run(_context: ServiceRequestContext) -> dict[str, Any]:
            from otakuneko_backend.provider_directory import data_sources_resource_payload

            return data_sources_resource_payload(manager)

        return await dispatch(request, run)

    async def bangumi_api(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(request, allowed=frozenset({"endpoint", "params"}))
            endpoint = _required_str(payload, "endpoint", maximum=64)
            params = payload.get("params")
            if not isinstance(params, dict):
                raise ServiceError("invalid_arguments")
            return await services.bangumi.api_call(context, endpoint=endpoint, params=params)

        return await dispatch(request, run)

    async def bangumi_reviews(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset({"subject_id", "section", "page", "limit", "interest_type"}),
            )
            return await services.bangumi.reviews(context, arguments=payload)

        return await dispatch(request, run)

    tmdb_service = getattr(services, "tmdb", None)

    def require_tmdb() -> Any:
        if tmdb_service is None:
            raise ServiceError("source_disabled")
        return tmdb_service

    async def tmdb_search(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            params = request.query_params
            return _tmdb_payload(
                await require_tmdb().search(
                    context,
                    query=params.get("query"),
                    media_type=params.get("media_type", "all"),
                    page=_query_int(request, "page", default=1),
                    language=params.get("language"),
                )
            )

        return await dispatch(request, run)

    async def tmdb_discover(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            params = request.query_params
            return _tmdb_payload(
                await require_tmdb().discover(
                    context,
                    media_type=params.get("media_type"),
                    country=params.get("country"),
                    category=params.get("category"),
                    page=_query_int(request, "page", default=1),
                    language=params.get("language"),
                )
            )

        return await dispatch(request, run)

    async def tmdb_work(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            return _tmdb_payload(
                await require_tmdb().get_work(
                    context,
                    media_type=request.path_params.get("media_type"),
                    external_id=request.path_params.get("external_id"),
                    language=request.query_params.get("language"),
                )
            )

        return await dispatch(request, run)

    async def tmdb_season(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            return _tmdb_payload(
                await require_tmdb().get_season(
                    context,
                    external_id=request.path_params.get("external_id"),
                    season_number=request.path_params.get("season_number"),
                    language=request.query_params.get("language"),
                )
            )

        return await dispatch(request, run)

    async def tmdb_episode(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            return _tmdb_payload(
                await require_tmdb().get_episode(
                    context,
                    external_id=request.path_params.get("external_id"),
                    season_number=request.path_params.get("season_number"),
                    episode_number=request.path_params.get("episode_number"),
                    language=request.query_params.get("language"),
                )
            )

        return await dispatch(request, run)

    async def collection_sync_plan(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request, allowed=frozenset({"binding_id", "request_key", "provider"})
            )
            plan = await services.collection_sync.create_import_plan(
                context,
                binding_id=_optional_str(payload, "binding_id", maximum=_MAX_MCP_ID_LENGTH),
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
                provider=_optional_str(payload, "provider", maximum=_MAX_MCP_ID_LENGTH),
            )
            return collection_sync_plan_payload(plan)

        return await dispatch(request, run)

    async def collection_sync_apply(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request, allowed=frozenset({"preview_id", "plan_digest", "request_key"})
            )
            result = await services.collection_sync.apply_import_plan(
                context,
                preview_id=_required_str(payload, "preview_id", maximum=_MAX_MCP_ID_LENGTH),
                plan_digest=_required_str(payload, "plan_digest", maximum=_MAX_MCP_ID_LENGTH),
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )
            return collection_sync_result_payload(result)

        return await dispatch(request, run)

    async def library_add(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset({"media_id", "status", "rating", "notes", "tags", "request_key"}),
            )
            return await add_library_item(
                services.library,
                context,
                media_id=_required_str(payload, "media_id", maximum=MEDIA_ID_MAX_LENGTH),
                status=_optional_str(payload, "status", maximum=32) or "planned",
                rating=_optional_int(payload, "rating"),
                notes=_optional_str(payload, "notes", maximum=16384),
                tags=_string_list(payload, "tags", maximum=32, item_maximum=64),
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def library_update(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset(
                    {
                        "media_id",
                        "status",
                        "rating",
                        "notes",
                        "tags",
                        "custom_title",
                        "pinned",
                        "request_key",
                    }
                ),
            )
            patch: dict[str, Any] = {}
            status = _optional_str(payload, "status", maximum=32)
            if status is not None:
                patch["status"] = status
            rating = _optional_int(payload, "rating")
            if rating is not None:
                patch["rating"] = rating
            notes = _optional_str(payload, "notes", maximum=16384)
            if notes is not None:
                patch["notes"] = notes
            tags = _string_list(payload, "tags", maximum=32, item_maximum=64)
            if tags is not None:
                patch["tags"] = tags
            custom_title = _optional_str(payload, "custom_title", maximum=512)
            if custom_title is not None:
                patch["custom_title"] = custom_title
            pinned_value = payload.get("pinned")
            if pinned_value is not None:
                if not isinstance(pinned_value, bool):
                    raise ServiceError("invalid_arguments")
                patch["pinned"] = pinned_value
            if not patch:
                raise ServiceError("invalid_library_item")
            return await update_library_item(
                services.library,
                context,
                media_id=_required_str(payload, "media_id", maximum=MEDIA_ID_MAX_LENGTH),
                patch=patch,
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def library_remove(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(request, allowed=frozenset({"media_id", "request_key"}))
            return await remove_library_item(
                services.library,
                context,
                media_id=_required_str(payload, "media_id", maximum=MEDIA_ID_MAX_LENGTH),
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def library_collect(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset(
                    {
                        "provider",
                        "entity_type",
                        "external_id",
                        "status",
                        "rating",
                        "notes",
                        "tags",
                        "request_key",
                    }
                ),
            )
            return await collect_library_item(
                services.media_collection,
                context,
                provider=_required_str(payload, "provider", maximum=64),
                entity_type=_required_str(payload, "entity_type", maximum=64),
                external_id=_required_str(payload, "external_id", maximum=256),
                status=_optional_str(payload, "status", maximum=32) or "planned",
                rating=_optional_int(payload, "rating"),
                notes=_optional_str(payload, "notes", maximum=16384),
                tags=_string_list(payload, "tags", maximum=32, item_maximum=64),
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def progress_record(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset(
                    {"media_id", "watched_count", "unit_kind", "total_units", "request_key"}
                ),
            )
            watched_count = _optional_int(payload, "watched_count")
            if watched_count is None:
                raise ServiceError("invalid_arguments")
            return await record_episodic_progress(
                services.progress,
                context,
                media_id=_required_str(payload, "media_id", maximum=MEDIA_ID_MAX_LENGTH),
                watched_count=watched_count,
                unit_kind=_optional_str(payload, "unit_kind", maximum=32) or "episode",
                total_units=_optional_int(payload, "total_units"),
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def progress_units(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset({"media_id", "unit_kind", "units", "request_key"}),
            )
            return await set_progress_units(
                services.progress,
                context,
                media_id=_required_str(payload, "media_id", maximum=MEDIA_ID_MAX_LENGTH),
                unit_kind=_required_str(payload, "unit_kind", maximum=32),
                units=_json_objects(payload, "units", maximum=200),
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def progress_delete(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset({"media_id", "unit_kind", "request_key"}),
            )
            return await delete_episodic_progress(
                services.progress,
                context,
                media_id=_required_str(payload, "media_id", maximum=MEDIA_ID_MAX_LENGTH),
                unit_kind=_optional_str(payload, "unit_kind", maximum=32) or "episode",
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def plan_create(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset({"media_id", "plan_kind", "payload", "request_key"}),
            )
            plan_payload = payload.get("payload")
            if not isinstance(plan_payload, dict):
                raise ServiceError("invalid_arguments")
            return await create_media_plan(
                services.plans,
                context,
                media_id=_required_str(payload, "media_id", maximum=MEDIA_ID_MAX_LENGTH),
                plan_kind=_required_str(payload, "plan_kind", maximum=64),
                payload=plan_payload,
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def plan_update(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset({"plan_id", "plan_kind", "payload", "status", "request_key"}),
            )
            patch: dict[str, Any] = {}
            plan_kind = _optional_str(payload, "plan_kind", maximum=64)
            if plan_kind is not None:
                patch["plan_kind"] = plan_kind
            plan_payload = payload.get("payload")
            if plan_payload is not None:
                if not isinstance(plan_payload, dict):
                    raise ServiceError("invalid_arguments")
                patch["payload"] = plan_payload
            status = _optional_str(payload, "status", maximum=16)
            if status is not None:
                patch["status"] = status
            return await update_media_plan(
                services.plans,
                context,
                plan_id=_required_str(payload, "plan_id", maximum=_MAX_MCP_ID_LENGTH),
                patch=patch,
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def plan_delete(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(request, allowed=frozenset({"plan_id", "request_key"}))
            return await delete_media_plan(
                services.plans,
                context,
                plan_id=_required_str(payload, "plan_id", maximum=_MAX_MCP_ID_LENGTH),
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def calendar_events(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset(
                    {
                        "title",
                        "starts_at",
                        "timezone",
                        "media_id",
                        "media_plan_id",
                        "ends_at",
                        "recurrence_rule",
                        "request_key",
                    }
                ),
            )
            return await create_calendar_event(
                services.calendar,
                context,
                title=_required_str(payload, "title", maximum=512),
                starts_at=_required_str(payload, "starts_at", maximum=64),
                timezone=_required_str(payload, "timezone", maximum=64),
                media_id=_optional_str(payload, "media_id", maximum=MEDIA_ID_MAX_LENGTH),
                media_plan_id=_optional_str(payload, "media_plan_id", maximum=_MAX_MCP_ID_LENGTH),
                ends_at=_optional_str(payload, "ends_at", maximum=64),
                recurrence_rule=_optional_str(payload, "recurrence_rule", maximum=1024),
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def calendar_update(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(
                request,
                allowed=frozenset(
                    {
                        "entry_id",
                        "title",
                        "starts_at",
                        "ends_at",
                        "timezone",
                        "media_id",
                        "media_plan_id",
                        "recurrence_rule",
                        "request_key",
                    }
                ),
            )
            patch: dict[str, Any] = {}
            title = _optional_str(payload, "title", maximum=512)
            if title is not None:
                patch["title"] = title
            starts_at = _optional_str(payload, "starts_at", maximum=64)
            if starts_at is not None:
                patch["starts_at"] = starts_at
            ends_at = _optional_str(payload, "ends_at", maximum=64)
            if ends_at is not None:
                patch["ends_at"] = ends_at
            timezone = _optional_str(payload, "timezone", maximum=64)
            if timezone is not None:
                patch["timezone"] = timezone
            media_id = _optional_str(payload, "media_id", maximum=MEDIA_ID_MAX_LENGTH)
            if media_id is not None:
                patch["media_id"] = media_id
            media_plan_id = _optional_str(payload, "media_plan_id", maximum=_MAX_MCP_ID_LENGTH)
            if media_plan_id is not None:
                patch["media_plan_id"] = media_plan_id
            recurrence_rule = _optional_str(payload, "recurrence_rule", maximum=1024)
            if recurrence_rule is not None:
                patch["recurrence_rule"] = recurrence_rule
            return await update_calendar_event(
                services.calendar,
                context,
                entry_id=_required_str(payload, "entry_id", maximum=_MAX_MCP_ID_LENGTH),
                patch=patch,
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    async def calendar_cancel(request: Request) -> Response:
        async def run(context: ServiceRequestContext) -> dict[str, Any]:
            payload = await _json_body(request, allowed=frozenset({"entry_id", "request_key"}))
            return await cancel_calendar_event(
                services.calendar,
                context,
                entry_id=_required_str(payload, "entry_id", maximum=_MAX_MCP_ID_LENGTH),
                request_key=_required_str(payload, "request_key", maximum=_MAX_MCP_ID_LENGTH),
            )

        return await dispatch(request, run)

    prefix = INTERNAL_API_PREFIX
    return [
        Route(f"{prefix}/catalog/local-search", search, methods=["POST"]),
        Route(f"{prefix}/catalog/media/{{media_id}}", media_detail, methods=["GET"]),
        Route(f"{prefix}/catalog/media/{{media_id}}/relations", media_relations, methods=["GET"]),
        Route(
            f"{prefix}/catalog/media/{{media_id}}/broadcasts",
            media_broadcasts,
            methods=["GET"],
        ),
        Route(f"{prefix}/library/items", library_items, methods=["GET"]),
        Route(f"{prefix}/library/query", library_query, methods=["POST"]),
        Route(f"{prefix}/library/stats", library_stats, methods=["GET"]),
        Route(f"{prefix}/library/media-batch", library_media_batch, methods=["POST"]),
        Route(f"{prefix}/library/history", library_history, methods=["GET"]),
        Route(f"{prefix}/progress/{{media_id}}", progress, methods=["GET"]),
        Route(f"{prefix}/media/providers", providers, methods=["GET"]),
        Route(f"{prefix}/bangumi/api", bangumi_api, methods=["POST"]),
        Route(f"{prefix}/bangumi/community", bangumi_reviews, methods=["POST"]),
        Route(f"{prefix}/tmdb/search", tmdb_search, methods=["GET"]),
        Route(f"{prefix}/tmdb/discover", tmdb_discover, methods=["GET"]),
        Route(
            f"{prefix}/tmdb/works/{{media_type}}/{{external_id}}",
            tmdb_work,
            methods=["GET"],
        ),
        Route(
            f"{prefix}/tmdb/tv/{{external_id}}/seasons/{{season_number:int}}",
            tmdb_season,
            methods=["GET"],
        ),
        Route(
            f"{prefix}/tmdb/tv/{{external_id}}/seasons/{{season_number:int}}/episodes/{{episode_number:int}}",
            tmdb_episode,
            methods=["GET"],
        ),
        Route(f"{prefix}/library/sync/plan", collection_sync_plan, methods=["POST"]),
        Route(f"{prefix}/library/sync/apply", collection_sync_apply, methods=["POST"]),
        Route(f"{prefix}/library/items", library_add, methods=["POST"]),
        Route(f"{prefix}/library/update", library_update, methods=["POST"]),
        Route(f"{prefix}/library/remove", library_remove, methods=["POST"]),
        Route(f"{prefix}/library/collect", library_collect, methods=["POST"]),
        Route(f"{prefix}/progress/record", progress_record, methods=["POST"]),
        Route(f"{prefix}/progress/units", progress_units, methods=["POST"]),
        Route(f"{prefix}/progress/delete", progress_delete, methods=["POST"]),
        Route(f"{prefix}/plans", plan_create, methods=["POST"]),
        Route(f"{prefix}/plans/update", plan_update, methods=["POST"]),
        Route(f"{prefix}/plans/delete", plan_delete, methods=["POST"]),
        Route(f"{prefix}/calendar/events", calendar_events, methods=["POST"]),
        Route(f"{prefix}/calendar/update", calendar_update, methods=["POST"]),
        Route(f"{prefix}/calendar/cancel", calendar_cancel, methods=["POST"]),
    ]


def resolve_internal_base_url(config: Any) -> str:
    """Return the loopback-reachable internal base URL for ``config``."""

    parsed = urlsplit(internal_api_base_url(config))
    if parsed.scheme != "https" and not _loopback(parsed.hostname or ""):
        raise ValueError("internal business API must use HTTPS outside loopback")
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def _loopback(host: str) -> bool:
    import ipaddress

    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
