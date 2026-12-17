"""Library sync tools for the Media MCP.

The two tools share one Business Service use case: ``library_sync_preview`` builds a
read-only import plan for a Bangumi account binding, and ``library_sync_apply``
confirms that exact plan once and applies it. Both forward the caller's verified MCP
token so the business API keeps owning authorization; neither tool accepts a token
argument from the model.
"""

from __future__ import annotations

from typing import Annotated, Any, Protocol, cast, runtime_checkable

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from otakuneko_backend.mcp.catalog import MediaReadError, _success
from otakuneko_backend.mcp.identity import SYNC_APPLY_SCOPE, SYNC_PREVIEW_SCOPE
from otakuneko_backend.mcp.tools import MCPBusinessToolFailure
from otakuneko_services.contracts import ServiceError

LIBRARY_SYNC_PREVIEW_TOOL = "library_sync_preview"
LIBRARY_SYNC_APPLY_TOOL = "library_sync_apply"


@runtime_checkable
class LibrarySync(Protocol):
    """Sync backend used by the Media MCP tools.

    ``token`` is the verified MCP access token of the caller. The in-process adapter
    maps it to a service context with the tool's own sync grant; the remote adapter
    forwards the raw bearer value so the business API re-verifies the caller.
    """

    async def create_plan(self, token: Any, *, request_key: str) -> dict[str, Any]: ...

    async def apply_plan(
        self,
        token: Any,
        *,
        preview_id: str,
        plan_digest: str,
        request_key: str,
    ) -> dict[str, Any]: ...


class MCPLibrarySyncTools:
    def __init__(self, sync: LibrarySync) -> None:
        self._sync = sync

    async def library_sync_preview(self, token: Any, *, request_key: str) -> CallToolResult:
        return _success(await self._sync.create_plan(token, request_key=request_key))

    async def library_sync_apply(
        self,
        token: Any,
        *,
        preview_id: str,
        plan_digest: str,
        request_key: str,
    ) -> CallToolResult:
        return _success(
            await self._sync.apply_plan(
                token,
                preview_id=preview_id,
                plan_digest=plan_digest,
                request_key=request_key,
            )
        )


def register_sync_tools(server: MCPServer, sync: LibrarySync) -> None:
    tools = MCPLibrarySyncTools(sync)
    preview_annotations = ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )
    apply_annotations = ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )

    async def call_tool(
        required_scope: str, operation: Any, *args: Any, **kwargs: Any
    ) -> CallToolResult:
        token = get_access_token()
        if token is None:
            raise MCPBusinessToolFailure("authentication_required")
        # Independent authorization: each sync tool requires its own delegated scope.
        if required_scope not in token.scopes:
            raise MCPBusinessToolFailure("permission_denied")
        try:
            return cast(CallToolResult, await operation(token, *args, **kwargs))
        except MediaReadError as exc:
            raise MCPBusinessToolFailure(exc.code) from None
        except ServiceError as exc:
            raise MCPBusinessToolFailure(exc.code) from None

    @server.tool(
        name=LIBRARY_SYNC_PREVIEW_TOOL,
        title="Preview a Bangumi library sync",
        description=(
            "Build an import-only plan from the user's connected Bangumi collection. "
            "The backend resolves the connected account from the caller's session; no "
            "binding identifier is required. Returns counts, the plan digest and a "
            "bounded sample of importable, differing and manual items. It never writes "
            "local Library data."
        ),
        annotations=preview_annotations,
        structured_output=False,
    )
    async def library_sync_preview(
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description=(
                    "Caller-generated idempotency key for this sync attempt; generate a new "
                    "one for a new preview and reuse the same one only when retrying it."
                ),
            ),
        ],
    ) -> CallToolResult:
        return await call_tool(
            SYNC_PREVIEW_SCOPE,
            tools.library_sync_preview,
            request_key=request_key,
        )

    @server.tool(
        name=LIBRARY_SYNC_APPLY_TOOL,
        title="Apply a Bangumi library sync plan",
        description=(
            "Confirm the previously previewed import plan once and import only its new "
            "entries. Reuse the same request key when retrying so a timeout cannot create "
            "duplicates."
        ),
        annotations=apply_annotations,
        structured_output=False,
    )
    async def library_sync_apply(
        preview_id: Annotated[str, Field(min_length=1, max_length=128)],
        plan_digest: Annotated[str, Field(min_length=1, max_length=128)],
        request_key: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> CallToolResult:
        return await call_tool(
            SYNC_APPLY_SCOPE,
            tools.library_sync_apply,
            preview_id=preview_id,
            plan_digest=plan_digest,
            request_key=request_key,
        )
