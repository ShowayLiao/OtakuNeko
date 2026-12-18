from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _config

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.model.credentials import current_model_credential, use_model_credential
from harness_adapters.model.targets import (
    ModelTarget,
    current_model_target,
    use_model_target,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamOpened,
    ModelTextDelta,
)
from harness_core.contracts.session import CommandActor
from harness_core.ports.models import ModelGateway
from otakuneko_backend.composition import build_browser_agent
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app

_PROXY_SECRET = "synthetic-frontend-proxy-secret-with-32-bytes"
_MODEL_TARGET = {"name": "fixture-model", "endpoint": "https://provider.example/v1"}


class _ScriptedChatModel(ModelGateway):
    capabilities = fake_model_capabilities()

    def __init__(self, *, release: threading.Event | None = None) -> None:
        self.requests: list[ModelRequest] = []
        self.credentials: list[str | None] = []
        self.targets: list[ModelTarget | None] = []
        self.started = threading.Event()
        self.both_started = threading.Event()
        self.release = release

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("browser Agent must use the streaming model path")

    async def stream_control(self, request: ModelRequest):
        self.requests.append(request)
        self.credentials.append(current_model_credential())
        self.targets.append(current_model_target())
        self.started.set()
        if len(self.credentials) >= 2:
            self.both_started.set()
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="browser-agent-test",
            ordered_offset=0,
        )
        yield ModelTextDelta(
            model_call_id=request.model_call_id,
            text="visible before completion",
            ordered_offset=1,
        )
        if self.release is not None:
            await asyncio.to_thread(self.release.wait, 3)
        answer = f"synthetic answer {len(self.requests)}"
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="browser-agent-test",
                model_id="fixture-model",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content=answer),
                ),
                finish_reason=FinishReason.STOP,
            ),
            ordered_offset=2,
        )


def _agent_config(tmp_path: Path):
    return replace(
        _config(tmp_path / "business.sqlite3"),
        agent_data_dir=tmp_path / "browser-agent",
        public_origin="https://localhost:3443",
        frontend_proxy_secret=_PROXY_SECRET,
        allow_local_auth_via_proxy=True,
        agent_model_endpoints=(
            "https://provider.example/v1",
            "https://provider-1.example/v1",
            "https://provider-2.example/v1",
        ),
    )


def _client(app) -> TestClient:
    return TestClient(
        app,
        client=("127.0.0.1", 43120),
        base_url="https://localhost:3443",
        headers={
            "Origin": "https://localhost:3443",
            "X-OtakuNeko-Frontend-Proxy-Secret": _PROXY_SECRET,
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


def _wait_for_terminal(client: TestClient, session_id: str, run_id: str) -> dict[str, object]:
    for _ in range(100):
        response = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        assert response.status_code == 200
        status = response.json()
        if status["status"] in {"succeeded", "failed", "cancelled", "timed_out"}:
            return status
        time.sleep(0.01)
    raise AssertionError("scripted browser Agent run did not reach a terminal state")


def test_configured_business_entry_streams_byok_and_restores_sqlite_transcript(
    tmp_path: Path,
) -> None:
    model = _ScriptedChatModel()
    config = _agent_config(tmp_path)
    app = create_app(config=config, agent_model=model)
    with _client(app) as client:
        owner_session = _setup_owner(client)
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "browser-session-1"},
            json={},
        )
        assert created.status_code == 201
        session_id = created.json()["session_id"]

        first = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={
                "Idempotency-Key": "browser-run-1",
                "X-Model-Credential": "SYNTHETIC_BYOK_CANARY_ONE",
            },
            json={
                "schema_version": "1.0",
                "client_request_id": "browser-run-1",
                "input": {"text": "remember the first test fact"},
                "model": _MODEL_TARGET,
            },
        )
        assert first.status_code == 202
        run_id = first.json()["run_id"]
        status = _wait_for_terminal(client, session_id, run_id)
        assert status["status"] == "succeeded", status.get("safe_error_code")

        stream = client.get(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/events?after=0",
            headers={"Accept": "text/event-stream"},
        )
        assert stream.status_code == 200
        assert "visible before completion" in stream.text
        assert "SYNTHETIC_BYOK_CANARY_ONE" not in stream.text
        assert any(
            line.startswith("data: ") and '"sequence":null' in line
            for line in stream.text.splitlines()
        )

        second = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={
                "Idempotency-Key": "browser-run-2",
                "X-Model-Credential": "SYNTHETIC_BYOK_CANARY_TWO",
            },
            json={
                "schema_version": "1.0",
                "client_request_id": "browser-run-2",
                "input": {"text": "continue the conversation"},
                "model": _MODEL_TARGET,
            },
        )
        assert second.status_code == 202
        _wait_for_terminal(client, session_id, second.json()["run_id"])

    assert model.credentials == [
        "SYNTHETIC_BYOK_CANARY_ONE",
        "SYNTHETIC_BYOK_CANARY_TWO",
    ]
    normalized_target = ModelTarget("https://provider.example/v1", "fixture-model")
    assert model.targets == [normalized_target, normalized_target]
    assert any(
        message.content == "remember the first test fact" for message in model.requests[1].messages
    ), model.requests[1].messages

    for database in config.agent_data_dir.rglob("*.sqlite3"):
        assert b"SYNTHETIC_BYOK_CANARY" not in database.read_bytes()

    restored_model = _ScriptedChatModel()
    restored_app = create_app(config=config, agent_model=restored_model)
    with _client(restored_app) as client:
        client.cookies.set("otakuneko_session", owner_session)
        sessions = client.get("/api/v2/agent/sessions")
        assert sessions.status_code == 200
        restored_session_id = sessions.json()["items"][0]["session_id"]
        transcript = client.get(f"/api/v2/agent/sessions/{restored_session_id}/transcript")
        assert transcript.status_code == 200
        assert [entry["role"] for entry in transcript.json()["entries"]] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]


