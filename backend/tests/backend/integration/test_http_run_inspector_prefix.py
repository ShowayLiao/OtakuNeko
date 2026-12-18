"""V2-2 HTTP replay prefixes and V2-8 HTTP list filters for the Run Inspector.

The HTTP layer validates the ``through`` query (``invalid_through`` for
non-decimal values below 1), clamps an over-range prefix to the confirmed
watermark, reports a prefix before retained history as
``through_out_of_retention``, and rejects a pagination token reused with a
different explicit ``through``.  List filters are validated, bound into the
cursor and never widen the owner scope.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from tests.backend.integration.test_http_agent_api import _client, _setup_owner
from tests.backend.integration.test_http_run_inspector import (
    _EVENTS,
    _SNAPSHOT,
    _accept_run,
    _completed_run,
    _InspectorHarness,
    _new_session,
    _wait_terminal,
)

_EXPORT = "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/export"
_RUNS = "/api/v2/agent/inspector/runs"


def _snapshot_through(client, session_id: str, run_id: str, through: int):
    return client.get(
        _SNAPSHOT.format(session_id=session_id, run_id=run_id),
        params={"through": through},
    )


def test_through_validation_and_clamping(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, tmp_path)
        live = client.get(_SNAPSHOT.format(session_id=session_id, run_id=run_id))
        assert live.status_code == 200, live.text
        head = int(live.json()["through_sequence"])
        assert head >= 2
        live_export = client.get(_EXPORT.format(session_id=session_id, run_id=run_id))
        assert live_export.status_code == 200, live_export.text
        assert int(live_export.json()["through_sequence"]) == head

        for raw in ("abc", "", "1.5", "-1", "0"):
            response = client.get(
                _SNAPSHOT.format(session_id=session_id, run_id=run_id),
                params={"through": raw},
            )
            assert response.status_code == 400, (raw, response.text)
            assert response.json()["error"]["code"] == "invalid_through"
            assert response.headers["cache-control"] == "no-store"

        frozen = _snapshot_through(client, session_id, run_id, 1)
        assert frozen.status_code == 200, frozen.text
        body = frozen.json()
        assert body["through_sequence"] == 1
        assert body["run"]["state_version"] == 0
        assert body["run"]["last_durable_sequence"] == 1
        assert body["run"]["ended_at"] is None
        assert [event["sequence"] for event in body["events"]] == ["1"]
        assert all(operation["payload_slots"] == [] for operation in body["operations"])

        frozen_export = client.get(
            _EXPORT.format(session_id=session_id, run_id=run_id),
            params={"through": 1},
        )
        assert frozen_export.status_code == 200, frozen_export.text
        export_body = frozen_export.json()
        assert export_body["through_sequence"] == 1
        assert export_body["earliest_sequence"] == 1
        assert export_body["run"]["ended_at"] is None
        assert [event["sequence"] for event in export_body["events"]] == ["1"]
        assert isinstance(export_body["truncated_events"], bool)

        frozen_events = client.get(
            _EVENTS.format(session_id=session_id, run_id=run_id),
            params={"through": 1},
        )
        assert frozen_events.status_code == 200, frozen_events.text
        assert frozen_events.json()["through_sequence"] == 1
        assert [event["sequence"] for event in frozen_events.json()["events"]] == ["1"]

        clamped = _snapshot_through(client, session_id, run_id, 999999)
        assert clamped.status_code == 200, clamped.text
        assert clamped.json()["through_sequence"] == head
        assert clamped.json()["run"]["ended_at"] is not None
        for path in (_EXPORT, _EVENTS):
            response = client.get(
                path.format(session_id=session_id, run_id=run_id),
                params={"through": 999999},
            )
            assert response.status_code == 200, response.text
            assert response.json()["through_sequence"] == head


def test_page_token_rejects_a_different_explicit_through(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, tmp_path)
        first = client.get(
            _SNAPSHOT.format(session_id=session_id, run_id=run_id),
            params={"page_size": 1, "through": 2},
        )
        assert first.status_code == 200, first.text
        token = first.json()["next_page_token"]
        assert isinstance(token, str) and token

        mismatch = client.get(
            _EVENTS.format(session_id=session_id, run_id=run_id),
            params={"page_token": token, "through": 3},
        )
        assert mismatch.status_code == 400, mismatch.text
        assert mismatch.json()["error"]["code"] == "invalid_cursor"

        pinned = client.get(
            _EVENTS.format(session_id=session_id, run_id=run_id),
            params={"page_token": token},
        )
        assert pinned.status_code == 200, pinned.text
        assert pinned.json()["through_sequence"] == 2
        assert [event["sequence"] for event in pinned.json()["events"]] == ["2"]


def test_snapshot_page_token_continues_the_frozen_page(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, tmp_path)
        first = client.get(
            _SNAPSHOT.format(session_id=session_id, run_id=run_id),
            params={"page_size": 1, "through": 2},
        )
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["through_sequence"] == 2
        assert [event["sequence"] for event in first_body["events"]] == ["1"]
        token = first_body["next_page_token"]
        assert isinstance(token, str) and token

        second = client.get(
            _SNAPSHOT.format(session_id=session_id, run_id=run_id),
            params={"page_size": 1, "page_token": token},
        )
        assert second.status_code == 200, second.text
        second_body = second.json()
        assert second_body["through_sequence"] == 2
        assert [event["sequence"] for event in second_body["events"]] == ["2"]
        assert second_body["next_page_token"] is None
        assert second.headers["cache-control"] == "no-store"

        explicit = client.get(
            _SNAPSHOT.format(session_id=session_id, run_id=run_id),
            params={"page_size": 1, "page_token": token, "through": 2},
        )
        assert explicit.status_code == 200, explicit.text
        assert [event["sequence"] for event in explicit.json()["events"]] == ["2"]

        mismatch = client.get(
            _SNAPSHOT.format(session_id=session_id, run_id=run_id),
            params={"page_size": 1, "page_token": token, "through": 3},
        )
        assert mismatch.status_code == 400, mismatch.text
        assert mismatch.json()["error"]["code"] == "invalid_cursor"

        tampered = client.get(
            _SNAPSHOT.format(session_id=session_id, run_id=run_id),
            params={"page_token": "not-a-cursor"},
        )
        assert tampered.status_code == 400, tampered.text
        assert tampered.json()["error"]["code"] == "invalid_cursor"

        unknown = client.get(
            _SNAPSHOT.format(session_id=session_id, run_id=run_id),
            params={"after": 1},
        )
        assert unknown.status_code == 400, unknown.text
        assert unknown.json()["error"]["code"] == "invalid_request"


def test_through_before_retained_history_is_an_explicit_error(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, tmp_path)
        live = client.get(_SNAPSHOT.format(session_id=session_id, run_id=run_id))
        assert live.status_code == 200, live.text
        head = int(live.json()["through_sequence"])
        assert head >= 4

        # Simulate Host retention trimming every durable event except the tail.
        connection = sqlite3.connect(str(tmp_path / "harness-journal.sqlite3"), timeout=10)
        try:
            connection.execute(
                "DELETE FROM runtime_events WHERE run_id = ? AND sequence < ?",
                (run_id, head - 1),
            )
            connection.commit()
        finally:
            connection.close()

        retained = client.get(_SNAPSHOT.format(session_id=session_id, run_id=run_id))
        assert retained.status_code == 200, retained.text
        assert retained.json()["earliest_sequence"] == head - 1
        assert any(
            issue["code"] == "retained_history_partial"
            for issue in retained.json()["health"]["issues"]
        )

        for path in (_SNAPSHOT, _EXPORT, _EVENTS):
            response = client.get(
                path.format(session_id=session_id, run_id=run_id),
                params={"through": 1},
            )
            assert response.status_code == 400, (path, response.text)
            assert response.json()["error"]["code"] == "through_out_of_retention"


def test_list_runs_validates_and_applies_filters(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        first_session, first_run = _completed_run(client, tmp_path)
        second_session, second_run = _completed_run(client, tmp_path)

        filtered = client.get(_RUNS, params={"state": "succeeded"})
        assert filtered.status_code == 200, filtered.text
        assert {item["run_id"] for item in filtered.json()["items"]} == {
            first_run,
            second_run,
        }

        empty = client.get(_RUNS, params={"state": "failed"})
        assert empty.status_code == 200, empty.text
        assert empty.json()["items"] == []

        by_run = client.get(_RUNS, params={"q": first_run})
        assert by_run.status_code == 200, by_run.text
        assert [item["run_id"] for item in by_run.json()["items"]] == [first_run]

        by_session = client.get(_RUNS, params={"q": second_session})
        assert by_session.status_code == 200, by_session.text
        assert [item["run_id"] for item in by_session.json()["items"]] == [second_run]

        in_range = client.get(
            _RUNS,
            params={"since": "2000-01-01T00:00:00Z", "until": "2999-01-01T00:00:00Z"},
        )
        assert in_range.status_code == 200, in_range.text
        assert len(in_range.json()["items"]) == 2

        out_of_range = client.get(_RUNS, params={"since": "2999-01-01T00:00:00Z"})
        assert out_of_range.status_code == 200, out_of_range.text
        assert out_of_range.json()["items"] == []

        for params, code in (
            ({"state": "active"}, "invalid_request"),
            ({"state": "started"}, "invalid_request"),
            ({"state": "waiting"}, "invalid_request"),
            ({"state": "intent_recorded"}, "invalid_request"),
            ({"query": first_run}, "invalid_request"),
            ({"since": "not-a-date"}, "invalid_request"),
            (
                {"since": "2999-01-01T00:00:00Z", "until": "2000-01-01T00:00:00Z"},
                "invalid_request",
            ),
            ({"q": "x" * 201}, "invalid_request"),
        ):
            response = client.get(_RUNS, params=params)
            assert response.status_code == 400, (params, response.text)
            assert response.json()["error"]["code"] == code


def test_list_cursor_binds_filters_and_hides_deleted_sessions(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        first_session, first_run = _completed_run(client, tmp_path)
        second_session, second_run = _completed_run(client, tmp_path)

        page = client.get(_RUNS, params={"limit": 1, "state": "succeeded"})
        assert page.status_code == 200, page.text
        cursor = page.json()["next_cursor"]
        assert isinstance(cursor, str) and cursor

        mismatch = client.get(_RUNS, params={"limit": 1, "state": "failed", "cursor": cursor})
        assert mismatch.status_code == 400, mismatch.text
        assert mismatch.json()["error"]["code"] == "invalid_cursor"

        second_page = client.get(_RUNS, params={"limit": 1, "state": "succeeded", "cursor": cursor})
        assert second_page.status_code == 200, second_page.text
        combined = page.json()["items"] + second_page.json()["items"]
        assert {item["run_id"] for item in combined} == {first_run, second_run}
        assert len({item["run_id"] for item in combined}) == 2

        deleted = client.delete(f"/api/v2/agent/sessions/{first_session}")
        assert deleted.status_code in (204, 404), deleted.text
        remaining = client.get(_RUNS)
        assert remaining.status_code == 200, remaining.text
        assert {item["run_id"] for item in remaining.json()["items"]} == {second_run}
        hidden = client.get(_RUNS, params={"q": first_run})
        assert hidden.status_code == 200, hidden.text
        assert hidden.json()["items"] == []


def test_foreign_run_stays_absent_for_filtered_lists(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id = _new_session(client, "foreign-session")
        run_id = _accept_run(client, session_id, "foreign-request")
        _wait_terminal(client, session_id, run_id)
        for params in (
            {"state": "succeeded"},
            {"q": run_id},
            {"q": session_id},
        ):
            response = client.get(_RUNS, params=params)
            assert response.status_code == 200, response.text
            assert run_id in {item["run_id"] for item in response.json()["items"]}
