"""HTTP: independent tool tasks (``媒体资料整理``) through the Core Task Query.

The tool task is admitted as one durable Task Query whose reserved Run is the
only execution ledger: the browser declares the desired read-only tool scope, the
server freezes it into the task input, and the committed terminal Run is the only
source of the answer. The real loopback Media MCP server is exercised so the
frozen ``media_id`` re-verification sits in front of the actual business tool.
"""

from __future__ import annotations

import sqlite3
import time
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from tests.backend.integration.test_browser_agent_media_tools import (
    _agent_config as _media_agent_config,
)
from tests.backend.integration.test_browser_agent_media_tools import (
    _free_port,
    _invoke_turn,
    _start_media_mcp_server,
    _wait_for_mcp_server,
)
from tests.backend.integration.test_browser_agent_tools import (
    _MODEL_TARGET,
    _client,
    _final_turn,
    _setup_owner,
)

from harness_adapters.fakes.models import ScriptedModel, fake_model_capabilities
from harness_application.assist import ASSIST_SCHEMA_VERSION
from harness_core.contracts.context import SourceKind
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import ToolProposal
from harness_core.contracts.profile import ProfileRef
from otakuneko_backend.assist_purposes import (
    ASSIST_TASK_PROFILE_ID,
    MEDIA_DETAIL_CAPABILITY_ID,
    MEDIA_SUMMARY_GATHER,
)
from otakuneko_backend.http_api import create_app

_TASKS_PATH = "/api/v2/agent/tasks"
_MODEL_NAME = "fixture-model"
_TERMINAL_STATUSES = {"succeeded", "failed", "cancelled", "timed_out", "interrupted"}
_TOOL_IDS = [MEDIA_DETAIL_CAPABILITY_ID]


def _model(*turns: Any) -> ScriptedModel:
    return ScriptedModel(
        provider_id="fixture-provider",
        model_id=_MODEL_NAME,
        turns=turns,
        capabilities=fake_model_capabilities(),
    )


def _login_local(client: Any) -> None:
    response = client.post("/api/v2/auth/sessions/local", json={})
    assert response.status_code == 200, response.text


def _task_body(media_id: str) -> dict[str, Any]:
    return {
        "schema_version": ASSIST_SCHEMA_VERSION,
        "purpose": MEDIA_SUMMARY_GATHER.purpose_id,
        "input": {"media_id": media_id},
        "model": _MODEL_TARGET,
        "tool_capability_ids": list(_TOOL_IDS),
    }


def _proposal(media_id: str) -> ToolProposal:
    return ToolProposal(
        proposal_id="assist-media-proposal",
        capability_id=MEDIA_DETAIL_CAPABILITY_ID,
        capability_version="1.0.0",
        action_id="read",
        arguments={"media_id": media_id},
    )


