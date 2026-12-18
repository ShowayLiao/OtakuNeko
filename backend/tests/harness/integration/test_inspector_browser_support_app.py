"""Smoke coverage for the isolated Inspector browser acceptance app (V2-9).

The support app itself lives in ``tests/backend/support/inspector_browser_app.py``
and is driven from Playwright; these tests only prove the bootstrap is real
(HTTP + Auth + Inspector + SQLite), deterministic, and that seeded fixtures
exercise the V2 observation surfaces end to end.
"""

from __future__ import annotations

import socket
from typing import Any
from urllib.parse import urlsplit

import pytest
from tests.backend.support.inspector_browser_app import (
    InspectorBrowserApp,
    start_inspector_browser_app,
)

pytestmark = pytest.mark.usefixtures("allow_loopback_connections")

_RUNS = "/api/v2/agent/inspector/runs"


def _get(app: InspectorBrowserApp, path: str) -> tuple[int, Any]:
    return app._request("GET", path)


def _items(status: int, payload: Any) -> list[dict[str, Any]]:
    assert status == 200, payload
    return list(payload["items"])


def _ids(items: list[dict[str, Any]]) -> set[str]:
    return {str(item["run_id"]) for item in items}


def test_support_app_serves_seeded_runs_over_real_http() -> None:
    with start_inspector_browser_app() as app:
        base_url = app.base_url
        assert base_url is not None and base_url.startswith("http://127.0.0.1:")
        assert app.session_id is not None and app.session_id_secondary is not None
        run_ids = app.run_ids
        assert run_ids["run-frozen-prefix"] == "run-frozen-prefix"

        status, page = _get(app, f"{_RUNS}?limit=5")
        items = _items(status, page)
        assert len(items) == 5
        assert page["next_cursor"]
        assert items[0]["execution_state"] in {
            "succeeded",
            "failed",
            "cancelled",
            "interrupted",
            "timed_out",
            "queued",
            "running",
            "recovering",
            "waiting_approval",
            "waiting_input",
            "waiting_reconciliation",
            "waiting_child",
            "waiting_pause",
        }

        completed = _items(*_get(app, f"{_RUNS}?state=succeeded&limit=100"))
        assert completed
        assert _ids(completed) >= {
            "run-short-call",
            "run-long-tool-46100",
            "run-old-history",
            "run-other-session",
        }
        assert _ids(completed).isdisjoint({"run-frozen-prefix", "run-tool-failed-retry"})

        failed = _items(*_get(app, f"{_RUNS}?state=failed&limit=100"))
        assert _ids(failed) == {"run-frozen-prefix", "run-tool-failed-retry"}

        found = _items(*_get(app, f"{_RUNS}?q=run-old-history"))
        assert _ids(found) == {"run-old-history"}

        status, payload = _get(app, f"{_RUNS}?state=active")
        assert status == 400
        assert payload == {"error": {"code": "invalid_request"}}


def test_support_app_freezes_replay_prefix_and_exports_coverage() -> None:
    with start_inspector_browser_app() as app:
        prefix = app.run_ids["run-frozen-prefix"]
        base = f"/api/v2/agent/sessions/{app.session_id}/runs/{prefix}/inspector"

        status, snapshot = _get(app, f"{base}/snapshot?through=2")
        assert status == 200, snapshot
        assert snapshot["through_sequence"] == 2
        assert snapshot["run"]["state_version"] == 0
        assert snapshot["run"]["last_durable_sequence"] == 2
        assert snapshot["run"]["execution_state"] == "running"
        assert snapshot["run"]["ended_at"] is None
        assert [event["sequence"] for event in snapshot["events"]] == ["1", "2"]
        tool_slots = [
            operation["payload_slots"]
            for operation in snapshot["operations"]
            if operation["kind"] == "tool"
        ]
        assert tool_slots and tool_slots[0] == []
        assert snapshot["health"]["checked_range"]["through_sequence"] == 2

        status, live = _get(app, f"{base}/snapshot?through=999")
        assert status == 200, live
        assert live["through_sequence"] == 4
        assert live["run"]["execution_state"] == "failed"
        assert live["run"]["ended_at"] is not None

        status, bundle = _get(app, f"{base}/export?through=2")
        assert status == 200, bundle
        assert bundle["through_sequence"] == 2
        assert bundle["earliest_sequence"] == 1
        assert [event["sequence"] for event in bundle["events"]] == ["1", "2"]

        status, payload = _get(app, f"{base}/snapshot?through=0")
        assert status == 400
        assert payload == {"error": {"code": "invalid_through"}}

        old = app.run_ids["run-old-history"]
        status, payload = _get(
            app,
            f"/api/v2/agent/sessions/{app.session_id}/runs/{old}/inspector/snapshot?through=1",
        )
        assert status == 400
        assert payload == {"error": {"code": "through_out_of_retention"}}


def test_support_app_serves_authoritative_payload_descriptors() -> None:
    with start_inspector_browser_app() as app:
        run_id = app.run_ids["run-short-call"]
        base = f"/api/v2/agent/sessions/{app.session_id}/runs/{run_id}/inspector"

        status, payloads = _get(app, f"{base}/payloads")
        assert status == 200, payloads
        descriptors = payloads["payloads"]
        assert len(descriptors) == 5
        by_state: dict[str, list[dict[str, Any]]] = {}
        for descriptor in descriptors:
            by_state.setdefault(str(descriptor["capture_state"]), []).append(descriptor)
        assert set(by_state) == {"available", "expired", "failed"}
        assert "not_captured" not in by_state
        qualities = [descriptor["quality"] for descriptor in descriptors]
        assert all(set(quality) == {"redacted", "truncated"} for quality in qualities)
        assert any(quality["redacted"] is True for quality in qualities)
        assert any(quality["truncated"] is True for quality in qualities)

        status, body = _get(app, f"{base}/payloads/capture-model-request-available")
        assert status == 200, body
        assert body["body"]["encoding"] == "utf-8"

        status, expired = _get(app, f"{base}/payloads/capture-model-request-expired")
        assert status == 410
        assert expired == {"error": {"code": "capture_expired"}}

        status, missing = _get(app, f"{base}/payloads/capture-missing")
        assert status == 404
        assert missing == {"error": {"code": "capture_not_found"}}

        status, foreign = _get(
            app,
            f"/api/v2/agent/sessions/{app.session_id_secondary}/runs/{run_id}/inspector/payloads",
        )
        assert status == 404
        assert foreign == {"error": {"code": "not_found"}}

        status, absent = _get(app, f"{base}/payloads/capture-failure-1")
        assert status == 410
        assert absent == {"error": {"code": "capture_unavailable"}}


def test_support_app_hides_unauthorized_child_runs_and_cleans_up() -> None:
    app = start_inspector_browser_app()
    base_url = app.base_url
    assert base_url is not None
    temp_dir = app._temp_dir
    try:
        child = app.run_ids["run-child-unauthorized-child"]
        status, payload = _get(
            app,
            f"/api/v2/agent/sessions/{app.session_id}/runs/{child}/inspector/snapshot",
        )
        assert status == 404
        assert payload == {"error": {"code": "not_found"}}

        status, page = _get(app, f"{_RUNS}?q={child}")
        assert status == 200
        assert page["items"] == []
    finally:
        app.stop()

    split = urlsplit(base_url)
    assert split.hostname is not None and split.port is not None
    with pytest.raises(OSError):
        socket.create_connection((split.hostname, split.port), timeout=1.0).close()
    assert temp_dir is not None and not temp_dir.exists()
