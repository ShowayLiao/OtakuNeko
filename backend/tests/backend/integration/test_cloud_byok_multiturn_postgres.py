from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.model.credentials import current_model_credential
from harness_adapters.state.postgres import PostgresRunJournal
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.sessions.postgres_titles import PostgresTitleJobStore
from harness_application.sessions.postgres_transcript import PostgresTranscript
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.titles import SqliteTitleJobStore
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamOpened,
    ModelTextDelta,
)
from harness_core.ports.admission import RunAdmissionPort
from harness_core.ports.application_events import ApplicationEventSource, RunProjectionReader
from harness_core.ports.artifacts import ToolResultArtifactPort
from harness_core.ports.journal import RunJournalPort
from harness_core.ports.models import ModelGateway
from harness_core.ports.recovery import RunRecoveryStorePort
from harness_host.catalog_guard import RunCatalogStore
from harness_host.postgres_catalog_store import PostgresRunCatalogStore
from otakuneko_backend.agent_http_api import _PROGRESS_DEDUPE_LIMIT, _exception_response
from otakuneko_backend.assist_store import AssistStore
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app
from otakuneko_backend.postgres_assist_store import PostgresAssistStore

_ORIGIN = "https://app.example.com"
_PROXY_SECRET = "synthetic-cloud-proxy-secret-with-at-least-32-bytes"
_MODEL_TARGET = {"name": "deepseek-flash", "endpoint": "https://api.deepseek.com/chat/completions"}


class _MultiChunkStreamingModel(ModelGateway):
    """Scripted DeepSeek-style streaming model emitting >32 deltas on every turn."""

    capabilities = fake_model_capabilities()

    def __init__(self, *, chunk_count: int = 48) -> None:
        self.chunk_count = chunk_count
        self.requests: list[ModelRequest] = []
        self.credentials: list[str | None] = []

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("browser Agent must use streaming")

    async def stream_control(self, request: ModelRequest):
        turn = len(self.requests) + 1
        self.requests.append(request)
        self.credentials.append(current_model_credential())
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted-deepseek",
            ordered_offset=0,
        )
        prefix = f"OPENING_T{turn}:"
        parts = [prefix] + [f"[{turn}.{i}]" for i in range(self.chunk_count)]
        for offset, part in enumerate(parts, start=1):
            yield ModelTextDelta(
                model_call_id=request.model_call_id,
                text=part,
                ordered_offset=offset,
            )
        answer = "".join(parts)
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="scripted-deepseek",
                model_id="deepseek-flash",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content=answer),
                ),
                finish_reason=FinishReason.STOP,
            ),
            ordered_offset=len(parts) + 1,
        )


def test_postgres_adapters_match_sqlite_and_port_signatures() -> None:
    for protocol in (
        RunJournalPort,
        RunAdmissionPort,
        ApplicationEventSource,
        RunProjectionReader,
        RunRecoveryStorePort,
        ToolResultArtifactPort,
    ):
        for name, proto_attr in protocol.__dict__.items():
            if name.startswith("_") or not callable(proto_attr):
                continue
            assert hasattr(PostgresRunJournal, name), f"PostgresRunJournal missing {name}"
            pg_sig = inspect.signature(getattr(PostgresRunJournal, name))
            proto_sig = inspect.signature(proto_attr)
            assert list(pg_sig.parameters) == list(proto_sig.parameters), (
                f"{protocol.__name__}.{name}: PG {pg_sig} != Port {proto_sig}"
            )

    def _assert_same_params(name: str, pg_cls: type[Any], sq_cls: type[Any]) -> None:
        for attr in sorted(dir(sq_cls)):
            if attr.startswith("_"):
                continue
            sq_m = getattr(sq_cls, attr)
            if not callable(sq_m):
                continue
            assert hasattr(pg_cls, attr), f"{name} PG missing {attr}"
            pg_params = inspect.signature(getattr(pg_cls, attr)).parameters
            sq_params = inspect.signature(sq_m).parameters
            assert set(pg_params) == set(sq_params), (
                f"{name}.{attr}: PG {pg_params} != SQLite {sq_params}"
            )

    _assert_same_params("RunJournal", PostgresRunJournal, SQLiteRunJournal)
    _assert_same_params("Transcript", PostgresTranscript, SQLiteTranscript)
    _assert_same_params("TitleJobStore", PostgresTitleJobStore, SqliteTitleJobStore)
    _assert_same_params("CatalogStore", PostgresRunCatalogStore, RunCatalogStore)
    _assert_same_params("AssistStore", PostgresAssistStore, AssistStore)


