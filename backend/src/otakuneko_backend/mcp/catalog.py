"""Media MCP wire contract: envelopes, error translation and read-only tools.

The deterministic read projections live in :mod:`otakuneko_services.media_reads`
because they are a business capability shared with the browser API. This module
only owns MCP-specific concerns: the JSON envelope, the response-size cap and the
translation of business error codes onto the stable MCP error vocabulary.

Two read backends satisfy :class:`MediaReads`:

* :class:`LocalMediaReads` runs the business services in-process (tests, and a
  host that already owns the composition root);
* :class:`otakuneko_backend.mcp.business_client.RemoteMediaReads` forwards the
  caller's verified token to the trusted internal business API, which is the
  production Media MCP path.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from mcp.types import CallToolResult

from otakuneko_backend.mcp.tool_results import (
    MCPToolEnvelope,
    error_tool_result,
    make_tool_result,
)
from otakuneko_services.media_reads import (
    MAX_READ_ITEMS,
    MediaReadService,
)
from otakuneko_services.media_reads import (
    project_broadcasts as project_broadcasts,
)
from otakuneko_services.media_reads import project_details as project_details
from otakuneko_services.media_reads import project_history as project_history
from otakuneko_services.media_reads import project_library_page as project_library_page
from otakuneko_services.media_reads import project_library_query as project_library_query
from otakuneko_services.media_reads import project_library_stats as project_library_stats
from otakuneko_services.media_reads import project_media_batch as project_media_batch
from otakuneko_services.media_reads import project_progress as project_progress
from otakuneko_services.media_reads import project_relations as project_relations
from otakuneko_services.media_reads import project_search as project_search
from otakuneko_services.read_errors import safe_error_code as safe_error_code

MAX_RESULT_BYTES = 32 * 1024
MAX_TOOL_ITEMS = MAX_READ_ITEMS


def _success(data: dict[str, Any]) -> CallToolResult:
    envelope = MCPToolEnvelope(ok=True, data=data)
    if len(envelope.model_dump_json().encode("utf-8")) > MAX_RESULT_BYTES:
        return error_tool_result("result_too_large")
    return make_tool_result(envelope, is_error=False)


class MediaReadError(Exception):
    """A read backend could not satisfy the request; ``code`` is MCP-safe."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = safe_error_code(code)


@runtime_checkable
class MediaReads(Protocol):
    """Read backend used by the Media MCP tools.

    ``token`` is the verified MCP access token of the caller. The in-process
    backend maps it to a service context; the remote backend forwards its raw
    bearer value so the business API re-verifies the caller itself.
    """

    async def search(
        self,
        token: Any,
        query: str,
        *,
        media_types: list[str] | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]: ...

    async def get_detail(self, token: Any, media_id: str) -> dict[str, Any]: ...

    async def get_relations(self, token: Any, media_id: str) -> dict[str, Any]: ...

    async def get_broadcasts(self, token: Any, media_id: str) -> dict[str, Any]: ...

    async def list_library(
        self,
        token: Any,
        *,
        status: str | None = None,
        query: str | None = None,
        limit: int = 20,
        after: str | None = None,
    ) -> dict[str, Any]: ...

    async def query_library(
        self,
        token: Any,
        *,
        statuses: list[str] | None = None,
        tags: list[str] | None = None,
        min_rating: int | None = None,
        max_rating: int | None = None,
        media_types: list[str] | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
        updated_from: str | None = None,
        updated_to: str | None = None,
        limit: int = 50,
        after: str | None = None,
    ) -> dict[str, Any]: ...

    async def library_stats(self, token: Any) -> dict[str, Any]: ...

    async def media_batch(self, token: Any, media_ids: list[str]) -> dict[str, Any]: ...

    async def history(
        self,
        token: Any,
        *,
        media_id: str | None = None,
        after_sequence: int = 0,
        limit: int = 50,
        event_types: list[str] | None = None,
    ) -> dict[str, Any]: ...

    async def progress(self, token: Any, media_id: str) -> dict[str, Any]: ...

    async def providers_payload(self, token: Any | None = None) -> dict[str, Any]: ...


