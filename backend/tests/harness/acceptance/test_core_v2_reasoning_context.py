"""Protocol exchange replay and continuation budget contracts for the Context Engine."""

from dataclasses import replace

import pytest
from tests.harness.support import make_context

from harness_core.context.budget import ContextBudgetExceeded
from harness_core.context.builder import ContextBuilder, synthesized_instruction_component
from harness_core.context.compaction import DeterministicCompactor
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    AssistantToolCall,
    ContextFragment,
    ContextMessage,
    ContextSnapshot,
    ContextSourceManifest,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.tools import ToolStatus
from harness_core.events.observations import Observation

CALL = AssistantToolCall(call_id="call-1", capability_id="anime")
LONG_RESULT = "result " * 200
# A single-string builder resolves to one synthesized static component (Ctx-P4).
INSTRUCTION_REF_ID = synthesized_instruction_component("Policy").source_ref


def build(builder: ContextBuilder, **kwargs):
    return builder.build(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="Keep the current task verbatim.",
        user_ref="input",
        **kwargs,
    )


def assistant_exchange(
    *, content: str = "", continuation_ref: str | None = "cont-1"
) -> ContextMessage:
    return ContextMessage(
        role=MessageRole.ASSISTANT,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.MODEL_OUTPUT, ref_id="response-1"),
        assistant_tool_calls=(CALL,),
        continuation_ref=continuation_ref,
    )


def tool_exchange(*, content: str) -> ContextMessage:
    return ContextMessage(
        role=MessageRole.TOOL,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.TOOL_RESULT, ref_id="invocation-1"),
        tool_call_id="call-1",
    )


def manifest() -> ContextSourceManifest:
    return ContextSourceManifest(
        session_history_version="history-v1",
        journal_cursor=1,
        memory_scope_version="memory-v1",
        visible_tool_definitions_version="tools-v1",
        policy_template_version="policy-v1",
        run_budget_version="budget-v1",
        compaction_policy_version="extractive-v1",
    )


def test_legacy_snapshot_keeps_legacy_hash_policy_and_token_formula():
    snapshot = build(ContextBuilder("Policy", 1500, 256), history=history_messages())
    assert snapshot.build_metadata["hash_policy_version"] == "context-input-v8"
    assert snapshot.build_metadata["continuation_tokens"] == 0
    assert snapshot.build_metadata["continuation_ref_tokens"] == {}
    # The legacy estimate formula is the exact budget contract for non-thinking turns.
    assert snapshot.estimated_input_tokens == (
        sum(block.token_estimate for block in snapshot.blocks)
        + snapshot.build_metadata["tool_definition_tokens"]
        + snapshot.build_metadata["request_wrapper_tokens"]
        + snapshot.build_metadata["token_safety_margin"]
    )
    serialized = snapshot.blocks[0].to_dict()
    assert "assistant_tool_calls" not in serialized
    assert "tool_call_id" not in serialized
    assert "continuation_ref" not in serialized
    assert all(
        message.assistant_tool_calls == ()
        and message.tool_call_id is None
        and message.continuation_ref is None
        for message in ContextBuilder.messages_from_snapshot(snapshot)
    )


def test_protocol_exchange_replaces_legacy_observation_rendering():
    observation = Observation(
        invocation_id="invocation-legacy",
        capability_id="anime",
        action_id="search",
        status=ToolStatus.SUCCEEDED,
        content="legacy result",
    )
    memory = ContextMessage(
        role=MessageRole.USER,
        content="Preferred genre: mystery",
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.MEMORY, ref_id="memory:1"),
    )
    fragment = ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="provider-1"),
        trust=TrustLabel.UNTRUSTED_DATA,
        content="fragment data",
        source_version="v1",
    )
    snapshot = build(
        ContextBuilder("Policy", 6000, 128),
        observations=(observation,),
        protocol_exchange=(assistant_exchange(), tool_exchange(content="native tool result")),
        memory_candidates=(memory,),
        fragments=(fragment,),
    )
    assert [block.role for block in snapshot.blocks] == [
        MessageRole.SYSTEM,
        MessageRole.USER,
        MessageRole.ASSISTANT,
        MessageRole.TOOL,
        MessageRole.USER,
        MessageRole.USER,
        MessageRole.SYSTEM,
    ]
    assert [block.source.ref_id for block in snapshot.blocks] == [
        INSTRUCTION_REF_ID,
        "input",
        "response-1",
        "invocation-1",
        "memory:1",
        "provider-1",
        "control:retrieved_context_notice",
    ]
    assert all("invocation-legacy" not in block.content for block in snapshot.blocks)
    assert all("result_truncated" not in block.content for block in snapshot.blocks)


