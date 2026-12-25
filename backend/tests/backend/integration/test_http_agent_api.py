from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from starlette.exceptions import HTTPException
from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _config
from tests.harness.batch02_support import make_runtime
from tests.harness.integration.test_ask_user import _ASK_PROPOSAL, AskThenFinalModel
from tests.harness.integration.test_core_v2_early_dispatch import (
    _APPROVAL_REQUIRED_CAPABILITY,
    _ApprovalStreamFailureModel,
    _GatedReadTool,
    _identity,
    _service,
    _WriteTool,
)
from tests.harness.support import make_budget

from harness_adapters.fakes.models import fake_model_capabilities, fake_reasoning_capabilities
from harness_adapters.model.credentials import current_model_credential
from harness_adapters.model.targets import ModelTarget, current_model_target
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.reference_resolution import (
    ResolvedMediaReference,
    SessionReferenceResolver,
)
from harness_application.sessions.service import (
    SessionAccessDenied,
    SessionBusy,
    SessionRunView,
    SessionService,
)
from harness_application.sessions.titles import (
    SessionTitleService,
    TitleGenerationError,
    TitleGenerator,
    TitleRequest,
)
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.context import MessageRole
from harness_core.contracts.events import EventDurability, EventEnvelope
from harness_core.contracts.execution import RunRequest, RunStatus, UserInput
from harness_core.contracts.message_input import LocalMediaTarget
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamFact,
    ModelStreamFailed,
    ModelStreamOpened,
    ProviderCapabilities,
    UsageAvailability,
)
from harness_core.contracts.reasoning import ReasoningSelection
from harness_core.ports.admission import AdmissionPhase
from harness_core.tools.ask_user import ask_user_definition
from harness_host.model_probe import ModelProbeError
from otakuneko_backend.agent_http_api import _event_stream
from otakuneko_backend.http_api import create_app

_TEST_PROXY_SECRET = "synthetic-frontend-proxy-secret-with-32-bytes"
_TEST_MODEL_CREDENTIAL = "SYNTHETIC_AGENT_API_TEST_CREDENTIAL"
_TEST_MODEL_TARGET = {"name": "fixture-model", "endpoint": "https://provider.example/v1"}


def _secure_agent_config(database_path: Path):
    return replace(
        _config(database_path),
        public_origin="https://localhost:3443",
        frontend_proxy_secret=_TEST_PROXY_SECRET,
        allow_local_auth_via_proxy=True,
        agent_model_endpoints=(
            "https://provider.example/v1",
            "https://api.deepseek.com",
        ),
    )


def _client(app) -> TestClient:
    return TestClient(
        app,
        client=("127.0.0.1", 43120),
        base_url="https://localhost:3443",
        headers={
            "Origin": "https://localhost:3443",
            "X-OtakuNeko-Frontend-Proxy-Secret": _TEST_PROXY_SECRET,
            "X-Model-Credential": _TEST_MODEL_CREDENTIAL,
        },
    )


class _BlockingFinalModel:
    capabilities = fake_model_capabilities()

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()
        self.calls = 0

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("the scripted model should stream")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        self.calls += 1
        self.started.set()
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="browser-api-test",
            ordered_offset=0,
        )
        await asyncio.to_thread(self.release.wait)
        self.finished.set()
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="browser-api-test",
                model_id="scripted-v1",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="synthetic response",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
            ordered_offset=1,
        )


def test_browser_agent_api_accepts_run_and_reconnect_does_not_resubmit(tmp_path: Path) -> None:
    model = _BlockingFinalModel()
    harness: SessionService = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Owner"},
        )
        assert setup.status_code == 201
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "session-create-1"},
            json={},
        )
        assert created.status_code == 201
        session_id = created.json()["session_id"]
        repeated_session = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "session-create-1"},
            json={},
        )
        assert repeated_session.status_code == 201
        assert repeated_session.json()["session_id"] == session_id
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "browser-send-1"},
            json={
                "schema_version": "1.0",
                "client_request_id": "browser-send-1",
                "input": {"text": "synthetic hello"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert accepted.status_code == 202
        first_run = accepted.json()["run_id"]

        status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{first_run}")
        assert model.started.is_set()
        assert not model.finished.is_set()

        model.release.set()
        assert model.finished.wait(timeout=1)
        reconnect = client.get(
            f"/api/v2/agent/sessions/{session_id}/runs/{first_run}/events?after=0",
            headers={"Accept": "text/event-stream"},
        )
        repeated = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "browser-send-1"},
            json={
                "schema_version": "1.0",
                "client_request_id": "browser-send-1",
                "input": {"text": "synthetic hello"},
                "model": _TEST_MODEL_TARGET,
            },
        )

        assert status.status_code == 200
        assert reconnect.status_code == 200
        assert reconnect.headers["content-type"].startswith("text/event-stream")
        assert repeated.status_code == 202
        assert repeated.json()["run_id"] == first_run
        assert model.calls == 1
        completed = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{first_run}")
        assert completed.status_code == 200
        harness._transcript.append(
            session_id,
            TranscriptEntry(
                entry_id="legacy-run:user",
                run_id="legacy-run",
                role=MessageRole.USER,
                content="synthetic legacy transcript row",
            ),
        )
        transcript = client.get(f"/api/v2/agent/sessions/{session_id}/transcript")
        assert transcript.status_code == 200
        user_entry = next(
            entry for entry in transcript.json()["entries"] if entry["role"] == "user"
        )
        assert user_entry["client_request_id"] == "browser-send-1"
        legacy_entry = next(
            entry for entry in transcript.json()["entries"] if entry["run_id"] == "legacy-run"
        )
        assert legacy_entry["client_request_id"] is None
        assert all(
            entry.get("client_request_id") is None
            for entry in transcript.json()["entries"]
            if entry["role"] == "assistant"
        )
        foreign_session_transcript = client.get(
            "/api/v2/agent/sessions/another-users-session/transcript"
        )
        assert foreign_session_transcript.status_code == 404
        assert "client_request_id" not in foreign_session_transcript.text
        owner_ref, tenant_id = harness._transcript.owner(session_id)
        stranger = AuthenticatedIdentity(
            principal_id=f"other-{owner_ref}",
            principal_kind="user",
            tenant_id=tenant_id,
            roles=frozenset({"user"}),
            scopes=frozenset({"session:read"}),
            capability_allowlist=frozenset(),
            policy_version="test-policy",
        )
        with pytest.raises(SessionAccessDenied):
            asyncio.run(harness.get_client_request_id(stranger, session_id, first_run))
        command = {
            "schema_version": "1.0",
            "command_id": "resume-command-1",
            "expected_state_version": completed.json()["state_version"],
            "model": _TEST_MODEL_TARGET,
        }
        without_model = {key: value for key, value in command.items() if key != "model"} | {
            "command_id": "resume-missing-model"
        }
        malformed_resume_bodies = [
            {"schema_version": "1.0", "model": _TEST_MODEL_TARGET},
            without_model,
            {**command, "command_id": "resume-null", "expected_state_version": None},
            {**command, "command_id": "resume-true", "expected_state_version": True},
            {**command, "command_id": "resume-false", "expected_state_version": False},
            {**command, "command_id": "resume-zero", "expected_state_version": 0},
            {**command, "command_id": "resume-negative", "expected_state_version": -1},
            {**command, "command_id": "resume-null-model", "model": None},
            {
                **command,
                "command_id": "resume-extra-model-key",
                "model": {**_TEST_MODEL_TARGET, "api_key": "forged"},
            },
            {
                **command,
                "command_id": "resume-bad-name",
                "model": {"name": "bad name", "endpoint": "https://provider.example/v1"},
            },
            {
                **command,
                "command_id": "resume-http-target",
                "model": {"name": "fixture-model", "endpoint": "http://provider.example/v1"},
            },
            {
                **command,
                "command_id": "resume-query-target",
                "model": {
                    "name": "fixture-model",
                    "endpoint": "https://provider.example/v1?x=1",
                },
            },
        ]
        malformed_resume_responses = [
            client.post(
                f"/api/v2/agent/sessions/{session_id}/runs/{first_run}/resume",
                headers={"Idempotency-Key": body.get("command_id", "resume-missing-command")},
                json=body,
            )
            for body in malformed_resume_bodies
        ]
        resumed = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{first_run}/resume",
            headers={"Idempotency-Key": "resume-command-1"},
            json=command,
        )
        replayed_resume = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{first_run}/resume",
            headers={"Idempotency-Key": "resume-command-1"},
            json=command,
        )
        conflicting_resume = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{first_run}/resume",
            headers={"Idempotency-Key": "resume-command-1"},
            json={**command, "expected_state_version": command["expected_state_version"] + 1},
        )
        unknown_approval = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{first_run}/approvals/missing-approval",
            headers={"Idempotency-Key": "approve-command-unknown"},
            json={
                "schema_version": "1.0",
                "command_id": "approve-command-unknown",
                "expected_state_version": completed.json()["state_version"],
                "decision": "approve",
            },
        )
        assert resumed.status_code == 200, resumed.text
        assert [response.status_code for response in malformed_resume_responses] == [400] * len(
            malformed_resume_bodies
        )
        assert all(
            response.json() == {"error": {"code": "invalid_request"}}
            for response in malformed_resume_responses
        )
        assert replayed_resume.status_code == 200
        assert conflicting_resume.status_code == 409
        assert unknown_approval.status_code == 404
        assert model.calls == 1


def test_agent_api_requires_identity_and_auto_builds_the_browser_agent(tmp_path: Path) -> None:
    app = create_app(config=_secure_agent_config(tmp_path / "business.sqlite3"))
    with _client(app) as client:
        unauthenticated = client.get("/api/v2/agent/sessions")
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Owner"},
        )
        assert setup.status_code == 201
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "browser-auto-session"},
            json={},
        )

    assert unauthenticated.status_code == 401
    assert unauthenticated.json() == {"error": {"code": "unauthenticated"}}
    assert created.status_code == 201
    composition = app.state.agent_composition
    assert composition is not None
    assert composition.data_dir == tmp_path / "browser-agent"


def test_production_agent_identity_defaults_to_empty_capabilities(tmp_path: Path) -> None:
    service = _service(_BlockingFinalModel(), _GatedReadTool())
    observed: list[frozenset[str]] = []
    original = service.list_sessions

    async def capture_identity(identity, **kwargs):
        observed.append(identity.capability_allowlist)
        return await original(identity, **kwargs)

    service.list_sessions = capture_identity  # type: ignore[method-assign]
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=service,
    )
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Owner"},
        )
        assert setup.status_code == 201
        response = client.get("/api/v2/agent/sessions")

    assert response.status_code == 200
    assert observed == [frozenset()]


def test_fake_app_composition_injects_trusted_capability_and_http_cancel(tmp_path: Path) -> None:
    model = _BlockingFinalModel()
    service = _service(model, _GatedReadTool())
    observed: list[frozenset[str]] = []
    original_get_run_view = service.get_run_view

    async def capture_identity(identity, session_id, run_id):
        observed.append(identity.capability_allowlist)
        return await original_get_run_view(identity, session_id, run_id)

    service.get_run_view = capture_identity  # type: ignore[method-assign]
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=service,
        agent_writes_enabled=True,
        agent_capability_resolver=lambda context: frozenset({"synthetic:write"}),
    )
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Owner"},
        )
        assert setup.status_code == 201
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "cancel-session"},
            json={},
        )
        session_id = created.json()["session_id"]
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "cancel-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "cancel-run",
                "input": {"text": "cancel through HTTP"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert accepted.status_code == 202
        run_id = accepted.json()["run_id"]
        assert model.started.wait(timeout=1)
        status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        command_id = "cancel-command-once"
        cancelled = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/cancel",
            headers={"Idempotency-Key": command_id},
            json={
                "schema_version": "1.0",
                "command_id": command_id,
                "expected_state_version": status.json()["state_version"],
            },
        )
        model.release.set()

    assert cancelled.status_code in {200, 409}
    if cancelled.status_code == 200:
        assert cancelled.json()["run_id"] == run_id
    else:
        assert cancelled.json() == {"error": {"code": "conflict"}}
    assert observed
    assert all(capability == frozenset({"synthetic:write"}) for capability in observed)


