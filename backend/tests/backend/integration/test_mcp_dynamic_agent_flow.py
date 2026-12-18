"""End-to-end: a user-registered MCP server becomes an Agent tool at runtime.

This exercises the production wiring only: HTTP registration API -> real
discovery/probe against a loopback Streamable HTTP MCP server -> catalog ->
run-scoped tool snapshot -> model tool call -> approval gate -> remote
``tools/call`` -> observation back into the next model request.
"""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from scripts.mcp_dynamic_fixture import DynamicMcpFixture, build_dynamic_fixture
from tests.backend.integration.test_browser_agent_tools import (
    _MODEL_TARGET,
    _client,
    _final_turn,
    _run_body,
    _setup_owner,
    _wait_for_terminal,
)
from tests.backend.integration.test_http_media import _config
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_core.contracts.context import SourceKind
from harness_core.contracts.models import (
    DecisionKind,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from otakuneko_backend.http_api import SESSION_COOKIE_NAME, create_app
from otakuneko_backend.mcp.ids import mcp_capability_id

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timed_out"})
_APPROVAL_COMMAND = "approve-mcp-call-1"
_RESUME_COMMAND = "resume-mcp-call-1"


def _agent_config(tmp_path: Path):
    return replace(
        _config(tmp_path / "business.sqlite3"),
        agent_data_dir=tmp_path / "browser-agent",
        agent_model_endpoints=(_MODEL_TARGET["endpoint"],),
        public_origin="https://localhost:3443",
        frontend_proxy_secret="synthetic-frontend-proxy-secret-with-32-bytes",
        allow_local_auth_via_proxy=True,
    )


def _serve_fixture(fixture: DynamicMcpFixture) -> tuple[UvicornServer, threading.Thread]:
    server = UvicornServer(
        UvicornConfig(
            fixture.app,
            host="127.0.0.1",
            port=fixture.port,
            log_config=None,
            access_log=False,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started:
        assert thread.is_alive(), "dynamic MCP fixture thread exited before startup"
        if time.monotonic() > deadline:
            raise AssertionError("dynamic MCP fixture did not start in time")
        time.sleep(0.01)
    return server, thread


def _invoke_turn(capability_id: str, arguments: dict[str, Any]) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(
                ToolProposal(
                    proposal_id=f"mcp-proposal-{capability_id}",
                    capability_id=capability_id,
                    capability_version="1.0.1",
                    action_id="call",
                    arguments=arguments,
                ),
            ),
        ),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )


def _approve_and_resume(client, session_id: str, run_id: str) -> None:  # type: ignore[no-untyped-def]
    approved = False
    last_conflict: str | None = None
    approval_id: str | None = None
    for _ in range(600):
        status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}").json()
        if status["status"] in _TERMINAL_STATUSES:
            raise AssertionError(f"run ended as {status['status']} before the approval gate")
        pending = status.get("pending_approval_ref")
        if isinstance(pending, str) and pending:
            approval_id = pending
            break
        time.sleep(0.01)
    if approval_id is None:
        raise AssertionError("MCP tool call never requested approval")
    for attempt in range(600):
        status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}").json()
        if status["status"] in _TERMINAL_STATUSES:
            return
        pending = status.get("pending_approval_ref")
        if not isinstance(pending, str) or not pending:
            break
        approval_id = pending
        command_id = f"{_APPROVAL_COMMAND}-{attempt}"
        response = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/approvals/{approval_id}",
            headers={"Idempotency-Key": command_id},
            json={
                "schema_version": "1.0",
                "command_id": command_id,
                "expected_state_version": status["state_version"],
                "decision": "approve",
            },
        )
        if response.status_code == 200:
            approved = True
            break
        last_conflict = f"{response.status_code} {response.text} status={status['status']}"
        assert response.status_code == 409, response.text
        time.sleep(0.01)
    if not approved:
        raise AssertionError(f"MCP tool call never requested approval: {last_conflict}")
    for attempt in range(600):
        status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}").json()
        if status["status"] in _TERMINAL_STATUSES:
            return
        command_id = f"{_RESUME_COMMAND}-{attempt}"
        resumed = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/resume",
            headers={"Idempotency-Key": command_id},
            json={
                "schema_version": "1.0",
                "command_id": command_id,
                "expected_state_version": status["state_version"],
                "model": _MODEL_TARGET,
            },
        )
        if resumed.status_code == 200:
            return
        last_conflict = f"{resumed.status_code} {resumed.text} status={status['status']}"
        assert resumed.status_code == 409, resumed.text
        time.sleep(0.01)
    raise AssertionError(f"approved MCP tool call did not resume: {last_conflict}")


def _tool_result_contents(request: Any) -> list[str]:
    return [
        message.content
        for message in request.messages
        if message.source.kind is SourceKind.TOOL_RESULT
    ]


def _login(client, app) -> None:  # type: ignore[no-untyped-def]
    token = app.state.backend_services.identity.issue_local_session()
    client.cookies.set(SESSION_COOKIE_NAME, token)


