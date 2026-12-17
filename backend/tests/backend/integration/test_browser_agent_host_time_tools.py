"""End-to-end browser Agent test for the Host clock and timezone tools."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient
from tests.backend.integration.test_browser_agent_tools import (
    _agent_config,
    _client,
    _final_turn,
    _run_body,
    _setup_owner,
    _wait_for_terminal,
)

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.host_time import CLOCK_CAPABILITY_ID, USER_TIMEZONE_CAPABILITY_ID
from harness_core.contracts.context import SourceKind
from harness_core.contracts.events import EventType
from harness_core.contracts.models import (
    DecisionKind,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.tools import ToolStatus
from otakuneko_backend.http_api import create_app


def _proposal(
    capability_id: str,
    action_id: str,
    proposal_id: str,
) -> ToolProposal:
    return ToolProposal(
        proposal_id=proposal_id,
        capability_id=capability_id,
        capability_version="1.0.0",
        action_id=action_id,
        arguments={},
    )


def _events(client: TestClient, session_id: str, run_id: str) -> list[dict[str, Any]]:
    response = client.get(
        f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/events?after=0",
        headers={"Accept": "text/event-stream"},
    )
    assert response.status_code == 200
    return [
        json.loads(line[len("data: ") :])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def test_browser_agent_runs_the_host_clock_and_timezone_tools(tmp_path: Path) -> None:
    model = ScriptedModel(
        provider_id="browser-host-time-test",
        model_id="fixture-model",
        turns=(
            _final_turn("Noted."),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.INVOKE,
                    proposals=(
                        _proposal(CLOCK_CAPABILITY_ID, "now", "clock-proposal"),
                        _proposal(USER_TIMEZONE_CAPABILITY_ID, "get", "timezone-proposal"),
                    ),
                ),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            _final_turn("The host clock and timezone are available."),
        ),
        capabilities=fake_model_capabilities(),
    )
    app = create_app(config=_agent_config(tmp_path), agent_model=model)
    with _client(app) as client:
        assert _setup_owner(client)
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "host-time-session-1"},
            json={},
        )
        assert created.status_code == 201
        session_id = created.json()["session_id"]

        first = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "host-time-run-1"},
            json=_run_body("host-time-run-1", "Hello."),
        )
        assert first.status_code == 202
        first_run_id = first.json()["run_id"]
        assert _wait_for_terminal(client, session_id, first_run_id)["status"] == "succeeded"

        second = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "host-time-run-2"},
            json=_run_body("host-time-run-2", "What time is it, and which timezone are you in?"),
        )
        assert second.status_code == 202
        second_run_id = second.json()["run_id"]
        second_status = _wait_for_terminal(client, session_id, second_run_id)
        assert second_status["status"] == "succeeded"
        assert second_status["final_answer"] == "The host clock and timezone are available."

        # The follow-up model call must see both tool Observations as untrusted results.
        tool_messages = [
            message
            for message in model.requests[2].messages
            if message.source.kind is SourceKind.TOOL_RESULT
        ]
        assert len(tool_messages) == 2
        envelopes = [json.loads(message.content) for message in tool_messages]
        assert {envelope["capability_id"] for envelope in envelopes} == {
            CLOCK_CAPABILITY_ID,
            USER_TIMEZONE_CAPABILITY_ID,
        }
        for envelope in envelopes:
            assert envelope["status"] == ToolStatus.SUCCEEDED.value
            payload = json.loads(envelope["result"])
            assert payload["status"] == ToolStatus.SUCCEEDED.value
            assert isinstance(payload["output"]["utc_offset_seconds"], int)
        timezone_output = next(
            json.loads(envelope["result"])["output"]
            for envelope in envelopes
            if envelope["capability_id"] == USER_TIMEZONE_CAPABILITY_ID
        )
        assert timezone_output["source"] in {"configured", "host_local_offset"}
        assert timezone_output["timezone"]

        events = _events(client, session_id, second_run_id)
        tool_events = [event for event in events if event["event_type"].startswith("tool.")]
        intents = [
            event for event in tool_events if event["event_type"] == EventType.TOOL_INTENT.value
        ]
        completed = [
            event for event in tool_events if event["event_type"] == EventType.TOOL_COMPLETED.value
        ]
        assert {
            (event["payload"]["capability_id"], event["payload"]["action_id"]) for event in intents
        } == {
            (CLOCK_CAPABILITY_ID, "now"),
            (USER_TIMEZONE_CAPABILITY_ID, "get"),
        }
        assert [event["payload"]["status"] for event in completed] == [
            ToolStatus.SUCCEEDED.value,
            ToolStatus.SUCCEEDED.value,
        ]
        assert {event["payload"]["capability_id"] for event in completed} == {
            CLOCK_CAPABILITY_ID,
            USER_TIMEZONE_CAPABILITY_ID,
        }
        assert tool_events.index(intents[0]) < tool_events.index(completed[0])


def test_host_clock_tool_result_is_a_real_instant(tmp_path: Path) -> None:
    model = ScriptedModel(
        provider_id="browser-host-time-test",
        model_id="fixture-model",
        turns=(
            _final_turn("Noted."),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.INVOKE,
                    proposals=(_proposal(CLOCK_CAPABILITY_ID, "now", "clock-only"),),
                ),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            _final_turn("Time checked."),
        ),
        capabilities=fake_model_capabilities(),
    )
    app = create_app(config=_agent_config(tmp_path), agent_model=model)
    with _client(app) as client:
        assert _setup_owner(client)
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "clock-session-1"},
            json={},
        )
        session_id = created.json()["session_id"]
        started = datetime.now().astimezone()
        first = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "clock-run-1"},
            json=_run_body("clock-run-1", "Hello."),
        )
        first_run_id = first.json()["run_id"]
        assert _wait_for_terminal(client, session_id, first_run_id)["status"] == "succeeded"

        second = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "clock-run-2"},
            json=_run_body("clock-run-2", "What time is it?"),
        )
        second_run_id = second.json()["run_id"]
        assert _wait_for_terminal(client, session_id, second_run_id)["status"] == "succeeded"

        envelope = json.loads(
            next(
                message.content
                for message in model.requests[2].messages
                if message.source.kind is SourceKind.TOOL_RESULT
            )
        )
        assert envelope["capability_id"] == CLOCK_CAPABILITY_ID
        assert envelope["status"] == ToolStatus.SUCCEEDED.value
        payload = json.loads(envelope["result"])["output"]
        instant = datetime.fromisoformat(str(payload["iso8601"]).replace("Z", "+00:00"))
        assert instant.tzinfo is not None
        assert instant >= started.replace(microsecond=0)
        assert int(payload["epoch_seconds"]) == int(instant.timestamp())
        assert isinstance(payload["utc_offset_seconds"], int)
