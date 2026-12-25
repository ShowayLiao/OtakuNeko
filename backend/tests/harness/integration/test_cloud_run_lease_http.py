"""R01A: real HTTP accept_run leases for direct owners and reconciliation."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
from tests.backend.integration.test_http_agent_api import (
    _TEST_MODEL_CREDENTIAL,
    _TEST_MODEL_TARGET,
    _TEST_PROXY_SECRET,
    _BlockingFinalModel,
    _secure_agent_config,
)
from tests.harness.batch02_support import make_runtime
from tests.harness.integration.test_core_v2_early_dispatch import _GatedReadTool

from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.execution import TERMINAL_RUN_STATUSES
from otakuneko_backend.http_api import create_app

ORIGIN = "https://localhost:3443"


def _config(database_path: Path):
    return replace(
        _secure_agent_config(database_path),
        max_concurrent_runs_per_user=1,
        max_concurrent_runs_global=5,
    )


def _async_client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=ORIGIN,
        headers={
            "Origin": ORIGIN,
            "X-OtakuNeko-Frontend-Proxy-Secret": _TEST_PROXY_SECRET,
            "X-Model-Credential": _TEST_MODEL_CREDENTIAL,
        },
        trust_env=False,
        timeout=10.0,
    )


async def _setup(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "Synthetic Lease Owner"},
    )
    assert response.status_code == 201, response.text


async def _session(client: httpx.AsyncClient, key: str) -> str:
    response = await client.post(
        "/api/v2/agent/sessions",
        headers={"Idempotency-Key": key},
        json={},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["session_id"])


async def _accept(client: httpx.AsyncClient, session_id: str, key: str) -> httpx.Response:
    return await client.post(
        f"/api/v2/agent/sessions/{session_id}/runs",
        headers={"Idempotency-Key": key},
        json={
            "schema_version": "1.0",
            "client_request_id": key,
            "input": {"text": "synthetic lease accounting message"},
            "model": _TEST_MODEL_TARGET,
        },
    )


def _journal_status(path: Path, run_id: str) -> str | None:
    connection = sqlite3.connect(path, timeout=5.0)
    try:
        row = connection.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return None if row is None else str(row[0])
    finally:
        connection.close()


async def _wait_terminal(path: Path, run_id: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = _journal_status(path, run_id)
        if status in {item.value for item in TERMINAL_RUN_STATUSES}:
            return
        await asyncio.sleep(0.02)
    last = _journal_status(path, run_id)
    raise AssertionError(f"run {run_id} did not reach a terminal durable status (last={last!r})")


def _composition(tmp_path: Path, model: _BlockingFinalModel):
    journal_path = tmp_path / "journal.sqlite3"
    journal = SQLiteRunJournal(journal_path)
    transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
    runtime = make_runtime(model=model, tool=_GatedReadTool(), journal=journal)
    service = SessionService(runtime=runtime.runtime, journal=journal, transcript=transcript)
    return journal_path, journal, transcript, service


def test_http_accept_enforces_subject_quota_and_releases_on_terminal_status(tmp_path: Path) -> None:
    model = _BlockingFinalModel()
    journal_path, journal, transcript, service = _composition(tmp_path, model)
    app = create_app(
        config=_config(tmp_path / "business.sqlite3"),
        agent_sessions=service,
        agent_writes_enabled=True,
    )

    async def scenario() -> None:
        try:
            async with _async_client(app) as client:
                await _setup(client)
                first_session = await _session(client, "lease-session-1")
                second_session = await _session(client, "lease-session-2")
                owner_ref, tenant_id = transcript.owner(first_session) or ("", "")
                assert owner_ref and tenant_id
                guard = app.state.run_guard

                first = await _accept(client, first_session, "lease-request-1")
                assert first.status_code == 202, first.text
                first_run = str(first.json()["run_id"])
                assert await asyncio.to_thread(model.started.wait, 5)
                assert guard.active_for_owner(tenant_id=tenant_id, owner_ref=owner_ref) == 1

                # A different Session avoids the per-Session busy error: only the
                # authorized subject's Cloud concurrency quota can reject this.
                rejected = await _accept(client, second_session, "lease-request-2")
                assert rejected.status_code == 429, rejected.text
                assert rejected.json()["error"]["code"] == "rate_limited"
                assert rejected.headers.get("Retry-After")
                assert model.calls == 1
                assert len(list(journal._read_connection.execute("SELECT 1 FROM runs"))) == 1

                # Finish the first Run without reading its status yet: the durable
                # terminal state exists while the process-local lease still waits
                # for release or reconciliation.
                model.release.set()
                assert await asyncio.to_thread(model.finished.wait, 5)
                await _wait_terminal(journal_path, first_run)
                assert guard.active_for_owner(tenant_id=tenant_id, owner_ref=owner_ref) == 1

                # The real status route detects the terminal state and releases
                # the lease promptly, admitting a follow-up Run in the second Session.
                completed = await client.get(
                    f"/api/v2/agent/sessions/{first_session}/runs/{first_run}"
                )
                assert completed.status_code == 200, completed.text
                assert completed.json()["status"] == "succeeded"
                assert guard.active_for_owner(tenant_id=tenant_id, owner_ref=owner_ref) == 0

                follow_up = await _accept(client, second_session, "lease-request-2")
                assert follow_up.status_code == 202, follow_up.text
                assert follow_up.json()["run_id"] != first_run
                assert guard.active_for_owner(tenant_id=tenant_id, owner_ref=owner_ref) == 1
        finally:
            await service.aclose()

    try:
        asyncio.run(scenario())
    finally:
        journal.close()
        transcript.close()


def test_http_accept_reconciles_a_terminal_run_before_counting_next_lease(tmp_path: Path) -> None:
    model = _BlockingFinalModel()
    journal_path, journal, transcript, service = _composition(tmp_path, model)
    app = create_app(
        config=_config(tmp_path / "business.sqlite3"),
        agent_sessions=service,
        agent_writes_enabled=True,
    )

    async def scenario() -> None:
        try:
            async with _async_client(app) as client:
                await _setup(client)
                first_session = await _session(client, "reconcile-session-1")
                second_session = await _session(client, "reconcile-session-2")
                owner_ref, tenant_id = transcript.owner(first_session) or ("", "")
                assert owner_ref and tenant_id
                guard = app.state.run_guard

                first = await _accept(client, first_session, "reconcile-request-1")
                assert first.status_code == 202, first.text
                first_run = str(first.json()["run_id"])
                assert await asyncio.to_thread(model.started.wait, 5)

                model.release.set()
                assert await asyncio.to_thread(model.finished.wait, 5)
                await _wait_terminal(journal_path, first_run)
                # No status GET: the next accept_run itself reconciles the durable
                # terminal Run set and frees the stale process lease before acquire.
                assert guard.active_for_owner(tenant_id=tenant_id, owner_ref=owner_ref) == 1

                second = await _accept(client, second_session, "reconcile-request-2")
                assert second.status_code == 202, second.text
                second_run = str(second.json()["run_id"])
                assert second_run != first_run
                assert guard.active_count == 1
                assert guard.active_for_owner(tenant_id=tenant_id, owner_ref=owner_ref) == 1
                # The surviving lease is bound to the newly admitted Run, not the
                # terminal one: reconciling against only the new Run releases none.
                assert (
                    guard.reconcile_owner_runs(
                        tenant_id=tenant_id,
                        owner_ref=owner_ref,
                        active_run_ids={second_run},
                    )
                    == 0
                )
        finally:
            await service.aclose()

    try:
        asyncio.run(scenario())
    finally:
        journal.close()
        transcript.close()
