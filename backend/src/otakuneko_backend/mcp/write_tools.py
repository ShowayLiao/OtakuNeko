"""Controlled local-write tools for the Media MCP.

These tools change only the owner's local Library and Progress data. Every call runs
through the business services' authorization, revision checks and idempotency keys, and
each tool requires its own delegated scope: a plain library or progress token cannot
write. The model never passes the access token itself; the verified MCP token is read
from the request context and forwarded to the in-process or remote write adapter.
"""

from __future__ import annotations

from typing import Annotated, Any, Protocol, cast, runtime_checkable

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from otakuneko_backend.mcp.catalog import MediaReadError, _success
from otakuneko_backend.mcp.tools import MCPBusinessToolFailure
from otakuneko_services.contracts import (
    CALENDAR_EVENT_WRITE_SCOPE,
    LIBRARY_COLLECT_SCOPE,
    LIBRARY_ITEM_WRITE_SCOPE,
    PLAN_WRITE_SCOPE,
    PROGRESS_RECORD_WRITE_SCOPE,
    ServiceError,
)

LIBRARY_ADD_TOOL = "library_add"
LIBRARY_COLLECT_TOOL = "library_collect"
LIBRARY_UPDATE_TOOL = "library_update"
LIBRARY_REMOVE_TOOL = "library_remove"
PROGRESS_RECORD_TOOL = "progress_record"
PROGRESS_SET_UNITS_TOOL = "progress_set_units"
PROGRESS_DELETE_TOOL = "progress_delete"
PLAN_CREATE_TOOL = "plan_create"
PLAN_UPDATE_TOOL = "plan_update"
PLAN_DELETE_TOOL = "plan_delete"
CALENDAR_CREATE_TOOL = "calendar_create"
CALENDAR_UPDATE_TOOL = "calendar_update"
CALENDAR_CANCEL_TOOL = "calendar_cancel"

# The business services raise fine-grained failure codes. The MCP wire contract
# exposes a smaller, stable set the model can reason about, so every write tool
# normalizes before turning the error into a tool result.
_PASSTHROUGH_WRITE_ERROR_CODES = frozenset(
    {"not_found", "permission_denied", "authentication_required", "conflict"}
)
_WRITE_ERROR_CODE_MAP = {
    "invalid_arguments": "invalid_arguments",
    "invalid_external_ref": "invalid_arguments",
    "invalid_request": "invalid_arguments",
    "invalid_library_item": "invalid_arguments",
    "unknown_provider": "invalid_arguments",
    "unsupported": "invalid_arguments",
    "storage_policy_blocked": "invalid_arguments",
    "provider_unavailable": "upstream_unavailable",
    "provider_capability_unavailable": "upstream_unavailable",
    "source_disabled": "upstream_unavailable",
    "media_materialization_failed": "upstream_unavailable",
    "request_in_progress": "conflict",
    "request_key_reused": "conflict",
    "revision_mismatch": "conflict",
    "revision_conflict": "conflict",
    "duplicate_library_item": "conflict",
}


def _normalize_write_error_code(code: str) -> str:
    if code in _PASSTHROUGH_WRITE_ERROR_CODES:
        return code
    return _WRITE_ERROR_CODE_MAP.get(code, "internal_error")


@runtime_checkable
class LibraryWrites(Protocol):
    """Local-write backend used by the Media MCP tools.

    ``token`` is the verified MCP access token of the caller. The in-process adapter
    maps it to a service context with the tool's own write grant plus the read scopes
    its read-modify-write sequence needs; the remote adapter forwards the raw bearer
    value so the business API re-verifies the caller.
    """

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
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    async def remove(self, token: Any, *, media_id: str, request_key: str) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    async def record_progress(
        self,
        token: Any,
        *,
        media_id: str,
        watched_count: int,
        unit_kind: str,
        total_units: int | None,
        request_key: str,
    ) -> dict[str, Any]: ...

    async def set_unit_states(
        self,
        token: Any,
        *,
        media_id: str,
        unit_kind: str,
        units: list[dict[str, Any]],
        request_key: str,
    ) -> dict[str, Any]: ...

    async def delete_progress(
        self, token: Any, *, media_id: str, unit_kind: str, request_key: str
    ) -> dict[str, Any]: ...


