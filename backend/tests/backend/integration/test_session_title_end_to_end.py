from __future__ import annotations

import functools
import json
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient
from tests.backend.integration.test_browser_agent_byok import (
    _agent_config,
    _client,
    _ScriptedChatModel,
    _setup_owner,
    _wait_for_terminal,
)

from harness_application.sessions.titles import TitleJobStatus
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole
from otakuneko_backend.http_api import create_app

_TITLE = "端到端摘要标题"
_CREDENTIAL = "SYNTHETIC_TITLE_BYOK_CANARY"
_LEGACY_PROMPT = "旧会话里的第一个问题"


class _TitleStub:
    """Minimal OpenAI-compatible endpoint that stands in for the BYOK provider."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.authorizations: list[str | None] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def endpoint(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def __enter__(self) -> _TitleStub:
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler contract
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                stub.requests.append(body)
                stub.authorizations.append(self.headers.get("Authorization"))
                payload = json.dumps(
                    {"choices": [{"message": {"role": "assistant", "content": _TITLE}}]}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args: object) -> None:
                return

        return Handler


def _session_items(client: TestClient) -> list[dict[str, Any]]:
    response = client.get("/api/v2/agent/sessions")
    assert response.status_code == 200
    return response.json()["items"]


def _wait_for_title(client: TestClient, session_id: str, *, timeout: float = 10.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for item in _session_items(client):
            if item["session_id"] == session_id and item.get("title"):
                return item["title"]
        time.sleep(0.05)
    raise AssertionError(f"{session_id} never received a generated title")


def _in_loop(client: TestClient, func: Any, *args: Any, **kwargs: Any) -> Any:
    """The transcript connection belongs to the app's loop thread."""

    portal = client.portal
    assert portal is not None
    return portal.call(functools.partial(func, *args, **kwargs))


def _wait_for_job(client: TestClient, session_id: str) -> Any:
    transcript = client.app.state.agent_composition.transcript
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        job = _in_loop(client, transcript.title_jobs.get, session_id)
        if job is not None:
            return job
        time.sleep(0.05)
    raise AssertionError(f"{session_id} never received a title job")


def _start_run(client: TestClient, session_id: str, *, key: str, text: str, endpoint: str):
    return client.post(
        f"/api/v2/agent/sessions/{session_id}/runs",
        headers={"Idempotency-Key": key, "X-Model-Credential": _CREDENTIAL},
        json={
            "schema_version": "1.0",
            "client_request_id": key,
            "input": {"text": text},
            "model": {"name": "fixture-model", "endpoint": endpoint},
        },
    )


def test_a_committed_turn_generates_the_title_without_the_frontend(
    tmp_path: Path, monkeypatch: Any
) -> None:
    with _TitleStub() as stub:
        monkeypatch.setenv("HARNESS_TITLE_SCAN_PERIOD_SECONDS", "0.1")
        config = replace(_agent_config(tmp_path), agent_model_endpoints=(stub.endpoint,))
        app = create_app(config=config, agent_model=_ScriptedChatModel())
        with _client(app) as client:
            _setup_owner(client)
            created = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "title-e2e-session"},
                json={},
            )
            assert created.status_code == 201
            session_id = created.json()["session_id"]

            started = _start_run(
                client,
                session_id,
                key="title-e2e-run",
                text="推荐一部治愈系动画",
                endpoint=stub.endpoint,
            )
            assert started.status_code == 202
            status = _wait_for_terminal(client, session_id, started.json()["run_id"])
            assert status["status"] == "succeeded", status.get("safe_error_code")

            assert _wait_for_title(client, session_id) == _TITLE

    assert len(stub.requests) == 1
    body = stub.requests[0]
    assert body["model"] == "fixture-model"
    assert stub.authorizations[0] == f"Bearer {_CREDENTIAL}"
    assert "推荐一部治愈系动画" in body["messages"][1]["content"]
    for database in config.agent_data_dir.rglob("*.sqlite3"):
        assert _CREDENTIAL.encode() not in database.read_bytes()


def test_a_restart_backfills_an_untitled_session_once_model_access_is_seen(
    tmp_path: Path, monkeypatch: Any
) -> None:
    with _TitleStub() as stub:
        monkeypatch.setenv("HARNESS_TITLE_SCAN_PERIOD_SECONDS", "0.1")
        config = replace(_agent_config(tmp_path), agent_model_endpoints=(stub.endpoint,))
        app = create_app(config=config, agent_model=_ScriptedChatModel())
        with _client(app) as client:
            token = _setup_owner(client)
            legacy = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "title-legacy-session"},
                json={},
            ).json()["session_id"]
            idle = client.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": "title-idle-session"},
                json={},
            ).json()["session_id"]
            # A legacy row: the first turn is already committed but the title is not.
            transcript = client.app.state.agent_composition.transcript
            _in_loop(
                client,
                transcript.append_committed,
                legacy,
                TranscriptEntry(
                    entry_id="legacy-run:user",
                    run_id="legacy-run",
                    role=MessageRole.USER,
                    content=_LEGACY_PROMPT,
                ),
                committed_at="2026-11-20T00:00:00.000000Z",
                ensure_title_job=False,
            )
            _in_loop(
                client,
                transcript.append_committed,
                legacy,
                TranscriptEntry(
                    entry_id="legacy-run:assistant",
                    run_id="legacy-run",
                    role=MessageRole.ASSISTANT,
                    content="旧会话的回答",
                ),
                committed_at="2026-11-20T00:00:01.000000Z",
                ensure_title_job=False,
            )
            assert _in_loop(client, transcript.title_jobs.get, legacy) is None
            assert _in_loop(client, transcript.session_title, legacy) is None

        # Restart: the worker starts with no model access, registers the job for the
        # untitled legacy session, and defers it without spending an attempt.
        restarted = create_app(config=config, agent_model=_ScriptedChatModel())
        with _client(restarted) as client:
            client.cookies.set("otakuneko_session", token)
            job = _wait_for_job(client, legacy)
            assert job.status is TitleJobStatus.PENDING
            assert job.attempts == 0
            assert stub.requests == []

            started = _start_run(
                client,
                idle,
                key="title-idle-run",
                text="随便聊聊",
                endpoint=stub.endpoint,
            )
            assert started.status_code == 202
            idle_status = _wait_for_terminal(client, idle, started.json()["run_id"])
            assert idle_status["status"] == "succeeded"
            assert _wait_for_title(client, idle) == _TITLE

            assert _wait_for_title(client, legacy) == _TITLE
            assert _wait_for_job(client, legacy).status is TitleJobStatus.SUCCEEDED

    assert any(_LEGACY_PROMPT in body["messages"][1]["content"] for body in stub.requests)
    assert stub.authorizations and all(
        value == f"Bearer {_CREDENTIAL}" for value in stub.authorizations
    )
