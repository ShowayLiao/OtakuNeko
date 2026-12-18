"""Provider continuation 持久化：原子提交、最新一条保留、迁移、校验与 InMemory 对齐。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest
from tests.harness.support import FIXED_NOW, make_run_state

from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_adapters.state.migrations import apply_migrations
from harness_adapters.state.schema import (
    SCHEMA_V1,
    SCHEMA_V2,
    SCHEMA_V3,
    SCHEMA_V4,
    SCHEMA_V5,
    SCHEMA_V6,
    SCHEMA_V7,
    SCHEMA_V8,
    SCHEMA_V9,
    SCHEMA_VERSION,
)
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.events import EventEnvelope, EventType
from harness_core.contracts.execution import RunResult, RunState, RunStatus
from harness_core.contracts.journal import (
    JournalCommit,
    JournalConflict,
    JournalError,
    ProviderContinuationRecord,
)
from harness_core.contracts.models import Disposition, FinalAnswer
from harness_core.contracts.reasoning import ProviderContinuation
from harness_core.events.projector import EventProjector
from harness_core.state.commit import validate_journal_commit

RUN_ID = "run-1"
ARBITRARY_PAYLOAD_MARKER = "opaque-continuation-payload"


def _continuation(
    model_call_id: str,
    *,
    marker: str = ARBITRARY_PAYLOAD_MARKER,
    ref: str | None = None,
) -> ProviderContinuation:
    return ProviderContinuation(
        ref=model_call_id if ref is None else ref,
        provider_id="provider-a",
        protocol="responses",
        payload={"ciphertext": marker},
        tool_call_ids=("tool-call-1",),
    )


def _record(
    model_call_id: str,
    *,
    marker: str = ARBITRARY_PAYLOAD_MARKER,
    ref: str | None = None,
) -> ProviderContinuationRecord:
    return ProviderContinuationRecord(
        run_id=RUN_ID,
        model_call_id=model_call_id,
        continuation=_continuation(model_call_id, marker=marker, ref=ref),
    )


def _model_completed(sequence: int, model_call_id: str) -> EventEnvelope:
    return EventProjector().model_completed(
        event_id=f"event-{sequence}",
        run_id=RUN_ID,
        sequence=sequence,
        occurred_at=FIXED_NOW,
        model_call_id=model_call_id,
        decision_kind="final",
        finish_reason="stop",
        usage=None,
    )


def _running_state(*, state_version: int, last_durable_sequence: int) -> RunState:
    return make_run_state(
        state_version=state_version,
        status=RunStatus.RUNNING,
        last_durable_sequence=last_durable_sequence,
    )


def _model_call_commit(
    *,
    expected_state_version: int,
    sequence: int,
    model_call_id: str,
    continuation: ProviderContinuationRecord | None = None,
) -> JournalCommit:
    return JournalCommit(
        run_id=RUN_ID,
        expected_state_version=expected_state_version,
        new_state=_running_state(
            state_version=expected_state_version + 1,
            last_durable_sequence=sequence,
        ),
        events=(_model_completed(sequence, model_call_id),),
        provider_continuation=continuation,
    )


def _terminal_commit(*, expected_state_version: int, last_durable_sequence: int) -> JournalCommit:
    return JournalCommit(
        run_id=RUN_ID,
        expected_state_version=expected_state_version,
        new_state=make_run_state(
            state_version=expected_state_version + 1,
            status=RunStatus.SUCCEEDED,
            last_durable_sequence=last_durable_sequence,
        ),
        run_result=RunResult(
            run_id=RUN_ID,
            status=RunStatus.SUCCEEDED,
            final_output_ref="answer:run-1",
            usage_summary={"model_calls": 1, "tool_calls": 0, "steps": 1},
            finished_at=FIXED_NOW,
        ),
        final_answer=FinalAnswer(disposition=Disposition.ANSWERED, content="done"),
    )


def _bypass_contract_validation(
    commit: JournalCommit, *, continuation: ProviderContinuationRecord
) -> JournalCommit:
    """构造跳过 __post_init__ 的提交，验证 Journal 自身的防御性配对校验。"""

    bypassed = object.__new__(JournalCommit)
    for name in (
        "run_id",
        "expected_state_version",
        "new_state",
        "events",
        "steps",
        "invocation_intents",
        "invocation_results",
        "checkpoint",
        "run_result",
        "final_answer",
        "approval_request",
        "question",
        "user_input_receipt",
        "provider_continuation",
        "schema_version",
    ):
        value = continuation if name == "provider_continuation" else getattr(commit, name)
        object.__setattr__(bypassed, name, value)
    return bypassed


def test_v9_journal_migrates_to_v10_and_keeps_legacy_run(tmp_path: Path) -> None:
    path = tmp_path / "legacy-v9.db"
    legacy_state = make_run_state()
    connection = sqlite3.connect(path)
    try:
        for statements in (
            SCHEMA_V1,
            SCHEMA_V2,
            SCHEMA_V3,
            SCHEMA_V4,
            SCHEMA_V5,
            SCHEMA_V6,
            SCHEMA_V7,
            SCHEMA_V8,
            SCHEMA_V9,
        ):
            for statement in statements:
                connection.execute(statement)
        connection.execute(
            "INSERT INTO runs(run_id, state_version, status, state_json) VALUES (?, ?, ?, ?)",
            (
                legacy_state.run_id,
                legacy_state.state_version,
                legacy_state.status.value,
                json.dumps(legacy_state.to_dict()),
            ),
        )
        connection.execute("PRAGMA user_version = 9")
        connection.commit()

        apply_migrations(connection)

        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        table = connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name = 'provider_continuations'"
        ).fetchone()
        assert table is not None
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
    finally:
        connection.close()

    with SQLiteRunJournal(path) as journal:
        assert journal._connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert asyncio.run(journal.load_run(RUN_ID)) == legacy_state
        assert asyncio.run(journal.load_latest_provider_continuation(RUN_ID)) is None


def test_sqlite_commit_persists_continuation_with_model_completed_atomically(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        with SQLiteRunJournal(tmp_path / "journal.db") as journal:
            record = _record("call-1")
            await journal.commit(
                _model_call_commit(
                    expected_state_version=0,
                    sequence=1,
                    model_call_id="call-1",
                    continuation=record,
                )
            )

            assert await journal.load_latest_provider_continuation(RUN_ID) == record
            events = await journal.list_events(RUN_ID)
            assert tuple(event.event_type for event in events) == (EventType.MODEL_COMPLETED.value,)
            state = await journal.load_run(RUN_ID)
            assert state is not None
            # 私有续接状态不得泄露到公共事件或 RunState。
            assert ARBITRARY_PAYLOAD_MARKER not in json.dumps(events[0].to_dict())
            assert ARBITRARY_PAYLOAD_MARKER not in json.dumps(state.to_dict())
            assert await journal.load_latest_provider_continuation("run-other") is None

    asyncio.run(scenario())


def test_continuation_ref_survives_model_call_id_rebinding(tmp_path: Path) -> None:
    """续接状态的 ref 与 model_call_id 契约上独立（历史重放会重绑到 entry_id），必须持久化。"""

    async def scenario() -> None:
        record = _record("call-1", ref="entry-9")
        assert record.continuation.ref == "entry-9"

        with SQLiteRunJournal(tmp_path / "journal.db") as journal:
            await journal.commit(
                _model_call_commit(
                    expected_state_version=0,
                    sequence=1,
                    model_call_id="call-1",
                    continuation=record,
                )
            )
            loaded = await journal.load_latest_provider_continuation(RUN_ID)
            assert loaded == record
            assert loaded is not None and loaded.continuation.ref == "entry-9"

        memory = InMemoryRunJournal()
        await memory.commit(
            _model_call_commit(
                expected_state_version=0,
                sequence=1,
                model_call_id="call-1",
                continuation=record,
            )
        )
        assert await memory.load_latest_provider_continuation(RUN_ID) == record

    asyncio.run(scenario())


def test_sqlite_retains_only_latest_continuation_per_run(tmp_path: Path) -> None:
    path = tmp_path / "journal.db"
    first = _record("call-1", marker="opaque-1")
    second = _record("call-2", marker="opaque-2")

    async def scenario(journal: SQLiteRunJournal) -> None:
        await journal.commit(
            _model_call_commit(
                expected_state_version=0, sequence=1, model_call_id="call-1", continuation=first
            )
        )
        assert await journal.load_latest_provider_continuation(RUN_ID) == first
        await journal.commit(
            _model_call_commit(
                expected_state_version=1, sequence=2, model_call_id="call-2", continuation=second
            )
        )
        assert await journal.load_latest_provider_continuation(RUN_ID) == second
        rows = journal._connection.execute(
            "SELECT model_call_id FROM provider_continuations WHERE run_id = ?", (RUN_ID,)
        ).fetchall()
        assert [row[0] for row in rows] == ["call-2"]

    with SQLiteRunJournal(path) as journal:
        asyncio.run(scenario(journal))

    # 重新打开后仍可从 Journal 恢复最新一条续接状态。
    with SQLiteRunJournal(path) as reopened:
        assert asyncio.run(reopened.load_latest_provider_continuation(RUN_ID)) == second


def test_terminal_commit_keeps_latest_continuation(tmp_path: Path) -> None:
    async def scenario() -> None:
        with SQLiteRunJournal(tmp_path / "journal.db") as journal:
            record = _record("call-1")
            await journal.commit(
                _model_call_commit(
                    expected_state_version=0,
                    sequence=1,
                    model_call_id="call-1",
                    continuation=record,
                )
            )
            await journal.commit(
                _terminal_commit(expected_state_version=1, last_durable_sequence=1)
            )

            state = await journal.load_run(RUN_ID)
            assert state is not None and state.status is RunStatus.SUCCEEDED
            assert await journal.load_latest_provider_continuation(RUN_ID) == record
            rows = journal._connection.execute(
                "SELECT COUNT(*) FROM provider_continuations WHERE run_id = ?", (RUN_ID,)
            ).fetchone()
            assert rows[0] == 1

    asyncio.run(scenario())


def test_continuation_requires_model_completed_pairing(tmp_path: Path) -> None:
    unpaired = _record("call-1")
    with pytest.raises(ContractValidationError, match="pair"):
        JournalCommit(
            run_id=RUN_ID,
            expected_state_version=0,
            new_state=_running_state(state_version=1, last_durable_sequence=1),
            events=(_model_completed(1, "call-other"),),
            provider_continuation=unpaired,
        )

    bypassed = _bypass_contract_validation(
        _model_call_commit(
            expected_state_version=0,
            sequence=1,
            model_call_id="call-other",
        ),
        continuation=unpaired,
    )
    with pytest.raises(JournalError, match="model_completed"):
        validate_journal_commit(
            bypassed,
            current_state=None,
            existing_events=(),
            existing_steps={},
            existing_intents={},
            existing_results={},
            existing_run_result=None,
            existing_final_answer=None,
        )

    async def scenario() -> None:
        path = tmp_path / "journal.db"
        with SQLiteRunJournal(path) as journal:
            with pytest.raises(JournalError, match="model_completed"):
                await journal.commit(bypassed)
            counts = journal._connection.execute(
                "SELECT (SELECT COUNT(*) FROM runs), "
                "(SELECT COUNT(*) FROM runtime_events), "
                "(SELECT COUNT(*) FROM provider_continuations)"
            ).fetchone()
            assert tuple(counts) == (0, 0, 0)

    asyncio.run(scenario())


def test_stale_replay_does_not_duplicate_or_alter_continuation(tmp_path: Path) -> None:
    async def scenario() -> None:
        with SQLiteRunJournal(tmp_path / "journal.db") as journal:
            record = _record("call-1")
            replay = _model_call_commit(
                expected_state_version=0,
                sequence=1,
                model_call_id="call-1",
                continuation=record,
            )
            await journal.commit(replay)

            with pytest.raises(JournalConflict):
                await journal.commit(replay)

            assert await journal.load_latest_provider_continuation(RUN_ID) == record
            state = await journal.load_run(RUN_ID)
            assert state is not None and state.state_version == 1
            count = journal._connection.execute(
                "SELECT COUNT(*) FROM provider_continuations WHERE run_id = ?", (RUN_ID,)
            ).fetchone()
            assert count[0] == 1

    asyncio.run(scenario())


def test_foreign_key_cascade_removes_continuations_with_run(tmp_path: Path) -> None:
    async def scenario() -> None:
        with SQLiteRunJournal(tmp_path / "journal.db") as journal:
            await journal.commit(
                _model_call_commit(
                    expected_state_version=0,
                    sequence=1,
                    model_call_id="call-1",
                    continuation=_record("call-1"),
                )
            )
            journal._connection.execute("DELETE FROM runs WHERE run_id = ?", (RUN_ID,))
            journal._connection.commit()

            count = journal._connection.execute(
                "SELECT COUNT(*) FROM provider_continuations WHERE run_id = ?", (RUN_ID,)
            ).fetchone()
            assert count[0] == 0
            assert await journal.load_latest_provider_continuation(RUN_ID) is None

    asyncio.run(scenario())


def test_tampered_continuation_payload_fails_digest_verification(tmp_path: Path) -> None:
    async def scenario() -> None:
        with SQLiteRunJournal(tmp_path / "journal.db") as journal:
            await journal.commit(
                _model_call_commit(
                    expected_state_version=0,
                    sequence=1,
                    model_call_id="call-1",
                    continuation=_record("call-1"),
                )
            )
            journal._connection.execute(
                "UPDATE provider_continuations SET payload_json = ? WHERE run_id = ?",
                (json.dumps({"ciphertext": "tampered"}), RUN_ID),
            )
            journal._connection.commit()
            with pytest.raises(ContractValidationError, match="payload_digest"):
                await journal.load_latest_provider_continuation(RUN_ID)

    asyncio.run(scenario())


def test_inmemory_journal_matches_retention_and_validation() -> None:
    async def scenario() -> None:
        journal = InMemoryRunJournal()
        first = _record("call-1", marker="opaque-1")
        second = _record("call-2", marker="opaque-2")
        await journal.commit(
            _model_call_commit(
                expected_state_version=0, sequence=1, model_call_id="call-1", continuation=first
            )
        )
        assert await journal.load_latest_provider_continuation(RUN_ID) == first
        await journal.commit(
            _model_call_commit(
                expected_state_version=1, sequence=2, model_call_id="call-2", continuation=second
            )
        )
        assert await journal.load_latest_provider_continuation(RUN_ID) == second

        unpaired = _bypass_contract_validation(
            _model_call_commit(
                expected_state_version=2,
                sequence=3,
                model_call_id="call-other",
            ),
            continuation=_record("call-3"),
        )
        with pytest.raises(JournalError, match="model_completed"):
            await journal.commit(unpaired)
        state = await journal.load_run(RUN_ID)
        assert state is not None and state.state_version == 2
        assert await journal.load_latest_provider_continuation(RUN_ID) == second

        await journal.commit(_terminal_commit(expected_state_version=2, last_durable_sequence=2))
        assert await journal.load_latest_provider_continuation(RUN_ID) == second
        assert await journal.load_latest_provider_continuation("run-other") is None

    asyncio.run(scenario())
