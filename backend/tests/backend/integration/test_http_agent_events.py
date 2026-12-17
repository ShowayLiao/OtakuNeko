"""HTTP contract checks for the application-level event API.

The route shapes, cursor validation, authorization and SSE framing are checked
against a stub application layer so this file stays fast and thread-safe; the
SQLite outbox and unread projection are covered by the Journal/Service tests.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from tests.backend.integration.test_http_agent_api import (
    _client,
    _secure_agent_config,
    _setup_owner,
)
from tests.harness.support import FIXED_NOW, make_run_state

from harness_application.sessions.service import SessionRunView, SessionSummaryView
from harness_application.sessions.transcript import SessionReadState
from harness_core.contracts.application_events import (
    RUN_RESULT_READABLE_EVENT,
    RUN_STATE_EVENT,
    ApplicationEvent,
    RunActivityProjection,
)
from harness_core.contracts.execution import RunState, RunStatus
from otakuneko_backend.agent_http_api import _application_event_stream
from otakuneko_backend.http_api import create_app

_SESSION_ID = "session-1"
_RUN_ID = "run-1"


def _event(sequence: int, event_type: str, payload: dict) -> ApplicationEvent:
    return ApplicationEvent(
        event_id=f"test:{event_type}:{sequence}",
        event_type=event_type,
        source="journal",
        subject_id=_RUN_ID,
        occurred_at=FIXED_NOW,
        tenant_id="tenant-1",
        principal_id="owner-1",
        sequence=sequence,
        session_id=_SESSION_ID,
        payload=payload,
    )


def _stub_events() -> tuple[ApplicationEvent, ...]:
    return (
        _event(
            1,
            RUN_STATE_EVENT,
            {
                "run_id": _RUN_ID,
                "session_id": _SESSION_ID,
                "status": "running",
                "state_version": 1,
                "last_durable_sequence": 1,
                "updated_at": FIXED_NOW,
            },
        ),
        _event(
            2,
            RUN_RESULT_READABLE_EVENT,
            {
                "run_id": _RUN_ID,
                "session_id": _SESSION_ID,
                "position": 2,
                "state_version": 2,
            },
        ),
    )


def _run_state(version: int, status: RunStatus) -> RunState:
    return make_run_state(
        run_id=_RUN_ID,
        state_version=version,
        status=status,
        last_durable_sequence=version,
    )


def _summary() -> SessionSummaryView:
    return SessionSummaryView(
        session_id=_SESSION_ID,
        created_at=FIXED_NOW,
        title="Background session",
        fallback_title="background",
        last_run=RunActivityProjection(
            run_id=_RUN_ID,
            session_id=_SESSION_ID,
            status="succeeded",
            state_version=2,
            last_durable_sequence=2,
            updated_at=FIXED_NOW,
            terminal_error=None,
        ),
        active_run_id=None,
        read_state=SessionReadState(
            session_id=_SESSION_ID,
            read_position=0,
            max_position=2,
            unread_count=1,
            unread_run_id=_RUN_ID,
        ),
    )


class _StubSessions:
    async def application_event_position(self, identity) -> tuple[int, int]:
        # Mirrors the append-only outbox: interleaved global sequences are not
        # missing history, so the resumable watermark stays at the beginning.
        return (2, 0)

    async def list_application_events(
        self, identity, *, after_sequence: int, limit: int, session_id=None
    ):
        events = tuple(
            event
            for event in _stub_events()
            if event.sequence > after_sequence
            and (session_id is None or event.session_id == session_id)
        )
        return events[:limit]

    async def list_session_summaries(self, identity):
        return (_summary(),)

    async def list_active_runs(self, identity, *, limit: int = 100):
        return ()

    async def run_statuses(self, identity, run_ids):
        return (
            SessionRunView(
                session_id=_SESSION_ID,
                run_id=_RUN_ID,
                state=_run_state(2, RunStatus.SUCCEEDED),
                steps=(),
            ),
        )

    async def mark_session_read(self, identity, session_id: str, position: int):
        return SessionReadState(
            session_id=session_id,
            read_position=max(position, 0),
            max_position=2,
            unread_count=0,
            unread_run_id=None,
        )

    async def list_sessions(self, identity):
        return ()


def _app(tmp_path: Path):
    return create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_sessions=_StubSessions(),
        agent_writes_enabled=True,
    )


def test_application_events_json_page_and_cursor_validation(tmp_path: Path) -> None:
    with _client(_app(tmp_path)) as client:
        _setup_owner(client)

        with _client(_app(tmp_path)) as unauthenticated:
            assert unauthenticated.get("/api/v2/agent/events").status_code == 401

        page = client.get("/api/v2/agent/events", params={"after": 0})
        assert page.status_code == 200, page.text
        body = page.json()
        assert body["schema_version"] == "1.0"
        assert body["head"] == 2
        assert body["earliest"] == 0
        assert body["next_cursor"] == 2
        assert body["snapshot_required"] is False
        assert [event["event_type"] for event in body["events"]] == [
            RUN_STATE_EVENT,
            RUN_RESULT_READABLE_EVENT,
        ]
        assert "content" not in body["events"][0]["payload"]

        tail = client.get("/api/v2/agent/events", params={"after": 2})
        assert tail.status_code == 200
        assert tail.json()["events"] == []
        assert tail.json()["next_cursor"] == 2

        ahead = client.get("/api/v2/agent/events", params={"after": 9})
        assert ahead.status_code == 200
        assert ahead.json()["snapshot_required"] is True

        invalid = client.get("/api/v2/agent/events", params={"after": "nope"})
        assert invalid.status_code == 400
        assert invalid.json()["error"]["code"] == "invalid_cursor"

        conflicting = client.get(
            "/api/v2/agent/events",
            params={"after": 1},
            headers={"Last-Event-ID": "2"},
        )
        assert conflicting.status_code == 400
        assert conflicting.json()["error"]["code"] == "invalid_cursor"

        unsupported = client.get("/api/v2/agent/events", params={"after": 0, "unknown": "1"})
        assert unsupported.status_code == 400
        assert unsupported.json()["error"]["code"] == "invalid_request"

        by_session = client.get(
            "/api/v2/agent/events",
            params={"after": 0, "session_id": _SESSION_ID},
        )
        assert by_session.status_code == 200
        assert len(by_session.json()["events"]) == 2


def test_application_events_snapshot_shape(tmp_path: Path) -> None:
    with _client(_app(tmp_path)) as client:
        _setup_owner(client)
        snapshot = client.get("/api/v2/agent/events/snapshot")
        assert snapshot.status_code == 200, snapshot.text
        body = snapshot.json()
        assert body["schema_version"] == "1.0"
        assert body["cursor"] == 2
        assert body["earliest_cursor"] == 0
        assert body["active_runs"] == []
        row = body["sessions"][0]
        assert row["session_id"] == _SESSION_ID
        assert row["active_run_id"] is None
        assert row["unread_count"] == 1
        assert row["unread_run_id"] == _RUN_ID
        assert row["read_position"] == 0
        assert row["max_position"] == 2
        assert row["last_run"]["run_id"] == _RUN_ID
        assert row["last_run"]["status"] == "succeeded"
        assert row["last_run"]["safe_error_code"] is None


def test_application_event_stream_frames_and_snapshot_required() -> None:
    """The generator is driven directly: an infinite SSE cannot be consumed by
    the synchronous TestClient without blocking on the open stream."""

    class _Request:
        def __init__(self, disconnect_after: int) -> None:
            self.calls = 0
            self.disconnect_after = disconnect_after

        async def is_disconnected(self) -> bool:
            self.calls += 1
            return self.calls > self.disconnect_after

    def identity_resolver(request) -> object:
        return object()

    async def collect(stream) -> list[str]:
        return [line async for line in stream]

    async def scenario() -> None:
        lines = await asyncio.wait_for(
            collect(
                _application_event_stream(
                    _Request(disconnect_after=1),
                    _StubSessions(),
                    identity_resolver=identity_resolver,
                    after=0,
                    session_id=None,
                )
            ),
            timeout=5,
        )
        assert lines[0] == "id: 1\n"
        assert lines[1] == "event: agent.event\n"
        assert lines[2].startswith("data: ") and '"sequence":1' in lines[2]
        assert lines[3] == "id: 2\n"
        assert lines[4] == "event: agent.event\n"
        assert RUN_RESULT_READABLE_EVENT in lines[5]

        class _StaleCursor(_StubSessions):
            async def application_event_position(self, identity):
                return (10, 5)

        stale = await asyncio.wait_for(
            collect(
                _application_event_stream(
                    _Request(disconnect_after=1),
                    _StaleCursor(),
                    identity_resolver=identity_resolver,
                    after=0,
                    session_id=None,
                )
            ),
            timeout=5,
        )
        assert stale[0] == "event: snapshot_required\n"
        assert '"earliest":5' in stale[1]

        # A Session-filtered stream whose page is empty must skip the invisible
        # page instead of busy-polling: only one read per head, then idle.
        class _FilteredEmpty(_StubSessions):
            def __init__(self) -> None:
                self.list_calls = 0

            async def list_application_events(
                self, identity, *, after_sequence: int, limit: int, session_id=None
            ):
                self.list_calls += 1
                return ()

        filtered = _FilteredEmpty()
        idle = await asyncio.wait_for(
            collect(
                _application_event_stream(
                    _Request(disconnect_after=2),
                    filtered,
                    identity_resolver=identity_resolver,
                    after=0,
                    session_id="session-other",
                )
            ),
            timeout=5,
        )
        assert idle == []
        assert filtered.list_calls == 1

        # A cursor ahead of the durable head can only happen after a restored
        # Journal; waiting would never advance, so request a snapshot.
        class _AheadCursor(_StubSessions):
            async def application_event_position(self, identity):
                return (2, 0)

        ahead = await asyncio.wait_for(
            collect(
                _application_event_stream(
                    _Request(disconnect_after=1),
                    _AheadCursor(),
                    identity_resolver=identity_resolver,
                    after=9,
                    session_id=None,
                )
            ),
            timeout=5,
        )
        assert ahead[0] == "event: snapshot_required\n"
        assert '"head":2' in ahead[1]

    asyncio.run(scenario())


def test_run_statuses_and_read_contracts(tmp_path: Path) -> None:
    with _client(_app(tmp_path)) as client:
        _setup_owner(client)

        statuses = client.post(
            "/api/v2/agent/runs/statuses",
            json={"schema_version": "1.0", "run_ids": [_RUN_ID, "run-missing"]},
        )
        assert statuses.status_code == 200, statuses.text
        runs = statuses.json()["runs"]
        assert len(runs) == 1
        assert runs[0]["run_id"] == _RUN_ID
        assert runs[0]["session_id"] == _SESSION_ID
        assert runs[0]["status"] == "succeeded"
        assert runs[0]["state_version"] == 2

        too_many = client.post(
            "/api/v2/agent/runs/statuses",
            json={"schema_version": "1.0", "run_ids": [f"run-{i}" for i in range(101)]},
        )
        assert too_many.status_code == 400
        assert too_many.json()["error"]["code"] == "invalid_request"

        read = client.post(
            f"/api/v2/agent/sessions/{_SESSION_ID}/read",
            json={"schema_version": "1.0", "position": 2},
        )
        assert read.status_code == 200, read.text
        body = read.json()
        assert body["schema_version"] == "1.0"
        assert body["read_position"] == 2
        assert body["unread_count"] == 0

        negative = client.post(
            f"/api/v2/agent/sessions/{_SESSION_ID}/read",
            json={"schema_version": "1.0", "position": -1},
        )
        assert negative.status_code == 400
        assert negative.json()["error"]["code"] == "invalid_request"
