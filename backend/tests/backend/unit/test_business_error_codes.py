"""Business error codes must not hide a rejected write behind an internal failure.

A controller upgrades a failed non-read tool to ``unknown_outcome`` unless the
adapter proves the effect never applied. The stable vocabulary is what carries
that proof, so rejected arguments must map onto ``invalid_arguments`` and
revision/request-key contention onto ``conflict``.
"""

from __future__ import annotations

import pytest

from otakuneko_services.read_errors import ERROR_MESSAGES, safe_error_code


@pytest.mark.parametrize(
    "code",
    [
        "invalid_timezone",
        "invalid_datetime",
        "invalid_recurrence",
        "invalid_calendar_entry",
        "invalid_media_plan",
        "invalid_plan_payload",
        "invalid_progress_payload",
        "invalid_library_patch",
    ],
)
def test_rejected_write_arguments_map_to_invalid_arguments(code: str) -> None:
    assert safe_error_code(code) == "invalid_arguments"


@pytest.mark.parametrize("code", ["revision_conflict", "revision_mismatch", "request_in_progress"])
def test_write_contention_maps_to_conflict(code: str) -> None:
    assert safe_error_code(code) == "conflict"


def test_stable_codes_pass_through() -> None:
    for code in ERROR_MESSAGES:
        assert safe_error_code(code) == code


def test_unknown_code_stays_internal() -> None:
    assert safe_error_code("something_unexpected") == "internal_error"


def test_write_provider_rejections_map_to_rejected_arguments() -> None:
    # A provider that cannot materialize the requested identity has not applied
    # the write; reporting it as ``internal_error`` would make a controller treat
    # the rejected request as an unresolved side effect.
    from otakuneko_backend.mcp.write_tools import _normalize_write_error_code

    assert _normalize_write_error_code("unsupported") == "invalid_arguments"
    assert _normalize_write_error_code("storage_policy_blocked") == "invalid_arguments"
    # ``safe_error_code`` already collapses business contentions onto
    # ``conflict``; the write normalizer must pass that stable code through.
    assert safe_error_code("storage_policy_blocked") == "unsupported"
    assert _normalize_write_error_code("conflict") == "conflict"