class MCPLibraryWriteTools:
    def __init__(self, writes: LibraryWrites) -> None:
        self._writes = writes

    async def library_add(
        self,
        token: Any,
        *,
        media_id: str,
        status: str,
        rating: int | None,
        notes: str | None,
        tags: list[str] | None,
        request_key: str,
    ) -> CallToolResult:
        return _success(
            await self._writes.add(
                token,
                media_id=media_id,
                status=status,
                rating=rating,
                notes=notes,
                tags=tags,
                request_key=request_key,
            )
        )

    async def library_update(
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
    ) -> CallToolResult:
        return _success(
            await self._writes.update(
                token,
                media_id=media_id,
                status=status,
                rating=rating,
                notes=notes,
                tags=tags,
                custom_title=custom_title,
                pinned=pinned,
                request_key=request_key,
            )
        )

    async def library_remove(
        self, token: Any, *, media_id: str, request_key: str
    ) -> CallToolResult:
        return _success(
            await self._writes.remove(token, media_id=media_id, request_key=request_key)
        )

    async def library_collect(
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
    ) -> CallToolResult:
        return _success(
            await self._writes.collect(
                token,
                provider=provider,
                entity_type=entity_type,
                external_id=external_id,
                status=status,
                rating=rating,
                notes=notes,
                tags=tags,
                request_key=request_key,
            )
        )

    async def progress_record(
        self,
        token: Any,
        *,
        media_id: str,
        watched_count: int,
        unit_kind: str,
        total_units: int | None,
        request_key: str,
    ) -> CallToolResult:
        return _success(
            await self._writes.record_progress(
                token,
                media_id=media_id,
                watched_count=watched_count,
                unit_kind=unit_kind,
                total_units=total_units,
                request_key=request_key,
            )
        )

    async def progress_set_units(
        self,
        token: Any,
        *,
        media_id: str,
        unit_kind: str,
        units: list[dict[str, Any]],
        request_key: str,
    ) -> CallToolResult:
        return _success(
            await self._writes.set_unit_states(
                token,
                media_id=media_id,
                unit_kind=unit_kind,
                units=units,
                request_key=request_key,
            )
        )

    async def progress_delete(
        self, token: Any, *, media_id: str, unit_kind: str, request_key: str
    ) -> CallToolResult:
        return _success(
            await self._writes.delete_progress(
                token, media_id=media_id, unit_kind=unit_kind, request_key=request_key
            )
        )


