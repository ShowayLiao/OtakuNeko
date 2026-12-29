"""Offline v2 tests for the browser Agent's read-only Bangumi tools."""

from __future__ import annotations

import json
import socket
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _config
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from harness_adapters.conversation_search import CONVERSATION_SEARCH_CAPABILITY_ID
from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.host_time import CLOCK_CAPABILITY_ID, USER_TIMEZONE_CAPABILITY_ID
from harness_adapters.model.targets import ModelTarget, use_model_target
from harness_adapters.personal_memory import (
    PERSONAL_MEMORY_EXPAND_CAPABILITY_ID,
    PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
    PERSONAL_MEMORY_SEARCH_CAPABILITY_ID,
)
from harness_core.contracts.artifacts import (
    SESSION_EXPAND_CAPABILITY_ID,
    TOOL_RESULT_READ_CAPABILITY_ID,
)
from harness_core.contracts.context import SourceKind
from harness_core.contracts.events import EventType
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.tools import ToolStatus
from otakuneko_backend.browser_agent import (
    BROWSER_AGENT_CAPABILITIES,
    BROWSER_AGENT_PROFILE_ID,
    BROWSER_AGENT_SCOPES,
    _browser_run_budget,
    browser_agent_tool_grants,
    build_browser_agent,
)
from otakuneko_backend.http_api import create_app
from otakuneko_backend.mcp.bangumi_capabilities import (
    BANGUMI_API_CAPABILITY_ID,
    BANGUMI_REVIEWS_CAPABILITY_ID,
)
from otakuneko_backend.mcp.internal_identity import InternalHarnessTokenVerifier
from otakuneko_backend.mcp.server import MCPHTTPSettings, create_mcp_app

_PROXY_SECRET = "synthetic-frontend-proxy-secret-with-32-bytes"
_MODEL_CREDENTIAL = "SYNTHETIC_BROWSER_BANGUMI_TEST_CREDENTIAL"
_MCP_INTERNAL_SECRET = "synthetic-bangumi-mcp-secret-with-32-bytes"
_MODEL_TARGET = {"name": "fixture-model", "endpoint": "https://provider.example/v1"}
_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timed_out"})


class _FakeBangumiReads:
    def __init__(self, *, block_first_api: bool = False) -> None:
        self.block_first_api = block_first_api
        self.api_started = threading.Event()
        self.release_api = threading.Event()
        if not block_first_api:
            self.release_api.set()
        self.api_calls: list[tuple[str, dict[str, Any]]] = []
        self.review_calls: list[dict[str, Any]] = []

    async def api_call(self, _token: Any, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        self.api_calls.append((endpoint, params))
        self.api_started.set()
        if len(self.api_calls) == 1 and not self.release_api.wait(timeout=10):
            raise TimeoutError("test did not release the first Bangumi MCP call")
        return {
            "endpoint": endpoint,
            "data": {
                "id": 253,
                "name": "Cowboy Bebop",
                "summary": "Bounty hunters travel through space on the Bebop.",
            },
        }

    async def reviews(self, _token: Any, arguments: dict[str, Any]) -> dict[str, Any]:
        self.review_calls.append(arguments)
        return {
            "subject_id": arguments["subject_id"],
            "section": arguments["section"],
            "page": arguments["page"],
            "total_pages": 1,
            "has_more": False,
            arguments["section"]: [
                {
                    "author": "alpha",
                    "status": "watched",
                    "posted": "2026-11-25",
                    "content": "The soundtrack is unforgettable and the pacing still holds up.",
                }
            ],
        }


def _start_bangumi_mcp(
    url: str, reads: _FakeBangumiReads
) -> tuple[UvicornServer, threading.Thread]:
    port = urlsplit(url).port
    assert port is not None
    settings = MCPHTTPSettings(
        issuer_url="https://identity.example.test",
        resource_server_url=url,
        port=port,
        catalog="bangumi",
    )
    app = create_mcp_app(
        None,
        settings,
        InternalHarnessTokenVerifier(secret=_MCP_INTERNAL_SECRET, audience=url),
        reads=reads,
    )
    server = UvicornServer(
        UvicornConfig(app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        if not thread.is_alive():
            raise AssertionError("Bangumi MCP server exited before starting")
        time.sleep(0.02)
    assert server.started, "Bangumi MCP server failed to start"
    return server, thread


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _agent_config(tmp_path: Path):
    return replace(
        _config(tmp_path / "business.sqlite3"),
        bangumi_enabled=True,
        # This suite isolates the Bangumi/MCP tool grants; web retrieval has
        # its own dedicated settings/profile tests.
        web_retrieval_allowed=False,
        agent_data_dir=tmp_path / "browser-agent",
        agent_model_endpoints=("https://provider.example/v1",),
        public_origin="https://localhost:3443",
        frontend_proxy_secret=_PROXY_SECRET,
        allow_local_auth_via_proxy=True,
    )


def _client(app) -> TestClient:
    return TestClient(
        app,
        client=("127.0.0.1", 43120),
        base_url="https://localhost:3443",
        headers={
            "Origin": "https://localhost:3443",
            "X-OtakuNeko-Frontend-Proxy-Secret": _PROXY_SECRET,
            "X-Model-Credential": _MODEL_CREDENTIAL,
        },
    )


def _setup_owner(client: TestClient) -> str:
    response = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "Synthetic Owner"},
    )
    assert response.status_code == 201
    return response.cookies.get("otakuneko_session", "")


def _run_body(client_request_id: str, text: str) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "client_request_id": client_request_id,
        "input": {"text": text},
        "model": _MODEL_TARGET,
    }


