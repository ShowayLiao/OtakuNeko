"""Injection-point placement contracts for the Context Engine (Ctx-P2).

The builder composes every call from fixed protocol slots plus per-source
placements. Without placements the legacy block order is preserved exactly; a
placement only moves Memory/fragment contributions into one of the eight frozen
injection points, and illegal placements fail closed.
"""

import pytest
from tests.harness.support import make_context

from harness_core.context.builder import (
    CONTEXT_INPUT_HASH_POLICY_VERSION,
    ContextBuilder,
    synthesized_instruction_component,
)
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    AssistantToolCall,
    ContextFragment,
    ContextLifecycleScope,
    ContextMessage,
    ContextSemanticType,
    ContextSourceRule,
    ContextUpdatePolicy,
    InjectionPoint,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.message_input import InputReferenceProjection, ReferenceType

CALL = AssistantToolCall(call_id="call-1", capability_id="anime")

# A single-string builder still resolves to one synthesized static component (Ctx-P4).
INSTRUCTION_REF_ID = synthesized_instruction_component("Policy").source_ref
RETRIEVED_CONTROL = ("runtime_control", "control:retrieved_context_notice")


def build(builder: ContextBuilder, **kwargs):
    return builder.build(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="Keep the current task verbatim.",
        user_ref="input",
        **kwargs,
    )


def assess(builder: ContextBuilder, **kwargs):
    return builder.evaluate(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="Keep the current task verbatim.",
        user_ref="input",
        **kwargs,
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


def memory_candidate(ref_id: str, content: str = "preferred genre: mystery") -> ContextMessage:
    return ContextMessage(
        role=MessageRole.USER,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.MEMORY, ref_id=ref_id),
    )


def provider_source(ref_id: str) -> SourceRef:
    return SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id=ref_id)


def fragment(ref_id: str) -> ContextFragment:
    return ContextFragment(
        source=provider_source(ref_id),
        trust=TrustLabel.UNTRUSTED_DATA,
        content=f"fragment {ref_id}",
        source_version="v1",
    )


def placement(
    source: SourceRef,
    point: InjectionPoint,
    *,
    order: int = 0,
    lifecycle: ContextLifecycleScope = ContextLifecycleScope.SESSION,
    update_policy: ContextUpdatePolicy = ContextUpdatePolicy.APPEND,
    semantic_type: ContextSemanticType = ContextSemanticType.CONTEXT_ATTACHMENT,
) -> ContextSourceRule:
    return ContextSourceRule(
        source_id=f"{source.kind.value}:{source.ref_id}",
        semantic_type=semantic_type,
        injection_point=point,
        order=order,
        lifecycle=lifecycle,
        update_policy=update_policy,
    )


def identities(snapshot) -> list[tuple[str, str]]:
    return [(block.source.kind.value, block.source.ref_id) for block in snapshot.blocks]


PLACEMENT_REQUESTS = (
    (
        InjectionPoint.STATIC_SYSTEM_BEFORE,
        "p-static-before",
        ContextLifecycleScope.GLOBAL,
        ContextUpdatePolicy.FROZEN,
    ),
    (
        InjectionPoint.STATIC_SYSTEM_AFTER,
        "p-static-after",
        ContextLifecycleScope.GLOBAL,
        ContextUpdatePolicy.FROZEN,
    ),
    (
        InjectionPoint.STATIC_TOOLS_EXTENSIONS,
        "p-tools",
        ContextLifecycleScope.GLOBAL,
        ContextUpdatePolicy.FROZEN,
    ),
    (
        InjectionPoint.SEMI_STATIC_BEFORE_HISTORY,
        "p-before-history",
        ContextLifecycleScope.SESSION,
        ContextUpdatePolicy.APPEND,
    ),
    (
        InjectionPoint.SEMI_STATIC_AFTER_HISTORY,
        "p-after-history",
        ContextLifecycleScope.SESSION,
        ContextUpdatePolicy.APPEND,
    ),
    (
        InjectionPoint.DYNAMIC_BEFORE_USER_INPUT,
        "p-before-input",
        ContextLifecycleScope.SESSION,
        ContextUpdatePolicy.APPEND,
    ),
    (
        InjectionPoint.DYNAMIC_AFTER_USER_INPUT,
        "p-after-input",
        ContextLifecycleScope.SESSION,
        ContextUpdatePolicy.APPEND,
    ),
    (
        InjectionPoint.DYNAMIC_APPEND,
        "p-append",
        ContextLifecycleScope.SESSION,
        ContextUpdatePolicy.APPEND,
    ),
)


