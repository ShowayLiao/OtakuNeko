"""RI10 fault-path checks for the read-only Run Inspector API.

Deterministic failure scenarios driven through the real HTTP entrypoint and an
isolated SQLite Journal:

* replay pages are idempotent and cursor-continuous (no gaps, no duplicates);
* repeated SSE subscribers terminate cleanly with watermark and end frame;
* expired/foreign/missing SSE cursors produce the documented safe codes;
* deleting a session hides the run from every inspector surface;
* many sequential stream requests do not leak connections or read state.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient
from tests.backend.integration.test_http_agent_api import (
    _client,
    _setup_owner,
)
from tests.backend.integration.test_http_run_inspector import (
    _CANARY,
    _EVENTS,
    _SNAPSHOT,
    _STREAM,
    _completed_run,
    _InspectorHarness,
)


def _snapshot(client: TestClient, session_id: str, run_id: str, **params: Any) -> dict[str, Any]:
    response = client.get(
        _SNAPSHOT.format(session_id=session_id, run_id=run_id),
        params=params or None,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _events(client: TestClient, session_id: str, run_id: str, **params: Any) -> dict[str, Any]:
    response = client.get(
        _EVENTS.format(session_id=session_id, run_id=run_id),
        params=params or None,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _sse_frames(text: str) -> list[dict[str, str]]:
    frames: list[dict[str, str]] = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        frame: dict[str, str] = {}
        for line in block.split("\n"):
            if line.startswith("id: "):
                frame["id"] = line[4:]
            elif line.startswith("event: "):
                frame["event"] = line[7:]
            elif line.startswith("data: "):
                frame["data"] = line[6:]
        if frame:
            frames.append(frame)
    return frames


def _stream(client: TestClient, session_id: str, run_id: str, **kwargs: Any):
    params = kwargs.pop("params", None)
    headers = {"Accept": "text/event-stream", **kwargs.pop("headers", {})}
    return client.get(
        _STREAM.format(session_id=session_id, run_id=run_id),
        params=params,
        headers=headers,
        **kwargs,
    )


def _stable_page(body: dict[str, Any]) -> dict[str, Any]:
    """Drop per-request tokens/timestamps that legitimately vary per call."""

    page = json.loads(json.dumps(body))
    page.pop("next_cursor", None)
    page.pop("next_page_token", None)
    page.pop("resume_cursor", None)
    page.get("health", {}).pop("checked_at", None)
    return page


def test_replay_pages_are_idempotent_and_cursor_continuous(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, tmp_path)

        first = _events(client, session_id, run_id, limit=2)
        second = _events(client, session_id, run_id, limit=2)
        assert _stable_page(first) == _stable_page(second), (
            "replay page changed between identical reads"
        )
        assert [(item["event_id"], item["sequence"]) for item in first["events"]] == [
            (item["event_id"], item["sequence"]) for item in second["events"]
        ]

        page_two = _events(client, session_id, run_id, page_token=first["next_page_token"], limit=2)
        tail = _events(client, session_id, run_id, after=page_two["next_cursor"]["token"], limit=2)
        seen: list[str] = [item["event_id"] for item in first["events"]]
        for page in (page_two, tail):
            for item in page["events"]:
                assert item["event_id"] not in seen, "replay produced a duplicate event"
                seen.append(item["event_id"])
        sequences = [int(item["sequence"]) for item in first["events"] + page_two["events"]]
        assert sequences == sorted(sequences)
        assert _CANARY not in json.dumps(seen)


def test_repeated_sse_subscribers_terminate_cleanly(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, tmp_path)
        token = _snapshot(client, session_id, run_id)["resume_cursor"]["token"]

        through_sequences: list[int] = []
        for _ in range(2):
            response = _stream(client, session_id, run_id, params={"after": token})
            assert response.status_code == 200, response.text
            assert response.headers["cache-control"] == "no-store"
            frames = _sse_frames(response.text)
            names = [frame.get("event") for frame in frames]
            assert "trace.watermark" in names
            assert "stream.end" in names
            assert "trace.event" not in names  # resume cursor is already at the durable head
            assert _CANARY not in response.text

            watermark = json.loads(
                next(frame["data"] for frame in frames if frame.get("event") == "trace.watermark")
            )
            through_sequences.append(int(watermark["through_sequence"]))
        assert through_sequences[0] == through_sequences[1]


def test_sse_cursor_faults_use_documented_codes(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, tmp_path)
        token = _snapshot(client, session_id, run_id)["resume_cursor"]["token"]

        missing = _stream(client, session_id, run_id)
        assert missing.status_code == 409, missing.text
        assert missing.json()["error"]["code"] == "snapshot_required"

        bogus = _stream(client, session_id, run_id, headers={"Last-Event-ID": "not-a-cursor"})
        assert bogus.status_code == 400, bogus.text
        assert bogus.json()["error"]["code"] == "invalid_cursor"

        foreign_session, foreign_run = _completed_run(client, tmp_path)
        foreign = _stream(client, foreign_session, foreign_run, params={"after": token})
        assert foreign.status_code == 400, foreign.text
        assert foreign.json()["error"]["code"] == "invalid_cursor"


def test_session_delete_hides_run_from_all_inspector_views(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, tmp_path)
        assert _snapshot(client, session_id, run_id)["run"]["run_id"] == run_id
        token = _snapshot(client, session_id, run_id)["resume_cursor"]["token"]

        deleted = client.delete(f"/api/v2/agent/sessions/{session_id}")
        assert deleted.status_code in (204, 404)

        snapshot = client.get(_SNAPSHOT.format(session_id=session_id, run_id=run_id))
        events = client.get(_EVENTS.format(session_id=session_id, run_id=run_id))
        stream = _stream(client, session_id, run_id, params={"after": token})
        for response in (snapshot, events, stream):
            assert response.status_code == 404, response.text
            assert response.json()["error"]["code"] == "not_found"
            assert response.headers["cache-control"] == "no-store"


def test_repeated_stream_connections_release(tmp_path: Path) -> None:
    harness = _InspectorHarness(tmp_path)
    with _client(harness.app()) as client:
        _setup_owner(client)
        session_id, run_id = _completed_run(client, tmp_path)
        token = _snapshot(client, session_id, run_id)["resume_cursor"]["token"]
        for _ in range(20):
            response = _stream(client, session_id, run_id, params={"after": token})
            assert response.status_code == 200, response.text
            assert "event: stream.end" in response.text
