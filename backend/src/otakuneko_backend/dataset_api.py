"""HTTP routes for archive catalog dataset management.

Every route is local-owner-only: the injected ``context_factory`` must authenticate
the request and the ``catalog.manage`` scope is enforced server-side.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from otakuneko_services.archive_datasets import MANAGE_SCOPE, ArchiveDatasetService
from otakuneko_services.business_jobs import BusinessJobService
from otakuneko_services.context import require_scope
from otakuneko_services.contracts import ServiceError, ServiceRequestContext

LOGGER = logging.getLogger(__name__)

MAX_BODY_BYTES = 256 * 1024
_JSON_MEDIA_TYPES = frozenset({"application/json", "application/vnd.api+json"})
_AUTH_CODES = frozenset({"authentication_required", "remote_authentication_disabled"})
_CONFLICT_CODES = frozenset({"conflict", "request_key_reused", "job_already_running"})
_UNAVAILABLE_CODES = frozenset({"archive_release_unavailable", "unavailable"})
_INSTALL_FIELDS = frozenset({"source_id", "version", "archive_url"})
_UNINSTALL_FIELDS = frozenset({"source_id", "mode", "dataset_id"})
_UNINSTALL_MODES = frozenset({"deactivate", "delete_version", "delete_all"})

ContextFactory = Callable[[Request], Awaitable[ServiceRequestContext]]
_Handler = Callable[[Request, ServiceRequestContext], Awaitable[JSONResponse]]


def _status_for(code: str) -> int:
    if code in _AUTH_CODES:
        return 401
    if code == "permission_denied":
        return 403
    if code == "not_found":
        return 404
    if code in _CONFLICT_CODES:
        return 409
    if code == "internal_error":
        return 500
    if code in _UNAVAILABLE_CODES:
        return 503
    return 400


def _error_response(error: ServiceError) -> JSONResponse:
    body: dict[str, Any] = {"error": {"code": error.code}}
    if error.current_revision is not None:
        body["error"]["current_revision"] = error.current_revision
    return JSONResponse(body, status_code=_status_for(error.code))


def _failure_response() -> JSONResponse:
    return JSONResponse({"error": {"code": "internal_error"}}, status_code=500)


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        raw = await request.body()
    except Exception as error:  # pragma: no cover - transport level
        raise ServiceError("invalid_request") from error
    if len(raw) > MAX_BODY_BYTES:
        raise ServiceError("invalid_request")
    if not raw:
        return {}
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media_type not in _JSON_MEDIA_TYPES:
        raise ServiceError("invalid_request")
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ServiceError("invalid_request") from error
    if not isinstance(data, dict):
        raise ServiceError("invalid_request")
    return data


def _string_field(
    data: dict[str, Any], name: str, *, maximum: int = 2048, required: bool = False
) -> str | None:
    value = data.get(name)
    if value is None:
        if required:
            raise ServiceError("invalid_request")
        return None
    if not isinstance(value, str):
        raise ServiceError("invalid_request")
    text = value.strip()
    if not text or len(text) > maximum:
        raise ServiceError("invalid_request")
    return text


def _reject_unknown_fields(data: dict[str, Any], allowed: frozenset[str]) -> None:
    if set(data) - allowed:
        raise ServiceError("invalid_request")


def create_dataset_routes(
    *,
    context_factory: ContextFactory,
    datasets: ArchiveDatasetService,
    jobs: BusinessJobService,
) -> list[Route]:
    """Build the ``/api/v2/catalog`` dataset management routes."""

    async def _sources(request: Request, context: ServiceRequestContext) -> JSONResponse:
        require_scope(context, MANAGE_SCOPE)
        return JSONResponse({"sources": datasets.list_sources()})

    async def _datasets(request: Request, context: ServiceRequestContext) -> JSONResponse:
        require_scope(context, MANAGE_SCOPE)
        source_id = request.query_params.get("source_id")
        if source_id is not None and (not source_id or len(source_id) > 128):
            raise ServiceError("invalid_request")
        return JSONResponse({"datasets": datasets.list_datasets(source_id)})

    async def _install(request: Request, context: ServiceRequestContext) -> JSONResponse:
        require_scope(context, MANAGE_SCOPE)
        body = await _json_body(request)
        _reject_unknown_fields(body, _INSTALL_FIELDS)
        source_id = _string_field(body, "source_id", maximum=128) or "bangumi.archive"
        version = _string_field(body, "version", maximum=128)
        archive_url = _string_field(body, "archive_url")
        request_key = request.headers.get("idempotency-key")
        if request_key is not None:
            request_key = request_key.strip()
            if not request_key or len(request_key) > 256:
                raise ServiceError("invalid_request")
        job = await datasets.install(
            context,
            source_id,
            request_key=request_key,
            version=version,
            archive_url=archive_url,
        )
        return JSONResponse(
            {
                "job_id": job["job_id"],
                "status": job["status"],
                "source_id": source_id,
                "version": version or job.get("payload", {}).get("version"),
            },
            status_code=202,
        )

    async def _job(request: Request, context: ServiceRequestContext) -> JSONResponse:
        require_scope(context, MANAGE_SCOPE)
        job_id = _job_id(request)
        return JSONResponse({"job": jobs.get(job_id, context=context)})

    async def _cancel(request: Request, context: ServiceRequestContext) -> JSONResponse:
        require_scope(context, MANAGE_SCOPE)
        job_id = _job_id(request)
        return JSONResponse({"job": await datasets.cancel(job_id, context=context)})

    async def _uninstall(request: Request, context: ServiceRequestContext) -> JSONResponse:
        require_scope(context, MANAGE_SCOPE)
        body = await _json_body(request)
        _reject_unknown_fields(body, _UNINSTALL_FIELDS)
        source_id = _string_field(body, "source_id", maximum=128) or "bangumi.archive"
        mode = _string_field(body, "mode", maximum=32) or "delete_all"
        if mode not in _UNINSTALL_MODES:
            raise ServiceError("invalid_request")
        dataset_id = _string_field(body, "dataset_id", maximum=64)
        result = await datasets.uninstall(
            context,
            source_id,
            mode=mode,
            dataset_id=dataset_id,
        )
        return JSONResponse(result)

    def _wrap(handler: _Handler) -> Callable[[Request], Awaitable[JSONResponse]]:
        async def _handler(request: Request) -> JSONResponse:
            try:
                context = await context_factory(request)
                return await handler(request, context)
            except ServiceError as error:
                return _error_response(error)
            except Exception:  # noqa: BLE001 - route boundary
                LOGGER.exception("catalog dataset route failed")
                return _failure_response()

        _handler.__name__ = f"catalog_{handler.__name__.strip('_')}"
        return _handler

    return [
        Route("/api/v2/catalog/sources", _wrap(_sources), methods=["GET"]),
        Route("/api/v2/catalog/datasets", _wrap(_datasets), methods=["GET"]),
        Route(
            "/api/v2/catalog/datasets/install",
            _wrap(_install),
            methods=["POST"],
        ),
        Route(
            "/api/v2/catalog/datasets/uninstall",
            _wrap(_uninstall),
            methods=["POST"],
        ),
        Route("/api/v2/catalog/jobs/{job_id}", _wrap(_job), methods=["GET"]),
        Route(
            "/api/v2/catalog/jobs/{job_id}/cancel",
            _wrap(_cancel),
            methods=["POST"],
        ),
    ]


def _job_id(request: Request) -> str:
    job_id = request.path_params.get("job_id")
    if not isinstance(job_id, str) or not 1 <= len(job_id) <= 64:
        raise ServiceError("invalid_request")
    return job_id


__all__ = ["MAX_BODY_BYTES", "create_dataset_routes"]
