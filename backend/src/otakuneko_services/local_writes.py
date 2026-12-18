"""Controlled local-write use cases shared by the internal API and the Media MCP.

These are the only paths the Harness may use to change the owner's Library,
Progress, Media Plans or Calendar. Each entry point runs the same
read-modify-write sequence a browser would run (read the current revision, then
write with that exact revision) and passes the tool's own ``internal_scope`` so
``begin_idempotent_write`` accepts an internal Harness identity that has no
browser session. Authorization and revision checks stay in the business
services; this module never invents a privileged shortcut.
"""

from __future__ import annotations

from typing import Any

from otakuneko_services.calendar import CalendarService, MediaPlanService
from otakuneko_services.contracts import (
    CALENDAR_EVENT_WRITE_SCOPE,
    LIBRARY_COLLECT_SCOPE,
    LIBRARY_ITEM_WRITE_SCOPE,
    PLAN_WRITE_SCOPE,
    PROGRESS_RECORD_WRITE_SCOPE,
    ServiceError,
    ServiceRequestContext,
)
from otakuneko_services.library import LibraryService
from otakuneko_services.media_collection import MediaCollectionService
from otakuneko_services.media_reads import (
    calendar_entry_payload,
    library_item_payload,
    media_plan_payload,
    progress_record_payload,
)
from otakuneko_services.progress import EpisodicProgress, ProgressService

_EPISODIC_UNIT_KINDS = frozenset({"episode", "volume", "chapter"})


async def add_library_item(
    library: LibraryService,
    context: ServiceRequestContext,
    *,
    media_id: str,
    status: str = "planned",
    rating: int | None = None,
    notes: str | None = None,
    tags: list[str] | None = None,
    request_key: str,
) -> dict[str, Any]:
    """Add one media to the owner's Library (the ``library_add`` tool)."""

    item = await library.add(
        context,
        media_id,
        status=status,
        rating=rating,
        notes=notes,
        tags=tuple(tags or ()),
        request_key=request_key,
        internal_scope=LIBRARY_ITEM_WRITE_SCOPE,
    )
    return {"library_item": library_item_payload(item)}


async def collect_library_item(
    media_collection: MediaCollectionService,
    context: ServiceRequestContext,
    *,
    provider: str,
    entity_type: str,
    external_id: str,
    status: str = "planned",
    rating: int | None = None,
    notes: str | None = None,
    tags: list[str] | None = None,
    request_key: str,
) -> dict[str, Any]:
    """Resolve an external candidate into the owner's Library (``library_collect``).

    Materialization runs through the trusted CatalogService provider lookup, so the
    caller never supplies local ids or display metadata; the Library write then runs
    with the collect tool's own grant.
    """

    result = await media_collection.collect(
        context,
        provider=provider,
        entity_type=entity_type,
        external_id=external_id,
        status=status,
        rating=rating,
        notes=notes,
        tags=tuple(tags or ()),
        request_key=request_key,
        internal_scope=LIBRARY_COLLECT_SCOPE,
    )
    return {
        "media_id": result.media_id,
        "library_item_id": result.library_item_id,
        "reused_media": result.reused_media,
        "materialization": result.materialization,
        "completeness": result.completeness,
        "library_item": library_item_payload(result.item),
    }


async def update_library_item(
    library: LibraryService,
    context: ServiceRequestContext,
    *,
    media_id: str,
    patch: dict[str, Any],
    request_key: str,
) -> dict[str, Any]:
    """Change status/rating/notes/tags of an existing Library item."""

    clean_patch = {name: value for name, value in patch.items() if value is not None}
    if not clean_patch:
        raise ServiceError("invalid_library_item")
    current = await library.get(context, media_id)
    item = await library.update_item(
        context,
        current.library_item_id,
        clean_patch,
        expected_revision=current.revision,
        request_key=request_key,
        internal_scope=LIBRARY_ITEM_WRITE_SCOPE,
    )
    return {"library_item": library_item_payload(item)}


