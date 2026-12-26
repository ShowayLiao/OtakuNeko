"""End-to-end: the production browser Agent reaches the Media MCP server.

Unlike the Batch12 fixture tests, these exercise the real production wiring:
``build_browser_agent`` -> ``business_read_bundles`` -> ``BusinessMCPExecutor``
-> loopback Streamable HTTP Media MCP app authenticated by an internal Harness
token -> Business Services -> ToolResult -> Harness Observation.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from tests.backend.integration.test_browser_agent_tools import (
    _MODEL_TARGET,
    _PROXY_SECRET,
    _client,
    _final_turn,
    _run_body,
    _setup_owner,
    _wait_for_terminal,
)
from tests.backend.integration.test_http_media import _config
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from harness_adapters.business.definitions import MEDIA_MCP_CAPABILITIES
from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_core.contracts.context import SourceKind
from harness_core.contracts.models import (
    DecisionKind,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from otakuneko_backend.browser_agent import BROWSER_AGENT_CAPABILITIES
from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app
from otakuneko_backend.mcp.internal_identity import InternalHarnessTokenVerifier
from otakuneko_backend.mcp.server import (
    LocalCalendarWrites,
    LocalLibrarySync,
    LocalLibraryWrites,
    MCPHTTPSettings,
    create_mcp_app,
)
from otakuneko_backend.settings_tool_bridge import (
    EDIT_SETTINGS_CAPABILITY_ID,
    OPEN_SETTINGS_CAPABILITY_ID,
)
from otakuneko_services.contracts import utc_now
from otakuneko_services.normalization import normalize_catalog_title

_ISSUER = "https://identity.example.test"
_INTERNAL_SECRET = "browser-agent-media-secret-with-32-bytes"
_MEDIA_TITLE = "Media Synthetic Book"
_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timed_out"})


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _wait_for_mcp_server(server: UvicornServer, thread: threading.Thread) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if server.started:
            return
        assert thread.is_alive(), "MCP loopback server thread exited before startup"
        time.sleep(0.01)
    raise AssertionError("MCP loopback server failed to start")


def _seed_public_media(services: object, media_id: str) -> None:
    now = utc_now().isoformat()
    with services.repositories.transaction() as tx:  # type: ignore[attr-defined]
        tx.create_public_media(
            media_id,
            "book",
            "edition",
            _MEDIA_TITLE,
            "provider",
            original_language="en",
            release_year=2024,
            now=now,
        )
        tx.upsert_title(
            str(uuid4()),
            media_id,
            title=_MEDIA_TITLE,
            title_type="primary",
            language="",
            normalized_title=normalize_catalog_title(_MEDIA_TITLE),
            source="provider",
            source_updated_at=None,
            is_primary=True,
            now=now,
        )


def _proposal(capability_id: str, arguments: dict[str, object]) -> ToolProposal:
    return ToolProposal(
        proposal_id=f"media-proposal-{capability_id}",
        capability_id=capability_id,
        capability_version=("2.0.0" if capability_id == "otakuneko.media_search" else "1.0.0"),
        action_id="read",
        arguments=arguments,
    )


def _invoke_turn(capability_id: str, arguments: dict[str, object]) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(_proposal(capability_id, arguments),),
        ),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )


def _agent_config(tmp_path: Path, sqlite_path: Path, *, mcp_url: str | None) -> object:
    config = _config(sqlite_path)
    overrides: dict[str, object] = {
        "agent_data_dir": tmp_path / "browser-agent",
        "agent_model_endpoints": (_MODEL_TARGET["endpoint"],),
        "public_origin": "https://localhost:3443",
        "frontend_proxy_secret": _PROXY_SECRET,
        "allow_local_auth_via_proxy": True,
    }
    if mcp_url is not None:
        overrides["mcp_internal_url"] = mcp_url
        overrides["mcp_internal_secret"] = _INTERNAL_SECRET
    return replace(config, **overrides)


def _tool_result_contents(request) -> list[str]:  # type: ignore[no-untyped-def]
    return [
        message.content
        for message in request.messages
        if message.source.kind is SourceKind.TOOL_RESULT
    ]


def _start_media_mcp_server(tmp_path: Path, port: int, resource_url: str):  # type: ignore[no-untyped-def]
    base_config = _config(tmp_path / "business.sqlite3")
    mcp_services = build_services(base_config)
    media_id = str(uuid4())
    _seed_public_media(mcp_services, media_id)
    app = create_mcp_app(
        mcp_services,
        MCPHTTPSettings(
            _ISSUER,
            resource_url,
            port=port,
            internal_secret=_INTERNAL_SECRET,
        ),
        InternalHarnessTokenVerifier(secret=_INTERNAL_SECRET, audience=resource_url),
        sync=LocalLibrarySync(mcp_services.collection_sync, mcp_services.identity),
        writes=LocalLibraryWrites(
            mcp_services.library,
            mcp_services.progress,
            mcp_services.identity,
            media_collection=mcp_services.media_collection,
        ),
        calendar_writes=LocalCalendarWrites(
            mcp_services.plans, mcp_services.calendar, mcp_services.identity
        ),
    )
    server = UvicornServer(
        UvicornConfig(app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _wait_for_mcp_server(server, thread)
    return server, thread, media_id


def test_browser_agent_reaches_media_mcp_tools_over_internal_identity(
    tmp_path: Path,
) -> None:
    port = _free_port()
    resource_url = f"http://127.0.0.1:{port}/mcp"
    server, thread, media_id = _start_media_mcp_server(tmp_path, port, resource_url)
    try:
        business_ids = frozenset(definition.capability_id for definition in MEDIA_MCP_CAPABILITIES)
        model = ScriptedModel(
            provider_id="browser-media-test",
            model_id="fixture-model",
            turns=(
                _final_turn("Noted."),
                _invoke_turn("otakuneko.media_search", {"query": _MEDIA_TITLE, "limit": 5}),
                _invoke_turn("otakuneko.library_list", {"limit": 20}),
                _invoke_turn("otakuneko.progress_get", {"media_id": media_id}),
                _invoke_turn("otakuneko.media_get_detail", {"media_id": media_id}),
                _final_turn("The media catalog contains the synthetic book."),
            ),
            capabilities=fake_model_capabilities(),
        )
        config = _agent_config(tmp_path, tmp_path / "business.sqlite3", mcp_url=resource_url)
        app = create_app(config=config, agent_model=model)
        with _client(app) as client:
            assert _setup_owner(client)
            created = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "media-session-1"},
                json={},
            )
            assert created.status_code == 201
            session_id = created.json()["session_id"]

            added = client.post(
                "/api/v2/library/items",
                headers={"Idempotency-Key": "media-library-1"},
                json={"media_id": media_id, "status": "in_progress"},
            )
            assert added.status_code in (200, 201), added.text
            progress = client.put(
                f"/api/v2/progress/{media_id}",
                headers={"Idempotency-Key": "media-progress-1"},
                json={
                    "kind": "completion",
                    "unit_kind": "",
                    "payload": {"completed": True},
                    "expected_revision": 0,
                },
            )
            assert progress.status_code in (200, 201), progress.text

            first = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": "media-run-1"},
                json=_run_body("media-run-1", "Start a media session."),
            )
            assert first.status_code == 202
            assert (
                _wait_for_terminal(client, session_id, first.json()["run_id"])["status"]
                == "succeeded"
            )

            second = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": "media-run-2"},
                json=_run_body("media-run-2", "Search the media catalog for the book."),
            )
            assert second.status_code == 202
            second_run_id = second.json()["run_id"]
            second_status = _wait_for_terminal(client, session_id, second_run_id)
            assert second_status["status"] == "succeeded"
            assert second_status["final_answer"] == "The media catalog contains the synthetic book."

            events = client.get(
                f"/api/v2/agent/sessions/{session_id}/runs/{second_run_id}/events?after=0",
                headers={"Accept": "text/event-stream"},
            )
            assert events.status_code == 200
            event_text = events.text

        # The production profile exposes native tools plus the Business MCP reads.
        assert len(model.requests) == 6
        visible = frozenset(
            definition.capability_id for definition in model.requests[1].tool_definitions
        )
        assert business_ids <= visible
        assert visible == BROWSER_AGENT_CAPABILITIES | {OPEN_SETTINGS_CAPABILITY_ID} | business_ids
        assert EDIT_SETTINGS_CAPABILITY_ID not in visible

        # The model observed real Business Service data for each MCP tool.
        search_content = _tool_result_contents(model.requests[2])
        assert any(_MEDIA_TITLE in content for content in search_content)
        library_content = _tool_result_contents(model.requests[3])
        assert any(_MEDIA_TITLE in content for content in library_content)
        progress_content = _tool_result_contents(model.requests[4])
        assert any(media_id in content for content in progress_content)
        detail_content = _tool_result_contents(model.requests[5])
        assert any(media_id in content for content in detail_content)

        # Neither the internal bearer token nor the shared secret may leak into the
        # model context, the public event stream, or the transcript.
        model_context = json.dumps(
            [message.content for request in model.requests for message in request.messages]
        )
        assert _INTERNAL_SECRET not in model_context
        assert "otkn-int.v1." not in model_context
        assert _INTERNAL_SECRET not in event_text
        assert "otkn-int.v1." not in event_text
        assert _MEDIA_TITLE not in event_text
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_media_mcp_failure_is_a_tool_error_not_a_runtime_crash(tmp_path: Path) -> None:
    # Reserve a port and never start a server there: the MCP call must fail closed.
    port = _free_port()
    resource_url = f"http://127.0.0.1:{port}/mcp"
    model = ScriptedModel(
        provider_id="browser-media-test",
        model_id="fixture-model",
        turns=(
            _final_turn("Noted."),
            _invoke_turn("otakuneko.media_search", {"query": _MEDIA_TITLE, "limit": 5}),
            _final_turn("The media service is currently unavailable."),
        ),
        capabilities=fake_model_capabilities(),
    )
    config = _agent_config(tmp_path, tmp_path / "business.sqlite3", mcp_url=resource_url)
    app = create_app(config=config, agent_model=model)
    with _client(app) as client:
        assert _setup_owner(client)
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "failing-session-1"},
            json={},
        )
        assert created.status_code == 201
        session_id = created.json()["session_id"]
        first = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "failing-run-1"},
            json=_run_body("failing-run-1", "Start a media session."),
        )
        assert first.status_code == 202
        assert (
            _wait_for_terminal(client, session_id, first.json()["run_id"])["status"] == "succeeded"
        )

        second = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "failing-run-2"},
            json=_run_body("failing-run-2", "Search the media catalog for the book."),
        )
        assert second.status_code == 202
        second_status = _wait_for_terminal(client, session_id, second.json()["run_id"])
        assert second_status["status"] == "succeeded"
        assert second_status["final_answer"] == "The media service is currently unavailable."

    failed_content = " ".join(_tool_result_contents(model.requests[2]))
    assert "upstream_unavailable" in failed_content
