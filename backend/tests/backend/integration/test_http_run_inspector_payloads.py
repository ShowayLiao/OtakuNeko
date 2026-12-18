"""RI8a HTTP checks for controlled payload metadata and payload access.

Capture *descriptors* are readable with the ordinary owner-scoped Run read
permission; capture *bodies*, audits and context diffs additionally require the
independent ``debug:capture:read`` scope, which the ordinary browser identity
does not hold.  The tests use the real authentication entrypoint and an
isolated SQLite Journal.
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import UTC, datetime, timedelta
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
from harness_core.contracts.debug_capture import (
    DebugCaptureKind,
    create_debug_capture_fact,
)
from harness_host.debug_capture import DebugCapturePolicy, DebugCaptureStore
from harness_host.run_inspector import RunInspectorService
from otakuneko_backend.http_api import create_app

_BASE = "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector"
_PAYLOADS = _BASE + "/payloads"
_PAYLOAD = _PAYLOADS + "/{slot_id}"
_AUDIT = _PAYLOADS + "/audit"
_DIFF = _BASE + "/context-diff"
_CANARY = "RI8A-HTTP-PRIVATE-CANARY"
_TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}


class _PayloadHarness:
    """Builds thread-affine SQLite services lazily inside the app's own thread."""

    def __init__(
        self,
        tmp_path: Path,
        *,
        policy_enabled: bool = True,
        debug_enabled: bool = False,
    ) -> None:
        self._tmp_path = tmp_path
        self._policy_enabled = policy_enabled
        self._debug_enabled = debug_enabled
        self._state: dict[str, Any] = {}

    def _ensure(self) -> dict[str, Any]:
        if not self._state:
            journal = SQLiteRunJournal(self._tmp_path / "harness-journal.sqlite3")
            transcript = SQLiteTranscript(self._tmp_path / "harness-transcript.sqlite3")
            runtime = make_runtime(model=FakeModelB(), journal=journal).runtime
            sessions = SessionService(runtime=runtime, journal=journal, transcript=transcript)
            store = DebugCaptureStore(
                policy=DebugCapturePolicy(enabled=self._policy_enabled),
                ttl=timedelta(seconds=30),
            )
            inspector = RunInspectorService(
                authorizer=sessions,
                reader=journal,
                captures=store,
                cursor_key=b"ri8a-http-cursor-key-00000000001",
            )
            self._state.update(
                journal=journal,
                sessions=sessions,
                inspector=inspector,
                store=store,
            )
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
            agent_debug_capture_enabled=self._debug_enabled,
        )

    def owner_ids(self, run_id: str) -> tuple[str, str]:
        """Return the trusted owner (tenant, principal) recorded for a run."""
        with sqlite3.connect(self._tmp_path / "harness-journal.sqlite3") as connection:
            row = connection.execute(
                "SELECT tenant_id, principal_id FROM run_owners WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        assert row is not None
        return str(row[0]), str(row[1])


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


def _wait_terminal(client: TestClient, session_id: str, run_id: str) -> None:
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        response = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        assert response.status_code == 200, response.text
        if response.json().get("status") in _TERMINAL:
            return
        time.sleep(0.02)
    raise AssertionError(f"run {run_id} did not reach a terminal state")


def _completed_run(
    client: TestClient, harness: _PayloadHarness, *, key: str = "ri8a"
) -> tuple[str, str]:
    session_id = _new_session(client, f"{key}-session-{time.monotonic_ns()}")
    request_id = f"{key}-request-{time.monotonic_ns()}"
    run_id = _accept_run(client, session_id, request_id)
    _wait_terminal(client, session_id, run_id)
    return session_id, run_id


def _store(harness: _PayloadHarness) -> DebugCaptureStore:
    return harness._ensure()["store"]  # noqa: SLF001 - test accessor


async def _capture(
    harness: _PayloadHarness,
    *,
    capture_id: str,
    run_id: str,
    payload: dict[str, Any],
    kind: DebugCaptureKind = DebugCaptureKind.MODEL_REQUEST,
    occurred_at: str | None = None,
    max_bytes: int | None = None,
    model_call_id: str = "mc-1",
) -> None:
    store = _store(harness)
    options: dict[str, Any] = {}
    if max_bytes is not None:
        options["max_bytes"] = max_bytes
    tenant_id, principal_id = harness.owner_ids(run_id)
    fact = create_debug_capture_fact(
        capture_id=capture_id,
        run_id=run_id,
        tenant_id=tenant_id,
        principal_id=principal_id,
        kind=kind,
        occurred_at=occurred_at or datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        payload=payload,
        model_call_id=model_call_id,
        **options,
    )
    await store.capture(fact)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def test_payload_routes_require_authentication(tmp_path: Path) -> None:
    harness = _PayloadHarness(tmp_path)
    with _client(harness.app()) as client:
        responses = [
            client.get(_PAYLOADS.format(session_id="s", run_id="r")),
            client.get(_AUDIT.format(session_id="s", run_id="r")),
            client.get(_PAYLOAD.format(session_id="s", run_id="r", slot_id="slot")),
            client.get(
                _DIFF.format(session_id="s", run_id="r"),
                params={"before_slot": "a", "after_slot": "b"},
            ),
        ]
    for response in responses:
        assert response.status_code == 401, response.text
        assert response.json()["error"]["code"] == "unauthenticated"
        assert response.headers["cache-control"] == "no-store"


def test_descriptors_are_visible_with_run_read_permission(tmp_path: Path) -> None:
    import asyncio

    harness = _PayloadHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, harness)
        asyncio.run(
            _capture(
                harness,
                capture_id="http-capture-1",
                run_id=run_id,
                payload={"content": f"{_CANARY} request body"},
            )
        )

        response = client.get(_PAYLOADS.format(session_id=session_id, run_id=run_id))
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["schema_version"] == "1.0"
        assert [item["slot_id"] for item in body["payloads"]] == ["http-capture-1"]
        descriptor = body["payloads"][0]
        assert descriptor["capture_state"] == "available"
        assert descriptor["boundary"] == "model_adapter"
        assert descriptor["kind"] == "model_request"
        rendered = json.dumps(body, sort_keys=True)
        assert _CANARY not in rendered
        assert "request body" not in rendered


