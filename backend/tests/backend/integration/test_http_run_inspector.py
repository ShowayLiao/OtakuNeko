"""RI3 HTTP contract checks for the read-only Run Inspector API.

The routes are exercised through the real business authentication entrypoint
(``create_app`` + local owner setup) against an isolated SQLite Journal.  The
assertions cover: owner-scoped listing and keyset cursors, snapshot projection
and safe payload projection, JSON event pagination, invalid/rolled cursors,
per-Run SSE framing with watermark and terminal completion, and the
"unauthorized equals absent" 404/401 rules.
"""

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

_SNAPSHOT = "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/snapshot"
_EVENTS = "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/events"
_STREAM = "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/stream"
_CANARY = "RI3-SECRET-INPUT-CANARY"
_TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}


class _InspectorHarness:
    """Builds the SQLite-backed service graph lazily in the app's own thread.

    SQLite connections are thread-affine, so the journal, session service and
    inspector are constructed on first use from an async route handler (the
    portal thread) instead of the pytest thread.
    """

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
                cursor_key=b"ri3-inspector-cursor-key-32-bytes!",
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
    raise AssertionError(f"run {run_id} did not reach a terminal state")


def _completed_run(client: TestClient, tmp_path: Path) -> tuple[str, str]:
    session_id = _new_session(client, f"session-{time.monotonic_ns()}")
    run_id = _accept_run(client, session_id, f"request-{time.monotonic_ns()}")
    _wait_terminal(client, session_id, run_id)
    return session_id, run_id


