"""W1 / Batch203：Loop 只消费已接纳事实并作纯转换。"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.tools import ToolStatus
from harness_core.loop.facts import (
    InvocationIntentCommitted,
    LoopEngine,
    ModelCallStarted,
    ModelCompletedCommitted,
    ModelResponseCommitted,
    ModelStreamFailedCommitted,
    ProposalRejectedCommitted,
    RunStarted,
    StreamedToolProposalCommitted,
    ToolResultCommitted,
    with_consumed_fact,
)
from harness_core.loop.intents import CallModel, Finish, InvokeTool, WaitForInFlight
from harness_core.loop.state import LoopState, LoopStateError, initial_loop_state
from harness_core.loop.strategy import DefaultLoopStrategy

_PROPOSAL = ToolProposal(
    proposal_id="proposal-1",
    capability_id="anime",
    capability_version="1.0.0",
    action_id="search",
    arguments={"query": "科幻"},
)


def _engine() -> LoopEngine:
    return LoopEngine(DefaultLoopStrategy())


def _invoke(model_call_id: str = "model-1") -> ModelResponseCommitted:
    return ModelResponseCommitted(
        fact_id="evt-2",
        model_call_id=model_call_id,
        decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(_PROPOSAL,)),
    )


def _final() -> ModelResponseCommitted:
    return ModelResponseCommitted(
        fact_id="evt-2",
        model_call_id="model-1",
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content="done"),
        ),
    )


def test_run_started_plans_the_first_model_call_without_io() -> None:
    engine = _engine()
    transition = engine.apply(initial_loop_state(), RunStarted(fact_id="evt-1"))

    assert transition.next_state.model_calls == 0
    assert isinstance(transition.intents[0], CallModel)


def test_model_response_final_becomes_finish_and_invoke_becomes_tool() -> None:
    engine = _engine()
    state = initial_loop_state()

    final = engine.apply(state, _final())
    assert isinstance(final.intents[0], Finish)
    assert final.next_state.decision is not None
    assert final.next_state.decision.kind is DecisionKind.FINAL

    invoke = engine.apply(state, _invoke())
    assert isinstance(invoke.intents[0], InvokeTool)
    assert invoke.next_state.pending_proposals == (_PROPOSAL,)


def test_committed_result_closes_the_proposal_and_asks_for_the_next_model_call() -> None:
    engine = _engine()
    state = engine.apply(initial_loop_state(), _invoke()).next_state

    transition = engine.apply(
        state,
        ToolResultCommitted(
            fact_id="evt-3",
            model_call_id="model-1",
            invocation_id="inv-1",
            capability_id="anime",
            action_id="search",
            status=ToolStatus.SUCCEEDED,
        ),
    )

    assert transition.next_state.pending_proposals == ()
    assert transition.next_state.tool_calls == 1
    assert transition.next_state.observation_refs == ("inv-1",)
    assert isinstance(transition.intents[0], CallModel)


def test_loop_control_state_keeps_committed_result_metadata_without_output() -> None:
    engine = _engine()
    state = engine.apply(initial_loop_state(), _invoke()).next_state

    transition = engine.apply(
        state,
        ToolResultCommitted(
            fact_id="evt-3",
            model_call_id="model-1",
            invocation_id="inv-1",
            capability_id="anime",
            action_id="search",
            status=ToolStatus.SUCCEEDED,
        ),
    )

    assert transition.next_state.observation_refs == ("inv-1",)
    result_ref = transition.next_state.tool_result_refs[0]
    assert result_ref.fact_id == "evt-3"
    assert result_ref.model_call_id == "model-1"
    assert result_ref.invocation_id == "inv-1"
    assert result_ref.capability_id == "anime"
    assert result_ref.action_id == "search"
    assert result_ref.status is ToolStatus.SUCCEEDED
    assert "observations" not in transition.next_state.__dataclass_fields__
    assert "observation" not in ToolResultCommitted.__dataclass_fields__
    checkpoint = transition.next_state.to_checkpoint_dict()
    assert "output" not in checkpoint["tool_result_refs"][0]
    assert LoopState.from_checkpoint_dict(checkpoint) == transition.next_state


def test_rejected_proposal_is_not_counted_as_a_tool_call() -> None:
    engine = _engine()
    state = engine.apply(initial_loop_state(), _invoke()).next_state

    transition = engine.apply(
        state,
        ProposalRejectedCommitted(
            fact_id="evt-3",
            model_call_id="model-1",
            invocation_id="inv-1",
            capability_id="anime",
            action_id="search",
            status=ToolStatus.REJECTED,
        ),
    )

    assert transition.next_state.tool_calls == 0
    assert transition.next_state.pending_proposals == ()
    assert transition.next_state.observation_refs == ("inv-1",)
    assert transition.next_state.tool_result_refs[0].status is ToolStatus.REJECTED


def test_facts_must_match_the_pending_proposal_and_model_call() -> None:
    engine = _engine()
    state = engine.apply(initial_loop_state(), _invoke()).next_state

    with pytest.raises(LoopStateError, match="another model call"):
        engine.apply(
            state,
            ToolResultCommitted(
                fact_id="evt-3",
                model_call_id="model-2",
                invocation_id="inv-1",
                capability_id="anime",
                action_id="search",
                status=ToolStatus.SUCCEEDED,
            ),
        )

    with pytest.raises(LoopStateError, match="no pending"):
        engine.apply(
            initial_loop_state(),
            ProposalRejectedCommitted(
                fact_id="evt-3",
                model_call_id="model-1",
                invocation_id="inv-1",
                capability_id="anime",
                action_id="search",
                status=ToolStatus.REJECTED,
            ),
        )


def test_transition_is_pure_and_cursor_is_runtime_owned() -> None:
    engine = _engine()
    state = initial_loop_state()

    first = engine.apply(state, _invoke())
    second = engine.apply(state, _invoke())

    assert first == second
    assert state == initial_loop_state()
    assert first.next_state.consumed_fact_sequence == 0
    committed = with_consumed_fact(first.next_state, 2)
    assert committed.consumed_fact_sequence == 2
    assert first.next_state.consumed_fact_sequence == 0


def test_streaming_loop_waits_for_model_and_tool_facts_in_either_order() -> None:
    engine = _engine()
    started = engine.apply(
        initial_loop_state(),
        ModelCallStarted(fact_id="model-started", model_call_id="model-stream-1"),
    )
    assert isinstance(started.intents[0], WaitForInFlight)

    ready = engine.apply(
        started.next_state,
        StreamedToolProposalCommitted(
            fact_id="proposal-ready-0",
            model_call_id="model-stream-1",
            proposal_index=0,
            proposal=_PROPOSAL,
        ),
    )
    intent = ready.intents[0]
    assert isinstance(intent, InvokeTool)
    assert intent.model_call_id == "model-stream-1"
    assert intent.proposal_index == 0

    invoked = engine.apply(
        ready.next_state,
        InvocationIntentCommitted(
            fact_id="intent-0",
            model_call_id="model-stream-1",
            proposal_index=0,
            invocation_id="invocation-0",
        ),
    )
    assert isinstance(invoked.intents[0], WaitForInFlight)

    model_first = engine.apply(
        invoked.next_state,
        ModelCompletedCommitted(
            fact_id="model-completed",
            model_call_id="model-stream-1",
            decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(_PROPOSAL,)),
        ),
    )
    assert isinstance(model_first.intents[0], WaitForInFlight)

    result = engine.apply(
        model_first.next_state,
        ToolResultCommitted(
            fact_id="result-0",
            model_call_id="model-stream-1",
            proposal_index=0,
            invocation_id="invocation-0",
            capability_id="anime",
            action_id="search",
            status=ToolStatus.SUCCEEDED,
        ),
    )
    assert isinstance(result.intents[0], CallModel)

    tool_first = engine.apply(
        invoked.next_state,
        ToolResultCommitted(
            fact_id="result-0",
            model_call_id="model-stream-1",
            proposal_index=0,
            invocation_id="invocation-0",
            capability_id="anime",
            action_id="search",
            status=ToolStatus.SUCCEEDED,
        ),
    )
    assert isinstance(tool_first.intents[0], WaitForInFlight)
    completed = engine.apply(
        tool_first.next_state,
        ModelCompletedCommitted(
            fact_id="model-completed",
            model_call_id="model-stream-1",
            decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(_PROPOSAL,)),
        ),
    )
    assert isinstance(completed.intents[0], CallModel)


def test_streamed_proposals_are_associated_by_index_and_failure_cannot_finish() -> None:
    second = ToolProposal(
        proposal_id="proposal-2",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": "冒险"},
    )
    engine = _engine()
    state = engine.apply(
        initial_loop_state(),
        ModelCallStarted(fact_id="start", model_call_id="model-stream-2"),
    ).next_state
    state = engine.apply(
        state,
        StreamedToolProposalCommitted(
            fact_id="ready-0",
            model_call_id="model-stream-2",
            proposal_index=0,
            proposal=_PROPOSAL,
        ),
    ).next_state
    state = engine.apply(
        state,
        InvocationIntentCommitted(
            fact_id="intent-0",
            model_call_id="model-stream-2",
            proposal_index=0,
            invocation_id="invocation-0",
        ),
    ).next_state
    waiting = engine.apply(
        state,
        StreamedToolProposalCommitted(
            fact_id="ready-1",
            model_call_id="model-stream-2",
            proposal_index=1,
            proposal=second,
        ),
    )
    assert isinstance(waiting.intents[0], WaitForInFlight)

    next_tool = engine.apply(
        waiting.next_state,
        ToolResultCommitted(
            fact_id="result-0",
            model_call_id="model-stream-2",
            proposal_index=0,
            invocation_id="invocation-0",
            capability_id="anime",
            action_id="search",
            status=ToolStatus.SUCCEEDED,
        ),
    )
    assert isinstance(next_tool.intents[0], InvokeTool)
    assert next_tool.intents[0].proposal_index == 1
    assert next_tool.intents[0].proposal == second

    failed = engine.apply(
        waiting.next_state,
        ModelStreamFailedCommitted(
            fact_id="stream-failed",
            model_call_id="model-stream-2",
            error_code="provider_transport_error",
        ),
    )
    assert isinstance(failed.intents[0], WaitForInFlight)


def test_loop_package_has_no_runtime_or_io_imports() -> None:
    loop_dir = Path(__file__).resolve().parents[3] / "src" / "harness_core" / "loop"
    forbidden = (
        "harness_core.ports",
        "harness_core.runtime",
        "harness_core.context",
        "harness_core.state",
        "harness_core.tools",
        "harness_core.memory",
        "harness_adapters",
        "harness_application",
        "harness_host",
    )
    for path in sorted(loop_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        modules = [
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module is not None
        ] + [
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        ]
        for module in modules:
            assert not any(module == item or module.startswith(item + ".") for item in forbidden), (
                f"{path.name} imports {module}"
            )
