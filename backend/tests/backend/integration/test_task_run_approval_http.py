"""HTTP surface for trusted task-Run approvals.

A task Run has no Session.  The route authenticates the caller with the local
owner cookie and a same-origin write check, then delegates to the Host Session
service, which revalidates the approval against the durable Task Query record.
The test drives the real Host composition (fake model/tool) and the business
HTTP application against the same approval.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
from tests.backend.integration.test_http_media import _config
from tests.harness.integration.test_task_run_approval import (
    _host,
    _start_waiting_run,
    _wait_terminal,
)

from harness_core.contracts.execution import RunStatus
from otakuneko_backend.http_api import create_app

SETUP_SECRET = "test-only-setup-secret"
TASK_APPROVAL_PATH = "/api/v2/personal/task-runs/{run_id}/approvals/{approval_id}"


def _approval_path(run_id: str, approval_id: str) -> str:
    return TASK_APPROVAL_PATH.format(run_id=run_id, approval_id=approval_id)


def _payload(
    command_id: str,
    expected_state_version: int,
    decision: str = "approve",
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "command_id": command_id,
        "expected_state_version": expected_state_version,
        "decision": decision,
    }


async def _setup_local_owner(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": SETUP_SECRET},
        json={"display_name": "Local Owner"},
    )
    assert response.status_code == 201, response.text


def _client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1",
        headers={"Origin": "http://127.0.0.1"},
    )


def test_task_run_approval_http_round_trip(tmp_path: Path) -> None:
    async def scenario() -> None:
        host_dir = tmp_path / "host"
        host_dir.mkdir()
        host = _host(host_dir)
        try:
            waiting, run_id, approval_id = await _start_waiting_run(host)
            app = create_app(
                config=_config(tmp_path / "business.sqlite3"),
                task_sessions=host.sessions,
            )
            path = _approval_path(run_id, approval_id)
            async with _client(app) as client:
                await _setup_local_owner(client)

                command_id = "task-approval-http-1"
                payload = _payload(command_id, waiting.state_version)

                async with _client(app) as anonymous:
                    unauthenticated = await anonymous.post(
                        path,
                        headers={"Idempotency-Key": command_id},
                        json=payload,
                    )
                assert unauthenticated.status_code == 401, unauthenticated.text

                mismatched_key = await client.post(
                    path,
                    headers={"Idempotency-Key": "different-key"},
                    json=payload,
                )
                assert mismatched_key.status_code == 400, mismatched_key.text

                missing_key = await client.post(path, json=payload)
                assert missing_key.status_code == 400, missing_key.text

                bad_decision = await client.post(
                    path,
                    headers={"Idempotency-Key": "task-approval-http-bad"},
                    json=_payload("task-approval-http-bad", waiting.state_version, "maybe"),
                )
                assert bad_decision.status_code == 400, bad_decision.text

                unknown_run = await client.post(
                    _approval_path("run-missing", approval_id),
                    headers={"Idempotency-Key": "task-approval-http-unknown"},
                    json=_payload("task-approval-http-unknown", waiting.state_version),
                )
                assert unknown_run.status_code == 404, unknown_run.text

                approved = await client.post(
                    path,
                    headers={"Idempotency-Key": command_id},
                    json=payload,
                )
                assert approved.status_code == 200, approved.text
                body = approved.json()
                assert body["schema_version"] == "1.0"
                assert body["run_id"] == run_id
                assert body["approval_id"] == approval_id
                assert body["command_id"] == command_id
                assert body["decision"] == "approve"
                assert body["status"] == "approved"

                terminal = await _wait_terminal(host, run_id)
                assert terminal.status is RunStatus.SUCCEEDED

                # The approval is consumed and the Task Query is closed, so the durable
                # binding validation rejects a replayed command instead of replaying the
                # receipt: the route maps that to not_found, matching a run/approval that
                # is no longer decidable from the durable authority.
                replay = await client.post(
                    path,
                    headers={"Idempotency-Key": command_id},
                    json=payload,
                )
                assert replay.status_code == 404, replay.text
                assert replay.json()["error"]["code"] == "not_found"

            fail_closed = create_app(config=_config(tmp_path / "fail-closed.sqlite3"))
            async with _client(fail_closed) as client:
                await _setup_local_owner(client)
                unavailable = await client.post(
                    path,
                    headers={"Idempotency-Key": command_id},
                    json=payload,
                )
                assert unavailable.status_code == 503, unavailable.text
                assert unavailable.json()["error"]["code"] == "task_approval_unavailable"
        finally:
            await host.aclose()

    asyncio.run(scenario())
