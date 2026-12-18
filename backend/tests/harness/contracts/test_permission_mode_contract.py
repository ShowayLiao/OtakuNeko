from __future__ import annotations

import pytest
from tests.harness.support import make_run_state

from harness_core.contracts.execution import PermissionMode, RunRequest, UserInput


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("manual", PermissionMode.MANUAL),
        ("auto", PermissionMode.AUTO),
        ("full_access", PermissionMode.FULL_ACCESS),
    ],
)
def test_permission_mode_parses_supported_values(value: str, expected: PermissionMode) -> None:
    assert PermissionMode(value) is expected


def test_permission_mode_rejects_unknown_values() -> None:
    with pytest.raises(ValueError):
        PermissionMode("unrestricted")


def test_run_request_round_trips_selected_permission_mode() -> None:
    request = RunRequest(
        session_id="session-1",
        input=UserInput(text="Update my list"),
        agent_profile_ref="agent@1",
        client_request_id="request-1",
        permission_mode=PermissionMode.FULL_ACCESS,
    )

    restored = RunRequest.from_dict(request.to_dict())

    assert restored.permission_mode is PermissionMode.FULL_ACCESS


def test_legacy_run_request_defaults_to_manual_mode() -> None:
    request = RunRequest.from_dict(
        {
            "schema_version": "1.0",
            "session_id": "session-1",
            "input": {"text": "Hello", "input_ref": None},
            "agent_profile_ref": "agent@1",
            "client_request_id": "request-1",
            "run_options": {},
        }
    )

    assert request.permission_mode is PermissionMode.MANUAL


def test_selected_mode_is_durable_on_run_state_and_defaults_legacy_state_to_manual() -> None:
    state = make_run_state(permission_mode=PermissionMode.FULL_ACCESS)
    restored = type(state).from_dict(state.to_dict())
    legacy = type(state).from_dict(
        {key: value for key, value in state.to_dict().items() if key != "permission_mode"}
    )

    assert restored.permission_mode is PermissionMode.FULL_ACCESS
    assert restored.schema_version == "1.4"
    assert legacy.permission_mode is PermissionMode.MANUAL
