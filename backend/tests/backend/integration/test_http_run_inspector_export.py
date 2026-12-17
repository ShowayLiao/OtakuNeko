"""RI9 HTTP checks for Trace Health and safe exports."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient
from tests.backend.integration.test_http_agent_api import (
    _TEST_MODEL_TARGET,
    _client,
    _secure_agent_config,
    _setup_owner,
)
from tests.harness.batch02_support import make_runtime

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_host.run_inspector import RunInspectorService
from otakuneko_backend.http_api import create_app

_BASE = "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector"
_HEALTH = _BASE + "/health"
_EXPORT = _BASE + "/export"
_CANARY = "RI9-HTTP-PRIVATE-CANARY"
_TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}
_UNSAFE_KEYS = {"final_answer", "input", "arguments", "output", "reasoning", "prompt"}


class _HealthHarness:
    """Builds thread-affine SQLite services lazily inside the app's own thread."""

    def __init__(self, tmp_path: Path) -> None:
        self._tmp_path = tmp_path
        self._state: dict[str, Any] = {}

    def _ensure(self) -> dict[str, Any]:
        if not self._state:
            journal = SQLiteRunJournal(self._tmp_path / "harness-journal.sqlite3")
            transcript = SQLiteTranscript(self._tmp_path / "harness-transcript.sqlite3")
            runtime = make_runtime(model=FakeModelB(), journal=journal).runtime
            sessions = SessionService(runtime=runtime, journal=journal, transcript=transcript)
            inspector = RunInspectorService(
                authorizer=sessions,
                reader=journal,
                cursor_key=b"ri9-http-cursor-key-0000000000001",
            )
            self._state.update(journal=journal, sessions=sessions, inspector=inspector)
        return self._state

    def sessions(self) -> SessionService:
        return self._ensure()["sessions"]

    def inspector(self) -> RunInspectorService:
        return self._ensure()["inspector"]

    def app(self):
        return create_app(
            config=_secure_agent_config(self._tmp_path / "business.sqlite3"),
            agent_sessions=self.sessions,
            agent_inspector=self.inspector,
            agent_writes_enabled=True,
        )


def _new_session(client: TestClient, key: str) -> str:
    response = client.post("/api/v2/agent/sessions", headers={"Idempotency-Key": key}, json={})
    assert response.status_code == 201, response.text
    return str(response.json()["session_id"])


def _accept_run(client: TestClient, session_id: str, request_id: str) -> str:
    response = client.post(
        f"/api/v2/agent/sessions/{session_id}/runs",
        headers={"Idempotency-Key": request_id},
        json={
            "schema_version": "1.0",
            "client_request_id": request_id,
            "input": {"text": f"{_CANARY} {request_id}"},
            "model": _TEST_MODEL_TARGET,
        },
    )
    assert response.status_code == 202, response.text
    return str(response.json()["run_id"])


def _wait_terminal(client: TestClient, session_id: str, run_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        response = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        assert response.status_code == 200, response.text
        body = response.json()
        if body.get("status") in _TERMINAL:
            return body
        time.sleep(0.02)
    raise AssertionError("run did not reach a terminal state")


def _completed_run(client: TestClient) -> tuple[str, str]:
    session_id = _new_session(client, "session-ri9-health")
    run_id = _accept_run(client, session_id, "request-ri9-health")
    _wait_terminal(client, session_id, run_id)
    return session_id, run_id


def test_health_and_export_require_authentication(tmp_path: Path) -> None:
    harness = _HealthHarness(tmp_path)
    with _client(harness.app()) as client:
        responses = [
            client.get(_HEALTH.format(session_id="session-x", run_id="run-x")),
            client.get(_EXPORT.format(session_id="session-x", run_id="run-x")),
        ]
    for response in responses:
        assert response.status_code == 401, response.text
        assert response.json()["error"]["code"] == "unauthenticated"
        assert response.headers["cache-control"] == "no-store"


def test_health_reports_a_safe_complete_prefix(tmp_path: Path) -> None:
    harness = _HealthHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client)
        response = client.get(_HEALTH.format(session_id=session_id, run_id=run_id))
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["schema_version"] == "1.0"
        health = body["health"]
        assert health["run_id"] == run_id
        assert health["coverage"] == "durable_only"
        assert health["phase"] == "ok"
        assert health["checked_range"]["earliest_sequence"] == 1
        assert health["checked_range"]["through_sequence"] == health["through_sequence"]
        assert health["issues"] == []
        assert _CANARY not in response.text


def test_export_returns_the_safe_projection(tmp_path: Path) -> None:
    harness = _HealthHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client)
        response = client.get(_EXPORT.format(session_id=session_id, run_id=run_id))
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["schema_version"] == "1.0"
        assert body["truncated_events"] is False
        assert body["run"]["run_id"] == run_id
        assert body["run"]["execution_state"] == "succeeded"
        assert body["earliest_sequence"] == 1
        assert body["through_sequence"] >= 4
        assert body["events"]
        assert body["operations"]
        assert body["health"]["phase"] == "ok"
        serialized = json.dumps(body)
        assert _CANARY not in serialized
        assert not (_UNSAFE_KEYS & set(body["events"][0]["data"]))
        for event in body["events"]:
            assert event["durability"] == "durable_fact"
            assert event["event_id"]
            assert event["sequence"].isdigit()


def test_health_and_export_are_scoped_to_the_session_owner(tmp_path: Path) -> None:
    harness = _HealthHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client)
        foreign_session = _new_session(client, "session-ri9-foreign")
        for path in (_HEALTH, _EXPORT):
            response = client.get(path.format(session_id=foreign_session, run_id=run_id))
            assert response.status_code == 404, response.text
            assert response.json()["error"]["code"] == "not_found"
        missing = client.get(_EXPORT.format(session_id=session_id, run_id="run-missing"))
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "not_found"
