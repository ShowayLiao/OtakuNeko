from __future__ import annotations

import hashlib
import json
import secrets
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, cast
from uuid import uuid4

from otakuneko_services.business_events import append_event
from otakuneko_services.context import (
    begin_idempotent_write,
    check_context_access,
    finish_idempotent_write,
)
from otakuneko_services.contracts import (
    SYNC_APPLY_SCOPE,
    SYNC_PREVIEW_SCOPE,
    ServiceError,
    ServiceRequestContext,
    utc_now,
)
from otakuneko_services.provider_contracts import ProviderEntityRef

LIBRARY_FIELDS = frozenset({"status", "rating", "notes"})
PROGRESS_UNITS = {"episode_progress": "episode", "volume_progress": "volume"}
LIBRARY_ITEM_FIELD = "__library_item__"
REMOTE_PRESENCE_FIELD = "__remote_presence__"
LIBRARY_STATUSES = frozenset({"planned", "in_progress", "completed", "on_hold", "dropped"})
_PREVIEW_TTL = timedelta(minutes=30)
_CONFIRMATION_TTL = timedelta(minutes=5)

Materializer = Callable[..., Awaitable[Any]]


class MergeStore(Protocol):
    def transaction(self) -> AbstractContextManager[Any]: ...


@dataclass(frozen=True, slots=True)
class MergeChoice:
    item_id: str
    field: str
    choice: str


@dataclass(frozen=True, slots=True)
class MergePreviewField:
    item_id: str
    snapshot_item_id: str
    external_id: str
    media_id: str | None
    field: str
    local_record_type: str | None
    local_record_id: str | None
    local_revision: int
    local_value: Any
    remote_value: Any
    baseline_value: Any
    override_value: Any
    classification: str
    permitted_choices: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MergePreview:
    preview_id: str
    preview_digest: str
    snapshot_id: str
    snapshot_digest: str
    binding_id: str
    mapping_version: str
    completeness: str
    created_at: str
    expires_at: str
    fields: tuple[MergePreviewField, ...]


@dataclass(frozen=True, slots=True)
class MergeSelection:
    selection_id: str
    item_id: str
    field: str
    choice: str
    local_revision: int
    request_key: str


@dataclass(frozen=True, slots=True)
class MergeItemReceipt:
    snapshot_item_id: str
    media_id: str | None
    status: str
    decision_ids: tuple[str, ...]
    result_revisions: Mapping[str, int]
    error_code: str | None


@dataclass(frozen=True, slots=True)
class MergeReceipt:
    operation_id: str
    preview_id: str
    status: str
    items: tuple[MergeItemReceipt, ...]