def test_progress_buffer_and_dedupe_limit_retain_opening_chunks() -> None:
    assert SessionService._PROGRESS_EVENTS_PER_RUN >= 256
    assert _PROGRESS_DEDUPE_LIMIT > SessionService._PROGRESS_EVENTS_PER_RUN


def test_exception_response_classifies_internal_errors_and_redacts_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR, logger="otakuneko_backend.agent_http_api")
    bad_input = _exception_response(ValueError("bad value"))
    assert bad_input.status_code == 400
    assert bad_input.body == b'{"error":{"code":"invalid_request"}}'

    for err in (
        TypeError("complete() got unexpected keyword argument 'terminal' SECRET_TOKEN"),
        KeyError("SECRET_FIELD"),
        RuntimeError("SENSITIVE_PROVIDER_PAYLOAD"),
    ):
        response = _exception_response(err)
        assert response.status_code == 500
        assert response.body == b'{"error":{"code":"internal_error"}}'

    assert "SECRET_TOKEN" not in caplog.text
    assert "SECRET_FIELD" not in caplog.text
    assert "SENSITIVE_PROVIDER_PAYLOAD" not in caplog.text
    assert "type=TypeError" in caplog.text
    assert "type=KeyError" in caplog.text


def _cloud_pg_config(dsn: str, tmp_path: Path) -> BackendConfig:
    return BackendConfig(
        database_backend="postgresql",
        sqlite_path=None,
        postgres_dsn=dsn,
        harness_db_backend="postgresql",
        harness_postgres_dsn=dsn,
        deployment_mode="server_multi_user",
        allow_remote_registration=True,
        public_origin=_ORIGIN,
        reverse_proxy_secret=_PROXY_SECRET,
        local_setup_secret=None,
        trusted_issuers=frozenset(),
        http_cursor_secret="c" * 48,
        mcp_internal_secret="m" * 48,
        attachment_data_dir=tmp_path / "attachments",
        agent_model_endpoints=("https://api.deepseek.com/chat/completions",),
        mcp_dynamic_registration_enabled=False,
        personal_background_learning_enabled=False,
        debug_capture_allowed=False,
        agent_budget_mode="bounded",
        trial_enabled=False,
        rate_limits_enabled=True,
        max_concurrent_runs_per_user=1,
        max_concurrent_runs_global=30,
        conversation_retention_days=14,
    )


def _proxy_client(app: Any) -> TestClient:
    return TestClient(
        app,
        base_url="http://app.example.com",
        headers={
            "Origin": _ORIGIN,
            "X-Otakuneko-Proxy-Secret": _PROXY_SECRET,
        },
    )


def _register(client: TestClient, username: str) -> str:
    legal = client.get("/api/v2/auth/legal").json()
    response = client.post(
        "/api/v2/auth/register",
        json={
            "username": username,
            "password": "CorrectHorse1!",
            "display_name": username,
            "legal_accepted": True,
            "terms_version": legal["terms_version"],
            "privacy_version": legal["privacy_version"],
        },
    )
    assert response.status_code == 201, response.text
    cookie = response.cookies.get("otakuneko_session")
    assert cookie
    return cookie


def _wait_terminal(client: TestClient, session_id: str, run_id: str) -> dict[str, Any]:
    for _ in range(200):
        response = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        assert response.status_code == 200, f"{response.status_code}: {response.text}"
        status = response.json()
        if status["status"] in {"succeeded", "failed", "cancelled", "timed_out"}:
            return status
        time.sleep(0.02)
    raise AssertionError(f"run {run_id} did not reach terminal state")


