"""W8 Loop continuation Contract and checkpoint conformance."""

from __future__ import annotations

import json
from pathlib import Path

from harness_core.contracts.models import ToolProposal
from harness_core.loop.facts import (
    InvocationIntentCommitted,
    LoopEngine,
    ModelCallStarted,
    ModelStreamFailedCommitted,
    StreamedToolProposalCommitted,
)
from harness_core.loop.intents import Fail, WaitForInFlight
from harness_core.loop.state import LoopState
from harness_core.loop.strategy import DefaultLoopStrategy

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "runtime_loop_v2.json"


def test_continuation_fixture_freezes_w8_triggers_and_limits() -> None:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    continuation = fixture["continuation"]

    assert continuation["max_context_overflow_recoveries_per_run"] == 1
    assert continuation["context_recovery_input_budget"] == "halve_remaining_input_budget"
    assert continuation["context_overflow_error_code"] == "context_length_exceeded"
    assert continuation["length_auto_continue"] == "disabled_without_provider_resume_proof"
    assert continuation["never_auto_continue_finish_reasons"] == [
        "content_filter",
        "unknown",
        "error",
    ]
    assert continuation["restart_preserves_recovery_count_and_budget"] is True


def _opened(engine: LoopEngine, model_call_id: str = "model-1") -> LoopState:
    return engine.apply(
        LoopState(),
        ModelCallStarted(fact_id=f"{model_call_id}:started", model_call_id=model_call_id),
    ).next_state


def test_context_overflow_proposes_one_checkpointed_recovery() -> None:
    engine = LoopEngine(DefaultLoopStrategy())
    failed = engine.apply(
        _opened(engine),
        ModelStreamFailedCommitted(
            fact_id="model-1:failed",
            model_call_id="model-1",
            error_code="context_length_exceeded",
        ),
    )

    assert type(failed.intents[0]).__name__ == "RecoverContext"
    assert failed.next_state.context_recovery_count == 1
    assert failed.next_state.context_recovery_pending is True

    restored = LoopState.from_checkpoint_dict(failed.next_state.to_checkpoint_dict())
    assert restored.context_recovery_count == 1
    assert restored.context_recovery_pending is True


def test_legacy_loop_checkpoint_defaults_context_recovery_to_zero() -> None:
    legacy = LoopState().to_checkpoint_dict()
    legacy.pop("context_recovery_count")
    legacy.pop("context_recovery_pending")

    restored = LoopState.from_checkpoint_dict(legacy)

    assert restored.context_recovery_count == 0
    assert restored.context_recovery_pending is False


def test_second_context_overflow_fails_without_another_recovery() -> None:
    engine = LoopEngine(DefaultLoopStrategy())
    first = engine.apply(
        _opened(engine),
        ModelStreamFailedCommitted(
            fact_id="model-1:failed",
            model_call_id="model-1",
            error_code="context_length_exceeded",
        ),
    )
    retry_started = engine.apply(
        first.next_state,
        ModelCallStarted(fact_id="model-2:started", model_call_id="model-2"),
    )
    second = engine.apply(
        retry_started.next_state,
        ModelStreamFailedCommitted(
            fact_id="model-2:failed",
            model_call_id="model-2",
            error_code="context_length_exceeded",
        ),
    )

    assert isinstance(second.intents[0], Fail)
    assert second.intents[0].error_code == "context_recovery_exhausted"
    assert second.next_state.context_recovery_count == 1
    assert second.next_state.context_recovery_pending is False


def test_context_overflow_after_a_tool_proposal_does_not_recover() -> None:
    engine = LoopEngine(DefaultLoopStrategy())
    proposal = ToolProposal(
        proposal_id="proposal-1",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": "space opera"},
    )
    proposed = engine.apply(
        _opened(engine),
        StreamedToolProposalCommitted(
            fact_id="model-1:proposal:0",
            model_call_id="model-1",
            proposal_index=0,
            proposal=proposal,
        ),
    )
    failed = engine.apply(
        proposed.next_state,
        ModelStreamFailedCommitted(
            fact_id="model-1:failed",
            model_call_id="model-1",
            error_code="context_length_exceeded",
        ),
    )

    assert type(failed.intents[0]).__name__ != "RecoverContext"
    assert failed.next_state.context_recovery_count == 0


def test_context_overflow_waits_for_an_unsettled_tool() -> None:
    engine = LoopEngine(DefaultLoopStrategy())
    proposal = ToolProposal(
        proposal_id="proposal-1",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": "space opera"},
    )
    proposed = engine.apply(
        _opened(engine),
        StreamedToolProposalCommitted(
            fact_id="model-1:proposal:0",
            model_call_id="model-1",
            proposal_index=0,
            proposal=proposal,
        ),
    )
    in_flight = engine.apply(
        proposed.next_state,
        InvocationIntentCommitted(
            fact_id="model-1:dispatch:0",
            model_call_id="model-1",
            proposal_index=0,
            invocation_id="invocation-1",
        ),
    )
    failed = engine.apply(
        in_flight.next_state,
        ModelStreamFailedCommitted(
            fact_id="model-1:failed",
            model_call_id="model-1",
            error_code="context_length_exceeded",
        ),
    )

    assert isinstance(failed.intents[0], WaitForInFlight)
    assert failed.next_state.context_recovery_count == 0
    assert failed.next_state.context_recovery_pending is False