def register_write_tools(server: MCPServer, writes: LibraryWrites) -> None:
    tools = MCPLibraryWriteTools(writes)
    additive_annotations = ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
    destructive_annotations = ToolAnnotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=True,
        open_world_hint=False,
    )

    async def call_tool(
        required_scope: str, operation: Any, *args: Any, **kwargs: Any
    ) -> CallToolResult:
        token = get_access_token()
        if token is None:
            raise MCPBusinessToolFailure("authentication_required")
        # Independent authorization: each write tool requires its own delegated scope.
        if required_scope not in token.scopes:
            raise MCPBusinessToolFailure("permission_denied")
        try:
            return cast(CallToolResult, await operation(token, *args, **kwargs))
        except MediaReadError as exc:
            raise MCPBusinessToolFailure(_normalize_write_error_code(exc.code)) from None
        except ServiceError as exc:
            raise MCPBusinessToolFailure(_normalize_write_error_code(exc.code)) from None

    @server.tool(
        name=LIBRARY_ADD_TOOL,
        title="Add a media to the local Library",
        description=(
            "Add one catalog media entry to the owner's local Library and set its watch "
            "status. This is the operation behind 'add this show to planned'. media_id "
            "comes from media_search or library_query; it is not a provider or Bangumi id. "
            "Generate a new request_key and reuse the same one only when retrying."
        ),
        annotations=additive_annotations,
        structured_output=False,
    )
    async def library_add(
        media_id: Annotated[
            str,
            Field(min_length=1, max_length=128, description="OtakuNeko catalog media id."),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this add attempt.",
            ),
        ],
        status: Annotated[
            str,
            Field(
                max_length=32,
                description="planned, in_progress, completed, on_hold or dropped.",
            ),
        ] = "planned",
        rating: Annotated[
            int | None, Field(ge=0, le=10, description="Optional personal score from 0 to 10.")
        ] = None,
        notes: Annotated[
            str | None, Field(max_length=16384, description="Optional private notes.")
        ] = None,
        tags: Annotated[list[str] | None, Field(description="Optional personal tags.")] = None,
    ) -> CallToolResult:
        return await call_tool(
            LIBRARY_ITEM_WRITE_SCOPE,
            tools.library_add,
            media_id=media_id,
            status=status,
            rating=rating,
            notes=notes,
            tags=tags,
            request_key=request_key,
        )

    @server.tool(
        name=LIBRARY_UPDATE_TOOL,
        title="Update a collected media",
        description=(
            "Change the watch status, score, notes, tags, custom title or pin state of a "
            "media already in the owner's Library. At least one field must be supplied. "
            "media_id must be the local media_id returned by library_list, library_query "
            "or media_search; do not pass library_item_id or an external provider/Bangumi "
            "id (those fail with not_found). "
            "The backend reads the current revision and rejects a stale write instead of "
            "overwriting newer changes; retry with the same request_key only."
        ),
        annotations=additive_annotations,
        structured_output=False,
    )
    async def library_update(
        media_id: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description=(
                    "Local OtakuNeko catalog media_id from library_list, library_query or "
                    "media_search (not library_item_id or an external provider/Bangumi id)."
                ),
            ),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this update attempt.",
            ),
        ],
        status: Annotated[
            str | None,
            Field(
                max_length=32,
                description="New status: planned, in_progress, completed, on_hold or dropped.",
            ),
        ] = None,
        rating: Annotated[
            int | None, Field(ge=0, le=10, description="New personal score from 0 to 10.")
        ] = None,
        notes: Annotated[
            str | None, Field(max_length=16384, description="New private notes.")
        ] = None,
        tags: Annotated[list[str] | None, Field(description="Replacement personal tags.")] = None,
        custom_title: Annotated[
            str | None,
            Field(min_length=1, max_length=512, description="Optional custom display title."),
        ] = None,
        pinned: Annotated[bool | None, Field(description="Pin or unpin the Library entry.")] = None,
    ) -> CallToolResult:
        return await call_tool(
            LIBRARY_ITEM_WRITE_SCOPE,
            tools.library_update,
            media_id=media_id,
            status=status,
            rating=rating,
            notes=notes,
            tags=tags,
            custom_title=custom_title,
            pinned=pinned,
            request_key=request_key,
        )

    @server.tool(
        name=LIBRARY_REMOVE_TOOL,
        title="Remove a media from the local Library",
        description=(
            "Remove one media entry from the owner's local Library. This is destructive: "
            "confirm with the user before calling it. Retry only with the same request_key."
        ),
        annotations=destructive_annotations,
        structured_output=False,
    )
    async def library_remove(
        media_id: Annotated[
            str,
            Field(min_length=1, max_length=128, description="OtakuNeko catalog media id."),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this removal attempt.",
            ),
        ],
    ) -> CallToolResult:
        return await call_tool(
            LIBRARY_ITEM_WRITE_SCOPE,
            tools.library_remove,
            media_id=media_id,
            request_key=request_key,
        )

    @server.tool(
        name=PROGRESS_RECORD_TOOL,
        title="Record episodic viewing progress",
        description=(
            "Set how far the owner has watched an episodic media entry, for example "
            "'watched up to episode 5'. The media must already be in the Library; call "
            "library_add first when it is not. When per-episode states were recorded "
            "separately, use progress_set_units instead. Retry only with the same "
            "request_key."
        ),
        annotations=additive_annotations,
        structured_output=False,
    )
    async def progress_record(
        media_id: Annotated[
            str,
            Field(min_length=1, max_length=128, description="OtakuNeko catalog media id."),
        ],
        watched_count: Annotated[
            int, Field(ge=0, description="Number of episodes/volumes/chapters watched.")
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this progress attempt.",
            ),
        ],
        unit_kind: Annotated[
            str,
            Field(max_length=16, description="episode, volume or chapter; defaults to episode."),
        ] = "episode",
        total_units: Annotated[
            int | None,
            Field(ge=1, description="Optional total unit count; inferred when already recorded."),
        ] = None,
    ) -> CallToolResult:
        return await call_tool(
            PROGRESS_RECORD_WRITE_SCOPE,
            tools.progress_record,
            media_id=media_id,
            watched_count=watched_count,
            unit_kind=unit_kind,
            total_units=total_units,
            request_key=request_key,
        )

    @server.tool(
        name=PROGRESS_SET_UNITS_TOOL,
        title="Record per-episode states",
        description=(
            "Record the exact watched/read/played/skipped state of individual episodes, "
            "volumes or chapters of one media entry. The media must already be in the "
            "Library. Use progress_record for a single watched count. Retry only with the "
            "same request_key."
        ),
        annotations=additive_annotations,
        structured_output=False,
    )
    async def progress_set_units(
        media_id: Annotated[
            str,
            Field(min_length=1, max_length=128, description="OtakuNeko catalog media id."),
        ],
        unit_kind: Annotated[str, Field(max_length=16, description="episode, volume or chapter.")],
        units: Annotated[
            list[dict[str, Any]],
            Field(
                description=(
                    "Per-unit states: each item has unit_media_id, state (watched, read, "
                    "played or skipped) and optional position object."
                )
            ),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this unit-state attempt.",
            ),
        ],
    ) -> CallToolResult:
        return await call_tool(
            PROGRESS_RECORD_WRITE_SCOPE,
            tools.progress_set_units,
            media_id=media_id,
            unit_kind=unit_kind,
            units=units,
            request_key=request_key,
        )

    @server.tool(
        name=PROGRESS_DELETE_TOOL,
        title="Delete one progress record",
        description=(
            "Delete the owner's stored progress record for one media entry and unit kind. "
            "This is destructive: confirm with the user before calling it. Retry only with "
            "the same request_key."
        ),
        annotations=destructive_annotations,
        structured_output=False,
    )
    async def progress_delete(
        media_id: Annotated[
            str,
            Field(min_length=1, max_length=128, description="OtakuNeko catalog media id."),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this deletion attempt.",
            ),
        ],
        unit_kind: Annotated[
            str,
            Field(max_length=16, description="episode, volume or chapter; defaults to episode."),
        ] = "episode",
    ) -> CallToolResult:
        return await call_tool(
            PROGRESS_RECORD_WRITE_SCOPE,
            tools.progress_delete,
            media_id=media_id,
            unit_kind=unit_kind,
            request_key=request_key,
        )

    @server.tool(
        name=LIBRARY_COLLECT_TOOL,
        title="Collect an external candidate into the local Library",
        description=(
            "Collect one external media candidate from a read-only platform search into "
            "the owner's local Library: the server resolves the provider external "
            "identity, materializes the media through the trusted provider lookup when it "
            "is not present yet, and adds it with the requested watch status. provider, "
            "entity_type and external_id come from a read-only platform search tool (for "
            "example bangumi_api); they are not a local media_id. Use the provider's "
            "external entity type exactly as that search tool reports it (bangumi: subject; "
            "tmdb: movie or tv); catalog entity kinds such as work or series are not "
            "provider reference types. Confirm the candidate "
            "through that read-only search before collecting; this is a usage "
            "requirement, not a server-side check. Use library_add when a local media_id "
            "already exists. Every call requires explicit user approval. Generate a new "
            "request_key; reuse the same key only when retrying this exact collect."
        ),
        annotations=additive_annotations,
        structured_output=False,
    )
    async def library_collect(
        provider: Annotated[
            str,
            Field(
                min_length=1,
                max_length=64,
                description="External provider id returned by the search tool.",
            ),
        ],
        entity_type: Annotated[
            str,
            Field(
                min_length=1,
                max_length=64,
                description=(
                    "Provider external entity type returned by the search tool "
                    "(bangumi: subject; tmdb: movie or tv)."
                ),
            ),
        ],
        external_id: Annotated[
            str,
            Field(
                min_length=1,
                max_length=256,
                description="Provider external id returned by the search tool.",
            ),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this collect attempt.",
            ),
        ],
        status: Annotated[
            str,
            Field(
                max_length=32,
                description="planned, in_progress, completed, on_hold or dropped.",
            ),
        ] = "planned",
        rating: Annotated[
            int | None, Field(ge=0, le=10, description="Optional personal score from 0 to 10.")
        ] = None,
        notes: Annotated[
            str | None, Field(max_length=16384, description="Optional private notes.")
        ] = None,
        tags: Annotated[
            list[Annotated[str, Field(max_length=64)]] | None,
            Field(
                max_length=32,
                description="Optional personal tags (at most 32, each up to 64 characters).",
            ),
        ] = None,
    ) -> CallToolResult:
        return await call_tool(
            LIBRARY_COLLECT_SCOPE,
            tools.library_collect,
            provider=provider,
            entity_type=entity_type,
            external_id=external_id,
            status=status,
            rating=rating,
            notes=notes,
            tags=tags,
            request_key=request_key,
        )