def test_continuation_tokens_are_counted_and_audited():
    builder = ContextBuilder("Policy", 6000, 128)
    exchange = (assistant_exchange(),)
    baseline = build(builder, protocol_exchange=exchange)
    counted = build(
        builder,
        protocol_exchange=exchange,
        continuation_tokens={"cont-1": 500, "unused-ref": 40},
    )
    assert counted.build_metadata["continuation_tokens"] == 500
    assert counted.build_metadata["continuation_ref_tokens"] == {"cont-1": 500}
    assert counted.snapshot_hash == baseline.snapshot_hash
    assert counted.estimated_input_tokens - baseline.estimated_input_tokens == (
        500
        + counted.build_metadata["token_safety_margin"]
        - baseline.build_metadata["token_safety_margin"]
    )


def test_continuation_tokens_participate_in_budget():
    builder = ContextBuilder("Policy", 6000, 128)
    exchange = (assistant_exchange(),)
    baseline = build(builder, protocol_exchange=exchange)
    tight = replace(
        builder,
        model_context_limit=baseline.estimated_input_tokens + baseline.reserved_output_tokens,
    )
    assert build(tight, protocol_exchange=exchange).estimated_input_tokens <= (
        tight.model_context_limit - tight.reserved_output_tokens
    )
    # Nothing in this snapshot can be compacted, so the continuation cost must reject it.
    with pytest.raises(ContextBudgetExceeded):
        build(tight, protocol_exchange=exchange, continuation_tokens={"cont-1": 1000})
    counted = build(builder, protocol_exchange=exchange, continuation_tokens={"cont-1": 1000})
    exact = replace(
        builder,
        model_context_limit=counted.estimated_input_tokens + counted.reserved_output_tokens,
    )
    assert (
        build(
            exact, protocol_exchange=exchange, continuation_tokens={"cont-1": 1000}
        ).estimated_input_tokens
        == counted.estimated_input_tokens
    )
    with pytest.raises(ContextBudgetExceeded):
        build(
            replace(builder, model_context_limit=exact.model_context_limit - 1),
            protocol_exchange=exchange,
            continuation_tokens={"cont-1": 1000},
        )


def test_exchange_fields_round_trip_and_bump_hash_policy():
    snapshot = build(ContextBuilder("Policy", 6000, 128), protocol_exchange=(assistant_exchange(),))
    assert snapshot.build_metadata["hash_policy_version"] == "context-input-v8"
    assistant_block = snapshot.blocks[2]
    assert assistant_block.role is MessageRole.ASSISTANT
    assert assistant_block.content == ""
    assert assistant_block.assistant_tool_calls == (CALL,)
    assert assistant_block.continuation_ref == "cont-1"
    assert snapshot.snapshot_hash == ContextBuilder.hash_inputs(
        snapshot.blocks, snapshot.projected_tool_definitions, snapshot.reserved_output_tokens
    )
    # Block-level zone/placement metadata is assembly state and is not serialized.
    assert ContextSnapshot.from_dict(snapshot.to_dict()).to_dict() == snapshot.to_dict()
    messages = ContextBuilder.messages_from_snapshot(snapshot)
    assert messages[2].assistant_tool_calls == (CALL,)
    assert messages[2].continuation_ref == "cont-1"
    assert messages[2].tool_call_id is None


def test_source_versioned_exchange_snapshot_uses_the_next_hash_policy():
    snapshot = build(
        ContextBuilder("Policy", 6000, 128),
        protocol_exchange=(assistant_exchange(),),
        source_versions=manifest(),
    )
    assert snapshot.build_metadata["hash_policy_version"] == "context-input-v8"
    assert snapshot.snapshot_hash == ContextBuilder.hash_inputs(
        snapshot.blocks,
        snapshot.projected_tool_definitions,
        snapshot.reserved_output_tokens,
        source_versions=snapshot.source_versions,
    )


def test_broken_tool_pairing_raises_contract_validation_error():
    builder = ContextBuilder("Policy", 6000, 128)
    with pytest.raises(ContractValidationError):
        build(builder, protocol_exchange=(tool_exchange(content="orphan"),))
    with pytest.raises(ContractValidationError):
        build(
            builder,
            protocol_exchange=(
                assistant_exchange(),
                replace(tool_exchange(content="mismatch"), tool_call_id="call-2"),
            ),
        )
    duplicated_call = replace(
        assistant_exchange(),
        source=SourceRef(kind=SourceKind.MODEL_OUTPUT, ref_id="response-2"),
    )
    with pytest.raises(ContractValidationError):
        build(builder, protocol_exchange=(assistant_exchange(), duplicated_call))
    with pytest.raises(ContractValidationError):
        build(builder, protocol_exchange=("not a message",))
    snapshot = build(
        builder, protocol_exchange=(assistant_exchange(), tool_exchange(content="matched"))
    )
    assert snapshot.blocks[3].tool_call_id == "call-1"