async def record_episodic_progress(
    progress: ProgressService,
    context: ServiceRequestContext,
    *,
    media_id: str,
    watched_count: int,
    unit_kind: str,
    total_units: int | None,
    request_key: str,
) -> dict[str, Any]:
    """Record how far an episodic media has been watched.

    The current record revision is read first so the write is a compare-and-set. The
    media must already be in the owner's Library (the business service enforces this);
    a caller that has not collected it yet must use ``library_add`` first.
    """

    if unit_kind not in _EPISODIC_UNIT_KINDS:
        raise ServiceError("invalid_progress_payload")
    view = await progress.get_progress(context, media_id)
    current = next(
        (
            record
            for record in view.records
            if record.kind == "episodic" and record.unit_kind == unit_kind
        ),
        None,
    )
    if current is not None and isinstance(current.payload, EpisodicProgress):
        known_total = current.payload.total_units
    else:
        known_total = None
    record = await progress.put(
        context,
        media_id,
        EpisodicProgress(watched_count=watched_count, total_units=total_units or known_total),
        unit_kind=unit_kind,
        expected_revision=current.revision if current is not None else 0,
        request_key=request_key,
        internal_scope=PROGRESS_RECORD_WRITE_SCOPE,
    )
    return {"progress": progress_record_payload(record)}


async def remove_library_item(
    library: LibraryService,
    context: ServiceRequestContext,
    *,
    media_id: str,
    request_key: str,
) -> dict[str, Any]:
    """Remove one media from the owner's Library after re-reading its revision."""

    current = await library.get(context, media_id)
    await library.remove(
        context,
        media_id,
        expected_revision=current.revision,
        request_key=request_key,
        internal_scope=LIBRARY_ITEM_WRITE_SCOPE,
    )
    return {"removed": True, "media_id": media_id}


async def set_progress_units(
    progress: ProgressService,
    context: ServiceRequestContext,
    *,
    media_id: str,
    unit_kind: str,
    units: list[dict[str, Any]],
    request_key: str,
) -> dict[str, Any]:
    """Record the exact per-unit states of an episodic media entry."""

    view = await progress.get_progress(context, media_id)
    current = next(
        (
            record
            for record in view.records
            if record.kind == "episodic" and record.unit_kind == unit_kind
        ),
        None,
    )
    record = await progress.set_unit_states(
        context,
        media_id,
        unit_kind,
        units,
        expected_revision=current.revision if current is not None else 0,
        request_key=request_key,
        internal_scope=PROGRESS_RECORD_WRITE_SCOPE,
    )
    return {"progress": progress_record_payload(record)}


async def delete_episodic_progress(
    progress: ProgressService,
    context: ServiceRequestContext,
    *,
    media_id: str,
    unit_kind: str,
    request_key: str,
) -> dict[str, Any]:
    """Delete the stored episodic progress record of one media entry."""

    view = await progress.get_progress(context, media_id)
    current = next(
        (
            record
            for record in view.records
            if record.kind == "episodic" and record.unit_kind == unit_kind
        ),
        None,
    )
    if current is None:
        raise ServiceError("not_found")
    await progress.delete_record(
        context,
        current.progress_id,
        expected_revision=current.revision,
        request_key=request_key,
        internal_scope=PROGRESS_RECORD_WRITE_SCOPE,
    )
    return {"deleted": True, "media_id": media_id, "unit_kind": unit_kind}


async def create_media_plan(
    plans: MediaPlanService,
    context: ServiceRequestContext,
    *,
    media_id: str,
    plan_kind: str,
    payload: dict[str, Any],
    request_key: str,
) -> dict[str, Any]:
    """Create one Media Plan for a visible media entry."""

    plan = await plans.create(
        context,
        media_id,
        plan_kind,
        payload,
        expected_revision=0,
        request_key=request_key,
        internal_scope=PLAN_WRITE_SCOPE,
    )
    return {"media_plan": media_plan_payload(plan)}