def test_fake_app_http_approval_uses_runtime_approval_gate(tmp_path: Path) -> None:
    class GatedApprovalModel(_ApprovalStreamFailureModel):
        def __init__(self) -> None:
            self.release = threading.Event()

        async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
            async for fact in super().stream_control(request):
                if isinstance(fact, ModelStreamFailed):
                    await asyncio.to_thread(self.release.wait, 2)
                yield fact

    capability = replace(_APPROVAL_REQUIRED_CAPABILITY, permission_requirements=())
    model = GatedApprovalModel()
    harness = make_runtime(
        model=model,  # type: ignore[arg-type]
        definitions=(capability,),
        tool=_WriteTool(),  # type: ignore[arg-type]
    )
    service = SessionService(runtime=harness.runtime, journal=harness.journal)
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=service,
        agent_writes_enabled=True,
        agent_capability_resolver=lambda context: frozenset({"anime"}),
    )
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Owner"},
        )
        assert setup.status_code == 201
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "approval-session"},
            json={},
        )
        session_id = created.json()["session_id"]
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "approval-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "approval-run",
                "input": {"text": "request approval"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert accepted.status_code == 202
        run_id = accepted.json()["run_id"]
        pending = None
        for _ in range(10):
            pending = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
            if pending.json().get("pending_approval_ref") is not None:
                break
        assert pending is not None
        approval_id = pending.json().get("pending_approval_ref")
        assert isinstance(approval_id, str)
        detail = client.get(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/approvals/{approval_id}"
        )
        assert detail.status_code == 200
        approval_body = detail.json()["approval"]
        assert approval_body["approval_id"] == approval_id
        assert approval_body["run_id"] == run_id
        assert approval_body["status"] == "pending"
        assert approval_body["available_authorization_scopes"] == ["once"]
        assert isinstance(approval_body["display_arguments"], dict)
        approved = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/approvals/{approval_id}",
            headers={"Idempotency-Key": "approve-command-1"},
            json={
                "schema_version": "1.0",
                "command_id": "approve-command-1",
                "expected_state_version": pending.json()["state_version"],
                "decision": "approve",
            },
        )
        model.release.set()

    assert approved.status_code == 200
    assert approved.json()["approval"]["status"] == "approved"


def test_agent_post_enforces_shared_json_content_type_and_size_limit(tmp_path: Path) -> None:
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=_service(_BlockingFinalModel(), _GatedReadTool()),
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Owner"},
        )
        assert setup.status_code == 201
        wrong_type = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "wrong-content-type", "Content-Type": "text/plain"},
            content=b"{}",
        )
        oversized = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "oversized-body", "Content-Type": "application/json"},
            content=b" " * (256 * 1024 + 1),
        )

    assert wrong_type.status_code == 400
    assert wrong_type.json() == {"error": {"code": "invalid_request"}}
    assert oversized.status_code == 400
    assert oversized.json() == {"error": {"code": "invalid_request"}}


def test_session_cursor_remains_stable_when_newer_session_is_inserted() -> None:
    from otakuneko_backend.agent_http_api import _session_page

    class Query:
        query_params = {"limit": "1"}

    rows = [
        {"session_id": "session-b", "created_at": "2026-11-18T10:00:00Z"},
        {"session_id": "session-a", "created_at": "2026-11-18T09:00:00Z"},
    ]
    first = _session_page(rows, owner="owner-1", request=Query(), key=b"k" * 32)
    inserted = {"session_id": "session-c", "created_at": "2026-11-18T11:00:00Z"}
    rows.insert(0, inserted)
    next_query = type(
        "Query", (), {"query_params": {"limit": "1", "cursor": first["next_cursor"]}}
    )()
    next_page = _session_page(rows, owner="owner-1", request=next_query, key=b"k" * 32)

    assert first["items"] == [rows[1]]
    assert next_page["items"] == [rows[2]]


def test_sse_stream_retries_until_committed_terminal_events_are_sent() -> None:
    def durable(sequence: int, event_type: str) -> EventEnvelope:
        return EventEnvelope(
            event_id=f"terminal-event-{sequence}",
            run_id="run-terminal",
            occurred_at="2026-11-19T00:00:00Z",
            event_type=event_type,
            payload_type="TerminalEvent",
            durability=EventDurability.DURABLE_FACT,
            sequence=sequence,
            payload={"sequence": sequence},
        )

    events = (
        durable(1, "run.started"),
        durable(2, "model.started"),
        durable(3, "model.completed"),
        durable(4, "run.completed"),
    )

    class ServiceThatCommitsTerminalEventsAfterFirstPoll:
        def __init__(self) -> None:
            self.list_events_calls = 0

        async def list_events(self, *_args, **_kwargs):
            self.list_events_calls += 1
            after = _kwargs.get("after", 0)
            if self.list_events_calls == 1:
                return events[:3]
            return tuple(event for event in events if (event.sequence or 0) > after)

        async def list_progress(self, *_args):
            return ()

        async def get_run_view(self, *_args, **_kwargs):
            return SimpleNamespace(
                run_id="run-terminal",
                state=SimpleNamespace(
                    status=RunStatus.SUCCEEDED,
                    last_durable_sequence=4,
                ),
            )

    class ConnectedRequest:
        async def is_disconnected(self) -> bool:
            return False

    async def scenario() -> tuple[list[int], list[dict[str, object]], int]:
        service = ServiceThatCommitsTerminalEventsAfterFirstPoll()
        chunks = [
            chunk
            async for chunk in _event_stream(
                ConnectedRequest(),  # type: ignore[arg-type]
                service,  # type: ignore[arg-type]
                identity_resolver=lambda _request: _identity(),
                session_id="session-terminal",
                run_id="run-terminal",
                after=0,
            )
        ]
        sequences = [
            int(line[4:])
            for chunk in chunks
            for line in chunk.splitlines()
            if line.startswith("id: ")
        ]
        data_events = [
            json.loads(line[6:])
            for chunk in chunks
            for line in chunk.splitlines()
            if line.startswith("data: ")
        ]
        return sequences, data_events, service.list_events_calls

    sequences, data_events, list_events_calls = asyncio.run(scenario())
    assert sequences == [1, 2, 3, 4]
    assert data_events[-1]["event_type"] == "run.completed"
    assert list_events_calls == 2


def test_agent_run_events_cursor_errors_use_invalid_cursor(tmp_path: Path) -> None:
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=_service(_BlockingFinalModel(), _GatedReadTool()),
    )
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Owner"},
        )
        assert setup.status_code == 201
        malformed = client.get(
            "/api/v2/agent/sessions/session-cursor/runs/run-cursor/events?after=not-a-number",
            headers={"Accept": "text/event-stream"},
        )
        conflicting = client.get(
            "/api/v2/agent/sessions/session-cursor/runs/run-cursor/events?after=2",
            headers={"Accept": "text/event-stream", "Last-Event-ID": "1"},
        )

    assert malformed.status_code == 400
    assert malformed.json() == {"error": {"code": "invalid_cursor"}}
    assert conflicting.status_code == 400
    assert conflicting.json() == {"error": {"code": "invalid_cursor"}}


def test_sse_stream_disconnect_is_safe_and_does_not_cancel_accepted_run() -> None:
    async def scenario() -> None:
        tool = _GatedReadTool()
        model = _BlockingFinalModel()
        service = _service(model, tool)
        actor = _identity()
        session = service.create_session(actor)
        request = RunRequest(
            session_id=session.session_id,
            input=UserInput(text="disconnect test"),
            client_request_id="disconnect-send-1",
            agent_profile_ref="harness-browser-v1",
        )
        accepted = await service.accept_run(actor, request)
        assert await asyncio.to_thread(model.started.wait, 1)

        class DisconnectAfterOnePoll:
            calls = 0

            async def is_disconnected(self) -> bool:
                self.calls += 1
                return self.calls > 1

        chunks = [
            chunk
            async for chunk in _event_stream(
                DisconnectAfterOnePoll(),  # type: ignore[arg-type]
                service,
                identity_resolver=lambda _request: actor,
                session_id=session.session_id,
                run_id=accepted.run_id,
                after=0,
            )
        ]
        data_lines = [
            line[6:] for chunk in chunks for line in chunk.splitlines() if line.startswith("data: ")
        ]
        assert data_lines
        for line in data_lines:
            event = json.loads(line)
            assert "reasoning" not in json.dumps(event).lower()
            assert event["run_id"] == accepted.run_id
        assert not model.finished.is_set()

        retry = await service.accept_run(actor, request)
        assert retry.run_id == accepted.run_id
        assert not model.finished.is_set()
        model.release.set()

    asyncio.run(scenario())


def test_sse_revalidates_the_browser_identity_between_event_batches() -> None:
    async def scenario() -> tuple[list[str], int]:
        model = _BlockingFinalModel()
        service = _service(model, _GatedReadTool())
        actor = _identity()
        session = service.create_session(actor)
        accepted = await service.accept_run(
            actor,
            RunRequest(
                session_id=session.session_id,
                input=UserInput(text="keep the run open"),
                client_request_id="revoked-sse-run",
                agent_profile_ref="harness-browser-v1",
            ),
        )
        assert await asyncio.to_thread(model.started.wait, 1)

        class ConnectedRequest:
            async def is_disconnected(self) -> bool:
                return False

        identity_calls = 0

        def resolve_identity(_request) -> AuthenticatedIdentity:
            nonlocal identity_calls
            identity_calls += 1
            if identity_calls > 1:
                raise HTTPException(401, detail="unauthenticated")
            return actor

        try:
            chunks = [
                chunk
                async for chunk in _event_stream(
                    ConnectedRequest(),  # type: ignore[arg-type]
                    service,
                    identity_resolver=resolve_identity,
                    session_id=session.session_id,
                    run_id=accepted.run_id,
                    after=0,
                )
            ]
        finally:
            model.release.set()
        return chunks, identity_calls

    chunks, identity_calls = asyncio.run(scenario())
    assert identity_calls == 2
    assert any(chunk.startswith("data:") for chunk in chunks)


def test_sse_drops_event_payloads_with_reasoning_or_secret_canaries() -> None:
    class UnsafeEvent:
        sequence = 1

        def to_dict(self) -> dict[str, object]:
            return {
                "schema_version": "1.0",
                "event_id": "unsafe-event",
                "run_id": "run-unsafe",
                "sequence": 1,
                "occurred_at": "2026-11-19T00:00:00Z",
                "event_type": "model.completed",
                "payload_type": "ModelCompleted",
                "durability": "durable_fact",
                "payload": {
                    "text": "safe text",
                    "reasoning_content": "REASONING_CANARY",
                    "api_key": "SECRET_CANARY",
                },
            }

    class ServiceWithUnsafeEvent:
        async def list_events(self, *_args, **_kwargs):
            return (UnsafeEvent(),)

        async def get_run_view(self, *_args, **_kwargs):
            return SimpleNamespace(
                run_id="run-unsafe",
                state=SimpleNamespace(status=RunStatus.SUCCEEDED),
            )

    class ConnectedRequest:
        async def is_disconnected(self) -> bool:
            return False

    async def scenario() -> str:
        chunks = [
            chunk
            async for chunk in _event_stream(
                ConnectedRequest(),  # type: ignore[arg-type]
                ServiceWithUnsafeEvent(),  # type: ignore[arg-type]
                identity_resolver=lambda _request: _identity(),
                session_id="session-unsafe",
                run_id="run-unsafe",
                after=0,
            )
        ]
        return "".join(chunks)

    serialized = asyncio.run(scenario())
    assert "REASONING_CANARY" not in serialized
    assert "SECRET_CANARY" not in serialized