def test_payload_body_and_audit_require_the_debug_scope(tmp_path: Path) -> None:
    import asyncio

    harness = _PayloadHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, harness)
        asyncio.run(
            _capture(
                harness,
                capture_id="http-capture-2",
                run_id=run_id,
                payload={"content": f"{_CANARY} body"},
            )
        )
        body_response = client.get(
            _PAYLOAD.format(session_id=session_id, run_id=run_id, slot_id="http-capture-2")
        )
        assert body_response.status_code == 403, body_response.text
        assert body_response.json()["error"]["code"] == "debug_capture_forbidden"
        assert _CANARY not in body_response.text

        audit_response = client.get(_AUDIT.format(session_id=session_id, run_id=run_id))
        assert audit_response.status_code == 403, audit_response.text
        assert audit_response.json()["error"]["code"] == "debug_capture_forbidden"

        diff_response = client.get(
            _DIFF.format(session_id=session_id, run_id=run_id),
            params={"before_slot": "http-capture-2", "after_slot": "http-capture-2"},
        )
        assert diff_response.status_code == 403, diff_response.text


def test_missing_expired_and_foreign_captures_are_not_disclosed(tmp_path: Path) -> None:
    import asyncio

    harness = _PayloadHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, harness)
        asyncio.run(
            _capture(
                harness,
                capture_id="expired-capture",
                run_id=run_id,
                payload={"content": _CANARY},
                occurred_at=(datetime.now(UTC) - timedelta(minutes=5))
                .isoformat()
                .replace("+00:00", "Z"),
            )
        )
        descriptors = client.get(_PAYLOADS.format(session_id=session_id, run_id=run_id))
        assert descriptors.status_code == 200, descriptors.text
        states = {item["slot_id"]: item["capture_state"] for item in descriptors.json()["payloads"]}
        assert states["expired-capture"] == "expired"

        missing = client.get(
            _PAYLOAD.format(session_id=session_id, run_id=run_id, slot_id="missing")
        )
        # Authorization precedes existence: without the debug scope the caller
        # cannot distinguish an absent capture from a forbidden one.
        assert missing.status_code == 403, missing.text
        assert missing.json()["error"]["code"] == "debug_capture_forbidden"

        foreign = client.get(_PAYLOADS.format(session_id="not-this-session", run_id=run_id))
        assert foreign.status_code == 404, foreign.text
        assert foreign.json()["error"]["code"] == "not_found"
        assert _CANARY not in foreign.text


