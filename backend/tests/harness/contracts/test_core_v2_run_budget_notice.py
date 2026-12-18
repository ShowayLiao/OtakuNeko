"""Trusted run-budget notice contracts for the final wrap-up model call."""

import pytest
from tests.harness.support import make_context

from harness_core.context.builder import ContextBuilder
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    ContextRunBudgetNotice,
    ContextSemanticType,
    ContextSnapshot,
    SourceKind,
    SourceRef,
    TrustLabel,
)


def _build(builder: ContextBuilder, **kwargs):
    return builder.build(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="Summarize the results.",
        user_ref="input",
        **kwargs,
    )


def _instruction(snapshot: ContextSnapshot):
    return next(block for block in snapshot.blocks if block.source.kind is SourceKind.INSTRUCTION)


def _control(snapshot: ContextSnapshot):
    return next(
        block
        for block in snapshot.blocks
        if block.semantic_type is ContextSemanticType.RUNTIME_CONTROL
    )


def test_run_budget_notice_is_trusted_runtime_control_and_audited():
    builder = ContextBuilder("Follow policy.", 2400, 256)
    notice = ContextRunBudgetNotice(
        remaining_model_calls=1,
        remaining_tool_calls=0,
        remaining_steps=1,
        final_answer_reserved=True,
    )

    snapshot = _build(builder, run_budget_notice=notice)

    # The notice is dynamic step state: it left the static instruction region and rides
    # as a trusted runtime-control block at the dynamic tail.
    instruction = _instruction(snapshot)
    assert instruction.trust is TrustLabel.TRUSTED_INSTRUCTION
    assert "Runtime budget status" not in instruction.content
    control = _control(snapshot)
    assert control.trust is TrustLabel.TRUSTED_INSTRUCTION
    assert control.source == SourceRef(kind=SourceKind.RUNTIME_CONTROL, ref_id="control:run_budget")
    assert "Runtime budget status" in control.content
    assert "remaining steps: 1" in control.content
    assert "final opportunity to answer" in control.content
    assert snapshot.blocks[-1] is control
    assert snapshot.build_metadata["run_budget"] == notice.to_dict()
    # Assembly metadata stays off the serialized contract: compare wire dictionaries.
    assert ContextSnapshot.from_dict(snapshot.to_dict()).to_dict() == snapshot.to_dict()


def test_terminal_model_call_notice_is_compact_and_marked():
    builder = ContextBuilder("Follow policy.", 2400, 256)
    notice = ContextRunBudgetNotice(
        remaining_model_calls=1,
        remaining_tool_calls=1,
        remaining_steps=4,
        final_answer_reserved=False,
    )

    snapshot = _build(builder, run_budget_notice=notice)

    control = _control(snapshot)
    # The terminal branch is one marked line so the separate control message still fits
    # tight benchmark windows; structured fields remain in build metadata/events.
    assert control.content == "Run budget: last call; answer now, no tools."
    assert len(control.content) <= 48
    assert "run budget" in control.content.lower()
    assert snapshot.blocks[-1] is control
    assert "Runtime budget status" not in _instruction(snapshot).content


def test_absent_notice_keeps_instruction_and_metadata_unchanged():
    builder = ContextBuilder("Follow policy.", 2400, 256)

    first = _build(builder)
    second = _build(builder)

    assert first.snapshot_hash == second.snapshot_hash
    assert "Runtime budget status" not in _instruction(first).content
    assert not any(
        block.semantic_type is ContextSemanticType.RUNTIME_CONTROL for block in first.blocks
    )
    assert "run_budget" not in first.build_metadata


def test_notice_changes_snapshot_hash():
    builder = ContextBuilder("Follow policy.", 2400, 256)
    notice = ContextRunBudgetNotice(
        remaining_model_calls=2,
        remaining_tool_calls=3,
        remaining_steps=2,
        final_answer_reserved=True,
    )

    baseline = _build(builder)
    with_notice = _build(builder, run_budget_notice=notice)

    assert with_notice.snapshot_hash != baseline.snapshot_hash


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        (
            {
                "remaining_model_calls": -1,
                "remaining_tool_calls": 1,
                "remaining_steps": 1,
                "final_answer_reserved": True,
            },
            "remaining_model_calls",
        ),
        (
            {
                "remaining_model_calls": 1,
                "remaining_tool_calls": 1,
                "remaining_steps": 1,
                "final_answer_reserved": 1,
            },
            "final_answer_reserved",
        ),
    ],
)
def test_notice_rejects_invalid_values(kwargs, message):
    with pytest.raises(ContractValidationError, match=message):
        ContextRunBudgetNotice(**kwargs)