def test_every_injection_point_accepts_a_placed_source():
    fragments = tuple(fragment(ref_id) for _, ref_id, _, _ in PLACEMENT_REQUESTS)
    rules = tuple(
        placement(
            provider_source(ref_id),
            point,
            lifecycle=lifecycle,
            update_policy=update_policy,
        )
        for point, ref_id, lifecycle, update_policy in PLACEMENT_REQUESTS
    )
    snapshot = build(
        ContextBuilder("Policy", 8000, 256),
        history=history_messages(),
        fragments=fragments,
        source_rules=rules,
    )
    assert identities(snapshot) == [
        ("context_provider", "p-static-before"),
        ("instruction", INSTRUCTION_REF_ID),
        ("context_provider", "p-static-after"),
        ("context_provider", "p-tools"),
        ("context_provider", "p-before-history"),
        ("session_history", "history:0"),
        ("session_history", "history:1"),
        ("context_provider", "p-after-history"),
        ("context_provider", "p-before-input"),
        ("user_input", "input"),
        ("context_provider", "p-after-input"),
        ("context_provider", "p-append"),
        RETRIEVED_CONTROL,
    ]
    # Placement is assembly metadata: only the static instruction and the trusted runtime
    # controls expose block metadata; contributed blocks keep their serialized bytes.
    assert all(
        block.injection_point is None
        for block in snapshot.blocks
        if block.source.kind is not SourceKind.INSTRUCTION
        and block.semantic_type is not ContextSemanticType.RUNTIME_CONTROL
    )


def test_default_build_keeps_legacy_block_order():
    reference = InputReferenceProjection(
        reference_id="ref-1", type=ReferenceType.QUOTE, text="quoted passage"
    )
    assistant = ContextMessage(
        role=MessageRole.ASSISTANT,
        content="",
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.MODEL_OUTPUT, ref_id="response-1"),
        assistant_tool_calls=(CALL,),
    )
    tool = ContextMessage(
        role=MessageRole.TOOL,
        content="native tool result",
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.TOOL_RESULT, ref_id="invocation-1"),
        tool_call_id="call-1",
    )
    builder = ContextBuilder("Policy", 8000, 256)
    snapshot = build(
        builder,
        history=history_messages(),
        input_references=(reference,),
        protocol_exchange=(assistant, tool),
        memory_candidates=(memory_candidate("memory:1"),),
        fragments=(fragment("provider-1"),),
    )
    assert identities(snapshot) == [
        ("instruction", INSTRUCTION_REF_ID),
        ("session_history", "history:0"),
        ("session_history", "history:1"),
        ("user_input", "input"),
        ("user_input", "input:reference:ref-1"),
        ("model_output", "response-1"),
        ("tool_result", "invocation-1"),
        ("memory", "memory:1"),
        ("context_provider", "provider-1"),
        RETRIEVED_CONTROL,
    ]
    # An explicitly empty placement sequence is the same call as the default.
    unplaced = build(
        builder,
        history=history_messages(),
        input_references=(reference,),
        protocol_exchange=(assistant, tool),
        memory_candidates=(memory_candidate("memory:1"),),
        fragments=(fragment("provider-1"),),
        source_rules=(),
    )
    assert identities(unplaced) == identities(snapshot)
    assert unplaced.snapshot_hash == snapshot.snapshot_hash


