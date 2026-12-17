"""Run-scoped append-only context timeline (CCO-P2).

The first committed Snapshot of a Run defines where each dynamic fact (Memory,
tool exchange, fragments and other Ctx sources) appeared. Later Snapshots in the
same Run keep those facts, their positions and their text stable and only append
new facts at the tail, so the provider prefix cache can be reused while the
visible conversation still contains every committed fact exactly once.
"""

from __future__ import annotations

import pytest
from tests.harness.support import make_context

from harness_core.context.builder import (
    CONTEXT_TIMELINE_POLICY_VERSION,
    ContextBuilder,
)
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    AssistantToolCall,
    ContextAcceptedFact,
    ContextFragment,
    ContextLifecycleScope,
    ContextMessage,
    ContextSemanticType,
    ContextSourceManifest,
    ContextSourceRule,
    ContextUpdatePolicy,
    InjectionPoint,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
    context_source_key,
)

CALL = AssistantToolCall(call_id="call-1", capability_id="anime")
RETRIEVED_CONTROL = ("runtime_control", "control:retrieved_context_notice")

ALL_INJECTION_POINTS = (
    InjectionPoint.STATIC_SYSTEM_BEFORE,
    InjectionPoint.STATIC_SYSTEM_AFTER,
    InjectionPoint.STATIC_TOOLS_EXTENSIONS,
    InjectionPoint.SEMI_STATIC_BEFORE_HISTORY,
    InjectionPoint.SEMI_STATIC_AFTER_HISTORY,
    InjectionPoint.DYNAMIC_BEFORE_USER_INPUT,
    InjectionPoint.DYNAMIC_AFTER_USER_INPUT,
    InjectionPoint.DYNAMIC_APPEND,
)


def base_manifest(*facts: ContextAcceptedFact) -> ContextSourceManifest:
    return ContextSourceManifest(
        session_history_version="history-v1",
        journal_cursor=0,
        memory_scope_version="memory-v1",
        visible_tool_definitions_version="tools-v1",
        policy_template_version="policy-v1",
        run_budget_version="budget-v1",
        compaction_policy_version="compaction-v1",
        accepted_facts=facts,
        timeline_policy_version=CONTEXT_TIMELINE_POLICY_VERSION if facts else "",
    )


def build(builder: ContextBuilder, *, call_id: str = "model-1", **kwargs):
    manifest = kwargs.pop("manifest", base_manifest())
    return builder.build(
        execution_context=make_context(),
        model_call_id=call_id,
        user_text="Keep the current task verbatim.",
        user_ref="input",
        source_versions=manifest,
        **kwargs,
    )


def memory(ref_id: str, content: str = "preferred genre: mystery") -> ContextMessage:
    return ContextMessage(
        role=MessageRole.USER,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.MEMORY, ref_id=ref_id),
    )


def fragment(ref_id: str, content: str | None = None) -> ContextFragment:
    return ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id=ref_id),
        trust=TrustLabel.UNTRUSTED_DATA,
        content=content if content is not None else f"fragment {ref_id}",
        source_version="v1",
    )


def placement(
    source: SourceRef,
    point: InjectionPoint = InjectionPoint.DYNAMIC_APPEND,
    *,
    order: int = 0,
    lifecycle: ContextLifecycleScope = ContextLifecycleScope.SESSION,
    update_policy: ContextUpdatePolicy = ContextUpdatePolicy.APPEND,
    semantic_type: ContextSemanticType = ContextSemanticType.CONTEXT_ATTACHMENT,
) -> ContextSourceRule:
    return ContextSourceRule(
        source_id=context_source_key(source),
        semantic_type=semantic_type,
        injection_point=point,
        order=order,
        lifecycle=lifecycle,
        update_policy=update_policy,
    )


def facts(snapshot) -> tuple[ContextAcceptedFact, ...]:
    assert snapshot.source_versions is not None
    return snapshot.source_versions.accepted_facts


def visible(snapshot) -> list[tuple[str, str, str]]:
    return [
        (block.source.kind.value, block.source.ref_id, block.content) for block in snapshot.blocks
    ]


def dynamic_visible(snapshot) -> list[tuple[str, str, str]]:
    return [
        entry
        for entry in visible(snapshot)
        if entry[0]
        in {
            SourceKind.MEMORY.value,
            SourceKind.CONTEXT_PROVIDER.value,
            SourceKind.TOOL_RESULT.value,
        }
    ]