def _wait_for_terminal(client: TestClient, session_id: str, run_id: str) -> dict[str, Any]:
    for _ in range(200):
        response = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        assert response.status_code == 200
        status = response.json()
        if status["status"] in _TERMINAL_STATUSES:
            return status
        time.sleep(0.01)
    raise AssertionError("run did not reach a terminal status")


def _final_turn(text: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=text),
        ),
        finish_reason=FinishReason.STOP,
    )


def _invoke_turn(
    proposal_id: str,
    capability_id: str,
    action_id: str,
    arguments: dict[str, Any],
    *,
    capability_version: str = "1.0.0",
) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(
                ToolProposal(
                    proposal_id=proposal_id,
                    capability_id=capability_id,
                    capability_version=capability_version,
                    action_id=action_id,
                    arguments=arguments,
                ),
            ),
        ),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )


def _sse_events(response) -> list[dict[str, Any]]:
    return [
        json.loads(line[len("data: ") :])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


_PUBLIC_TOOL_EVENT_FIELDS = frozenset(
    {
        "schema_version",
        "event_id",
        "run_id",
        "sequence",
        "occurred_at",
        "event_type",
        "payload_type",
        "durability",
        "step_id",
        "model_call_id",
        "invocation_id",
        "causation_id",
        "correlation_id",
        "payload",
    }
)
_PUBLIC_TOOL_PAYLOAD_FIELDS = {
    "tool.intent": frozenset({"invocation_id", "capability_id", "action_id"}),
    "tool.completed": frozenset(
        {
            "invocation_id",
            "status",
            "latency_ms",
            "output_digest",
            "capability_id",
            "action_id",
            "error_category",
            "error_code",
        }
    ),
}
_FORBIDDEN_PUBLIC_BUSINESS_KEYS = frozenset(
    {
        "subject_id",
        "subject",
        "subject_title",
        "endpoint",
        "params",
        "arguments",
        "args",
        "result",
        "results",
        "data",
        "title",
        "summary",
        "description",
        "content",
        "output",
        "query",
    }
)
# These two metadata fields are runtime counters/metrics, so the integer 253
# can legitimately appear as their whole value. Everywhere else it is the
# business subject id and must not leak into public tool events.
_NUMERIC_METADATA_FIELDS_ALLOWING_253 = frozenset({"sequence", "latency_ms"})


def _assert_no_business_data_in_public_tool_events(events: list[dict[str, Any]]) -> None:
    serialized = json.dumps(events, ensure_ascii=False)
    assert "Cowboy Bebop" not in serialized
    assert "Bounty hunters" not in serialized
    assert "soundtrack" not in serialized
    assert '"endpoint"' not in serialized

    def _walk(value: Any, *, field: str | None = None) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                assert key not in _FORBIDDEN_PUBLIC_BUSINESS_KEYS, (
                    f"public tool event leaked business field {key!r}"
                )
                if key in _NUMERIC_METADATA_FIELDS_ALLOWING_253:
                    assert type(item) is int, f"metadata field {key!r} must be an integer"
                _walk(item, field=key)
        elif isinstance(value, list):
            for item in value:
                _walk(item)
        elif value == "253" or (
            type(value) in (int, float)
            and value == 253
            and field not in _NUMERIC_METADATA_FIELDS_ALLOWING_253
        ):
            raise AssertionError(f"public tool event leaked sensitive subject id 253 in {field!r}")

    for event in events:
        assert isinstance(event, dict)
        assert set(event) <= _PUBLIC_TOOL_EVENT_FIELDS
        event_type = event.get("event_type")
        allowed_payload_fields = _PUBLIC_TOOL_PAYLOAD_FIELDS.get(str(event_type))
        assert allowed_payload_fields is not None
        payload = event.get("payload")
        assert isinstance(payload, dict)
        assert set(payload) <= allowed_payload_fields
        _walk(event)


def test_browser_agent_profile_and_context_cover_bangumi_tools(tmp_path: Path) -> None:
    model = ScriptedModel(
        provider_id="browser-bangumi-limits",
        model_id="fixture-model",
        capabilities=fake_model_capabilities(),
        turns=(_final_turn("unused"),),
    )
    composition = build_browser_agent(
        _agent_config(tmp_path),
        model=model,
    )
    assert composition is not None
    try:
        assert (
            frozenset(
                {
                    CONVERSATION_SEARCH_CAPABILITY_ID,
                    SESSION_EXPAND_CAPABILITY_ID,
                    TOOL_RESULT_READ_CAPABILITY_ID,
                    CLOCK_CAPABILITY_ID,
                    USER_TIMEZONE_CAPABILITY_ID,
                    "ask_user",
                    PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
                    PERSONAL_MEMORY_SEARCH_CAPABILITY_ID,
                    PERSONAL_MEMORY_EXPAND_CAPABILITY_ID,
                }
            )
            == BROWSER_AGENT_CAPABILITIES
        )
        assert (
            frozenset(
                {
                    "session:read",
                    "session:ask_user",
                    "personal.memory.read",
                    "personal.memory.search",
                    "personal.memory.write",
                }
            )
            == BROWSER_AGENT_SCOPES
        )

        profile = composition.sessions._profile_registry.resolve_current(  # type: ignore[union-attr]
            BROWSER_AGENT_PROFILE_ID
        )
        assert profile.capability_allowlist == BROWSER_AGENT_CAPABILITIES
        assert profile.required_capabilities == frozenset()
        assert profile.budget_limit is not None
        assert (
            profile.budget_limit.max_model_calls,
            profile.budget_limit.max_tool_calls,
            profile.budget_limit.max_steps,
        ) == (None, None, None)
        assert profile.budget_limit.schema_version == "3.0"
        assert profile.context_policy.max_history_messages == 0
        composed_capability_ids = {
            entry.capability_id
            for entry in composition.tools.catalog.entries  # type: ignore[attr-defined]
        }
        for capability_id in (
            CONVERSATION_SEARCH_CAPABILITY_ID,
            CLOCK_CAPABILITY_ID,
            USER_TIMEZONE_CAPABILITY_ID,
        ):
            assert capability_id in composed_capability_ids
            assert capability_id not in profile.system_instruction
        assert BANGUMI_API_CAPABILITY_ID not in composed_capability_ids
        assert BANGUMI_REVIEWS_CAPABILITY_ID not in composed_capability_ids

        bangumi_config = replace(
            _agent_config(tmp_path),
            mcp_bangumi_url="http://127.0.0.1:43121/mcp",
            mcp_internal_secret=_MCP_INTERNAL_SECRET,
        )
        bangumi_grants, _ = browser_agent_tool_grants(bangumi_config)
        assert {BANGUMI_API_CAPABILITY_ID, BANGUMI_REVIEWS_CAPABILITY_ID} <= bangumi_grants
        assert not {"bangumi.search", "bangumi.detail"} & bangumi_grants

        runtime = composition.sessions._runtime  # type: ignore[attr-defined]
        builder = runtime._context_builder  # type: ignore[attr-defined]
        assert builder.model_context_limit == 1_048_576
        assert builder.reserved_output_tokens == 65_536
        with use_model_target(
            ModelTarget(
                "https://provider.example/v1",
                "fixture-model",
                max_context_tokens=131_072,
            )
        ):
            declared = runtime._active_context_builder()  # type: ignore[attr-defined]
        assert declared.model_context_limit == 131_072
        assert declared.reserved_output_tokens == 32_768
        with use_model_target(
            ModelTarget(
                "https://provider.example/v1",
                "fixture-model",
                max_context_tokens=524_288,
            )
        ):
            large_declared = runtime._active_context_builder()  # type: ignore[attr-defined]
        assert large_declared.model_context_limit == 524_288
        assert large_declared.reserved_output_tokens == 65_536
        with use_model_target(
            ModelTarget(
                "https://provider.example/v1",
                "fixture-model",
                max_context_tokens=131_072,
                max_output_tokens=32_768,
            )
        ):
            with_output = runtime._active_context_builder()  # type: ignore[attr-defined]
        assert with_output.model_context_limit == 131_072
        assert with_output.reserved_output_tokens == 32_768
        with use_model_target(
            ModelTarget(
                "https://provider.example/v1",
                "fixture-model",
                max_output_tokens=8_192,
            )
        ):
            output_only = runtime._active_context_builder()  # type: ignore[attr-defined]
        assert output_only.model_context_limit == 1_048_576
        assert output_only.reserved_output_tokens == 8_192
        with use_model_target(ModelTarget("https://provider.example/v1", "fixture-model")):
            assert runtime._active_context_builder() is builder  # type: ignore[attr-defined]
        assert builder.system_instruction == profile.system_instruction
        runtime_budget = runtime._budget_template  # type: ignore[attr-defined]
        assert (
            runtime_budget.max_model_calls,
            runtime_budget.max_tool_calls,
            runtime_budget.max_steps,
        ) == (None, None, None)
        assert runtime_budget.schema_version == "3.0"
    finally:
        composition.close()


def test_browser_agent_runs_bangumi_api_and_reviews_tool_end_to_end(
    tmp_path: Path,
) -> None:
    port = _free_port()
    mcp_url = f"http://127.0.0.1:{port}/mcp"
    reads = _FakeBangumiReads()
    mcp_server, mcp_thread = _start_bangumi_mcp(mcp_url, reads)
    config = replace(
        _agent_config(tmp_path),
        mcp_bangumi_url=mcp_url,
        mcp_internal_secret=_MCP_INTERNAL_SECRET,
    )
    model = ScriptedModel(
        provider_id="browser-bangumi-tools",
        model_id="fixture-model",
        capabilities=fake_model_capabilities(),
        turns=(
            _invoke_turn(
                "bangumi-api-proposal",
                BANGUMI_API_CAPABILITY_ID,
                "call",
                {"endpoint": "get_subject", "params": {"subject_id": 253}},
            ),
            _invoke_turn(
                "bangumi-reviews-proposal",
                BANGUMI_REVIEWS_CAPABILITY_ID,
                "fetch",
                {"subject_id": 253, "section": "comments", "page": 1, "limit": 3},
                capability_version="1.1.0",
            ),
            _final_turn("Cowboy Bebop is a timeless space western."),
        ),
    )
    try:
        app = create_app(config=config, agent_model=model)

        with _client(app) as client:
            _setup_owner(client)
            session_response = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "bangumi-tools-session"},
                json={},
            )
            assert session_response.status_code == 201
            session_id = session_response.json()["session_id"]

            run_response = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": "bangumi-tools-run"},
                json=_run_body(
                    "bangumi-tools-run",
                    "Summarize Bangumi subject 253 using the catalog tools.",
                ),
            )
            assert run_response.status_code == 202
            run_id = run_response.json()["run_id"]
            status = _wait_for_terminal(client, session_id, run_id)
            assert status["status"] == "succeeded"
            assert status["final_answer"] == "Cowboy Bebop is a timeless space western."

            declared_tools = {
                definition.capability_id for definition in model.requests[0].tool_definitions
            }
            assert {BANGUMI_API_CAPABILITY_ID, BANGUMI_REVIEWS_CAPABILITY_ID} <= declared_tools
            assert not {"bangumi.search", "bangumi.detail"} & declared_tools

            # Both model calls that follow tool results must see the tool Observations.
            assert len(model.requests) == 3
            first_observations = [
                message
                for message in model.requests[1].messages
                if message.source.kind is SourceKind.TOOL_RESULT
            ]
            second_observations = [
                message
                for message in model.requests[2].messages
                if message.source.kind is SourceKind.TOOL_RESULT
            ]
            assert len(first_observations) == 1
            assert "Cowboy Bebop" in first_observations[0].content
            assert {message.content for message in second_observations} == {
                first_observations[0].content,
                second_observations[1].content,
            }
            assert "soundtrack" in second_observations[1].content
            assert "<div" not in "".join(message.content for message in second_observations)

            events_response = client.get(
                f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/events?after=0",
                headers={"Accept": "text/event-stream"},
            )
            assert events_response.status_code == 200
            assert events_response.headers["content-type"].startswith("text/event-stream")
            events = _sse_events(events_response)
            tool_events = [event for event in events if event["event_type"].startswith("tool.")]
            intents = [
                event for event in tool_events if event["event_type"] == EventType.TOOL_INTENT.value
            ]
            completed = [
                event
                for event in tool_events
                if event["event_type"] == EventType.TOOL_COMPLETED.value
            ]
            assert [event["payload"]["capability_id"] for event in intents] == [
                BANGUMI_API_CAPABILITY_ID,
                BANGUMI_REVIEWS_CAPABILITY_ID,
            ]
            assert [event["payload"]["action_id"] for event in intents] == ["call", "fetch"]
            assert [event["payload"]["capability_id"] for event in completed] == [
                BANGUMI_API_CAPABILITY_ID,
                BANGUMI_REVIEWS_CAPABILITY_ID,
            ]
            for intent in intents:
                assert set(intent["payload"]) == {"invocation_id", "capability_id", "action_id"}
            for event in completed:
                assert event["payload"]["status"] == ToolStatus.SUCCEEDED.value
                assert set(event["payload"]) >= {
                    "invocation_id",
                    "status",
                    "latency_ms",
                    "output_digest",
                    "capability_id",
                    "action_id",
                }
            assert tool_events.index(intents[0]) < tool_events.index(completed[0])
            assert tool_events.index(intents[1]) < tool_events.index(completed[1])

            # Public tool events must not carry tool arguments or returned business data.
            public_tool_events = json.dumps([*intents, *completed])
            assert "Cowboy Bebop" not in public_tool_events
            assert "Bounty hunters" not in public_tool_events
            assert "soundtrack" not in public_tool_events
            assert '"endpoint"' not in public_tool_events
            _assert_no_business_data_in_public_tool_events([*intents, *completed])

            transcript = client.get(f"/api/v2/agent/sessions/{session_id}/transcript")
            assert transcript.status_code == 200
            entries = transcript.json()["entries"]
            assert [entry["role"] for entry in entries] == ["user", "assistant"]
            assert entries[-1]["content"] == "Cowboy Bebop is a timeless space western."

        assert reads.api_calls == [("get_subject", {"subject_id": 253})]
        assert reads.review_calls == [
            {
                "subject_id": 253,
                "section": "comments",
                "page": 1,
                "limit": 3,
                "interest_type": "all",
            }
        ]
    finally:
        mcp_server.should_exit = True
        mcp_thread.join(timeout=10)
        assert not mcp_thread.is_alive(), "Bangumi MCP server failed to stop"


