"""HTTP routes for user-registered MCP servers.

The routes are intentionally dependency-injected: the surrounding application passes its
own context helpers and response factories through :class:`McpHttpDeps`, so this module
never imports :mod:`otakuneko_backend.http_api` (which imports the MCP runtime in turn).
That keeps the registration surface independent of the composition root and avoids a
circular import.

Security properties owned here:

* ``owner_id`` always comes from the trusted request context, never from the body;
* every response is marked ``Cache-Control: no-store``;
* credentials are accepted on the way in but never echoed back, and error bodies only
  carry fixed, secret-free messages;
* request bodies are parsed strictly (unknown keys, wrong types and oversized values are
  rejected with ``invalid_arguments``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, cast
from urllib.parse import urlsplit

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from otakuneko_backend.mcp.oauth_store import OAUTH_REDIRECT_PATH
from otakuneko_backend.mcp.registration_service import (
    UNSET,
    McpProbeResult,
    McpRegistrationError,
    McpRegistrationService,
    McpServerCandidate,
    McpServerPatch,
    McpServerView,
    McpToolView,
)
from otakuneko_services.contracts import ServiceError, ServiceRequestContext

if TYPE_CHECKING:
    from otakuneko_backend.mcp.oauth_flow import McpOAuthService

NO_STORE_HEADERS = {"Cache-Control": "no-store"}

MCP_ROUTE_PREFIX = "/api/v2/mcp/servers"

# Fixed, secret-free strings. They never interpolate request data.
_ERROR_MESSAGES: Mapping[str, str] = {
    "invalid_arguments": "MCP request body is invalid",
    "invalid_request": "MCP registration request is invalid",
    "invalid_endpoint": "MCP endpoint is invalid",
    "endpoint_not_allowed": "MCP endpoint is not allowed by the outbound policy",
    "invalid_headers": "MCP custom headers are invalid",
    "invalid_credential": "MCP credential is invalid",
    "authentication_required": "MCP authentication is required but not supported in this phase",
    "network_error": "MCP server could not be reached",
    "timeout": "MCP discovery timed out",
    "protocol_error": "MCP server returned an invalid protocol response",
    "schema_invalid": "MCP server returned an invalid tool schema",
    "too_many_tools": "MCP server exposes too many tools",
    "response_too_large": "MCP server response exceeds the bounded budget",
    "not_found": "MCP server was not found",
    "stale_config_revision": "MCP server configuration changed since it was read",
    "credential_unavailable": "MCP credential is not available",
    "oauth_not_supported": "MCP server does not support OAuth authorization",
    "oauth_metadata_unavailable": "OAuth authorization metadata could not be loaded",
    "oauth_registration_failed": "OAuth client registration failed",
    "oauth_configuration_invalid": "OAuth configuration is invalid",
    "oauth_authorization_denied": "OAuth authorization was denied",
    "oauth_state_invalid": "OAuth state is invalid or already used",
    "oauth_transaction_expired": "OAuth authorization transaction expired",
    "oauth_token_exchange_failed": "OAuth token exchange failed",
    "oauth_refresh_failed": "OAuth token refresh failed",
    "oauth_reauth_required": "MCP OAuth authorization is required",
    "internal_error": "MCP registration failed unexpectedly",
    "permission_denied": "The request is not permitted",
    "csrf_rejected": "The request origin is not trusted",
    "secure_transport_required": "A secure transport is required",
    "local_setup_loopback_only": "Local setup is only available on loopback",
}

_ERROR_STATUS: Mapping[str, int] = {
    "invalid_arguments": 400,
    "invalid_request": 400,
    "invalid_endpoint": 400,
    "endpoint_not_allowed": 400,
    "invalid_headers": 400,
    "invalid_credential": 400,
    "authentication_required": 401,
    "permission_denied": 403,
    "csrf_rejected": 403,
    "secure_transport_required": 403,
    "local_setup_loopback_only": 403,
    "not_found": 404,
    "stale_config_revision": 409,
    "network_error": 502,
    "timeout": 502,
    "protocol_error": 502,
    "schema_invalid": 502,
    "too_many_tools": 502,
    "response_too_large": 502,
    "credential_unavailable": 503,
    "oauth_not_supported": 400,
    "oauth_metadata_unavailable": 502,
    "oauth_registration_failed": 502,
    "oauth_configuration_invalid": 400,
    "oauth_authorization_denied": 400,
    "oauth_state_invalid": 400,
    "oauth_transaction_expired": 400,
    "oauth_token_exchange_failed": 502,
    "oauth_refresh_failed": 502,
    "oauth_reauth_required": 401,
    "internal_error": 500,
}

_CANDIDATE_KEYS = frozenset(
    {
        "display_name",
        "endpoint",
        "transport",
        "auth_type",
        "credential",
        "headers",
        "timeout_seconds",
    }
)
_PATCH_KEYS = frozenset(
    {
        "display_name",
        "endpoint",
        "auth_type",
        "credential",
        "headers",
        "timeout_seconds",
        "enabled",
        "expected_config_revision",
    }
)


@dataclass(frozen=True, slots=True)
class McpHttpDeps:
    """Helpers provided by the composition root.

    ``owner_context`` resolves the local owner and raises ``ServiceError(permission_denied)``
    for any other caller; ``request_context`` is used for reads and does not require owner
    privileges. ``require_write`` enforces the same-origin check for mutating requests.
    """

    owner_context: Callable[[Request], ServiceRequestContext]
    request_context: Callable[[Request], ServiceRequestContext]
    require_write: Callable[[Request], None]
    read_payload: Callable[[Request], Awaitable[Mapping[str, Any]]]
    json_response: Callable[..., Response]
    no_content_response: Callable[[], Response]


# --------------------------------------------------------------------------- payloads


def tool_view_payload(tool: McpToolView) -> dict[str, Any]:
    """Serialize a public tool view; never contains credentials."""

    return {
        "tool_name": tool.tool_name,
        "capability_id": tool.capability_id,
        "capability_version": tool.capability_version,
        "title": tool.title,
        "description": tool.description,
        "input_schema": tool.input_schema,
        "read_only_hint": tool.read_only_hint,
    }


def server_view_payload(view: McpServerView) -> dict[str, Any]:
    """Serialize a registered server for the P4 frontend contract (snake_case)."""

    record = view.server
    tools = [tool_view_payload(tool) for tool in view.tools]
    return {
        "server_id": record.server_id,
        "display_name": record.display_name,
        "origin": "user_registered",
        "endpoint": record.endpoint,
        "transport": record.transport,
        "auth_type": record.auth_type,
        "auth_status": record.auth_status,
        "auth_configured": bool(view.auth_configured),
        "enabled": bool(record.enabled),
        "status": record.status,
        "tool_count": len(tools),
        "tools": tools,
        "last_error_code": record.last_error_code,
        "last_checked_at": record.last_checked_at,
        "last_success_at": record.last_success_at,
        "config_revision": record.config_revision,
        "discovery_revision": record.discovery_revision,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def _probe_payload(candidate: McpServerCandidate, result: McpProbeResult) -> dict[str, Any]:
    tools = [tool_view_payload(tool) for tool in result.tools]
    auth_configured = (
        candidate.auth_type == "none" or candidate.credential is not None or bool(candidate.headers)
    )
    return {
        "server": {
            "display_name": candidate.display_name,
            "origin": "user_registered",
            "endpoint": candidate.endpoint,
            "transport": candidate.transport,
            "auth_type": candidate.auth_type,
            "auth_status": "reauth_required" if candidate.auth_type == "oauth" else "configured",
            "auth_configured": auth_configured,
            "enabled": bool(candidate.enabled),
            "status": "available",
            "server_name": result.server_name,
            "server_version": result.server_version,
            "protocol_version": result.protocol_version,
        },
        "tools": tools,
        "tool_count": len(tools),
    }


def _error_body(code: str, *, current_revision: int | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "code": code,
        "message": _ERROR_MESSAGES.get(code, "MCP request failed"),
    }
    if current_revision is not None:
        body["current_revision"] = current_revision
    return {"error": body}


def _json(deps: McpHttpDeps, value: Any, *, status_code: int = 200) -> Response:
    return deps.json_response(value, status_code=status_code, headers=dict(NO_STORE_HEADERS))


def _error(
    deps: McpHttpDeps,
    code: str,
    *,
    status_code: int | None = None,
    current_revision: int | None = None,
) -> Response:
    return deps.json_response(
        _error_body(code, current_revision=current_revision),
        status_code=status_code if status_code is not None else _ERROR_STATUS.get(code, 400),
        headers=dict(NO_STORE_HEADERS),
    )


async def _call(deps: McpHttpDeps, operation: Callable[[], Awaitable[Response]]) -> Response:
    """Translate service/context errors into the shared HTTP error envelope."""

    try:
        return await operation()
    except McpRegistrationError as error:
        return _error(deps, error.code)
    except ServiceError as error:
        return _error(deps, error.code, current_revision=error.current_revision)


def _callback_server_id(oauth: McpOAuthService, state: str) -> str | None:
    """Resolve the server behind a callback state without ever surfacing the state."""

    transaction = oauth.store.get_transaction(state)
    if transaction is None:
        return None
    server_id = transaction.get("server_id")
    return server_id if isinstance(server_id, str) and server_id else None


def _callback_redirect(
    *,
    public_origin: str,
    server_id: str | None = None,
    error_code: str | None = None,
) -> Response:
    """302 back to the console detail page; only the outcome and a fixed code."""

    origin = public_origin.rstrip("/")
    location = f"{origin}/console/integrations/mcp"
    if server_id:
        location = f"{location}/{server_id}"
    if error_code is None:
        query = "mcp_authorization=success"
    else:
        query = f"mcp_authorization=error&error_code={error_code}"
    return Response(
        status_code=302,
        headers={"Location": f"{location}?{query}", "Cache-Control": "no-store"},
    )


# --------------------------------------------------------------------------- parsing


def _reject_unknown(payload: Mapping[str, Any], allowed: frozenset[str]) -> None:
    if set(payload) - allowed:
        raise ServiceError("invalid_arguments")


def _string(payload: Mapping[str, Any], name: str, *, default: str | None = None) -> str:
    value = payload.get(name, default)
    if not isinstance(value, str):
        raise ServiceError("invalid_arguments")
    return value


def _optional_string(payload: Mapping[str, Any], name: str) -> str | None:
    if name not in payload:
        return None
    value = payload[name]
    if not isinstance(value, str):
        raise ServiceError("invalid_arguments")
    return value


def _optional_timeout(payload: Mapping[str, Any]) -> float | None:
    if "timeout_seconds" not in payload:
        return None
    value = payload["timeout_seconds"]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ServiceError("invalid_arguments")
    return float(value)


def _mapping_of_strings(payload: Mapping[str, Any], name: str) -> dict[str, str] | None:
    if name not in payload:
        return None
    value = payload[name]
    if not isinstance(value, Mapping):
        raise ServiceError("invalid_arguments")
    result: dict[str, str] = {}
    for key, entry in value.items():
        if not isinstance(key, str) or not isinstance(entry, str):
            raise ServiceError("invalid_arguments")
        result[key] = entry
    return result


def _credential_mapping(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    if "credential" not in payload:
        return None
    value = payload["credential"]
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ServiceError("invalid_arguments")
    return dict(value)


def _default_display_name(endpoint: str) -> str:
    host = urlsplit(endpoint.strip()).hostname
    return host or "MCP server"


def parse_candidate(payload: Mapping[str, Any]) -> McpServerCandidate:
    """Build a service candidate from a strict ``POST /servers[/probe]`` body."""

    _reject_unknown(payload, _CANDIDATE_KEYS)
    endpoint = _string(payload, "endpoint").strip()
    display_name = _optional_string(payload, "display_name")
    if display_name is not None:
        normalized_display_name = display_name.strip()
    else:
        normalized_display_name = _default_display_name(endpoint)
    return McpServerCandidate(
        display_name=normalized_display_name,
        endpoint=endpoint,
        transport=_string(payload, "transport", default="streamable_http"),
        auth_type=cast(
            Literal["none", "bearer", "headers", "oauth"],
            _string(payload, "auth_type", default="none"),
        ),
        credential=_credential_mapping(payload),
        headers=_mapping_of_strings(payload, "headers") or {},
        timeout_seconds=_optional_timeout(payload) or 10.0,
    )


def parse_patch(payload: Mapping[str, Any]) -> McpServerPatch:
    """Build a PATCH object; ``credential`` keeps its tri-state (absent/null/object)."""

    _reject_unknown(payload, _PATCH_KEYS)
    credential: object = UNSET
    if "credential" in payload:
        raw = payload["credential"]
        if raw is None:
            credential = None
        elif isinstance(raw, Mapping):
            credential = dict(raw)
        else:
            raise ServiceError("invalid_arguments")

    enabled: bool | None = None
    if "enabled" in payload:
        raw_enabled = payload["enabled"]
        if not isinstance(raw_enabled, bool):
            raise ServiceError("invalid_arguments")
        enabled = raw_enabled

    expected: int | None = None
    if "expected_config_revision" in payload:
        raw_expected = payload["expected_config_revision"]
        if isinstance(raw_expected, bool) or not isinstance(raw_expected, int):
            raise ServiceError("invalid_arguments")
        expected = raw_expected

    return McpServerPatch(
        display_name=_optional_string(payload, "display_name"),
        endpoint=_optional_string(payload, "endpoint"),
        auth_type=_optional_string(payload, "auth_type"),
        credential=credential,
        headers=_mapping_of_strings(payload, "headers"),
        timeout_seconds=_optional_timeout(payload),
        enabled=enabled,
        expected_config_revision=expected,
    )


# --------------------------------------------------------------------------- routes


def create_mcp_routes(
    *,
    deps: McpHttpDeps,
    service: McpRegistrationService,
    oauth: McpOAuthService | None = None,
    public_origin: str = "",
) -> list[Route]:
    """Build the registration routes.

    ``GET /api/v2/mcp/servers`` is deliberately absent: the composition root keeps the
    existing directory handler and merges ``registered_servers`` (serialized with
    :func:`server_view_payload`) to preserve the old response shape.

    When an :class:`McpOAuthService` is supplied, three OAuth routes are appended: the
    owner-only ``POST .../authorize`` and ``POST .../revoke`` endpoints plus the fixed,
    session-less ``GET /api/v2/mcp/oauth/callback``. The callback only redirects to the
    console with a fixed outcome; it never carries tokens or the OAuth state.
    """

    async def probe_candidate(request: Request) -> Response:
        async def operation() -> Response:
            deps.require_write(request)
            context = deps.owner_context(request)
            payload = await deps.read_payload(request)
            candidate = parse_candidate(payload)
            result = await service.probe_candidate(
                owner_id=context.principal_id, candidate=candidate
            )
            return _json(deps, _probe_payload(candidate, result))

        return await _call(deps, operation)

    async def create_server(request: Request) -> Response:
        async def operation() -> Response:
            deps.require_write(request)
            context = deps.owner_context(request)
            payload = await deps.read_payload(request)
            candidate = parse_candidate(payload)
            view = await service.create_server(owner_id=context.principal_id, candidate=candidate)
            return _json(deps, server_view_payload(view), status_code=201)

        return await _call(deps, operation)

    async def get_server(request: Request) -> Response:
        async def operation() -> Response:
            context = deps.request_context(request)
            server_id = request.path_params["server_id"]
            view = await service.get_server(owner_id=context.principal_id, server_id=server_id)
            return _json(deps, server_view_payload(view))

        return await _call(deps, operation)

    async def update_server(request: Request) -> Response:
        async def operation() -> Response:
            deps.require_write(request)
            context = deps.owner_context(request)
            payload = await deps.read_payload(request)
            patch = parse_patch(payload)
            server_id = request.path_params["server_id"]
            view = await service.update_server(
                owner_id=context.principal_id, server_id=server_id, patch=patch
            )
            return _json(deps, server_view_payload(view))

        return await _call(deps, operation)

    async def delete_server(request: Request) -> Response:
        async def operation() -> Response:
            deps.require_write(request)
            context = deps.owner_context(request)
            server_id = request.path_params["server_id"]
            await service.delete_server(owner_id=context.principal_id, server_id=server_id)
            response = deps.no_content_response()
            response.headers["Cache-Control"] = "no-store"
            return response

        return await _call(deps, operation)

    async def refresh_server(request: Request) -> Response:
        async def operation() -> Response:
            deps.require_write(request)
            context = deps.owner_context(request)
            server_id = request.path_params["server_id"]
            view = await service.refresh_server(owner_id=context.principal_id, server_id=server_id)
            return _json(deps, server_view_payload(view))

        return await _call(deps, operation)

    async def probe_server(request: Request) -> Response:
        async def operation() -> Response:
            deps.require_write(request)
            context = deps.owner_context(request)
            server_id = request.path_params["server_id"]
            view = await service.refresh_server(owner_id=context.principal_id, server_id=server_id)
            return _json(deps, server_view_payload(view))

        return await _call(deps, operation)

    async def server_tools(request: Request) -> Response:
        async def operation() -> Response:
            context = deps.request_context(request)
            server_id = request.path_params["server_id"]
            tools = await service.tools_for_server(
                owner_id=context.principal_id, server_id=server_id
            )
            return _json(
                deps,
                {
                    "server_id": server_id,
                    "tool_count": len(tools),
                    "tools": [tool_view_payload(tool) for tool in tools],
                },
            )

        return await _call(deps, operation)

    routes = [
        Route(f"{MCP_ROUTE_PREFIX}/probe", probe_candidate, methods=["POST"]),
        Route(MCP_ROUTE_PREFIX, create_server, methods=["POST"]),
        Route(f"{MCP_ROUTE_PREFIX}/{{server_id:str}}", get_server, methods=["GET"]),
        Route(f"{MCP_ROUTE_PREFIX}/{{server_id:str}}", update_server, methods=["PATCH"]),
        Route(f"{MCP_ROUTE_PREFIX}/{{server_id:str}}", delete_server, methods=["DELETE"]),
        Route(f"{MCP_ROUTE_PREFIX}/{{server_id:str}}/probe", probe_server, methods=["POST"]),
        Route(f"{MCP_ROUTE_PREFIX}/{{server_id:str}}/refresh", refresh_server, methods=["POST"]),
        Route(f"{MCP_ROUTE_PREFIX}/{{server_id:str}}/tools", server_tools, methods=["GET"]),
    ]
    if oauth is None:
        return routes
    oauth_service = oauth

    async def authorize_server(request: Request) -> Response:
        async def operation() -> Response:
            deps.require_write(request)
            context = deps.owner_context(request)
            server_id = request.path_params["server_id"]
            start = await service.authorize(owner_id=context.principal_id, server_id=server_id)
            return _json(
                deps,
                {
                    "server_id": start.server_id,
                    "authorization_url": start.authorization_url,
                    "state": start.state,
                    "expires_at": start.expires_at,
                },
            )

        return await _call(deps, operation)

    async def revoke_authorization(request: Request) -> Response:
        async def operation() -> Response:
            deps.require_write(request)
            context = deps.owner_context(request)
            server_id = request.path_params["server_id"]
            view = await service.revoke_authorization(
                owner_id=context.principal_id, server_id=server_id
            )
            return _json(deps, server_view_payload(view))

        return await _call(deps, operation)

    async def oauth_callback(request: Request) -> Response:
        from otakuneko_backend.mcp.oauth_flow import OAuthError

        state = request.query_params.get("state") or ""
        code = request.query_params.get("code") or ""
        error = request.query_params.get("error")
        if not state:
            return _callback_redirect(public_origin=public_origin, error_code="oauth_state_invalid")
        try:
            result = await oauth_service.complete_authorization(state=state, code=code, error=error)
            view = await service.complete_authorization(
                owner_id=result.owner_id,
                server_id=result.server_id,
                credential_ref=result.credential_ref,
            )
        except OAuthError as exc:
            return _callback_redirect(
                public_origin=public_origin,
                server_id=_callback_server_id(oauth_service, state),
                error_code=exc.code,
            )
        except McpRegistrationError as exc:
            return _callback_redirect(
                public_origin=public_origin,
                server_id=_callback_server_id(oauth_service, state),
                error_code=exc.code,
            )
        return _callback_redirect(public_origin=public_origin, server_id=view.server.server_id)

    routes.extend(
        [
            Route(
                f"{MCP_ROUTE_PREFIX}/{{server_id:str}}/authorize",
                authorize_server,
                methods=["POST"],
            ),
            Route(
                f"{MCP_ROUTE_PREFIX}/{{server_id:str}}/revoke",
                revoke_authorization,
                methods=["POST"],
            ),
            Route(OAUTH_REDIRECT_PATH, oauth_callback, methods=["GET"]),
        ]
    )
    return routes


__all__ = [
    "MCP_ROUTE_PREFIX",
    "NO_STORE_HEADERS",
    "McpHttpDeps",
    "create_mcp_routes",
    "parse_candidate",
    "parse_patch",
    "server_view_payload",
    "tool_view_payload",
]