async def update_media_plan(
    plans: MediaPlanService,
    context: ServiceRequestContext,
    *,
    plan_id: str,
    patch: dict[str, Any],
    request_key: str,
) -> dict[str, Any]:
    """Change a Media Plan after re-reading its current revision."""

    clean_patch = {name: value for name, value in patch.items() if value is not None}
    if not clean_patch:
        raise ServiceError("invalid_media_plan")
    current = await plans.get(context, plan_id)
    plan = await plans.update(
        context,
        plan_id,
        clean_patch,
        expected_revision=current.revision,
        request_key=request_key,
        internal_scope=PLAN_WRITE_SCOPE,
    )
    return {"media_plan": media_plan_payload(plan)}


async def delete_media_plan(
    plans: MediaPlanService,
    context: ServiceRequestContext,
    *,
    plan_id: str,
    request_key: str,
) -> dict[str, Any]:
    """Delete one Media Plan after re-reading its current revision."""

    current = await plans.get(context, plan_id)
    await plans.delete(
        context,
        plan_id,
        expected_revision=current.revision,
        request_key=request_key,
        internal_scope=PLAN_WRITE_SCOPE,
    )
    return {"deleted": True, "plan_id": plan_id}


async def create_calendar_event(
    calendar: CalendarService,
    context: ServiceRequestContext,
    *,
    title: str,
    starts_at: str,
    timezone: str,
    media_id: str | None,
    media_plan_id: str | None,
    ends_at: str | None,
    recurrence_rule: str | None,
    request_key: str,
) -> dict[str, Any]:
    """Create one confirmed user Calendar event for the owner.

    Agent proposals (``agent_proposal``) need a delegated run and stay on the
    explicit propose/confirm path; this controlled write creates the same
    confirmed user event the browser UI would create.
    """

    entry = await calendar.create_user_event(
        context,
        title=title,
        starts_at=starts_at,
        timezone=timezone,
        media_id=media_id,
        media_plan_id=media_plan_id,
        ends_at=ends_at,
        recurrence_rule=recurrence_rule,
        request_key=request_key,
        internal_scope=CALENDAR_EVENT_WRITE_SCOPE,
    )
    return {"calendar_entry": calendar_entry_payload(entry)}


async def update_calendar_event(
    calendar: CalendarService,
    context: ServiceRequestContext,
    *,
    entry_id: str,
    patch: dict[str, Any],
    request_key: str,
) -> dict[str, Any]:
    """Change one Calendar event after re-reading its current revision."""

    clean_patch = {name: value for name, value in patch.items() if value is not None}
    if not clean_patch:
        raise ServiceError("invalid_calendar_entry")
    current = await calendar.get_event(context, entry_id)
    if current is None:
        raise ServiceError("not_found")
    entry = await calendar.update_entry(
        context,
        entry_id,
        clean_patch,
        expected_revision=current.revision,
        request_key=request_key,
        internal_scope=CALENDAR_EVENT_WRITE_SCOPE,
    )
    return {"calendar_entry": calendar_entry_payload(entry)}


async def cancel_calendar_event(
    calendar: CalendarService,
    context: ServiceRequestContext,
    *,
    entry_id: str,
    request_key: str,
) -> dict[str, Any]:
    """Cancel one Calendar event after re-reading its current revision."""

    current = await calendar.get_event(context, entry_id)
    if current is None:
        raise ServiceError("not_found")
    entry = await calendar.cancel_entry(
        context,
        entry_id,
        expected_revision=current.revision,
        request_key=request_key,
        internal_scope=CALENDAR_EVENT_WRITE_SCOPE,
    )
    return {"calendar_entry": calendar_entry_payload(entry)}


__all__ = [
    "add_library_item",
    "cancel_calendar_event",
    "collect_library_item",
    "create_calendar_event",
    "create_media_plan",
    "delete_episodic_progress",
    "delete_media_plan",
    "record_episodic_progress",
    "remove_library_item",
    "set_progress_units",
    "update_calendar_event",
    "update_library_item",
    "update_media_plan",
]
