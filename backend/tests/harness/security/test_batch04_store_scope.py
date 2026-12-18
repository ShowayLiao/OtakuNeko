"""Owner scope and cross-store isolation checks for Batch04 persistence."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request
from tests.harness.support import (
    FIXED_NOW,
    make_context,
    make_invocation,
    make_run_state,
)

from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptConflict, TranscriptEntry
from harness_core.contracts.codec import digest_json
from harness_core.contracts.context import MessageRole
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.session import (
    CancelCommandReceipt,
    CommandActor,
    CreateRunCommand,
)
from harness_core.contracts.tools import ToolResult, ToolStatus
from harness_core.runtime.admission import IdempotencyConflict, SessionBusy
from harness_core.tools.validation import ToolArgumentException, validate_arguments


def _command(*, request_id: str, text: str = "hello", run_id: str = "run-1"):
    request = make_run_request(
        text=text,
        session_id="session-1",
        client_request_id=request_id,
    )
    context = make_context(run_id=run_id, session_id=request.session_id)
    actor = CommandActor(principal_id="user-1", tenant_id="tenant-1", session_id="session-1")
    return CreateRunCommand(
        command_id=request_id,
        expected_state_version=0,
        actor=actor,
        request=request,
        execution_context=context,
    )


def test_transcript_owner_and_entry_ids_are_scoped_and_persistent(
    tmp_path: Path,
) -> None:
    path = tmp_path / "application.db"
    transcript = SQLiteTranscript(path)
    transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
    transcript.create_session("session-2", owner_ref="user-2", tenant_id="tenant-1")
    first = TranscriptEntry(
        entry_id="same-id",
        run_id="run-1",
        role=MessageRole.USER,
        content="first session text",
    )
    transcript.append("session-1", first)
    transcript.append("session-1", first)
    transcript.append(
        "session-2",
        TranscriptEntry(
            entry_id="same-id",
            run_id="run-2",
            role=MessageRole.USER,
            content="second session text",
        ),
    )
    with pytest.raises(TranscriptConflict):
        transcript.append(
            "session-1",
            TranscriptEntry(
                entry_id="same-id",
                run_id="run-1",
                role=MessageRole.USER,
                content="conflicting text",
            ),
        )
    transcript.close()

    reopened = SQLiteTranscript(path)
    try:
        assert reopened.owner("session-1") == ("user-1", "tenant-1")
        assert [entry.content for entry in reopened.snapshot("session-1")] == ["first session text"]
        assert [entry.content for entry in reopened.snapshot("session-2")] == [
            "second session text"
        ]
    finally:
        reopened.close()


def test_journal_admission_dedup_and_active_slot_survive_reopen(tmp_path: Path) -> None:
    from harness_adapters.state.sqlite import SQLiteRunJournal

    path = tmp_path / "journal.db"
    journal = SQLiteRunJournal(path)
    original = _command(request_id="request-1")

    async def create_active_run() -> CancelCommandReceipt:
        reservation = await journal.reserve(original, run_id="run-1")
        assert reservation.created and reservation.run_id == "run-1"
        await journal.commit(
            JournalCommit(
                run_id="run-1",
                expected_state_version=0,
                new_state=make_run_state(
                    run_id="run-1",
                    state_version=1,
                    status=RunStatus.RUNNING,
                ),
            )
        )
        state = await journal.load_run("run-1")
        assert state is not None
        receipt = CancelCommandReceipt(
            command_id="cancel-1",
            command_digest=digest_json({"cancel": "run-1"}),
            run_id="run-1",
            state=state,
        )
        assert await journal.save_cancel_receipt(receipt) == receipt
        return receipt

    receipt = asyncio.run(create_active_run())
    journal.close()

    reopened = SQLiteRunJournal(path)
    foreign_actor = CommandActor(
        principal_id="user-2",
        tenant_id="tenant-1",
        session_id="session-1",
    )
    different_request = _command(request_id="request-2", run_id="run-2")
    conflicting_replay = _command(request_id="request-1", text="changed", run_id="run-3")

    async def verify_reopened_state() -> None:
        replay = await reopened.reserve(original, run_id="unused-run")
        assert not replay.created and replay.run_id == "run-1"
        with pytest.raises(SessionBusy):
            await reopened.reserve(different_request, run_id="run-2")
        with pytest.raises(IdempotencyConflict):
            await reopened.reserve(conflicting_replay, run_id="run-3")
        assert await reopened.owner_for_run("run-1") == original.actor
        assert await reopened.list_run_ids(original.actor) == ("run-1",)
        assert await reopened.list_run_ids(foreign_actor) == ()
        assert await reopened.load_cancel_receipt("cancel-1") == receipt

    try:
        asyncio.run(verify_reopened_state())
    finally:
        reopened.close()


@pytest.mark.parametrize("sensitive_key", ["reasoning", "api_key", "provider_payload"])
def test_run_result_usage_rejects_provider_secrets_and_reasoning(
    sensitive_key: str,
) -> None:
    from harness_core.contracts.execution import RunResult

    with pytest.raises(ValueError, match="sensitive"):
        RunResult(
            run_id="run-1",
            status=RunStatus.SUCCEEDED,
            finished_at=FIXED_NOW,
            usage_summary={sensitive_key: "hidden provider data"},
        )


def test_provider_correlation_rejects_raw_payload_before_journal_storage() -> None:
    with pytest.raises(ValueError, match="sensitive"):
        ToolResult(
            invocation_id="inv-1",
            status=ToolStatus.SUCCEEDED,
            output={},
            provider_correlation={"raw_response": "provider body"},
        )


@pytest.mark.parametrize(
    ("schema", "arguments"),
    [
        (
            {"type": "object", "properties": {"flag": {"enum": [True]}}},
            {"flag": 1},
        ),
        (
            {"type": "object", "properties": {"choice": {"enum": [{"flag": True}]}}},
            {"choice": {"flag": 1}},
        ),
        (
            {
                "type": "object",
                "properties": {"choices": {"type": "array", "items": {"enum": [True]}}},
            },
            {"choices": [1]},
        ),
    ],
)
def test_tool_enum_comparison_distinguishes_booleans_from_numbers(
    schema: dict[str, object],
    arguments: dict[str, object],
) -> None:
    with pytest.raises(ToolArgumentException, match="enum_mismatch"):
        validate_arguments(schema, arguments)


def test_tool_enum_comparison_keeps_json_integer_and_float_equal() -> None:
    validate_arguments(
        {"type": "object", "properties": {"count": {"enum": [1]}}},
        {"count": 1.0},
    )


@pytest.mark.parametrize("backend", ["inmemory", "sqlite"])
def test_journal_persists_only_safe_tool_output_projection(
    backend: str,
    tmp_path: Path,
) -> None:
    if backend == "inmemory":
        journal = InMemoryRunJournal()
    else:
        from harness_adapters.state.sqlite import SQLiteRunJournal

        journal = SQLiteRunJournal(tmp_path / "safe-tool-output.db")
    tool_result = ToolResult(
        invocation_id="inv-1",
        status=ToolStatus.SUCCEEDED,
        output={
            "items": [
                {
                    "title": "星际牛仔",
                    "reasoning": "private reasoning canary",
                    "provider_payload": {"raw_response": "provider body canary"},
                }
            ],
            "api_key": "secret-key-canary",
            "count": 1,
        },
    )

    async def persist_and_load() -> ToolResult | None:
        await journal.commit(
            JournalCommit(
                run_id="run-1",
                expected_state_version=0,
                new_state=make_run_state(
                    run_id="run-1",
                    state_version=1,
                    status=RunStatus.RUNNING,
                ),
                invocation_intents=(make_invocation(),),
                invocation_results=(tool_result,),
            )
        )
        return await journal.load_result("inv-1")

    try:
        stored = asyncio.run(persist_and_load())
        assert stored is not None
        assert stored.to_dict()["output"] == {
            "items": [{"title": "星际牛仔"}],
            "count": 1,
        }
        if backend == "sqlite":
            row = journal._connection.execute(
                "SELECT result_json FROM invocation_results WHERE invocation_id = 'inv-1'"
            ).fetchone()
            persisted_json = json.dumps(json.loads(row[0]), ensure_ascii=False)
            for canary in (
                "reasoning",
                "provider_payload",
                "raw_response",
                "api_key",
                "private reasoning canary",
                "provider body canary",
                "secret-key-canary",
            ):
                assert canary not in persisted_json
    finally:
        if backend == "sqlite":
            journal.close()