class _RecordingModelProbe:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[ModelTarget, str]] = []
        self.error = error

    async def __call__(self, target: ModelTarget, credential: str) -> None:
        self.calls.append((target, credential))
        if self.error is not None:
            raise self.error


class _RecordingModelToolProbe:
    def __init__(self) -> None:
        self.calls: list[tuple[ModelTarget, str]] = []

    async def __call__(self, target: ModelTarget, credential: str) -> None:
        self.calls.append((target, credential))


def _model_check_body(**model: Any) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "model": {"name": "fixture-model", "endpoint": "https://provider.example/v1", **model},
    }


def _setup_owner(client: TestClient) -> str:
    response = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "Synthetic Owner"},
    )
    assert response.status_code == 201
    return response.cookies.get("otakuneko_session", "")


def test_model_check_probes_the_browser_supplied_target(tmp_path: Path) -> None:
    probe = _RecordingModelProbe()
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_model_probe=probe,
    )
    with _client(app) as client:
        _setup_owner(client)
        ok = client.post(
            "/api/v2/agent/models/check",
            json={
                "schema_version": "1.0",
                "model": {"name": "deepseek-chat", "endpoint": "https://api.deepseek.com/"},
            },
        )
        invalid_bodies = [
            {},
            {"schema_version": "1.0"},
            {**_model_check_body(), "client_request_id": "replayed-run-request"},
            {**_model_check_body(), "schema_version": "2.0"},
            {**_model_check_body(), "model": "fixture-model"},
            {**_model_check_body(), "model": {"name": "fixture-model"}},
            {
                **_model_check_body(),
                "model": {"name": "bad name", "endpoint": "https://provider.example/v1"},
            },
            {
                **_model_check_body(),
                "model": {"name": "fixture-model", "endpoint": "http://provider.example/v1"},
            },
            {
                **_model_check_body(),
                "model": {
                    "name": "fixture-model",
                    "endpoint": "https://provider.example/v1?x=1",
                },
            },
            {
                **_model_check_body(),
                "model": {
                    "name": "fixture-model",
                    "endpoint": "https://unregistered.example/v1",
                },
            },
            {
                **_model_check_body(),
                "model": {
                    "name": "fixture-model",
                    "endpoint": "https://provider.example/v1",
                    "api_key": "forged",
                },
            },
        ]
        invalid = [client.post("/api/v2/agent/models/check", json=body) for body in invalid_bodies]
        missing_credential = client.post(
            "/api/v2/agent/models/check",
            headers={"X-Model-Credential": ""},
            json=_model_check_body(),
        )

    assert ok.status_code == 200
    assert ok.json() == {"schema_version": "1.0", "status": "ok"}
    assert len(probe.calls) == 1
    target, credential = probe.calls[0]
    assert target.endpoint_url == "https://api.deepseek.com/chat/completions"
    assert target.model == "deepseek-chat"
    assert credential == _TEST_MODEL_CREDENTIAL
    assert [response.status_code for response in invalid] == [400] * len(invalid_bodies)
    assert all(response.json() == {"error": {"code": "invalid_request"}} for response in invalid)
    assert missing_credential.status_code == 401
    assert missing_credential.json() == {"error": {"code": "authentication_required"}}


def test_model_check_allows_only_server_registered_custom_targets(tmp_path: Path) -> None:
    probe = _RecordingModelProbe()
    config = replace(
        _secure_agent_config(tmp_path / "business.sqlite3"),
        agent_model_endpoints=("http://127.0.0.1:11434/v1",),
    )
    app = create_app(config=config, agent_model_probe=probe)
    with _client(app) as client:
        _setup_owner(client)
        response = client.post(
            "/api/v2/agent/models/check",
            json={
                "schema_version": "1.0",
                "model": {"name": "local-fixture", "endpoint": "http://127.0.0.1:11434/v1"},
            },
        )

    assert response.status_code == 200
    assert len(probe.calls) == 1
    assert probe.calls[0][0].endpoint_url == ("http://127.0.0.1:11434/v1/chat/completions")


@pytest.mark.parametrize(
    ("code", "status_code"),
    [
        ("provider_authentication_failed", 401),
        ("model_not_available", 400),
        ("provider_network_failed", 502),
        ("provider_unavailable", 503),
    ],
)
def test_model_check_maps_probe_failures_to_safe_codes(
    code: str, status_code: int, tmp_path: Path
) -> None:
    probe = _RecordingModelProbe(ModelProbeError(code, status_code))
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_model_probe=probe,
    )
    with _client(app) as client:
        _setup_owner(client)
        response = client.post("/api/v2/agent/models/check", json=_model_check_body())

    assert response.status_code == status_code
    assert response.json() == {"error": {"code": code}}
    assert len(probe.calls) == 1


def test_model_check_requires_identity_and_secure_transport(tmp_path: Path) -> None:
    probe = _RecordingModelProbe()
    secure_app = create_app(
        config=_secure_agent_config(tmp_path / "secure.sqlite3"),
        agent_model_probe=probe,
    )
    with _client(secure_app) as client:
        unauthenticated = client.post("/api/v2/agent/models/check", json=_model_check_body())

    assert unauthenticated.status_code == 401
    assert unauthenticated.json() == {"error": {"code": "unauthenticated"}}
    assert probe.calls == []

    untrusted_config = replace(
        _secure_agent_config(tmp_path / "untrusted.sqlite3"),
        frontend_proxy_secret=None,
        allow_local_auth_via_proxy=False,
    )
    untrusted_app = create_app(config=untrusted_config, agent_model_probe=probe)
    with TestClient(
        untrusted_app,
        client=("127.0.0.1", 43120),
        base_url="http://localhost:3443",
        headers={
            "Origin": "https://localhost:3443",
            "X-Model-Credential": _TEST_MODEL_CREDENTIAL,
        },
    ) as client:
        owner_cookie = _setup_owner(client)
        insecure = client.post(
            "/api/v2/agent/models/check",
            headers={"Cookie": f"otakuneko_session={owner_cookie}"},
            json=_model_check_body(),
        )

    assert insecure.status_code == 403
    assert insecure.json() == {"error": {"code": "secure_transport_required"}}
    assert probe.calls == []


def _title_body(**model: Any) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "model": {"name": "fixture-model", "endpoint": "https://provider.example/v1", **model},
    }


def _seed_first_turn(service: SessionService, session_id: str) -> None:
    service._transcript.append(
        session_id,
        TranscriptEntry(
            entry_id="title-user-entry",
            run_id="title-run",
            role=MessageRole.USER,
            content="帮我安排今天的动画观看顺序",
        ),
    )
    service._transcript.append(
        session_id,
        TranscriptEntry(
            entry_id="title-assistant-entry",
            run_id="title-run",
            role=MessageRole.ASSISTANT,
            content="可以先看短篇，再看剧场版。",
        ),
    )


def _with_title_service(service: SessionService, generator: TitleGenerator) -> SessionService:
    # Production wires this in ``build_browser_agent``; the fake app composes it here instead.
    service._titles = SessionTitleService(
        transcript=service._transcript,
        jobs=service._transcript.title_jobs,
        generator=generator,
    )
    return service


def test_session_title_is_generated_once_persisted_and_listed(tmp_path: Path) -> None:
    calls: list[tuple[ModelTarget | None, str | None, str, str]] = []

    async def fake_generate(request: TitleRequest) -> str:
        calls.append(
            (
                current_model_target(),
                current_model_credential(),
                request.user_text,
                request.assistant_text,
            )
        )
        return "动画观看顺序"

    service = _with_title_service(_service(_BlockingFinalModel(), _GatedReadTool()), fake_generate)
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=service,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "title-session"},
            json={},
        )
        session_id = created.json()["session_id"]
        not_ready = client.post(
            f"/api/v2/agent/sessions/{session_id}/title",
            json=_title_body(),
        )
        _seed_first_turn(service, session_id)
        first = client.post(
            f"/api/v2/agent/sessions/{session_id}/title",
            json=_title_body(),
        )
        second = client.post(
            f"/api/v2/agent/sessions/{session_id}/title",
            json=_title_body(),
        )
        listed = client.get("/api/v2/agent/sessions")

    assert not_ready.status_code == 409
    assert not_ready.json() == {"error": {"code": "title_not_ready"}}
    assert first.status_code == 200
    assert first.json() == {"schema_version": "1.0", "title": "动画观看顺序"}
    assert second.status_code == 200
    assert second.json() == first.json()
    assert len(calls) == 1
    target, credential, user_text, assistant_text = calls[0]
    assert target is not None and target.model == "fixture-model"
    assert credential == _TEST_MODEL_CREDENTIAL
    assert user_text.startswith("帮我安排")
    assert assistant_text.startswith("可以先看")
    listed_titles = [
        item["title"] for item in listed.json()["items"] if item["session_id"] == session_id
    ]
    assert listed_titles == ["动画观看顺序"]


def test_session_title_failure_keeps_the_existing_null_title(tmp_path: Path) -> None:
    async def failing_generate(_request: TitleRequest) -> str:
        raise TitleGenerationError("provider_authentication_failed", status=401, retryable=False)

    service = _with_title_service(
        _service(_BlockingFinalModel(), _GatedReadTool()), failing_generate
    )
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=service,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "title-failure-session"},
            json={},
        )
        session_id = created.json()["session_id"]
        _seed_first_turn(service, session_id)
        failed = client.post(
            f"/api/v2/agent/sessions/{session_id}/title",
            json=_title_body(),
        )
        listed = client.get("/api/v2/agent/sessions")

    assert failed.status_code == 401
    assert failed.json() == {"error": {"code": "provider_authentication_failed"}}
    items = [item for item in listed.json()["items"] if item["session_id"] == session_id]
    assert [item["title"] for item in items] == [None]
    assert items[0]["fallback_title"].startswith("帮我安排")