def test_existing_run_rechecks_bangumi_mcp_enablement_before_each_call(
    tmp_path: Path,
) -> None:
    port = _free_port()
    mcp_url = f"http://127.0.0.1:{port}/mcp"
    reads = _FakeBangumiReads(block_first_api=True)
    mcp_server, mcp_thread = _start_bangumi_mcp(mcp_url, reads)
    config = replace(
        _agent_config(tmp_path),
        mcp_bangumi_url=mcp_url,
        mcp_internal_secret=_MCP_INTERNAL_SECRET,
    )
    model = ScriptedModel(
        provider_id="browser-bangumi-live-toggle",
        model_id="fixture-model",
        capabilities=fake_model_capabilities(),
        turns=(
            _invoke_turn(
                "first-bangumi-call",
                BANGUMI_API_CAPABILITY_ID,
                "call",
                {"endpoint": "get_subject", "params": {"subject_id": 253}},
            ),
            _invoke_turn(
                "second-bangumi-call",
                BANGUMI_REVIEWS_CAPABILITY_ID,
                "fetch",
                {"subject_id": 253, "section": "comments", "page": 1, "limit": 3},
                capability_version="1.1.0",
            ),
            _final_turn("The run observed a disabled Bangumi MCP."),
        ),
    )
    try:
        app = create_app(config=config, agent_model=model)
        with _client(app) as client:
            _setup_owner(client)
            session = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "bangumi-toggle-session"},
                json={},
            )
            assert session.status_code == 201, session.text
            session_id = session.json()["session_id"]
            run = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": "bangumi-toggle-run"},
                json=_run_body("bangumi-toggle-run", "Read one subject and its comments."),
            )
            assert run.status_code == 202, run.text
            run_id = run.json()["run_id"]

            assert reads.api_started.wait(timeout=10), "first MCP call did not reach fake server"
            disabled = client.patch(
                "/api/v2/mcp/servers/otakuneko-bangumi/agent",
                headers={"Idempotency-Key": "disable-bangumi-during-run"},
                json={"enabled": False},
            )
            assert disabled.status_code == 200, disabled.text
            reads.release_api.set()

            status = _wait_for_terminal(client, session_id, run_id)
            assert status["status"] == "succeeded"
            assert status["final_answer"] == "The run observed a disabled Bangumi MCP."
            assert len(reads.api_calls) == 1
            assert reads.review_calls == []
            observed_results = [
                message.content
                for request in model.requests
                for message in request.messages
                if message.source.kind is SourceKind.TOOL_RESULT
            ]
            assert any("tool_server_disabled" in result for result in observed_results)
    finally:
        reads.release_api.set()
        mcp_server.should_exit = True
        mcp_thread.join(timeout=10)
        assert not mcp_thread.is_alive(), "Bangumi MCP server failed to stop"


