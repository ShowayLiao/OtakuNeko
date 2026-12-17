from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from harness_core.contracts.events import EventEnvelope

FIXTURES = Path(__file__).parent / "fixtures" / "frontend_protocol_v1"


def _json(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_agent_contract_fixtures_are_versioned_and_include_byok_contract() -> None:
    manifest = _json("manifest.json")
    assert manifest["protocol"] == "frontend-protocol/1.0"
    assert manifest["fixture_only"] is True
    assert manifest["browser_agent_api"] == (
        "browser_selected_model_target_and_model_check_implemented"
    )

    requests = _json("agent-requests.json")
    assert requests["create_session"] == {}
    assert requests["create_session_headers"]["Idempotency-Key"] == ("session-create-fixture-001")
    run_request = requests["create_run"]
    assert set(run_request) == {"schema_version", "client_request_id", "input", "model"}
    assert run_request["schema_version"] == "1.0"
    assert set(run_request["model"]) == {"name", "endpoint"}
    assert run_request["model"]["name"] == "deepseek-chat"
    assert run_request["model"]["endpoint"].startswith("https://")
    assert requests["create_run_headers"]["Idempotency-Key"] == run_request["client_request_id"]
    assert requests["create_run_headers"]["X-Model-Credential"]
    assert "text" in run_request["input"]
    assert not {"principal_id", "owner_ref", "tenant_id", "scopes"}.intersection(run_request)
    resume_request = requests["resume_run"]
    assert set(resume_request) == {
        "schema_version",
        "command_id",
        "expected_state_version",
        "model",
    }
    assert set(resume_request["model"]) == {"name", "endpoint"}
    assert requests["resume_run_headers"]["Idempotency-Key"] == resume_request["command_id"]
    assert requests["resume_run_headers"]["X-Model-Credential"]
    check_request = requests["check_model"]
    assert set(check_request) == {"schema_version", "model"}
    assert set(check_request["model"]) == {"name", "endpoint"}
    assert check_request["schema_version"] == "1.0"
    assert requests["check_model_headers"]["X-Model-Credential"]
    assert not {"api_key", "credential", "model_credential"}.intersection(run_request)
    assert not {"api_key", "credential", "model_credential"}.intersection(run_request["model"])

    responses = _json("agent-responses.json")
    accepted = responses["run_accepted"]
    assert accepted["status_code"] == 202
    assert accepted["body"]["schema_version"] == "1.0"
    assert accepted["body"]["status"] == "running"
    assert accepted["body"]["state_version"] == 1
    assert accepted["body"]["last_durable_sequence"] == 1
    assert responses["sessions"]["body"]["items"][0]["created_at"].endswith("Z")
    transcript_entries = responses["transcript"]["body"]["entries"]
    user_entry = next(entry for entry in transcript_entries if entry["role"] == "user")
    legacy_user_entry = next(
        entry for entry in transcript_entries if entry["run_id"] == "run-legacy-001"
    )
    assistant_entry = next(entry for entry in transcript_entries if entry["role"] == "assistant")
    assert user_entry["client_request_id"] == "request-fixture-001"
    assert legacy_user_entry["client_request_id"] is None
    assert "client_request_id" not in assistant_entry


def test_sse_examples_match_core_event_envelopes_and_cursor_rules() -> None:
    lines = (FIXTURES / "events.sse").read_text(encoding="utf-8").splitlines()
    records: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in lines:
        if not line:
            if current:
                records.append(current)
                current = {}
            continue
        field, _, value = line.partition(":")
        current[field] = value.lstrip()
    if current:
        records.append(current)

    assert len(records) == 2
    durable, delta = records
    assert durable["event"] == delta["event"] == "run.event"
    durable_event = EventEnvelope.from_dict(json.loads(durable["data"]))
    delta_event = EventEnvelope.from_dict(json.loads(delta["data"]))
    assert durable["id"] == str(durable_event.sequence)
    assert durable_event.sequence == 1
    assert delta_event.sequence is None
    assert delta_event.event_type == "message.delta"
    assert "id" not in delta


def test_agent_error_fixtures_are_safe_and_have_stable_status_codes() -> None:
    cases = _json("errors.json")
    assert cases["unauthenticated"]["status_code"] == 401
    assert cases["not_found"]["status_code"] == 404
    assert cases["invalid_cursor"]["status_code"] == 400
    assert cases["conflict"]["status_code"] == 409
    assert cases["agent_unavailable"]["status_code"] == 503
    assert cases["provider_authentication_failed"]["status_code"] == 401
    assert cases["model_not_available"]["status_code"] == 400
    assert cases["provider_network_failed"]["status_code"] == 502
    assert cases["provider_unavailable"]["status_code"] == 503
    for sample in cases.values():
        assert set(sample["body"]) == {"error"}
        assert set(sample["body"]["error"]) == {"code"}


def test_business_api_samples_are_real_synthetic_http_responses() -> None:
    samples = _json("business-api-samples.json")
    assert samples["synthetic_data"] is True
    assert samples["captured_from"] == "otakuneko_backend.http_api.create_app via TestClient"
    assert samples["reference_test"] == "backend/tests/backend/integration/test_http_media.py"
    assert set(samples["responses"]) >= {"me", "library_items", "progress", "settings"}
    assert "user_id" in samples["responses"]["me"]
    assert "items" in samples["responses"]["library_items"]
    assert samples["responses"]["progress"]["kind"] == "episodic"
    assert "timezone" in samples["responses"]["settings"]["settings"]