def test_registered_mcp_tool_runs_end_to_end_with_approval_and_persists(
    tmp_path: Path,
) -> None:
    fixture = build_dynamic_fixture()
    server, thread = _serve_fixture(fixture)
    try:
        config = _agent_config(tmp_path)

        # Phase 1: register the server through the real HTTP API.
        registration_app = create_app(config=config)
        with _client(registration_app) as client:
            _setup_owner(client)
            created = client.post(
                "/api/v2/mcp/servers",
                headers={"Idempotency-Key": "register-alpha"},
                json={"display_name": "Alpha MCP", "endpoint": fixture.url},
            )
            assert created.status_code == 201, created.text
            registered = created.json()
            server_id = registered["server_id"]
            assert registered["origin"] == "user_registered"
            assert registered["status"] == "available"
            assert registered["tool_count"] == 2
            assert {tool["tool_name"] for tool in registered["tools"]} == {"echo", "add"}
            assert "credential" not in created.text
            assert fixture.state.tools_list_calls >= 1
            assert fixture.state.tools_call_calls == 0

            directory = client.get("/api/v2/mcp/servers").json()
            assert directory["dynamic_registration"] == {"available": True}
            assert [item["server_id"] for item in directory["registered_servers"]] == [server_id]

        capability_id = mcp_capability_id(server_id, "echo")
        model = ScriptedModel(
            provider_id="dynamic-mcp-test",
            model_id="fixture-model",
            turns=(
                _invoke_turn(capability_id, {"message": "hello"}),
                _final_turn("The MCP echo tool answered hello."),
            ),
            capabilities=fake_model_capabilities(),
        )

        # Phase 2: a restarted app must rebuild the catalog from persistence and let
        # the Agent call the registered tool.
        app = create_app(config=config, agent_model=model)
        with _client(app) as client:
            _login(client, app)
            restarted_directory = client.get("/api/v2/mcp/servers").json()
            assert [item["server_id"] for item in restarted_directory["registered_servers"]] == [
                server_id
            ]

            session_id = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "dynamic-mcp-session"},
                json={},
            ).json()["session_id"]
            call_run = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": "dynamic-mcp-call"},
                json=_run_body("dynamic-mcp-call", "Call the echo tool."),
            )
            assert call_run.status_code == 202
            run_id = call_run.json()["run_id"]
            _approve_and_resume(client, session_id, run_id)
            terminal = _wait_for_terminal(client, session_id, run_id)
            assert terminal["status"] == "succeeded", terminal
            assert terminal["final_answer"] == "The MCP echo tool answered hello."

            # The remote tool really ran exactly once with the model's arguments.
            assert [name for name, _arguments in fixture.state.tool_calls] == ["echo"]
            assert fixture.state.tool_calls[0][1] == {"message": "hello"}

            visible_tools = frozenset(
                definition.capability_id
                for request in model.requests
                for definition in request.tool_definitions
            )
            assert capability_id in visible_tools
            tool_contents = [
                content for request in model.requests for content in _tool_result_contents(request)
            ]
            assert any("hello" in content or "echoed" in content for content in tool_contents)
            events = client.get(
                f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/events?after=0",
                headers={"Accept": "text/event-stream"},
            )
            assert events.status_code == 200
            assert "credential" not in events.text
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_disabled_registered_server_is_no_longer_an_agent_tool(tmp_path: Path) -> None:
    fixture = build_dynamic_fixture()
    server, thread = _serve_fixture(fixture)
    try:
        model = ScriptedModel(
            provider_id="dynamic-mcp-test",
            model_id="fixture-model",
            turns=(_final_turn("Noted."),),
            capabilities=fake_model_capabilities(),
        )
        app = create_app(config=_agent_config(tmp_path), agent_model=model)
        with _client(app) as client:
            _setup_owner(client)
            created = client.post(
                "/api/v2/mcp/servers",
                headers={"Idempotency-Key": "register-beta"},
                json={"display_name": "Beta MCP", "endpoint": fixture.url},
            )
            assert created.status_code == 201, created.text
            server_id = created.json()["server_id"]

            patched = client.patch(
                f"/api/v2/mcp/servers/{server_id}",
                json={"enabled": False, "expected_config_revision": 1},
            )
            assert patched.status_code == 200, patched.text
            assert patched.json()["status"] == "disabled"

            session_id = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "disabled-mcp-session"},
                json={},
            ).json()["session_id"]
            run = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": "disabled-mcp-run"},
                json=_run_body("disabled-mcp-run", "List your tools."),
            )
            assert run.status_code == 202
            status = _wait_for_terminal(client, session_id, run.json()["run_id"])
            assert status["status"] == "succeeded"
            visible = frozenset(
                definition.capability_id
                for request in model.requests
                for definition in request.tool_definitions
            )
            assert mcp_capability_id(server_id, "echo") not in visible
    finally:
        server.should_exit = True
        thread.join(timeout=10)
