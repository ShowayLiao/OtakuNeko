from __future__ import annotations

import asyncio
import time
from pathlib import Path

from tests.backend.integration.test_http_agent_api import (
    _BlockingFinalModel,
    _client,
    _create_agent_session,
    _GatedReadTool,
    _secure_agent_config,
    _service,
    _setup_owner,
)

from otakuneko_backend.http_api import create_app


def test_full_access_mode_is_persisted_and_returned_by_agent_api(tmp_path: Path) -> None:
    model = _BlockingFinalModel()
    harness = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "permission-mode-session-1")
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "permission-mode-run-1"},
            json={
                "schema_version": "1.0",
                "client_request_id": "permission-mode-run-1",
                "input": {"text": "synthetic hello"},
                "model": {"name": "fixture-model", "endpoint": "https://provider.example/v1"},
                "permission_mode": "full_access",
            },
        )
        assert accepted.status_code == 202, accepted.text
        run_id = accepted.json()["run_id"]
        assert accepted.json()["permission_mode"] == "full_access"
        assert model.started.wait(timeout=2)

        state = asyncio.run(harness._journal.load_run(run_id))
        assert state is not None
        assert state.permission_mode.value == "full_access"
        assert state.schema_version == "1.4"

        status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        assert status.status_code == 200
        assert status.json()["permission_mode"] == "full_access"
        model.release.set()
        assert model.finished.wait(timeout=2)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
            if status.json()["status"] == "succeeded":
                break
            time.sleep(0.01)
        assert status.json()["status"] == "succeeded"

        next_run = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "permission-mode-run-2"},
            json={
                "schema_version": "1.0",
                "client_request_id": "permission-mode-run-2",
                "input": {"text": "synthetic hello again"},
                "model": {"name": "fixture-model", "endpoint": "https://provider.example/v1"},
            },
        )
        assert next_run.status_code == 202, next_run.text
        assert next_run.json()["permission_mode"] == "manual"


def test_agent_api_rejects_unknown_permission_mode(tmp_path: Path) -> None:
    model = _BlockingFinalModel()
    harness = _service(model, _GatedReadTool())
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=harness,
        agent_writes_enabled=True,
    )
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "permission-mode-session-2")
        response = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={"Idempotency-Key": "permission-mode-invalid-1"},
            json={
                "schema_version": "1.0",
                "client_request_id": "permission-mode-invalid-1",
                "input": {"text": "synthetic hello"},
                "model": {"name": "fixture-model", "endpoint": "https://provider.example/v1"},
                "permission_mode": "unrestricted",
            },
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_request"
        assert not model.started.is_set()
