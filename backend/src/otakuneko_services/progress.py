from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any
from uuid import uuid4

from otakuneko_services.business_events import append_event
from otakuneko_services.context import (
    begin_idempotent_write,
    check_context_access,
    finish_idempotent_write,
)
from otakuneko_services.contracts import (
    ProgressRecord,
    ProgressUnitState,
    ProgressView,
    ServiceError,
    ServiceRequestContext,
    utc_now,
)
from otakuneko_services.ports import RepositorySet


@dataclass(frozen=True, slots=True)
class EpisodicProgress:
    watched_count: int
    total_units: int | None


@dataclass(frozen=True, slots=True)
class CompletionProgress:
    completed: bool


@dataclass(frozen=True, slots=True)
class ReadingProgress:
    unit: str
    position: int | float
    total: int | None


def _payload(
    kind: str, value: EpisodicProgress | CompletionProgress | ReadingProgress, unit_kind: str
) -> dict[str, Any]:
    if isinstance(value, EpisodicProgress):
        if unit_kind not in {"episode", "volume", "chapter"}:
            raise ServiceError("invalid_progress_unit")
        if value.watched_count < 0 or (value.total_units is not None and value.total_units <= 0):
            raise ServiceError("invalid_progress_payload")
        if value.total_units is not None and value.watched_count > value.total_units:
            raise ServiceError("invalid_progress_payload")
        return {"kind": "episodic", "payload_version": 1, **asdict(value)}
    if isinstance(value, CompletionProgress):
        if unit_kind or not isinstance(value.completed, bool):
            raise ServiceError("invalid_progress_unit")
        return {"kind": "completion", "payload_version": 1, **asdict(value)}
    if isinstance(value, ReadingProgress):
        if unit_kind or value.unit not in {"page", "chapter", "percent"}:
            raise ServiceError("invalid_progress_unit")
        if value.position < 0 or (value.unit == "percent" and value.position > 100):
            raise ServiceError("invalid_progress_payload")
        if value.unit == "percent" and value.total is not None:
            raise ServiceError("invalid_progress_payload")
        if value.unit in {"page", "chapter"} and value.total is not None and value.total <= 0:
            raise ServiceError("invalid_progress_payload")
        if value.total is not None and value.position > value.total:
            raise ServiceError("invalid_progress_payload")
        return {"kind": "reading", "payload_version": 1, **asdict(value)}
    raise ServiceError("unsupported_progress_kind")


def _typed_payload(
    payload: dict[str, Any],
) -> EpisodicProgress | CompletionProgress | ReadingProgress:
    kind = payload.get("kind")
    if kind == "episodic":
        return EpisodicProgress(payload["watched_count"], payload["total_units"])
    if kind == "completion":
        return CompletionProgress(payload["completed"])
    if kind == "reading":
        return ReadingProgress(payload["unit"], payload["position"], payload["total"])
    raise ServiceError("unsupported_progress_kind")


def _record(row: dict[str, Any]) -> ProgressRecord:
    return ProgressRecord(
        str(row["progress_id"]),
        str(row["tenant_id"]),
        str(row["owner_id"]),
        str(row["media_id"]),
        str(row["kind"]),
        str(row["unit_kind"]),
        _typed_payload(row["payload"]),
        int(row["revision"]),
        str(row["last_source"]),
        row["updated_at"].isoformat()
        if hasattr(row["updated_at"], "isoformat")
        else str(row["updated_at"]),
    )


def _record_from_result(row: dict[str, Any]) -> ProgressRecord:
    value = dict(row)
    payload = dict(value["payload"])
    # Idempotency receipts persist the typed payload via ``asdict``, which drops
    # the discriminated ``kind`` field that ``_typed_payload`` needs.
    payload.setdefault("kind", value["kind"])
    value["payload"] = _typed_payload(payload)
    return ProgressRecord(**value)