def test_delete_session_rejects_an_active_run_then_removes_the_transcript(
    tmp_path: Path,
) -> None:
    model = _BlockingFinalModel()
    service = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=service,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "delete-session"},
            json={},
        )
        session_id = created.json()["session_id"]
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "delete-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "delete-run",
                "input": {"text": "keep running during delete"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        run_id = accepted.json()["run_id"]
        assert model.started.wait(timeout=1)
        blocked = client.delete(f"/api/v2/agent/sessions/{session_id}")
        model.release.set()
        terminal: dict[str, Any] = {}
        for _ in range(50):
            status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
            if status.json()["status"] == "succeeded":
                terminal = status.json()
                break
        assert terminal
        deleted = client.delete(f"/api/v2/agent/sessions/{session_id}")
        missing = client.delete(f"/api/v2/agent/sessions/{session_id}")
        listed = client.get("/api/v2/agent/sessions")

    assert blocked.status_code == 409
    assert blocked.json() == {"error": {"code": "conflict"}}
    assert deleted.status_code == 204
    assert missing.status_code == 404
    assert missing.json() == {"error": {"code": "not_found"}}
    assert [item for item in listed.json()["items"] if item["session_id"] == session_id] == []


@pytest.mark.parametrize("phase", (AdmissionPhase.RESERVED, AdmissionPhase.USER_RECORDED))
def test_delete_session_rejects_an_active_admission_without_run_state(
    phase: AdmissionPhase,
) -> None:
    service = _service(_BlockingFinalModel(), _GatedReadTool())
    identity = _identity()
    session = service.create_session(identity)

    async def reserved_runs(_identity, session_id):  # type: ignore[no-untyped-def]
        return (
            SessionRunView(
                session_id=session_id,
                run_id="reserved-run",
                state=None,
                steps=(),
                admission_phase=phase,
            ),
        )

    service.list_runs = reserved_runs  # type: ignore[method-assign]
    with pytest.raises(SessionBusy):
        asyncio.run(service.delete_session(identity, session.session_id))


def test_fake_app_http_ask_user_answer_route_and_replay(tmp_path: Path) -> None:
    definition = replace(ask_user_definition(), permission_requirements=())
    model = AskThenFinalModel((_ASK_PROPOSAL,))
    harness = make_runtime(
        model=model,
        definitions=(definition,),
        budget=make_budget(max_input_tokens=16384, max_output_tokens=4096),
        context_limit=8192,
    )
    service = SessionService(runtime=harness.runtime, journal=harness.journal)
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=service,
        agent_writes_enabled=True,
        agent_capability_resolver=lambda context: frozenset({"ask_user"}),
    )
    with _client(app) as client:
        _setup_owner(client)
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "ask-user-session"},
            json={},
        )
        assert created.status_code == 201
        session_id = created.json()["session_id"]
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "ask-user-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "ask-user-run",
                "input": {"text": "帮我决定怎么做"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert accepted.status_code == 202
        run_id = accepted.json()["run_id"]

        pending: dict[str, Any] = {}
        for _ in range(100):
            status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
            if status.json().get("status") == "waiting_input":
                pending = status.json()
                break
            time.sleep(0.02)
        assert pending, "run never exposed a pending AskUser question"
        question = pending["pending_question"]
        question_id = question["question_id"]
        assert question["kind"] == "choice"
        assert [option["label"] for option in question["options"]] == ["简洁", "详细"]
        assert "expires_at" in question

        answer_body = {
            "schema_version": "1.0",
            "command_id": "ask-user-answer-1",
            "expected_state_version": pending["state_version"],
            "answer": {
                "schema_version": "1.0",
                "question_id": question_id,
                "kind": "choice",
                "option_id": "option-2",
            },
            "model": _TEST_MODEL_TARGET,
        }
        answered = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/questions/{question_id}/answer",
            headers={"Idempotency-Key": "ask-user-answer-1"},
            json=answer_body,
        )
        assert answered.status_code == 200, answered.text
        answered_body = answered.json()
        assert answered_body["run_id"] == run_id
        assert "pending_question" not in answered_body
        receipt = answered_body["receipt"]
        assert receipt["command_id"] == "ask-user-answer-1"
        assert receipt["question_id"] == question_id
        assert receipt["run_id"] == run_id
        assert receipt["status"] == "answered"
        assert "option_id" not in receipt
        assert "text" not in receipt

        terminal: dict[str, Any] = {}
        for _ in range(100):
            status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
            if status.json()["status"] == "succeeded":
                terminal = status.json()
                break
            time.sleep(0.02)
        assert terminal, "answered run did not finish"
        assert terminal["final_answer"] == "已按你的选择继续"
        assert len(model.requests) == 2

        replay = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/questions/{question_id}/answer",
            headers={"Idempotency-Key": "ask-user-answer-1"},
            json=answer_body,
        )
        stale = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/questions/{question_id}/answer",
            headers={"Idempotency-Key": "ask-user-answer-2"},
            json={**answer_body, "command_id": "ask-user-answer-2"},
        )
        foreign = client.post(
            f"/api/v2/agent/sessions/foreign-session/runs/{run_id}/questions/{question_id}/answer",
            headers={"Idempotency-Key": "ask-user-answer-3"},
            json={**answer_body, "command_id": "ask-user-answer-3"},
        )
        assert replay.status_code == 200
        assert replay.json()["status"] == "succeeded"
        assert stale.status_code == 409
        assert foreign.status_code == 404
        assert len(model.requests) == 2

        transcript = client.get(
            f"/api/v2/agent/sessions/{session_id}/transcript",
            params={"limit": 100},
        )
        assert transcript.status_code == 200, transcript.text
        answer_entries = [
            entry
            for entry in transcript.json()["entries"]
            if entry["entry_id"] == f"{run_id}:answer:{question_id}"
        ]
        assert len(answer_entries) == 1, transcript.text
        answer_entry = answer_entries[0]
        assert answer_entry["role"] == "user"
        assert answer_entry["run_id"] == run_id
        assert "你希望我如何继续？" in answer_entry["content"]
        assert "详细" in answer_entry["content"]

        follow_up = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "ask-user-follow-up"},
            json={
                "schema_version": "1.0",
                "client_request_id": "ask-user-follow-up",
                "input": {"text": "继续"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert follow_up.status_code == 202, follow_up.text
        follow_up_run_id = follow_up.json()["run_id"]
        follow_up_terminal: dict[str, Any] = {}
        for _ in range(100):
            status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{follow_up_run_id}")
            if status.json()["status"] == "succeeded":
                follow_up_terminal = status.json()
                break
            time.sleep(0.02)
        assert follow_up_terminal, "follow-up run never finished"
        follow_up_context = "\n".join(message.content for message in model.requests[-1].messages)
        assert "你希望我如何继续？" in follow_up_context


class _ReasoningFinalModel(_BlockingFinalModel):
    provider_id = "browser-api-test"
    capabilities = fake_reasoning_capabilities()


def _create_agent_session(client, key: str) -> str:
    created = client.post(
        "/api/v2/agent/sessions",
        headers={"Idempotency-Key": key},
        json={},
    )
    assert created.status_code == 201, created.text
    return created.json()["session_id"]


def test_model_capabilities_reports_reasoning_selections(tmp_path: Path) -> None:
    model = _ReasoningFinalModel()
    harness = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        client.headers.pop("x-model-credential", None)
        response = client.post(
            "/api/v2/agent/models/capabilities",
            json={"schema_version": "1.0", "model": _TEST_MODEL_TARGET},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["schema_version"] == "1.0"
        assert body["reasoning"]["supported"] is True
        assert body["reasoning"]["selections"] == ["off", "auto", "low", "high"]
        assert body["reasoning"]["default"] == "auto"


class _MultimodalFinalModel(_BlockingFinalModel):
    provider_id = "browser-api-multimodal"
    capabilities = ProviderCapabilities(
        supports_tools=True,
        supports_stream=True,
        supports_structured_output=True,
        supports_parallel_tool_calls=False,
        max_context_tokens=8192,
        usage_availability=UsageAvailability.AVAILABLE,
        supports_image_input=True,
        supported_document_mime_types=("application/pdf",),
    )


def test_model_capabilities_reports_image_and_document_input(tmp_path: Path) -> None:
    model = _MultimodalFinalModel()
    harness = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        client.headers.pop("x-model-credential", None)
        response = client.post(
            "/api/v2/agent/models/capabilities",
            json={"schema_version": "1.0", "model": _TEST_MODEL_TARGET},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["schema_version"] == "1.0"
        assert body["image_input"] == {"supported": True}
        assert body["document_input"] == {"supported_mime_types": ["application/pdf"]}


def test_background_model_authorization_is_subject_scoped_and_revocable(
    tmp_path: Path,
) -> None:
    probe = _RecordingModelProbe()
    tool_probe = _RecordingModelToolProbe()
    harness = _service(_ReasoningFinalModel(), _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
        agent_model_probe=probe,
        agent_model_tool_probe=tool_probe,
    )
    with _client(app) as client:
        _setup_owner(client)
        body = {
            "schema_version": "1.0",
            "model": _TEST_MODEL_TARGET,
            "reasoning": "high",
        }
        authorized = client.post(
            "/api/v2/agent/background-model/authorization",
            headers={"X-Model-Credential": _TEST_MODEL_CREDENTIAL},
            json=body,
        )
        status = client.get("/api/v2/agent/background-model/authorization")
        revoked = client.delete("/api/v2/agent/background-model/authorization")
        status_after_revoke = client.get("/api/v2/agent/background-model/authorization")

    assert authorized.status_code == 200, authorized.text
    assert authorized.json() == {"schema_version": "1.0", "authorized": True}
    assert authorized.headers["cache-control"] == "no-store"
    expected_target = ModelTarget(
        endpoint_url=_TEST_MODEL_TARGET["endpoint"],
        model=_TEST_MODEL_TARGET["name"],
    )
    assert probe.calls == [(expected_target, _TEST_MODEL_CREDENTIAL)]
    assert tool_probe.calls == [(expected_target, _TEST_MODEL_CREDENTIAL)]
    assert status.json() == {"schema_version": "1.0", "authorized": True}
    assert status_after_revoke.json() == {"schema_version": "1.0", "authorized": False}
    assert revoked.json() == {"schema_version": "1.0", "authorized": False}
    assert _TEST_MODEL_CREDENTIAL not in authorized.text


def test_backend_restart_requires_background_model_reauthorization(tmp_path: Path) -> None:
    config = _secure_agent_config(tmp_path / "business.sqlite3")
    probe = _RecordingModelProbe()
    tool_probe = _RecordingModelToolProbe()
    first_app = create_app(
        config=config,
        agent_model_probe=probe,
        agent_model_tool_probe=tool_probe,
    )
    with _client(first_app) as client:
        owner_cookie = _setup_owner(client)
        authorized = client.post(
            "/api/v2/agent/background-model/authorization",
            headers={"X-Model-Credential": _TEST_MODEL_CREDENTIAL},
            json={
                "schema_version": "1.0",
                "model": _TEST_MODEL_TARGET,
                "reasoning": "auto",
            },
        )
        assert authorized.status_code == 200, authorized.text

    restarted_app = create_app(
        config=config,
        agent_model_probe=probe,
        agent_model_tool_probe=tool_probe,
    )
    with _client(restarted_app) as restarted_client:
        status = restarted_client.get(
            "/api/v2/agent/background-model/authorization",
            headers={"Cookie": f"otakuneko_session={owner_cookie}"},
        )

    assert status.status_code == 200
    assert status.json() == {"schema_version": "1.0", "authorized": False}


def test_accept_run_persists_an_explicit_reasoning_selection(tmp_path: Path) -> None:
    model = _ReasoningFinalModel()
    harness = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "reasoning-session-1")
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "reasoning-run-1"},
            json={
                "schema_version": "1.0",
                "client_request_id": "reasoning-run-1",
                "input": {"text": "synthetic hello"},
                "model": _TEST_MODEL_TARGET,
                "reasoning": "high",
            },
        )
        assert accepted.status_code == 202, accepted.text
        run_id = accepted.json()["run_id"]
        model.release.set()
        assert model.finished.wait(timeout=2)

        state = asyncio.run(harness._journal.load_run(run_id))
        assert state is not None
        assert state.reasoning_requested is ReasoningSelection.HIGH
        assert state.reasoning_effective is ReasoningSelection.HIGH
        assert state.schema_version == "1.3"


def test_accept_run_rejects_invalid_and_unsupported_reasoning(tmp_path: Path) -> None:
    model = _BlockingFinalModel()
    harness = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "reasoning-session-2")
        body = {
            "schema_version": "1.0",
            "client_request_id": "reasoning-invalid-1",
            "input": {"text": "synthetic hello"},
            "model": _TEST_MODEL_TARGET,
        }
        invalid = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "reasoning-invalid-1"},
            json={**body, "reasoning": "extreme"},
        )
        unsupported = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "reasoning-invalid-2"},
            json={**body, "client_request_id": "reasoning-invalid-2", "reasoning": "high"},
        )
        unknown = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "reasoning-invalid-3"},
            json={**body, "client_request_id": "reasoning-invalid-3", "unexpected": 1},
        )
        assert invalid.status_code == 400
        assert invalid.json()["error"]["code"] == "reasoning_invalid"
        assert unsupported.status_code == 400
        assert unsupported.json()["error"]["code"] == "reasoning_unsupported"
        assert unknown.status_code == 400
        assert unknown.json()["error"]["code"] == "invalid_request"
        assert not model.started.is_set()


def test_accept_run_fingerprint_covers_the_reasoning_selection(tmp_path: Path) -> None:
    model = _ReasoningFinalModel()
    harness = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "reasoning-session-3")
        body = {
            "schema_version": "1.0",
            "client_request_id": "reasoning-run-conflict",
            "input": {"text": "synthetic hello"},
            "model": _TEST_MODEL_TARGET,
        }
        first = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "reasoning-run-conflict"},
            json={**body, "reasoning": "high"},
        )
        assert first.status_code == 202, first.text
        model.release.set()
        assert model.finished.wait(timeout=2)
        changed = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "reasoning-run-conflict"},
            json={**body, "reasoning": "low"},
        )
        assert changed.status_code == 409
        assert changed.json()["error"]["code"] == "idempotency_conflict"
        repeated = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "reasoning-run-conflict"},
            json={**body, "reasoning": "high"},
        )
        assert repeated.status_code in {200, 202}, repeated.text