def _digest(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _iso(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _selection_view(row: dict[str, Any]) -> MergeSelection:
    return MergeSelection(
        str(row["selection_id"]),
        str(row["snapshot_item_id"]),
        str(row.get("field_name", row.get("field", ""))),
        str(row["choice"]),
        int(row["local_revision"]),
        str(row["request_key"]),
    )


def _preview_field_view(row: dict[str, Any]) -> MergePreviewField:
    return MergePreviewField(
        str(row["snapshot_item_id"]),
        str(row["snapshot_item_id"]),
        str(row["external_id"]),
        str(row["media_id"]) if row.get("media_id") else None,
        str(row.get("field_name", row.get("field", ""))),
        row.get("local_record_type"),
        str(row["local_record_id"]) if row.get("local_record_id") else None,
        int(row["local_revision"]),
        row.get("local_value"),
        row.get("remote_value"),
        row.get("baseline_value"),
        row.get("override_value"),
        str(row["classification"]),
        tuple(str(value) for value in (row.get("permitted_choices") or [])),
    )


def _preview_view(row: dict[str, Any], fields: Sequence[dict[str, Any]]) -> MergePreview:
    return MergePreview(
        str(row["preview_id"]),
        str(row["preview_digest"]),
        str(row["snapshot_id"]),
        str(row["snapshot_digest"]),
        str(row["binding_id"]),
        str(row["mapping_version"]),
        str(row["completeness"]),
        _iso(row["created_at"]),
        _iso(row["expires_at"]),
        tuple(_preview_field_view(item) for item in fields),
    )


def _receipt_view(operation: dict[str, Any], rows: Sequence[dict[str, Any]]) -> MergeReceipt:
    items = tuple(
        MergeItemReceipt(
            str(row["snapshot_item_id"]),
            str(row["media_id"]) if row.get("media_id") else None,
            str(row["status"]),
            tuple(str(value) for value in row["decision_ids"]),
            {str(key): int(value) for key, value in row["result_revisions"].items()},
            row.get("error_code"),
        )
        for row in rows
    )
    return MergeReceipt(
        str(operation["operation_id"]),
        str(operation["preview_id"]),
        str(operation["status"]),
        items,
    )


_FIELD_EVENT_TYPES = {
    "status": "library.status_changed",
    "rating": "library.rating_changed",
    "notes": "library.notes_changed",
}


def _remote_status(value: Any) -> str:
    return str(value) if value in LIBRARY_STATUSES else "planned"


def _remote_rating(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10:
        return value
    return None


def _remote_notes(value: Any) -> str | None:
    if isinstance(value, str) and len(value) <= 16384:
        return value
    return None


def _classify(local: Any, remote: Any, baseline: Any, has_baseline: bool) -> str:
    if local == remote:
        return "equal"
    if not has_baseline:
        return "no_baseline"
    local_changed = local != baseline
    remote_changed = remote != baseline
    if local_changed and remote_changed:
        return "both_changed"
    if local_changed:
        return "local_changed"
    if remote_changed:
        return "remote_changed"
    return "equal"


class MediaMergeService:
    """Creates immutable previews and applies only trusted, selected local changes."""

    def __init__(self, store: MergeStore, *, materializer: Materializer | None = None) -> None:
        self.store = store
        self.materializer = materializer

    async def _materialize(
        self,
        context: ServiceRequestContext,
        ref: ProviderEntityRef,
        *,
        title: str | None,
        media_type: str | None,
    ) -> str:
        """Materialize a missing media entity from trusted snapshot identity data.

        The snapshot already carries the provider id, title and media type, so the
        import does not wait for a provider detail lookup per item. The entity is
        created from the snapshot and enriched later; the alternative was one network
        lookup per imported item, which made large imports exceed the tool budget.
        An entry without a snapshot media type still needs the provider lookup: a
        minimal entity would carry an unknown type the provider does not declare.
        """
        if self.materializer is None:
            raise ServiceError("media_materialization_unavailable")
        result = await self.materializer(
            context,
            ref,
            fallback_title=title,
            fallback_media_type=media_type,
            fallback_entity_kind="work",
            resolve_provider=media_type is None,
        )
        media = getattr(result, "media", None)
        media_id = getattr(media, "media_id", None)
        if not isinstance(media_id, str) or not media_id:
            raise ServiceError("media_materialization_failed")
        return media_id

    @staticmethod
    def _mapping_preview_value(item: Mapping[str, Any]) -> dict[str, Any]:
        fields = dict(item.get("remote_fields") or {})
        return {
            "title": item.get("remote_title"),
            "media_type": item.get("remote_media_type"),
            "entity_type": item.get("entity_type"),
            "external_id": item.get("external_id"),
            "status": fields.get("status"),
            "rating": fields.get("rating"),
            "notes": fields.get("notes"),
            "episode_progress": fields.get("episode_progress"),
            "volume_progress": fields.get("volume_progress"),
        }

    @staticmethod
    def _owner(context: ServiceRequestContext) -> str:
        if not context.authorization_subject_ref:
            raise ServiceError("permission_denied")
        return context.authorization_subject_ref

    def _access(self, tx: Any, context: ServiceRequestContext, scope: str) -> str:
        owner = self._owner(context)
        check_context_access(
            tx,
            context,
            tenant_id=context.tenant_id,
            owner_id=owner,
            scope=scope,
        )
        return owner

    def _preview(
        self,
        tx: Any,
        context: ServiceRequestContext,
        preview_id: str,
        *,
        allow_expired: bool = False,
    ) -> dict[str, Any]:
        owner = self._owner(context)
        row = tx.get_merge_preview(preview_id)
        if (
            row is None
            or row["tenant_id"] != context.tenant_id
            or str(row["owner_id"]) != owner
            or row["actor_principal_id"] != context.principal_id
            or row.get("authorization_subject_ref") != context.authorization_subject_ref
            or row.get("delegation_ref") != context.delegation_ref
        ):
            raise ServiceError("not_found")
        if not allow_expired and (
            row["status"] != "active" or _parse_datetime(row["expires_at"]) <= datetime.now(UTC)
        ):
            raise ServiceError("stale_preview")
        return cast(dict[str, Any], row)

    def _binding(self, tx: Any, context: ServiceRequestContext, binding_id: str) -> dict[str, Any]:
        owner = self._owner(context)
        row = tx.get_binding(binding_id)
        if row is None or row["tenant_id"] != context.tenant_id or str(row["owner_id"]) != owner:
            raise ServiceError("not_found")
        if row["status"] != "active":
            raise ServiceError("binding_not_active")
        return cast(dict[str, Any], row)

    async def create_preview(
        self,
        context: ServiceRequestContext,
        snapshot_id: str,
        *,
        request_key: str,
    ) -> MergePreview:
        arguments = {"snapshot_id": snapshot_id}
        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.read")
            snapshot = tx.get_remote_snapshot(snapshot_id)
            if (
                snapshot is None
                or snapshot["tenant_id"] != context.tenant_id
                or str(snapshot["owner_id"]) != owner
            ):
                raise ServiceError("not_found")
            binding = self._binding(tx, context, str(snapshot["binding_id"]))
            replay = begin_idempotent_write(
                tx,
                context,
                action="merge.preview.create",
                request_key=request_key,
                arguments=arguments,
                internal_scope=SYNC_PREVIEW_SCOPE,
            )
            if replay is not None:
                replay_preview_id = replay.get("preview_id")
                if not isinstance(replay_preview_id, str):
                    raise ServiceError("invalid_idempotency_result")
                preview = self._preview(tx, context, replay_preview_id)
                if preview["snapshot_id"] != snapshot_id:
                    raise ServiceError("invalid_idempotency_result")
                self._binding(tx, context, str(preview["binding_id"]))
                stored_fields = tx.list_merge_preview_fields(replay_preview_id)
                return _preview_view(preview, stored_fields)

            now = datetime.now(UTC)
            preview_id = str(uuid4())
            expires_at = (now + _PREVIEW_TTL).isoformat()
            snapshot_items = tx.list_remote_snapshot_items(snapshot_id)
            current_keys = {
                (row["provider"], row["entity_type"], row["external_id"]) for row in snapshot_items
            }
            fields: list[dict[str, Any]] = []
            for item in snapshot_items:
                media_id = item.get("resolved_media_id")
                if not media_id:
                    fields.append(
                        self._new_field(
                            preview_id,
                            item,
                            field="__mapping__",
                            media_id=None,
                            local_record_type=None,
                            local_record_id=None,
                            local_revision=0,
                            local_value=None,
                            remote_value=self._mapping_preview_value(item),
                            baseline_value=None,
                            override_value=None,
                            classification="mapping_missing",
                            choices=("use_remote", "skip"),
                        )
                    )
                    continue
                media = tx.get_visible_media(context.tenant_id, owner, str(media_id))
                mapping = tx.find_by_external_ref(
                    item["provider"], item["entity_type"], item["external_id"]
                )
                if media is None or mapping is None or str(mapping["media_id"]) != str(media_id):
                    fields.append(
                        self._new_field(
                            preview_id,
                            item,
                            field="__mapping__",
                            media_id=None,
                            local_record_type=None,
                            local_record_id=None,
                            local_revision=0,
                            local_value=None,
                            remote_value=self._mapping_preview_value(item),
                            baseline_value=None,
                            override_value=None,
                            classification="mapping_missing",
                            choices=("use_remote", "skip"),
                        )
                    )
                    continue
                library = tx.get_library_item(context.tenant_id, owner, str(media_id))
                if library is None:
                    fields.append(
                        self._new_field(
                            preview_id,
                            item,
                            field=LIBRARY_ITEM_FIELD,
                            media_id=str(media_id),
                            local_record_type="library_item_control",
                            local_record_id=None,
                            local_revision=0,
                            local_value=None,
                            remote_value={"create": True},
                            baseline_value=None,
                            override_value=None,
                            classification="remote_only",
                            choices=("use_remote", "skip"),
                        )
                    )
                for name, value in item["remote_fields"].items():
                    fields.append(
                        self._field_for_remote(
                            tx,
                            context,
                            preview_id,
                            str(binding["binding_id"]),
                            item,
                            str(media_id),
                            library,
                            name,
                            value,
                        )
                    )
                for name in (*LIBRARY_FIELDS, *PROGRESS_UNITS):
                    if name in item["remote_fields"]:
                        continue
                    local_only = self._field_for_remote(
                        tx,
                        context,
                        preview_id,
                        str(binding["binding_id"]),
                        item,
                        str(media_id),
                        library,
                        name,
                        None,
                    )
                    if local_only["local_value"] is not None:
                        local_only["classification"] = "local_only"
                        local_only["permitted_choices"] = ["keep_local", "skip"]
                        fields.append(local_only)

            previous_items = tx.list_latest_complete_snapshot_items(
                str(binding["binding_id"]),
                excluding_snapshot_id=snapshot_id,
                # Baselines never cross accounts: otherwise a different Bangumi
                # account looks like a remote removal of the previous account's
                # exclusive entries.
                external_account_id=str(snapshot["external_account_id"]),
            )
            if previous_items:
                for item in previous_items:
                    key = (item["provider"], item["entity_type"], item["external_id"])
                    if key in current_keys:
                        continue
                    media_id = item.get("resolved_media_id")
                    if not media_id:
                        continue
                    media = tx.get_visible_media(context.tenant_id, owner, str(media_id))
                    library = tx.get_library_item(context.tenant_id, owner, str(media_id))
                    if media is None or library is None:
                        continue
                    classification = (
                        "remote_missing"
                        if snapshot["completeness"] == "complete"
                        else "partial_unknown"
                    )
                    could_remove = classification == "remote_missing"
                    fields.append(
                        self._new_field(
                            preview_id,
                            item,
                            field=REMOTE_PRESENCE_FIELD,
                            media_id=str(media_id),
                            local_record_type="library_item",
                            local_record_id=str(library["library_item_id"]),
                            local_revision=int(library["revision"]),
                            local_value=True,
                            remote_value=None,
                            baseline_value=None,
                            override_value=None,
                            classification=classification,
                            choices=("keep_local", "remove_local", "skip")
                            if could_remove
                            else ("skip",),
                        )
                    )

            fields.sort(key=lambda row: (row["snapshot_item_id"], row["field"]))
            digest_fields = [
                {
                    key: row[key]
                    for key in (
                        "snapshot_item_id",
                        "media_id",
                        "field",
                        "local_record_id",
                        "local_revision",
                        "local_value",
                        "remote_value",
                        "baseline_value",
                        "override_value",
                        "classification",
                        "permitted_choices",
                    )
                }
                for row in fields
            ]
            preview_digest = _digest(
                {
                    "snapshot_id": snapshot_id,
                    "snapshot_digest": snapshot["content_digest"],
                    "mapping_version": snapshot["mapping_version"],
                    "tenant_id": context.tenant_id,
                    "owner_id": owner,
                    "actor": context.principal_id,
                    "subject": context.authorization_subject_ref,
                    "delegation": context.delegation_ref,
                    "fields": digest_fields,
                }
            )
            preview_row = {
                "preview_id": preview_id,
                "tenant_id": context.tenant_id,
                "owner_id": owner,
                "actor_principal_id": context.principal_id,
                "authorization_subject_ref": context.authorization_subject_ref,
                "delegation_ref": context.delegation_ref,
                "binding_id": binding["binding_id"],
                "snapshot_id": snapshot_id,
                "snapshot_digest": snapshot["content_digest"],
                "mapping_version": snapshot["mapping_version"],
                "preview_digest": preview_digest,
                "completeness": snapshot["completeness"],
                "created_at": now.isoformat(),
                "expires_at": expires_at,
            }
            tx.create_merge_preview(preview_row, fields)
            finish_idempotent_write(
                tx,
                context,
                action="merge.preview.create",
                request_key=request_key,
                arguments=arguments,
                result={"preview_id": preview_id},
                internal_scope=SYNC_PREVIEW_SCOPE,
            )
            return _preview_view(preview_row, fields)

    async def get_preview(
        self,
        context: ServiceRequestContext,
        preview_id: str,
        *,
        allow_expired: bool = False,
    ) -> MergePreview:
        with self.store.transaction() as tx:
            self._access(tx, context, "sync.read")
            preview = self._preview(tx, context, preview_id, allow_expired=allow_expired)
            self._binding(tx, context, str(preview["binding_id"]))
            fields = tx.list_merge_preview_fields(preview_id)
            return _preview_view(preview, fields)

    @staticmethod
    def _new_field(
        preview_id: str,
        item: dict[str, Any],
        *,
        field: str,
        media_id: str | None,
        local_record_type: str | None,
        local_record_id: str | None,
        local_revision: int,
        local_value: Any,
        remote_value: Any,
        baseline_value: Any,
        override_value: Any,
        classification: str,
        choices: Sequence[str],
    ) -> dict[str, Any]:
        return {
            "preview_field_id": str(uuid4()),
            "preview_id": preview_id,
            "snapshot_item_id": str(item["snapshot_item_id"]),
            "external_id": str(item["external_id"]),
            "media_id": media_id,
            "field": field,
            "local_record_type": local_record_type,
            "local_record_id": local_record_id,
            "local_revision": local_revision,
            "local_value": local_value,
            "remote_value": remote_value,
            "baseline_value": baseline_value,
            "override_value": override_value,
            "classification": classification,
            "permitted_choices": list(choices),
        }

    def _field_for_remote(
        self,
        tx: Any,
        context: ServiceRequestContext,
        preview_id: str,
        binding_id: str,
        item: dict[str, Any],
        media_id: str,
        library: dict[str, Any] | None,
        name: str,
        remote_value: Any,
    ) -> dict[str, Any]:
        if name in LIBRARY_FIELDS:
            local_type = "library_item"
            local_id = str(library["library_item_id"]) if library else None
            local_revision = int(library["revision"]) if library else 0
            local_value = library.get(name) if library else None
        elif name in PROGRESS_UNITS:
            local_type = "progress_record"
            progress = tx.get_progress(
                context.tenant_id,
                self._owner(context),
                media_id,
                "episodic",
                PROGRESS_UNITS[name],
            )
            local_id = str(progress["progress_id"]) if progress else None
            local_revision = int(progress["revision"]) if progress else 0
            local_value = progress["payload"].get("watched_count") if progress else None
        else:
            return self._new_field(
                preview_id,
                item,
                field=name,
                media_id=media_id,
                local_record_type=None,
                local_record_id=None,
                local_revision=0,
                local_value=None,
                remote_value=None,
                baseline_value=None,
                override_value=None,
                classification="unsupported",
                choices=("skip",),
            )
        previous = tx.get_latest_merge_decision(binding_id, media_id, name)
        baseline = previous.get("baseline_value_json") if previous else None
        override = previous.get("override_value_json") if previous else None
        classification = (
            "remote_only"
            if library is None
            else _classify(local_value, remote_value, baseline, baseline is not None)
        )
        return self._new_field(
            preview_id,
            item,
            field=name,
            media_id=media_id,
            local_record_type=local_type,
            local_record_id=local_id,
            local_revision=local_revision,
            local_value=local_value,
            remote_value=remote_value,
            baseline_value=baseline,
            override_value=override,
            classification=classification,
            choices=("keep_local", "use_remote", "skip") if library else ("use_remote", "skip"),
        )

    def _selection_digest(self, preview_id: str, selections: Sequence[dict[str, Any]]) -> str:
        return _digest(
            {
                "preview_id": preview_id,
                "selections": [
                    {
                        "selection_id": str(row["selection_id"]),
                        "snapshot_item_id": str(row["snapshot_item_id"]),
                        "field": row["field_name"],
                        "choice": row["choice"],
                        "local_revision": int(row["local_revision"]),
                        "request_digest": row["request_digest"],
                    }
                    for row in sorted(selections, key=lambda item: str(item["selection_id"]))
                ],
            }
        )

    async def save_selection(
        self,
        context: ServiceRequestContext,
        *,
        preview_id: str,
        choices: Sequence[MergeChoice],
        request_key: str,
    ) -> tuple[MergeSelection, ...]:
        if not choices or len({(row.item_id, row.field) for row in choices}) != len(choices):
            raise ServiceError("invalid_selection")
        if any(
            row.choice not in {"keep_local", "use_remote", "skip", "remove_local"}
            for row in choices
        ):
            raise ServiceError("invalid_selection")
        arguments = {
            "preview_id": preview_id,
            "choices": [
                {"item_id": row.item_id, "field": row.field, "choice": row.choice}
                for row in sorted(choices, key=lambda item: (item.item_id, item.field))
            ],
        }
        with self.store.transaction() as tx:
            self._access(tx, context, "sync.write")
            preview = self._preview(tx, context, preview_id)
            binding = self._binding(tx, context, str(preview["binding_id"]))
            _ = binding
            replay = begin_idempotent_write(
                tx,
                context,
                action="merge.selection",
                request_key=request_key,
                arguments=arguments,
                internal_scope=SYNC_APPLY_SCOPE,
            )
            if replay is not None:
                rows = replay.get("selections")
                if not isinstance(rows, list):
                    raise ServiceError("invalid_idempotency_result")
                return tuple(
                    MergeSelection(
                        str(row["selection_id"]),
                        str(row["item_id"]),
                        str(row["field"]),
                        str(row["choice"]),
                        int(row["local_revision"]),
                        str(row["request_key"]),
                    )
                    for row in rows
                )
            fields = tx.list_merge_preview_fields(preview_id)
            by_key = {(str(row["snapshot_item_id"]), str(row["field_name"])): row for row in fields}
            item_choices: dict[str, dict[str, str]] = defaultdict(dict)
            prepared: list[tuple[MergeChoice, dict[str, Any]]] = []
            for choice in choices:
                preview_field = by_key.get((choice.item_id, choice.field))
                if preview_field is None or choice.choice not in preview_field["permitted_choices"]:
                    raise ServiceError("invalid_selection")
                if (
                    choice.choice == "use_remote"
                    and not preview_field.get("media_id")
                    and choice.field != "__mapping__"
                ):
                    raise ServiceError("invalid_selection")
                item_choices[choice.item_id][choice.field] = choice.choice
                prepared.append((choice, preview_field))
            for item_id, item_selection in item_choices.items():
                selected_progress = any(
                    name in PROGRESS_UNITS and value == "use_remote"
                    for name, value in item_selection.items()
                )
                selected_library_fields = any(
                    name in LIBRARY_FIELDS and value == "use_remote"
                    for name, value in item_selection.items()
                )
                item_field = by_key.get((item_id, LIBRARY_ITEM_FIELD))
                creates_library = item_selection.get(LIBRARY_ITEM_FIELD) == "use_remote"
                if (
                    (selected_progress or selected_library_fields)
                    and item_field is not None
                    and not creates_library
                ):
                    raise ServiceError("invalid_selection")
            selection_rows: list[dict[str, Any]] = []
            result_rows: list[dict[str, Any]] = []
            now = utc_now().isoformat()
            for choice, preview_field in prepared:
                selection_id = str(uuid4())
                selection_digest = _digest(
                    {
                        "preview_id": preview_id,
                        "item_id": choice.item_id,
                        "field": choice.field,
                        "choice": choice.choice,
                        "local_revision": int(preview_field["local_revision"]),
                    }
                )
                row = {
                    "selection_id": selection_id,
                    "tenant_id": context.tenant_id,
                    "actor_principal_id": context.principal_id,
                    "authorization_subject_ref": context.authorization_subject_ref,
                    "delegation_ref": context.delegation_ref,
                    "preview_id": preview_id,
                    "snapshot_item_id": choice.item_id,
                    "field": choice.field,
                    "local_revision": int(preview_field["local_revision"]),
                    "choice": choice.choice,
                    "request_key": request_key,
                    "request_digest": selection_digest,
                    "created_at": now,
                }
                tx.create_merge_selection(row)
                selection_rows.append(row)
                result_rows.append(
                    {
                        "selection_id": selection_id,
                        "item_id": choice.item_id,
                        "field": choice.field,
                        "choice": choice.choice,
                        "local_revision": row["local_revision"],
                        "request_key": request_key,
                    }
                )
            finish_idempotent_write(
                tx,
                context,
                action="merge.selection",
                request_key=request_key,
                arguments=arguments,
                result={"selections": result_rows},
                internal_scope=SYNC_APPLY_SCOPE,
            )
            return tuple(_selection_view(row) for row in selection_rows)

    async def issue_confirmation(
        self,
        context: ServiceRequestContext,
        *,
        preview_id: str,
        selection_ids: Sequence[str],
        operation_key: str,
    ) -> str:
        if (
            context.principal_kind != "user"
            or context.principal_id != context.authorization_subject_ref
            or context.delegation_ref is not None
            or "sync.write" not in context.scopes
            or not selection_ids
            or len(set(selection_ids)) != len(selection_ids)
            or not isinstance(operation_key, str)
            or not 1 <= len(operation_key) <= 128
        ):
            raise ServiceError("permission_denied")
        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.write")
            preview = self._preview(tx, context, preview_id)
            if str(preview["owner_id"]) != owner:
                raise ServiceError("not_found")
            selections = tx.list_merge_selections(preview_id, selection_ids)
            if (
                len(selections) != len(selection_ids)
                or any(
                    row["actor_principal_id"] != context.principal_id
                    or row.get("authorization_subject_ref") != context.authorization_subject_ref
                    or row.get("delegation_ref") is not None
                    for row in selections
                )
                or len(
                    {(str(row["snapshot_item_id"]), str(row["field_name"])) for row in selections}
                )
                != len(selections)
            ):
                raise ServiceError("invalid_selection")
            selection_digest = self._selection_digest(preview_id, selections)
            token = secrets.token_urlsafe(32)
            token_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
            existing = tx.get_merge_confirmation_by_selection(
                preview_id, selection_digest, operation_key
            )
            if existing is not None:
                raise ServiceError("confirmation_already_issued")
            now = datetime.now(UTC)
            expires_at = min(
                now + _CONFIRMATION_TTL,
                _parse_datetime(preview["expires_at"]),
            )
            tx.create_merge_confirmation(
                {
                    "confirmation_id": str(uuid4()),
                    "confirmation_digest": token_digest,
                    "tenant_id": context.tenant_id,
                    "actor_principal_id": context.principal_id,
                    "authorization_subject_ref": context.authorization_subject_ref,
                    "delegation_key": "",
                    "preview_id": preview_id,
                    "selection_digest": selection_digest,
                    "operation_key": operation_key,
                    "expires_at": expires_at.isoformat(),
                    "created_at": now.isoformat(),
                }
            )
            return token

    async def commit(
        self,
        context: ServiceRequestContext,
        *,
        preview_id: str,
        selection_ids: Sequence[str],
        confirmation_ref: str,
        request_key: str,
    ) -> MergeReceipt:
        if not confirmation_ref:
            raise ServiceError("invalid_arguments")
        return await self._commit(
            context,
            preview_id=preview_id,
            selection_ids=selection_ids,
            confirmation_ref=confirmation_ref,
            request_key=request_key,
        )

    async def resume_commit(
        self,
        context: ServiceRequestContext,
        *,
        preview_id: str,
        selection_ids: Sequence[str],
        request_key: str,
    ) -> MergeReceipt:
        """Finish the pending items of an interrupted commit with the same request key.

        The merge operation already exists, so the confirmation token of the first
        attempt is gone; the confirmation is found by its selection digest instead.
        Only item receipts that are still ``pending`` are applied: completed items are
        never written twice and failed items keep their error.  The caller must have
        established that the previous execution is no longer running.
        """
        return await self._commit(
            context,
            preview_id=preview_id,
            selection_ids=selection_ids,
            confirmation_ref=None,
            request_key=request_key,
        )

    async def _commit(
        self,
        context: ServiceRequestContext,
        *,
        preview_id: str,
        selection_ids: Sequence[str],
        confirmation_ref: str | None,
        request_key: str,
    ) -> MergeReceipt:
        if (
            not selection_ids
            or len(set(selection_ids)) != len(selection_ids)
            or not isinstance(request_key, str)
            or not 1 <= len(request_key) <= 128
        ):
            raise ServiceError("invalid_arguments")
        confirmation_digest = (
            hashlib.sha256(confirmation_ref.encode("utf-8")).hexdigest()
            if confirmation_ref is not None
            else None
        )
        with self.store.transaction() as tx:
            tx.lock_user_for_update(self._owner(context))
            owner = self._access(tx, context, "sync.write")
            operation = tx.get_merge_operation_by_key(
                tenant_id=context.tenant_id,
                actor_principal_id=context.principal_id,
                authorization_subject_key=context.authorization_subject_ref or "",
                delegation_key=context.delegation_ref or "",
                request_key=request_key,
            )
            if confirmation_digest is None and operation is None:
                raise ServiceError("not_found")
            preview = self._preview(tx, context, preview_id, allow_expired=operation is not None)
            selections = tx.list_merge_selections(preview_id, selection_ids)
            if (
                len(selections) != len(selection_ids)
                or any(
                    row["actor_principal_id"] != context.principal_id
                    or row.get("authorization_subject_ref") != context.authorization_subject_ref
                    or row.get("delegation_ref") != context.delegation_ref
                    for row in selections
                )
                or len(
                    {(str(row["snapshot_item_id"]), str(row["field_name"])) for row in selections}
                )
                != len(selections)
            ):
                raise ServiceError("invalid_selection")
            confirmation = (
                tx.get_merge_confirmation(confirmation_digest)
                if confirmation_digest is not None
                else tx.get_merge_confirmation_by_selection(
                    preview_id, self._selection_digest(preview_id, selections), request_key
                )
            )
            if (
                confirmation is None
                or confirmation["tenant_id"] != context.tenant_id
                or confirmation["actor_principal_id"] != context.principal_id
                or str(confirmation["authorization_subject_ref"])
                != str(context.authorization_subject_ref)
                or confirmation["delegation_key"] != (context.delegation_ref or "")
                or str(confirmation["preview_id"]) != preview_id
                or confirmation["operation_key"] != request_key
                or confirmation["selection_digest"]
                != self._selection_digest(preview_id, selections)
            ):
                raise ServiceError("invalid_confirmation")
            now = datetime.now(UTC)
            if (
                confirmation.get("consumed_by_operation_id") is not None
                and confirmation.get("consumed_at") is None
            ):
                raise ServiceError("invalid_confirmation")
            selection_digest = self._selection_digest(preview_id, selections)
            operation_arguments = {
                "preview_id": preview_id,
                "preview_digest": preview["preview_digest"],
                "selection_digest": selection_digest,
                "confirmation_id": str(confirmation["confirmation_id"]),
            }
            operation_digest = _digest(operation_arguments)
            if operation is not None and operation["request_digest"] != operation_digest:
                raise ServiceError("request_key_reused")
            if operation is not None:
                operation_id = str(operation["operation_id"])
                consumed_by = confirmation.get("consumed_by_operation_id")
                if consumed_by is not None and str(consumed_by) != operation_id:
                    raise ServiceError("confirmation_consumed")
                receipts = tx.list_merge_item_receipts(operation_id)
                if operation["status"] in {"completed", "partial"}:
                    return _receipt_view(operation, receipts)
            else:
                if (
                    confirmation.get("consumed_at") is not None
                    or _parse_datetime(confirmation["expires_at"]) <= now
                ):
                    raise ServiceError("confirmation_expired")

            binding = self._binding(tx, context, str(preview["binding_id"]))
            snapshot = tx.get_remote_snapshot(str(preview["snapshot_id"]))
            if (
                snapshot is None
                or snapshot["content_digest"] != preview["snapshot_digest"]
                or snapshot["mapping_version"] != preview["mapping_version"]
            ):
                raise ServiceError("stale_preview")
            has_library_write = any(
                row["choice"] == "use_remote"
                and (
                    row["field_name"] in LIBRARY_FIELDS | {LIBRARY_ITEM_FIELD}
                    or row["field_name"] == "__mapping__"
                )
                or (row["choice"] == "remove_local" and row["field_name"] == REMOTE_PRESENCE_FIELD)
                for row in selections
            )
            has_progress_write = any(
                row["choice"] == "use_remote" and row["field_name"] in PROGRESS_UNITS
                for row in selections
            )
            if has_library_write:
                self._access(tx, context, "library.write")
            if has_progress_write:
                self._access(tx, context, "progress.write")
            if operation is None:
                operation_id = str(uuid4())
                row = {
                    "operation_id": operation_id,
                    "tenant_id": context.tenant_id,
                    "owner_id": owner,
                    "actor_principal_id": context.principal_id,
                    "authorization_subject_ref": context.authorization_subject_ref,
                    "authorization_subject_key": context.authorization_subject_ref or "",
                    "delegation_ref": context.delegation_ref,
                    "delegation_key": context.delegation_ref or "",
                    "preview_id": preview_id,
                    "confirmation_id": str(confirmation["confirmation_id"]),
                    "request_key": request_key,
                    "request_digest": operation_digest,
                    "status": "pending",
                    "created_at": now.isoformat(),
                    "updated_at": now.isoformat(),
                }
                inserted = tx.create_merge_operation(row)
                operation = (
                    row
                    if inserted
                    else tx.get_merge_operation_by_key(
                        tenant_id=context.tenant_id,
                        actor_principal_id=context.principal_id,
                        authorization_subject_key=context.authorization_subject_ref or "",
                        delegation_key=context.delegation_ref or "",
                        request_key=request_key,
                    )
                )
                if operation is None:
                    raise ServiceError("request_in_progress")
                if operation["request_digest"] != operation_digest:
                    raise ServiceError("request_key_reused")
                if inserted:
                    by_item: dict[str, str | None] = {}
                    preview_fields = tx.list_merge_preview_fields(preview_id)
                    fields_by_key = {
                        (str(field["snapshot_item_id"]), str(field["field_name"])): field
                        for field in preview_fields
                    }
                    for selection in selections:
                        field_row = fields_by_key.get(
                            (str(selection["snapshot_item_id"]), str(selection["field_name"]))
                        )
                        if field_row is None:
                            raise ServiceError("invalid_selection")
                        by_item[str(selection["snapshot_item_id"])] = (
                            str(field_row["media_id"]) if field_row.get("media_id") else None
                        )
                    for item_id, media_id in by_item.items():
                        tx.create_merge_item_receipt(
                            {
                                "item_receipt_id": str(uuid4()),
                                "operation_id": str(operation["operation_id"]),
                                "snapshot_item_id": item_id,
                                "media_id": media_id,
                                "created_at": now.isoformat(),
                            }
                        )
            operation_id = str(operation["operation_id"])
            if (
                confirmation.get("consumed_by_operation_id") is not None
                and str(confirmation["consumed_by_operation_id"]) != operation_id
            ):
                raise ServiceError("confirmation_consumed")
            receipts = tx.list_merge_item_receipts(operation_id)
            if operation["status"] in {"completed", "partial"}:
                return _receipt_view(operation, receipts)
            materialization_targets: dict[
                str, tuple[ProviderEntityRef, str | None, str | None]
            ] = {}
            for selection in selections:
                if selection["field_name"] != "__mapping__" or selection["choice"] != "use_remote":
                    continue
                item_id = str(selection["snapshot_item_id"])
                if item_id in materialization_targets:
                    continue
                snapshot_item = tx.get_remote_snapshot_item(item_id)
                if snapshot_item is None:
                    raise ServiceError("stale_preview")
                materialization_targets[item_id] = (
                    ProviderEntityRef(
                        str(snapshot_item["provider"]),
                        str(snapshot_item["entity_type"]),
                        str(snapshot_item["external_id"]),
                    ),
                    snapshot_item.get("remote_title"),
                    snapshot_item.get("remote_media_type"),
                )

        materialized_media: dict[str, str] = {}
        materialization_errors: dict[str, str] = {}
        for item_id, (ref, fallback_title, fallback_media_type) in materialization_targets.items():
            try:
                materialized_media[item_id] = await self._materialize(
                    context,
                    ref,
                    title=fallback_title,
                    media_type=fallback_media_type,
                )
            except ServiceError as error:
                materialization_errors[item_id] = error.code

        with self.store.transaction() as tx:
            self._access(tx, context, "sync.write")
            # Preview fields are immutable once the preview exists, so one read serves
            # every item instead of re-reading them inside each item transaction.
            fields_by_key = {
                (str(field["snapshot_item_id"]), str(field["field_name"])): field
                for field in tx.list_merge_preview_fields(preview_id)
            }

        for initial_receipt in receipts:
            if initial_receipt["status"] != "pending":
                continue
            item_id = str(initial_receipt["snapshot_item_id"])
            if item_id in materialization_errors:
                with self.store.transaction() as tx:
                    tx.lock_merge_operation(operation_id)
                    self._access(tx, context, "sync.write")
                    receipt_id = str(initial_receipt["item_receipt_id"])
                    if tx.get_merge_item_receipt_status(receipt_id) == "pending":
                        tx.finish_merge_item_receipt(
                            receipt_id,
                            status="failed",
                            decision_ids=(),
                            result_revisions={},
                            error_code=materialization_errors[item_id],
                            now=utc_now().isoformat(),
                        )
                continue
            resolved_media_id = materialized_media.get(item_id)
            try:
                with self.store.transaction() as tx:
                    tx.lock_merge_operation(operation_id)
                    self._access(tx, context, "sync.write")
                    operation = tx.get_merge_operation(operation_id)
                    receipt_status = tx.get_merge_item_receipt_status(
                        str(initial_receipt["item_receipt_id"])
                    )
                    if receipt_status is not None and receipt_status != "pending":
                        continue
                    preview = self._preview(tx, context, preview_id, allow_expired=True)
                    binding = self._binding(tx, context, str(preview["binding_id"]))
                    confirmation = (
                        tx.get_merge_confirmation(confirmation_digest)
                        if confirmation_digest is not None
                        else tx.get_merge_confirmation_by_selection(
                            preview_id, selection_digest, request_key
                        )
                    )
                    if (
                        operation is None
                        or confirmation is None
                        or str(operation["confirmation_id"]) != str(confirmation["confirmation_id"])
                    ):
                        raise ServiceError("invalid_confirmation")
                    consumed_by = confirmation.get("consumed_by_operation_id")
                    if consumed_by is None:
                        consumed = tx.consume_merge_confirmation(
                            str(confirmation["confirmation_id"]),
                            operation_id,
                            utc_now().isoformat(),
                        )
                        if consumed != 1:
                            raise ServiceError("confirmation_consumed")
                    elif str(consumed_by) != operation_id:
                        raise ServiceError("confirmation_consumed")
                    item_selections = [
                        row
                        for row in selections
                        if str(row["snapshot_item_id"]) == str(initial_receipt["snapshot_item_id"])
                    ]
                    item_rows = [
                        fields_by_key.get((str(row["snapshot_item_id"]), str(row["field_name"])))
                        for row in item_selections
                    ]
                    if any(row is None for row in item_rows):
                        raise ServiceError("invalid_selection")
                    valid_fields = [row for row in item_rows if row is not None]
                    self._validate_current_fields(
                        tx,
                        context,
                        valid_fields,
                        item_selections,
                        resolved_media_id=resolved_media_id,
                    )
                    decision_ids, revisions = self._apply_item(
                        tx,
                        context,
                        operation,
                        preview,
                        binding,
                        initial_receipt,
                        valid_fields,
                        item_selections,
                        resolved_media_id=resolved_media_id,
                    )
                    finished = tx.finish_merge_item_receipt(
                        str(initial_receipt["item_receipt_id"]),
                        status="completed",
                        decision_ids=decision_ids,
                        result_revisions=revisions,
                        error_code=None,
                        now=utc_now().isoformat(),
                        media_id=resolved_media_id,
                    )
                    if finished != 1:
                        raise ServiceError("merge_commit_failed")
            except ServiceError as error:
                with self.store.transaction() as tx:
                    tx.lock_merge_operation(operation_id)
                    self._access(tx, context, "sync.write")
                    receipt_id = str(initial_receipt["item_receipt_id"])
                    if tx.get_merge_item_receipt_status(receipt_id) == "pending":
                        tx.finish_merge_item_receipt(
                            receipt_id,
                            status="failed",
                            decision_ids=(),
                            result_revisions={},
                            error_code=error.code,
                            now=utc_now().isoformat(),
                            media_id=resolved_media_id,
                        )

        with self.store.transaction() as tx:
            tx.lock_merge_operation(operation_id)
            self._access(tx, context, "sync.write")
            final_rows = tx.list_merge_item_receipts(operation_id)
            status = (
                "completed"
                if all(row["status"] == "completed" for row in final_rows)
                else "partial"
            )
            tx.update_merge_operation_status(operation_id, status, utc_now().isoformat())
            operation = tx.get_merge_operation(operation_id)
            if operation is None:
                raise ServiceError("not_found")
            return _receipt_view(operation, final_rows)

    def _validate_current_fields(
        self,
        tx: Any,
        context: ServiceRequestContext,
        fields: Sequence[dict[str, Any]],
        selections: Sequence[dict[str, Any]],
        *,
        resolved_media_id: str | None = None,
    ) -> None:
        owner = self._owner(context)
        selected_by_key = {
            (str(row["snapshot_item_id"]), str(row["field_name"])): row for row in selections
        }
        create_library_items = {
            str(row["snapshot_item_id"])
            for row in selections
            if row["field_name"] == LIBRARY_ITEM_FIELD and row["choice"] == "use_remote"
        }
        item_cache: dict[str, dict[str, Any] | None] = {}
        progress_cache: dict[tuple[str, str], dict[str, Any] | None] = {}
        for field in fields:
            selection = selected_by_key[(str(field["snapshot_item_id"]), str(field["field_name"]))]
            if int(selection["local_revision"]) != int(field["local_revision"]):
                raise ServiceError("stale_preview")
            media_id = field.get("media_id")
            if field["field_name"] == "__mapping__":
                if resolved_media_id is not None:
                    if tx.get_visible_media(context.tenant_id, owner, resolved_media_id) is None:
                        raise ServiceError("stale_preview")
                    if tx.get_library_item(context.tenant_id, owner, resolved_media_id) is not None:
                        raise ServiceError("stale_preview")
                continue
            if media_id is None:
                raise ServiceError("invalid_selection")
            visible = tx.get_visible_media(context.tenant_id, owner, str(media_id))
            if visible is None:
                raise ServiceError("stale_preview")
            snapshot_item = tx.get_remote_snapshot_item(str(field["snapshot_item_id"]))
            if snapshot_item is None:
                raise ServiceError("stale_preview")
            mapping = tx.find_by_external_ref(
                str(snapshot_item["provider"]),
                str(snapshot_item["entity_type"]),
                str(snapshot_item["external_id"]),
            )
            if mapping is None or str(mapping["media_id"]) != str(media_id):
                raise ServiceError("stale_preview")
            if field["field_name"] == LIBRARY_ITEM_FIELD:
                if tx.get_library_item(context.tenant_id, owner, str(media_id)) is not None:
                    raise ServiceError("stale_preview")
                continue
            if field["field_name"] == REMOTE_PRESENCE_FIELD:
                current = tx.get_library_item(context.tenant_id, owner, str(media_id))
                if (
                    current is None
                    or int(current["revision"]) != int(field["local_revision"])
                    or (
                        field.get("local_record_id")
                        and str(current["library_item_id"]) != str(field["local_record_id"])
                    )
                ):
                    raise ServiceError("stale_preview")
                continue
            if field["local_record_type"] == "library_item":
                if str(media_id) not in item_cache:
                    item_cache[str(media_id)] = tx.get_library_item(
                        context.tenant_id, owner, str(media_id)
                    )
                current = item_cache[str(media_id)]
                if (
                    current is None
                    and str(field["snapshot_item_id"]) in create_library_items
                    and int(field["local_revision"]) == 0
                    and field.get("local_record_id") is None
                ):
                    continue
                if current is None or int(current["revision"]) != int(field["local_revision"]):
                    raise ServiceError("stale_preview")
                if field.get("local_record_id") and str(current["library_item_id"]) != str(
                    field["local_record_id"]
                ):
                    raise ServiceError("stale_preview")
            elif field["local_record_type"] == "progress_record":
                unit_kind = PROGRESS_UNITS[field["field_name"]]
                cache_key = (str(media_id), unit_kind)
                if cache_key not in progress_cache:
                    progress_cache[cache_key] = tx.get_progress(
                        context.tenant_id, owner, str(media_id), "episodic", unit_kind
                    )
                current = progress_cache[cache_key]
                if (current is None and int(field["local_revision"]) != 0) or (
                    current is not None and int(current["revision"]) != int(field["local_revision"])
                ):
                    raise ServiceError("stale_preview")
                if (
                    current is not None
                    and field.get("local_record_id")
                    and str(current["progress_id"]) != str(field["local_record_id"])
                ):
                    raise ServiceError("stale_preview")

    def _apply_item(
        self,
        tx: Any,
        context: ServiceRequestContext,
        operation: dict[str, Any],
        preview: dict[str, Any],
        binding: dict[str, Any],
        receipt: dict[str, Any],
        fields: Sequence[dict[str, Any]],
        selections: Sequence[dict[str, Any]],
        *,
        resolved_media_id: str | None = None,
    ) -> tuple[list[str], dict[str, int]]:
        owner = self._owner(context)
        selected_by_field = {str(row["field_name"]): row for row in selections}
        field_by_name = {str(row["field_name"]): row for row in fields}
        media_id = str(receipt["media_id"]) if receipt.get("media_id") else None
        if media_id is None and resolved_media_id is not None:
            media_id = resolved_media_id
        operation_id = str(operation["operation_id"])
        now = utc_now().isoformat()
        revisions: dict[str, int] = {}
        imported_fields: dict[str, Any] = {}
        if resolved_media_id is not None:
            snapshot_item = tx.get_remote_snapshot_item(str(receipt["snapshot_item_id"]))
            if snapshot_item is not None:
                imported_fields = dict(snapshot_item.get("remote_fields") or {})
        remove_local = (
            selected_by_field.get(REMOTE_PRESENCE_FIELD, {}).get("choice") == "remove_local"
        )
        library: dict[str, Any] | None = None
        if remove_local:
            if media_id is None:
                raise ServiceError("invalid_selection")
            current = tx.get_library_item(context.tenant_id, owner, media_id)
            if current is None:
                raise ServiceError("stale_preview")
            expected = int(field_by_name[REMOTE_PRESENCE_FIELD]["local_revision"])
            if tx.delete_library_item(context.tenant_id, owner, media_id, expected) != 1:
                raise ServiceError("stale_preview")
            append_event(
                tx,
                tenant_id=context.tenant_id,
                owner_id=owner,
                event_type="library.removed",
                source="sync",
                media_id=media_id,
                entity_kind="library_item",
                entity_id=str(current["library_item_id"]),
                old_value={
                    "status": current["status"],
                    "rating": current.get("rating"),
                    "notes": current.get("notes"),
                    "custom_title": current.get("custom_title"),
                },
                new_value=None,
                occurred_at=None,
                operation_id=operation_id,
            )
        else:
            library = tx.get_library_item(context.tenant_id, owner, media_id) if media_id else None
        create_item = (
            not remove_local
            and selected_by_field.get(LIBRARY_ITEM_FIELD, {}).get("choice") == "use_remote"
        )
        create_from_import = (
            not remove_local
            and media_id is not None
            and library is None
            and resolved_media_id is not None
        )
        library_updates: dict[str, Any] = {}
        for name in LIBRARY_FIELDS:
            selection = selected_by_field.get(name)
            if selection and selection["choice"] == "use_remote":
                library_updates[name] = field_by_name[name]["remote_value"]
        if media_id and library is None and (create_item or create_from_import):
            item_id = str(uuid4())
            if create_from_import:
                status_value = _remote_status(imported_fields.get("status"))
                rating_value = _remote_rating(imported_fields.get("rating"))
                notes_value = _remote_notes(imported_fields.get("notes"))
                item_source = "import"
            else:
                status_value = _remote_status(library_updates.get("status"))
                rating_value = _remote_rating(library_updates.get("rating"))
                notes_value = _remote_notes(library_updates.get("notes"))
                item_source = "merge"
            tx.create_library_item(
                item_id,
                context.tenant_id,
                owner,
                media_id,
                status_value,
                rating_value,
                notes_value,
                item_source,
                now,
            )
            library = tx.get_library_item(context.tenant_id, owner, media_id)
            if library is None:
                raise ServiceError("merge_commit_failed")
            revisions["library"] = int(library["revision"])
            append_event(
                tx,
                tenant_id=context.tenant_id,
                owner_id=owner,
                event_type="library.imported" if create_from_import else "library.added",
                source="sync" if create_from_import else "merge",
                media_id=media_id,
                entity_kind="library_item",
                entity_id=item_id,
                old_value=None,
                new_value={
                    "status": status_value,
                    "rating": rating_value,
                    "notes": notes_value,
                    "episode_progress": imported_fields.get("episode_progress"),
                    "volume_progress": imported_fields.get("volume_progress"),
                },
                occurred_at=None if create_from_import else now,
                operation_id=operation_id,
                source_reference={
                    "operation_id": operation_id,
                    "initial_state": create_from_import,
                },
            )
            if create_from_import:
                imported_values = (
                    ("status", status_value),
                    ("rating", rating_value),
                    ("notes", notes_value),
                )
                for imported_name, imported_value in imported_values:
                    if imported_value is None:
                        continue
                    tx.create_merge_decision(
                        {
                            "decision_id": str(uuid4()),
                            "operation_id": operation_id,
                            "item_receipt_id": str(receipt["item_receipt_id"]),
                            "binding_id": str(binding["binding_id"]),
                            "snapshot_id": str(preview["snapshot_id"]),
                            "snapshot_item_id": str(receipt["snapshot_item_id"]),
                            "media_id": media_id,
                            "field": imported_name,
                            "choice": "use_remote",
                            "local_record_type": "library_item",
                            "local_record_id": item_id,
                            "local_revision_before": 0,
                            "local_revision_after": revisions.get("library"),
                            "remote_value": imported_value,
                            "baseline_value": imported_value,
                            "override_value": None,
                            "occurred_at": now,
                        }
                    )
        elif media_id and library is not None and library_updates:
            old_values = {name: library.get(name) for name in library_updates}
            status = str(library_updates.get("status", library["status"]))
            rating = library_updates.get("rating", library.get("rating"))
            notes = library_updates.get("notes", library.get("notes"))
            custom_title = library.get("custom_title")
            pinned = bool(library.get("pinned", False))
            expected = int(library["revision"])
            if (
                tx.update_library_item(
                    context.tenant_id,
                    owner,
                    media_id,
                    status,
                    rating,
                    notes,
                    custom_title,
                    pinned,
                    expected,
                    now,
                )
                != 1
            ):
                raise ServiceError("stale_preview")
            revisions["library"] = expected + 1
            library = tx.get_library_item(context.tenant_id, owner, media_id)
            item_id = str(library["library_item_id"]) if library is not None else ""
            for name, new_value in library_updates.items():
                old_value = old_values.get(name)
                if new_value == old_value:
                    continue
                append_event(
                    tx,
                    tenant_id=context.tenant_id,
                    owner_id=owner,
                    event_type=_FIELD_EVENT_TYPES[name],
                    source="merge",
                    media_id=media_id,
                    entity_kind="library_item",
                    entity_id=item_id,
                    old_value=old_value,
                    new_value=new_value,
                    occurred_at=now,
                    operation_id=operation_id,
                )
        for name, unit_kind in PROGRESS_UNITS.items():
            selection = selected_by_field.get(name)
            if selection is None or selection["choice"] != "use_remote":
                continue
            if media_id is None or library is None:
                raise ServiceError("invalid_selection")
            remote_count = field_by_name[name]["remote_value"]
            if (
                not isinstance(remote_count, int)
                or isinstance(remote_count, bool)
                or remote_count < 0
            ):
                raise ServiceError("invalid_selection")
            current = tx.get_progress(context.tenant_id, owner, media_id, "episodic", unit_kind)
            payload = {
                "kind": "episodic",
                "payload_version": 1,
                "watched_count": remote_count,
                "total_units": None,
            }
            if current is None:
                if int(field_by_name[name]["local_revision"]) != 0:
                    raise ServiceError("stale_preview")
                progress_id = str(uuid4())
                tx.create_progress(
                    progress_id,
                    context.tenant_id,
                    owner,
                    media_id,
                    "episodic",
                    unit_kind,
                    payload,
                    "merge",
                    now,
                )
                revisions[name] = 1
                append_event(
                    tx,
                    tenant_id=context.tenant_id,
                    owner_id=owner,
                    event_type="progress.updated",
                    source="merge",
                    media_id=media_id,
                    entity_kind="progress_record",
                    entity_id=progress_id,
                    old_value=None,
                    new_value=payload,
                    occurred_at=now,
                    operation_id=operation_id,
                )
            else:
                expected = int(field_by_name[name]["local_revision"])
                if int(current["revision"]) != expected:
                    raise ServiceError("stale_preview")
                if (
                    tx.update_progress(
                        context.tenant_id,
                        owner,
                        media_id,
                        "episodic",
                        unit_kind,
                        payload,
                        expected,
                        "merge",
                        now,
                    )
                    != 1
                ):
                    raise ServiceError("stale_preview")
                revisions[name] = expected + 1
                append_event(
                    tx,
                    tenant_id=context.tenant_id,
                    owner_id=owner,
                    event_type="progress.updated",
                    source="merge",
                    media_id=media_id,
                    entity_kind="progress_record",
                    entity_id=str(current["progress_id"]),
                    old_value=current.get("payload"),
                    new_value=payload,
                    occurred_at=now,
                    operation_id=operation_id,
                )

        if create_from_import and media_id and library is not None:
            for name, unit_kind in PROGRESS_UNITS.items():
                remote_count = imported_fields.get(name)
                if (
                    not isinstance(remote_count, int)
                    or isinstance(remote_count, bool)
                    or remote_count < 0
                ):
                    continue
                if (
                    tx.get_progress(context.tenant_id, owner, media_id, "episodic", unit_kind)
                    is not None
                ):
                    continue
                progress_id = str(uuid4())
                payload = {
                    "kind": "episodic",
                    "payload_version": 1,
                    "watched_count": remote_count,
                    "total_units": None,
                }
                tx.create_progress(
                    progress_id,
                    context.tenant_id,
                    owner,
                    media_id,
                    "episodic",
                    unit_kind,
                    payload,
                    "sync",
                    now,
                )
                revisions[name] = 1
                append_event(
                    tx,
                    tenant_id=context.tenant_id,
                    owner_id=owner,
                    event_type="progress.updated",
                    source="sync",
                    media_id=media_id,
                    entity_kind="progress_record",
                    entity_id=progress_id,
                    old_value=None,
                    new_value=payload,
                    occurred_at=None,
                    operation_id=operation_id,
                )

        decision_ids: list[str] = []
        for field in fields:
            name = str(field["field_name"])
            selection = selected_by_field.get(name)
            if selection is None:
                continue
            choice = str(selection["choice"])
            if name == LIBRARY_ITEM_FIELD:
                current_value = None
                after_revision = revisions.get("library")
            elif name in LIBRARY_FIELDS:
                current_value = field.get("local_value")
                after_revision = revisions.get("library", field.get("local_revision"))
            elif name in PROGRESS_UNITS:
                current_value = field.get("local_value")
                after_revision = revisions.get(name, field.get("local_revision"))
            elif name == "__mapping__":
                current_value = None
                after_revision = revisions.get("library")
            elif name == REMOTE_PRESENCE_FIELD:
                current_value = field.get("local_value")
                after_revision = None if remove_local else field.get("local_revision")
            else:
                current_value = field.get("local_value")
                after_revision = field.get("local_revision")
            baseline = field.get("baseline_value")
            override = field.get("override_value")
            if choice == "use_remote":
                baseline = field.get("remote_value")
                override = None
            elif choice == "keep_local":
                baseline = field.get("remote_value")
                override = current_value
            decision_id = str(uuid4())
            tx.create_merge_decision(
                {
                    "decision_id": decision_id,
                    "operation_id": str(operation["operation_id"]),
                    "item_receipt_id": str(receipt["item_receipt_id"]),
                    "binding_id": str(binding["binding_id"]),
                    "snapshot_id": str(preview["snapshot_id"]),
                    "snapshot_item_id": str(receipt["snapshot_item_id"]),
                    "media_id": media_id,
                    "field": name,
                    "choice": choice,
                    "local_record_type": field.get("local_record_type"),
                    "local_record_id": field.get("local_record_id"),
                    "local_revision_before": int(field["local_revision"]),
                    "local_revision_after": int(after_revision)
                    if after_revision is not None
                    else None,
                    "remote_value": field.get("remote_value"),
                    "baseline_value": baseline,
                    "override_value": override,
                    "occurred_at": now,
                }
            )
            decision_ids.append(decision_id)
        return decision_ids, revisions

    async def get_receipt(self, context: ServiceRequestContext, operation_id: str) -> MergeReceipt:
        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.read")
            operation = tx.get_merge_operation(operation_id)
            if (
                operation is None
                or operation["tenant_id"] != context.tenant_id
                or str(operation["owner_id"]) != owner
                or operation["actor_principal_id"] != context.principal_id
            ):
                raise ServiceError("not_found")
            rows = tx.list_merge_item_receipts(operation_id)
            return _receipt_view(operation, rows)

    async def get_receipt_by_key(
        self, context: ServiceRequestContext, request_key: str
    ) -> MergeReceipt:
        if not isinstance(request_key, str) or not 1 <= len(request_key) <= 128:
            raise ServiceError("invalid_arguments")
        with self.store.transaction() as tx:
            owner = self._access(tx, context, "sync.read")
            operation = tx.get_merge_operation_by_key(
                tenant_id=context.tenant_id,
                actor_principal_id=context.principal_id,
                authorization_subject_key=context.authorization_subject_ref or "",
                delegation_key=context.delegation_ref or "",
                request_key=request_key,
            )
            if operation is None or str(operation["owner_id"]) != owner:
                raise ServiceError("not_found")
            rows = tx.list_merge_item_receipts(str(operation["operation_id"]))
            return _receipt_view(operation, rows)


def _parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    raise ServiceError("invalid_timestamp")
