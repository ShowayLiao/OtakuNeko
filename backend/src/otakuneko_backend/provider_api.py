"""HTTP routes for registry-driven provider (data source) management.

Every route is local-owner-only: the injected ``context_factory`` authenticates the
request and the ``catalog.manage`` scope is enforced server-side.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from otakuneko_services.context import require_scope
from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.provider_management import (
    AUTHORIZE_ACTION,
    MANAGE_SCOPE,
    ProviderManager,
)

LOGGER = logging.getLogger(__name__)

MAX_BODY_BYTES = 256 * 1024
_JSON_MEDIA_TYPES = frozenset({"application/json", "application/vnd.api+json"})
_AUTH_CODES = frozenset({"authentication_required", "remote_authentication_disabled"})
_CONFLICT_CODES = frozenset(
    {
        "conflict",
        "request_key_reused",
        "job_already_running",
        "action_unavailable",
        "deployment_locked",
    }
)
_ACTION_FIELDS = frozenset(
    {"version", "archive_url", "job_id", "configuration", "expected_revision"}
)
_FIELDS_BY_ACTION = {
    "authenticate": frozenset({"expected_revision"}),
    "disconnect": frozenset(),
    "test_connection": frozenset(),
}
_CREDENTIAL_HEADER = "x-provider-credential"

ContextFactory = Callable[[Request], Awaitable[ServiceRequestContext]]
_Handler = Callable[[Request, ServiceRequestContext], Awaitable[JSONResponse]]
# Resolves the provider ids the caller already bound an account to. ``None`` keeps
# the registry-level view (no per-caller authorization state), used by MCP surfaces.
AuthorizedProviders = Callable[[ServiceRequestContext], Awaitable[frozenset[str]]]
# Starts an interactive authorization flow and returns its action payload.
AuthorizeProvider = Callable[[ServiceRequestContext, str], Awaitable[dict[str, Any]]]


def _status_for(code: str) -> int:
    if code in _AUTH_CODES:
        return 401
    if code == "permission_denied":
        return 403
    if code == "not_found":
        return 404
    if code in _CONFLICT_CODES:
        return 409
    if code in {"provider_unavailable", "check_failed"}:
        return 502
    if code in {"timeout", "provider_timeout"}:
        return 504
    if code == "internal_error":
        return 500
    return 400


def _error_response(error: ServiceError) -> JSONResponse:
    body: dict[str, Any] = {"code": error.code}
    if error.current_revision is not None:
        # Optimistic-concurrency clients need the current revision to retry; the
        # generic ``{"error": {"code"}}`` shape stays unchanged for every other code.
        body["current_revision"] = error.current_revision
    if error.message is not None:
        body["message"] = error.message
    return JSONResponse({"error": body}, status_code=_status_for(error.code))


def _owner(context: ServiceRequestContext) -> tuple[str, str]:
    return (
        context.tenant_id,
        context.authorization_subject_ref or context.principal_id,
    )


def _failure_response() -> JSONResponse:
    return JSONResponse(
        {"error": {"code": "internal_error", "message": "provider action failed"}},
        status_code=500,
    )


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


def _provider_id(request: Request) -> str:
    value = request.path_params.get("provider_id")
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        raise ServiceError("invalid_request")
    return value


def _action_id(request: Request) -> str:
    value = request.path_params.get("action")
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise ServiceError("invalid_request")
    return value


def create_provider_routes(
    *,
    context_factory: ContextFactory,
    manager: ProviderManager,
    bindings: AuthorizedProviders | None = None,
    authorize: AuthorizeProvider | None = None,
) -> list[Route]:
    """Build the ``/api/v2/catalog/providers`` routes."""

    async def _authorized(context: ServiceRequestContext) -> frozenset[str] | None:
        if bindings is None:
            return None
        return await bindings(context)

    async def _list_route(_request: Request, context: ServiceRequestContext) -> JSONResponse:
        require_scope(context, MANAGE_SCOPE)
        return JSONResponse(
            {
                "items": manager.list_providers(
                    authorized=await _authorized(context), owner=_owner(context)
                )
            }
        )

    async def _detail_route(request: Request, context: ServiceRequestContext) -> JSONResponse:
        require_scope(context, MANAGE_SCOPE)
        return JSONResponse(
            manager.get_provider(
                _provider_id(request),
                authorized=await _authorized(context),
                owner=_owner(context),
            )
        )

    async def _configuration_route(
        _request: Request, context: ServiceRequestContext
    ) -> JSONResponse:
        require_scope(context, MANAGE_SCOPE)
        return JSONResponse(
            manager.configuration(
                _provider_id(_request),
                authorized=await _authorized(context),
                owner=_owner(context),
            )
        )

    async def _action_route(request: Request, context: ServiceRequestContext) -> JSONResponse:
        require_scope(context, MANAGE_SCOPE)
        body = await _json_body(request)
        action = _action_id(request)
        if set(body) - _FIELDS_BY_ACTION.get(action, _ACTION_FIELDS):
            raise ServiceError("invalid_request")
        provider_id = _provider_id(request)
        authorized = await _authorized(context)
        if action == AUTHORIZE_ACTION:
            # Account authorization is an independent capability: it is not
            # advertised as a public-source action, but the account settings
            # page may still start the OAuth flow while a connector is wired.
            if authorize is None or body:
                raise ServiceError("action_unavailable")
            manager.get_provider(provider_id, authorized=authorized, owner=_owner(context))
            return JSONResponse(await authorize(context, provider_id))
        status_code, payload = await manager.perform_action(
            context,
            provider_id,
            action,
            body,
            authorized=authorized,
            credential=request.headers.get(_CREDENTIAL_HEADER),
        )
        return JSONResponse(payload, status_code=status_code)

    def _wrap(handler: _Handler) -> Callable[[Request], Awaitable[JSONResponse]]:
        async def _handler(request: Request) -> JSONResponse:
            try:
                context = await context_factory(request)
                return await handler(request, context)
            except ServiceError as error:
                return _error_response(error)
            except Exception:  # noqa: BLE001 - route boundary
                LOGGER.exception("catalog provider route failed")
                return _failure_response()

        _handler.__name__ = f"catalog_provider_{handler.__name__.strip('_')}"
        return _handler

    return [
        Route("/api/v2/catalog/providers", _wrap(_list_route), methods=["GET"]),
        Route(
            "/api/v2/catalog/providers/{provider_id}",
            _wrap(_detail_route),
            methods=["GET"],
        ),
        Route(
            "/api/v2/catalog/providers/{provider_id}/configuration",
            _wrap(_configuration_route),
            methods=["GET"],
        ),
        Route(
            "/api/v2/catalog/providers/{provider_id}/actions/{action}",
            _wrap(_action_route),
            methods=["POST"],
        ),
    ]


__all__ = ["MAX_BODY_BYTES", "create_provider_routes"]