def test_first_commit_covers_all_eight_injection_points() -> None:
    builder = ContextBuilder("Policy", 8000, 256)
    sources = [
        SourceRef(kind=SourceKind.MEMORY, ref_id=f"memory-{index}") for index in range(3)
    ] + [
        SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id=f"fragment-{index}")
        for index in range(5)
    ]
    rules = tuple(
        placement(
            source,
            point,
            order=index,
            lifecycle=(
                ContextLifecycleScope.GLOBAL
                if point.zone.value == "static"
                else ContextLifecycleScope.SESSION
            ),
            update_policy=(
                ContextUpdatePolicy.FROZEN
                if point.zone.value == "static"
                else ContextUpdatePolicy.APPEND
            ),
        )
        for index, (source, point) in enumerate(zip(sources, ALL_INJECTION_POINTS, strict=True))
    )

    snapshot = build(
        builder,
        source_rules=rules,
        memory_candidates=tuple(
            memory(source.ref_id) for source in sources if source.kind is SourceKind.MEMORY
        ),
        fragments=tuple(
            fragment(source.ref_id)
            for source in sources
            if source.kind is SourceKind.CONTEXT_PROVIDER
        ),
    )

    committed = facts(snapshot)
    assert len(committed) == 8
    assert {(fact.source_kind.value, fact.source_ref) for fact in committed} == {
        (source.kind.value, source.ref_id) for source in sources
    }
    assert snapshot.source_versions.timeline_policy_version == CONTEXT_TIMELINE_POLICY_VERSION
    assert snapshot.build_metadata["timeline_policy_version"] == CONTEXT_TIMELINE_POLICY_VERSION
    # Every injected contribution is visible exactly once.
    refs = [entry[1] for entry in visible(snapshot)]
    for source in sources:
        assert refs.count(source.ref_id) == 1
    # The first commit is not yet an append: identical input replays identically.
    replay = build(
        builder,
        source_rules=rules,
        memory_candidates=tuple(
            memory(source.ref_id) for source in sources if source.kind is SourceKind.MEMORY
        ),
        fragments=tuple(
            fragment(source.ref_id)
            for source in sources
            if source.kind is SourceKind.CONTEXT_PROVIDER
        ),
    )
    assert facts(replay) == committed
    assert visible(replay) == visible(snapshot)


def test_second_commit_keeps_positions_and_appends_new_facts() -> None:
    builder = ContextBuilder("Policy", 8000, 256)
    first = build(
        builder,
        memory_candidates=(memory("memory-1"),),
        fragments=(fragment("fragment-1"),),
    )
    committed = facts(first)
    assert [fact.source_ref for fact in committed] == ["memory-1", "fragment-1"]

    second = build(
        builder,
        call_id="model-2",
        manifest=base_manifest(*committed),
        memory_candidates=(memory("memory-1"), memory("memory-2")),
        fragments=(fragment("fragment-1"), fragment("fragment-2")),
    )
    committed_second = facts(second)

    # Previously committed facts keep their order, version and text digest.
    assert committed_second[: len(committed)] == committed
    assert [fact.source_ref for fact in committed_second] == [
        "memory-1",
        "fragment-1",
        "memory-2",
        "fragment-2",
    ]
    # Old messages stay at the same positions; new facts land after them.
    first_dynamic = dynamic_visible(first)
    second_dynamic = dynamic_visible(second)
    assert second_dynamic[: len(first_dynamic)] == first_dynamic
    assert [entry[1] for entry in second_dynamic[len(first_dynamic) :]] == [
        "memory-2",
        "fragment-2",
    ]


def test_changed_content_updates_in_place_without_moving() -> None:
    builder = ContextBuilder("Policy", 8000, 256)
    first = build(builder, memory_candidates=(memory("memory-1", "old text"),))
    committed = facts(first)
    before = [fact.content_version for fact in committed]

    changed = build(
        builder,
        call_id="model-2",
        manifest=base_manifest(*committed),
        memory_candidates=(memory("memory-1", "new text"),),
    )
    committed_changed = facts(changed)

    assert [fact.source_ref for fact in committed_changed] == ["memory-1"]
    assert committed_changed[0].content_version != before[0]
    assert changed.source_versions.accepted_facts[0].identity == committed[0].identity
    assert "new text" in changed.blocks[-2].content or any(
        "new text" in block.content for block in changed.blocks
    )


def test_same_text_from_different_sources_stays_distinct() -> None:
    builder = ContextBuilder("Policy", 8000, 256)
    snapshot = build(
        builder,
        fragments=(
            fragment("fragment-a", "identical body"),
            fragment("fragment-b", "identical body"),
        ),
    )
    committed = facts(snapshot)

    assert [fact.source_ref for fact in committed] == ["fragment-a", "fragment-b"]
    # Same text never collapses two different sources into one fact or one message.
    assert committed[0].identity != committed[1].identity
    rendered = [entry for entry in visible(snapshot) if entry[1] in {"fragment-a", "fragment-b"}]
    assert len(rendered) == 2