def _poll_task(client: Any, task_id: str, *, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    body: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = client.get(f"{_TASKS_PATH}/{task_id}")
        assert response.status_code == 200, response.text
        body = response.json()
        if body["status"] in _TERMINAL_STATUSES:
            return body
        time.sleep(0.02)
    raise AssertionError(f"task did not settle: {body}")


def _journal_counts(tmp_path: Path) -> tuple[int, int]:
    with sqlite3.connect(tmp_path / "browser-agent" / "run-journal.sqlite3") as connection:
        runs = connection.execute("SELECT count(*) FROM runs").fetchone()[0]
        queries = connection.execute("SELECT count(*) FROM task_queries").fetchone()[0]
    return runs, queries


def test_tool_task_runs_one_tool_then_commits_summary(tmp_path: Path) -> None:
    port = _free_port()
    resource_url = f"http://127.0.0.1:{port}/mcp"
    server, thread, media_id = _start_media_mcp_server(tmp_path, port, resource_url)
    try:
        _wait_for_mcp_server(server, thread)
        model = _model(
            _invoke_turn(MEDIA_DETAIL_CAPABILITY_ID, {"media_id": media_id}),
            _final_turn('{"summary": "媒体资料摘要。"}'),
        )
        app = create_app(
            config=_media_agent_config(
                tmp_path, tmp_path / "business.sqlite3", mcp_url=resource_url
            ),
            agent_model=model,
        )
        with _client(app) as client:
            assert _setup_owner(client)
            accepted = client.post(
                _TASKS_PATH,
                headers={"Idempotency-Key": "assist-task-success"},
                json=_task_body(media_id),
            )
            assert accepted.status_code == 202, accepted.text
            body = accepted.json()
            assert body["schema_version"] == ASSIST_SCHEMA_VERSION
            assert body["status"] == "queued"
            assert body["status_url"] == f"{_TASKS_PATH}/{body['task_id']}"
            task_id = body["task_id"]

            settled = _poll_task(client, task_id)
            assert settled["status"] == "succeeded", settled
            assert settled["output"] == {"summary": "媒体资料摘要。"}
            assert settled["run_id"]

            # the whole task creates exactly one Task Query, one Run, no chat record
            assert _journal_counts(tmp_path) == (1, 1)
            sessions = client.get("/api/v2/agent/sessions")
            assert sessions.json()["items"] == []

        assert len(model.requests) == 2
        first, second = model.requests
        # round 1: exactly the declared read-only tool, round 2: no tools needed
        assert {definition.capability_id for definition in first.tool_definitions} == set(_TOOL_IDS)
        tool_results = [
            message for message in second.messages if message.source.kind is SourceKind.TOOL_RESULT
        ]
        assert len(tool_results) == 1
        assert "Media Synthetic Book" in tool_results[0].content
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_tool_task_guards_frozen_media_id_before_execution(tmp_path: Path) -> None:
    port = _free_port()
    resource_url = f"http://127.0.0.1:{port}/mcp"
    server, thread, media_id = _start_media_mcp_server(tmp_path, port, resource_url)
    try:
        _wait_for_mcp_server(server, thread)
        other_media = str(uuid4())
        model = _model(
            # the model tries to read a different resource than the frozen task input
            _invoke_turn(MEDIA_DETAIL_CAPABILITY_ID, {"media_id": other_media}),
            _final_turn('{"summary": "未读取到的摘要。"}'),
        )
        app = create_app(
            config=_media_agent_config(
                tmp_path, tmp_path / "business.sqlite3", mcp_url=resource_url
            ),
            agent_model=model,
        )
        with _client(app) as client:
            assert _setup_owner(client)
            accepted = client.post(
                _TASKS_PATH,
                headers={"Idempotency-Key": "assist-task-guard"},
                json=_task_body(media_id),
            )
            assert accepted.status_code == 202, accepted.text
            task_id = accepted.json()["task_id"]
            _poll_task(client, task_id)

        # the Executor rejected the out-of-scope resource before the business tool ran
        second = model.requests[1]
        tool_results = [
            message for message in second.messages if message.source.kind is SourceKind.TOOL_RESULT
        ]
        assert len(tool_results) == 1
        assert "media_scope_mismatch" in tool_results[0].content
        assert "Media Synthetic Book" not in tool_results[0].content
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_tool_task_duplicate_submit_binds_one_run(tmp_path: Path) -> None:
    port = _free_port()
    resource_url = f"http://127.0.0.1:{port}/mcp"
    server, thread, media_id = _start_media_mcp_server(tmp_path, port, resource_url)
    try:
        _wait_for_mcp_server(server, thread)
        model = _model(
            _invoke_turn(MEDIA_DETAIL_CAPABILITY_ID, {"media_id": media_id}),
            _final_turn('{"summary": "一次提交。"}'),
        )
        app = create_app(
            config=_media_agent_config(
                tmp_path, tmp_path / "business.sqlite3", mcp_url=resource_url
            ),
            agent_model=model,
        )
        with _client(app) as client:
            assert _setup_owner(client)
            first = client.post(
                _TASKS_PATH,
                headers={"Idempotency-Key": "assist-task-duplicate"},
                json=_task_body(media_id),
            )
            second = client.post(
                _TASKS_PATH,
                headers={"Idempotency-Key": "assist-task-duplicate"},
                json=_task_body(media_id),
            )
            assert first.status_code == second.status_code == 202
            assert first.json()["task_id"] == second.json()["task_id"]
            _poll_task(client, first.json()["task_id"])

            conflict = client.post(
                _TASKS_PATH,
                headers={"Idempotency-Key": "assist-task-duplicate"},
                json={**_task_body(media_id), "input": {"media_id": str(uuid4())}},
            )
            assert conflict.status_code == 409
            assert conflict.json()["error"]["code"] == "idempotency_conflict"

        assert _journal_counts(tmp_path) == (1, 1)
        assert len(model.requests) == 2
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_tool_task_status_is_uniformly_404_for_other_owners(tmp_path: Path) -> None:
    port = _free_port()
    resource_url = f"http://127.0.0.1:{port}/mcp"
    server, thread, media_id = _start_media_mcp_server(tmp_path, port, resource_url)
    try:
        _wait_for_mcp_server(server, thread)
        model = _model(
            _invoke_turn(MEDIA_DETAIL_CAPABILITY_ID, {"media_id": media_id}),
            _final_turn('{"summary": "归属校验。"}'),
        )
        app = create_app(
            config=_media_agent_config(
                tmp_path, tmp_path / "business.sqlite3", mcp_url=resource_url
            ),
            agent_model=model,
        )
        with _client(app) as client:
            assert _setup_owner(client)
            accepted = client.post(
                _TASKS_PATH,
                headers={"Idempotency-Key": "assist-task-ownership"},
                json=_task_body(media_id),
            )
            task_id = accepted.json()["task_id"]
            _poll_task(client, task_id)

            unknown = client.get(f"{_TASKS_PATH}/{uuid4()}")
            assert unknown.status_code == 404
            assert unknown.json() == {"error": {"code": "not_found"}}

        database = tmp_path / "browser-agent" / "agent-assist.sqlite3"
        with sqlite3.connect(database) as connection:
            connection.row_factory = sqlite3.Row
            foreign_task = f"assist-task-{uuid4().hex}"
            connection.execute(
                """
                INSERT INTO assist_tasks (
                    task_id, scope_key, tenant_id, principal_id, subject_ref, delegation_ref,
                    scopes_json, purpose_id, purpose_version, media_id, tool_capability_ids_json,
                    request_digest, model_name, model_endpoint, reasoning, budget_json, deadline,
                    input_version, created_at, query_id, run_id
                ) SELECT ?, ?, 'foreign-tenant', principal_id, subject_ref, delegation_ref,
                    scopes_json, purpose_id, purpose_version, media_id, tool_capability_ids_json,
                    request_digest, model_name, model_endpoint, reasoning, budget_json, deadline,
                    input_version, created_at, query_id, run_id
                FROM assist_tasks WHERE task_id = ?
                """,
                (foreign_task, f"foreign-scope-{uuid4().hex}", task_id),
            )
            # a task accepted without a bound Run is reported as queued
            queued_task = f"assist-task-{uuid4().hex}"
            connection.execute(
                """
                INSERT INTO assist_tasks (
                    task_id, scope_key, tenant_id, principal_id, subject_ref, delegation_ref,
                    scopes_json, purpose_id, purpose_version, media_id, tool_capability_ids_json,
                    request_digest, model_name, model_endpoint, reasoning, budget_json, deadline,
                    input_version, created_at
                ) SELECT ?, ?, tenant_id, principal_id, subject_ref, delegation_ref,
                    scopes_json, purpose_id, purpose_version, media_id, tool_capability_ids_json,
                    request_digest, model_name, model_endpoint, reasoning, budget_json, deadline,
                    input_version, created_at
                FROM assist_tasks WHERE task_id = ?
                """,
                (queued_task, f"queued-scope-{uuid4().hex}", task_id),
            )

        with _client(app) as client:
            _login_local(client)
            foreign = client.get(f"{_TASKS_PATH}/{foreign_task}")
            assert foreign.status_code == 404
            assert foreign.json() == {"error": {"code": "not_found"}}
            queued = client.get(f"{_TASKS_PATH}/{queued_task}")
            assert queued.status_code == 200
            assert queued.json()["status"] == "queued"
            assert "output" not in queued.json()
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_restart_refuses_unbound_credential_less_task_without_redispatch(tmp_path: Path) -> None:
    port = _free_port()
    resource_url = f"http://127.0.0.1:{port}/mcp"
    server, thread, _ = _start_media_mcp_server(tmp_path, port, resource_url)
    try:
        _wait_for_mcp_server(server, thread)
        model = _model(_final_turn('{"summary": "未使用。"}'))
        config = _media_agent_config(tmp_path, tmp_path / "business.sqlite3", mcp_url=resource_url)
        app = create_app(config=config, agent_model=model)
        with _client(app) as client:
            assert _setup_owner(client)
            # stop the dispatch loop so the accepted Query stays unbound
            client.portal.call(app.state.agent_composition.task_dispatch.stop)
            accepted = client.post(
                _TASKS_PATH,
                headers={"Idempotency-Key": "assist-task-unbound"},
                json=_task_body(str(uuid4())),
            )
            assert accepted.status_code == 202, accepted.text
            task_id = accepted.json()["task_id"]
            assert "run_id" not in accepted.json()

        restarted = _model(_final_turn('{"summary": "未使用。"}'))
        app2 = create_app(config=config, agent_model=restarted)
        with _client(app2) as client:
            _login_local(client)
            settled = _poll_task(client, task_id)
            assert settled["status"] == "failed"
            assert settled["safe_error_code"]
            assert "output" not in settled

        # a restart never re-dispatches to the provider and never binds a Run
        assert restarted.requests == ()
        assert _journal_counts(tmp_path)[1] == 1
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_bound_but_never_started_assist_run_is_settled_cancelled(tmp_path: Path) -> None:
    media_id = str(uuid4())
    port = _free_port()
    resource_url = f"http://127.0.0.1:{port}/mcp"
    server, thread, _ = _start_media_mcp_server(tmp_path, port, resource_url)
    try:
        _wait_for_mcp_server(server, thread)
        model = _model(_final_turn('{"summary": "未使用。"}'))
        app = create_app(
            config=_media_agent_config(
                tmp_path, tmp_path / "business.sqlite3", mcp_url=resource_url
            ),
            agent_model=model,
        )
        with _client(app) as client:
            assert _setup_owner(client)
            composition = app.state.agent_composition
            client.portal.call(composition.task_dispatch.stop)
            accepted = client.post(
                _TASKS_PATH,
                headers={"Idempotency-Key": "assist-task-never-started"},
                json=_task_body(media_id),
            )
            assert accepted.status_code == 202, accepted.text
            task_id = accepted.json()["task_id"]

            # reserve the Run without handing it to Session execution
            reservations = client.portal.call(
                composition.task_dispatch._dispatcher.dispatch_available
            )
            assert len(reservations) == 1
            run_id = reservations[0].run_id

            state = client.portal.call(
                partial(
                    composition.sessions.settle_unstarted_task_run,
                    run_id,
                    reason_code="model_credential_unavailable",
                )
            )
            assert state is not None
            assert state.status is RunStatus.CANCELLED

            settled = _poll_task(client, task_id)
            assert settled["status"] == "cancelled"
            assert settled["run_id"] == run_id
            assert settled["safe_error_code"] == "model_credential_unavailable"

        assert model.requests == ()
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_tool_task_profile_is_registered_for_media_summary(tmp_path: Path) -> None:
    port = _free_port()
    resource_url = f"http://127.0.0.1:{port}/mcp"
    server, thread, media_id = _start_media_mcp_server(tmp_path, port, resource_url)
    try:
        _wait_for_mcp_server(server, thread)
        app = create_app(
            config=_media_agent_config(
                tmp_path, tmp_path / "business.sqlite3", mcp_url=resource_url
            ),
            agent_model=_model(_final_turn('{"summary": "未使用。"}')),
        )
        with _client(app):
            composition = app.state.agent_composition
            profile = composition.runtime._profile_registry.resolve(
                ProfileRef(profile_id=ASSIST_TASK_PROFILE_ID, version="1.0")
            )
            assert profile.capability_allowlist == frozenset({MEDIA_DETAIL_CAPABILITY_ID})
            assert profile.budget_limit.max_model_calls == 2
            assert profile.budget_limit.max_tool_calls == 1
    finally:
        server.should_exit = True
        thread.join(timeout=10)
