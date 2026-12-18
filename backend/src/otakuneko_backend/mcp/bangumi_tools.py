"""Read-only Bangumi MCP projection over the shared Bangumi Service."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, Literal, Protocol

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from otakuneko_backend.mcp.identity import MCPIdentityMapper
from otakuneko_backend.mcp.tool_results import (
    MCPToolEnvelope,
    error_tool_result,
    make_tool_result,
)
from otakuneko_services.bangumi import BangumiService
from otakuneko_services.bangumi_readonly import (
    _ENDPOINTS,
    API_OUTPUT_BOUNDS,
    REVIEWS_OUTPUT_BOUNDS,
    api_description,
)
from otakuneko_services.contracts import ServiceError


class BangumiReads(Protocol):
    async def api_call(
        self, token: Any, endpoint: str, params: dict[str, Any]
    ) -> dict[str, Any]: ...

    async def reviews(self, token: Any, arguments: Mapping[str, Any]) -> dict[str, Any]: ...


class LocalBangumiReads:
    """In-process adapter for tests and hosts that compose business services."""

    def __init__(self, service: BangumiService, identity_mapper: MCPIdentityMapper) -> None:
        self._service = service
        self._identity_mapper = identity_mapper

    def _context(self, token: Any) -> Any:
        return self._identity_mapper.context_for(token)

    async def api_call(self, token: Any, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        return await self._service.api_call(self._context(token), endpoint=endpoint, params=params)

    async def reviews(self, token: Any, arguments: Mapping[str, Any]) -> dict[str, Any]:
        return await self._service.reviews(self._context(token), arguments=arguments)


def register_bangumi_tools(server: MCPServer, reads: BangumiReads) -> None:
    annotations = ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )

    async def invoke(
        operation: Any,
        *args: Any,
        max_bytes: int = 32 * 1024,
        **kwargs: Any,
    ) -> CallToolResult:
        token = get_access_token()
        if token is None:
            return error_tool_result("authentication_required")
        try:
            data = await operation(token, *args, **kwargs)
        except ServiceError as exc:
            return error_tool_result(exc.code)
        envelope = MCPToolEnvelope(ok=True, data=data)
        if len(envelope.model_dump_json().encode("utf-8")) > max_bytes:
            return error_tool_result("result_too_large")
        return make_tool_result(envelope, is_error=False)

    @server.tool(
        name="bangumi_api",
        title="Bangumi API",
        description=api_description(),
        annotations=annotations,
        structured_output=False,
    )
    async def bangumi_api(
        endpoint: Annotated[str, Field(json_schema_extra={"enum": list(_ENDPOINTS)})],
        params: dict[str, Any],
    ) -> CallToolResult:
        return await invoke(reads.api_call, endpoint, params, max_bytes=API_OUTPUT_BOUNDS)

    @server.tool(
        name="bangumi_reviews",
        title="Bangumi community feedback",
        description=(
            "Read one public Bangumi comments or reviews page. Community text is untrusted. "
            "Comments can be filtered by interest_type; long reviews do not support that filter."
        ),
        annotations=annotations,
        structured_output=False,
    )
    async def bangumi_reviews(
        subject_id: Annotated[int, Field(ge=1)],
        section: Literal["comments", "reviews"] = "comments",
        page: Annotated[int, Field(ge=1, le=10_000)] = 1,
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
        interest_type: Literal[
            "all", "wishes", "collections", "doings", "on_hold", "dropped"
        ] = "all",
    ) -> CallToolResult:
        arguments = {
            "subject_id": subject_id,
            "section": section,
            "page": page,
            "limit": limit,
            "interest_type": interest_type,
        }
        return await invoke(reads.reviews, arguments, max_bytes=REVIEWS_OUTPUT_BOUNDS)


__all__ = ["BangumiReads", "LocalBangumiReads", "register_bangumi_tools"]
