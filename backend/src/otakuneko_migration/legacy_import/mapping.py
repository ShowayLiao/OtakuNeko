from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from otakuneko_services.normalization import normalize_catalog_title

MEDIA_TYPES = {1: "book", 2: "anime", 3: "music", 4: "game"}
COLLECTION_STATUSES = {
    1: "planned",
    2: "completed",
    3: "in_progress",
    4: "on_hold",
    5: "dropped",
}


@dataclass(frozen=True, slots=True)
class ScheduleClassification:
    disposition: str
    reason_code: str | None
    plan_payload: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class MediaClassification:
    provider: str
    external_id: str
    media_type: str
    entity_kind: str
    title: str


@dataclass(frozen=True, slots=True)
class ProgressClassification:
    kind: str
    unit_kind: str
    payload: dict[str, Any]


def classify_schedule(row: dict[str, Any]) -> ScheduleClassification:
    """Legacy weekly schedules lack consistent weekday and timezone semantics."""
    del row
    return ScheduleClassification("quarantine", "ambiguous_schedule_semantics", None)


def classify_media(subject: dict[str, Any]) -> MediaClassification:
    raw_provider = subject.get("source")
    if not isinstance(raw_provider, str) or raw_provider not in {"bangumi", "douban"}:
        raise ValueError("unsupported_media_provider")
    raw_external_id = subject.get("source_id")
    if raw_external_id is None:
        raise ValueError("missing_external_identity")
    external_id = str(raw_external_id)
    if external_id != external_id.strip():
        raise ValueError("invalid_external_identity")
    if not external_id or len(external_id) > 256:
        raise ValueError("invalid_external_identity")

    try:
        media_type = MEDIA_TYPES[int(subject["type"])]
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("unsupported_media_type") from error

    raw_title = subject.get("name_cn")
    title = raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else ""
    if not title:
        raw_title = subject.get("name")
        title = raw_title.strip() if isinstance(raw_title, str) else ""
    if not title or len(title) > 512:
        raise ValueError("invalid_media_title")

    entity_kind = "series" if bool(subject.get("series")) else "work"
    return MediaClassification(raw_provider, external_id, media_type, entity_kind, title)


def classify_library_fields(
    collection: dict[str, Any],
) -> tuple[str, int | None, str | None, list[tuple[str, str]]]:
    try:
        status = COLLECTION_STATUSES[int(collection["type"])]
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("unsupported_collection_status") from error

    raw_rating = collection.get("rate")
    if raw_rating is None or raw_rating == 0:
        rating = None
    elif (
        isinstance(raw_rating, bool) or not isinstance(raw_rating, int) or not 1 <= raw_rating <= 10
    ):
        raise ValueError("invalid_collection_rating")
    else:
        rating = raw_rating

    notes = collection.get("comment")
    if notes is not None and (not isinstance(notes, str) or len(notes) > 16_384):
        raise ValueError("invalid_collection_comment")

    raw_tags = collection.get("tags")
    if isinstance(raw_tags, str):
        try:
            raw_tags = json.loads(raw_tags)
        except json.JSONDecodeError as error:
            raise ValueError("invalid_collection_tags") from error
    if raw_tags is None:
        raw_tags = []
    if not isinstance(raw_tags, list):
        raise ValueError("invalid_collection_tags")
    tags: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw_tag in raw_tags:
        if not isinstance(raw_tag, str):
            raise ValueError("invalid_collection_tags")
        tag = raw_tag.strip()
        normalized = normalize_catalog_title(tag)
        if not tag or len(tag) > 64 or len(normalized) > 256:
            raise ValueError("invalid_collection_tags")
        if normalized not in seen:
            tags.append((tag, normalized))
            seen.add(normalized)
    return status, rating, notes, tags


def classify_progress(
    subject: dict[str, Any], collection: dict[str, Any], media_type: str
) -> list[ProgressClassification]:
    episode_count = _nonnegative_int(collection.get("ep_status"), "invalid_episode_progress")
    volume_count = _nonnegative_int(collection.get("vol_status"), "invalid_volume_progress")
    if media_type == "anime":
        if volume_count:
            raise ValueError("unsupported_progress_unit")
        return _episodic_progress(episode_count, subject.get("eps"), "episode")
    if media_type == "book":
        if episode_count:
            raise ValueError("unsupported_progress_unit")
        return _episodic_progress(volume_count, subject.get("volumes"), "volume")
    if episode_count or volume_count:
        raise ValueError("unsupported_progress_unit")
    return []


def _nonnegative_int(value: Any, reason: str) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(reason)
    return value


def _episodic_progress(count: int, raw_total: Any, unit_kind: str) -> list[ProgressClassification]:
    if count == 0:
        return []
    total = _nonnegative_int(raw_total, "invalid_progress_total") if raw_total is not None else 0
    if total and count > total:
        raise ValueError("progress_exceeds_catalog_total")
    payload = {
        "kind": "episodic",
        "payload_version": 1,
        "watched_count": count,
        "total_units": total or None,
    }
    return [ProgressClassification("episodic", unit_kind, payload)]


def normalize_legacy_timestamp(value: Any) -> str:
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError("invalid_collection_timestamp") from error
    else:
        raise ValueError("invalid_collection_timestamp")
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(UTC).isoformat()
