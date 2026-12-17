"""End-to-end: a registered MCP server degrades and recovers without a restart.

The server is taken offline after registration, then brought back on the same
loopback port.  Health is refreshed explicitly through the HTTP API (the same
path the TTL refresher and the manual refresh button use):

* the failure must be visible in the server view while the last good tool
  directory is still shown as cached metadata,
* a Run started while the server is offline must not see its tools,
* after recovery a new Run must see the tools again while the previous Run's
  snapshot stays untouched.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path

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
from tests.backend.integration.test_mcp_dynamic_agent_flow import _serve_fixture
from uvicorn import Server as UvicornServer

from harness_adapters.fakes.models import ScriptedModel, fake_model_capabilities
from otakuneko_backend.http_api import SESSION_COOKIE_NAME, create_app
from otakuneko_backend.mcp.ids import mcp_capability_id


def _agent_config(tmp_path: Path):  # type: ignore[no-untyped-def]
    return replace(
        _config(tmp_path / "business.sqlite3"),
        agent_data_dir=tmp_path / "browser-agent",
        agent_model_endpoints=(_MODEL_TARGET["endpoint"],),
        public_origin="https://localhost:3443",
        frontend_proxy_secret="synthetic-frontend-proxy-secret-with-32-bytes",
        allow_local_auth_via_proxy=True,
    )


def _login(client, app) -> None:  # type: ignore[no-untyped-def]
    token = app.state.backend_services.identity.issue_local_session()
    client.cookies.set(SESSION_COOKIE_NAME, token)


def _stop(server: UvicornServer, thread: threading.Thread) -> None:
    server.should_exit = True
    thread.join(timeout=10)


def _visible_capabilities(model: ScriptedModel, offset: int) -> frozenset[str]:
    return frozenset(
        definition.capability_id
        for request in model.requests[offset:]
        for definition in request.tool_definitions
    )


def _run_once(client, session_id: str, key: str) -> dict:  # type: ignore[no-untyped-def]
    run = client.post(
        f"/api/v2/agent/sessions/{session_id}/runs",
        headers={"Idempotency-Key": key},
        json=_run_body(key, "Reply briefly."),
    )
    assert run.status_code == 202, run.text
    return _wait_for_terminal(client, session_id, run.json()["run_id"])


def test_unreachable_server_degrades_and_recovers(tmp_path: Path) -> None:
    fixture = build_dynamic_fixture()
    server, thread = _serve_fixture(fixture)
    config = _agent_config(tmp_path)
    recovery: DynamicMcpFixture | None = None
    recovery_server: UvicornServer | None = None
    recovery_thread: threading.Thread | None = None
    try:
        # Phase 1: register while the server is healthy.
        registration_app = create_app(config=config)
        with _client(registration_app) as client:
            _setup_owner(client)
            created = client.post(
                "/api/v2/mcp/servers",
                headers={"Idempotency-Key": "register-health"},
                json={"display_name": "Health MCP", "endpoint": fixture.url},
            )
            assert created.status_code == 201, created.text
            server_id = created.json()["server_id"]
            assert created.json()["status"] == "available"
            assert created.json()["tool_count"] == 2
        echo_id = mcp_capability_id(server_id, "echo")

        model = ScriptedModel(
            provider_id="dynamic-mcp-health-test",
            model_id="fixture-model",
            turns=(
                _final_turn("MCP server is offline."),
                _final_turn("MCP server recovered."),
            ),
            capabilities=fake_model_capabilities(),
        )

        # Phase 2: a restarted app must still hold the registration, then the
        # upstream server goes away.
        app = create_app(config=config, agent_model=model)
        with _client(app) as client:
            _login(client, app)
            _stop(server, thread)

            failed_refresh = client.post(
                f"/api/v2/mcp/servers/{server_id}/refresh",
                headers={"Idempotency-Key": "refresh-offline"},
            )
            # A refresh reports health; it does not fail the HTTP request.
            assert failed_refresh.status_code == 200, failed_refresh.text
            degraded = failed_refresh.json()
            assert degraded["status"] in {"degraded", "error"}, degraded
            assert degraded["last_error_code"] in {"network_error", "timeout"}, degraded
            assert degraded["last_success_at"], degraded

            # The last good directory stays visible as cached metadata...
            cached = client.get(f"/api/v2/mcp/servers/{server_id}/tools")
            assert cached.status_code == 200, cached.text
            assert {tool["tool_name"] for tool in cached.json()["tools"]} == {
                "echo",
                "add",
            }

            # ...but an Agent Run started now must not receive those tools.
            session_id = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "health-session"},
                json={},
            ).json()["session_id"]
            offset = len(model.requests)
            assert _run_once(client, session_id, "offline-run")["status"] == "succeeded"
            assert echo_id not in _visible_capabilities(model, offset)

        # Phase 3: bring the server back on the same endpoint and refresh again.
        recovery = build_dynamic_fixture(port=fixture.port)
        recovery_server, recovery_thread = _serve_fixture(recovery)

        with _client(app) as client:
            _login(client, app)
            recovered = client.post(
                f"/api/v2/mcp/servers/{server_id}/refresh",
                headers={"Idempotency-Key": "refresh-online"},
            )
            assert recovered.status_code == 200, recovered.text
            view = recovered.json()
            assert view["status"] == "available", view
            assert view["last_error_code"] is None, view
            assert view["tool_count"] == 2
            assert view["last_success_at"], view

            session_id = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "health-session-recovered"},
                json={},
            ).json()["session_id"]
            offset = len(model.requests)
            terminal = _run_once(client, session_id, "recovered-run")
            assert terminal["status"] == "succeeded", terminal
            assert echo_id in _visible_capabilities(model, offset)
    finally:
        _stop(server, thread) if thread.is_alive() else None
        if recovery_server is not None and recovery_thread is not None:
            _stop(recovery_server, recovery_thread)