def test_inspector_routes_require_authentication(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    app = harness.app()
    with _client(app) as client:
        snapshot = client.get(_SNAPSHOT.format(session_id="session-1", run_id="run-1"))
        events = client.get(_EVENTS.format(session_id="session-1", run_id="run-1"))
        stream = client.get(
            _STREAM.format(session_id="session-1", run_id="run-1"),
            headers={"Accept": "text/event-stream"},
        )
        listing = client.get("/api/v2/agent/inspector/runs")
    for response in (snapshot, events, stream, listing):
        assert response.status_code == 401, response.text
        assert response.json()["error"]["code"] == "unauthenticated"
        assert response.headers["cache-control"] == "no-store"


def test_list_runs_is_owner_scoped_and_keyset_paginated(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        first_session = _new_session(client, "list-session-1")
        first_run = _accept_run(client, first_session, "list-request-1")
        _wait_terminal(client, first_session, first_run)
        second_session = _new_session(client, "list-session-2")
        second_run = _accept_run(client, second_session, "list-request-2")
        _wait_terminal(client, second_session, second_run)

        page = client.get("/api/v2/agent/inspector/runs", params={"limit": 1})
        assert page.status_code == 200, page.text
        assert page.headers["cache-control"] == "no-store"
        body = page.json()
        assert body["schema_version"] == "1.0"
        assert len(body["items"]) == 1
        cursor = body["next_cursor"]
        assert isinstance(cursor, str) and cursor

        next_page = client.get(
            "/api/v2/agent/inspector/runs", params={"limit": 1, "cursor": cursor}
        )
        assert next_page.status_code == 200, next_page.text
        second = next_page.json()
        assert len(second["items"]) == 1
        assert second["items"][0]["run_id"] != body["items"][0]["run_id"]
        assert {body["items"][0]["run_id"], second["items"][0]["run_id"]} == {
            first_run,
            second_run,
        }
        for item in body["items"] + second["items"]:
            assert item["session_id"] in {first_session, second_session}
            assert item["execution_state"] == "succeeded"
            assert item["last_durable_sequence"] >= 1
        assert second["next_cursor"] is None


def test_snapshot_reconstructs_safe_trace_and_rejects_foreign_session(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id = _new_session(client, "snapshot-session")
        run_id = _accept_run(client, session_id, "snapshot-request")
        _wait_terminal(client, session_id, run_id)

        response = client.get(_SNAPSHOT.format(session_id=session_id, run_id=run_id))
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        snapshot = response.json()
        assert snapshot["schema_version"] == "1.0"
        assert snapshot["through_sequence"] >= 4
        assert snapshot["earliest_sequence"] == 1
        assert snapshot["run"]["run_id"] == run_id
        assert snapshot["run"]["session_id"] == session_id
        assert snapshot["run"]["execution_state"] == "succeeded"
        assert response.json()["health"]["coverage"] == "durable_only"
        assert snapshot["health"]["phase"] == "ok"
        assert [event["event_type"] for event in snapshot["events"]][0] == "run.started"
        kinds = {operation["kind"] for operation in snapshot["operations"]}
        assert {"run", "model"} <= kinds
        assert all(event["durability"] == "durable_fact" for event in snapshot["events"])
        assert all(relation["evidence"] for relation in snapshot["relations"])
        raw = json.dumps(snapshot)
        assert _CANARY not in raw
        assert "final_answer" not in raw
        cursor = snapshot["resume_cursor"]
        assert cursor["run_id"] == run_id
        replay = client.get(
            _EVENTS.format(session_id=session_id, run_id=run_id),
            params={"after": cursor["token"]},
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["events"] == []

        foreign_session = _new_session(client, "snapshot-foreign-session")
        hidden = client.get(_SNAPSHOT.format(session_id=foreign_session, run_id=run_id))
        assert hidden.status_code == 404
        assert hidden.json()["error"]["code"] == "not_found"
        missing = client.get(_SNAPSHOT.format(session_id=session_id, run_id="run-missing"))
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "not_found"


def test_events_page_token_and_cursor_errors(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id = _new_session(client, "events-session")
        run_id = _accept_run(client, session_id, "events-request")
        _wait_terminal(client, session_id, run_id)
        other_session = _new_session(client, "events-other-session")
        other_run = _accept_run(client, other_session, "events-other-request")
        _wait_terminal(client, other_session, other_run)

        snapshot = client.get(
            _SNAPSHOT.format(session_id=session_id, run_id=run_id), params={"page_size": 1}
        )
        assert snapshot.status_code == 200, snapshot.text
        body = snapshot.json()
        assert len(body["events"]) == 1
        page_token = body["next_page_token"]
        assert isinstance(page_token, str) and page_token

        page = client.get(
            _EVENTS.format(session_id=session_id, run_id=run_id),
            params={"page_token": page_token},
        )
        assert page.status_code == 200, page.text
        payload = page.json()
        assert payload["events"]
        assert payload["events"][0]["sequence"] != body["events"][0]["sequence"]

        cross_run = client.get(
            _EVENTS.format(session_id=other_session, run_id=other_run),
            params={"page_token": page_token},
        )
        assert cross_run.status_code == 400
        assert cross_run.json()["error"]["code"] == "invalid_cursor"

        tampered = page_token[:-2] + ("aa" if not page_token.endswith("aa") else "bb")
        invalid = client.get(
            _EVENTS.format(session_id=session_id, run_id=run_id),
            params={"page_token": tampered},
        )
        assert invalid.status_code == 400
        assert invalid.json()["error"]["code"] == "invalid_cursor"

        resume = body["resume_cursor"]["token"]
        conflicting = client.get(
            _EVENTS.format(session_id=session_id, run_id=run_id),
            params={"after": resume, "through": 0},
        )
        assert conflicting.status_code == 400
        assert conflicting.json()["error"]["code"] == "invalid_through"


def test_stream_replays_from_cursor_and_finishes(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id = _new_session(client, "stream-session")
        run_id = _accept_run(client, session_id, "stream-request")
        _wait_terminal(client, session_id, run_id)
        snapshot = client.get(
            _SNAPSHOT.format(session_id=session_id, run_id=run_id),
            params={"page_size": 1},
        )
        assert snapshot.status_code == 200, snapshot.text
        page_token = snapshot.json()["next_page_token"]
        assert isinstance(page_token, str) and page_token
        first_page = client.get(
            _EVENTS.format(session_id=session_id, run_id=run_id),
            params={"page_token": page_token, "limit": 1},
        )
        assert first_page.status_code == 200, first_page.text
        assert len(first_page.json()["events"]) == 1
        cursor = first_page.json()["next_cursor"]["token"]
        assert isinstance(cursor, str) and cursor
        response = client.get(
            _STREAM.format(session_id=session_id, run_id=run_id),
            params={"after": cursor},
            headers={"Accept": "text/event-stream"},
        )
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        text = response.text
        assert "event: trace.event" in text
        assert "event: trace.watermark" in text
        assert "event: stream.end" in text
        frames = [frame for frame in text.split("\n\n") if frame.startswith("id: ")]
        assert frames
        first = json.loads(
            [line for line in frames[0].splitlines() if line.startswith("data: ")][0][
                len("data: ") :
            ]
        )
        assert first["event"]["sequence"] == "3"
        assert first["through_sequence"] >= 4
        assert _CANARY not in text


def test_stream_requires_snapshot_cursor_and_valid_run(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id = _new_session(client, "stream-guard-session")
        run_id = _accept_run(client, session_id, "stream-guard-request")
        _wait_terminal(client, session_id, run_id)
        url = _STREAM.format(session_id=session_id, run_id=run_id)
        no_cursor = client.get(url, headers={"Accept": "text/event-stream"})
        assert no_cursor.status_code == 409
        assert no_cursor.json()["error"]["code"] == "snapshot_required"
        bad_accept = client.get(url, params={"after": "not-a-token"})
        assert bad_accept.status_code == 400
        assert bad_accept.json()["error"]["code"] == "invalid_request"
        bad_cursor = client.get(
            url, params={"after": "not-a-token"}, headers={"Accept": "text/event-stream"}
        )
        assert bad_cursor.status_code == 400
        assert bad_cursor.json()["error"]["code"] == "invalid_cursor"
        missing_run = client.get(
            _STREAM.format(session_id=session_id, run_id="run-missing"),
            params={"after": "not-a-token"},
            headers={"Accept": "text/event-stream"},
        )
        assert missing_run.status_code == 404
        assert missing_run.json()["error"]["code"] == "not_found"


def test_snapshot_after_session_delete_is_not_visible(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id = _new_session(client, "delete-session")
        run_id = _accept_run(client, session_id, "delete-request")
        _wait_terminal(client, session_id, run_id)
        deleted = client.delete(f"/api/v2/agent/sessions/{session_id}")
        assert deleted.status_code == 204
        snapshot = client.get(_SNAPSHOT.format(session_id=session_id, run_id=run_id))
        assert snapshot.status_code == 404
        assert snapshot.json()["error"]["code"] == "not_found"
