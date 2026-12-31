from __future__ import annotations

import base64
import binascii
import json
import unicodedata
from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

from otakuneko_services.business_events import append_event
from otakuneko_services.context import (
    begin_idempotent_write,
    check_context_access,
    finish_idempotent_write,
)
from otakuneko_services.contracts import (
    LibraryCommunityRating,
    LibraryItem,
    LibraryLookupEntry,
    LibraryLookupResult,
    LibraryPage,
    LibraryProgressSummary,
    LocalMedia,
    ServiceError,
    ServiceRequestContext,
    utc_now,
)
from otakuneko_services.media_projection import (
    community_rating_from_rows,
    cover_url_from_rows,
    display_title_from_rows,
    library_item_from_row,
    summarize_progress_rows,
)
from otakuneko_services.normalization import normalize_catalog_title
from otakuneko_services.ports import RepositorySet

MEDIA_TYPES = frozenset({"anime", "manga", "movie", "tv", "book", "game", "music", "other"})
ENTITY_KINDS = frozenset(
    {"work", "series", "season", "episode", "edition", "volume", "chapter", "track"}
)
LIBRARY_STATUSES = frozenset({"planned", "in_progress", "completed", "on_hold", "dropped"})


def _item(
    row: dict[str, Any],
    tags: tuple[str, ...] = (),
    *,
    cover_url: str | None = None,
    progress: LibraryProgressSummary | None = None,
    community_rating: LibraryCommunityRating | None = None,
    display_title: str | None = None,
    bangumi_id: str | None = None,
) -> LibraryItem:
    return library_item_from_row(
        row,
        tags,
        cover_url=cover_url,
        progress=progress,
        community_rating=community_rating,
        display_title=display_title,
        bangumi_id=bangumi_id,
    )


def _media(row: dict[str, Any]) -> LocalMedia:
    return LocalMedia(
        str(row["media_id"]),
        str(row["tenant_id"]),
        str(row["owner_id"]),
        str(row["canonical_title"]),
        str(row["media_type"]),
        str(row["entity_kind"]),
        cast(int, row["revision"]),
    )


def _item_from_result(row: dict[str, Any]) -> LibraryItem:
    return LibraryItem(
        str(row["library_item_id"]),
        str(row["tenant_id"]),
        str(row["owner_id"]),
        str(row["media_id"]),
        str(row["status"]),
        cast(int | None, row.get("rating")),
        cast(str | None, row.get("notes")),
        str(row["source"]),
        cast(int, row["revision"]),
        tuple(cast(list[str] | tuple[str, ...], row.get("tags", ()))),
        str(row.get("created_at", "")),
        str(row.get("updated_at", "")),
        str(row.get("media_title", "")),
        str(row.get("media_type", "other")),
        str(row.get("entity_kind", "work")),
        cast(str | None, row.get("custom_title")),
        cast(str | None, row.get("media_title_source")),
        pinned=bool(row.get("pinned", False)),
        cover_url=str(row["cover_url"]) if isinstance(row.get("cover_url"), str) else None,
        progress=_replay_progress(row.get("progress")),
        community_rating=_replay_community_rating(row.get("community_rating")),
        display_title=(
            str(row["display_title"]) if isinstance(row.get("display_title"), str) else None
        ),
        bangumi_id=str(row["bangumi_id"]) if isinstance(row.get("bangumi_id"), str) else None,
    )


def _replay_progress(value: Any) -> LibraryProgressSummary | None:
    """Rebuild the stored progress digest of an idempotent replay response."""
    if not isinstance(value, dict):
        return None
    kind = value.get("kind")
    unit_kind = value.get("unit_kind")
    current = value.get("current")
    total = value.get("total")
    if (
        not isinstance(kind, str)
        or not isinstance(unit_kind, str)
        or isinstance(current, bool)
        or not isinstance(current, (int, float))
    ):
        return None
    return LibraryProgressSummary(
        kind,
        unit_kind,
        current,
        total if isinstance(total, int) and not isinstance(total, bool) else None,
    )