def test_browser_agent_budget_mode_maps_to_run_budget(tmp_path: Path) -> None:
    config = _agent_config(tmp_path)
    unbounded = _browser_run_budget(config)
    assert (
        unbounded.max_model_calls,
        unbounded.max_tool_calls,
        unbounded.max_steps,
    ) == (None, None, None)
    assert unbounded.schema_version == "3.0"

    bounded = _browser_run_budget(replace(config, agent_budget_mode="bounded"))
    assert (
        bounded.max_model_calls,
        bounded.max_tool_calls,
        bounded.max_steps,
    ) == (12, 20, 24)


def _synthetic_public_tool_event(
    event_type: str,
    payload: dict[str, Any],
    **overrides: Any,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "schema_version": "1.0",
        "event_id": "model-0123456789abcdef0123456789abcdef:result:0:1",
        "run_id": "run-0123456789abcdef0123456789abcdef",
        "sequence": 5,
        "occurred_at": "2026-12-19T12:44:36.237717Z",
        "event_type": event_type,
        "payload_type": "ToolIntent" if event_type == "tool.intent" else "ToolCompleted",
        "durability": "durable_fact",
        "step_id": "stream-step-0123456789abcdef",
        "model_call_id": "model-0123456789abcdef0123456789abcdef",
        "invocation_id": "stream-inv-0123456789abcdef",
        "causation_id": None,
        "correlation_id": "trace-0123456789abcdef",
        "payload": payload,
    }
    event.update(overrides)
    return event