def test_missing_key_and_same_key_replay_do_not_create_or_rebind_a_run(tmp_path: Path) -> None:
    release = threading.Event()
    model = _ScriptedChatModel(release=release)
    app = create_app(config=_agent_config(tmp_path), agent_model=model)
    try:
        with _client(app) as client:
            _setup_owner(client)
            created = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "browser-session-2"},
                json={},
            )
            session_id = created.json()["session_id"]
            body = {
                "schema_version": "1.0",
                "client_request_id": "browser-run-replay",
                "input": {"text": "deduplicate this request"},
                "model": _MODEL_TARGET,
            }

            missing = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": "browser-run-replay"},
                json=body,
            )
            assert missing.status_code == 401
            assert missing.json() == {"error": {"code": "authentication_required"}}
            empty_transcript = client.get(f"/api/v2/agent/sessions/{session_id}/transcript")
            assert empty_transcript.json()["entries"] == []

            first = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={
                    "Idempotency-Key": "browser-run-replay",
                    "X-Model-Credential": "SYNTHETIC_ORIGINAL_CREDENTIAL",
                },
                json=body,
            )
            assert first.status_code == 202
            assert model.started.wait(1)

            replay = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={
                    "Idempotency-Key": "browser-run-replay",
                    "X-Model-Credential": "SYNTHETIC_REPLACEMENT_CREDENTIAL",
                },
                json=body,
            )
            assert replay.status_code == 202
            assert replay.json()["run_id"] == first.json()["run_id"]
            assert model.credentials == ["SYNTHETIC_ORIGINAL_CREDENTIAL"]

            release.set()
            status = _wait_for_terminal(client, session_id, first.json()["run_id"])
            assert status["status"] == "succeeded", status.get("safe_error_code")
    finally:
        release.set()

    for database in _agent_config(tmp_path).agent_data_dir.rglob("*.sqlite3"):
        payload = database.read_bytes()
        assert b"SYNTHETIC_ORIGINAL_CREDENTIAL" not in payload
        assert b"SYNTHETIC_REPLACEMENT_CREDENTIAL" not in payload


