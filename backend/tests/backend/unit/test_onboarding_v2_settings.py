from __future__ import annotations

from typing import Any

import pytest

from otakuneko_services.contracts import ServiceError
from otakuneko_services.settings import SETTING_DEFAULTS, SETTING_VERSIONS, validate_setting

_V2_STEPS = ("appearance", "bangumi", "tmdb", "web_search", "memory")


def _all_terminal_steps() -> dict[str, dict[str, Any]]:
    return {
        "appearance": {"status": "saved", "updated_at": "2026-12-26T00:00:00Z", "source": "user"},
        "bangumi": {
            "status": "kept_current",
            "updated_at": "2026-12-26T00:01:00Z",
            "source": "user",
        },
        "tmdb": {"status": "skipped", "updated_at": "2026-12-26T00:02:00Z", "source": "user"},
        "web_search": {
            "status": "unavailable",
            "updated_at": "2026-12-26T00:03:00Z",
            "source": "server",
        },
        "memory": {"status": "saved", "updated_at": None, "source": "legacy"},
    }


def test_onboarding_v1_defaults_and_legacy_payloads_remain_compatible() -> None:
    assert SETTING_VERSIONS["onboarding"] == "1"
    assert SETTING_DEFAULTS["onboarding"] == {
        "dismissed": False,
        "completed_at": None,
        "skipped_steps": [],
        "chat_disclosure_ack_version": None,
    }

    validate_setting(
        "onboarding",
        {
            "dismissed": True,
            "completed_at": "2026-12-26T00:00:00Z",
            "skipped_steps": ["bangumi", "library", "plan", "model"],
            "chat_disclosure_ack_version": "v1",
        },
    )
    validate_setting(
        "onboarding",
        {
            "schema_version": 1,
            "dismissed": False,
            "completed_at": "2026-12-26T00:00:00Z",
            "skipped_steps": [],
            "chat_disclosure_ack_version": None,
        },
    )


def test_onboarding_v2_allows_completed_when_all_five_steps_terminal() -> None:
    validate_setting(
        "onboarding",
        {
            "schema_version": 2,
            "phase": "completed",
            "current_step": None,
            "completed_at": "2026-12-26T00:05:00Z",
            "steps": _all_terminal_steps(),
        },
    )
    validate_setting(
        "onboarding",
        {
            "schema_version": 2,
            "completed_at": "2026-12-26T00:05:00Z",
            "steps": {
                step: {"status": "skipped", "updated_at": None, "source": None}
                for step in _V2_STEPS
            },
        },
    )


@pytest.mark.parametrize(
    "blocking_status",
    ["pending", "failed", "unverified", "dismissed"],
)
@pytest.mark.parametrize(
    "completion_marker",
    [
        {"schema_version": 2, "phase": "completed"},
        {"schema_version": 2, "phase": "in_progress", "completed_at": "2026-12-26T00:05:00Z"},
        {"schema_version": 2, "completed_at": "2026-12-26T00:05:00Z"},
        {"phase": "completed"},
    ],
)
def test_onboarding_v2_rejects_completed_with_non_terminal_step(
    blocking_status: str,
    completion_marker: dict[str, Any],
) -> None:
    steps = _all_terminal_steps()
    steps["tmdb"] = {
        "status": blocking_status,
        "updated_at": "2026-12-26T00:02:00Z",
        "source": "user",
    }

    with pytest.raises(ServiceError, match="invalid_setting"):
        validate_setting("onboarding", {**completion_marker, "steps": steps})


@pytest.mark.parametrize(
    "completion_marker",
    [
        {"schema_version": 2, "phase": "completed"},
        {"schema_version": 2, "completed_at": "2026-12-26T00:05:00Z"},
        {"phase": "completed"},
    ],
)
def test_onboarding_v2_rejects_completed_with_missing_steps(
    completion_marker: dict[str, Any],
) -> None:
    missing_one = _all_terminal_steps()
    del missing_one["memory"]

    with pytest.raises(ServiceError, match="invalid_setting"):
        validate_setting("onboarding", {**completion_marker, "steps": missing_one})
    with pytest.raises(ServiceError, match="invalid_setting"):
        validate_setting("onboarding", dict(completion_marker))


def test_onboarding_v2_supports_paused_and_resuming_current_step() -> None:
    validate_setting(
        "onboarding",
        {
            "schema_version": 2,
            "phase": "paused",
            "current_step": "tmdb",
            "dismissed": True,
            "completed_at": None,
            "steps": {
                "appearance": {
                    "status": "saved",
                    "updated_at": "2026-12-26T00:00:00Z",
                    "source": "user",
                },
                "bangumi": {
                    "status": "dismissed",
                    "updated_at": "2026-12-26T00:01:00Z",
                    "source": "user",
                },
                "tmdb": {"status": "failed", "updated_at": None, "source": "server"},
            },
        },
    )


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"schema_version": True},
        {"schema_version": False},
        {"schema_version": 0},
        {"schema_version": 3},
        {"schema_version": "2"},
        {"phase": "done"},
        {"phase": 1},
        {"current_step": "library"},
        {"current_step": "model"},
        {"current_step": 123},
        {"steps": "not-a-dict"},
        {"steps": {"library": {"status": "saved"}}},
        {"steps": {"appearance": "saved"}},
        {"steps": {"appearance": {}}},
        {"steps": {"appearance": {"status": "done"}}},
        {"steps": {"appearance": {"status": "saved", "source": "model"}}},
        {"steps": {"appearance": {"status": "saved", "updated_at": 123}}},
        {"steps": {"appearance": {"status": "saved", "updated_at": ""}}},
        {"steps": {"appearance": {"status": "saved", "updated_at": "x" * 65}}},
        {"steps": {"appearance": {"status": "saved", "api_key": "synthetic-secret"}}},
        {"steps": {"tmdb": {"status": "saved", "token": "synthetic-token"}}},
        {"steps": {"web_search": {"status": "pending", "draft": {"allow_paid_calls": True}}}},
        {"extra_top_level": "nope"},
    ],
)
def test_onboarding_v2_rejects_unknown_steps_statuses_and_extra_fields(
    bad_payload: dict[str, Any],
) -> None:
    with pytest.raises(ServiceError, match="invalid_setting"):
        validate_setting("onboarding", bad_payload)
