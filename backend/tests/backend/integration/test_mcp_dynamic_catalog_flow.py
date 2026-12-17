"""End-to-end: refreshing a registered MCP server updates new Runs only.

A Run keeps the tool snapshot it started with. Refreshing the registration
discovers the server again and advances the catalog revision; new Runs see the
updated directory while the already-started Run keeps its frozen snapshot.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.mcp_dynamic_fixture import FixtureToolSpec, build_dynamic_fixture
from tests.backend.integration.test_browser_agent_tools import (
    _client,
    _final_turn,
    _run_body,
    _setup_owner,
    _wait_for_terminal,
)
from tests.backend.integration.test_mcp_dynamic_agent_flow import (
    _agent_config,
    _approve_and_resume,
    _invoke_turn,
    _login,
    _serve_fixture,
)

from harness_adapters.fakes.models import ScriptedModel, fake_model_capabilities
from otakuneko_backend.http_api import create_app
from otakuneko_backend.mcp.ids import mcp_capability_id

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timed_out"})


def _visible_capability_ids(requests: list[Any], start: int) -> frozenset[str]:
    return frozenset(
        definition.capability_id
        for request in requests[start:]
        for definition in request.tool_definitions
    )


def _start_run(client, session_id: str, client_request_id: str) -> str:  # type: ignore[no-untyped-def]
    response = client.post(
        f"/api/v2/agent/sessions/{session_id}/runs",
        headers={"Idempotency-Key": client_request_id},
        json=_run_body(client_request_id, "Inspect the current tools."),
    )
    assert response.status_code == 202, response.text
    return response.json()["run_id"]


def _wait_for_pending_approval(client, session_id: str, run_id: str) -> None:  # type: ignore[no-untyped-def]
    for _ in range(600):
        status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}").json()
        if status["status"] in _TERMINAL_STATUSES:
            raise AssertionError(f"run ended as {status['status']} before approval")
        if isinstance(status.get("pending_approval_ref"), str):
            return
    raise AssertionError("MCP tool call never requested approval")


def test_refresh_updates_new_runs_and_keeps_started_run_snapshot(tmp_path: Path) -> None:
    fixture = build_dynamic_fixture()
    server, thread = _serve_fixture(fixture)
    try:
        config = _agent_config(tmp_path)

        # Register the server through the real API first, so the model script can
        # reference the encoded capability id of the discovered echo tool.
        registration_app = create_app(config=config)
        with _client(registration_app) as client:
            _setup_owner(client)
            created = client.post(
                "/api/v2/mcp/servers",
                headers={"Idempotency-Key": "register-catalog"},
                json={"display_name": "Catalog MCP", "endpoint": fixture.url},
            )
            assert created.status_code == 201, created.text
            server_id = created.json()["server_id"]
        echo_id = mcp_capability_id(server_id, "echo")

        model = ScriptedModel(
            provider_id="dynamic-catalog-test",
            model_id="fixture-model",
            turns=(
                # Run A starts before the refresh and then pauses for approval.
                _invoke_turn(echo_id, {"message": "hello"}),
                _final_turn("Run A kept its frozen tool snapshot."),
                _final_turn("Run B sees the refreshed directory."),
                _final_turn("Run C sees the removed tool gone."),
            ),
            capabilities=fake_model_capabilities(),
        )
        app = create_app(config=config, agent_model=model)
        with _client(app) as client:
            _login(client, app)
            session_id = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "catalog-session"},
                json={},
            ).json()["session_id"]

            a_start = len(model.requests)
            run_a = _start_run(client, session_id, "catalog-run-a")
            _wait_for_pending_approval(client, session_id, run_a)

            # While Run A is paused, the remote directory changes and the user
            # refreshes the registration.
            fixture.state.add_tool(
                FixtureToolSpec(
                    "added_later",
                    description="Discovered after Run A started.",
                    input_schema={"type": "object", "properties": {}},
                )
            )
            refreshed = client.post(f"/api/v2/mcp/servers/{server_id}/refresh")
            assert refreshed.status_code == 200, refreshed.text
            assert refreshed.json()["tool_count"] == 3

            _approve_and_resume(client, session_id, run_a)
            terminal_a = _wait_for_terminal(client, session_id, run_a)
            assert terminal_a["status"] == "succeeded", terminal_a
            run_a_requests = list(model.requests[a_start:])
            run_a_tools = _visible_capability_ids(run_a_requests, 0)
            assert echo_id in run_a_tools
            assert mcp_capability_id(server_id, "added_later") not in run_a_tools

            b_start = len(model.requests)
            run_b = _start_run(client, session_id, "catalog-run-b")
            terminal_b = _wait_for_terminal(client, session_id, run_b)
            assert terminal_b["status"] == "succeeded", terminal_b
            run_b_tools = _visible_capability_ids(list(model.requests[b_start:]), 0)
            assert mcp_capability_id(server_id, "added_later") in run_b_tools

            tools_view = client.get(f"/api/v2/mcp/servers/{server_id}/tools").json()
            assert {tool["tool_name"] for tool in tools_view["tools"]} == {
                "echo",
                "add",
                "added_later",
            }

            # Removing a tool prunes it from the catalog of subsequent Runs.
            fixture.state.remove_tool("echo")
            refreshed = client.post(f"/api/v2/mcp/servers/{server_id}/refresh")
            assert refreshed.status_code == 200, refreshed.text
            assert refreshed.json()["tool_count"] == 2

            c_start = len(model.requests)
            run_c = _start_run(client, session_id, "catalog-run-c")
            terminal_c = _wait_for_terminal(client, session_id, run_c)
            assert terminal_c["status"] == "succeeded", terminal_c
            run_c_tools = _visible_capability_ids(list(model.requests[c_start:]), 0)
            assert echo_id not in run_c_tools
            assert mcp_capability_id(server_id, "add") in run_c_tools

            # The remote echo tool really ran for Run A only.
            assert [name for name, _arguments in fixture.state.tool_calls] == ["echo"]
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_started_run_rejects_tool_removed_after_its_snapshot(tmp_path: Path) -> None:
    fixture = build_dynamic_fixture()
    server, thread = _serve_fixture(fixture)
    try:
        config = _agent_config(tmp_path)
        registration_app = create_app(config=config)
        with _client(registration_app) as client:
            _setup_owner(client)
            created = client.post(
                "/api/v2/mcp/servers",
                headers={"Idempotency-Key": "register-removed"},
                json={"display_name": "Removed MCP", "endpoint": fixture.url},
            )
            assert created.status_code == 201, created.text
            server_id = created.json()["server_id"]
        echo_id = mcp_capability_id(server_id, "echo")

        model = ScriptedModel(
            provider_id="dynamic-removed-test",
            model_id="fixture-model",
            turns=(
                _invoke_turn(echo_id, {"message": "stale call"}),
                _final_turn("The removed tool was rejected."),
            ),
            capabilities=fake_model_capabilities(),
        )
        app = create_app(config=config, agent_model=model)
        with _client(app) as client:
            _login(client, app)
            session_id = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "removed-session"},
                json={},
            ).json()["session_id"]

            run_id = _start_run(client, session_id, "removed-run")
            _wait_for_pending_approval(client, session_id, run_id)

            # The Run snapshot still contains echo, but the registration has already
            # been refreshed and echo no longer exists remotely. Resuming the paused
            # Run must reject the stale invocation instead of calling a removed tool.
            fixture.state.remove_tool("echo")
            refreshed = client.post(f"/api/v2/mcp/servers/{server_id}/refresh")
            assert refreshed.status_code == 200, refreshed.text
            assert refreshed.json()["tool_count"] == 1

            _approve_and_resume(client, session_id, run_id)
            terminal = _wait_for_terminal(client, session_id, run_id)
            assert terminal["status"] == "failed", terminal
            assert fixture.state.tool_calls == []
            events = client.get(
                f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/events?after=0",
                headers={"Accept": "text/event-stream"},
            )
            assert events.status_code == 200
            assert "approval_policy_changed" in events.text, events.text
    finally:
        server.should_exit = True
        thread.join(timeout=10)