def _unit_state(row: dict[str, Any]) -> ProgressUnitState:
    updated = row["updated_at"]
    return ProgressUnitState(
        str(row["unit_media_id"]),
        str(row["unit_kind"]),
        str(row["state"]),
        row["position"],
        updated.isoformat() if hasattr(updated, "isoformat") else str(updated),
    )


class ProgressService:
    def __init__(self, repositories: RepositorySet) -> None:
        self.repositories = repositories

    async def put(
        self,
        context: ServiceRequestContext,
        media_id: str,
        payload: EpisodicProgress | CompletionProgress | ReadingProgress,
        *,
        unit_kind: str,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> ProgressRecord:
        if expected_revision < 0:
            raise ServiceError("invalid_revision")
        kind = (
            "episodic"
            if isinstance(payload, EpisodicProgress)
            else "completion"
            if isinstance(payload, CompletionProgress)
            else "reading"
            if isinstance(payload, ReadingProgress)
            else "unsupported"
        )
        payload_json = _payload(kind, payload, unit_kind)
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {
            "media_id": media_id,
            "kind": kind,
            "unit_kind": unit_kind,
            "payload": payload_json,
            "expected_revision": expected_revision,
        }
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="progress.write"
            )
            media = tx.get_visible_media(context.tenant_id, owner_id, media_id)
            if media is None:
                raise ServiceError("not_found")
            if (
                isinstance(payload, ReadingProgress)
                and payload.total is not None
                and media["entity_kind"] != "edition"
            ):
                raise ServiceError("invalid_progress_payload")
            if tx.get_library_item(context.tenant_id, owner_id, media_id) is None:
                raise ServiceError("not_found")
            if kind == "episodic":
                unit_states = tx.list_unit_states(context.tenant_id, owner_id, media_id)
                derived = tx.count_watched_unit_states(
                    context.tenant_id, owner_id, media_id, unit_kind
                )
                if any(row["unit_kind"] == unit_kind for row in unit_states) and (
                    payload_json["watched_count"] != derived
                ):
                    raise ServiceError("inconsistent_progress")
            replay = begin_idempotent_write(
                tx,
                context,
                action="progress.put",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return _record_from_result(replay)
            current = tx.get_progress(context.tenant_id, owner_id, media_id, kind, unit_kind)
            previous_payload = current["payload"] if current is not None else None
            now = utc_now().isoformat()
            source = "local" if context.principal_id == owner_id else "agent"
            if current is None:
                if expected_revision != 0:
                    raise ServiceError("revision_mismatch", current_revision=0)
                progress_id = str(uuid4())
                tx.create_progress(
                    progress_id,
                    context.tenant_id,
                    owner_id,
                    media_id,
                    kind,
                    unit_kind,
                    payload_json,
                    source,
                    now,
                )
                current = tx.get_progress(context.tenant_id, owner_id, media_id, kind, unit_kind)
            else:
                if expected_revision == 0 or int(current["revision"]) != expected_revision:
                    raise ServiceError(
                        "revision_mismatch", current_revision=int(current["revision"])
                    )
                updated = tx.update_progress(
                    context.tenant_id,
                    owner_id,
                    media_id,
                    kind,
                    unit_kind,
                    payload_json,
                    expected_revision,
                    source,
                    now,
                )
                if updated != 1:
                    latest = tx.get_progress(context.tenant_id, owner_id, media_id, kind, unit_kind)
                    raise ServiceError(
                        "revision_mismatch",
                        current_revision=int(latest["revision"]) if latest else 0,
                    )
                current = tx.get_progress(context.tenant_id, owner_id, media_id, kind, unit_kind)
            if current is None:
                raise ServiceError("not_found")
            result = _record(current)
            append_event(
                tx,
                tenant_id=context.tenant_id,
                owner_id=owner_id,
                media_id=media_id,
                entity_kind="progress_record",
                entity_id=result.progress_id,
                event_type="progress.updated",
                old_value=previous_payload,
                new_value=payload_json,
                occurred_at=now,
                source=source,
                request_key=request_key,
            )
            finish_idempotent_write(
                tx,
                context,
                action="progress.put",
                request_key=request_key,
                arguments=args,
                result={field: getattr(result, field) for field in result.__dataclass_fields__},
                internal_scope=internal_scope,
            )
            return result

    async def get(
        self, context: ServiceRequestContext, media_id: str, *, kind: str, unit_kind: str = ""
    ) -> ProgressRecord:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="progress.read"
            )
            row = tx.get_progress(context.tenant_id, owner_id, media_id, kind, unit_kind)
        if row is None:
            raise ServiceError("not_found")
        return _record(row)

    async def set_record(
        self,
        context: ServiceRequestContext,
        media_id: str,
        payload: EpisodicProgress | CompletionProgress | ReadingProgress,
        *,
        unit_kind: str = "",
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> ProgressRecord:
        return await self.put(
            context,
            media_id,
            payload,
            unit_kind=unit_kind,
            expected_revision=expected_revision,
            request_key=request_key,
            internal_scope=internal_scope,
        )

    async def get_progress(self, context: ServiceRequestContext, media_id: str) -> ProgressView:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="progress.read"
            )
            if tx.get_visible_media(context.tenant_id, owner_id, media_id) is None:
                raise ServiceError("not_found")
            records_rows = tx.list_progress(context.tenant_id, owner_id, media_id)
            unit_rows = tx.list_unit_states(context.tenant_id, owner_id, media_id)
        records = tuple(_record(row) for row in records_rows)
        units = tuple(_unit_state(row) for row in unit_rows)
        episode_record = next(
            (
                record
                for record in records
                if record.kind == "episodic" and record.unit_kind == "episode"
            ),
            None,
        )
        volume_record = next(
            (
                record
                for record in records
                if record.kind == "episodic" and record.unit_kind == "volume"
            ),
            None,
        )
        episode_states = [unit for unit in units if unit.unit_kind == "episode"]
        volume_states = [unit for unit in units if unit.unit_kind == "volume"]
        episode_count = (
            sum(unit.state in {"watched", "read"} for unit in episode_states)
            if episode_states
            else episode_record.payload.watched_count
            if episode_record is not None and isinstance(episode_record.payload, EpisodicProgress)
            else None
        )
        volume_count = (
            sum(unit.state in {"watched", "read"} for unit in volume_states)
            if volume_states
            else volume_record.payload.watched_count
            if volume_record is not None and isinstance(volume_record.payload, EpisodicProgress)
            else None
        )
        return ProgressView(media_id, records, units, episode_count, volume_count)

    async def set_unit_states(
        self,
        context: ServiceRequestContext,
        media_id: str,
        unit_kind: str,
        units: list[dict[str, Any]],
        *,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> ProgressRecord:
        entity_kinds = {"episode", "volume", "chapter"}
        if (
            unit_kind not in entity_kinds
            or not isinstance(units, list)
            or len(units) > 200
            or expected_revision < 0
        ):
            raise ServiceError("invalid_progress_payload")
        clean_units: list[dict[str, Any]] = []
        seen: set[str] = set()
        for unit in units:
            if not isinstance(unit, dict) or set(unit) - {"unit_media_id", "state", "position"}:
                raise ServiceError("invalid_progress_payload")
            unit_id = unit.get("unit_media_id")
            state = unit.get("state")
            position = unit.get("position")
            if (
                not isinstance(unit_id, str)
                or not unit_id
                or unit_id in seen
                or not isinstance(state, str)
                or state not in {"watched", "read", "played", "skipped"}
                or (position is not None and not isinstance(position, dict))
            ):
                raise ServiceError("invalid_progress_payload")
            seen.add(unit_id)
            clean_units.append({"unit_media_id": unit_id, "state": state, "position": position})
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {
            "media_id": media_id,
            "unit_kind": unit_kind,
            "units": clean_units,
            "expected_revision": expected_revision,
        }
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="progress.write"
            )
            if tx.get_visible_media(context.tenant_id, owner_id, media_id) is None:
                raise ServiceError("not_found")
            if tx.get_library_item(context.tenant_id, owner_id, media_id) is None:
                raise ServiceError("not_found")
            replay = begin_idempotent_write(
                tx,
                context,
                action="progress.set_unit_states",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return _record_from_result(replay)
            for unit in clean_units:
                media = tx.get_visible_media(context.tenant_id, owner_id, unit["unit_media_id"])
                if (
                    media is None
                    or media["entity_kind"] != unit_kind
                    or not tx.has_media_relation("contains", media_id, unit["unit_media_id"])
                ):
                    raise ServiceError("invalid_relation")
            current = tx.get_progress(context.tenant_id, owner_id, media_id, "episodic", unit_kind)
            if current is None and expected_revision != 0:
                raise ServiceError("not_found")
            if current is not None and int(current["revision"]) != expected_revision:
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            now = utc_now().isoformat()
            watched = sum(unit["state"] in {"watched", "read"} for unit in clean_units)
            total = current["payload"].get("total_units") if current is not None else None
            progress_payload = {
                "kind": "episodic",
                "payload_version": 1,
                "watched_count": watched,
                "total_units": total,
            }
            tx.replace_unit_states(
                context.tenant_id, owner_id, media_id, unit_kind, clean_units, now
            )
            source = "local" if context.principal_id == owner_id else "agent"
            if current is None:
                tx.create_progress(
                    str(uuid4()),
                    context.tenant_id,
                    owner_id,
                    media_id,
                    "episodic",
                    unit_kind,
                    progress_payload,
                    source,
                    now,
                )
            else:
                changed = tx.update_progress(
                    context.tenant_id,
                    owner_id,
                    media_id,
                    "episodic",
                    unit_kind,
                    progress_payload,
                    expected_revision,
                    source,
                    now,
                )
                if changed != 1:
                    raise ServiceError(
                        "revision_mismatch", current_revision=int(current["revision"])
                    )
            row = tx.get_progress(context.tenant_id, owner_id, media_id, "episodic", unit_kind)
            if row is None:
                raise ServiceError("not_found")
            result = _record(row)
            append_event(
                tx,
                tenant_id=context.tenant_id,
                owner_id=owner_id,
                media_id=media_id,
                entity_kind="progress_record",
                entity_id=result.progress_id,
                event_type="progress.updated",
                old_value=current["payload"] if current is not None else None,
                new_value=progress_payload,
                occurred_at=now,
                source=source,
                request_key=request_key,
            )
            finish_idempotent_write(
                tx,
                context,
                action="progress.set_unit_states",
                request_key=request_key,
                arguments=args,
                result={field: getattr(result, field) for field in result.__dataclass_fields__},
                internal_scope=internal_scope,
            )
            return result

    async def delete_record(
        self,
        context: ServiceRequestContext,
        progress_id: str,
        *,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> None:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"progress_id": progress_id, "expected_revision": expected_revision}
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="progress.write"
            )
            replay = begin_idempotent_write(
                tx,
                context,
                action="progress.delete",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return
            current = tx.get_progress_by_id(context.tenant_id, owner_id, progress_id)
            if current is None:
                raise ServiceError("not_found")
            if int(current["revision"]) != expected_revision:
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            append_event(
                tx,
                tenant_id=context.tenant_id,
                owner_id=owner_id,
                media_id=str(current["media_id"]),
                entity_kind="progress_record",
                entity_id=progress_id,
                event_type="progress.updated",
                old_value=current["payload"],
                new_value=None,
                occurred_at=utc_now().isoformat(),
                source="local" if context.principal_id == owner_id else "agent",
                request_key=request_key,
            )
            if tx.delete_progress(context.tenant_id, owner_id, progress_id, expected_revision) != 1:
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            if current["unit_kind"]:
                tx.delete_unit_states(
                    context.tenant_id, owner_id, current["media_id"], current["unit_kind"]
                )
            finish_idempotent_write(
                tx,
                context,
                action="progress.delete",
                request_key=request_key,
                arguments=args,
                result={"deleted": True},
                internal_scope=internal_scope,
            )