def test_descriptor_list_reports_real_states_and_quality(tmp_path: Path) -> None:
    import asyncio

    harness = _PayloadHarness(tmp_path, debug_enabled=True)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, harness)
        stale = (datetime.now(UTC) - timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        asyncio.run(
            _capture(
                harness,
                capture_id="live-capture",
                run_id=run_id,
                payload={"content": _CANARY},
            )
        )
        asyncio.run(
            _capture(
                harness,
                capture_id="stale-capture",
                run_id=run_id,
                payload={"content": _CANARY},
                occurred_at=stale,
            )
        )
        asyncio.run(
            _capture(
                harness,
                capture_id="redacted-capture",
                run_id=run_id,
                payload={"api_key": _CANARY, "content": "kept"},
            )
        )
        asyncio.run(
            _capture(
                harness,
                capture_id="truncated-capture",
                run_id=run_id,
                payload={"content": "x" * 4000},
                max_bytes=64,
            )
        )
        store = _store(harness)
        store.record_failure(
            run_id=run_id,
            kind=DebugCaptureKind.MODEL_REQUEST,
            occurred_at=_now_iso(),
            model_call_id="mc-1",
        )

        response = client.get(_PAYLOADS.format(session_id=session_id, run_id=run_id))
        assert response.status_code == 200, response.text
        body = response.json()
        descriptors = {item["slot_id"]: item for item in body["payloads"]}
        assert descriptors["live-capture"]["capture_state"] == "available"
        assert descriptors["stale-capture"]["capture_state"] == "expired"
        assert descriptors["stale-capture"]["safe_code"] == "capture_expired"
        assert descriptors["redacted-capture"]["quality"] == {
            "redacted": True,
            "truncated": False,
        }
        assert descriptors["truncated-capture"]["quality"] == {
            "redacted": None,
            "truncated": True,
        }
        assert descriptors["capture-failure-1"]["capture_state"] == "failed"
        assert descriptors["capture-failure-1"]["quality"] == {
            "redacted": None,
            "truncated": None,
        }
        assert all(item["capture_state"] != "not_captured" for item in descriptors.values())
        assert _CANARY not in json.dumps(body, sort_keys=True)

        expired = client.get(
            _PAYLOAD.format(session_id=session_id, run_id=run_id, slot_id="stale-capture")
        )
        assert expired.status_code == 410, expired.text
        assert expired.json()["error"]["code"] == "capture_expired"
        assert _CANARY not in expired.text

        redacted = client.get(
            _PAYLOAD.format(session_id=session_id, run_id=run_id, slot_id="redacted-capture")
        )
        assert redacted.status_code == 200, redacted.text
        assert _CANARY not in redacted.text
        assert "kept" in redacted.text

        missing = client.get(
            _PAYLOAD.format(session_id=session_id, run_id=run_id, slot_id="no-slot")
        )
        assert missing.status_code == 404, missing.text
        assert missing.json()["error"]["code"] == "capture_not_found"

        store.revoke(run_id)
        revoked = client.get(_PAYLOADS.format(session_id=session_id, run_id=run_id))
        assert revoked.status_code == 200, revoked.text
        states = {item["slot_id"]: item["capture_state"] for item in revoked.json()["payloads"]}
        assert set(states.values()) == {"revoked"}
        revoked_body = client.get(
            _PAYLOAD.format(session_id=session_id, run_id=run_id, slot_id="live-capture")
        )
        assert revoked_body.status_code == 410, revoked_body.text
        assert revoked_body.json()["error"]["code"] == "capture_revoked"
        assert _CANARY not in revoked_body.text


def test_policy_disabled_captures_are_not_run_facts(tmp_path: Path) -> None:
    import asyncio

    harness = _PayloadHarness(tmp_path, policy_enabled=False, debug_enabled=True)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, harness)
        asyncio.run(
            _capture(
                harness,
                capture_id="dropped-capture",
                run_id=run_id,
                payload={"content": _CANARY},
            )
        )
        assert _store(harness).policy_dropped == 1

        response = client.get(_PAYLOADS.format(session_id=session_id, run_id=run_id))
        assert response.status_code == 200, response.text
        assert response.json()["payloads"] == []
        assert _CANARY not in response.text

        body = client.get(
            _PAYLOAD.format(session_id=session_id, run_id=run_id, slot_id="dropped-capture")
        )
        assert body.status_code == 410, body.text
        assert body.json()["error"]["code"] == "capture_unavailable"
        assert _CANARY not in body.text

        audit = client.get(_AUDIT.format(session_id=session_id, run_id=run_id))
        assert audit.status_code == 200, audit.text
        assert audit.json()["records"] == []


