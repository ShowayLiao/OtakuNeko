from __future__ import annotations

from typing import Annotated, Any, cast

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from otakuneko_backend.mcp.catalog import (
    MCPReadTools,
    MediaReadError,
    MediaReads,
    safe_error_code,
)
from otakuneko_services.contracts import ServiceError


class MCPBusinessToolFailure(ToolError):
    def __init__(self, code: str) -> None:
        self.code = safe_error_code(code)
        super().__init__(self.code)


def register_read_tools(server: MCPServer, reads: MediaReads) -> None:
    tools = MCPReadTools(reads)
    annotations = ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )

    async def call_tool(operation: Any, *args: Any, **kwargs: Any) -> CallToolResult:
        token = get_access_token()
        if token is None:
            raise MCPBusinessToolFailure("authentication_required")
        try:
            return cast(CallToolResult, await operation(token, *args, **kwargs))
        except MediaReadError as exc:
            raise MCPBusinessToolFailure(exc.code) from None
        except ServiceError as exc:
            raise MCPBusinessToolFailure(exc.code) from None

    @server.tool(
        name="media_search",
        title="Search media",
        description="Search the local media catalog. This tool never queries external providers.",
        annotations=annotations,
        structured_output=False,
    )
    async def media_search(
        query: Annotated[str, Field(min_length=1, max_length=200)],
        media_types: Annotated[
            list[Annotated[str, Field(max_length=32)]] | None,
            Field(max_length=5),
        ] = None,
        limit: Annotated[int, Field(ge=1, le=20)] = 20,
        cursor: Annotated[str | None, Field(max_length=512)] = None,
    ) -> CallToolResult:
        return await call_tool(
            tools.media_search,
            query,
            media_types=media_types,
            limit=limit,
            cursor=cursor,
        )

    @server.tool(
        name="media_get_detail",
        title="Get media details",
        description="Read allowlisted catalog details for one media identifier.",
        annotations=annotations,
        structured_output=False,
    )
    async def media_get_detail(
        media_id: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> CallToolResult:
        return await call_tool(tools.media_get_detail, media_id)

    @server.tool(
        name="media_get_relations",
        title="Get media relations",
        description="Read allowlisted related media for one media identifier.",
        annotations=annotations,
        structured_output=False,
    )
    async def media_get_relations(
        media_id: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> CallToolResult:
        return await call_tool(tools.media_get_relations, media_id)

    @server.tool(
        name="media_get_broadcasts",
        title="Get media broadcasts",
        description="Read source broadcast/airing slots for one media identifier.",
        annotations=annotations,
        structured_output=False,
    )
    async def media_get_broadcasts(
        media_id: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> CallToolResult:
        return await call_tool(tools.media_get_broadcasts, media_id)

    @server.tool(
        name="library_list",
        title="List Library items",
        description=(
            "List the authenticated user's local Library items; status is one of "
            "planned, in_progress, completed, on_hold, dropped. An empty filtered result "
            "only means nothing matched the active filters, not that the Library is empty "
            "or data was lost. Pass the returned local media_id (not library_item_id) when "
            "updating an item with library_update."
        ),
        annotations=annotations,
        structured_output=False,
    )
    async def library_list(
        status: Annotated[str | None, Field(max_length=32)] = None,
        query: Annotated[str | None, Field(max_length=200)] = None,
        limit: Annotated[int, Field(ge=1, le=20)] = 20,
        after: Annotated[str | None, Field(max_length=512)] = None,
    ) -> CallToolResult:
        return await call_tool(
            tools.library_list,
            status=status,
            query=query,
            limit=limit,
            after=after,
        )

    @server.tool(
        name="library_query",
        title="Query Library items",
        description=(
            "Query the authenticated user's Library with bounded filters "
            "(status, rating range, tags, media type, timestamps). statuses are "
            "planned/in_progress/completed/on_hold/dropped; media types are "
            "anime/manga/movie/tv/book/game/music/other. An empty filtered result only "
            "means nothing matched the active filters, not that the Library is empty or "
            "data was lost. Pass the returned local media_id (not library_item_id) when "
            "updating an item with library_update."
        ),
        annotations=annotations,
        structured_output=False,
    )
    async def library_query(
        statuses: Annotated[
            list[Annotated[str, Field(max_length=32)]] | None,
            Field(max_length=5),
        ] = None,
        tags: Annotated[
            list[Annotated[str, Field(max_length=64)]] | None,
            Field(max_length=32),
        ] = None,
        min_rating: Annotated[int | None, Field(ge=0, le=10)] = None,
        max_rating: Annotated[int | None, Field(ge=0, le=10)] = None,
        media_types: Annotated[
            list[Annotated[str, Field(max_length=32)]] | None,
            Field(max_length=8),
        ] = None,
        created_from: Annotated[str | None, Field(max_length=64)] = None,
        created_to: Annotated[str | None, Field(max_length=64)] = None,
        updated_from: Annotated[str | None, Field(max_length=64)] = None,
        updated_to: Annotated[str | None, Field(max_length=64)] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
        after: Annotated[str | None, Field(max_length=512)] = None,
    ) -> CallToolResult:
        return await call_tool(
            tools.library_query,
            statuses=statuses,
            tags=tags,
            min_rating=min_rating,
            max_rating=max_rating,
            media_types=media_types,
            created_from=created_from,
            created_to=created_to,
            updated_from=updated_from,
            updated_to=updated_to,
            limit=limit,
            after=after,
        )

    @server.tool(
        name="library_stats",
        title="Summarize Library",
        description=(
            "Return bounded aggregate statistics for the authenticated user's Library "
            "(status counts, rating histogram, average, top tags)."
        ),
        annotations=annotations,
        structured_output=False,
    )
    async def library_stats() -> CallToolResult:
        return await call_tool(tools.library_stats)

    @server.tool(
        name="media_batch_get",
        title="Batch read media metadata",
        description=(
            "Read bounded public/self-visible media metadata for up to 50 media identifiers."
        ),
        annotations=annotations,
        structured_output=False,
    )
    async def media_batch_get(
        media_ids: Annotated[
            list[Annotated[str, Field(min_length=1, max_length=64)]],
            Field(min_length=1, max_length=50),
        ],
    ) -> CallToolResult:
        return await call_tool(tools.media_batch_get, media_ids)

    @server.tool(
        name="library_history",
        title="Read Library history",
        description=(
            "Read the authenticated user's append-only Library business events "
            "incrementally by sequence cursor."
        ),
        annotations=annotations,
        structured_output=False,
    )
    async def library_history(
        media_id: Annotated[str | None, Field(max_length=128)] = None,
        after_sequence: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
        event_types: Annotated[
            list[Annotated[str, Field(max_length=64)]] | None,
            Field(max_length=16),
        ] = None,
    ) -> CallToolResult:
        return await call_tool(
            tools.library_history,
            media_id=media_id,
            after_sequence=after_sequence,
            limit=limit,
            event_types=event_types,
        )

    @server.tool(
        name="progress_get",
        title="Get progress",
        description="Read typed progress for one media item in the authenticated user's Library.",
        annotations=annotations,
        structured_output=False,
    )
    async def progress_get(
        media_id: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> CallToolResult:
        return await call_tool(tools.progress_get, media_id)
