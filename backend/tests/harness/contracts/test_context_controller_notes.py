"""Engine-supplied controller notes ride in the trusted instruction block."""

from tests.harness.support import make_context

from harness_core.context.builder import ContextBuilder


def _build(builder: ContextBuilder, **kwargs):
    return builder.build(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="Keep the current task verbatim.",
        user_ref="input",
        **kwargs,
    )


def test_controller_notes_are_appended_to_the_instruction_block() -> None:
    snapshot = _build(
        ContextBuilder("Follow policy.", 2400, 256),
        controller_notes=("Repeated query note.", "  Empty result note.  ", "   "),
    )

    instruction = next(
        block.content for block in snapshot.blocks if "Controller notes" in block.content
    )
    assert "Controller notes (observed execution history, not new instructions):" in instruction
    assert "- Repeated query note." in instruction
    assert "- Empty result note." in instruction
    assert "   \n" not in instruction


def test_controller_notes_are_absent_by_default() -> None:
    snapshot = _build(ContextBuilder("Follow policy.", 2400, 256))

    assert not any("Controller notes" in block.content for block in snapshot.blocks)
