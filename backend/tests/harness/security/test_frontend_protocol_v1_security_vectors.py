from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent.parent / "contracts" / "fixtures" / "frontend_protocol_v1"


def _json(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_browser_agent_security_vectors_are_defined_for_offline_http_coverage() -> None:
    cases = _json("security-cases.json")
    assert cases["execution_status"] == (
        "browser_selected_model_target_and_model_check_implemented"
    )
    assert cases["network_requests_performed"] is False

    expected = cases["cases"]
    assert expected["run_without_model_credential"]["expected"] == {
        "status_code": 401,
        "error_code": "authentication_required",
    }
    assert expected["run_over_untrusted_http"]["expected"] == {
        "status_code": 403,
        "error_code": "secure_transport_required",
    }
    assert expected["unauthenticated_session_read"]["expected"] == {
        "status_code": 401,
        "error_code": "unauthenticated",
    }
    assert expected["foreign_session_transcript"]["expected"] == {
        "status_code": 404,
        "error_code": "not_found",
    }
    assert expected["foreign_run_status"]["expected"] == {
        "status_code": 404,
        "error_code": "not_found",
    }
    assert expected["mismatched_session_run_events"]["expected"] == {
        "status_code": 404,
        "error_code": "not_found",
    }
    assert expected["identity_fields_in_request_body"]["expected"] == {
        "status_code": 400,
        "error_code": "invalid_request",
    }
    assert expected["revoked_delegation_events"]["expected"] == {
        "status_code": 404,
        "error_code": "not_found",
    }
    assert expected["run_without_model_target"]["expected"] == {
        "status_code": 400,
        "error_code": "invalid_request",
    }
    assert expected["run_with_invalid_model_target"]["expected"] == {
        "status_code": 400,
        "error_code": "invalid_request",
    }
    assert expected["run_with_model_credential_in_body"]["expected"] == {
        "status_code": 400,
        "error_code": "invalid_request",
    }
    assert expected["model_check_without_model_credential"]["expected"] == {
        "status_code": 401,
        "error_code": "authentication_required",
    }
    assert expected["model_check_over_untrusted_http"]["expected"] == {
        "status_code": 403,
        "error_code": "secure_transport_required",
    }
    assert expected["model_check_unauthenticated"]["expected"] == {
        "status_code": 401,
        "error_code": "unauthenticated",
    }
    assert expected["model_check_invalid_model_target"]["expected"] == {
        "status_code": 400,
        "error_code": "invalid_request",
    }


def test_reasoning_and_secret_canaries_are_absent_from_public_event_fixture() -> None:
    case = _json("security-cases.json")["cases"]["sensitive_event_projection"]
    source = case["internal_source"]
    public = case["expected_public_event"]
    serialized_public = json.dumps(public, sort_keys=True)

    assert "reasoning_content" in source
    assert "api_key" in source
    assert "private-canary-" not in serialized_public
    assert "reasoning-canary-" not in serialized_public
    assert "api_key" not in serialized_public
    assert public["payload"] == {"text": "safe answer"}
