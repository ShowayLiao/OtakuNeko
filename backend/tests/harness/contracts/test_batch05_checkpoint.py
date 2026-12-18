from __future__ import annotations

import json

import pytest

from harness_adapters.state.checkpoint_codec import (
    CheckpointCodecError,
    decode_checkpoint,
    encode_checkpoint,
)
from harness_core.contracts.codec import digest_json
from harness_core.contracts.execution import RunBudget, RunState, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.events.projector import EventProjector
from harness_core.state.checkpoint import RunCheckpoint


def make_checkpoint(**overrides: object) -> RunCheckpoint:
    values: dict[str, object] = {
        "run_id": "run-1",
        "state_version": 2,
        "last_durable_sequence": 3,
        "serialized_control_state": {"decision": None, "observation_refs": []},
        "budget_snapshot": RunBudget(max_model_calls=4, max_tool_calls=3, max_steps=8),
        "strategy_id": "default",
        "strategy_version": "1",
        "pending_invocation_ref": None,
        "pending_approval_ref": None,
        "capability_hashes": {"anime@1.0.0/search": digest_json({"version": "1.0.0"})},
        "policy_version": "policy-1",
        "deadline": "2026-10-29T12:00:00Z",
        "timestamp": "2026-10-29T11:00:00Z",
    }
    values.update(overrides)
    return RunCheckpoint.create(**values)  # type: ignore[arg-type]


def test_checkpoint_round_trips_with_stable_integrity_digest() -> None:
    checkpoint = make_checkpoint()

    encoded = encode_checkpoint(checkpoint)
    restored = decode_checkpoint(encoded)

    assert restored == checkpoint
    assert restored.checksum == digest_json(restored.integrity_payload())


def test_checkpoint_codec_rejects_tampered_control_state() -> None:
    payload = json.loads(encode_checkpoint(make_checkpoint()))
    payload["serialized_control_state"]["decision"] = {"kind": "final"}

    with pytest.raises(CheckpointCodecError, match="checksum"):
        decode_checkpoint(json.dumps(payload))


def test_checkpoint_rejects_unsupported_major_checkpoint_version() -> None:
    payload = json.loads(encode_checkpoint(make_checkpoint()))
    payload["checkpoint_version"] = "4.0"
    payload["checksum"] = digest_json(
        {key: value for key, value in payload.items() if key != "checksum"}
    )

    with pytest.raises(ValueError, match="checkpoint version"):
        decode_checkpoint(json.dumps(payload))


def test_new_checkpoint_uses_v2_4_and_legacy_v1_budget_round_trips() -> None:
    current = make_checkpoint()
    assert current.checkpoint_version == "2.6"

    legacy_budget = RunBudget(
        schema_version="1.0",
        max_model_calls=4,
        max_tool_calls=3,
        max_steps=8,
    )
    legacy = make_checkpoint(
        checkpoint_version="1.0",
        budget_snapshot=legacy_budget,
    )
    restored = decode_checkpoint(encode_checkpoint(legacy))

    assert restored == legacy
    assert restored.budget_snapshot.schema_version == "1.0"


def test_checkpoint_binds_scheduler_scope_and_reads_legacy_v2_1_payload() -> None:
    scoped = make_checkpoint(scheduler_scope_key="workspace:library-a")
    restored = decode_checkpoint(encode_checkpoint(scoped))
    assert restored == scoped
    assert restored.scheduler_scope_key == "workspace:library-a"

    legacy = make_checkpoint(checkpoint_version="2.1")
    legacy_payload = json.loads(encode_checkpoint(legacy))
    assert "scheduler_scope_key" not in legacy_payload
    assert decode_checkpoint(json.dumps(legacy_payload)) == legacy

    previous = make_checkpoint(checkpoint_version="2.2")
    assert decode_checkpoint(encode_checkpoint(previous)) == previous
    previous = make_checkpoint(checkpoint_version="2.3")
    assert decode_checkpoint(encode_checkpoint(previous)) == previous


@pytest.mark.parametrize(
    "unsafe_field",
    ["api_key", "provider_credentials", "raw_reasoning", "reasoning_content"],
)
def test_checkpoint_rejects_provider_secrets_and_raw_reasoning(unsafe_field: str) -> None:
    with pytest.raises(ValueError):
        make_checkpoint(serialized_control_state={unsafe_field: "must not be stored"})


def test_checkpoint_deadline_must_be_absolute_utc() -> None:
    with pytest.raises(ValueError, match="UTC"):
        make_checkpoint(deadline="2026-10-29T12:00:00")


def test_checkpoint_control_state_uses_checkpoint_size_limit() -> None:
    checkpoint = make_checkpoint(serialized_control_state={"assistant_answer": "x" * 40_000})

    assert len(encode_checkpoint(checkpoint).encode("utf-8")) > 32_768


def test_journal_commit_round_trips_checkpoint_with_matching_state() -> None:
    budget = RunBudget(max_model_calls=4, max_tool_calls=3, max_steps=8)
    state = RunState(
        run_id="run-1",
        state_version=2,
        status=RunStatus.RUNNING,
        budget_snapshot=budget,
        last_durable_sequence=3,
        created_at="2026-10-29T11:00:00Z",
        updated_at="2026-10-29T11:00:00Z",
        policy_version="policy-1",
        deadline="2026-10-29T12:00:00Z",
    )
    checkpoint = make_checkpoint()
    event = EventProjector().run_started(
        event_id="event-3",
        run_id="run-1",
        sequence=3,
        occurred_at="2026-10-29T11:00:00Z",
    )
    commit = JournalCommit(
        run_id="run-1",
        expected_state_version=1,
        new_state=state,
        events=(event,),
        checkpoint=checkpoint,
    )

    assert JournalCommit.from_dict(commit.to_dict()) == commit


def test_journal_commit_rejects_checkpoint_ahead_of_authoritative_state() -> None:
    budget = RunBudget(max_model_calls=4, max_tool_calls=3, max_steps=8)
    state = RunState(
        run_id="run-1",
        state_version=2,
        status=RunStatus.RUNNING,
        budget_snapshot=budget,
        last_durable_sequence=3,
        created_at="2026-10-29T11:00:00Z",
        updated_at="2026-10-29T11:00:00Z",
        policy_version="policy-1",
        deadline="2026-10-29T12:00:00Z",
    )
    checkpoint = make_checkpoint(state_version=3)
    event = EventProjector().run_started(
        event_id="event-3",
        run_id="run-1",
        sequence=3,
        occurred_at="2026-10-29T11:00:00Z",
    )

    with pytest.raises(ValueError, match="state_version"):
        JournalCommit(
            run_id="run-1",
            expected_state_version=1,
            new_state=state,
            events=(event,),
            checkpoint=checkpoint,
        )
