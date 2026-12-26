"""Offline v1 tests for the browser Agent's read-only conversation search tool."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _config
from tests.harness.batch02_support import make_runtime
from tests.harness.support import make_context, make_invocation

from harness_adapters.conversation_search import (
    CONVERSATION_SEARCH_CAPABILITY_ID,
    ConversationSearchAdapter,
    conversation_search_definition,
)
from harness_adapters.fakes.models import (
    FakeModelB,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.host_time import CLOCK_CAPABILITY_ID, USER_TIMEZONE_CAPABILITY_ID
from harness_adapters.personal_memory import (
    PERSONAL_MEMORY_EXPAND_CAPABILITY_ID,
    PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
    PERSONAL_MEMORY_SEARCH_CAPABILITY_ID,
)
from harness_application.sessions.service import SessionService
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.artifacts import (
    SESSION_EXPAND_CAPABILITY_ID,
    TOOL_RESULT_READ_CAPABILITY_ID,
)
from harness_core.contracts.codec import to_jsonable
from harness_core.contracts.context import MessageRole, SourceKind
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
from harness_core.policy.authorization import ToolPolicy
from harness_core.tools.executor import ToolExecutor, ToolRejection
from harness_core.tools.registry import StaticCapabilityRegistry
from otakuneko_backend.http_api import create_app
from otakuneko_backend.settings_tool_bridge import (
    EDIT_SETTINGS_CAPABILITY_ID,
    OPEN_SETTINGS_CAPABILITY_ID,
)

_PROXY_SECRET = "synthetic-frontend-proxy-secret-with-32-bytes"
_MODEL_CREDENTIAL = "SYNTHETIC_BROWSER_TOOL_TEST_CREDENTIAL"
_MODEL_TARGET = {"name": "fixture-model", "endpoint": "https://provider.example/v1"}
_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timed_out"})


class _DeferredAdapterPort:
    def __init__(self) -> None:
        self.adapter: ConversationSearchAdapter | None = None

    async def invoke(self, invocation, context):  # type: ignore[no-untyped-def]
        if self.adapter is None:
            raise AssertionError("conversation search adapter was not connected")
        return await self.adapter.invoke(invocation, context)


def _agent_config(tmp_path: Path):
    return replace(
        _config(tmp_path / "business.sqlite3"),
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


async def _offline_model_probe(_target: Any, _credential: str) -> None:
    return None


def _authorize_background_model(client: TestClient) -> None:
    response = client.post(
        "/api/v2/agent/background-model/authorization",
        json={
            "schema_version": "1.0",
            "model": _MODEL_TARGET,
            "reasoning": "auto",
        },
    )
    assert response.status_code == 200, response.text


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
    last_status: dict[str, Any] = {}
    for _ in range(2000):
        response = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        assert response.status_code == 200
        status = response.json()
        last_status = status
        if status["status"] in _TERMINAL_STATUSES:
            return status
        time.sleep(0.01)
    raise AssertionError(f"run did not reach a terminal status: {last_status}")


def _final_turn(text: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=text),
        ),
        finish_reason=FinishReason.STOP,
    )


def _proposal_turn(proposal: ToolProposal) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )


def _search_proposal(query: str) -> ToolProposal:
    return ToolProposal(
        proposal_id="conversation-search-proposal",
        capability_id=CONVERSATION_SEARCH_CAPABILITY_ID,
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": query, "limit": 1},
    )


def _owner_context(*, scopes: frozenset[str], session_id: str, run_id: str):
    return make_context(
        principal_id="owner",
        tenant_id="tenant-1",
        session_id=session_id,
        run_id=run_id,
        scopes=scopes,
        capability_allowlist=(CONVERSATION_SEARCH_CAPABILITY_ID,),
    )


def test_browser_agent_runs_conversation_search_tool_end_to_end(tmp_path: Path) -> None:
    model = ScriptedModel(
        provider_id="browser-tools-test",
        model_id="fixture-model",
        turns=(
            _final_turn("Noted."),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.INVOKE,
                    proposals=(_search_proposal("two chapters"),),
                ),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            _final_turn("You planned to read two chapters this week."),
        ),
        capabilities=fake_model_capabilities(),
    )
    app = create_app(config=_agent_config(tmp_path), agent_model=model)
    with _client(app) as client:
        assert _setup_owner(client)
        learning_settings = client.get("/api/v2/personal/learning-settings")
        assert learning_settings.status_code == 200
        assert learning_settings.json()["background_runtime"] == {
            "available": True,
            "reason_code": None,
            "model_authorized": False,
            "last_consumed_at": None,
            "pending_evidence_count": 0,
        }
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "tools-session-1"},
            json={},
        )
        assert created.status_code == 201
        session_id = created.json()["session_id"]

        first = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "tools-run-1"},
            json=_run_body(
                "tools-run-1",
                "My reading plan for this week is two chapters of the current book.",
            ),
        )
        assert first.status_code == 202
        first_run_id = first.json()["run_id"]
        first_status = _wait_for_terminal(client, session_id, first_run_id)
        assert first_status["status"] == "succeeded"

        second = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "tools-run-2"},
            json=_run_body("tools-run-2", "What did I say about my reading plan?"),
        )
        assert second.status_code == 202
        second_run_id = second.json()["run_id"]
        second_status = _wait_for_terminal(client, session_id, second_run_id)
        assert second_status["status"] == "succeeded"
        assert second_status["final_answer"] == "You planned to read two chapters this week."

        # The second model call of the second Run must see the tool Observation.
        assert len(model.requests) == 3
        tool_definitions = model.requests[1].tool_definitions
        visible_capability_ids = {definition.capability_id for definition in tool_definitions}
        assert visible_capability_ids == {
            CONVERSATION_SEARCH_CAPABILITY_ID,
            SESSION_EXPAND_CAPABILITY_ID,
            TOOL_RESULT_READ_CAPABILITY_ID,
            CLOCK_CAPABILITY_ID,
            USER_TIMEZONE_CAPABILITY_ID,
            PERSONAL_MEMORY_SEARCH_CAPABILITY_ID,
            PERSONAL_MEMORY_EXPAND_CAPABILITY_ID,
            PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
            OPEN_SETTINGS_CAPABILITY_ID,
            "ask_user",
        }
        assert EDIT_SETTINGS_CAPABILITY_ID not in visible_capability_ids
        assert len(tool_definitions) == 10
        tool_messages = [
            message
            for message in model.requests[2].messages
            if message.source.kind is SourceKind.TOOL_RESULT
        ]
        assert len(tool_messages) == 1
        tool_result_content = tool_messages[0].content
        assert "two chapters" in tool_result_content
        assert f"{first_run_id}:user" in tool_result_content

        events_response = client.get(
            f"/api/v2/agent/sessions/{session_id}/runs/{second_run_id}/events?after=0",
            headers={"Accept": "text/event-stream"},
        )
        assert events_response.status_code == 200
        assert events_response.headers["content-type"].startswith("text/event-stream")
        events = [
            json.loads(line[len("data: ") :])
            for line in events_response.text.splitlines()
            if line.startswith("data: ")
        ]
        tool_events = [event for event in events if event["event_type"].startswith("tool.")]
        intent = next(
            event for event in tool_events if event["event_type"] == EventType.TOOL_INTENT.value
        )
        completed = next(
            event for event in tool_events if event["event_type"] == EventType.TOOL_COMPLETED.value
        )
        assert tool_events.index(intent) < tool_events.index(completed)
        assert set(intent["payload"]) == {"invocation_id", "capability_id", "action_id"}
        assert intent["payload"]["capability_id"] == CONVERSATION_SEARCH_CAPABILITY_ID
        assert intent["payload"]["action_id"] == "search"
        assert completed["payload"]["invocation_id"] == intent["payload"]["invocation_id"]
        assert completed["payload"]["status"] == ToolStatus.SUCCEEDED.value
        assert completed["payload"]["capability_id"] == CONVERSATION_SEARCH_CAPABILITY_ID
        assert completed["payload"]["action_id"] == "search"
        assert set(completed["payload"]) >= {
            "invocation_id",
            "status",
            "latency_ms",
            "output_digest",
        }
        # Public tool events must not carry tool arguments or the result body.
        public_tool_events = json.dumps([intent, completed])
        assert "two chapters" not in public_tool_events
        assert "current book" not in public_tool_events

        transcript = client.get(f"/api/v2/agent/sessions/{session_id}/transcript")
        assert transcript.status_code == 200
        entries = transcript.json()["entries"]
        assert [entry["role"] for entry in entries] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]
        assert entries[-1]["content"] == "You planned to read two chapters this week."


def test_settings_patch_starts_incremental_task_without_page_polling(tmp_path: Path) -> None:
    model = ScriptedModel(
        provider_id="incremental-http-test",
        model_id="fixture-model",
        turns=(_final_turn("Recorded."),),
        capabilities=fake_model_capabilities(),
        per_run=True,
    )
    app = create_app(
        config=_agent_config(tmp_path),
        agent_model=model,
        agent_model_probe=_offline_model_probe,
        agent_model_tool_probe=_offline_model_probe,
    )
    with _client(app) as client:
        assert _setup_owner(client)
        _authorize_background_model(client)
        settings = client.get("/api/v2/personal/learning-settings")
        assert settings.status_code == 200
        enabled = client.patch(
            "/api/v2/personal/learning-settings",
            headers={"Idempotency-Key": "enable-incremental-http"},
            json={
                "expected_version": settings.json()["settings"]["version"],
                "changes": {"incremental_enabled": True},
                "informed": True,
            },
        )
        assert enabled.status_code == 200, enabled.text

        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "incremental-http-session"},
            json={},
        )
        assert created.status_code == 201, created.text
        session_id = created.json()["session_id"]
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "incremental-http-run"},
            json=_run_body("incremental-http-run", "I prefer concise answers."),
        )
        assert accepted.status_code == 202, accepted.text
        run_id = accepted.json()["run_id"]
        assert _wait_for_terminal(client, session_id, run_id)["status"] == "succeeded"

        deadline = time.monotonic() + 8
        task: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            tasks = client.get("/api/v2/personal/analysis-tasks")
            assert tasks.status_code == 200, tasks.text
            for summary in tasks.json()["items"]:
                detail = client.get(f"/api/v2/personal/analysis-tasks/{summary['task_id']}")
                assert detail.status_code == 200, detail.text
                task = detail.json()["task"]
                if task["status"] in {"succeeded", "failed", "cancelled"}:
                    break
            if task is not None and task["status"] == "succeeded":
                break
            time.sleep(0.02)

        learning_repository = app.state.backend_services.personal_learning
        with learning_repository.database.transaction() as executor:
            progress_rows = executor.execute(
                "SELECT event_id,evidence_status,analysis_status FROM "
                "personal_source_event_progress"
            ).fetchall()
            cursors = executor.execute(
                "SELECT last_outbox_sequence,last_subject_sequence FROM "
                "personal_source_event_cursors"
            ).fetchall()
            evidence_rows = executor.execute(
                "SELECT evidence_id,valid_status FROM personal_evidence"
            ).fetchall()
            settings_rows = executor.execute(
                "SELECT incremental_enabled,dreaming_enabled FROM personal_learning_settings"
            ).fetchall()
        outbox_events = app.state.agent_composition.transcript.list_outbox_events(
            after_sequence=0,
            limit=10,
            tenant_id=client.get("/api/v2/me").json()["tenant_id"],
            subject_ref=client.get("/api/v2/me").json()["user_id"],
        )
        subject_candidates = learning_repository.list_enabled_subjects()
        assert task is not None, (
            "the lifespan coordinator did not create an AnalysisTask; "
            f"progress={progress_rows!r}, cursors={[tuple(row) for row in cursors]!r}, "
            f"evidence={evidence_rows!r}, settings={[tuple(row) for row in settings_rows]!r}, "
            f"outbox={outbox_events!r}, candidates={subject_candidates!r}"
        )
        assert task["trigger_source"] == "event"
        assert task["status"] == "succeeded", (
            f"result_ref={task['result_ref']!r}; model_requests={len(model.requests)}"
        )
        assert task["memory_written"] is False
        assert task["learning_memory"] is None
        assert len(model.requests) >= 2


def test_incremental_task_commits_memory_and_next_session_reads_it(tmp_path: Path) -> None:
    proposal = ToolProposal(
        proposal_id="background-personal-memory-proposal",
        capability_id=PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
        capability_version="1.0.0",
        action_id="propose",
        arguments={
            "operation": "create",
            "memory_id": "preference_response_style",
            "type_id": "preference",
            "type_version": 1,
            "payload": {"topic": "response style", "preference": "concise answers"},
            "source_refs": ["model-forged-source"],
            "evidence_refs": ["model-forged-evidence"],
            "applicability": {},
            "expected_version": 0,
        },
    )
    model = ScriptedModel(
        provider_id="incremental-memory-http-test",
        model_id="fixture-model",
        turns=(
            _final_turn("Recorded."),
            _proposal_turn(proposal),
            _final_turn("The preference was recorded."),
            _final_turn("You prefer concise answers."),
        ),
        capabilities=fake_model_capabilities(),
    )
    app = create_app(
        config=_agent_config(tmp_path),
        agent_model=model,
        agent_model_probe=_offline_model_probe,
        agent_model_tool_probe=_offline_model_probe,
    )
    with _client(app) as client:
        _setup_owner(client)
        _authorize_background_model(client)
        settings = client.get("/api/v2/personal/learning-settings").json()["settings"]
        enabled = client.patch(
            "/api/v2/personal/learning-settings",
            headers={"Idempotency-Key": "enable-incremental-memory-http"},
            json={
                "expected_version": settings["version"],
                "changes": {"incremental_enabled": True},
                "informed": True,
            },
        )
        assert enabled.status_code == 200, enabled.text

        source_session = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "incremental-memory-source-session"},
            json={},
        ).json()["session_id"]
        accepted = client.post(
            f"/api/v2/agent/sessions/{source_session}/runs",
            headers={"Idempotency-Key": "incremental-memory-source-run"},
            json=_run_body("incremental-memory-source-run", "I prefer concise answers."),
        )
        assert accepted.status_code == 202, accepted.text
        _wait_for_terminal(client, source_session, accepted.json()["run_id"])

        deadline = time.monotonic() + 8
        task: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            tasks = client.get("/api/v2/personal/analysis-tasks")
            assert tasks.status_code == 200, tasks.text
            for summary in tasks.json()["items"]:
                detail = client.get(f"/api/v2/personal/analysis-tasks/{summary['task_id']}")
                assert detail.status_code == 200, detail.text
                task = detail.json()["task"]
                if task["status"] in {"succeeded", "failed", "cancelled"}:
                    break
            if task is not None and task["status"] == "succeeded":
                break
            time.sleep(0.02)

        assert task is not None and task["status"] == "succeeded", task
        detail = client.get(f"/api/v2/personal/analysis-tasks/{task['task_id']}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["task"]["receipt_refs"]
        assert detail.json()["task"]["memory_written"] is True
        assert detail.json()["task"]["learning_memory"]["type_id"] == "preference"
        conclusion = detail.json()["task"]["run_conclusion"]
        assert conclusion is not None
        assert conclusion["run_id"] == detail.json()["task"]["linked_run_id"]
        assert conclusion["final_answer"] == "The preference was recorded."
        saved = client.get("/api/v2/personal/memories?type_id=preference")
        assert saved.status_code == 200, saved.text
        memories = saved.json()["items"]
        assert len(memories) == 1
        assert memories[0]["assertion_origin"] == "model_inference"
        assert memories[0]["payload"]["preference"] == "concise answers"
        learned = client.get("/api/v2/personal/learning-memories")
        assert learned.status_code == 200, learned.text
        learning_items = learned.json()["items"]
        assert len(learning_items) == 1
        assert (
            learning_items[0]["memory_id"] == detail.json()["task"]["learning_memory"]["memory_id"]
        )
        assert learning_items[0]["assertion_origin"] == "model_inference"

        reader_session = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "incremental-memory-reader-session"},
            json={},
        ).json()["session_id"]
        reader_run = client.post(
            f"/api/v2/agent/sessions/{reader_session}/runs",
            headers={"Idempotency-Key": "incremental-memory-reader-run"},
            json=_run_body("incremental-memory-reader-run", "How do I prefer answers?"),
        )
        assert reader_run.status_code == 202, reader_run.text
        _wait_for_terminal(client, reader_session, reader_run.json()["run_id"])
        model_input = "\n".join(message.content for message in model.requests[-1].messages)
        assert "concise answers" in model_input.lower()


def test_conversation_search_requires_session_read_scope() -> None:
    async def scenario() -> None:
        transcript = InMemoryTranscript()
        transcript.create_session("session-tools", owner_ref="owner", tenant_id="tenant-1")
        transcript.append(
            "session-tools",
            TranscriptEntry(
                entry_id="private-entry",
                run_id="prior-run",
                role=MessageRole.USER,
                content="the private cobalt-needle-42 reading plan",
            ),
        )
        port = _DeferredAdapterPort()
        runtime = make_runtime(
            model=FakeModelB(),
            definitions=(conversation_search_definition(),),
            tool=port,
        )
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )
        adapter = ConversationSearchAdapter(service)
        port.adapter = adapter
        unscoped = _owner_context(
            scopes=frozenset(),
            session_id="session-tools",
            run_id="unscoped-run",
        )

        rejected = await adapter.invoke(
            make_invocation(
                invocation_id="unscoped-search",
                run_id="unscoped-run",
                capability_id=CONVERSATION_SEARCH_CAPABILITY_ID,
                arguments={"query": "cobalt-needle-42", "limit": 1},
            ),
            unscoped,
        )
        assert rejected.status is ToolStatus.FAILED
        assert rejected.error_code == "permission_denied"
        assert "cobalt-needle-42" not in repr(rejected)

        executor = ToolExecutor(
            registry=StaticCapabilityRegistry((conversation_search_definition(),)),
            policy=ToolPolicy(),
            port=port,
        )
        rejection = executor.prepare(
            proposal=_search_proposal("cobalt-needle-42"),
            context=unscoped,
            invocation_id="missing-scope-invocation",
            step_id="missing-scope-step",
            model_call_id="missing-scope-model-call",
            idempotency_key="missing-scope-key",
        )
        assert isinstance(rejection, ToolRejection)
        assert rejection.reason_code == "missing_scope"

    asyncio.run(scenario())


def test_conversation_search_reads_only_the_current_session() -> None:
    async def scenario() -> None:
        transcript = InMemoryTranscript()
        transcript.create_session("session-alpha", owner_ref="owner", tenant_id="tenant-1")
        transcript.create_session("session-beta", owner_ref="owner", tenant_id="tenant-1")
        transcript.append(
            "session-alpha",
            TranscriptEntry(
                entry_id="alpha-entry",
                run_id="alpha-prior-run",
                role=MessageRole.USER,
                content="my shared-plan note is alpha-only two chapters",
            ),
        )
        transcript.append(
            "session-beta",
            TranscriptEntry(
                entry_id="beta-entry",
                run_id="beta-prior-run",
                role=MessageRole.USER,
                content="my shared-plan note is beta-only four chapters",
            ),
        )
        runtime = make_runtime(
            model=FakeModelB(),
            definitions=(conversation_search_definition(),),
        )
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )
        adapter = ConversationSearchAdapter(service)
        alpha = _owner_context(
            scopes=frozenset({"session:read"}),
            session_id="session-alpha",
            run_id="alpha-search-run",
        )
        result = await adapter.invoke(
            make_invocation(
                invocation_id="alpha-search",
                run_id="alpha-search-run",
                capability_id=CONVERSATION_SEARCH_CAPABILITY_ID,
                arguments={"query": "shared-plan", "limit": 10},
            ),
            alpha,
        )
        assert result.status is ToolStatus.SUCCEEDED
        assert result.output is not None
        results = result.output["results"]
        assert [item["entry_ref"] for item in results] == ["alpha-entry"]
        serialized = json.dumps(to_jsonable(result.output))
        assert "alpha-only" in serialized
        assert "beta-only" not in serialized

        definition = conversation_search_definition()
        assert set(definition.input_schema["properties"]) == {"query", "limit"}
        assert "session" not in definition.input_schema["properties"]
        cross_session = await adapter.invoke(
            make_invocation(
                invocation_id="cross-session-search",
                run_id="alpha-search-run",
                capability_id=CONVERSATION_SEARCH_CAPABILITY_ID,
                arguments={"query": "shared-plan", "limit": 10, "session_id": "session-beta"},
            ),
            alpha,
        )
        assert cross_session.status is ToolStatus.FAILED
        assert cross_session.error_code == "invalid_arguments"

    asyncio.run(scenario())