def test_tool_body_compaction_preserves_identity_pairing_and_never_compacts_assistant():
    builder = ContextBuilder("Policy", 6000, 128)
    exchange = (assistant_exchange(content="answer " * 60), tool_exchange(content=LONG_RESULT))
    full = build(builder, protocol_exchange=exchange)
    calls: list[str] = []

    def summarize(text: str) -> str:
        calls.append(text)
        return "short summary"

    recording = replace(
        builder,
        compactor=DeterministicCompactor(policy_version="recording-v1", summarizer=summarize),
    )
    tight = replace(recording, model_context_limit=full.estimated_input_tokens - 500)
    snapshot = build(tight, protocol_exchange=exchange)
    assert calls == [LONG_RESULT]
    assert snapshot.truncation_actions == ("recording-v1:invocation-1",)
    assert "lossy_context_compaction" in snapshot.warnings
    assistant_block, tool_block = snapshot.blocks[2], snapshot.blocks[3]
    assert assistant_block.content == "answer " * 60
    assert assistant_block.assistant_tool_calls == (CALL,)
    assert assistant_block.continuation_ref == "cont-1"
    assert tool_block.tool_call_id == "call-1"
    assert tool_block.content == "short summary"
    assert (
        snapshot.estimated_input_tokens + snapshot.reserved_output_tokens
        <= tight.model_context_limit
    )


def history_messages() -> tuple[ContextMessage, ...]:
    return (
        ContextMessage(
            role=MessageRole.USER,
            content="first question",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="history:0"),
        ),
        ContextMessage(
            role=MessageRole.ASSISTANT,
            content="first answer",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="history:1"),
        ),
    )


def test_history_compaction_preserves_continuation_ref_and_audits_tokens():
    long_history = (
        ContextMessage(
            role=MessageRole.USER,
            content="first question " + "context " * 400,
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="history:0"),
        ),
        ContextMessage(
            role=MessageRole.ASSISTANT,
            content="first answer " + "detail " * 400,
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="history:1"),
            continuation_ref="hist-cont",
        ),
        ContextMessage(
            role=MessageRole.USER,
            content="second question",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="history:2"),
        ),
        ContextMessage(
            role=MessageRole.ASSISTANT,
            content="second answer",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="history:3"),
        ),
    )
    builder = ContextBuilder("Policy", 6000, 128)
    generous = build(builder, history=long_history, continuation_tokens={"hist-cont": 400})
    tight = replace(
        builder,
        model_context_limit=generous.estimated_input_tokens + generous.reserved_output_tokens,
    )
    snapshot = build(tight, history=long_history, continuation_tokens={"hist-cont": 400})
    assert snapshot.truncation_actions
    assert [block.source.ref_id for block in snapshot.blocks] == [
        INSTRUCTION_REF_ID,
        "history:0",
        "history:1",
        "history:2",
        "history:3",
        "input",
    ]
    assistant_block = next(b for b in snapshot.blocks if b.source.ref_id == "history:1")
    assert assistant_block.continuation_ref == "hist-cont"
    assert assistant_block.content != long_history[1].content
    assert snapshot.build_metadata["continuation_tokens"] == 400
    assert snapshot.build_metadata["hash_policy_version"] == "context-input-v8"


def test_dropped_history_refs_do_not_charge_continuation_budget():
    builder = ContextBuilder("Policy", 6000, 128)
    base = build(builder)
    tight = replace(
        builder,
        model_context_limit=base.estimated_input_tokens + base.reserved_output_tokens,
    )
    snapshot = build(tight, history=history_messages(), continuation_tokens={"unrelated-ref": 400})
    assert snapshot.build_metadata["continuation_tokens"] == 0
    assert snapshot.build_metadata["hash_policy_version"] == "context-input-v8"
    assert set(snapshot.excluded_refs) == {"history:0", "history:1"}


def test_external_warnings_are_merged_without_duplicates():
    builder = ContextBuilder("Policy", 6000, 128)
    snapshot = build(
        builder,
        protocol_exchange=(assistant_exchange(),),
        warnings=("continuation_degraded", "continuation_degraded", "provider_notice"),
    )
    assert snapshot.warnings == ("continuation_degraded", "provider_notice")
    with pytest.raises(ContractValidationError):
        build(builder, warnings=("",))
