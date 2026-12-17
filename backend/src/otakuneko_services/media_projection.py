"""Read projections shared by the Library and Catalog media surfaces.

The Library poster wall and the media detail header must agree on how a cover
image and the compact progress digest are derived from stored rows. Both are
pure read projections: no URL is fabricated and nothing here writes data.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, cast

from otakuneko_services.contracts import (
    LibraryCommunityRating,
    LibraryItem,
    LibraryProgressSummary,
)

COVER_IMAGE_KINDS = ("poster", "cover", "thumbnail")
_PROGRESS_PRIORITY = {
    ("episodic", "episode"): 0,
    ("episodic", "volume"): 1,
    ("episodic", "chapter"): 2,
    ("reading", ""): 3,
    ("completion", ""): 4,
}
_COMMUNITY_RATING_PROVIDER_PRIORITY = {"bangumi": 0, "tmdb": 1, "openlibrary": 2}
_UNKNOWN_PROVIDER_RANK = len(_COMMUNITY_RATING_PROVIDER_PRIORITY)


def _iso(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def cover_url_from_rows(rows: Iterable[Mapping[str, Any]]) -> str | None:
    """Pick the best stored image URL, preferring poster > cover > thumbnail."""
    candidates = list(rows)
    for image_kind in COVER_IMAGE_KINDS:
        for row in candidates:
            if row.get("image_kind") != image_kind:
                continue
            url = row.get("url")
            if isinstance(url, str) and url:
                return url
    return None


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _valid_optional_int(value: Any) -> bool:
    return value is None or (isinstance(value, int) and not isinstance(value, bool))


def _summary_from_payload(
    kind: str, unit_kind: str, payload: Mapping[str, Any]
) -> LibraryProgressSummary | None:
    if kind == "episodic":
        current = _number(payload.get("watched_count"))
        total = payload.get("total_units")
        if current is None or not _valid_optional_int(total):
            return None
        return LibraryProgressSummary(kind, unit_kind, current, cast(int | None, total))
    if kind == "reading":
        unit = payload.get("unit")
        current = _number(payload.get("position"))
        total = payload.get("total")
        if not isinstance(unit, str) or current is None or not _valid_optional_int(total):
            return None
        return LibraryProgressSummary(kind, unit, current, cast(int | None, total))
    if kind == "completion":
        completed = payload.get("completed")
        if not isinstance(completed, bool):
            return None
        return LibraryProgressSummary(kind, unit_kind, 1 if completed else 0, 1)
    return None


def summarize_progress_rows(rows: Iterable[Mapping[str, Any]]) -> LibraryProgressSummary | None:
    """Pick the highest-priority stored progress record for a poster card."""
    best: LibraryProgressSummary | None = None
    best_rank = len(_PROGRESS_PRIORITY)
    for row in rows:
        kind = row.get("kind")
        unit_kind = row.get("unit_kind")
        if not isinstance(kind, str) or not isinstance(unit_kind, str):
            continue
        rank = _PROGRESS_PRIORITY.get((kind, unit_kind))
        if rank is None or rank >= best_rank:
            continue
        payload = row.get("payload")
        if not isinstance(payload, Mapping):
            continue
        summary = _summary_from_payload(kind, unit_kind, payload)
        if summary is None:
            continue
        best, best_rank = summary, rank
    return best


def library_item_from_row(
    row: Mapping[str, Any],
    tags: tuple[str, ...] = (),
    *,
    cover_url: str | None = None,
    progress: LibraryProgressSummary | None = None,
    community_rating: LibraryCommunityRating | None = None,
    display_title: str | None = None,
    bangumi_id: str | None = None,
) -> LibraryItem:
    """Build the Library DTO from the repository row projection."""
    rating = row.get("rating")
    notes = row.get("notes")
    custom_title = row.get("custom_title")
    title_source = row.get("media_title_source")
    return LibraryItem(
        str(row["library_item_id"]),
        str(row["tenant_id"]),
        str(row["owner_id"]),
        str(row["media_id"]),
        str(row["status"]),
        rating if isinstance(rating, int) and not isinstance(rating, bool) else None,
        str(notes) if isinstance(notes, str) else None,
        str(row["source"]),
        cast(int, row["revision"]),
        tags,
        _iso(row["created_at"]),
        _iso(row["updated_at"]),
        str(row.get("media_title", "")),
        str(row.get("media_type", "other")),
        str(row.get("entity_kind", "work")),
        str(custom_title) if isinstance(custom_title, str) else None,
        str(title_source) if title_source else None,
        cover_url,
        progress,
        community_rating,
        display_title,
        bangumi_id,
        pinned=bool(row.get("pinned", 0)),
    )


def display_title_from_rows(canonical_title: str, rows: Iterable[Mapping[str, Any]]) -> str | None:
    """Pick the Chinese-localized title when the provider supplied one."""
    for row in rows:
        if row.get("language") not in (None, "", "zh"):
            continue
        title = row.get("title")
        if isinstance(title, str) and title.strip():
            return title.strip()
    return canonical_title.strip() or None


def community_rating_from_rows(
    rows: Iterable[Mapping[str, Any]],
) -> LibraryCommunityRating | None:
    """Pick the preferred stored community rating (bangumi > tmdb > openlibrary)."""
    best: tuple[int, str, str] | None = None
    best_row: Mapping[str, Any] | None = None
    for row in rows:
        provider = row.get("provider")
        score = row.get("score")
        scale_min = row.get("scale_min")
        scale_max = row.get("scale_max")
        if not isinstance(provider, str) or not provider:
            continue
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            continue
        if isinstance(scale_min, bool) or not isinstance(scale_min, (int, float)):
            continue
        if isinstance(scale_max, bool) or not isinstance(scale_max, (int, float)):
            continue
        source_id = row.get("source_id")
        key = (
            _COMMUNITY_RATING_PROVIDER_PRIORITY.get(provider, _UNKNOWN_PROVIDER_RANK),
            str(source_id) if isinstance(source_id, str) else "",
            provider,
        )
        if best is None or key < best:
            best, best_row = key, row
    if best_row is None:
        return None
    vote_count = best_row.get("vote_count")
    return LibraryCommunityRating(
        float(cast(int | float, best_row["score"])),
        float(cast(int | float, best_row["scale_min"])),
        float(cast(int | float, best_row["scale_max"])),
        str(best_row["provider"]),
        vote_count if isinstance(vote_count, int) and not isinstance(vote_count, bool) else None,
    )