def test_snapshot_attaches_descriptor_objects_to_operations(tmp_path: Path) -> None:
    import asyncio

    harness = _PayloadHarness(tmp_path, debug_enabled=True)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, harness)
        base = _BASE.format(session_id=session_id, run_id=run_id)

        first = client.get(base + "/snapshot")
        assert first.status_code == 200, first.text
        model_operations = [
            operation for operation in first.json()["operations"] if operation["kind"] == "model"
        ]
        assert model_operations
        operation_id = str(model_operations[0]["operation_id"])
        model_call_id = operation_id.rsplit(":", 1)[1]

        asyncio.run(
            _capture(
                harness,
                capture_id="operation-slot",
                run_id=run_id,
                payload={"content": f"{_CANARY} request"},
                model_call_id=model_call_id,
            )
        )

        second = client.get(base + "/snapshot")
        assert second.status_code == 200, second.text
        operation = next(
            item for item in second.json()["operations"] if item["operation_id"] == operation_id
        )
        slots = operation["payload_slots"]
        assert [slot["slot_id"] for slot in slots] == ["operation-slot"]
        assert isinstance(slots[0], dict)
        assert slots[0]["kind"] == "model_request"
        assert slots[0]["boundary"] == "model_adapter"
        assert slots[0]["capture_state"] == "available"
        assert slots[0]["operation_id"] == operation_id
        assert _CANARY not in second.text

        bundle = client.get(base + "/export")
        assert bundle.status_code == 200, bundle.text
        exported = next(
            item for item in bundle.json()["operations"] if item["operation_id"] == operation_id
        )
        assert [slot["slot_id"] for slot in exported["payload_slots"]] == ["operation-slot"]

        frozen = client.get(base + "/snapshot", params={"through": 1})
        assert frozen.status_code == 200, frozen.text
        assert all(operation["payload_slots"] == [] for operation in frozen.json()["operations"])
        assert _CANARY not in frozen.text


def test_capture_bodies_stay_hidden_behind_a_foreign_session(tmp_path: Path) -> None:
    import asyncio

    harness = _PayloadHarness(tmp_path, debug_enabled=True)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, harness)
        asyncio.run(
            _capture(
                harness,
                capture_id="scoped-capture",
                run_id=run_id,
                payload={"content": _CANARY},
            )
        )
        other_session = _new_session(client, "foreign-session")
        other_run = _accept_run(client, other_session, "foreign-request")
        _wait_terminal(client, other_session, other_run)

        for path in (
            _PAYLOADS,
            _PAYLOAD,
            _AUDIT,
        ):
            kwargs = {"session_id": other_session, "run_id": run_id}
            if path is _PAYLOAD:
                kwargs["slot_id"] = "scoped-capture"
            response = client.get(path.format(**kwargs))
            assert response.status_code == 404, (path, response.text)
            assert response.json()["error"]["code"] == "not_found"
            assert _CANARY not in response.text

        control = client.get(_PAYLOADS.format(session_id=session_id, run_id=run_id))
        assert control.status_code == 200, control.text
        assert [item["slot_id"] for item in control.json()["payloads"]] == ["scoped-capture"]
