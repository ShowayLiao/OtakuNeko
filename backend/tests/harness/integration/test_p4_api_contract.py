"""P4 API contract: capacity rejection mapping and bounded active-Run query."""

from __future__ import annotations

import asyncio
import io
from typing import Any

from tests.harness.integration.test_p4_admission import _identity

from harness_adapters.observability.sinks import JSONLTraceSink
from harness_application.sessions.run_admission import RunCapacityExceeded
from harness_application.sessions.service import SessionRunView
from harness_core.ports.admission import AdmissionPhase
from harness_host.control_api import HostControlAPI
from otakuneko_backend.agent_http_api import _exception_response


class _ActiveRunsSessions:
    """Minimal SessionService stand-in for the control-API contract test."""

    def __init__(self, views: tuple[SessionRunView, ...]) -> None:
        self._views = views

    async def list_owned_active_runs(
        self, identity: Any, *, limit: int = 100
    ) -> tuple[SessionRunView, ...]:
        assert identity is not None
        return self._views[:limit]


class _RejectingSessions:
    async def list_owned_active_runs(
        self, identity: Any, *, limit: int = 100
    ) -> tuple[SessionRunView, ...]:
        raise RunCapacityExceeded(capacity="interactive", limit=2, active=2)


def _api(sessions: Any) -> HostControlAPI:
    return HostControlAPI(
        identity=_identity(),
        sessions=sessions,
        trace_sink=JSONLTraceSink(io.StringIO()),
    )


def _view(run_id: str) -> SessionRunView:
    return SessionRunView(
        session_id="session-a",
        run_id=run_id,
        state=None,
        steps=(),
        admission_phase=AdmissionPhase.RUN_CREATED,
        admission_failure_code=None,
    )


def test_capacity_error_maps_to_http_429_with_structured_body() -> None:
    response = _exception_response(RunCapacityExceeded(capacity="root", limit=2, active=2))

    assert response.status_code == 429
    body = response.body
    assert b"run_capacity_exceeded" in body
    assert b"root" in body


def test_control_api_active_runs_are_bounded_and_owner_scoped() -> None:
    views = (_view("run-1"), _view("run-2"))
    api = _api(_ActiveRunsSessions(views))

    response = asyncio.run(api.dispatch("GET", "/v1/runs/active?limit=2"))

    assert response.status_code == 200
    assert [entry["run_id"] for entry in response.body["runs"]] == [
        "run-1",
        "run-2",
    ]
    assert response.body["truncated"] is True
    assert response.body["runs"][0]["admission_phase"] == "run_created"


def test_control_api_rejects_invalid_active_run_limit() -> None:
    api = _api(_ActiveRunsSessions((_view("run-1"),)))

    response = asyncio.run(api.dispatch("GET", "/v1/runs/active?limit=0"))

    assert response.status_code == 400


def test_control_api_maps_capacity_rejection_to_429() -> None:
    api = _api(_RejectingSessions())

    response = asyncio.run(api.dispatch("GET", "/v1/runs/active"))

    assert response.status_code == 429
    assert response.body["code"] == "run_capacity_exceeded"
    assert response.body["capacity"] == "interactive"
    assert response.body["limit"] == 2
    assert response.body["active"] == 2