def test_same_order_ties_break_by_source_id():
    rules = (
        placement(
            SourceRef(kind=SourceKind.MEMORY, ref_id="memory:b"),
            InjectionPoint.DYNAMIC_BEFORE_USER_INPUT,
            order=5,
            semantic_type=ContextSemanticType.MEMORY,
        ),
        placement(
            SourceRef(kind=SourceKind.MEMORY, ref_id="memory:a"),
            InjectionPoint.DYNAMIC_BEFORE_USER_INPUT,
            order=5,
            semantic_type=ContextSemanticType.MEMORY,
        ),
    )
    snapshot = build(
        ContextBuilder("Policy", 8000, 256),
        memory_candidates=(memory_candidate("memory:b"), memory_candidate("memory:a")),
        source_rules=rules,
    )
    assert [block.source.ref_id for block in snapshot.blocks] == [
        INSTRUCTION_REF_ID,
        "memory:a",
        "memory:b",
        "input",
        "control:retrieved_context_notice",
    ]


def test_static_placement_requires_global_or_profile_source():
    with pytest.raises(ContractValidationError, match="global or profile source"):
        build(
            ContextBuilder("Policy", 8000, 256),
            fragments=(fragment("provider-1"),),
            source_rules=(
                placement(provider_source("provider-1"), InjectionPoint.STATIC_SYSTEM_BEFORE),
            ),
        )


def test_static_placement_requires_frozen_source():
    with pytest.raises(ContractValidationError, match="requires a frozen source"):
        build(
            ContextBuilder("Policy", 8000, 256),
            fragments=(fragment("provider-1"),),
            source_rules=(
                placement(
                    provider_source("provider-1"),
                    InjectionPoint.STATIC_SYSTEM_AFTER,
                    lifecycle=ContextLifecycleScope.GLOBAL,
                ),
            ),
        )


def test_semi_static_placement_rejects_call_scoped_source():
    with pytest.raises(ContractValidationError, match="session or wider source"):
        build(
            ContextBuilder("Policy", 8000, 256),
            fragments=(fragment("provider-1"),),
            source_rules=(
                placement(
                    provider_source("provider-1"),
                    InjectionPoint.SEMI_STATIC_BEFORE_HISTORY,
                    lifecycle=ContextLifecycleScope.CALL,
                ),
            ),
        )


def test_placement_rejects_unknown_source():
    with pytest.raises(ContractValidationError, match="unknown context source rule"):
        build(
            ContextBuilder("Policy", 8000, 256),
            fragments=(fragment("provider-1"),),
            source_rules=(placement(provider_source("missing"), InjectionPoint.DYNAMIC_APPEND),),
        )


def test_placement_rejects_pinned_protocol_source():
    with pytest.raises(ContractValidationError, match="position is fixed"):
        build(
            ContextBuilder("Policy", 8000, 256),
            source_rules=(
                placement(
                    SourceRef(kind=SourceKind.USER_INPUT, ref_id="input"),
                    InjectionPoint.DYNAMIC_APPEND,
                ),
            ),
        )


def test_duplicate_source_rule_is_rejected():
    rule = placement(provider_source("provider-1"), InjectionPoint.DYNAMIC_APPEND)
    with pytest.raises(ContractValidationError, match="duplicate context source rule"):
        build(
            ContextBuilder("Policy", 8000, 256),
            fragments=(fragment("provider-1"),),
            source_rules=(rule, rule),
        )


def test_placement_rejects_non_rule_values():
    with pytest.raises(ContractValidationError, match="must contain ContextSourceRule"):
        build(
            ContextBuilder("Policy", 8000, 256),
            fragments=(fragment("provider-1"),),
            source_rules=("context_provider:provider-1",),  # type: ignore[arg-type]
        )


def test_duplicate_contribution_paths_are_still_rejected():
    duplicate_fragment = ContextFragment(
        source=SourceRef(kind=SourceKind.MEMORY, ref_id="memory:1"),
        trust=TrustLabel.UNTRUSTED_DATA,
        content="same source via another path",
        source_version="v1",
    )
    with pytest.raises(ValueError, match="assembled through two paths"):
        build(
            ContextBuilder("Policy", 8000, 256),
            memory_candidates=(memory_candidate("memory:1"),),
            fragments=(duplicate_fragment,),
            source_rules=(
                placement(
                    SourceRef(kind=SourceKind.MEMORY, ref_id="memory:1"),
                    InjectionPoint.DYNAMIC_APPEND,
                    semantic_type=ContextSemanticType.MEMORY,
                ),
            ),
        )