def test_public_tool_events_allow_253_inside_unrelated_metadata() -> None:
    intent_invocation = (
        "stream-inv-f1d34cc1e843edfd8697f4270708fed751b1161220c2e1e9b702615b34825345"
    )
    completed_invocation = (
        "stream-inv-f1d34cc1e843edfd8697f4270708fed751b1161220c2e1e9b702615b34837914"
    )
    events = [
        _synthetic_public_tool_event(
            "tool.intent",
            {
                "invocation_id": intent_invocation,
                "capability_id": "bangumi.api",
                "action_id": "call",
            },
            event_id="model-d67253e143ea47c8a96b9dd34379a83c:intent-event:0",
            model_call_id="model-d67253e143ea47c8a96b9dd34379a83c",
            invocation_id=intent_invocation,
            occurred_at="2026-12-19T13:13:41.425310Z",
            sequence=253,
        ),
        _synthetic_public_tool_event(
            "tool.completed",
            {
                "invocation_id": completed_invocation,
                "status": "succeeded",
                "latency_ms": 253,
                "output_digest": (
                    "sha256:1859811ba2ef68fa18af4940823fa2859a3b46a61b4cf328f8a7a7fc5e717253"
                ),
                "capability_id": "bangumi.api",
                "action_id": "call",
            },
            occurred_at="2026-12-19T13:13:41.425310Z",
        ),
    ]
    _assert_no_business_data_in_public_tool_events(events)