def _send_turn(
    client: TestClient,
    session_id: str,
    *,
    request_id: str,
    text: str,
    credential: str,
) -> dict[str, Any]:
    accepted = client.post(
        f"/api/v2/agent/sessions/{session_id}/runs",
        headers={
            "Idempotency-Key": request_id,
            "X-Model-Credential": credential,
        },
        json={
            "schema_version": "1.0",
            "client_request_id": request_id,
            "input": {"text": text},
            "model": _MODEL_TARGET,
        },
    )
    assert accepted.status_code == 202, f"{accepted.status_code}: {accepted.text}"
    run_id = str(accepted.json()["run_id"])
    return _wait_terminal(client, session_id, run_id)


@pytest.mark.skipif(
    not os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"),
    reason="OTAKUNEKO_TEST_POSTGRES_DSN is not configured",
)
def test_cloud_byok_multiturn_postgres_round_trip(tmp_path: Path) -> None:
    dsn = os.environ["OTAKUNEKO_TEST_POSTGRES_DSN"]
    config = _cloud_pg_config(dsn, tmp_path)
    model = _MultiChunkStreamingModel(chunk_count=48)
    app = create_app(config=config, agent_model=model)
    suffix = str(time.time_ns())
    user_a = f"alice_{suffix}"
    user_b = f"bob_{suffix}"

    with _proxy_client(app) as client_a:
        cookie_a = _register(client_a, user_a)
        client_a.headers["Cookie"] = f"otakuneko_session={cookie_a}"
        created = client_a.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": f"sess-a-{suffix}"},
            json={},
        )
        assert created.status_code == 201, created.text
        session_a = created.json()["session_id"]

        # Idempotent session creation retry must return the same SessionRef.
        created_retry = client_a.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": f"sess-a-{suffix}"},
            json={},
        )
        assert created_retry.status_code == 201, created_retry.text
        assert created_retry.json()["session_id"] == session_a

        # 5 consecutive turns in the same session.
        run_ids: list[str] = []
        for turn in range(1, 6):
            status = _send_turn(
                client_a,
                session_a,
                request_id=f"run-a-{suffix}-{turn}",
                text=f"turn {turn} hello",
                credential=f"SYNTHETIC_BYOK_A_{turn}",
            )
            assert status["status"] == "succeeded", status
            assert status["final_answer"].startswith(f"OPENING_T{turn}:"), status["final_answer"]
            assert f"[{turn}.0]" in status["final_answer"]
            assert f"[{turn}.47]" in status["final_answer"]
            run_ids.append(status["run_id"])

            stream = client_a.get(
                f"/api/v2/agent/sessions/{session_a}/runs/{status['run_id']}/events?after=0",
                headers={"Accept": "text/event-stream"},
            )
            assert stream.status_code == 200
            assert f"OPENING_T{turn}:" in stream.text
            assert f"SYNTHETIC_BYOK_A_{turn}" not in stream.text

        # Multi-turn context carried into turn 5.
        turn5_texts = [msg.content for msg in model.requests[4].messages]
        assert "turn 1 hello" in turn5_texts
        assert "turn 4 hello" in turn5_texts

        # Sidebar projection shows terminal status and no lingering active run.
        sessions_resp = client_a.get("/api/v2/agent/sessions")
        assert sessions_resp.status_code == 200, sessions_resp.text
        row = next(
            item for item in sessions_resp.json()["items"] if item["session_id"] == session_a
        )
        assert row["active_run_id"] is None
        assert row["last_run"]["status"] == "succeeded"
        assert row["last_run"]["run_id"] == run_ids[-1]

        # Read watermark clamps values beyond max_position and returns consistent state.
        read_resp = client_a.post(
            f"/api/v2/agent/sessions/{session_a}/read",
            json={"schema_version": "1.0", "position": 999_999},
        )
        assert read_resp.status_code == 200, read_resp.text
        assert read_resp.json()["read_position"] == read_resp.json()["max_position"]
        assert read_resp.json()["unread_count"] == 0

        # Multi-user isolation and second user outbox cursor behavior.
        with _proxy_client(app) as client_b:
            cookie_b = _register(client_b, user_b)
            client_b.headers["Cookie"] = f"otakuneko_session={cookie_b}"
            assert client_b.get(f"/api/v2/agent/sessions/{session_a}/transcript").status_code == 404
            assert (
                client_b.get(f"/api/v2/agent/sessions/{session_a}/runs/{run_ids[0]}").status_code
                == 404
            )
            # Second user's earliest outbox cursor must stay 0 (no snapshot_required loop).
            ev_b = client_b.get("/api/v2/agent/events?after=0")
            assert ev_b.status_code == 200, ev_b.text
            assert ev_b.json()["snapshot_required"] is False

            created_b = client_b.post(
                "/api/v2/agent/sessions",
                headers={"Idempotency-Key": f"sess-b-{suffix}"},
                json={},
            )
            assert created_b.status_code == 201
            session_b = created_b.json()["session_id"]
            status_b1 = _send_turn(
                client_b,
                session_b,
                request_id=f"run-b-{suffix}-1",
                text="bob turn 1",
                credential="SYNTHETIC_BYOK_B_1",
            )
            status_b2 = _send_turn(
                client_b,
                session_b,
                request_id=f"run-b-{suffix}-2",
                text="bob turn 2",
                credential="SYNTHETIC_BYOK_B_2",
            )
            assert status_b1["status"] == "succeeded"
            assert status_b2["status"] == "succeeded"
            ev_b_after = client_b.get("/api/v2/agent/events?after=0")
            assert ev_b_after.status_code == 200
            assert ev_b_after.json()["snapshot_required"] is False

            del_b = client_b.delete(f"/api/v2/agent/sessions/{session_b}")
            assert del_b.status_code == 204, del_b.text

    # Simulate browser refresh / fresh backend process against the same PG DB.
    restarted_model = _MultiChunkStreamingModel(chunk_count=48)
    restarted_app = create_app(config=config, agent_model=restarted_model)
    with _proxy_client(restarted_app) as client_a:
        client_a.headers["Cookie"] = f"otakuneko_session={cookie_a}"
        snap = client_a.get("/api/v2/agent/events/snapshot")
        assert snap.status_code == 200, snap.text
        assert snap.json()["active_runs"] == []

        transcript = client_a.get(f"/api/v2/agent/sessions/{session_a}/transcript")
        assert transcript.status_code == 200, transcript.text
        assert [entry["role"] for entry in transcript.json()["entries"]] == [
            "user",
            "assistant",
        ] * 5

        status_6 = _send_turn(
            client_a,
            session_a,
            request_id=f"run-a-{suffix}-6",
            text="turn 6 after refresh",
            credential="SYNTHETIC_BYOK_A_6",
        )
        assert status_6["status"] == "succeeded", status_6
        assert status_6["final_answer"].startswith("OPENING_T1:")

        # Clean up session A and verify delete succeeds without KeyError.
        deleted = client_a.delete(f"/api/v2/agent/sessions/{session_a}")
        assert deleted.status_code == 204, deleted.text

        # Make sure no BYOK credential leaked into Postgres tables while pool is open.
        pool = restarted_app.state.agent_composition.harness_pool
        assert pool is not None
        with pool.transaction() as conn:
            for schema_table in (
                "harness_journal.runs",
                "harness_journal.runtime_events",
                "harness_journal.run_admissions",
                "harness_journal.run_state_outbox",
                "harness_transcript.transcript_entries",
            ):
                row = conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM {schema_table} AS t "
                    "WHERE CAST(to_json(t) AS TEXT) LIKE '%SYNTHETIC_BYOK_%'"
                ).fetchone()
                assert int(row["cnt"]) == 0

        # Verify journal lease claim/renew/release and inspector queries against real PG 16.
        journal = restarted_app.state.agent_composition.journal
        lease = asyncio.run(journal.claim_journal_lease("host-a", now=100.0, expires_at=160.0))
        assert lease is not None
        renewed = asyncio.run(journal.renew_journal_lease(lease, now=120.0, expires_at=180.0))
        assert renewed is not None and renewed.version == lease.version + 1
        asyncio.run(journal.release_journal_lease(renewed))
        assert (
            asyncio.run(
                journal.list_inspector_runs(
                    tenant_id="tenant-unused",
                    owner_ref="owner-unused",
                    limit=10,
                )
            )
            == ()
        )
    _ = replace


