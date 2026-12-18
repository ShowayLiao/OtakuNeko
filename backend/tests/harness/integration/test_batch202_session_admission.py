"""Durable Session admission and cross-store Transcript recovery for Batch202."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.observability.sinks import JSONLTraceSink
from harness_adapters.state.schema import SCHEMA_VERSION
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import (
    IdempotencyConflict,
    SessionAdmissionFailed,
    SessionBusy,
    SessionService,
)
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole
from harness_core.ports.admission import AdmissionPhase
from harness_core.ports.identity import DelegationVerifier
from harness_host.composition import HostConfig, build_host
from harness_host.control_api import HostControlAPI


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


class FailFirstUserRecordedJournal(SQLiteRunJournal):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.fail_user_recorded = True

    async def mark_user_recorded(self, run_id: str) -> None:
        if self.fail_user_recorded:
            self.fail_user_recorded = False
            raise RuntimeError("injected admission phase failure")
        await super().mark_user_recorded(run_id)


class FailFirstHistoryFreezeJournal(SQLiteRunJournal):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.fail_freeze = True

    async def freeze_history(
        self,
        run_id: str,
        *,
        history_version: int,
        history_refs: tuple[str, ...],
    ):
        if self.fail_freeze:
            self.fail_freeze = False
            raise RuntimeError("injected history freeze failure")
        return await super().freeze_history(
            run_id,
            history_version=history_version,
            history_refs=history_refs,
        )


class BlockUserRecordedJournal(SQLiteRunJournal):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.user_recorded = asyncio.Event()
        self.release_user_recorded = asyncio.Event()

    async def mark_user_recorded(self, run_id: str) -> None:
        await super().mark_user_recorded(run_id)
        self.user_recorded.set()
        await self.release_user_recorded.wait()


class FailFirstAssistantAppend(SQLiteTranscript):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.fail_assistant = True

    def append_committed(self, session_id: str, entry, *, committed_at: str, **options):
        if entry.role is MessageRole.ASSISTANT and self.fail_assistant:
            self.fail_assistant = False
            raise RuntimeError("injected assistant projection failure")
        return super().append_committed(session_id, entry, committed_at=committed_at, **options)


def test_user_entry_survives_missing_run_and_retries_same_admission(tmp_path: Path) -> None:
    identity = _identity()
    journal = FailFirstUserRecordedJournal(tmp_path / "journal.db")
    transcript = SQLiteTranscript(tmp_path / "transcript.db")
    model = FakeModelB()
    harness = make_runtime(model=model, journal=journal)
    service = SessionService(
        runtime=harness.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=lambda prefix: "session-1" if prefix == "session" else "run-stable",
    )
    service.create_session(identity)
    request = make_run_request(
        session_id="session-1",
        client_request_id="admission-key",
        text="original user text",
    )

    async def scenario() -> None:
        with pytest.raises(RuntimeError, match="admission phase failure"):
            await service.run(identity, request)

        assert await journal.load_run("run-stable") is None
        entries = transcript.snapshot("session-1")
        assert [(entry.entry_id, entry.content) for entry in entries] == [
            ("run-stable:user", "original user text")
        ]
        admission = await journal.get_admission("run-stable")
        assert admission is not None
        assert admission.phase is AdmissionPhase.RESERVED
        assert admission.history_version == 0
        assert admission.history_refs == ()
        await service.repair_all_transcripts()
        reconciled = await journal.get_admission("run-stable")
        assert reconciled is not None
        assert reconciled.phase is AdmissionPhase.USER_RECORDED

        with pytest.raises(SessionBusy):
            await service.run(
                identity,
                make_run_request(
                    session_id="session-1",
                    client_request_id="different-key",
                    text="do not overtake the admitted request",
                ),
            )
        with pytest.raises(IdempotencyConflict):
            await service.run(
                identity,
                make_run_request(
                    session_id="session-1",
                    client_request_id="admission-key",
                    text="changed content",
                ),
            )

        outcome = await service.run(identity, request)
        assert outcome.state.run_id == "run-stable"
        assert admission.phase is AdmissionPhase.RESERVED  # immutable read snapshot
        current = await journal.get_admission("run-stable")
        assert current is not None and current.phase is AdmissionPhase.RUN_CREATED
        assert len(model.requests) == 1
        assert [entry.entry_id for entry in transcript.snapshot("session-1")] == [
            "run-stable:user",
            "run-stable:assistant",
        ]

        raw_values = journal._connection.execute(
            "SELECT request_digest, run_id FROM run_admissions"
        ).fetchone()
        assert "original user text" not in tuple(raw_values)
        phase_values = journal._connection.execute(
            """SELECT phase, history_version, history_refs_json, failure_code
               FROM session_admissions_v2 WHERE run_id = 'run-stable'"""
        ).fetchone()
        assert "original user text" not in tuple(phase_values)

    try:
        asyncio.run(scenario())
    finally:
        transcript.close()
        journal.close()


def test_session_delete_marker_rejects_a_racing_new_admission(tmp_path: Path) -> None:
    identity = _identity()
    journal = SQLiteRunJournal(tmp_path / "journal-delete-race.db")
    transcript = SQLiteTranscript(tmp_path / "transcript-delete-race.db")
    harness = make_runtime(model=FakeModelB(), journal=journal)
    service = SessionService(
        runtime=harness.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=lambda prefix: f"{prefix}-delete-race",
    )
    session = service.create_session(identity)

    async def scenario() -> None:
        actor = identity.actor(session_id=session.session_id)
        await journal.begin_session_delete(actor)
        try:
            with pytest.raises(SessionBusy):
                await service.run(
                    identity,
                    make_run_request(
                        session_id=session.session_id,
                        client_request_id="racing-delete-admission",
                    ),
                )
        finally:
            await journal.end_session_delete(actor)

        await service.delete_session(identity, session.session_id)
        assert transcript.owner(session.session_id) is None

    try:
        asyncio.run(scenario())
    finally:
        journal.close()
        transcript.close()


def test_startup_repair_projects_terminal_answer_once(tmp_path: Path) -> None:
    identity = _identity()
    journal = SQLiteRunJournal(tmp_path / "repair-journal.db")
    transcript = FailFirstAssistantAppend(tmp_path / "repair-transcript.db")
    model = FakeModelB()
    harness = make_runtime(model=model, journal=journal)
    service = SessionService(
        runtime=harness.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=lambda prefix: "session-1" if prefix == "session" else "run-repair",
    )
    service.create_session(identity)
    request = make_run_request(
        session_id="session-1", client_request_id="repair-key", text="answer me"
    )

    async def scenario() -> None:
        with pytest.raises(RuntimeError, match="assistant projection failure"):
            await service.run(identity, request)
        state = await journal.load_run("run-repair")
        assert state is not None and state.status.value == "succeeded"
        assert transcript.snapshot("session-1")[0].role is MessageRole.USER

        await service.repair_all_transcripts()
        await service.repair_all_transcripts()
        entries = transcript.snapshot("session-1")
        assert [entry.entry_id for entry in entries] == [
            "run-repair:user",
            "run-repair:assistant",
        ]

    try:
        asyncio.run(scenario())
    finally:
        transcript.close()
        journal.close()


def test_same_key_retry_uses_frozen_history_refs(tmp_path: Path) -> None:
    identity = _identity()
    journal = FailFirstUserRecordedJournal(tmp_path / "frozen-journal.db")
    journal.fail_user_recorded = False
    transcript = SQLiteTranscript(tmp_path / "frozen-transcript.db")
    model = FakeModelB()
    harness = make_runtime(model=model, journal=journal)
    run_ids = iter(("run-first", "run-retry", "ignored-retry-candidate"))

    def id_factory(prefix: str) -> str:
        if prefix == "session":
            return "session-1"
        if prefix == "run":
            return next(run_ids)
        return f"{prefix}-stable"

    service = SessionService(
        runtime=harness.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=id_factory,
    )
    service.create_session(identity)

    async def scenario() -> None:
        first = await service.run(
            identity,
            make_run_request(
                session_id="session-1",
                client_request_id="first-key",
                text="first committed turn",
            ),
        )
        journal.fail_user_recorded = True
        retry_request = make_run_request(
            session_id="session-1",
            client_request_id="retry-key",
            text="second turn after a crash",
        )
        with pytest.raises(RuntimeError, match="admission phase failure"):
            await service.run(identity, retry_request)

        frozen = await journal.get_admission("run-retry")
        assert frozen is not None
        assert frozen.history_refs == ("run-first:user", "run-first:assistant")

        transcript.append(
            "session-1",
            TranscriptEntry(
                entry_id="late-history-entry",
                run_id=first.state.run_id,
                role=MessageRole.ASSISTANT,
                content="arrived after the admission snapshot",
            ),
        )
        second = await service.run(identity, retry_request)
        history = [
            block
            for block in second.snapshots[0].blocks
            if block.source.kind.value == "session_history"
        ]
        assert [block.content for block in history] == [
            "first committed turn",
            first.final_answer.content,
        ]

    try:
        asyncio.run(scenario())
    finally:
        transcript.close()
        journal.close()


def test_host_startup_reconciles_terminal_journal_into_transcript(tmp_path: Path) -> None:
    host = build_host(
        HostConfig(data_dir=tmp_path, control_token="h" * 40),
        model=FakeModelB(),
    )
    session = host.sessions.create_session(host.identity)
    original_append_committed = host.transcript.append_committed
    fail_assistant = True

    def append_committed(session_id, entry, *, committed_at, **options):
        nonlocal fail_assistant
        if entry.role is MessageRole.ASSISTANT and fail_assistant:
            fail_assistant = False
            raise RuntimeError("injected host transcript failure")
        return original_append_committed(session_id, entry, committed_at=committed_at, **options)

    host.transcript.append_committed = append_committed
    request = make_run_request(
        session_id=session.session_id,
        client_request_id="host-repair-key",
        text="repair after restart",
    )

    async def scenario() -> None:
        with pytest.raises(RuntimeError, match="host transcript failure"):
            await host.sessions.run(host.identity, request)
        host.transcript.append_committed = original_append_committed
        await host.startup()
        entries = host.transcript.snapshot(session.session_id)
        assert len(entries) == 2
        assert entries[0].entry_id.endswith(":user")
        assert entries[1].entry_id == f"{entries[0].run_id}:assistant"

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_reserved_admission_without_user_entry_reuses_key_and_frozen_history(
    tmp_path: Path,
) -> None:
    identity = _identity()
    journal = FailFirstHistoryFreezeJournal(tmp_path / "history-journal.db")
    transcript = SQLiteTranscript(tmp_path / "history-transcript.db")
    model = FakeModelB()
    harness = make_runtime(model=model, journal=journal)
    service = SessionService(
        runtime=harness.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=lambda prefix: "session-1" if prefix == "session" else "run-history",
    )
    service.create_session(identity)
    request = make_run_request(
        session_id="session-1", client_request_id="history-key", text="keep my text"
    )

    async def scenario() -> None:
        with pytest.raises(RuntimeError, match="history freeze failure"):
            await service.run(identity, request)
        assert transcript.snapshot("session-1") == ()
        admission = await journal.get_admission("run-history")
        assert admission is not None and admission.phase is AdmissionPhase.RESERVED
        assert admission.history_version is None

        await service.run(identity, request)
        current = await journal.get_admission("run-history")
        assert current is not None
        assert current.phase is AdmissionPhase.RUN_CREATED
        assert current.history_version == 0 and current.history_refs == ()
        assert len(model.requests) == 1

    try:
        asyncio.run(scenario())
    finally:
        transcript.close()
        journal.close()


def test_owner_can_fail_missing_user_admission_and_release_slot(tmp_path: Path) -> None:
    identity = _identity()
    journal = FailFirstHistoryFreezeJournal(tmp_path / "abandon-journal.db")
    transcript = SQLiteTranscript(tmp_path / "abandon-transcript.db")
    model = FakeModelB()
    harness = make_runtime(model=model, journal=journal)
    next_run = iter(("run-abandoned", "run-replay", "run-after-abandon"))

    def id_factory(prefix: str) -> str:
        if prefix == "session":
            return "session-1"
        if prefix == "run":
            return next(next_run)
        return f"{prefix}-stable"

    service = SessionService(
        runtime=harness.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=id_factory,
    )
    service.create_session(identity)
    api = HostControlAPI(
        identity=identity,
        sessions=service,
        trace_sink=JSONLTraceSink(tmp_path / "admission-trace.jsonl"),
    )
    request = make_run_request(
        session_id="session-1", client_request_id="abandon-key", text="not in transcript"
    )

    async def scenario() -> None:
        with pytest.raises(RuntimeError, match="history freeze failure"):
            await service.run(identity, request)
        response = await api.dispatch(
            "POST",
            "/v1/runs/run-abandoned/admission/fail",
            {},
        )
        assert response.status_code == 200
        assert response.body["admission_phase"] == AdmissionPhase.ADMISSION_FAILED.value
        assert response.body["failure_code"] == "owner_abandoned"
        assert transcript.snapshot("session-1") == ()

        views = await service.list_runs(identity, "session-1")
        assert views[0].state is None
        assert views[0].admission_phase is AdmissionPhase.ADMISSION_FAILED
        response = await api.dispatch("GET", "/v1/sessions/session-1/runs")
        assert response.status_code == 200
        assert response.body["runs"][0]["status"] == "admission_failed"
        assert response.body["runs"][0]["admission_failure_code"] == "owner_abandoned"
        with pytest.raises(SessionAdmissionFailed):
            await service.run(identity, request)

        outcome = await service.run(
            identity,
            make_run_request(
                session_id="session-1",
                client_request_id="next-key",
                text="new admitted request",
            ),
        )
        assert outcome.state.run_id == "run-after-abandon"

    try:
        asyncio.run(scenario())
    finally:
        transcript.close()
        journal.close()


def test_owner_failure_cannot_race_runtime_dispatch(tmp_path: Path) -> None:
    identity = _identity()
    journal = BlockUserRecordedJournal(tmp_path / "admission-race-journal.db")
    transcript = SQLiteTranscript(tmp_path / "admission-race-transcript.db")
    model = FakeModelB()
    harness = make_runtime(model=model, journal=journal)
    service = SessionService(
        runtime=harness.runtime,
        journal=journal,
        transcript=transcript,
        id_factory=lambda prefix: "session-1" if prefix == "session" else "run-race",
    )
    service.create_session(identity)
    request = make_run_request(
        session_id="session-1", client_request_id="race-key", text="admitted once"
    )

    async def scenario() -> None:
        run_task = asyncio.create_task(service.run(identity, request))
        await journal.user_recorded.wait()
        fail_task = asyncio.create_task(service.fail_admission(identity, "run-race"))
        await asyncio.sleep(0)
        journal.release_user_recorded.set()
        with pytest.raises(SessionBusy):
            await fail_task
        outcome = await run_task
        assert outcome.state.run_id == "run-race"
        admission = await journal.get_admission("run-race")
        assert admission is not None
        assert admission.phase is AdmissionPhase.RUN_CREATED

    try:
        asyncio.run(scenario())
    finally:
        transcript.close()
        journal.close()


def test_revoked_delegation_fails_admission_and_owner_can_query_it(tmp_path: Path) -> None:
    class RevokedDelegation(DelegationVerifier):
        async def is_current(self, context) -> bool:
            return False

    owner = _identity()
    delegated = AuthenticatedIdentity(
        principal_id="system:agent-1",
        principal_kind="system",
        tenant_id="tenant-1",
        roles=frozenset({"agent"}),
        scopes=frozenset({"session:read", "anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
        authorization_subject_ref="user-1",
        delegation_ref="grant-1",
    )
    journal = SQLiteRunJournal(tmp_path / "revoked-journal.db")
    transcript = SQLiteTranscript(tmp_path / "revoked-transcript.db")
    model = FakeModelB()
    harness = make_runtime(model=model, journal=journal)
    service = SessionService(
        runtime=harness.runtime,
        journal=journal,
        transcript=transcript,
        delegation_verifier=RevokedDelegation(),
        id_factory=lambda prefix: "session-1" if prefix == "session" else "run-revoked",
    )
    service.create_session(owner)
    request = make_run_request(
        session_id="session-1", client_request_id="revoked-key", text="never record this"
    )

    async def scenario() -> None:
        with pytest.raises(PermissionError, match="delegation"):
            await service.run(delegated, request)
        assert transcript.snapshot("session-1") == ()
        admission = await journal.get_admission("run-revoked")
        assert admission is not None
        assert admission.phase is AdmissionPhase.ADMISSION_FAILED
        assert admission.failure_code == "delegation_unavailable"
        rows = await service.list_runs(owner, "session-1")
        assert len(rows) == 1
        assert rows[0].state is None
        assert rows[0].admission_phase is AdmissionPhase.ADMISSION_FAILED

    try:
        asyncio.run(scenario())
    finally:
        transcript.close()
        journal.close()


def test_journal_v6_admission_migration_preserves_v4_data(tmp_path: Path) -> None:
    from harness_adapters.state.schema import SCHEMA_V1, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4

    path = tmp_path / "migration.db"
    connection = sqlite3.connect(path)
    try:
        for version, statements in enumerate((SCHEMA_V1, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4), start=1):
            connection.execute("BEGIN IMMEDIATE")
            for statement in statements:
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {version}")
            connection.commit()
        connection.execute(
            """INSERT INTO run_owners(run_id, tenant_id, principal_id, session_id)
               VALUES ('legacy-run', 'tenant-1', 'user-1', 'session-1')"""
        )
        connection.execute(
            """INSERT INTO run_admissions(
                   tenant_id, principal_id, session_id, request_id, request_digest, run_id
               ) VALUES ('tenant-1', 'user-1', 'session-1', 'legacy-key', 'digest', 'legacy-run')"""
        )
        connection.execute(
            """INSERT INTO session_slots(tenant_id, principal_id, session_id, active_run_id)
               VALUES ('tenant-1', 'user-1', 'session-1', 'legacy-run')"""
        )
        connection.commit()
        connection.close()

        journal = SQLiteRunJournal(path)
        try:
            assert (
                int(journal._connection.execute("PRAGMA user_version").fetchone()[0])
                == SCHEMA_VERSION
            )
            row = journal._connection.execute(
                "SELECT request_id, run_id FROM run_admissions"
            ).fetchone()
            assert tuple(row) == ("legacy-key", "legacy-run")
            assert (
                journal._connection.execute(
                    "SELECT COUNT(*) FROM session_admissions_v2"
                ).fetchone()[0]
                == 0
            )
            slot = journal._connection.execute("SELECT active_run_id FROM session_slots").fetchone()
            assert slot["active_run_id"] == "legacy-run"
            asyncio.run(
                journal.mark_admission_failed(
                    "legacy-run",
                    failure_code="owner_abandoned",
                )
            )
            failed = asyncio.run(journal.get_admission("legacy-run"))
            assert failed is not None and failed.phase is AdmissionPhase.ADMISSION_FAILED
            assert (
                journal._connection.execute("SELECT COUNT(*) FROM session_slots").fetchone()[0] == 0
            )
        finally:
            journal.close()
    finally:
        if connection:
            connection.close()
