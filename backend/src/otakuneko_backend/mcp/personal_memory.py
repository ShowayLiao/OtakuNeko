from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from otakuneko_backend.mcp.identity import MCPIdentityMapper
from otakuneko_backend.mcp.tool_results import MCPToolEnvelope, make_tool_result
from otakuneko_backend.mcp.tools import MCPBusinessToolFailure
from otakuneko_backend.personal_context import (
    ServicePersonalAccessAuthority,
    personal_context,
)
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_personal.retrieval import (
    InvalidRetrievalQuery,
    PersonalRetrievalService,
    RetrievalQuery,
)
from otakuneko_services.contracts import ServiceError

MAX_PERSONAL_TOOL_ITEMS = 20
MAX_PERSONAL_TOOL_EXCERPT_CHARS = 600


def register_personal_memory_tools(server: MCPServer, services: Any) -> None:
    tools = MCPPersonalMemoryTools(services, MCPIdentityMapper(services.identity))
    annotations = ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )

    async def call_tool(
        operation: Callable[..., Awaitable[CallToolResult]],
        *args: Any,
        **kwargs: Any,
    ) -> CallToolResult:
        token = get_access_token()
        if token is None:
            raise MCPBusinessToolFailure("authentication_required")
        try:
            return await operation(token, *args, **kwargs)
        except ServiceError as error:
            raise MCPBusinessToolFailure(error.code) from None
        except PersonalAccessDenied:
            raise MCPBusinessToolFailure("permission_denied") from None
        except InvalidRetrievalQuery:
            raise MCPBusinessToolFailure("invalid_arguments") from None

    @server.tool(
        name="personal_memory_search",
        title="Search personal memory",
        description="Search bounded Personal memory and evidence candidates.",
        annotations=annotations,
        structured_output=False,
    )
    async def personal_memory_search(
        query: Annotated[str, Field(min_length=1, max_length=500)],
        limit: Annotated[int, Field(ge=1, le=20)] = 10,
    ) -> CallToolResult:
        return await call_tool(tools.search, query, limit=limit)

    @server.tool(
        name="personal_memory_expand",
        title="Expand personal memory reference",
        description="Recheck a stable Personal memory reference and expand its sources.",
        annotations=annotations,
        structured_output=False,
    )
    async def personal_memory_expand(
        ref: Annotated[str, Field(min_length=1, max_length=512)],
        depth: Annotated[int, Field(ge=0, le=2)] = 1,
        token_budget: Annotated[int, Field(ge=1, le=20_000)] = 4_000,
    ) -> CallToolResult:
        return await call_tool(
            tools.expand,
            ref,
            depth=depth,
            token_budget=token_budget,
        )


class MCPPersonalMemoryTools:
    def __init__(self, services: Any, identity_mapper: MCPIdentityMapper) -> None:
        self._services = services
        self._identity_mapper = identity_mapper

    async def search(self, token: Any, query: str, *, limit: int = 10) -> CallToolResult:
        words = tuple(query.split())
        trusted_service_context = self._identity_mapper.context_for(token)
        trusted_personal_context = personal_context(trusted_service_context)
        retrieval = self._retrieval(trusted_service_context)
        result = await retrieval.search(
            trusted_personal_context,
            RetrievalQuery(keywords=words, limit=limit),
        )
        return _result(result)

    async def expand(
        self,
        token: Any,
        ref: str,
        *,
        depth: int = 1,
        token_budget: int = 4_000,
    ) -> CallToolResult:
        trusted_service_context = self._identity_mapper.context_for(token)
        trusted_personal_context = personal_context(trusted_service_context)
        result = await self._retrieval(trusted_service_context).expand(
            trusted_personal_context,
            ref,
            depth=depth,
            token_budget=token_budget,
        )
        return _result(result)

    def _retrieval(self, trusted_service_context: Any) -> PersonalRetrievalService:
        return PersonalRetrievalService(
            self._services.personal_search,
            self._services.personal_search,
            transcript=self._services.personal_transcript,
            access_authority=ServicePersonalAccessAuthority(
                self._services.repositories,
                trusted_service_context,
            ),
            source_authority=self._services.personal_source_authority,
        )


def _result(result: Any) -> CallToolResult:
    data = {
        "fragments": [
            {
                "kind": item.kind,
                "ref": item.ref,
                "excerpt": item.excerpt[:MAX_PERSONAL_TOOL_EXCERPT_CHARS],
                "verification": item.verification,
                "memory_id": item.memory_id,
                "evidence_id": item.evidence_id,
                "source_ref_id": item.source_ref_id,
                "source_span_ref": item.source_span_ref,
                "source_version": item.source_version,
                "role": item.role,
                "depth": item.depth,
            }
            for item in result.fragments[:MAX_PERSONAL_TOOL_ITEMS]
        ],
        "truncated": result.truncated or len(result.fragments) > MAX_PERSONAL_TOOL_ITEMS,
        "unverified": result.unverified,
        "warnings": list(result.warnings),
        "query_strategy": result.query_strategy,
        "retrieval_policy_version": result.retrieval_policy_version,
    }
    return make_tool_result(MCPToolEnvelope(ok=True, data=data), is_error=False)


__all__ = ["MCPPersonalMemoryTools", "register_personal_memory_tools"]
