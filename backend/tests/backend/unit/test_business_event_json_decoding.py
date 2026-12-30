from __future__ import annotations

from typing import Any

import pytest

from otakuneko_infrastructure.repositories import _json_result, _normalize_business_event


def _raw_event(
    *,
    old_value_json: Any,
    new_value_json: Any,
    source_reference_json: Any = None,
) -> dict[str, Any]:
    return {
        "sequence": 1,
        "event_id": "00000000-0000-0000-0000-000000000001",
        "tenant_id": "tenant-test",
        "owner_id": "00000000-0000-0000-0000-000000000002",
        "media_id": "00000000-0000-0000-0000-000000000003",
        "entity_kind": "library_item",
        "entity_id": "00000000-0000-0000-0000-000000000004",
        "event_type": "library.status_changed",
        "old_value_json": old_value_json,
        "new_value_json": new_value_json,
        "source_reference_json": source_reference_json,
        "occurred_at": "2026-12-30T10:00:00+00:00",
        "recorded_at": "2026-12-30T10:00:00+00:00",
        "source": "local",
        "request_key": "req-1",
        "operation_id": None,
        "payload_version": 1,
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ('"planned"', "planned"),
        ('"in_progress"', "in_progress"),
        ('"123"', "123"),
        ('"{\\"k\\":1}"', '{"k":1}'),
        ("8", 8),
        ("true", True),
        ('["sci-fi","drama"]', ["sci-fi", "drama"]),
        ('{"status":"planned"}', {"status": "planned"}),
    ],
)
def test_sqlite_json_result_decodes_json_text(raw: Any, expected: Any) -> None:
    assert _json_result(raw, dialect="sqlite") == expected
    assert type(_json_result(raw, dialect="sqlite")) is type(expected)


@pytest.mark.parametrize(
    "decoded",
    [
        None,
        "planned",
        "in_progress",
        "123",
        '{"k":1}',
        "true",
        8,
        True,
        ["sci-fi", "drama"],
        {"status": "planned"},
    ],
)
def test_postgresql_json_result_preserves_already_decoded_jsonb_values(decoded: Any) -> None:
    result = _json_result(decoded, dialect="postgresql")
    assert result == decoded
    assert type(result) is type(decoded)


def test_normalize_business_event_sqlite_and_postgresql() -> None:
    sqlite_event = _normalize_business_event(
        _raw_event(
            old_value_json='"planned"',
            new_value_json='"in_progress"',
            source_reference_json='{"provider":"local"}',
        ),
        dialect="sqlite",
    )
    assert sqlite_event["old_value"] == "planned"
    assert sqlite_event["new_value"] == "in_progress"
    assert sqlite_event["source_reference"] == {"provider": "local"}

    pg_event = _normalize_business_event(
        _raw_event(
            old_value_json="planned",
            new_value_json='{"k":1}',
            source_reference_json={"provider": "local"},
        ),
        dialect="postgresql",
    )
    assert pg_event["old_value"] == "planned"
    assert pg_event["new_value"] == '{"k":1}'
    assert isinstance(pg_event["new_value"], str)
    assert pg_event["source_reference"] == {"provider": "local"}