def test_public_tool_events_reject_business_fields_and_values() -> None:
    intent_payload = {
        "invocation_id": "stream-inv-0123456789abcdef",
        "capability_id": "bangumi.api",
        "action_id": "call",
    }
    completed_payload = {
        "invocation_id": "stream-inv-0123456789abcdef",
        "status": "succeeded",
        "latency_ms": 35,
        "output_digest": "sha256:0123456789abcdef",
        "capability_id": "bangumi.api",
        "action_id": "call",
    }
    leaked_events = [
        _synthetic_public_tool_event(
            "tool.intent", {**intent_payload, "arguments": {"subject_id": 253}}
        ),
        _synthetic_public_tool_event("tool.intent", {**intent_payload, "subject_id": 253}),
        _synthetic_public_tool_event("tool.completed", {**completed_payload, "subject_id": 253}),
        _synthetic_public_tool_event(
            "tool.completed", {**completed_payload, "title": "Cowboy Bebop"}
        ),
        _synthetic_public_tool_event(
            "tool.completed", {**completed_payload, "summary": "Bounty hunters"}
        ),
        _synthetic_public_tool_event(
            "tool.completed", {**completed_payload, "output_digest": "soundtrack"}
        ),
        _synthetic_public_tool_event(
            "tool.completed", {**completed_payload, "output_digest": "Cowboy Bebop"}
        ),
        _synthetic_public_tool_event(
            "tool.completed", {**completed_payload, "output_digest": "Bounty hunters"}
        ),
        _synthetic_public_tool_event(
            "tool.completed", {**completed_payload, "endpoint": "get_subject"}
        ),
        _synthetic_public_tool_event(
            "tool.completed", {**completed_payload, "web_facts": {"subject_id": 253}}
        ),
        _synthetic_public_tool_event("tool.completed", completed_payload, subject_id=253),
        _synthetic_public_tool_event(
            "tool.completed", {**completed_payload, "output_digest": "253"}
        ),
        _synthetic_public_tool_event("tool.completed", {**completed_payload, "output_digest": 253}),
        _synthetic_public_tool_event(
            "tool.completed", {**completed_payload, "output_digest": [253]}
        ),
        _synthetic_public_tool_event(
            "tool.completed", {**completed_payload, "capability_id": "253"}
        ),
        _synthetic_public_tool_event("tool.completed", {**completed_payload, "error_code": "253"}),
        _synthetic_public_tool_event("tool.completed", {**completed_payload, "latency_ms": [253]}),
        _synthetic_public_tool_event(
            "tool.completed", {**completed_payload, "latency_ms": {"latency_ms": 253}}
        ),
        _synthetic_public_tool_event("tool.completed", {**completed_payload, "latency_ms": "253"}),
        _synthetic_public_tool_event("tool.completed", completed_payload, event_id="253"),
        _synthetic_public_tool_event("tool.completed", completed_payload, occurred_at=253),
        _synthetic_public_tool_event("tool.completed", completed_payload, sequence=[253]),
    ]
    for event in leaked_events:
        with pytest.raises(AssertionError):
            _assert_no_business_data_in_public_tool_events([event])