@pytest.mark.skipif(
    not os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"),
    reason="OTAKUNEKO_TEST_POSTGRES_DSN is not configured",
)
def test_cloud_ask_user_postgres_round_trip(tmp_path: Path) -> None:
    """Verify ask_user submit_user_input succeeds on PostgresRunJournal (no HTTP 500)."""
    from tests.harness.integration.test_ask_user import _ASK_PROPOSAL, AskThenFinalModel

    dsn = os.environ["OTAKUNEKO_TEST_POSTGRES_DSN"]
    config = _cloud_pg_config(dsn, tmp_path)
    model = AskThenFinalModel((_ASK_PROPOSAL,))
    app = create_app(config=config, agent_model=model)
    suffix = str(time.time_ns())
    user = f"askuser_{suffix}"

    with _proxy_client(app) as client:
        cookie = _register(client, user)
        client.headers["Cookie"] = f"otakuneko_session={cookie}"
        created = client.post(
            "/api/v2/agent/sessions",
            headers={"Idempotency-Key": f"sess-ask-{suffix}"},
            json={},
        )
        assert created.status_code == 201, created.text
        session_id = str(created.json()["session_id"])

        run_id_req = f"run-ask-{suffix}"
        accepted = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs",
            headers={
                "Idempotency-Key": run_id_req,
                "X-Model-Credential": "SYNTHETIC_ASK_USER_KEY",
            },
            json={
                "schema_version": "1.0",
                "client_request_id": run_id_req,
                "input": {"text": "帮我决定怎么做"},
                "model": _MODEL_TARGET,
            },
        )
        assert accepted.status_code == 202, accepted.text
        run_id = str(accepted.json()["run_id"])

        pending: dict[str, Any] = {}
        for _ in range(200):
            status = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
            assert status.status_code == 200, status.text
            body = status.json()
            if body.get("status") == "waiting_input":
                pending = body
                break
            time.sleep(0.02)
        assert pending, "run never entered waiting_input on PostgreSQL"
        question = pending["pending_question"]
        question_id = str(question["question_id"])

        command_id = f"ans-{suffix}-1"
        answer_body = {
            "schema_version": "1.0",
            "command_id": command_id,
            "expected_state_version": pending["state_version"],
            "answer": {
                "schema_version": "1.0",
                "question_id": question_id,
                "kind": "choice",
                "option_id": "option-2",
            },
            "model": _MODEL_TARGET,
        }
        answered = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/questions/{question_id}/answer",
            headers={
                "Idempotency-Key": command_id,
                "X-Model-Credential": "SYNTHETIC_ASK_USER_KEY",
            },
            json=answer_body,
        )
        assert answered.status_code == 200, answered.text
        assert answered.json()["receipt"]["status"] == "answered"

        terminal = _wait_terminal(client, session_id, run_id)
        assert terminal["status"] == "succeeded", terminal
        assert terminal["final_answer"] == "已按你的选择继续"
        assert len(model.requests) == 2

        # Same command_id replays idempotently without calling the model again.
        replay = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/questions/{question_id}/answer",
            headers={
                "Idempotency-Key": command_id,
                "X-Model-Credential": "SYNTHETIC_ASK_USER_KEY",
            },
            json=answer_body,
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["status"] == "succeeded"

        # Different command_id with stale state_version returns 409 Conflict.
        stale_id = f"ans-{suffix}-2"
        stale = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/questions/{question_id}/answer",
            headers={
                "Idempotency-Key": stale_id,
                "X-Model-Credential": "SYNTHETIC_ASK_USER_KEY",
            },
            json={**answer_body, "command_id": stale_id},
        )
        assert stale.status_code == 409, stale.text
        assert len(model.requests) == 2

        transcript = client.get(
            f"/api/v2/agent/sessions/{session_id}/transcript",
            params={"limit": 100},
        )
        assert transcript.status_code == 200, transcript.text
        entries = transcript.json()["entries"]
        assert any(entry["entry_id"] == f"{run_id}:answer:{question_id}" for entry in entries)
        assert any(entry["role"] == "assistant" for entry in entries)

        deleted = client.delete(f"/api/v2/agent/sessions/{session_id}")
        assert deleted.status_code == 204, deleted.text