def test_accept_run_accepts_ordered_structured_references(tmp_path: Path) -> None:
    model = _ReasoningFinalModel()
    harness, _, _ = _structured_service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    references = [
        {
            "id": "ref-1",
            "type": "media",
            "target": {"kind": "local", "media_id": "media-1"},
            "annotation": "重点分析镜头语言。",
        },
        {
            "id": "ref-2",
            "type": "media",
            "target": {"kind": "local", "media_id": "media-1"},
        },
    ]
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "structured-session-1")
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "structured-run-1"},
            json={
                "schema_version": "1.0",
                "client_request_id": "structured-run-1",
                "input": {"text": "结合两条引用分析。", "references": references},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert accepted.status_code == 202, accepted.text
        run_id = accepted.json()["run_id"]
        persisted = asyncio.run(harness._admission.request_for_run(run_id))
        model.release.set()
        assert model.finished.wait(timeout=2)

    assert persisted is not None
    assert persisted.input.text == "结合两条引用分析。"
    assert [(item.id, item.type.value, item.annotation) for item in persisted.input.references] == [
        ("ref-1", "media", "重点分析镜头语言。"),
        ("ref-2", "media", None),
    ]
    assert persisted.input.references[1].target.media_id == "media-1"


def test_accept_run_empty_reference_array_matches_legacy_plain_text(tmp_path: Path) -> None:
    model = _ReasoningFinalModel()
    harness = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "structured-session-2")
        first = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "normalize-run-1"},
            json={
                "schema_version": "1.0",
                "client_request_id": "normalize-run-1",
                "input": {"text": "synthetic hello"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        replay = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "normalize-run-1"},
            json={
                "schema_version": "1.0",
                "client_request_id": "normalize-run-1",
                "input": {"text": "synthetic hello", "references": []},
                "model": _TEST_MODEL_TARGET,
            },
        )
        model.release.set()
        assert model.finished.wait(timeout=2)

    assert first.status_code == 202, first.text
    assert replay.status_code in {200, 202}, replay.text
    assert replay.json()["run_id"] == first.json()["run_id"]


def test_accept_run_rejects_changed_structured_reference_for_same_key(tmp_path: Path) -> None:
    model = _ReasoningFinalModel()
    harness, _, _ = _structured_service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    reference = {
        "id": "ref-1",
        "type": "media",
        "target": {"kind": "local", "media_id": "media-1"},
        "annotation": "重点分析镜头语言。",
    }
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "structured-session-3")
        first = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "structured-conflict-1"},
            json={
                "schema_version": "1.0",
                "client_request_id": "structured-conflict-1",
                "input": {"text": "分析这条引用。", "references": [reference]},
                "model": _TEST_MODEL_TARGET,
            },
        )
        changed = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "structured-conflict-1"},
            json={
                "schema_version": "1.0",
                "client_request_id": "structured-conflict-1",
                "input": {
                    "text": "分析这条引用。",
                    "references": [{**reference, "annotation": "补充演出细节"}],
                },
                "model": _TEST_MODEL_TARGET,
            },
        )
        model.release.set()
        assert model.finished.wait(timeout=2)

    assert first.status_code == 202, first.text
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "idempotency_conflict"


def test_accept_run_rejects_invalid_structured_input(tmp_path: Path) -> None:
    model = _BlockingFinalModel()
    harness = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    media_reference = {
        "id": "ref-1",
        "type": "media",
        "target": {"kind": "local", "media_id": "media-1"},
    }
    bodies = [
        {"text": ""},
        {"text": "hello", "references": "not-a-list"},
        {"text": "hello", "input_ref": "forged"},
        {"text": "hello", "references": [media_reference, dict(media_reference)]},
        {"text": "hello", "references": [{**media_reference, "type": "sticker"}]},
        {
            "text": "hello",
            "references": [
                {
                    **media_reference,
                    "target": {"kind": "local", "media_id": "m", "provider": "x"},
                }
            ],
        },
        {"text": "hello", "references": [{**media_reference, "annotation": "注" * 1025}]},
        {"text": 7},
        {"references": [media_reference]},
        {"text": "hello", "references": [media_reference] * 17},
        {
            "text": "hello",
            "references": [
                {
                    "id": "ref-q",
                    "type": "quote",
                    "target": {
                        "message_id": "run-prior:assistant",
                        "revision_id": "sha256:source-prior",
                        "selected_text": "🌙",
                        "range": {"start": 1, "end": 3},
                    },
                }
            ],
        },
    ]
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "structured-session-4")
        responses = [
            client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": f"structured-invalid-{index}"},
                json={
                    "schema_version": "1.0",
                    "client_request_id": f"structured-invalid-{index}",
                    "input": body,
                    "model": _TEST_MODEL_TARGET,
                },
            )
            for index, body in enumerate(bodies)
        ]

    assert [response.status_code for response in responses] == [400] * len(bodies)
    assert all(response.json() == {"error": {"code": "invalid_request"}} for response in responses)
    assert not model.started.is_set()


def test_accept_run_marks_unmanaged_attachment_references_unavailable(tmp_path: Path) -> None:
    model = _BlockingFinalModel()
    harness = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "structured-session-5")
        responses = [
            client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": f"attachment-run-{kind}"},
                json={
                    "schema_version": "1.0",
                    "client_request_id": f"attachment-run-{kind}",
                    "input": {
                        "text": "看看这个附件",
                        "references": [
                            {
                                "id": f"ref-{kind}",
                                "type": kind,
                                "target": {"attachment_id": "attachment-1"},
                            }
                        ],
                    },
                    "model": _TEST_MODEL_TARGET,
                },
            )
            for kind in ("image", "file")
        ]

    assert [response.status_code for response in responses] == [400, 400]
    assert all(
        response.json() == {"error": {"code": "reference_type_unavailable"}}
        for response in responses
    )
    assert not model.started.is_set()


