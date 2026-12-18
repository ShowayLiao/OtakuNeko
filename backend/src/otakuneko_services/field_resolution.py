"""Deterministic public-metadata resolution across data sources.

The resolver answers one question: given several values for the same media field
(``bangumi.api``, ``bangumi.archive``, an offline index, ...), which value is the
display value?  The rule must be deterministic and must not depend on which
importer ran last:

1. explicit source priority (configurable per source, lower wins),
2. known upstream version (``source_updated_at``) before unknown,
3. newest known upstream version,
4. newest local observation time (``fetched_at`` / ``updated_at``),
5. stable source id / value ordering as the final tie-break.

``fetched_at`` only says when *this system* fetched the data; it is never
presented as the upstream modification time.  ``source_updated_at`` is only
usable when the source itself supplied it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

Freshness = Literal["fresh", "stale", "unknown"]

UNKNOWN_SOURCE_PRIORITY = 500

# Source ids are persistent provenance: rows written before the Bangumi
# public/account split keep ``bangumi.api``.  They still describe the public
# upstream, so arbitration must use the split source's priority and freshness
# instead of treating them as an unknown (lowest-priority, no-ttl) source.
LEGACY_SOURCE_ALIASES: Mapping[str, str] = {"bangumi.api": "bangumi.public"}


def canonical_source_id(source_id: str) -> str:
    """Map legacy persistent source ids to their current source."""

    return LEGACY_SOURCE_ALIASES.get(source_id, source_id)


@dataclass(frozen=True, slots=True)
class ResolvedField:
    value: Any
    value_type: str
    source_id: str
    provider: str
    source_updated_at: str | None
    fetched_at: str
    freshness: Freshness


def parse_timestamp(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def source_priority(source_id: str, priorities: Mapping[str, int] | None) -> int:
    if not priorities:
        return UNKNOWN_SOURCE_PRIORITY
    canonical = canonical_source_id(source_id)
    return int(priorities.get(source_id, priorities.get(canonical, UNKNOWN_SOURCE_PRIORITY)))


def source_ttl(source_id: str, ttl_seconds: Mapping[str, int] | None) -> int | None:
    """Return the freshness TTL configured for a (possibly legacy) source id."""

    if not ttl_seconds:
        return None
    canonical = canonical_source_id(source_id)
    return ttl_seconds.get(source_id, ttl_seconds.get(canonical))


def field_freshness(
    fetched_at: Any,
    ttl_seconds: int | None,
    *,
    now: datetime | None = None,
) -> Freshness:
    fetched = parse_timestamp(fetched_at)
    if fetched is None:
        return "unknown"
    if ttl_seconds is None or ttl_seconds <= 0:
        return "unknown"
    reference = now or datetime.now(UTC)
    age = (reference - fetched).total_seconds()
    return "fresh" if age <= ttl_seconds else "stale"


def resolve_title(
    titles: Sequence[Mapping[str, Any]],
    *,
    priorities: Mapping[str, int] | None = None,
) -> Mapping[str, Any] | None:
    """Selects the deterministic display title among per-source title rows."""

    primary = [row for row in titles if int(row.get("is_primary") or 0) == 1]
    candidates = primary or list(titles)
    if not candidates:
        return None

    def rank(row: Mapping[str, Any]) -> tuple[Any, ...]:
        source_id = str(row.get("source") or "")
        upstream = parse_timestamp(row.get("source_updated_at"))
        observed = parse_timestamp(row.get("updated_at") or row.get("observed_at"))
        return (
            source_priority(source_id, priorities),
            0 if upstream is not None else 1,
            -upstream.timestamp() if upstream is not None else 0.0,
            -observed.timestamp() if observed is not None else 0.0,
            source_id,
            str(row.get("title_type") or ""),
            str(row.get("language") or ""),
            str(row.get("title") or ""),
        )

    return min(candidates, key=rank)


def resolve_source_value(
    values: Sequence[Mapping[str, Any]],
    *,
    field_name: str,
    priorities: Mapping[str, int] | None = None,
    ttl_seconds: Mapping[str, int] | None = None,
    now: datetime | None = None,
) -> ResolvedField | None:
    candidates = [row for row in values if row.get("field_name") == field_name]
    if not candidates:
        return None

    def rank(row: Mapping[str, Any]) -> tuple[Any, ...]:
        source_id = str(row.get("source_id") or row.get("provider") or "")
        upstream = parse_timestamp(row.get("source_updated_at"))
        fetched = parse_timestamp(row.get("fetched_at"))
        return (
            source_priority(source_id, priorities),
            0 if upstream is not None else 1,
            -upstream.timestamp() if upstream is not None else 0.0,
            -fetched.timestamp() if fetched is not None else 0.0,
            source_id,
            str(row.get("value_type") or ""),
        )

    selected = min(candidates, key=rank)
    source_id = str(selected.get("source_id") or selected.get("provider") or "")
    ttl = source_ttl(source_id, ttl_seconds)
    return ResolvedField(
        value=selected.get("value"),
        value_type=str(selected.get("value_type") or "string"),
        source_id=source_id,
        provider=str(selected.get("provider") or ""),
        source_updated_at=(
            str(selected["source_updated_at"])
            if selected.get("source_updated_at") is not None
            else None
        ),
        fetched_at=str(selected.get("fetched_at") or ""),
        freshness=field_freshness(selected.get("fetched_at"), ttl, now=now),
    )
