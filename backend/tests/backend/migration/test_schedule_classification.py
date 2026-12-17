from __future__ import annotations

from otakuneko_migration.legacy_import.mapping import classify_schedule


def test_legacy_schedule_is_quarantined_without_explicit_semantics() -> None:
    result = classify_schedule(
        {
            "id": 41,
            "source": "bangumi",
            "source_id": "123",
            "day_of_week": 2,
            "start_time": "20:00:00",
            "watch_day": 4,
            "watch_time": "21:00:00",
            "duration": 2,
            "watch_type": 2,
        }
    )

    assert result.disposition == "quarantine"
    assert result.reason_code == "ambiguous_schedule_semantics"
    assert result.plan_payload is None


def test_schedule_without_absolute_date_is_not_a_calendar_event() -> None:
    result = classify_schedule(
        {
            "id": 42,
            "source": "bangumi",
            "source_id": "124",
            "day_of_week": None,
            "start_time": None,
            "watch_day": 3,
            "watch_time": "19:30:00",
            "duration": None,
            "watch_type": 1,
        }
    )

    assert result.disposition == "quarantine"
    assert result.reason_code == "ambiguous_schedule_semantics"
