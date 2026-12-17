"""RI8c: Hook lifecycle-call diagnostics are scoped to one authorized Run."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.session import CommandActor, CreateRunCommand
from harness_core.lifecycle.kernel import LifecycleCallOutcome, LifecycleCallRecord
from harness_core.lifecycle.registry import ExtensionPoint
from harness_host.run_inspector import RunInspectorService
from otakuneko_backend.agent_inspector_api import create_inspector_routes

_NOW = "2026-12-02T00:00:00Z"


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _record(run_id: str, extension_id: str) -> LifecycleCallRecord:
    return LifecycleCallRecord(
        point=ExtensionPoint.APPROVAL_REVIEW,
        run_id=run_id,
        operation="review",
        outcome=LifecycleCallOutcome.RETURNED,
        occurred_at=_NOW,
        elapsed_ms=3,
        extension_id=extension_id,
        extension_version="1.0",
    )


class _FakeLifecycle:
    def __init__(self, records: tuple[LifecycleCallRecord, ...]) -> None:
        self._records = records

    @property
    def diagnostics(self) -> tuple[LifecycleCallRecord, ...]:
        return self._records


class _Harness:
    def __init__(self, directory: Path, *, lifecycle: object | None) -> None:
        self.journal = SQLiteRunJournal(directory / "journal.sqlite3")
        self.transcript = SQLiteTranscript(directory / "transcript.sqlite3")
        self.sessions = SessionService(
            runtime=make_runtime(model=FakeModelB(), journal=self.journal).runtime,
            journal=self.journal,
            transcript=self.transcript,
        )
        self.inspector = RunInspectorService(
            authorizer=self.sessions,
            reader=self.journal,
            lifecycle=lifecycle,  # type: ignore[arg-type]
            cursor_key=b"ri8-lifecycle-diagnostics-key-32b",
        )
        self.identity = _identity()
        self.session_id = self.sessions.create_session(self.identity).session_id

    def close(self) -> None:
        self.transcript.close()
        self.journal.close()


def _seed_run(harness: _Harness, run_id: str, *, session_id: str | None = None) -> str:
    session_id = session_id or harness.session_id
    request = make_run_request(session_id=session_id, client_request_id=f"request-{run_id}")
    actor = CommandActor(
        principal_id="user-1",
        tenant_id="tenant-1",
        session_id=session_id,
        run_kind="conversation",
        principal_kind="user",
        authorization_subject_ref="user-1",
    )
    context = make_context(
        principal_id="user-1",
        tenant_id="tenant-1",
        capability_allowlist=frozenset({"anime"}),
        run_id=run_id,
        session_id=session_id,
    )

    async def scenario() -> None:
        await harness.journal.reserve(
            CreateRunCommand(
                command_id=f"request-{run_id}",
                expected_state_version=0,
                actor=actor,
                request=request,
                execution_context=context,
            ),
            run_id=run_id,
        )

    asyncio.run(scenario())
    return run_id


def test_lifecycle_diagnostics_are_scoped_to_the_authorized_run(tmp_path: Path) -> None:
    lifecycle = _FakeLifecycle(
        (
            _record("run-a", "reviewer-1"),
            _record("run-b", "reviewer-2"),
            _record("run-a", "reviewer-3"),
        )
    )
    harness = _Harness(tmp_path, lifecycle=lifecycle)
    try:
        run_a = _seed_run(harness, "run-a")
        second_session = harness.sessions.create_session(harness.identity).session_id
        _seed_run(harness, "run-b", session_id=second_session)
        page = asyncio.run(
            harness.inspector.lifecycle_diagnostics(
                harness.identity, session_id=harness.session_id, run_id=run_a
            )
        )
        assert page.available is True
        assert [record.extension_id for record in page.records] == ["reviewer-1", "reviewer-3"]
        body = page.to_dict()
        assert body["schema_version"] == "1.0"
        assert body["available"] is True
        assert body["records"][0] == {
            "point": "approval.review",
            "run_id": "run-a",
            "operation": "review",
            "outcome": "returned",
            "occurred_at": _NOW,
            "elapsed_ms": 3,
            "extension_id": "reviewer-1",
            "extension_version": "1.0",
        }
        # The record projection carries no payload or reviewer reason field.
        assert "payload" not in body["records"][0]
    finally:
        harness.close()


def test_lifecycle_diagnostics_report_unavailable_without_a_kernel(tmp_path: Path) -> None:
    harness = _Harness(tmp_path, lifecycle=None)
    try:
        run = _seed_run(harness, "run-c")
        page = asyncio.run(
            harness.inspector.lifecycle_diagnostics(
                harness.identity, session_id=harness.session_id, run_id=run
            )
        )
        assert page.available is False
        assert page.records == ()
        assert page.to_dict()["records"] == []
    finally:
        harness.close()


def test_lifecycle_diagnostics_reject_an_unauthorized_run(tmp_path: Path) -> None:
    harness = _Harness(tmp_path, lifecycle=_FakeLifecycle(()))
    try:
        run = _seed_run(harness, "run-d")
        other = AuthenticatedIdentity(
            principal_id="user-2",
            principal_kind="user",
            tenant_id="tenant-1",
            roles=frozenset({"user"}),
            scopes=frozenset({"anime:read"}),
            capability_allowlist=frozenset({"anime"}),
            policy_version="policy-1",
        )
        with pytest.raises(SessionAccessDenied):
            asyncio.run(
                harness.inspector.lifecycle_diagnostics(
                    other, session_id=harness.session_id, run_id=run
                )
            )
    finally:
        harness.close()


def test_inspector_routes_expose_the_diagnostics_endpoint() -> None:
    routes = create_inspector_routes(
        inspector=lambda: None,
        identity=lambda request: _identity(),
    )
    paths = {route.path for route in routes}
    assert all(path.startswith("/api/v2/agent/") for path in paths)
    assert any(path.endswith("/inspector/diagnostics") for path in paths)