@runtime_checkable
class CalendarWrites(Protocol):
    """Local Media Plan and Calendar writes used by the controlled write tools."""

    async def create_plan(
        self,
        token: Any,
        *,
        media_id: str,
        plan_kind: str,
        payload: dict[str, Any],
        request_key: str,
    ) -> dict[str, Any]: ...

    async def update_plan(
        self,
        token: Any,
        *,
        plan_id: str,
        patch: dict[str, Any],
        request_key: str,
    ) -> dict[str, Any]: ...

    async def delete_plan(
        self, token: Any, *, plan_id: str, request_key: str
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    async def update_event(
        self,
        token: Any,
        *,
        entry_id: str,
        patch: dict[str, Any],
        request_key: str,
    ) -> dict[str, Any]: ...

    async def cancel_event(
        self, token: Any, *, entry_id: str, request_key: str
    ) -> dict[str, Any]: ...


class MCPCalendarWriteTools:
    def __init__(self, writes: CalendarWrites) -> None:
        self._writes = writes

    async def plan_create(
        self,
        token: Any,
        *,
        media_id: str,
        plan_kind: str,
        payload: dict[str, Any],
        request_key: str,
    ) -> CallToolResult:
        return _success(
            await self._writes.create_plan(
                token,
                media_id=media_id,
                plan_kind=plan_kind,
                payload=payload,
                request_key=request_key,
            )
        )

    async def plan_update(
        self,
        token: Any,
        *,
        plan_id: str,
        patch: dict[str, Any],
        request_key: str,
    ) -> CallToolResult:
        return _success(
            await self._writes.update_plan(
                token, plan_id=plan_id, patch=patch, request_key=request_key
            )
        )

    async def plan_delete(self, token: Any, *, plan_id: str, request_key: str) -> CallToolResult:
        return _success(
            await self._writes.delete_plan(token, plan_id=plan_id, request_key=request_key)
        )

    async def calendar_create(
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
    ) -> CallToolResult:
        return _success(
            await self._writes.create_event(
                token,
                title=title,
                starts_at=starts_at,
                timezone=timezone,
                media_id=media_id,
                media_plan_id=media_plan_id,
                ends_at=ends_at,
                recurrence_rule=recurrence_rule,
                request_key=request_key,
            )
        )

    async def calendar_update(
        self,
        token: Any,
        *,
        entry_id: str,
        patch: dict[str, Any],
        request_key: str,
    ) -> CallToolResult:
        return _success(
            await self._writes.update_event(
                token, entry_id=entry_id, patch=patch, request_key=request_key
            )
        )

    async def calendar_cancel(
        self, token: Any, *, entry_id: str, request_key: str
    ) -> CallToolResult:
        return _success(
            await self._writes.cancel_event(token, entry_id=entry_id, request_key=request_key)
        )


def register_calendar_write_tools(server: MCPServer, writes: CalendarWrites) -> None:
    tools = MCPCalendarWriteTools(writes)
    additive_annotations = ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
    destructive_annotations = ToolAnnotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=True,
        open_world_hint=False,
    )

    async def call_tool(
        required_scope: str, operation: Any, *args: Any, **kwargs: Any
    ) -> CallToolResult:
        token = get_access_token()
        if token is None:
            raise MCPBusinessToolFailure("authentication_required")
        if required_scope not in token.scopes:
            raise MCPBusinessToolFailure("permission_denied")
        try:
            return cast(CallToolResult, await operation(token, *args, **kwargs))
        except MediaReadError as exc:
            raise MCPBusinessToolFailure(_normalize_write_error_code(exc.code)) from None
        except ServiceError as exc:
            raise MCPBusinessToolFailure(_normalize_write_error_code(exc.code)) from None

    @server.tool(
        name=PLAN_CREATE_TOOL,
        title="Create a Media Plan",
        description=(
            "Create one Media Plan for a catalog media entry. Use this for the owner's "
            'viewing or scheduling intent (for example "watch this title on a given day"): '
            "the plan appears in the viewing plan, while a calendar event does not. payload "
            "is the plan-specific JSON object; for a watch plan use "
            "{scheduled_date, period, episode, unit} where scheduled_date is required as "
            "YYYY-MM-DD (the weekly viewing plan filters on it). Generate a new request_key "
            "and reuse it only when retrying the same plan."
        ),
        annotations=additive_annotations,
        structured_output=False,
    )
    async def plan_create(
        media_id: Annotated[
            str,
            Field(min_length=1, max_length=128, description="OtakuNeko catalog media id."),
        ],
        plan_kind: Annotated[
            str,
            Field(min_length=1, max_length=64, description="Plan kind, for example schedule."),
        ],
        payload: Annotated[
            dict[str, Any],
            Field(description="Plan-specific JSON object; shape depends on plan_kind."),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this plan creation.",
            ),
        ],
    ) -> CallToolResult:
        return await call_tool(
            PLAN_WRITE_SCOPE,
            tools.plan_create,
            media_id=media_id,
            plan_kind=plan_kind,
            payload=payload,
            request_key=request_key,
        )

    @server.tool(
        name=PLAN_UPDATE_TOOL,
        title="Update a Media Plan",
        description=(
            "Change the kind, payload or status of one Media Plan. At least one field must "
            "be supplied. A watch plan payload must keep a valid scheduled_date (YYYY-MM-DD). "
            "The backend re-reads the current revision and rejects a stale write; retry only "
            "with the same request_key."
        ),
        annotations=additive_annotations,
        structured_output=False,
    )
    async def plan_update(
        plan_id: Annotated[
            str,
            Field(min_length=1, max_length=128, description="Media Plan id."),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this update attempt.",
            ),
        ],
        plan_kind: Annotated[
            str | None,
            Field(min_length=1, max_length=64, description="New plan kind."),
        ] = None,
        payload: Annotated[
            dict[str, Any] | None,
            Field(description="Replacement plan-specific JSON object."),
        ] = None,
        status: Annotated[
            str | None,
            Field(
                max_length=16,
                description="New status: planned, active, on_hold, completed or cancelled.",
            ),
        ] = None,
    ) -> CallToolResult:
        patch = {
            name: value
            for name, value in (
                ("plan_kind", plan_kind),
                ("payload", payload),
                ("status", status),
            )
            if value is not None
        }
        return await call_tool(
            PLAN_WRITE_SCOPE,
            tools.plan_update,
            plan_id=plan_id,
            patch=patch,
            request_key=request_key,
        )

    @server.tool(
        name=PLAN_DELETE_TOOL,
        title="Delete a Media Plan",
        description=(
            "Delete one Media Plan. This is destructive: confirm with the user before "
            "calling it. Retry only with the same request_key."
        ),
        annotations=destructive_annotations,
        structured_output=False,
    )
    async def plan_delete(
        plan_id: Annotated[
            str,
            Field(min_length=1, max_length=128, description="Media Plan id."),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this deletion attempt.",
            ),
        ],
    ) -> CallToolResult:
        return await call_tool(
            PLAN_WRITE_SCOPE,
            tools.plan_delete,
            plan_id=plan_id,
            request_key=request_key,
        )

    @server.tool(
        name=CALENDAR_CREATE_TOOL,
        title="Create a Calendar event",
        description=(
            "Create one confirmed Calendar event for the owner (stored in Calendar entries, "
            "viewable under the calendar event source in the WeeklyPlan timetable), "
            "optionally linked to a media entry or Media Plan. starts_at is an ISO-8601 "
            "date or date-time and timezone is an IANA zone. Use this for actual date/time "
            'commitments or reminders; for ordinary "watch it that day" viewing arrangements '
            "prefer plan_create so the title appears in the viewing plan. This is a local "
            "schedule write, not a provider action; retry only with the same request_key."
        ),
        annotations=additive_annotations,
        structured_output=False,
    )
    async def calendar_create(
        title: Annotated[
            str,
            Field(min_length=1, max_length=512, description="Event title."),
        ],
        starts_at: Annotated[
            str,
            Field(min_length=1, max_length=64, description="ISO-8601 start date or date-time."),
        ],
        timezone: Annotated[
            str,
            Field(
                min_length=1,
                max_length=64,
                description="IANA timezone, for example Asia/Shanghai.",
            ),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this event creation.",
            ),
        ],
        media_id: Annotated[
            str | None,
            Field(min_length=1, max_length=128, description="Optional related catalog media id."),
        ] = None,
        media_plan_id: Annotated[
            str | None,
            Field(min_length=1, max_length=128, description="Optional related Media Plan id."),
        ] = None,
        ends_at: Annotated[
            str | None,
            Field(min_length=1, max_length=64, description="Optional ISO-8601 end."),
        ] = None,
        recurrence_rule: Annotated[
            str | None,
            Field(min_length=1, max_length=1024, description="Optional RFC-5545 RRULE value."),
        ] = None,
    ) -> CallToolResult:
        return await call_tool(
            CALENDAR_EVENT_WRITE_SCOPE,
            tools.calendar_create,
            title=title,
            starts_at=starts_at,
            timezone=timezone,
            media_id=media_id,
            media_plan_id=media_plan_id,
            ends_at=ends_at,
            recurrence_rule=recurrence_rule,
            request_key=request_key,
        )

    @server.tool(
        name=CALENDAR_UPDATE_TOOL,
        title="Update a Calendar event",
        description=(
            "Change the title, schedule, timezone, media link or recurrence of one Calendar "
            "event (viewable under the calendar event source in the WeeklyPlan timetable). "
            "At least one field must be supplied; the backend re-reads the current "
            "revision and rejects a stale write. Retry only with the same request_key."
        ),
        annotations=additive_annotations,
        structured_output=False,
    )
    async def calendar_update(
        entry_id: Annotated[
            str,
            Field(min_length=1, max_length=128, description="Calendar entry id."),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this update attempt.",
            ),
        ],
        title: Annotated[
            str | None,
            Field(min_length=1, max_length=512, description="New event title."),
        ] = None,
        starts_at: Annotated[
            str | None,
            Field(min_length=1, max_length=64, description="New ISO-8601 start."),
        ] = None,
        ends_at: Annotated[
            str | None,
            Field(min_length=1, max_length=64, description="New ISO-8601 end."),
        ] = None,
        timezone: Annotated[
            str | None,
            Field(min_length=1, max_length=64, description="New IANA timezone."),
        ] = None,
        media_id: Annotated[
            str | None,
            Field(min_length=1, max_length=128, description="New related media id."),
        ] = None,
        media_plan_id: Annotated[
            str | None,
            Field(min_length=1, max_length=128, description="New related Media Plan id."),
        ] = None,
        recurrence_rule: Annotated[
            str | None,
            Field(min_length=1, max_length=1024, description="New RFC-5545 RRULE value."),
        ] = None,
    ) -> CallToolResult:
        patch = {
            name: value
            for name, value in (
                ("title", title),
                ("starts_at", starts_at),
                ("ends_at", ends_at),
                ("timezone", timezone),
                ("media_id", media_id),
                ("media_plan_id", media_plan_id),
                ("recurrence_rule", recurrence_rule),
            )
            if value is not None
        }
        return await call_tool(
            CALENDAR_EVENT_WRITE_SCOPE,
            tools.calendar_update,
            entry_id=entry_id,
            patch=patch,
            request_key=request_key,
        )

    @server.tool(
        name=CALENDAR_CANCEL_TOOL,
        title="Cancel a Calendar event",
        description=(
            "Cancel one Calendar event. This changes the owner's schedule: confirm with the "
            "user before calling it. Retry only with the same request_key."
        ),
        annotations=destructive_annotations,
        structured_output=False,
    )
    async def calendar_cancel(
        entry_id: Annotated[
            str,
            Field(min_length=1, max_length=128, description="Calendar entry id."),
        ],
        request_key: Annotated[
            str,
            Field(
                min_length=1,
                max_length=128,
                description="Caller-generated idempotency key for this cancellation.",
            ),
        ],
    ) -> CallToolResult:
        return await call_tool(
            CALENDAR_EVENT_WRITE_SCOPE,
            tools.calendar_cancel,
            entry_id=entry_id,
            request_key=request_key,
        )


__all__ = [
    "CALENDAR_CANCEL_TOOL",
    "CALENDAR_CREATE_TOOL",
    "CALENDAR_UPDATE_TOOL",
    "CalendarWrites",
    "LIBRARY_ADD_TOOL",
    "LIBRARY_COLLECT_TOOL",
    "LIBRARY_REMOVE_TOOL",
    "LIBRARY_UPDATE_TOOL",
    "LibraryWrites",
    "MCPCalendarWriteTools",
    "MCPLibraryWriteTools",
    "PLAN_CREATE_TOOL",
    "PLAN_DELETE_TOOL",
    "PLAN_UPDATE_TOOL",
    "PROGRESS_DELETE_TOOL",
    "PROGRESS_RECORD_TOOL",
    "PROGRESS_SET_UNITS_TOOL",
    "register_calendar_write_tools",
    "register_write_tools",
]