def test_duplicate_delivery_of_one_source_is_one_fact() -> None:
    builder = ContextBuilder("Policy", 8000, 256)
    snapshot = build(
        builder,
        memory_candidates=(memory("memory-1"), memory("memory-1")),
    )

    assert [fact.source_ref for fact in facts(snapshot)] == ["memory-1"]
    occurrences = [entry for entry in visible(snapshot) if entry[1] == "memory-1"]
    assert len(occurrences) == 1


def test_new_fact_with_non_append_rule_is_rejected_after_first_commit() -> None:
    builder = ContextBuilder("Policy", 8000, 256)
    appended = placement(
        SourceRef(kind=SourceKind.MEMORY, ref_id="memory-1"),
        InjectionPoint.DYNAMIC_APPEND,
    )
    first = build(builder, source_rules=(appended,), memory_candidates=(memory("memory-1"),))
    committed = facts(first)

    reinsert = placement(
        SourceRef(kind=SourceKind.MEMORY, ref_id="memory-2"),
        InjectionPoint.DYNAMIC_BEFORE_USER_INPUT,
    )
    with pytest.raises(ContractValidationError, match="cannot re-insert source"):
        build(
            builder,
            call_id="model-2",
            manifest=base_manifest(*committed),
            source_rules=(appended, reinsert),
            memory_candidates=(memory("memory-1"), memory("memory-2")),
        )


def test_tool_exchange_group_appends_as_one_contiguous_unit() -> None:
    builder = ContextBuilder("Policy", 8000, 256)
    first = build(builder, memory_candidates=(memory("memory-1"),))
    committed = facts(first)

    exchange = (
        ContextMessage(
            role=MessageRole.ASSISTANT,
            content="",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="exchange:assistant"),
            assistant_tool_calls=(CALL,),
        ),
        ContextMessage(
            role=MessageRole.TOOL,
            content="tool output",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.TOOL_RESULT, ref_id="invocation-1"),
            tool_call_id=CALL.call_id,
        ),
    )
    second = build(
        builder,
        call_id="model-2",
        manifest=base_manifest(*committed),
        memory_candidates=(memory("memory-1"),),
        protocol_exchange=exchange,
    )
    entries = visible(second)
    assistant_index = next(
        index for index, entry in enumerate(entries) if entry[1] == "exchange:assistant"
    )
    tool_index = next(index for index, entry in enumerate(entries) if entry[1] == "invocation-1")

    assert tool_index == assistant_index + 1
    assert facts(second)[: len(committed)] == committed
    assert [fact.source_ref for fact in facts(second)[len(committed) :]] == [
        "exchange:assistant",
        "invocation-1",
    ]


def test_late_low_order_hook_cannot_cross_accepted_high_order_hook() -> None:
    builder = ContextBuilder("Policy", 8000, 256)
    high = placement(
        SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="fragment-high"),
        order=5,
    )
    low = placement(
        SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="fragment-low"),
        order=1,
    )
    first = build(builder, source_rules=(high,), fragments=(fragment("fragment-high"),))
    committed = facts(first)

    # Both declare DYNAMIC_APPEND; a fresh plan would order the late hook first.
    second = build(
        builder,
        call_id="model-2",
        manifest=base_manifest(*committed),
        source_rules=(high, low),
        fragments=(fragment("fragment-low"), fragment("fragment-high")),
    )

    assert [fact.source_ref for fact in facts(second)] == ["fragment-high", "fragment-low"]
    dynamic = [entry[1] for entry in dynamic_visible(second)]
    assert dynamic.index("fragment-low") > dynamic.index("fragment-high")


def test_manifest_round_trip_preserves_timeline() -> None:
    builder = ContextBuilder("Policy", 8000, 256)
    snapshot = build(builder, memory_candidates=(memory("memory-1"),))
    manifest = snapshot.source_versions
    assert manifest is not None

    restored = ContextSourceManifest.from_dict(manifest.to_dict())

    assert restored == manifest
    assert restored.timeline_policy_version == CONTEXT_TIMELINE_POLICY_VERSION
    assert [fact.source_ref for fact in restored.accepted_facts] == ["memory-1"]


def test_run_start_snapshot_carries_no_timeline() -> None:
    builder = ContextBuilder("Policy", 8000, 256)
    snapshot = build(builder, memory_candidates=(memory("memory-1"),))
    empty = ContextSourceManifest(
        session_history_version="history-v1",
        journal_cursor=0,
        memory_scope_version="memory-v1",
        visible_tool_definitions_version="tools-v1",
        policy_template_version="policy-v1",
        run_budget_version="budget-v1",
        compaction_policy_version="compaction-v1",
    )
    snapshot = builder.build(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="task",
        user_ref="input",
        source_versions=empty,
        memory_candidates=(),
    )
    assert snapshot.source_versions is not None
    assert snapshot.source_versions.accepted_facts == ()
    assert "timeline_policy_version" not in snapshot.source_versions.to_dict()
    assert "timeline_policy_version" not in snapshot.build_metadata