def test_concurrent_runs_keep_their_model_credentials_isolated(tmp_path: Path) -> None:
    release = threading.Event()
    model = _ScriptedChatModel(release=release)
    app = create_app(config=_agent_config(tmp_path), agent_model=model)
    try:
        with _client(app) as client:
            _setup_owner(client)
            sessions = [
                client.post(
                    "/api/v2/agent/sessions",
                    headers={"Idempotency-Key": f"concurrent-session-{index}"},
                    json={},
                )
                for index in (1, 2)
            ]
            assert all(response.status_code == 201 for response in sessions)
            session_ids = [response.json()["session_id"] for response in sessions]

            runs = [
                client.post(
                    f"/api/v2/agent/sessions/{session_id}/runs",
                    headers={
                        "Idempotency-Key": f"concurrent-run-{index}",
                        "X-Model-Credential": f"SYNTHETIC_CONCURRENT_KEY_{index}",
                    },
                    json={
                        "schema_version": "1.0",
                        "client_request_id": f"concurrent-run-{index}",
                        "input": {"text": f"parallel request {index}"},
                        "model": {
                            "name": "fixture-model",
                            "endpoint": f"https://provider-{index}.example/v1",
                        },
                    },
                )
                for index, session_id in enumerate(session_ids, start=1)
            ]
            assert all(response.status_code == 202 for response in runs)
            assert model.both_started.wait(1)
            assert model.credentials == [
                "SYNTHETIC_CONCURRENT_KEY_1",
                "SYNTHETIC_CONCURRENT_KEY_2",
            ]
            assert model.targets == [
                ModelTarget("https://provider-1.example/v1", "fixture-model"),
                ModelTarget("https://provider-2.example/v1", "fixture-model"),
            ]

            release.set()
            terminal = [
                _wait_for_terminal(client, session_id, run.json()["run_id"])
                for session_id, run in zip(session_ids, runs, strict=True)
            ]
            assert all(status["status"] == "succeeded" for status in terminal)
    finally:
        release.set()

    for database in _agent_config(tmp_path).agent_data_dir.rglob("*.sqlite3"):
        payload = database.read_bytes()
        assert b"SYNTHETIC_CONCURRENT_KEY_1" not in payload
        assert b"SYNTHETIC_CONCURRENT_KEY_2" not in payload


def test_execution_task_clears_its_inherited_credential_after_run(tmp_path: Path) -> None:
    model = _ScriptedChatModel()
    app = create_app(config=_agent_config(tmp_path), agent_model=model)
    observed_after_execution: list[str | None] = []
    with _client(app) as client:
        _setup_owner(client)
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "credential-cleanup-session"},
            json={},
        )
        session_id = created.json()["session_id"]
        service = app.state.agent_composition.sessions
        original_execute = service._execute

        async def observe_execution(*args: Any, **kwargs: Any) -> Any:
            outcome = await original_execute(*args, **kwargs)
            observed_after_execution.append(current_model_credential())
            return outcome

        service._execute = observe_execution  # type: ignore[method-assign]
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={
                "Idempotency-Key": "credential-cleanup-run",
                "X-Model-Credential": "SYNTHETIC_TASK_CONTEXT_CREDENTIAL",
            },
            json={
                "schema_version": "1.0",
                "client_request_id": "credential-cleanup-run",
                "input": {"text": "clear the credential after this run"},
                "model": _MODEL_TARGET,
            },
        )
        assert accepted.status_code == 202
        status = _wait_for_terminal(client, session_id, accepted.json()["run_id"])
        assert status["status"] == "succeeded"

    assert observed_after_execution == [None]


