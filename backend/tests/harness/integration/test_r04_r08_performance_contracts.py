"""R04-R08 contract and regression tests: pagination pushdown, bounded summaries,
targeted abnormal-only repair, and citation projection filtering.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
from tests.backend.integration.test_http_agent_api import (
    _TEST_MODEL_CREDENTIAL,
    _TEST_PROXY_SECRET,
    _BlockingFinalModel,
    _secure_agent_config,
)
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.integration.test_core_v2_early_dispatch import _GatedReadTool
from tests.harness.support import FIXED_NOW, make_context, make_run_state

from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole
from harness_core.contracts.execution import RunResult, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.models import Disposition, FinalAnswer
from harness_core.contracts.session import CommandActor, CreateRunCommand
from otakuneko_backend.agent_http_api import WebRetrievalAgentDependencies
from otakuneko_backend.http_api import create_app
from otakuneko_backend.web_retrieval_access import (
    WebCitationProjection,
    make_web_citation_projector,
)

ORIGIN = "https://localhost:3443"


def _identity(principal: str, tenant: str) -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal,
        principal_kind="user",
        tenant_id=tenant,
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


async def _seed_turn(
    journal: SQLiteRunJournal,
    transcript: SQLiteTranscript,
    *,
    identity: AuthenticatedIdentity,
    session_id: str,
    run_id: str,
    assistant_text: str,
    write_assistant: bool = True,
    complete_admission: bool = True,
    user_text: str | None = None,
) -> None:
    actor = CommandActor(
        principal_id=identity.principal_id,
        principal_kind=identity.principal_kind,
        tenant_id=identity.tenant_id,
        session_id=session_id,
    )
    req = make_run_request(session_id=session_id, client_request_id=f"req-{run_id}")
    ctx = make_context(
        principal_id=identity.principal_id,
        principal_kind=identity.principal_kind,
        tenant_id=identity.tenant_id,
        roles=identity.roles,
        scopes=identity.scopes,
        run_id=run_id,
        trace_id=f"trace-{run_id}",
        session_id=session_id,
        capability_allowlist=identity.capability_allowlist,
        policy_version=identity.policy_version,
    )
    cmd = CreateRunCommand(
        command_id=f"req-{run_id}",
        expected_state_version=0,
        actor=actor,
        request=req,
        execution_context=ctx,
    )
    await journal.reserve(cmd, run_id=run_id)
    await journal.freeze_history(run_id, history_version=0, history_refs=())
    await journal.mark_user_recorded(run_id)
    await journal.commit(
        JournalCommit(
            run_id=run_id,
            expected_state_version=0,
            new_state=make_run_state(run_id=run_id, state_version=1, status=RunStatus.RUNNING),
        )
    )
    transcript.append_committed(
        session_id,
        TranscriptEntry(
            entry_id=f"{run_id}:user",
            run_id=run_id,
            role=MessageRole.USER,
            content=user_text or f"question {run_id}",
        ),
        committed_at="2026-12-24T12:00:00+00:00",
    )
    await journal.commit(
        JournalCommit(
            run_id=run_id,
            expected_state_version=1,
            new_state=make_run_state(run_id=run_id, state_version=2, status=RunStatus.SUCCEEDED),
            run_result=RunResult(
                run_id=run_id,
                status=RunStatus.SUCCEEDED,
                finished_at=FIXED_NOW,
                final_output_ref=f"answer:{run_id}",
            ),
            final_answer=FinalAnswer(disposition=Disposition.ANSWERED, content=assistant_text),
        )
    )
    if complete_admission:
        await journal.complete(actor, run_id=run_id, terminal=True, run_missing=False)
    if write_assistant:
        transcript.append_committed(
            session_id,
            TranscriptEntry(
                entry_id=f"{run_id}:assistant",
                run_id=run_id,
                role=MessageRole.ASSISTANT,
                content=assistant_text,
            ),
            committed_at="2026-12-24T12:00:01+00:00",
        )


def _client(app: Any) -> httpx.AsyncClient:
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


def test_transcript_pagination_pushdown_is_exact_and_constant_work(tmp_path: Path) -> None:
    journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
    transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
    runtime = make_runtime(model=_BlockingFinalModel(), tool=_GatedReadTool(), journal=journal)
    service = SessionService(
        runtime=runtime.runtime,
        journal=journal,
        transcript=transcript,
        application_events=journal,
        run_projections=journal,
    )
    projected_runs: list[str] = []

    async def spy_projector(run_id: str) -> WebCitationProjection:
        projected_runs.append(run_id)
        return await make_web_citation_projector(lambda: journal)(run_id)

    app = create_app(
        config=replace(_secure_agent_config(tmp_path / "business.sqlite3")),
        agent_sessions=service,
        agent_writes_enabled=True,
        web_retrieval_agent_dependencies=WebRetrievalAgentDependencies(
            citation_projector_factory=lambda _getter: spy_projector
        ),
    )

    async def scenario() -> None:
        try:
            async with _client(app) as client:
                setup = await client.post(
                    "/api/v2/auth/setup",
                    headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
                    json={"display_name": "Pagination Tester"},
                )
                assert setup.status_code == 201
                user = setup.json()["user"]
                alice = _identity(user["user_id"], user["tenant_id"])

                # 26 turns = 52 entries; includes non-citation "web-based" text
                # and one real-format citation token web-0123456789abcdef.
                sid = "s-paged-52"
                transcript.create_session(
                    sid,
                    owner_ref=alice.owner_ref,
                    tenant_id=alice.tenant_id,
                    created_at="2026-12-24T10:00:00+00:00",
                )
                for idx in range(26):
                    text = (
                        "See web-0123456789abcdef for details."
                        if idx == 2
                        else f"Turn {idx}: web-based app answer without citations."
                    )
                    await _seed_turn(
                        journal,
                        transcript,
                        identity=alice,
                        session_id=sid,
                        run_id=f"rp-{idx:02d}",
                        assistant_text=text,
                    )

                # Healthy history read executes zero writes and zero full snapshots,
                # and skips the citation projector for ordinary/web-based text.
                snapshot_calls = 0
                orig_snapshot = transcript.snapshot

                def count_snapshot(session_id: str):
                    nonlocal snapshot_calls
                    snapshot_calls += 1
                    return orig_snapshot(session_id)

                transcript.snapshot = count_snapshot  # type: ignore[method-assign]
                journal_writes: list[str] = []
                journal._connection.set_trace_callback(journal_writes.append)
                try:
                    collected: list[dict[str, Any]] = []
                    cursor: str | None = None
                    pages = 0
                    while True:
                        params = {"limit": "20"}
                        if cursor is not None:
                            params["cursor"] = cursor
                        resp = await client.get(
                            f"/api/v2/agent/sessions/{sid}/transcript", params=params
                        )
                        assert resp.status_code == 200, resp.text
                        payload = resp.json()
                        collected.extend(payload["entries"])
                        cursor = payload["next_cursor"]
                        pages += 1
                        if cursor is None:
                            break
                    assert pages == 3
                    assert len(collected) == 52
                    assert snapshot_calls == 0
                    assert journal_writes == []
                    # Only the single message containing web-0123456789abcdef
                    # triggered the Journal citation projection.
                    assert projected_runs == ["rp-02"]
                    assert collected[5]["unresolved_citation_count"] == 1
                    # Every user entry still receives its exact client_request_id.
                    user_rows = [row for row in collected if row["role"] == "user"]
                    assert [row["client_request_id"] for row in user_rows] == [
                        f"req-rp-{idx:02d}" for idx in range(26)
                    ]
                finally:
                    transcript.snapshot = orig_snapshot  # type: ignore[method-assign]
                    journal._connection.set_trace_callback(None)
        finally:
            await service.aclose()

    try:
        asyncio.run(scenario())
    finally:
        journal.close()
        transcript.close()


def test_targeted_repair_recovers_missing_assistant_and_unsettled_admission(
    tmp_path: Path,
) -> None:
    journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
    transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
    runtime = make_runtime(model=_BlockingFinalModel(), tool=_GatedReadTool(), journal=journal)
    service = SessionService(
        runtime=runtime.runtime,
        journal=journal,
        transcript=transcript,
        application_events=journal,
        run_projections=journal,
    )
    alice = _identity("alice", "tenant-1")

    async def scenario() -> None:
        sid = "s-repair"
        transcript.create_session(
            sid,
            owner_ref=alice.owner_ref,
            tenant_id=alice.tenant_id,
            created_at="2026-12-24T10:00:00+00:00",
        )
        # Healthy turn
        await _seed_turn(
            journal,
            transcript,
            identity=alice,
            session_id=sid,
            run_id="r-healthy",
            assistant_text="healthy reply",
        )
        # Abnormal turn: terminal answer persisted, admission still unsettled,
        # assistant entry missing from Transcript.
        await _seed_turn(
            journal,
            transcript,
            identity=alice,
            session_id=sid,
            run_id="r-abnormal",
            assistant_text="recovered reply",
            write_assistant=False,
            complete_admission=False,
        )

        page, has_more = await service.get_transcript_page(alice, sid, offset=0, limit=20)
        assert not has_more
        assistants = [
            (entry.entry_id, entry.content) for entry in page if entry.role is MessageRole.ASSISTANT
        ]
        assert assistants == [
            ("r-healthy:assistant", "healthy reply"),
            ("r-abnormal:assistant", "recovered reply"),
        ]
        admission = await journal.get_admission("r-abnormal")
        assert admission is not None and admission.phase.value == "run_created"

        # Subsequent read sees healthy state: zero writes and zero full snapshots.
        snapshot_calls = 0
        orig_snapshot = transcript.snapshot

        def count_snapshot(session_id: str):
            nonlocal snapshot_calls
            snapshot_calls += 1
            return orig_snapshot(session_id)

        transcript.snapshot = count_snapshot  # type: ignore[method-assign]
        journal_writes: list[str] = []
        journal._connection.set_trace_callback(journal_writes.append)
        try:
            again, has_more2 = await service.get_transcript_page(alice, sid, offset=0, limit=20)
            assert not has_more2
            assert len(again) == 4
            assert snapshot_calls == 0
            assert journal_writes == []
        finally:
            transcript.snapshot = orig_snapshot  # type: ignore[method-assign]
            journal._connection.set_trace_callback(None)
            await service.aclose()

    try:
        asyncio.run(scenario())
    finally:
        journal.close()
        transcript.close()


def test_session_summaries_paging_bounds_projection_queries(tmp_path: Path) -> None:
    journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
    transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
    runtime = make_runtime(model=_BlockingFinalModel(), tool=_GatedReadTool(), journal=journal)
    service = SessionService(
        runtime=runtime.runtime,
        journal=journal,
        transcript=transcript,
        application_events=journal,
        run_projections=journal,
    )
    app = create_app(
        config=replace(_secure_agent_config(tmp_path / "business.sqlite3")),
        agent_sessions=service,
        agent_writes_enabled=True,
    )

    async def scenario() -> None:
        try:
            async with _client(app) as client:
                setup = await client.post(
                    "/api/v2/auth/setup",
                    headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
                    json={"display_name": "Summary Tester"},
                )
                assert setup.status_code == 201
                user = setup.json()["user"]
                alice = _identity(user["user_id"], user["tenant_id"])

                for idx in range(25):
                    sid = f"sum-{idx:02d}"
                    transcript.create_session(
                        sid,
                        owner_ref=alice.owner_ref,
                        tenant_id=alice.tenant_id,
                        created_at=f"2026-12-24T10:{idx:02d}:00+00:00",
                    )
                    await _seed_turn(
                        journal,
                        transcript,
                        identity=alice,
                        session_id=sid,
                        run_id=f"rs-{idx:02d}",
                        assistant_text="ok",
                    )

                requested_batches: list[int] = []
                orig_read_states = transcript.read_states

                def spy_read_states(session_ids, *, tenant_id: str, principal_id: str):
                    requested_batches.append(len(session_ids))
                    return orig_read_states(
                        session_ids, tenant_id=tenant_id, principal_id=principal_id
                    )

                transcript.read_states = spy_read_states  # type: ignore[method-assign]
                try:
                    items: list[dict[str, Any]] = []
                    cursor: str | None = None
                    while True:
                        params = {"limit": "10"}
                        if cursor is not None:
                            params["cursor"] = cursor
                        resp = await client.get("/api/v2/agent/sessions", params=params)
                        assert resp.status_code == 200, resp.text
                        data = resp.json()
                        items.extend(data["items"])
                        cursor = data["next_cursor"]
                        if cursor is None:
                            break
                    assert len(items) == 25
                    assert len({item["session_id"] for item in items}) == 25
                    # Each HTTP request only projects at most limit + 1 sessions.
                    assert all(batch <= 11 for batch in requested_batches)
                finally:
                    transcript.read_states = orig_read_states  # type: ignore[method-assign]
        finally:
            await service.aclose()

    try:
        asyncio.run(scenario())
    finally:
        journal.close()
        transcript.close()