def _replay_community_rating(value: Any) -> LibraryCommunityRating | None:
    """Rebuild the stored community rating of an idempotent replay response."""
    if not isinstance(value, dict):
        return None
    score = value.get("score")
    scale_min = value.get("scale_min")
    scale_max = value.get("scale_max")
    provider = value.get("provider")
    if (
        not isinstance(provider, str)
        or isinstance(score, bool)
        or not isinstance(score, (int, float))
        or isinstance(scale_min, bool)
        or not isinstance(scale_min, (int, float))
        or isinstance(scale_max, bool)
        or not isinstance(scale_max, (int, float))
    ):
        return None
    vote_count = value.get("vote_count")
    return LibraryCommunityRating(
        float(score),
        float(scale_min),
        float(scale_max),
        provider,
        vote_count if isinstance(vote_count, int) and not isinstance(vote_count, bool) else None,
    )


def _projected_item(
    tx: Any, context: ServiceRequestContext, owner_id: str, row: dict[str, Any]
) -> LibraryItem:
    """Build the same DTO as ``list_items`` for a single row.

    Write endpoints return this so clients can merge the response into a cached
    list item without losing read projections (cover, progress, titles).
    """
    item_id = str(row["library_item_id"])
    media_id = str(row["media_id"])
    media_ids = (media_id,)
    cover_images = tx.list_cover_images_batch(media_ids)
    progress_by_media = tx.list_progress_batch(context.tenant_id, owner_id, media_ids)
    ratings_by_media = tx.list_ratings_batch(media_ids)
    translated_titles = tx.list_translated_titles_batch(media_ids)
    bangumi_ids = tx.list_external_refs_batch(media_ids, "bangumi")
    return _item(
        row,
        tuple(tx.get_library_item_tags(context.tenant_id, owner_id, item_id)),
        cover_url=cover_url_from_rows(cover_images.get(media_id, ())),
        progress=summarize_progress_rows(progress_by_media.get(media_id, ())),
        community_rating=community_rating_from_rows(ratings_by_media.get(media_id, ())),
        display_title=display_title_from_rows(
            str(row.get("media_title", "")), translated_titles.get(media_id, ())
        ),
        bangumi_id=bangumi_ids.get(media_id),
    )


def _tags(values: list[str] | tuple[str, ...]) -> list[tuple[str, str]]:
    if len(values) > 32:
        raise ServiceError("invalid_library_item")
    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            raise ServiceError("invalid_library_item")
        display = " ".join(value.split())
        if not 1 <= len(display) <= 64:
            raise ServiceError("invalid_library_item")
        normalized = " ".join(unicodedata.normalize("NFKC", display).casefold().split())
        if normalized not in seen:
            seen.add(normalized)
            result.append((display, normalized))
    return result


