"""Harness capabilities for the Business MCP surface."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
)

_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "data": {"type": "object"},
        "error": {"type": "null"},
    },
    "required": ["ok", "data", "error"],
    "additionalProperties": False,
}


def _core_schema_projection(value: Any) -> Any:
    if isinstance(value, Mapping):
        nullable = value.get("anyOf")
        if (
            isinstance(nullable, list | tuple)
            and len(nullable) == 2
            and "default" in value
            and value.get("default") is None
        ):
            non_null = [
                branch
                for branch in nullable
                if isinstance(branch, Mapping) and branch.get("type") != "null"
            ]
            null = [
                branch
                for branch in nullable
                if isinstance(branch, Mapping) and branch.get("type") == "null"
            ]
            if len(non_null) == 1 and len(null) == 1:
                return _core_schema_projection(non_null[0])
        return {
            key: _core_schema_projection(item)
            for key, item in value.items()
            if key not in ("maxItems", "minItems", "pattern")
        }
    if isinstance(value, list | tuple):
        return [_core_schema_projection(item) for item in value]
    return value


def _read_capability(
    *,
    capability_id: str,
    action_id: str,
    tool_name: str,
    summary: str,
    scope: str,
    schema: Mapping[str, Any],
    capability_version: str = "1.0.0",
) -> tuple[CapabilityDefinition, Mapping[str, Any]]:
    definition = CapabilityDefinition(
        capability_id=capability_id,
        capability_version=capability_version,
        action_id=action_id,
        description=f"{tool_name}: {summary}",
        input_schema=_core_schema_projection(schema),
        output_schema=_OUTPUT_SCHEMA,
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=(scope,),
        timeout_seconds=8.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
        input_bounds=4 * 1024,
        output_bounds=32 * 1024,
    )
    return definition, schema


_CAPABILITY_WIRE_SCHEMA_PAIRS = (
    _read_capability(
        capability_id="otakuneko.media_search",
        action_id="read",
        tool_name="media_search",
        summary=(
            "search only persisted local media entries by query and media types; takes "
            "limit and a local cursor; never queries providers or materializes candidates"
        ),
        scope="catalog.read",
        capability_version="2.0.0",
        schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                "media_types": {
                    "anyOf": [
                        {
                            "type": "array",
                            "items": {"type": "string", "maxLength": 32},
                            "maxItems": 5,
                        },
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 20},
                "cursor": {
                    "anyOf": [{"type": "string", "maxLength": 512}, {"type": "null"}],
                    "default": None,
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    ),
    _read_capability(
        capability_id="otakuneko.library_query",
        action_id="read",
        tool_name="library_query",
        summary=(
            "filter the signed-in user's library by status, tags, rating range, media types, "
            "or created/updated time with bounded cursor pagination (limit at most 100); "
            "statuses are planned, in_progress, completed, on_hold, dropped; media types are "
            "anime, manga, movie, tv, book, game, music, other; an empty filtered result "
            "only means nothing matched the active filters, not that the library is empty "
            "or data was lost; pass each item's local media_id (not library_item_id) when "
            "calling library_update"
        ),
        scope="library.read",
        schema={
            "type": "object",
            "properties": {
                "statuses": {
                    "anyOf": [
                        {
                            "type": "array",
                            "items": {"type": "string", "maxLength": 32},
                            "maxItems": 5,
                        },
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "tags": {
                    "anyOf": [
                        {
                            "type": "array",
                            "items": {"type": "string", "maxLength": 64},
                            "maxItems": 32,
                        },
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "min_rating": {
                    "anyOf": [
                        {"type": "integer", "minimum": 0, "maximum": 10},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "max_rating": {
                    "anyOf": [
                        {"type": "integer", "minimum": 0, "maximum": 10},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "media_types": {
                    "anyOf": [
                        {
                            "type": "array",
                            "items": {"type": "string", "maxLength": 32},
                            "maxItems": 8,
                        },
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "created_from": {
                    "anyOf": [{"type": "string", "maxLength": 64}, {"type": "null"}],
                    "default": None,
                },
                "created_to": {
                    "anyOf": [{"type": "string", "maxLength": 64}, {"type": "null"}],
                    "default": None,
                },
                "updated_from": {
                    "anyOf": [{"type": "string", "maxLength": 64}, {"type": "null"}],
                    "default": None,
                },
                "updated_to": {
                    "anyOf": [{"type": "string", "maxLength": 64}, {"type": "null"}],
                    "default": None,
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 50,
                },
                "after": {
                    "anyOf": [{"type": "string", "maxLength": 512}, {"type": "null"}],
                    "default": None,
                },
            },
            "additionalProperties": False,
        },
    ),
    _read_capability(
        capability_id="otakuneko.library_stats",
        action_id="read",
        tool_name="library_stats",
        summary=(
            "summarize the signed-in user's library: totals, status counts, rating histogram "
            "and average, and top tags"
        ),
        scope="library.read",
        schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    ),
    _read_capability(
        capability_id="otakuneko.library_history",
        action_id="read",
        tool_name="library_history",
        summary=(
            "read the signed-in user's append-only library and progress change history from "
            "an event cursor, optionally filtered by media and event types"
        ),
        scope="library.read",
        schema={
            "type": "object",
            "properties": {
                "media_id": {
                    "anyOf": [{"type": "string", "maxLength": 128}, {"type": "null"}],
                    "default": None,
                },
                "after_sequence": {
                    "type": "integer",
                    "minimum": 0,
                    "default": 0,
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 50,
                },
                "event_types": {
                    "anyOf": [
                        {
                            "type": "array",
                            "items": {"type": "string", "maxLength": 64},
                            "maxItems": 16,
                        },
                        {"type": "null"},
                    ],
                    "default": None,
                },
            },
            "additionalProperties": False,
        },
    ),
    _read_capability(
        capability_id="otakuneko.media_batch_get",
        action_id="read",
        tool_name="media_batch_get",
        summary=(
            "read metadata for up to fifty media entries at once; only entries the signed-in "
            "user may see are returned"
        ),
        scope="library.read",
        schema={
            "type": "object",
            "properties": {
                "media_ids": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1, "maxLength": 64},
                    "minItems": 1,
                    "maxItems": 50,
                },
            },
            "required": ["media_ids"],
            "additionalProperties": False,
        },
    ),
    _read_capability(
        capability_id="otakuneko.media_get_detail",
        action_id="read",
        tool_name="media_get_detail",
        summary=(
            "read one media entry with its titles, external references, ratings, images, "
            "relations, and resolved display fields"
        ),
        scope="catalog.read",
        schema={
            "type": "object",
            "properties": {"media_id": {"type": "string", "minLength": 1, "maxLength": 128}},
            "required": ["media_id"],
            "additionalProperties": False,
        },
    ),
    _read_capability(
        capability_id="otakuneko.media_get_relations",
        action_id="read",
        tool_name="media_get_relations",
        summary="list the outgoing and incoming relations of one media entry",
        scope="catalog.read",
        schema={
            "type": "object",
            "properties": {"media_id": {"type": "string", "minLength": 1, "maxLength": 128}},
            "required": ["media_id"],
            "additionalProperties": False,
        },
    ),
    _read_capability(
        capability_id="otakuneko.media_get_broadcasts",
        action_id="read",
        tool_name="media_get_broadcasts",
        summary="list the broadcast airings of one media entry, optionally bounded by time",
        scope="catalog.read",
        schema={
            "type": "object",
            "properties": {"media_id": {"type": "string", "minLength": 1, "maxLength": 128}},
            "required": ["media_id"],
            "additionalProperties": False,
        },
    ),
    _read_capability(
        capability_id="otakuneko.library_list",
        action_id="read",
        tool_name="library_list",
        summary=(
            "list the signed-in user's library items with optional status or text filters and "
            "bounded pagination (limit at most 20); status is one of planned, in_progress, "
            "completed, on_hold, dropped; an empty filtered result only means nothing matched "
            "the active filters, not that the library is empty or data was lost; pass each "
            "item's local media_id (not library_item_id) when calling library_update"
        ),
        scope="library.read",
        schema={
            "type": "object",
            "properties": {
                "status": {
                    "anyOf": [{"type": "string", "maxLength": 32}, {"type": "null"}],
                    "default": None,
                },
                "query": {
                    "anyOf": [{"type": "string", "maxLength": 200}, {"type": "null"}],
                    "default": None,
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 20},
                "after": {
                    "anyOf": [{"type": "string", "maxLength": 512}, {"type": "null"}],
                    "default": None,
                },
            },
            "additionalProperties": False,
        },
    ),
    _read_capability(
        capability_id="otakuneko.progress_get",
        action_id="read",
        tool_name="progress_get",
        summary=("read the signed-in user's consumption progress records for one media entry"),
        scope="progress.read",
        schema={
            "type": "object",
            "properties": {"media_id": {"type": "string", "minLength": 1, "maxLength": 128}},
            "required": ["media_id"],
            "additionalProperties": False,
        },
    ),
)
BUSINESS_READ_CAPABILITIES = tuple(
    definition for definition, _schema in _CAPABILITY_WIRE_SCHEMA_PAIRS
)


def _sync_capability(
    *,
    capability_id: str,
    action_id: str,
    tool_name: str,
    summary: str,
    scope: str,
    schema: Mapping[str, Any],
    effect_class: EffectClass,
    risk_class: RiskClass,
    timeout_seconds: float,
    retry_class: RetryClass,
    idempotency_requirement: IdempotencyRequirement,
    concurrency_class: ConcurrencyClass,
    approval_policy_ref: str | None = None,
    capability_version: str = "1.0.0",
    reconciliation_mode: ReconciliationMode = ReconciliationMode.MANUAL,
    input_bounds: int = 4 * 1024,
) -> tuple[CapabilityDefinition, Mapping[str, Any]]:
    definition = CapabilityDefinition(
        capability_id=capability_id,
        capability_version=capability_version,
        action_id=action_id,
        description=f"{tool_name}: {summary}",
        input_schema=_core_schema_projection(schema),
        output_schema=_OUTPUT_SCHEMA,
        effect_class=effect_class,
        risk_class=risk_class,
        permission_requirements=(scope,),
        timeout_seconds=timeout_seconds,
        retry_class=retry_class,
        idempotency_requirement=idempotency_requirement,
        concurrency_class=concurrency_class,
        input_bounds=input_bounds,
        output_bounds=32 * 1024,
        approval_policy_ref=approval_policy_ref,
        reconciliation_mode=reconciliation_mode,
    )
    return definition, schema


_SYNC_ID_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 128}
LIBRARY_SYNC_APPLY_CAPABILITY_ID = "otakuneko.library_sync_apply"
LIBRARY_SYNC_PREVIEW_CAPABILITY_ID = "otakuneko.library_sync_preview"
_SYNC_CAPABILITY_WIRE_SCHEMA_PAIRS = (
    # Preview reads the bound provider snapshot and stages a local merge preview. It
    # never mutates Library state, so it stays a read capability that still needs its
    # own delegated grant: a plain library token may not start a sync.
    _sync_capability(
        capability_id=LIBRARY_SYNC_PREVIEW_CAPABILITY_ID,
        action_id="read",
        tool_name="library_sync_preview",
        summary=(
            "build an import-only plan for the user's connected Bangumi collection; the "
            "backend resolves the connected binding, request_key is a caller-generated "
            "idempotency key, and the result returns counts, a plan digest and a bounded "
            "sample without writing Library data"
        ),
        scope="library.sync.preview",
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        timeout_seconds=120.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
        schema={
            "type": "object",
            "properties": {
                "request_key": _SYNC_ID_SCHEMA,
            },
            "required": ["request_key"],
            "additionalProperties": False,
        },
    ),
    # Apply commits the exact previewed batch, so it is a high-risk side effect behind a
    # human approval, serialized and retried only by replaying the same request key.
    _sync_capability(
        capability_id=LIBRARY_SYNC_APPLY_CAPABILITY_ID,
        action_id="apply",
        tool_name="library_sync_apply",
        summary=(
            "confirm the previewed import plan once and import only its new entries; reuse "
            "the same request key on retry so a timeout cannot duplicate entries"
        ),
        scope="library.sync.apply",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.HIGH,
        timeout_seconds=120.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="library-sync-apply-v1",
        # A timed-out apply is reconciled by querying the import receipt of the same
        # request key: a finished receipt reports the import, a stopped one is
        # continued instead of being written a second time.
        reconciliation_mode=ReconciliationMode.QUERY,
        schema={
            "type": "object",
            "properties": {
                "preview_id": _SYNC_ID_SCHEMA,
                "plan_digest": _SYNC_ID_SCHEMA,
                "request_key": _SYNC_ID_SCHEMA,
            },
            "required": ["preview_id", "plan_digest", "request_key"],
            "additionalProperties": False,
        },
    ),
)
BUSINESS_SYNC_CAPABILITIES = tuple(
    definition for definition, _schema in _SYNC_CAPABILITY_WIRE_SCHEMA_PAIRS
)

# Controlled local writes: they change only the owner's local Library and Progress data,
# never a provider. Each one is a medium/high-risk write behind a human approval and an
# idempotency key, and each needs its own delegated grant: a read token cannot mutate.
_WRITE_ID_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 128}
LIBRARY_ADD_CAPABILITY_ID = "otakuneko.library_add"
LIBRARY_UPDATE_CAPABILITY_ID = "otakuneko.library_update"
LIBRARY_REMOVE_CAPABILITY_ID = "otakuneko.library_remove"
PROGRESS_RECORD_CAPABILITY_ID = "otakuneko.progress_record"
PROGRESS_SET_UNITS_CAPABILITY_ID = "otakuneko.progress_set_units"
PROGRESS_DELETE_CAPABILITY_ID = "otakuneko.progress_delete"
PLAN_CREATE_CAPABILITY_ID = "otakuneko.plan_create"
PLAN_UPDATE_CAPABILITY_ID = "otakuneko.plan_update"
PLAN_DELETE_CAPABILITY_ID = "otakuneko.plan_delete"
CALENDAR_CREATE_CAPABILITY_ID = "otakuneko.calendar_create"
CALENDAR_UPDATE_CAPABILITY_ID = "otakuneko.calendar_update"
CALENDAR_CANCEL_CAPABILITY_ID = "otakuneko.calendar_cancel"
LIBRARY_COLLECT_CAPABILITY_ID = "otakuneko.library_collect"
_WRITE_CAPABILITY_WIRE_SCHEMA_PAIRS = (
    _sync_capability(
        capability_id=LIBRARY_ADD_CAPABILITY_ID,
        action_id="write",
        tool_name="library_add",
        summary=(
            "add one catalog media entry to the owner's local Library with a watch status "
            "and optional score, notes and tags; request_key is a caller-generated "
            "idempotency key"
        ),
        scope="library.item.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.MEDIUM,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="library-item-write-v1",
        input_bounds=64 * 1024,
        schema={
            "type": "object",
            "properties": {
                "media_id": _WRITE_ID_SCHEMA,
                "status": {"type": "string", "maxLength": 32, "default": "planned"},
                "rating": {
                    "anyOf": [
                        {"type": "integer", "minimum": 0, "maximum": 10},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "notes": {
                    "anyOf": [{"type": "string", "maxLength": 16384}, {"type": "null"}],
                    "default": None,
                },
                "tags": {
                    "anyOf": [
                        {"type": "array", "items": {"type": "string"}},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["media_id", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=LIBRARY_UPDATE_CAPABILITY_ID,
        action_id="write",
        tool_name="library_update",
        summary=(
            "change the status, score, notes, tags, custom title or pin state of a media "
            "already in the owner's Library; media_id must be the local media_id returned by "
            "library_list, library_query or media_search (do not pass library_item_id or an "
            "external Bangumi/TMDB id, which will fail with not_found); the backend re-reads "
            "the current revision and rejects a stale write instead of overwriting newer changes"
        ),
        scope="library.item.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.MEDIUM,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="library-item-write-v1",
        input_bounds=64 * 1024,
        schema={
            "type": "object",
            "properties": {
                "media_id": _WRITE_ID_SCHEMA,
                "status": {
                    "anyOf": [{"type": "string", "maxLength": 32}, {"type": "null"}],
                    "default": None,
                },
                "rating": {
                    "anyOf": [
                        {"type": "integer", "minimum": 0, "maximum": 10},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "notes": {
                    "anyOf": [{"type": "string", "maxLength": 16384}, {"type": "null"}],
                    "default": None,
                },
                "tags": {
                    "anyOf": [
                        {"type": "array", "items": {"type": "string"}},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "custom_title": {
                    "anyOf": [
                        {"type": "string", "minLength": 1, "maxLength": 512},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "pinned": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                },
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["media_id", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=LIBRARY_REMOVE_CAPABILITY_ID,
        action_id="write",
        tool_name="library_remove",
        summary=(
            "remove one media entry from the owner's local Library; destructive, so the "
            "agent confirms with the user first and retries only with the same request_key"
        ),
        scope="library.item.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.HIGH,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="library-item-remove-v1",
        schema={
            "type": "object",
            "properties": {
                "media_id": _WRITE_ID_SCHEMA,
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["media_id", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=PROGRESS_RECORD_CAPABILITY_ID,
        action_id="write",
        tool_name="progress_record",
        summary=(
            "record how far the owner watched an episodic media entry; the media must "
            "already be in the Library and per-unit states are written through "
            "progress_set_units instead"
        ),
        scope="progress.record.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.MEDIUM,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="progress-record-write-v1",
        schema={
            "type": "object",
            "properties": {
                "media_id": _WRITE_ID_SCHEMA,
                "watched_count": {"type": "integer", "minimum": 0},
                "unit_kind": {"type": "string", "maxLength": 16, "default": "episode"},
                "total_units": {
                    "anyOf": [
                        {"type": "integer", "minimum": 1},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["media_id", "watched_count", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=PROGRESS_SET_UNITS_CAPABILITY_ID,
        action_id="write",
        tool_name="progress_set_units",
        summary=(
            "record the exact watched/read/played/skipped state of individual episodes, "
            "volumes or chapters of one media entry that is already in the Library"
        ),
        scope="progress.record.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.MEDIUM,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="progress-record-write-v1",
        schema={
            "type": "object",
            "properties": {
                "media_id": _WRITE_ID_SCHEMA,
                "unit_kind": {"type": "string", "maxLength": 16},
                "units": {
                    "type": "array",
                    "items": {"type": "object", "additionalProperties": True},
                },
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["media_id", "unit_kind", "units", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=PROGRESS_DELETE_CAPABILITY_ID,
        action_id="write",
        tool_name="progress_delete",
        summary=(
            "delete the owner's stored progress record for one media entry and unit kind; "
            "destructive, so the agent confirms with the user first"
        ),
        scope="progress.record.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.HIGH,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="progress-record-delete-v1",
        schema={
            "type": "object",
            "properties": {
                "media_id": _WRITE_ID_SCHEMA,
                "unit_kind": {"type": "string", "maxLength": 16, "default": "episode"},
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["media_id", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=PLAN_CREATE_CAPABILITY_ID,
        action_id="write",
        tool_name="plan_create",
        summary=(
            "create one Media Plan for a visible media entry; a plan records the owner's "
            'viewing or scheduling intent (for example "watch this title on a given date") '
            'and is the right tool for "add it to my viewing plan" requests; payload is the '
            "plan-specific JSON object and request_key is a caller-generated idempotency key; "
            'for plan_kind "watch" the payload must include scheduled_date as YYYY-MM-DD '
            "(the weekly viewing plan filters on it), optionally with period, episode and unit"
        ),
        scope="calendar.plan.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.MEDIUM,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="media-plan-write-v1",
        input_bounds=64 * 1024,
        schema={
            "type": "object",
            "properties": {
                "media_id": _WRITE_ID_SCHEMA,
                "plan_kind": {"type": "string", "minLength": 1, "maxLength": 64},
                "payload": {"type": "object", "additionalProperties": True},
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["media_id", "plan_kind", "payload", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=PLAN_UPDATE_CAPABILITY_ID,
        action_id="write",
        tool_name="plan_update",
        summary=(
            "change the kind, payload or status of a Media Plan; the backend re-reads the "
            "current revision and rejects a stale write instead of overwriting newer changes"
        ),
        scope="calendar.plan.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.MEDIUM,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="media-plan-write-v1",
        input_bounds=64 * 1024,
        schema={
            "type": "object",
            "properties": {
                "plan_id": _WRITE_ID_SCHEMA,
                "plan_kind": {
                    "anyOf": [
                        {"type": "string", "minLength": 1, "maxLength": 64},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "payload": {
                    "anyOf": [
                        {"type": "object", "additionalProperties": True},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "status": {
                    "anyOf": [{"type": "string", "maxLength": 16}, {"type": "null"}],
                    "default": None,
                },
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["plan_id", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=PLAN_DELETE_CAPABILITY_ID,
        action_id="write",
        tool_name="plan_delete",
        summary=(
            "delete one Media Plan; destructive, so the agent confirms with the user first "
            "and retries only with the same request_key"
        ),
        scope="calendar.plan.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.HIGH,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="media-plan-delete-v1",
        schema={
            "type": "object",
            "properties": {
                "plan_id": _WRITE_ID_SCHEMA,
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["plan_id", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=CALENDAR_CREATE_CAPABILITY_ID,
        action_id="write",
        tool_name="calendar_create",
        summary=(
            "create one confirmed Calendar event for the owner (stored in Calendar entries, "
            "viewable under the calendar event source in the WeeklyPlan timetable), "
            "optionally linked to a visible media entry or Media Plan; use this for real "
            "date/time commitments or reminders, not for ordinary viewing arrangements "
            "(use plan_create so the title appears in the viewing plan); no provider "
            "request occurs"
        ),
        scope="calendar.event.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.MEDIUM,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="calendar-event-write-v1",
        input_bounds=64 * 1024,
        schema={
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 512},
                "starts_at": {"type": "string", "minLength": 1, "maxLength": 64},
                "timezone": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64,
                    "description": (
                        "IANA time zone name such as Asia/Shanghai. A UTC offset label "
                        "such as UTC+08:00 is rejected; keep the offset in starts_at."
                    ),
                },
                "media_id": {
                    "anyOf": [_WRITE_ID_SCHEMA, {"type": "null"}],
                    "default": None,
                },
                "media_plan_id": {
                    "anyOf": [_WRITE_ID_SCHEMA, {"type": "null"}],
                    "default": None,
                },
                "ends_at": {
                    "anyOf": [
                        {"type": "string", "minLength": 1, "maxLength": 64},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "recurrence_rule": {
                    "anyOf": [
                        {"type": "string", "minLength": 1, "maxLength": 1024},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["title", "starts_at", "timezone", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=CALENDAR_UPDATE_CAPABILITY_ID,
        action_id="write",
        tool_name="calendar_update",
        summary=(
            "change the title, schedule, timezone, media link or recurrence of one Calendar "
            "event (viewable under the calendar event source in the WeeklyPlan timetable); "
            "the backend re-reads the current revision first"
        ),
        scope="calendar.event.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.MEDIUM,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="calendar-event-write-v1",
        input_bounds=64 * 1024,
        schema={
            "type": "object",
            "properties": {
                "entry_id": _WRITE_ID_SCHEMA,
                "title": {
                    "anyOf": [
                        {"type": "string", "minLength": 1, "maxLength": 512},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "starts_at": {
                    "anyOf": [
                        {"type": "string", "minLength": 1, "maxLength": 64},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "ends_at": {
                    "anyOf": [
                        {"type": "string", "minLength": 1, "maxLength": 64},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "timezone": {
                    "anyOf": [
                        {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 64,
                            "description": "New IANA time zone name such as Asia/Shanghai.",
                        },
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "media_id": {
                    "anyOf": [_WRITE_ID_SCHEMA, {"type": "null"}],
                    "default": None,
                },
                "media_plan_id": {
                    "anyOf": [_WRITE_ID_SCHEMA, {"type": "null"}],
                    "default": None,
                },
                "recurrence_rule": {
                    "anyOf": [
                        {"type": "string", "minLength": 1, "maxLength": 1024},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["entry_id", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=CALENDAR_CANCEL_CAPABILITY_ID,
        action_id="write",
        tool_name="calendar_cancel",
        summary=(
            "cancel one Calendar event; destructive, so the agent confirms with the user "
            "first and retries only with the same request_key"
        ),
        scope="calendar.event.write",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.HIGH,
        timeout_seconds=15.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="calendar-event-cancel-v1",
        schema={
            "type": "object",
            "properties": {
                "entry_id": _WRITE_ID_SCHEMA,
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["entry_id", "request_key"],
            "additionalProperties": False,
        },
    ),
    _sync_capability(
        capability_id=LIBRARY_COLLECT_CAPABILITY_ID,
        action_id="write",
        tool_name="library_collect",
        summary=(
            "collect one external media candidate into the owner's local Library: resolve "
            "the provider external identity through the trusted catalog lookup, "
            "materialize the media when it is not present yet, then add it with a watch "
            "status and optional score, notes and tags; request_key is a caller-generated "
            "idempotency key"
        ),
        scope="library.collect",
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.MEDIUM,
        timeout_seconds=60.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="library-collect-v1",
        input_bounds=64 * 1024,
        schema={
            "type": "object",
            "properties": {
                "provider": {"type": "string", "minLength": 1, "maxLength": 64},
                "entity_type": {"type": "string", "minLength": 1, "maxLength": 64},
                "external_id": {"type": "string", "minLength": 1, "maxLength": 256},
                "status": {"type": "string", "maxLength": 32, "default": "planned"},
                "rating": {
                    "anyOf": [
                        {"type": "integer", "minimum": 0, "maximum": 10},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "notes": {
                    "anyOf": [{"type": "string", "maxLength": 16384}, {"type": "null"}],
                    "default": None,
                },
                "tags": {
                    "anyOf": [
                        {
                            "type": "array",
                            "items": {"type": "string", "maxLength": 64},
                            "maxItems": 32,
                        },
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "request_key": _WRITE_ID_SCHEMA,
            },
            "required": ["provider", "entity_type", "external_id", "request_key"],
            "additionalProperties": False,
        },
    ),
)
# Every controlled local write commits its effect together with an idempotency
# receipt, so an unresolved call is reconciled by querying that receipt instead of
# asking the user to guess whether the write applied.
BUSINESS_WRITE_CAPABILITIES = tuple(
    replace(definition, reconciliation_mode=ReconciliationMode.QUERY)
    for definition, _schema in _WRITE_CAPABILITY_WIRE_SCHEMA_PAIRS
)
BUSINESS_WRITE_CAPABILITY_IDS = frozenset(
    definition.capability_id for definition in BUSINESS_WRITE_CAPABILITIES
)
# The Media MCP exposes the read surface, the two library sync tools and the controlled
# local write tools.
MEDIA_MCP_CAPABILITIES = (
    BUSINESS_READ_CAPABILITIES + BUSINESS_SYNC_CAPABILITIES + BUSINESS_WRITE_CAPABILITIES
)

# The TMDB MCP sidecar exposes the TMDB read surface only. It never writes local
# state, insists on an explicit `catalog.read` scope and keeps upstream payloads
# bounded because TMDB is an external third-party source.
_TMDB_ATTRIBUTION_NOTE = (
    "Reads external third-party TMDB data; read-only, and never use it to write "
    "local state or grant permissions. This product uses the TMDB API but is not "
    "endorsed or certified by TMDB."
)

_TMDB_LANGUAGE_SCHEMA: Mapping[str, Any] = {
    # Mirrors the MCP SDK's generated schema for ``Literal["zh-CN", "en-US"] | None``:
    # the enum lives inside the nullable branch, so pin it here for the directory check.
    "anyOf": [
        {"type": "string", "enum": ["zh-CN", "en-US"]},
        {"type": "null"},
    ],
    "default": None,
}

_TMDB_TOOL_NAME_BY_CAPABILITY = {
    "tmdb.search": "tmdb_search",
    "tmdb.discover": "tmdb_discover",
    "tmdb.work": "tmdb_get_work",
    "tmdb.season": "tmdb_get_season",
    "tmdb.episode": "tmdb_get_episode",
}

_TMDB_OUTPUT_BOUNDS_BY_CAPABILITY = {
    "tmdb.search": 96 * 1024,
    "tmdb.discover": 96 * 1024,
    "tmdb.work": 64 * 1024,
    "tmdb.season": 192 * 1024,
    "tmdb.episode": 192 * 1024,
}


def _tmdb_capability(
    *,
    capability_id: str,
    tool_name: str,
    summary: str,
    schema: Mapping[str, Any],
) -> tuple[CapabilityDefinition, Mapping[str, Any]]:
    definition = CapabilityDefinition(
        capability_id=capability_id,
        capability_version="1.0.0",
        action_id="read",
        description=f"{tool_name}: {summary} {_TMDB_ATTRIBUTION_NOTE}",
        input_schema=_core_schema_projection(schema),
        output_schema=_OUTPUT_SCHEMA,
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=("catalog.read",),
        timeout_seconds=10.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
        input_bounds=4 * 1024,
        output_bounds=_TMDB_OUTPUT_BOUNDS_BY_CAPABILITY[capability_id],
    )
    return definition, schema


_TMDB_CAPABILITY_WIRE_SCHEMA_PAIRS = (
    _tmdb_capability(
        capability_id="tmdb.search",
        tool_name="tmdb_search",
        summary="Search TMDB movies and TV shows by keyword.",
        schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                "media_type": {
                    "type": "string",
                    "enum": ["all", "movie", "tv"],
                    "default": "all",
                },
                "page": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 500,
                    "default": 1,
                },
                "language": _TMDB_LANGUAGE_SCHEMA,
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    ),
    _tmdb_capability(
        capability_id="tmdb.discover",
        tool_name="tmdb_discover",
        summary=(
            'Discover TMDB movies or TV shows by origin country. The category "variety" is '
            'only valid together with media_type "tv": to discover variety shows pass '
            'media_type "tv" and category "variety"; omit category when media_type is "movie".'
        ),
        schema={
            "type": "object",
            "properties": {
                "media_type": {"type": "string", "enum": ["movie", "tv"]},
                "country": {
                    "anyOf": [
                        {"type": "string", "pattern": "^[A-Z]{2}$"},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "category": {
                    "anyOf": [
                        {"type": "string", "enum": ["variety"]},
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "page": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 500,
                    "default": 1,
                },
                "language": _TMDB_LANGUAGE_SCHEMA,
            },
            "required": ["media_type"],
            "additionalProperties": False,
        },
    ),
    _tmdb_capability(
        capability_id="tmdb.work",
        tool_name="tmdb_get_work",
        summary="Read one TMDB movie or TV work and its season summaries.",
        schema={
            "type": "object",
            "properties": {
                "media_type": {"type": "string", "enum": ["movie", "tv"]},
                "external_id": {
                    "type": "string",
                    "pattern": "^[1-9][0-9]{0,31}$",
                },
                "language": _TMDB_LANGUAGE_SCHEMA,
            },
            "required": ["media_type", "external_id"],
            "additionalProperties": False,
        },
    ),
    _tmdb_capability(
        capability_id="tmdb.season",
        tool_name="tmdb_get_season",
        summary="Read one season of a TMDB TV work, including its episodes.",
        schema={
            "type": "object",
            "properties": {
                "external_id": {
                    "type": "string",
                    "pattern": "^[1-9][0-9]{0,31}$",
                },
                "season_number": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 1000,
                },
                "language": _TMDB_LANGUAGE_SCHEMA,
            },
            "required": ["external_id", "season_number"],
            "additionalProperties": False,
        },
    ),
    _tmdb_capability(
        capability_id="tmdb.episode",
        tool_name="tmdb_get_episode",
        summary="Read one episode of a TMDB TV work.",
        schema={
            "type": "object",
            "properties": {
                "external_id": {
                    "type": "string",
                    "pattern": "^[1-9][0-9]{0,31}$",
                },
                "season_number": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 1000,
                },
                "episode_number": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10000,
                },
                "language": _TMDB_LANGUAGE_SCHEMA,
            },
            "required": ["external_id", "season_number", "episode_number"],
            "additionalProperties": False,
        },
    ),
)
TMDB_MCP_CAPABILITIES = tuple(
    definition for definition, _schema in _TMDB_CAPABILITY_WIRE_SCHEMA_PAIRS
)
TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY = {
    definition.capability_id: schema for definition, schema in _TMDB_CAPABILITY_WIRE_SCHEMA_PAIRS
}
TMDB_TOOL_NAME_BY_CAPABILITY = dict(_TMDB_TOOL_NAME_BY_CAPABILITY)

WIRE_INPUT_SCHEMAS_BY_CAPABILITY = {
    definition.capability_id: schema
    for definition, schema in (
        *_CAPABILITY_WIRE_SCHEMA_PAIRS,
        *_SYNC_CAPABILITY_WIRE_SCHEMA_PAIRS,
        *_WRITE_CAPABILITY_WIRE_SCHEMA_PAIRS,
    )
}

CAPABILITIES_BY_ID = {
    definition.capability_id: definition
    for definition in (
        *BUSINESS_READ_CAPABILITIES,
        *BUSINESS_SYNC_CAPABILITIES,
        *BUSINESS_WRITE_CAPABILITIES,
    )
}
TOOL_NAME_BY_CAPABILITY = {
    "otakuneko.media_search": "media_search",
    "otakuneko.media_get_detail": "media_get_detail",
    "otakuneko.media_get_relations": "media_get_relations",
    "otakuneko.media_get_broadcasts": "media_get_broadcasts",
    "otakuneko.library_list": "library_list",
    "otakuneko.library_query": "library_query",
    "otakuneko.library_stats": "library_stats",
    "otakuneko.library_history": "library_history",
    "otakuneko.media_batch_get": "media_batch_get",
    "otakuneko.progress_get": "progress_get",
    LIBRARY_SYNC_PREVIEW_CAPABILITY_ID: "library_sync_preview",
    LIBRARY_SYNC_APPLY_CAPABILITY_ID: "library_sync_apply",
    LIBRARY_ADD_CAPABILITY_ID: "library_add",
    LIBRARY_UPDATE_CAPABILITY_ID: "library_update",
    LIBRARY_REMOVE_CAPABILITY_ID: "library_remove",
    PROGRESS_RECORD_CAPABILITY_ID: "progress_record",
    PROGRESS_SET_UNITS_CAPABILITY_ID: "progress_set_units",
    PROGRESS_DELETE_CAPABILITY_ID: "progress_delete",
    PLAN_CREATE_CAPABILITY_ID: "plan_create",
    PLAN_UPDATE_CAPABILITY_ID: "plan_update",
    PLAN_DELETE_CAPABILITY_ID: "plan_delete",
    CALENDAR_CREATE_CAPABILITY_ID: "calendar_create",
    CALENDAR_UPDATE_CAPABILITY_ID: "calendar_update",
    CALENDAR_CANCEL_CAPABILITY_ID: "calendar_cancel",
    LIBRARY_COLLECT_CAPABILITY_ID: "library_collect",
}

__all__ = [
    "BUSINESS_READ_CAPABILITIES",
    "BUSINESS_SYNC_CAPABILITIES",
    "BUSINESS_WRITE_CAPABILITIES",
    "BUSINESS_WRITE_CAPABILITY_IDS",
    "CALENDAR_CANCEL_CAPABILITY_ID",
    "CALENDAR_CREATE_CAPABILITY_ID",
    "CALENDAR_UPDATE_CAPABILITY_ID",
    "CAPABILITIES_BY_ID",
    "LIBRARY_ADD_CAPABILITY_ID",
    "LIBRARY_COLLECT_CAPABILITY_ID",
    "LIBRARY_REMOVE_CAPABILITY_ID",
    "LIBRARY_SYNC_APPLY_CAPABILITY_ID",
    "LIBRARY_SYNC_PREVIEW_CAPABILITY_ID",
    "LIBRARY_UPDATE_CAPABILITY_ID",
    "MEDIA_MCP_CAPABILITIES",
    "PLAN_CREATE_CAPABILITY_ID",
    "PLAN_DELETE_CAPABILITY_ID",
    "PLAN_UPDATE_CAPABILITY_ID",
    "PROGRESS_DELETE_CAPABILITY_ID",
    "PROGRESS_RECORD_CAPABILITY_ID",
    "PROGRESS_SET_UNITS_CAPABILITY_ID",
    "TMDB_MCP_CAPABILITIES",
    "TMDB_TOOL_NAME_BY_CAPABILITY",
    "TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY",
    "TOOL_NAME_BY_CAPABILITY",
    "WIRE_INPUT_SCHEMAS_BY_CAPABILITY",
]