class _HttpStructuredMediaResolver:
    """Synthetic catalog resolver for the structured HTTP projection tests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, object]] = []

    async def resolve_media(self, *, identity, session_id, target):
        self.calls.append((identity.principal_id, session_id, target))
        if isinstance(target, LocalMediaTarget) and target.media_id == "media-1":
            return ResolvedMediaReference(
                title="作品 A",
                subtitle="tv · 2020",
                text="Referenced media A: title=作品 A.",
                cover_url="https://cdn.example.test/covers/media-1.jpg",
            )
        return None


def _structured_service(
    model: Any, tool: Any
) -> tuple[SessionService, InMemoryTranscript, _HttpStructuredMediaResolver]:
    runtime = make_runtime(model=model, tool=tool)
    transcript = InMemoryTranscript()
    resolver = _HttpStructuredMediaResolver()
    service = SessionService(
        runtime=runtime.runtime,
        journal=runtime.journal,
        transcript=transcript,
        reference_resolver=SessionReferenceResolver(transcript, media_resolver=resolver),
    )
    return service, transcript, resolver


def _wait_for_transcript_entry(client: TestClient, session_id: str, run_id: str) -> dict[str, Any]:
    for _ in range(100):
        body = client.get(f"/api/v2/agent/sessions/{session_id}/transcript").json()
        for entry in body["entries"]:
            if entry["run_id"] == run_id and entry["role"] == "user":
                return entry
        time.sleep(0.02)
    raise AssertionError("user transcript entry never appeared")


def _wait_for_run_terminal(client: TestClient, session_id: str, run_id: str) -> dict[str, Any]:
    for _ in range(200):
        body = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}").json()
        if body["status"] in {"succeeded", "failed", "cancelled"}:
            return body
        time.sleep(0.02)
    raise AssertionError("run never reached a terminal state")


def test_transcript_projection_returns_structured_reference_display(tmp_path: Path) -> None:
    model = _ReasoningFinalModel()
    service, _, resolver = _structured_service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=service,
        agent_writes_enabled=True,
    )
    reference = {
        "id": "ref-1",
        "type": "media",
        "target": {"kind": "local", "media_id": "media-1"},
        "annotation": "重点分析镜头语言。",
    }
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "structured-session-6")
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "structured-projection-1"},
            json={
                "schema_version": "1.0",
                "client_request_id": "structured-projection-1",
                "input": {"text": "分析这部作品。", "references": [reference]},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert accepted.status_code == 202, accepted.text
        entry = _wait_for_transcript_entry(client, session_id, accepted.json()["run_id"])
        model.release.set()
        assert model.finished.wait(timeout=2)

    assert entry["content"] == "分析这部作品。"
    assert entry["references"] == [reference]
    assert entry["display"] == [
        {
            "reference_id": "ref-1",
            "type": "media",
            "available": True,
            "title": "作品 A",
            "subtitle": "tv · 2020",
            "cover_url": "https://cdn.example.test/covers/media-1.jpg",
        }
    ]
    assert entry["source_version"].startswith("sha256:")
    assert resolver.calls and resolver.calls[0][1] == session_id


def test_accept_run_maps_reference_rejections_to_safe_http_errors(tmp_path: Path) -> None:
    model = _ReasoningFinalModel()
    service, _, _ = _structured_service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=service,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "structured-session-7")
        first = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "structured-quote-source"},
            json={
                "schema_version": "1.0",
                "client_request_id": "structured-quote-source",
                "input": {"text": "synthetic hello"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert first.status_code == 202, first.text
        first_run_id = first.json()["run_id"]
        entry = _wait_for_transcript_entry(client, session_id, first_run_id)
        model.release.set()
        assert model.finished.wait(timeout=2)
        assert _wait_for_run_terminal(client, session_id, first_run_id)["status"] == "succeeded"

        def quote_body(
            *, key: str, message_id: str, revision_id: str, selected_text: str
        ) -> dict[str, Any]:
            return {
                "schema_version": "1.0",
                "client_request_id": key,
                "input": {
                    "text": "",
                    "references": [
                        {
                            "id": "ref-q",
                            "type": "quote",
                            "target": {
                                "message_id": message_id,
                                "revision_id": revision_id,
                                "selected_text": selected_text,
                                "range": {"start": 0, "end": len(selected_text)},
                            },
                        }
                    ],
                },
                "model": _TEST_MODEL_TARGET,
            }

        missing = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "structured-quote-missing"},
            json=quote_body(
                key="structured-quote-missing",
                message_id="run-missing:user",
                revision_id="sha256:missing",
                selected_text="sy",
            ),
        )
        stale = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "structured-quote-stale"},
            json=quote_body(
                key="structured-quote-stale",
                message_id=entry["entry_id"],
                revision_id="sha256:stale",
                selected_text="sy",
            ),
        )
        forged = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "structured-quote-forged"},
            json=quote_body(
                key="structured-quote-forged",
                message_id=entry["entry_id"],
                revision_id=entry["source_version"],
                selected_text="zz",
            ),
        )
        valid = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "structured-quote-valid"},
            json=quote_body(
                key="structured-quote-valid",
                message_id=entry["entry_id"],
                revision_id=entry["source_version"],
                selected_text="sy",
            ),
        )
        model.release.set()
        assert model.finished.wait(timeout=2)

    assert missing.status_code == 409
    assert missing.json() == {
        "error": {"code": "reference_unavailable", "reason": "reference_unavailable"}
    }
    assert stale.status_code == 409
    assert stale.json() == {"error": {"code": "reference_unavailable", "reason": "reference_stale"}}
    assert forged.status_code == 400
    assert forged.json() == {
        "error": {"code": "reference_invalid", "reason": "reference_selection_invalid"}
    }
    assert valid.status_code == 202, valid.text


def test_authenticated_agent_run_reads_personal_memory_from_another_session(
    tmp_path: Path,
) -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from harness_core.contracts.context import MessageRole
    from harness_core.contracts.models import ModelTextDelta
    from otakuneko_personal.contracts import (
        Evidence,
        MemoryChangeProposal,
        SourceRef,
        TrustedPersonalContext,
    )
    from otakuneko_personal.proposals import CurrentSourceAuthority
    from otakuneko_personal.service import PersonalMemoryService
    from otakuneko_personal_infrastructure.repository import PersonalRepository

    class CapturingModel:
        capabilities = fake_model_capabilities()

        def __init__(self) -> None:
            self.requests: list[ModelRequest] = []
            self.completed = threading.Event()

        async def infer(self, request: ModelRequest) -> ModelResponse:
            raise AssertionError("the scripted model should stream")

        async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
            self.requests.append(request)
            yield ModelStreamOpened(
                model_call_id=request.model_call_id,
                provider_id="personal-memory-http-test",
                ordered_offset=0,
            )
            yield ModelTextDelta(
                model_call_id=request.model_call_id,
                text="I will use your preference.",
                ordered_offset=1,
            )
            self.completed.set()
            yield ModelCompleted(
                model_call_id=request.model_call_id,
                response=ModelResponse(
                    model_call_id=request.model_call_id,
                    provider_id="personal-memory-http-test",
                    model_id="scripted-v1",
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="I will use your preference.",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
                ordered_offset=2,
            )

    model = CapturingModel()
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_model=model,
    )
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Memory Owner"},
        )
        assert setup.status_code == 201
        user = setup.json()["user"]
        owner_cookie = setup.cookies.get("otakuneko_session")

        first_session = _create_agent_session(client, "personal-memory-source-session")
        composition = app.state.agent_composition
        assert composition is not None
        source_entry_id = "synthetic-memory-source:user"
        source_entry = TranscriptEntry(
            entry_id=source_entry_id,
            run_id="synthetic-memory-source",
            role=MessageRole.USER,
            content="Please remember that I prefer concise answers.",
        )
        composition.transcript.append(
            first_session,
            source_entry,
        )

        trusted_context = TrustedPersonalContext(
            actor_ref=user["user_id"],
            tenant_id=user["tenant_id"],
            subject_ref=user["user_id"],
            authorization_ref="synthetic-memory-test",
            authorization_version=1,
            scopes=frozenset(
                {
                    "personal.types.manage",
                    "personal.memory.write",
                    "personal.memory.write.user_asserted",
                    "personal.memory.read",
                    "session:read",
                }
            ),
            audit_ref="synthetic-memory-seed",
            received_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        )
        source = SourceRef(
            schema_version="1.0",
            tenant_id=user["tenant_id"],
            source_ref_id=str(uuid4()),
            subject_ref=user["user_id"],
            owner_service="session",
            source_kind="conversation_entry",
            source_id=source_entry_id,
            source_version=source_entry.source_version,
            access_scope="subject",
            occurred_at=None,
            observed_at=trusted_context.received_at,
            source_updated_at=None,
            audit_ref="synthetic-memory-source",
        )
        evidence = Evidence(
            schema_version="1.0",
            evidence_id=str(uuid4()),
            tenant_id=user["tenant_id"],
            subject_ref=user["user_id"],
            source_ref_id=source.source_ref_id,
            source_span_ref=source_entry_id,
            relation="support",
            excerpt_or_digest="Please remember that I prefer concise answers.",
            valid_status="valid",
            version=1,
            registered_at=trusted_context.received_at,
            audit_ref="synthetic-memory-evidence",
        )

        class SourceAuthority(CurrentSourceAuthority):
            def current_source_version(
                self, context: TrustedPersonalContext, checked_source: SourceRef
            ) -> str | None:
                if (
                    context.subject_ref != user["user_id"]
                    or checked_source.source_ref_id != source.source_ref_id
                ):
                    return None
                return source.source_version

        repository = PersonalRepository(app.state.backend_services.personal_learning.database)
        repository.add_source(source)
        repository.add_evidence(evidence)
        memory = PersonalMemoryService(repository, source_authority=SourceAuthority())
        memory.register_builtin_types(trusted_context)
        memory_id = str(uuid4())
        receipt = memory.apply_user_statement(
            trusted_context,
            MemoryChangeProposal(
                schema_version="1.0",
                operation="create",
                memory_id=memory_id,
                type_id="preference",
                type_version=1,
                payload={"topic": "response style", "preference": "concise answers"},
                source_refs=(source.source_ref_id,),
                evidence_refs=(evidence.evidence_id,),
                applicability={},
                expected_version=0,
                operation_key="synthetic-http-memory-create",
                assertion_origin="user_statement",
            ),
        )
        assert receipt.memory_version == 1

        second_session = _create_agent_session(client, "personal-memory-reader-session")
        accepted = client.post(
            f"/api/v2/agent/sessions/{second_session}/runs",
            headers={"Idempotency-Key": "personal-memory-reader-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "personal-memory-reader-run",
                "input": {"text": "How should you format the answer?"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert accepted.status_code == 202, accepted.text
        if not model.completed.wait(timeout=2):
            status = client.get(
                f"/api/v2/agent/sessions/{second_session}/runs/{accepted.json()['run_id']}"
            )
            pytest.fail(f"Fake Model was not called; Run status: {status.text}")

        model_input = "\n".join(message.content for message in model.requests[0].messages)
        assert "concise answers" in model_input

        other_user_id = str(uuid4())
        with app.state.backend_services.repositories.transaction() as tx:
            tx.create_user(
                other_user_id,
                user["tenant_id"],
                "Synthetic Other User",
                datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            )
        other_cookie = app.state.backend_services.identity._issue_session(
            other_user_id, "integration_test"
        )
        client.cookies.set("otakuneko_session", other_cookie)
        other_session = _create_agent_session(client, "personal-memory-other-user-session")
        other_run = client.post(
            f"/api/v2/agent/sessions/{other_session}/runs",
            headers={"Idempotency-Key": "personal-memory-other-user-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "personal-memory-other-user-run",
                "input": {"text": "How should you format the answer?"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert other_run.status_code == 202, other_run.text
        deadline = time.monotonic() + 2
        while len(model.requests) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(model.requests) == 2
        other_input = "\n".join(message.content for message in model.requests[1].messages)
        assert "concise answers" not in other_input

        client.cookies.set("otakuneko_session", owner_cookie)
        forgotten = client.post(
            "/api/v2/personal/forget-constraints",
            headers={"Idempotency-Key": "personal-memory-forget"},
            json={
                "schema_version": "1.0",
                "target_kind": "memory",
                "target_id": memory_id,
            },
        )
        assert forgotten.status_code == 201, forgotten.text
        after_forget_session = _create_agent_session(client, "personal-memory-after-forget")
        after_forget_run = client.post(
            f"/api/v2/agent/sessions/{after_forget_session}/runs",
            headers={"Idempotency-Key": "personal-memory-after-forget-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "personal-memory-after-forget-run",
                "input": {"text": "How should you format the answer?"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert after_forget_run.status_code == 202, after_forget_run.text
        deadline = time.monotonic() + 10
        while len(model.requests) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(model.requests) == 3
        after_forget_input = "\n".join(message.content for message in model.requests[2].messages)
        assert "concise answers" not in after_forget_input


def test_authenticated_agent_can_search_and_expand_cross_session_personal_memory(
    tmp_path: Path,
) -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from harness_core.contracts.models import (
        ModelToolCallBlockClosed,
        ToolProposal,
        ToolProposalReady,
    )
    from otakuneko_personal.contracts import (
        Evidence,
        MemoryChangeProposal,
        SourceRef,
        TrustedPersonalContext,
    )
    from otakuneko_personal.proposals import CurrentSourceAuthority
    from otakuneko_personal.service import PersonalMemoryService
    from otakuneko_personal_infrastructure.repository import PersonalRepository

    class SearchPersonalMemoryModel:
        capabilities = fake_model_capabilities()

        def __init__(self) -> None:
            self.requests: list[ModelRequest] = []
            self.search_result_ready = threading.Event()
            self.other_user_checked = threading.Event()
            self.memory_ref: str | None = None

        async def infer(self, request: ModelRequest) -> ModelResponse:
            raise AssertionError("the scripted model should stream")

        async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
            self.requests.append(request)
            call_number = len(self.requests)
            yield ModelStreamOpened(
                model_call_id=request.model_call_id,
                provider_id="personal-memory-native-tool-test",
                ordered_offset=0,
            )

            if call_number == 1:
                proposal = ToolProposal(
                    proposal_id="personal-memory-search-proposal",
                    capability_id="memory.search",
                    capability_version="1.0.0",
                    action_id="search",
                    arguments={
                        "query": "concise",
                        "filters": {},
                        "budget": {"max_results": 10, "token_budget": 2_000},
                    },
                )
                yield ModelToolCallBlockClosed(
                    model_call_id=request.model_call_id,
                    proposal_index=0,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=1,
                )
                yield ToolProposalReady(
                    model_call_id=request.model_call_id,
                    proposal_index=0,
                    proposal=proposal,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=2,
                )
                yield ModelCompleted(
                    model_call_id=request.model_call_id,
                    response=ModelResponse(
                        model_call_id=request.model_call_id,
                        provider_id="personal-memory-native-tool-test",
                        model_id="scripted-v1",
                        decision=ModelDecision(
                            kind=DecisionKind.INVOKE,
                            proposals=(proposal,),
                        ),
                        finish_reason=FinishReason.TOOL_PROPOSALS,
                    ),
                    ordered_offset=3,
                )
                return

            if call_number == 2:
                tool_results = "\n".join(
                    message.content
                    for message in request.messages
                    if message.source.kind.value == "tool_result"
                )
                assert "concise answers" in tool_results, tool_results
                assert "memory:" in tool_results, tool_results
                self.search_result_ready.set()
                assert self.memory_ref is not None
                proposal = ToolProposal(
                    proposal_id="personal-memory-expand-proposal",
                    capability_id="memory.expand",
                    capability_version="1.0.0",
                    action_id="expand",
                    arguments={
                        "ref": self.memory_ref,
                        "depth": 2,
                        "budget": {"token_budget": 2_000},
                    },
                )
                yield ModelToolCallBlockClosed(
                    model_call_id=request.model_call_id,
                    proposal_index=0,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=1,
                )
                yield ToolProposalReady(
                    model_call_id=request.model_call_id,
                    proposal_index=0,
                    proposal=proposal,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=2,
                )
                yield ModelCompleted(
                    model_call_id=request.model_call_id,
                    response=ModelResponse(
                        model_call_id=request.model_call_id,
                        provider_id="personal-memory-native-tool-test",
                        model_id="scripted-v1",
                        decision=ModelDecision(
                            kind=DecisionKind.INVOKE,
                            proposals=(proposal,),
                        ),
                        finish_reason=FinishReason.TOOL_PROPOSALS,
                    ),
                    ordered_offset=3,
                )
                return

            if call_number == 3:
                tool_results = "\n".join(
                    message.content
                    for message in request.messages
                    if message.source.kind.value == "tool_result"
                )
                assert "concise answers" in tool_results, tool_results
                assert "source_span" in tool_results, tool_results

            if call_number == 4:
                model_input = "\n".join(message.content for message in request.messages)
                assert "concise answers" not in model_input
                assert self.memory_ref is not None
                proposal = ToolProposal(
                    proposal_id="other-user-personal-memory-expand-proposal",
                    capability_id="memory.expand",
                    capability_version="1.0.0",
                    action_id="expand",
                    arguments={
                        "ref": self.memory_ref,
                        "depth": 2,
                        "budget": {"token_budget": 2_000},
                    },
                )
                yield ModelToolCallBlockClosed(
                    model_call_id=request.model_call_id,
                    proposal_index=0,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=1,
                )
                yield ToolProposalReady(
                    model_call_id=request.model_call_id,
                    proposal_index=0,
                    proposal=proposal,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=2,
                )
                yield ModelCompleted(
                    model_call_id=request.model_call_id,
                    response=ModelResponse(
                        model_call_id=request.model_call_id,
                        provider_id="personal-memory-native-tool-test",
                        model_id="scripted-v1",
                        decision=ModelDecision(
                            kind=DecisionKind.INVOKE,
                            proposals=(proposal,),
                        ),
                        finish_reason=FinishReason.TOOL_PROPOSALS,
                    ),
                    ordered_offset=3,
                )
                return

            if call_number == 5:
                tool_results = "\n".join(
                    message.content
                    for message in request.messages
                    if message.source.kind.value == "tool_result"
                )
                assert "concise answers" not in tool_results, tool_results
                self.other_user_checked.set()

            yield ModelCompleted(
                model_call_id=request.model_call_id,
                response=ModelResponse(
                    model_call_id=request.model_call_id,
                    provider_id="personal-memory-native-tool-test",
                    model_id="scripted-v1",
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content=(
                                "The saved preference is concise answers."
                                if call_number == 3
                                else "I could not verify an accessible memory."
                            ),
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
                ordered_offset=1,
            )

    model = SearchPersonalMemoryModel()
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_model=model,
    )
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Memory Search Owner"},
        )
        assert setup.status_code == 201, setup.text
        user = setup.json()["user"]
        source_session = _create_agent_session(client, "personal-search-source-session")
        composition = app.state.agent_composition
        assert composition is not None
        source_entry_id = "synthetic-search-source:user"
        source_entry = TranscriptEntry(
            entry_id=source_entry_id,
            run_id="synthetic-search-source",
            role=MessageRole.USER,
            content="Please remember that I prefer concise answers.",
        )
        composition.transcript.append(source_session, source_entry)

        received_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        trusted_context = TrustedPersonalContext(
            actor_ref=user["user_id"],
            tenant_id=user["tenant_id"],
            subject_ref=user["user_id"],
            authorization_ref="synthetic-native-personal-search",
            authorization_version=1,
            scopes=frozenset(
                {
                    "personal.types.manage",
                    "personal.memory.write",
                    "personal.memory.write.user_asserted",
                    "personal.memory.read",
                    "personal.memory.search",
                    "session:read",
                }
            ),
            audit_ref="synthetic-native-personal-search",
            received_at=received_at,
        )
        source = SourceRef(
            schema_version="1.0",
            tenant_id=user["tenant_id"],
            source_ref_id=str(uuid4()),
            subject_ref=user["user_id"],
            owner_service="session",
            source_kind="conversation_entry",
            source_id=source_entry_id,
            source_version=source_entry.source_version,
            access_scope="session:read",
            occurred_at=None,
            observed_at=received_at,
            source_updated_at=None,
            audit_ref="synthetic-native-search-source",
        )
        evidence = Evidence(
            schema_version="1.0",
            evidence_id=str(uuid4()),
            tenant_id=user["tenant_id"],
            subject_ref=user["user_id"],
            source_ref_id=source.source_ref_id,
            source_span_ref=source_entry_id,
            relation="support",
            excerpt_or_digest="Please remember that I prefer concise answers.",
            valid_status="valid",
            version=1,
            registered_at=received_at,
            audit_ref="synthetic-native-search-evidence",
        )

        class SourceAuthority(CurrentSourceAuthority):
            def current_source_version(
                self, context: TrustedPersonalContext, checked_source: SourceRef
            ) -> str | None:
                if (
                    context.subject_ref != user["user_id"]
                    or checked_source.source_ref_id != source.source_ref_id
                ):
                    return None
                return source.source_version

        repository = PersonalRepository(app.state.backend_services.personal_learning.database)
        repository.add_source(source)
        repository.add_evidence(evidence)
        memory = PersonalMemoryService(repository, source_authority=SourceAuthority())
        memory.register_builtin_types(trusted_context)
        memory_id = str(uuid4())
        receipt = memory.apply_user_statement(
            trusted_context,
            MemoryChangeProposal(
                schema_version="1.0",
                operation="create",
                memory_id=memory_id,
                type_id="preference",
                type_version=1,
                payload={"topic": "response style", "preference": "concise answers"},
                source_refs=(source.source_ref_id,),
                evidence_refs=(evidence.evidence_id,),
                applicability={},
                expected_version=0,
                operation_key="synthetic-native-search-memory",
                assertion_origin="user_statement",
            ),
        )
        assert receipt.memory_version == 1
        model.memory_ref = f"memory:{memory_id}"

        read_session = _create_agent_session(client, "personal-memory-native-search-session")
        accepted = client.post(
            f"/api/v2/agent/sessions/{read_session}/runs",
            headers={"Idempotency-Key": "personal-memory-native-search-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "personal-memory-native-search-run",
                "input": {"text": "How should I format my response?"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert accepted.status_code == 202, accepted.text
        run_id = accepted.json()["run_id"]
        if not model.search_result_ready.wait(timeout=3):
            latest = client.get(f"/api/v2/agent/sessions/{read_session}/runs/{run_id}")
            assert client.portal is not None
            events = client.portal.call(app.state.agent_composition.journal.list_events, run_id)
            pytest.fail(
                "native memory search did not return; "
                f"model calls={len(model.requests)}, Run={latest.text}, "
                f"events={[(event.event_type, event.payload) for event in events]}"
            )
        deadline = time.monotonic() + 3
        status: dict[str, Any] = {}
        while time.monotonic() < deadline:
            response = client.get(f"/api/v2/agent/sessions/{read_session}/runs/{run_id}")
            assert response.status_code == 200, response.text
            status = response.json()
            if status["status"] in {"succeeded", "failed", "cancelled"}:
                break
            time.sleep(0.01)
        assert status["status"] == "succeeded", status
        deadline = time.monotonic() + 3
        while len(model.requests) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(model.requests) == 3
        tool_definitions = {
            definition.capability_id for definition in model.requests[0].tool_definitions
        }
        assert "memory.search" in tool_definitions
        assert "memory.expand" in tool_definitions

        other_user_id = str(uuid4())
        with app.state.backend_services.repositories.transaction() as tx:
            tx.create_user(
                other_user_id,
                user["tenant_id"],
                "Synthetic Other Memory Reader",
                datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            )
        other_cookie = app.state.backend_services.identity._issue_session(
            other_user_id, "integration_test"
        )
        client.cookies.set("otakuneko_session", other_cookie)
        other_session = _create_agent_session(client, "personal-memory-other-native-search")
        other_run = client.post(
            f"/api/v2/agent/sessions/{other_session}/runs",
            headers={"Idempotency-Key": "personal-memory-other-native-expand-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "personal-memory-other-native-expand-run",
                "input": {"text": "What preference did I mention before?"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert other_run.status_code == 202, other_run.text
        assert model.other_user_checked.wait(timeout=3), "cross-user expand should not return data"
        deadline = time.monotonic() + 3
        other_status: dict[str, Any] = {}
        while time.monotonic() < deadline:
            response = client.get(
                f"/api/v2/agent/sessions/{other_session}/runs/{other_run.json()['run_id']}"
            )
            assert response.status_code == 200, response.text
            other_status = response.json()
            if other_status["status"] in {"succeeded", "failed", "cancelled"}:
                break
            time.sleep(0.01)
        assert other_status["status"] == "succeeded", other_status


def test_authenticated_agent_can_write_explicit_personal_memory_with_online_off(
    tmp_path: Path,
) -> None:
    from harness_core.contracts.models import (
        ModelStreamOpened,
        ModelToolCallBlockClosed,
        ToolProposal,
        ToolProposalReady,
    )
    from otakuneko_personal_infrastructure.repository import PersonalRepository

    class ProposalThenFinalModel:
        capabilities = fake_model_capabilities()

        def __init__(self) -> None:
            self.requests: list[ModelRequest] = []
            self.proposal_ready = threading.Event()
            self.complete_first_call = threading.Event()

        async def infer(self, request: ModelRequest) -> ModelResponse:
            raise AssertionError("the scripted model should stream")

        async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
            self.requests.append(request)
            yield ModelStreamOpened(
                model_call_id=request.model_call_id,
                provider_id="personal-memory-write-http-test",
                ordered_offset=0,
            )
            if len(self.requests) == 1:
                proposal = ToolProposal(
                    proposal_id="personal-memory-proposal-1",
                    capability_id="personal.memory.propose",
                    capability_version="1.0.0",
                    action_id="propose",
                    arguments={
                        "operation": "create",
                        "memory_id": "11111111-1111-4111-8111-111111111111",
                        "type_id": "preference",
                        "type_version": 1,
                        "payload": {
                            "topic": "response style",
                            "preference": "concise answers",
                        },
                        "source_refs": ["model-forged-source"],
                        "evidence_refs": ["model-forged-evidence"],
                        "applicability": {},
                        "expected_version": 0,
                    },
                )
                yield ModelToolCallBlockClosed(
                    model_call_id=request.model_call_id,
                    proposal_index=0,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=1,
                )
                yield ToolProposalReady(
                    model_call_id=request.model_call_id,
                    proposal_index=0,
                    proposal=proposal,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=2,
                )
                self.proposal_ready.set()
                await asyncio.to_thread(self.complete_first_call.wait, 5)
                yield ModelCompleted(
                    model_call_id=request.model_call_id,
                    response=ModelResponse(
                        model_call_id=request.model_call_id,
                        provider_id="personal-memory-write-http-test",
                        model_id="scripted-v1",
                        decision=ModelDecision(
                            kind=DecisionKind.INVOKE,
                            proposals=(proposal,),
                        ),
                        finish_reason=FinishReason.TOOL_PROPOSALS,
                    ),
                    ordered_offset=3,
                )
                return

            yield ModelCompleted(
                model_call_id=request.model_call_id,
                response=ModelResponse(
                    model_call_id=request.model_call_id,
                    provider_id="personal-memory-write-http-test",
                    model_id="scripted-v1",
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="I recorded that preference.",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
                ordered_offset=1,
            )

    model = ProposalThenFinalModel()
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_model=model,
    )
    try:
        with _client(app) as client:
            setup = client.post(
                "/api/v2/auth/setup",
                headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
                json={"display_name": "Synthetic Memory Owner"},
            )
            assert setup.status_code == 201, setup.text
            user = setup.json()["user"]
            repository = PersonalRepository(app.state.backend_services.personal_learning.database)
            assert repository.get_type("preference", 1) is not None

            settings_response = client.get("/api/v2/personal/learning-settings")
            assert settings_response.status_code == 200, settings_response.text
            settings = settings_response.json()["settings"]
            disabled = client.patch(
                "/api/v2/personal/learning-settings",
                headers={"Idempotency-Key": "online-off-before-explicit-write"},
                json={
                    "expected_version": settings["version"],
                    "changes": {"online_enabled": False},
                    "informed": False,
                },
            )
            assert disabled.status_code == 200, disabled.text
            assert disabled.json()["settings"]["online_enabled"] is False

            session_id = _create_agent_session(client, "personal-explicit-write-session")
            accepted = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": "personal-explicit-write-run"},
                json={
                    "schema_version": "1.0",
                    "client_request_id": "personal-explicit-write-run",
                    "input": {"text": "请记住我偏好简洁回答。"},
                    "model": _TEST_MODEL_TARGET,
                },
            )
            assert accepted.status_code == 202, accepted.text
            run_id = accepted.json()["run_id"]
            assert model.proposal_ready.wait(timeout=2), "Fake Model did not propose memory"

            deadline = time.monotonic() + 2
            pending: dict[str, Any] = {}
            while time.monotonic() < deadline:
                response = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
                assert response.status_code == 200, response.text
                pending = response.json()
                if pending.get("pending_approval_ref") is not None:
                    break
                time.sleep(0.01)
            approval_id = pending.get("pending_approval_ref")
            assert isinstance(approval_id, str), pending
            stale_version = pending["state_version"]

            model.complete_first_call.set()
            deadline = time.monotonic() + 2
            latest = pending
            while time.monotonic() < deadline:
                response = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
                latest = response.json()
                if latest["state_version"] > stale_version:
                    break
                time.sleep(0.01)
            assert latest["state_version"] > stale_version, latest

            stale_approval = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/approvals/{approval_id}",
                headers={"Idempotency-Key": "personal-stale-approval"},
                json={
                    "schema_version": "1.0",
                    "command_id": "personal-stale-approval",
                    "expected_state_version": stale_version,
                    "decision": "approve",
                },
            )
            assert stale_approval.status_code == 409, stale_approval.text

            approved = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/approvals/{approval_id}",
                headers={"Idempotency-Key": "personal-current-approval"},
                json={
                    "schema_version": "1.0",
                    "command_id": "personal-current-approval",
                    "expected_state_version": latest["state_version"],
                    "decision": "approve",
                },
            )
            assert approved.status_code == 200, approved.text

            waiting = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
            assert waiting.status_code == 200, waiting.text
            assert waiting.json().get("pending_approval_ref") == approval_id
            resumed = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/resume",
                headers={"Idempotency-Key": "personal-write-resume"},
                json={
                    "schema_version": "1.0",
                    "command_id": "personal-write-resume",
                    "expected_state_version": waiting.json()["state_version"],
                    "model": _TEST_MODEL_TARGET,
                },
            )
            assert resumed.status_code == 200, resumed.text

            deadline = time.monotonic() + 3
            completed = resumed.json()
            while time.monotonic() < deadline:
                response = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
                completed = response.json()
                if completed["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(0.01)
            assert completed["status"] == "succeeded", completed
            assert len(model.requests) == 2

            memory = repository.get_memory(
                user["tenant_id"], user["user_id"], "11111111-1111-4111-8111-111111111111"
            )
            assert memory is not None
            assert memory.assertion_origin == "user_statement"
            assert memory.source_refs and "model-forged-source" not in memory.source_refs
            assert memory.evidence_refs and "model-forged-evidence" not in memory.evidence_refs

            second_session = _create_agent_session(client, "personal-explicit-readback-session")
            readback = client.post(
                f"/api/v2/agent/sessions/{second_session}/runs",
                headers={"Idempotency-Key": "personal-explicit-readback-run"},
                json={
                    "schema_version": "1.0",
                    "client_request_id": "personal-explicit-readback-run",
                    "input": {"text": "How should you format the answer?"},
                    "model": _TEST_MODEL_TARGET,
                },
            )
            assert readback.status_code == 202, readback.text
            deadline = time.monotonic() + 2
            while len(model.requests) < 3 and time.monotonic() < deadline:
                time.sleep(0.01)
            assert len(model.requests) == 3
            readback_input = "\n".join(message.content for message in model.requests[2].messages)
            assert "concise answers" in readback_input
    finally:
        model.complete_first_call.set()


def test_personal_memory_management_lists_updates_and_forgets_owner_records(
    tmp_path: Path,
) -> None:
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    app = create_app(config=_secure_agent_config(tmp_path / "personal-management.sqlite3"))
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Memory Manager"},
        )
        assert setup.status_code == 201, setup.text
        user = setup.json()["user"]
        owner_cookie = client.cookies.get("otakuneko_session")
        assert owner_cookie is not None

        preferences = client.get("/api/v2/personal/memories?type_id=preference")
        assert preferences.status_code == 200, preferences.text
        assert preferences.json()["items"] == []

        preference_create = client.post(
            "/api/v2/personal/memories",
            headers={"Idempotency-Key": "ui-preference-create"},
            json={
                "type_id": "preference",
                "payload": {"topic": "response style", "preference": "concise answers"},
            },
        )
        assert preference_create.status_code == 201, preference_create.text
        preference = preference_create.json()["memory"]
        assert preference["assertion_origin"] == "user_statement"
        assert preference["version"] == 1

        note_create = client.post(
            "/api/v2/personal/memories",
            headers={"Idempotency-Key": "ui-note-create"},
            json={
                "type_id": "temporary_note",
                "payload": {"statement": "Use the short answer format for this project."},
                "valid_until": (datetime.now(UTC) + timedelta(hours=8))
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z"),
            },
        )
        assert note_create.status_code == 201, note_create.text
        note = note_create.json()["memory"]
        assert note["type_id"] == "temporary_note"
        assert note["version"] == 1

        owner_notes = client.get("/api/v2/personal/memories?type_id=temporary_note")
        assert owner_notes.status_code == 200, owner_notes.text
        assert [item["memory_id"] for item in owner_notes.json()["items"]] == [note["memory_id"]]

        corrected = client.patch(
            f"/api/v2/personal/memories/{preference['memory_id']}",
            headers={"Idempotency-Key": "ui-preference-correction"},
            json={
                "expected_version": 1,
                "payload": {"topic": "response style", "preference": "bullet points"},
            },
        )
        assert corrected.status_code == 200, corrected.text
        assert corrected.json()["memory"]["payload"]["preference"] == "bullet points"
        assert corrected.json()["memory"]["version"] == 2

        extended_until = (datetime.now(UTC) + timedelta(days=2)).replace(microsecond=0)
        stale_reschedule = client.patch(
            f"/api/v2/personal/memories/{note['memory_id']}",
            headers={"Idempotency-Key": "ui-note-stale-reschedule"},
            json={
                "expected_version": 0,
                "valid_until": extended_until.isoformat().replace("+00:00", "Z"),
            },
        )
        assert stale_reschedule.status_code == 409, stale_reschedule.text
        assert stale_reschedule.json()["error"]["current_revision"] == 1

        rescheduled = client.patch(
            f"/api/v2/personal/memories/{note['memory_id']}",
            headers={"Idempotency-Key": "ui-note-reschedule"},
            json={
                "expected_version": 1,
                "valid_until": extended_until.isoformat().replace("+00:00", "Z"),
            },
        )
        assert rescheduled.status_code == 200, rescheduled.text
        assert rescheduled.json()["memory"]["version"] == 2
        assert rescheduled.json()["memory"]["valid_until"] == extended_until.isoformat().replace(
            "+00:00", "Z"
        )

        other_user_id = str(uuid4())
        with app.state.backend_services.repositories.transaction() as tx:
            tx.create_user(
                other_user_id,
                user["tenant_id"],
                "Synthetic Other Note Owner",
                datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            )
        other_cookie = app.state.backend_services.identity._issue_session(
            other_user_id, "integration_test"
        )
        client.cookies.set("otakuneko_session", other_cookie)
        isolated = client.get("/api/v2/personal/memories?type_id=temporary_note")
        assert isolated.status_code == 200, isolated.text
        assert isolated.json()["items"] == []

        client.cookies.set("otakuneko_session", owner_cookie)
        stale_forget = client.request(
            "DELETE",
            f"/api/v2/personal/memories/{note['memory_id']}",
            headers={"Idempotency-Key": "ui-note-stale-forget"},
            json={"expected_version": 1},
        )
        assert stale_forget.status_code == 409, stale_forget.text
        forgotten = client.request(
            "DELETE",
            f"/api/v2/personal/memories/{note['memory_id']}",
            headers={"Idempotency-Key": "ui-note-forget"},
            json={"expected_version": 2},
        )
        assert forgotten.status_code == 200, forgotten.text
        assert forgotten.json()["revoked_memory_ids"] == [note["memory_id"]]
        after_forget = client.get("/api/v2/personal/memories?type_id=temporary_note")
        assert after_forget.status_code == 200, after_forget.text
        assert after_forget.json()["items"] == []


def test_saved_preference_and_temporary_note_are_prioritized_across_sessions(
    tmp_path: Path,
) -> None:
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from harness_core.contracts.models import ModelTextDelta

    class CapturingModel:
        capabilities = fake_model_capabilities()

        def __init__(self) -> None:
            self.requests: list[ModelRequest] = []
            self.completed = threading.Event()

        async def infer(self, request: ModelRequest) -> ModelResponse:
            raise AssertionError("the scripted model should stream")

        async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
            self.requests.append(request)
            yield ModelStreamOpened(
                model_call_id=request.model_call_id,
                provider_id="personal-priority-test",
                ordered_offset=0,
            )
            yield ModelTextDelta(
                model_call_id=request.model_call_id,
                text="I will follow your saved preferences.",
                ordered_offset=1,
            )
            yield ModelCompleted(
                model_call_id=request.model_call_id,
                response=ModelResponse(
                    model_call_id=request.model_call_id,
                    provider_id="personal-priority-test",
                    model_id="scripted-v1",
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="I will follow your saved preferences.",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
                ordered_offset=2,
            )
            self.completed.set()

    model = CapturingModel()
    app = create_app(
        config=_secure_agent_config(tmp_path / "personal-priority.sqlite3"),
        agent_model=model,
    )
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Priority Owner"},
        )
        assert setup.status_code == 201, setup.text
        user = setup.json()["user"]
        owner_cookie = client.cookies.get("otakuneko_session")
        assert owner_cookie is not None

        preference_response = client.post(
            "/api/v2/personal/memories",
            headers={"Idempotency-Key": "priority-owner-preference"},
            json={
                "type_id": "preference",
                "payload": {"topic": "format", "preference": "always use bullet points"},
            },
        )
        assert preference_response.status_code == 201, preference_response.text
        note_response = client.post(
            "/api/v2/personal/memories",
            headers={"Idempotency-Key": "priority-owner-note"},
            json={
                "type_id": "temporary_note",
                "payload": {"statement": "For this project, keep answers under five lines."},
                "valid_until": (datetime.now(UTC) + timedelta(hours=12))
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z"),
            },
        )
        assert note_response.status_code == 201, note_response.text
        preference_id = preference_response.json()["memory"]["memory_id"]
        note = note_response.json()["memory"]

        def run_for_current_user(key: str) -> str:
            model.completed.clear()
            session_id = _create_agent_session(client, f"personal-priority-{key}")
            accepted = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": f"personal-priority-run-{key}"},
                json={
                    "schema_version": "1.0",
                    "client_request_id": f"personal-priority-run-{key}",
                    "input": {"text": "Please help with this project."},
                    "model": _TEST_MODEL_TARGET,
                },
            )
            assert accepted.status_code == 202, accepted.text
            assert model.completed.wait(timeout=10), "Fake Model was not called"
            return "\n".join(message.content for message in model.requests[-1].messages)

        first_context = run_for_current_user("owner-first")
        preference_marker = "【基本偏好】"
        note_marker = "【临时便签"
        assert preference_marker in first_context
        assert note_marker in first_context
        assert "always use bullet points" in first_context
        assert "For this project, keep answers under five lines." in first_context
        assert first_context.index(preference_marker) < first_context.index(note_marker)

        other_user_id = str(uuid4())
        with app.state.backend_services.repositories.transaction() as tx:
            tx.create_user(
                other_user_id,
                user["tenant_id"],
                "Synthetic Other Priority Owner",
                datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            )
        other_cookie = app.state.backend_services.identity._issue_session(
            other_user_id, "integration_test"
        )
        client.cookies.set("otakuneko_session", other_cookie)
        other_context = run_for_current_user("other-user")
        assert "always use bullet points" not in other_context
        assert "For this project, keep answers under five lines." not in other_context

        client.cookies.set("otakuneko_session", owner_cookie)
        forgotten = client.request(
            "DELETE",
            f"/api/v2/personal/memories/{note['memory_id']}",
            headers={"Idempotency-Key": "priority-owner-note-forget"},
            json={"expected_version": note["version"]},
        )
        assert forgotten.status_code == 200, forgotten.text
        after_forget_context = run_for_current_user("owner-after-forget")
        assert "always use bullet points" in after_forget_context
        assert "For this project, keep answers under five lines." not in after_forget_context
        assert preference_id in after_forget_context