class LocalMediaReads:
    """In-process backend: maps the MCP token to a service context directly."""

    def __init__(
        self,
        media_reads: MediaReadService,
        identity_mapper: Any,
        provider_manager: Any,
    ) -> None:
        self._media_reads = media_reads
        self._identity_mapper = identity_mapper
        self._provider_manager = provider_manager

    def _context(self, token: Any) -> Any:
        return self._identity_mapper.context_for(token)

    async def search(
        self,
        token: Any,
        query: str,
        *,
        media_types: list[str] | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        return await self._media_reads.search(
            self._context(token),
            query,
            media_types=media_types,
            limit=limit,
            cursor=cursor,
        )

    async def get_detail(self, token: Any, media_id: str) -> dict[str, Any]:
        return await self._media_reads.get_detail(self._context(token), media_id)

    async def get_relations(self, token: Any, media_id: str) -> dict[str, Any]:
        return await self._media_reads.get_relations(self._context(token), media_id)

    async def get_broadcasts(self, token: Any, media_id: str) -> dict[str, Any]:
        return await self._media_reads.get_broadcasts(self._context(token), media_id)

    async def list_library(
        self,
        token: Any,
        *,
        status: str | None = None,
        query: str | None = None,
        limit: int = 20,
        after: str | None = None,
    ) -> dict[str, Any]:
        return await self._media_reads.list_library(
            self._context(token),
            status=status,
            query=query,
            limit=limit,
            after=after,
        )

    async def query_library(
        self,
        token: Any,
        *,
        statuses: list[str] | None = None,
        tags: list[str] | None = None,
        min_rating: int | None = None,
        max_rating: int | None = None,
        media_types: list[str] | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
        updated_from: str | None = None,
        updated_to: str | None = None,
        limit: int = 50,
        after: str | None = None,
    ) -> dict[str, Any]:
        return await self._media_reads.query_library(
            self._context(token),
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

    async def library_stats(self, token: Any) -> dict[str, Any]:
        return await self._media_reads.library_stats(self._context(token))

    async def media_batch(self, token: Any, media_ids: list[str]) -> dict[str, Any]:
        return await self._media_reads.media_batch(self._context(token), media_ids)

    async def history(
        self,
        token: Any,
        *,
        media_id: str | None = None,
        after_sequence: int = 0,
        limit: int = 50,
        event_types: list[str] | None = None,
    ) -> dict[str, Any]:
        return await self._media_reads.history(
            self._context(token),
            media_id=media_id,
            after_sequence=after_sequence,
            limit=limit,
            event_types=event_types,
        )

    async def progress(self, token: Any, media_id: str) -> dict[str, Any]:
        return await self._media_reads.progress(self._context(token), media_id)

    async def providers_payload(self, token: Any | None = None) -> dict[str, Any]:
        from otakuneko_backend.provider_directory import data_sources_resource_payload

        return data_sources_resource_payload(self._provider_manager)


class MCPReadTools:
    def __init__(self, reads: MediaReads) -> None:
        self._reads = reads

    async def media_search(
        self,
        token: Any,
        query: str,
        *,
        media_types: list[str] | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> CallToolResult:
        return _success(
            await self._reads.search(
                token,
                query,
                media_types=media_types,
                limit=limit,
                cursor=cursor,
            )
        )

    async def media_get_detail(self, token: Any, media_id: str) -> CallToolResult:
        return _success(await self._reads.get_detail(token, media_id))

    async def media_get_relations(self, token: Any, media_id: str) -> CallToolResult:
        return _success(await self._reads.get_relations(token, media_id))

    async def media_get_broadcasts(self, token: Any, media_id: str) -> CallToolResult:
        return _success(await self._reads.get_broadcasts(token, media_id))

    async def library_list(
        self,
        token: Any,
        *,
        status: str | None = None,
        query: str | None = None,
        limit: int = 20,
        after: str | None = None,
    ) -> CallToolResult:
        return _success(
            await self._reads.list_library(
                token,
                status=status,
                query=query,
                limit=limit,
                after=after,
            )
        )

    async def library_query(
        self,
        token: Any,
        *,
        statuses: list[str] | None = None,
        tags: list[str] | None = None,
        min_rating: int | None = None,
        max_rating: int | None = None,
        media_types: list[str] | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
        updated_from: str | None = None,
        updated_to: str | None = None,
        limit: int = 50,
        after: str | None = None,
    ) -> CallToolResult:
        return _success(
            await self._reads.query_library(
                token,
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
        )

    async def library_stats(self, token: Any) -> CallToolResult:
        return _success(await self._reads.library_stats(token))

    async def media_batch_get(self, token: Any, media_ids: list[str]) -> CallToolResult:
        return _success(await self._reads.media_batch(token, media_ids))

    async def library_history(
        self,
        token: Any,
        *,
        media_id: str | None = None,
        after_sequence: int = 0,
        limit: int = 50,
        event_types: list[str] | None = None,
    ) -> CallToolResult:
        return _success(
            await self._reads.history(
                token,
                media_id=media_id,
                after_sequence=after_sequence,
                limit=limit,
                event_types=event_types,
            )
        )

    async def progress_get(self, token: Any, media_id: str) -> CallToolResult:
        return _success(await self._reads.progress(token, media_id))