def test_dynamic_placement_does_not_split_tool_pairing():
    assistant = ContextMessage(
        role=MessageRole.ASSISTANT,
        content="",
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.MODEL_OUTPUT, ref_id="response-1"),
        assistant_tool_calls=(CALL,),
    )
    tool = ContextMessage(
        role=MessageRole.TOOL,
        content="native tool result",
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.TOOL_RESULT, ref_id="invocation-1"),
        tool_call_id="call-1",
    )
    snapshot = build(
        ContextBuilder("Policy", 8000, 256),
        protocol_exchange=(assistant, tool),
        fragments=(fragment("provider-1"),),
        source_rules=(
            placement(provider_source("provider-1"), InjectionPoint.DYNAMIC_BEFORE_USER_INPUT),
        ),
    )
    assert identities(snapshot) == [
        ("instruction", INSTRUCTION_REF_ID),
        ("context_provider", "provider-1"),
        ("user_input", "input"),
        ("model_output", "response-1"),
        ("tool_result", "invocation-1"),
        RETRIEVED_CONTROL,
    ]
    # Pairing validation is unchanged: an unanswered tool result still fails closed.
    with pytest.raises(ContractValidationError, match="must follow its assistant tool call"):
        build(ContextBuilder("Policy", 8000, 256), protocol_exchange=(tool,))


def test_evaluate_and_build_share_the_same_plan():
    builder = ContextBuilder("Policy", 8000, 256)
    kwargs = {
        "history": history_messages(),
        "memory_candidates": (memory_candidate("memory:1"),),
        "fragments": (fragment("provider-1"),),
        "source_rules": (
            placement(provider_source("provider-1"), InjectionPoint.DYNAMIC_BEFORE_USER_INPUT),
        ),
    }
    snapshot = build(builder, **kwargs)
    assessment = assess(builder, **kwargs)
    metadata = snapshot.build_metadata["budget_assessment"]
    assert metadata["estimated_input_tokens"] == assessment.estimated_input_tokens
    assert metadata["required_input_tokens"] == assessment.required_input_tokens
    assert metadata["untrimmed_input_tokens"] == assessment.untrimmed_input_tokens
    assert list(metadata["deterministic_actions"]) == list(assessment.deterministic_actions)
    assert snapshot.estimated_input_tokens == assessment.estimated_input_tokens
    assert snapshot.truncation_actions == tuple(assessment.deterministic_actions)
    assert snapshot.build_metadata["hash_policy_version"] == CONTEXT_INPUT_HASH_POLICY_VERSION


def test_placement_does_not_change_budget_verdict():
    builder = ContextBuilder("Policy", 8000, 256)
    unplaced = assess(
        builder,
        memory_candidates=(memory_candidate("memory:1"),),
        fragments=(fragment("provider-1"),),
    )
    placed = assess(
        builder,
        memory_candidates=(memory_candidate("memory:1"),),
        fragments=(fragment("provider-1"),),
        source_rules=(
            placement(provider_source("provider-1"), InjectionPoint.DYNAMIC_BEFORE_USER_INPUT),
        ),
    )
    assert placed.required_input_tokens == unplaced.required_input_tokens
    assert placed.untrimmed_input_tokens == unplaced.untrimmed_input_tokens
    assert placed.estimated_input_tokens == unplaced.estimated_input_tokens
    assert placed.deterministic_actions == unplaced.deterministic_actions


def test_hash_policy_version_is_single_v8_scheme():
    snapshot = build(
        ContextBuilder("Policy", 8000, 256),
        history=history_messages(),
        fragments=(fragment("provider-1"),),
    )
    assert CONTEXT_INPUT_HASH_POLICY_VERSION == "context-input-v8"
    assert snapshot.build_metadata["hash_policy_version"] == "context-input-v8"
