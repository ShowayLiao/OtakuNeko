from __future__ import annotations

from datetime import UTC, datetime, timedelta

from otakuneko_services.field_resolution import (
    UNKNOWN_SOURCE_PRIORITY,
    canonical_source_id,
    field_freshness,
    resolve_source_value,
    resolve_title,
    source_priority,
    source_ttl,
)


def test_legacy_source_alias_keeps_priority_and_ttl() -> None:
    priorities = {"bangumi.public": 100}
    ttls = {"bangumi.public": 86_400}

    assert canonical_source_id("bangumi.api") == "bangumi.public"
    assert canonical_source_id("bangumi.public") == "bangumi.public"
    assert source_priority("bangumi.api", priorities) == 100
    assert source_ttl("bangumi.api", ttls) == 86_400
    assert source_priority("unknown.source", priorities) == UNKNOWN_SOURCE_PRIORITY
    assert source_ttl("unknown.source", ttls) is None


def test_legacy_source_value_stays_fresh_after_split() -> None:
    now = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
    fetched_at = (now - timedelta(minutes=5)).isoformat()
    rows = [
        {
            "media_id": "media",
            "source_id": "bangumi.api",
            "provider": "bangumi",
            "field_name": "rating",
            "value": 8,
            "value_type": "integer",
            "fetched_at": fetched_at,
            "source_updated_at": None,
        }
    ]

    resolved = resolve_source_value(
        rows,
        field_name="rating",
        priorities={"bangumi.public": 100},
        ttl_seconds={"bangumi.public": 3600},
        now=now,
    )

    assert resolved is not None
    assert resolved.value == 8
    assert resolved.freshness == "fresh"


def test_legacy_primary_title_wins_over_unknown_priority_title() -> None:
    titles = [
        {
            "source": "bangumi.api",
            "title": "Legacy",
            "title_type": "primary",
            "language": "ja",
            "is_primary": 1,
            "source_updated_at": None,
            "updated_at": None,
        },
        {
            "source": "mystery.source",
            "title": "Mystery",
            "title_type": "primary",
            "language": "en",
            "is_primary": 0,
            "source_updated_at": None,
            "updated_at": None,
        },
    ]

    chosen = resolve_title(titles, priorities={"bangumi.public": 100})

    assert chosen is not None
    assert chosen["title"] == "Legacy"


def test_freshness_unknown_without_ttl() -> None:
    assert field_freshness("2026-11-26T00:00:00+00:00", None) == "unknown"
    assert field_freshness(None, 3600) == "unknown"