def test_execution_task_clears_credential_when_history_projection_fails(
    tmp_path: Path,
) -> None:
    composition = build_browser_agent(
        _agent_config(tmp_path),
        model=_ScriptedChatModel(),
    )
    assert composition is not None
    service = composition.sessions
    cleaned_credentials: list[str | None] = []
    cleaned_targets: list[ModelTarget | None] = []
    original_cleanup = service._task_context_cleanup

    def observe_cleanup() -> None:
        cleaned_credentials.append(current_model_credential())
        cleaned_targets.append(current_model_target())
        original_cleanup()

    def fail_projection(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("synthetic history projection failure")

    service._task_context_cleanup = observe_cleanup
    service._project_history = fail_projection  # type: ignore[method-assign]
    command = type(
        "SyntheticCommand",
        (),
        {
            "actor": CommandActor(
                principal_id="synthetic-owner",
                tenant_id="synthetic-tenant",
                session_id="synthetic-session",
            ),
            "request": type("Request", (), {"session_id": "synthetic-session"})(),
            "execution_context": type("ExecutionContext", (), {"run_id": "run-projection"})(),
        },
    )()

    target = ModelTarget("https://provider.example/v1", "fixture-model")

    async def invoke() -> None:
        with (
            use_model_credential("SYNTHETIC_PROJECTION_FAILURE_CREDENTIAL"),
            use_model_target(target),
            pytest.raises(RuntimeError, match="history projection failure"),
        ):
            await service._execute(
                command,
                history=(),
                session_history_access=None,
            )

    try:
        asyncio.run(invoke())
        assert cleaned_credentials == ["SYNTHETIC_PROJECTION_FAILURE_CREDENTIAL"]
        assert cleaned_targets == [target]
    finally:
        composition.close()


def test_explicit_resume_uses_the_new_credential_for_model_recovery(tmp_path: Path) -> None:
    model = _ScriptedChatModel()
    config = _agent_config(tmp_path)
    app = create_app(config=config, agent_model=model)
    with _client(app) as client:
        _setup_owner(client)
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": "resume-credential-session"},
            json={},
        )
        session_id = created.json()["session_id"]
        composition = app.state.agent_composition
        journal = composition.journal
        original_commit = journal.commit
        interrupted = threading.Event()
        tripped = False

        async def fail_before_first_model_start(commit: JournalCommit) -> Any:
            nonlocal tripped
            if not tripped and any(
                event.event_type == EventType.MODEL_STARTED.value for event in commit.events
            ):
                tripped = True
                interrupted.set()
                raise RuntimeError("synthetic interruption before the provider call")
            return await original_commit(commit)

        journal.commit = fail_before_first_model_start  # type: ignore[method-assign]
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={
                "Idempotency-Key": "resume-credential-run",
                "X-Model-Credential": "SYNTHETIC_PRE_INTERRUPT_CREDENTIAL",
            },
            json={
                "schema_version": "1.0",
                "client_request_id": "resume-credential-run",
                "input": {"text": "resume this interrupted model call"},
                "model": _MODEL_TARGET,
            },
        )
        assert accepted.status_code == 202
        run_id = accepted.json()["run_id"]
        assert interrupted.wait(1)
        for _ in range(100):
            if run_id not in composition.sessions._tasks:
                break
            time.sleep(0.01)
        status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        assert status.status_code == 200
        assert status.json()["status"] not in {
            "succeeded",
            "failed",
            "cancelled",
            "timed_out",
        }
        assert model.credentials == []

        resumed = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/resume",
            headers={
                "Idempotency-Key": "resume-credential-command",
                "X-Model-Credential": "SYNTHETIC_RESUME_CREDENTIAL",
            },
            json={
                "schema_version": "1.0",
                "command_id": "resume-credential-command",
                "expected_state_version": status.json()["state_version"],
                "model": _MODEL_TARGET,
            },
        )
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "succeeded"
        assert model.credentials == ["SYNTHETIC_RESUME_CREDENTIAL"]
        assert model.targets == [ModelTarget("https://provider.example/v1", "fixture-model")]

    for database in config.agent_data_dir.rglob("*.sqlite3"):
        payload = database.read_bytes()
        assert b"SYNTHETIC_PRE_INTERRUPT_CREDENTIAL" not in payload
        assert b"SYNTHETIC_RESUME_CREDENTIAL" not in payload


def test_run_credential_is_rejected_on_untrusted_http(tmp_path: Path) -> None:
    model = _ScriptedChatModel()
    config = replace(
        _agent_config(tmp_path),
        frontend_proxy_secret=None,
        allow_local_auth_via_proxy=False,
    )
    app = create_app(config=config, agent_model=model)
    client = TestClient(
        app,
        client=("127.0.0.1", 43120),
        base_url="http://localhost:3443",
        headers={"Origin": "https://localhost:3443"},
    )
    with client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Owner"},
        )
        assert setup.status_code == 201
        owner_cookie = setup.cookies.get("otakuneko_session")
        assert owner_cookie
        created = client.post(
            "/api/v2/agent/sessions",
            headers={
                "Idempotency-Key": "insecure-channel-session",
                "Cookie": f"otakuneko_session={owner_cookie}",
            },
            json={},
        )
        assert created.status_code == 201
        run = client.post(
            f"/api/v2/agent/sessions/{created.json()['session_id']}/runs",
            headers={
                "Idempotency-Key": "insecure-channel-run",
                "Cookie": f"otakuneko_session={owner_cookie}",
                "X-Model-Credential": "SYNTHETIC_INSECURE_CHANNEL_CREDENTIAL",
            },
            json={
                "schema_version": "1.0",
                "client_request_id": "insecure-channel-run",
                "input": {"text": "must not reach the model"},
                "model": _MODEL_TARGET,
            },
        )

    assert run.status_code == 403
    assert run.json() == {"error": {"code": "secure_transport_required"}}
    assert not model.started.is_set()


def test_browser_agent_builds_from_the_sqlite_data_dir_and_requires_one_for_postgres(
    tmp_path: Path,
) -> None:
    sqlite_composition = build_browser_agent(_config(tmp_path / "business.sqlite3"))
    assert sqlite_composition is not None
    try:
        assert sqlite_composition.data_dir == tmp_path / "browser-agent"
    finally:
        sqlite_composition.close()

    postgres = BackendConfig(
        database_backend="postgresql",
        sqlite_path=None,
        postgres_dsn="postgresql://synthetic:synthetic@localhost/synthetic",
        local_setup_secret="test-only-setup-secret",
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
    )
    assert build_browser_agent(postgres) is None