def _tag_cursor(value: str | None) -> tuple[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 2048:
        raise ServiceError("invalid_cursor")
    try:
        decoded = json.loads(base64.urlsafe_b64decode(value.encode("ascii") + b"=="))
        if (
            not isinstance(decoded, dict)
            or set(decoded) != {"created_at", "library_item_id"}
            or not isinstance(decoded["created_at"], str)
            or not isinstance(decoded["library_item_id"], str)
        ):
            raise ValueError("invalid cursor payload")
        datetime.fromisoformat(decoded["created_at"].replace("Z", "+00:00"))
        UUID(decoded["library_item_id"])
        return decoded["created_at"], decoded["library_item_id"]
    except (ValueError, UnicodeError, binascii.Error, json.JSONDecodeError) as exc:
        raise ServiceError("invalid_cursor") from exc


def _encode_cursor(item: LibraryItem) -> str:
    payload = json.dumps(
        {"created_at": item.created_at, "library_item_id": item.library_item_id},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


class LibraryService:
    def __init__(self, repositories: RepositorySet) -> None:
        self.repositories = repositories

    async def create_local_media(
        self,
        context: ServiceRequestContext,
        *,
        title: str,
        media_type: str,
        entity_kind: str,
        request_key: str,
    ) -> LocalMedia:
        normalized_title = title.strip()
        if not 1 <= len(normalized_title) <= 512:
            raise ServiceError("invalid_title")
        if media_type not in MEDIA_TYPES or entity_kind not in ENTITY_KINDS:
            raise ServiceError("invalid_media_type")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"title": normalized_title, "media_type": media_type, "entity_kind": entity_kind}
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner_id,
                scope="catalog.local.write",
            )
            replay = begin_idempotent_write(
                tx, context, action="media.create_local", request_key=request_key, arguments=args
            )
            if replay is not None:
                return LocalMedia(**replay)
            media = LocalMedia(
                str(uuid4()),
                context.tenant_id,
                owner_id,
                normalized_title,
                media_type,
                entity_kind,
                1,
            )
            now = utc_now().isoformat()
            tx.create_local_media(
                media.media_id,
                context.tenant_id,
                owner_id,
                normalized_title,
                media_type,
                entity_kind,
                now,
            )
            tx.upsert_title(
                str(uuid4()),
                media.media_id,
                title=normalized_title,
                title_type="primary",
                language="",
                normalized_title=normalize_catalog_title(normalized_title),
                source="local",
                source_updated_at=None,
                is_primary=True,
                now=now,
            )
            finish_idempotent_write(
                tx,
                context,
                action="media.create_local",
                request_key=request_key,
                arguments=args,
                result={field: getattr(media, field) for field in media.__dataclass_fields__},
            )
            return media

    async def add(
        self,
        context: ServiceRequestContext,
        media_id: str,
        *,
        status: str = "planned",
        rating: int | None = None,
        notes: str | None = None,
        tags: list[str] | tuple[str, ...] = (),
        expected_revision: int = 0,
        request_key: str,
        internal_scope: str | None = None,
    ) -> LibraryItem:
        if status not in LIBRARY_STATUSES or (
            rating is not None
            and (not isinstance(rating, int) or isinstance(rating, bool) or not 0 <= rating <= 10)
        ):
            raise ServiceError("invalid_library_item")
        if notes is not None and (not isinstance(notes, str) or len(notes) > 16384):
            raise ServiceError("invalid_library_item")
        clean_tags = _tags(tags)
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {
            "media_id": media_id,
            "status": status,
            "rating": rating,
            "notes": notes,
            "tags": [name for name, _ in clean_tags],
            "expected_revision": expected_revision,
        }
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="library.write"
            )
            media = tx.get_visible_media(context.tenant_id, owner_id, media_id)
            if media is None:
                raise ServiceError("not_found")
            replay = begin_idempotent_write(
                tx,
                context,
                action="library.add_or_update",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return _item_from_result(replay)
            current = tx.get_library_item(context.tenant_id, owner_id, media_id)
            now = utc_now().isoformat()
            if current is not None:
                raise ServiceError("duplicate_library_item")
            if expected_revision != 0:
                raise ServiceError("revision_mismatch", current_revision=0)
            item_id = str(uuid4())
            source = "local" if context.principal_id == owner_id else "agent"
            try:
                tx.create_library_item(
                    item_id,
                    context.tenant_id,
                    owner_id,
                    media_id,
                    status,
                    rating,
                    notes,
                    source,
                    now,
                )
            except Exception as exc:
                if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                    raise ServiceError("duplicate_library_item") from exc
                raise
            tx.replace_library_item_tags(context.tenant_id, owner_id, item_id, clean_tags, now)
            current = tx.get_library_item(context.tenant_id, owner_id, media_id)
            if current is None:
                raise ServiceError("not_found")
            result = _projected_item(tx, context, owner_id, current)
            append_event(
                tx,
                tenant_id=context.tenant_id,
                owner_id=owner_id,
                media_id=media_id,
                entity_kind="library_item",
                entity_id=item_id,
                event_type="library.added",
                old_value=None,
                new_value={
                    "status": status,
                    "rating": rating,
                    "notes": notes,
                    "tags": [name for name, _ in clean_tags],
                    "custom_title": None,
                },
                occurred_at=now,
                source=source,
                request_key=request_key,
            )
            finish_idempotent_write(
                tx,
                context,
                action="library.add_or_update",
                request_key=request_key,
                arguments=args,
                result={field: getattr(result, field) for field in result.__dataclass_fields__},
                internal_scope=internal_scope,
            )
            return result

    async def add_item(
        self,
        context: ServiceRequestContext,
        media_id: str,
        *,
        status: str = "planned",
        rating: int | None = None,
        notes: str | None = None,
        tags: list[str] | tuple[str, ...] = (),
        expected_revision: int = 0,
        request_key: str,
        internal_scope: str | None = None,
    ) -> LibraryItem:
        return await self.add(
            context,
            media_id,
            status=status,
            rating=rating,
            notes=notes,
            tags=tags,
            expected_revision=expected_revision,
            request_key=request_key,
            internal_scope=internal_scope,
        )

    async def get(self, context: ServiceRequestContext, media_id: str) -> LibraryItem:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="library.read"
            )
            row = tx.get_library_item(context.tenant_id, owner_id, media_id)
            if row is None:
                raise ServiceError("not_found")
            return _projected_item(tx, context, owner_id, row)

    async def get_item(self, context: ServiceRequestContext, item_id: str) -> LibraryItem:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="library.read"
            )
            row = tx.get_library_item_by_id(context.tenant_id, owner_id, item_id)
            if row is None:
                raise ServiceError("not_found")
            return _projected_item(tx, context, owner_id, row)

    async def list_items(
        self,
        context: ServiceRequestContext,
        *,
        status: str | None = None,
        tag: str | None = None,
        media_type: str | None = None,
        query: str | None = None,
        limit: int = 50,
        after: str | None = None,
    ) -> LibraryPage:
        if not 1 <= limit <= 100:
            raise ServiceError("invalid_arguments")
        if status is not None and status not in LIBRARY_STATUSES:
            raise ServiceError("invalid_library_item")
        if media_type is not None and media_type not in MEDIA_TYPES:
            raise ServiceError("invalid_media_type")
        normalized_tag = _tags([tag])[0][1] if tag is not None else None
        clean_query = (query.strip() or None) if query is not None else None
        if clean_query is not None and len(clean_query) > 512:
            raise ServiceError("invalid_arguments")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="library.read"
            )
            rows = tx.list_library_items(
                context.tenant_id,
                owner_id,
                status=status,
                tag=normalized_tag,
                media_type=media_type,
                query=clean_query,
                before=_tag_cursor(after),
                limit=limit + 1,
            )
            has_more = len(rows) > limit
            rows = rows[:limit]
            item_ids = tuple(str(row["library_item_id"]) for row in rows)
            media_ids = tuple(str(row["media_id"]) for row in rows)
            tags_by_item = tx.list_library_item_tags_batch(context.tenant_id, owner_id, item_ids)
            cover_images = tx.list_cover_images_batch(media_ids)
            progress_by_media = tx.list_progress_batch(context.tenant_id, owner_id, media_ids)
            ratings_by_media = tx.list_ratings_batch(media_ids)
            translated_titles = tx.list_translated_titles_batch(media_ids)
            bangumi_ids = tx.list_external_refs_batch(media_ids, "bangumi")
            items = tuple(
                _item(
                    row,
                    tuple(tags_by_item.get(str(row["library_item_id"]), ())),
                    cover_url=cover_url_from_rows(cover_images.get(str(row["media_id"]), ())),
                    progress=summarize_progress_rows(
                        progress_by_media.get(str(row["media_id"]), ())
                    ),
                    community_rating=community_rating_from_rows(
                        ratings_by_media.get(str(row["media_id"]), ())
                    ),
                    display_title=display_title_from_rows(
                        str(row.get("media_title", "")),
                        translated_titles.get(str(row["media_id"]), ()),
                    ),
                    bangumi_id=bangumi_ids.get(str(row["media_id"])),
                )
                for row in rows
            )
        next_cursor = _encode_cursor(items[-1]) if has_more and items else None
        return LibraryPage(items, next_cursor)

    async def lookup_media(
        self, context: ServiceRequestContext, media_ids: tuple[str, ...]
    ) -> LibraryLookupResult:
        """Return this owner's collection state for the requested media ids.

        Bounded batch read used by search result cards so the
        "already collected" badge costs one request, not one per result.
        """
        clean_ids = tuple(
            dict.fromkeys(media_id.strip() for media_id in media_ids if media_id.strip())
        )
        if not clean_ids or len(clean_ids) > 50:
            raise ServiceError("invalid_arguments")
        if any(len(media_id) > 128 for media_id in clean_ids):
            raise ServiceError("invalid_arguments")
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="library.read"
            )
            rows = tx.list_library_items_by_media_ids(context.tenant_id, owner_id, clean_ids)
        return LibraryLookupResult(
            tuple(
                LibraryLookupEntry(
                    media_id=str(row["media_id"]),
                    library_item_id=str(row["library_item_id"]),
                    status=str(row["status"]),
                )
                for row in rows
            )
        )

    async def update_item(
        self,
        context: ServiceRequestContext,
        item_id: str,
        patch: dict[str, Any],
        *,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> LibraryItem:
        allowed = {"status", "rating", "notes", "tags", "custom_title", "pinned"}
        if not patch or set(patch) - allowed:
            raise ServiceError("invalid_library_item")
        clean_patch = dict(patch)
        if "status" in clean_patch and clean_patch["status"] not in LIBRARY_STATUSES:
            raise ServiceError("invalid_library_item")
        if (
            "rating" in clean_patch
            and clean_patch["rating"] is not None
            and (
                not isinstance(clean_patch["rating"], int)
                or isinstance(clean_patch["rating"], bool)
                or not 0 <= clean_patch["rating"] <= 10
            )
        ):
            raise ServiceError("invalid_library_item")
        if (
            "notes" in clean_patch
            and clean_patch["notes"] is not None
            and (not isinstance(clean_patch["notes"], str) or len(clean_patch["notes"]) > 16384)
        ):
            raise ServiceError("invalid_library_item")
        if "custom_title" in clean_patch:
            custom_title = clean_patch["custom_title"]
            if custom_title is not None:
                if not isinstance(custom_title, str):
                    raise ServiceError("invalid_library_item")
                custom_title = " ".join(custom_title.split())
                if not 1 <= len(custom_title) <= 512:
                    raise ServiceError("invalid_library_item")
            clean_patch["custom_title"] = custom_title
        if "pinned" in clean_patch and not isinstance(clean_patch["pinned"], bool):
            raise ServiceError("invalid_library_item")
        tag_values: list[tuple[str, str]] | None = None
        if "tags" in clean_patch:
            raw_tags = clean_patch["tags"]
            if not isinstance(raw_tags, (list, tuple)):
                raise ServiceError("invalid_library_item")
            tag_values = _tags(raw_tags)
            clean_patch["tags"] = [name for name, _ in tag_values]
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"item_id": item_id, "patch": clean_patch, "expected_revision": expected_revision}
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="library.write"
            )
            replay = begin_idempotent_write(
                tx,
                context,
                action="library.update",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return _item_from_result(replay)
            current = tx.get_library_item_by_id(context.tenant_id, owner_id, item_id)
            if current is None:
                raise ServiceError("not_found")
            if int(current["revision"]) != expected_revision:
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            old_tags = tuple(tx.get_library_item_tags(context.tenant_id, owner_id, item_id))
            now = utc_now().isoformat()
            changed = tx.update_library_item(
                context.tenant_id,
                owner_id,
                str(current["media_id"]),
                cast(str, clean_patch.get("status", current["status"])),
                cast(int | None, clean_patch.get("rating", current["rating"])),
                cast(str | None, clean_patch.get("notes", current["notes"])),
                cast(str | None, clean_patch.get("custom_title", current.get("custom_title"))),
                bool(clean_patch.get("pinned", current.get("pinned", 0))),
                expected_revision,
                now,
            )
            if changed != 1:
                latest = tx.get_library_item_by_id(context.tenant_id, owner_id, item_id)
                raise ServiceError(
                    "revision_mismatch", current_revision=int(latest["revision"]) if latest else 0
                )
            if tag_values is not None:
                tx.replace_library_item_tags(context.tenant_id, owner_id, item_id, tag_values, now)
            row = tx.get_library_item_by_id(context.tenant_id, owner_id, item_id)
            if row is None:
                raise ServiceError("not_found")
            result = _projected_item(tx, context, owner_id, row)
            event_source = "local" if context.principal_id == owner_id else "agent"
            for field_name, event_type in (
                ("status", "library.status_changed"),
                ("rating", "library.rating_changed"),
                ("notes", "library.notes_changed"),
                ("custom_title", "library.custom_title_changed"),
            ):
                before = current.get(field_name)
                after = getattr(result, field_name)
                if before != after:
                    append_event(
                        tx,
                        tenant_id=context.tenant_id,
                        owner_id=owner_id,
                        media_id=str(current["media_id"]),
                        entity_kind="library_item",
                        entity_id=item_id,
                        event_type=event_type,
                        old_value=before,
                        new_value=after,
                        occurred_at=now,
                        source=event_source,
                        request_key=request_key,
                    )
            if tag_values is not None and tuple(old_tags) != result.tags:
                append_event(
                    tx,
                    tenant_id=context.tenant_id,
                    owner_id=owner_id,
                    media_id=str(current["media_id"]),
                    entity_kind="library_item",
                    entity_id=item_id,
                    event_type="library.tags_changed",
                    old_value=list(old_tags),
                    new_value=list(result.tags),
                    occurred_at=now,
                    source=event_source,
                    request_key=request_key,
                )
            finish_idempotent_write(
                tx,
                context,
                action="library.update",
                request_key=request_key,
                arguments=args,
                result={field: getattr(result, field) for field in result.__dataclass_fields__},
                internal_scope=internal_scope,
            )
            return result

    async def remove(
        self,
        context: ServiceRequestContext,
        media_id: str,
        *,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> None:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"media_id": media_id, "expected_revision": expected_revision}
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="library.write"
            )
            replay = begin_idempotent_write(
                tx,
                context,
                action="library.remove",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return
            current = tx.get_library_item(context.tenant_id, owner_id, media_id)
            if current is None:
                raise ServiceError("not_found")
            if int(current["revision"]) != expected_revision:
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            now = utc_now().isoformat()
            append_event(
                tx,
                tenant_id=context.tenant_id,
                owner_id=owner_id,
                media_id=media_id,
                entity_kind="library_item",
                entity_id=str(current["library_item_id"]),
                event_type="library.removed",
                old_value={
                    "status": current["status"],
                    "rating": current["rating"],
                    "notes": current["notes"],
                    "custom_title": current.get("custom_title"),
                },
                occurred_at=now,
                source="local" if context.principal_id == owner_id else "agent",
                request_key=request_key,
            )
            tx.execute(
                "DELETE FROM library_items WHERE tenant_id=? AND owner_id=? AND "
                "media_id=? AND revision=?",
                (context.tenant_id, tx._id(owner_id), tx._id(media_id), expected_revision),
            )
            finish_idempotent_write(
                tx,
                context,
                action="library.remove",
                request_key=request_key,
                arguments=args,
                result={"removed": True},
                internal_scope=internal_scope,
            )

    async def remove_item(
        self,
        context: ServiceRequestContext,
        item_id: str,
        *,
        expected_revision: int,
        request_key: str,
        internal_scope: str | None = None,
    ) -> None:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        args = {"item_id": item_id, "expected_revision": expected_revision}
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="library.write"
            )
            replay = begin_idempotent_write(
                tx,
                context,
                action="library.remove_by_id",
                request_key=request_key,
                arguments=args,
                internal_scope=internal_scope,
            )
            if replay is not None:
                return
            current = tx.get_library_item_by_id(context.tenant_id, owner_id, item_id)
            if current is None:
                raise ServiceError("not_found")
            if int(current["revision"]) != expected_revision:
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            now = utc_now().isoformat()
            append_event(
                tx,
                tenant_id=context.tenant_id,
                owner_id=owner_id,
                media_id=str(current["media_id"]),
                entity_kind="library_item",
                entity_id=item_id,
                event_type="library.removed",
                old_value={
                    "status": current["status"],
                    "rating": current["rating"],
                    "notes": current["notes"],
                    "custom_title": current.get("custom_title"),
                },
                occurred_at=now,
                source="local" if context.principal_id == owner_id else "agent",
                request_key=request_key,
            )
            deleted = tx.execute(
                "DELETE FROM library_items WHERE tenant_id=? AND owner_id=? AND library_item_id=? "
                "AND revision=?",
                (context.tenant_id, tx._id(owner_id), tx._id(item_id), expected_revision),
            )
            if deleted.rowcount != 1:
                raise ServiceError("revision_mismatch", current_revision=int(current["revision"]))
            finish_idempotent_write(
                tx,
                context,
                action="library.remove_by_id",
                request_key=request_key,
                arguments=args,
                result={"removed": True},
                internal_scope=internal_scope,
            )
