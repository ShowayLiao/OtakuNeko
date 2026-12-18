"""Ctx-P5：ContextBuilder 确定性压缩阶梯（L1 Snip / L3 Collapse / 破坏性回退）。

契约 §11.2–§11.6 要求：非溢出 snapshot 的 hash 与字节形状不变（v6 不动）；新增
结构化动作只进入 ``Snapshot.build_metadata["compaction"]``，不进入模型输入 hash；
truncation_actions 既有字符串语义保留；被替代原文既可验证又不可见。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from tests.harness.support import make_context

from harness_core.context.builder import COMPACTION_REUSE_POLICY_VERSION, ContextBuilder
from harness_core.context.index import (
    COLLAPSE_MAX_EXCERPT_CHARS,
    COLLAPSE_POLICY_VERSION,
    SNIP_POLICY_VERSION,
    collapse_compressed_ref,
    collapse_content,
    collapse_entry,
    snip_compressed_ref,
    snip_placeholder,
)
from harness_core.contracts.context import (
    AssistantToolCall,
    ContextBlock,
    ContextFragment,
    ContextMessage,
    ContextSemanticType,
    ContextUpdatePolicy,
    ContextZone,
    InjectionPoint,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.context_index import ContextOriginalIndexEntry

_SNIP_LINE = re.compile(
    r"^\[context elided by snip-v1; original_ref=(?P<ref>[A-Za-z0-9][A-Za-z0-9._:-]*); "
    r"original_chars=(?P<chars>\d+); digest=(?P<digest>[0-9a-f]{64})\]$"
)
_COLLAPSE_LINE = re.compile(r"^\[context collapsed by collapse-v1; entries=(?P<entries>\d+)\]$")


@dataclass(frozen=True, slots=True)
class NoopCompactor:
    """Noop extractive compactor: deterministic L2 never shrinks, forcing the ladder."""

    policy_version: str = "noop-v1"

    def compact(self, content: str) -> str:
        return content


def _history(turns: int, chars: int) -> tuple[ContextMessage, ...]:
    messages: list[ContextMessage] = []
    for index in range(turns):
        messages.append(
            ContextMessage(
                role=MessageRole.USER,
                content=f"user turn {index} " + "u" * chars,
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=f"history-{index}:user"),
            )
        )
        messages.append(
            ContextMessage(
                role=MessageRole.ASSISTANT,
                content=f"assistant turn {index} " + "a" * chars,
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(
                    kind=SourceKind.SESSION_HISTORY, ref_id=f"history-{index}:assistant"
                ),
            )
        )
    return tuple(messages)


def _memory(count: int, chars: int) -> tuple[ContextMessage, ...]:
    return tuple(
        ContextMessage(
            role=MessageRole.USER,
            content=f"memory {index} " + "m" * chars,
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.MEMORY, ref_id=f"memory:{index}"),
        )
        for index in range(count)
    )


def _fragments(count: int, chars: int) -> tuple[ContextFragment, ...]:
    return tuple(
        ContextFragment(
            source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id=f"frag-{index}"),
            trust=TrustLabel.UNTRUSTED_DATA,
            content=f"fragment {index} " + "f" * chars,
            source_version="1",
        )
        for index in range(count)
    )


def _builder(limit: int) -> ContextBuilder:
    return ContextBuilder("Policy", limit, 256, compactor=NoopCompactor())


def _build(limit: int, **kwargs: Any) -> Any:
    return _builder(limit).build(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="继续当前任务",
        user_ref="user-input",
        **kwargs,
    )


def _compaction(snapshot: Any) -> Mapping[str, Any]:
    metadata = snapshot.build_metadata.get("compaction")
    assert isinstance(metadata, Mapping)
    return metadata


def _index_entries(snapshot: Any) -> list[Mapping[str, Any]]:
    index = _compaction(snapshot)["original_index"]
    assert isinstance(index, Mapping)
    entries = index["entries"]
    assert isinstance(entries, (list, tuple))
    return list(entries)


def _actions(metadata: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    actions = metadata["actions"]
    assert isinstance(actions, (list, tuple))
    return list(actions)


def _sniped_blocks(snapshot: Any) -> list[ContextBlock]:
    return [block for block in snapshot.blocks if block.content_version == SNIP_POLICY_VERSION]


def test_snip_replaces_memory_component_with_placeholder_and_index() -> None:
    snapshot = _build(1500, memory_candidates=_memory(1, 600))

    assert snapshot.truncation_actions == (f"{SNIP_POLICY_VERSION}:memory:0",)
    assert snapshot.excluded_refs == ()
    assert snapshot.warnings == ("lossy_context_compaction",)

    (block,) = _sniped_blocks(snapshot)
    original = "memory 0 " + "m" * 600
    assert block.source.kind is SourceKind.MEMORY
    assert block.source.ref_id == "memory:0"
    assert block.content == snip_placeholder("memory:0", original)
    match = _SNIP_LINE.fullmatch(block.content)
    assert match is not None
    assert match.group("ref") == "memory:0"
    assert match.group("chars") == str(len(original))
    assert match.group("digest") == hashlib.sha256(original.encode("utf-8")).hexdigest()
    assert "m" * 100 not in block.content

    metadata = _compaction(snapshot)
    assert metadata["policy_versions"] == {
        "extractive": "noop-v1",
        "snip": "snip-v1",
        "collapse": "collapse-v1",
    }
    assert metadata["prompt_floor_tokens"] == 679
    actions = _actions(metadata)
    snip_action = actions[-1]
    assert snip_action["level"] == "snip"
    assert tuple(snip_action["refs"]) == ("memory:0",)
    assert snip_action["chars_after"] < snip_action["chars_before"]
    (entry,) = _index_entries(snapshot)
    assert dict(entry) == {
        "schema_version": entry["schema_version"],
        "compressed_ref": "snip-v1:memory:0",
        "original_refs": ("memory:0",),
        "scope": {"session_id": "session-1", "run_id": "run-1"},
        "content_type": "memory",
        "strategy": "snip",
        "strategy_version": "snip-v1",
        "chain_depth": 0,
        "coverage": "component:memory:user",
        "original_char_count": len(original),
    }


def test_snip_history_keeps_protocol_identity_and_excludes_remainder() -> None:
    snapshot = _build(1600, history=_history(4, 400))

    assert set(snapshot.truncation_actions) == {
        f"{SNIP_POLICY_VERSION}:history-3:user",
        f"{SNIP_POLICY_VERSION}:history-3:assistant",
    }
    assert set(snapshot.excluded_refs) == {
        "history-2:user",
        "history-2:assistant",
        "history-1:user",
        "history-1:assistant",
        "history-0:user",
        "history-0:assistant",
    }
    sniped = _sniped_blocks(snapshot)
    assert {block.role for block in sniped} == {MessageRole.USER, MessageRole.ASSISTANT}
    for block in sniped:
        assert block.source.kind is SourceKind.SESSION_HISTORY
        assert block.content.startswith("[context elided by snip-v1; original_ref=")
        assert "u" * 300 not in block.content
        assert "a" * 300 not in block.content
    # 被 snip 的身份不再出现在 excluded 中；两者互斥。
    assert not (set(snapshot.excluded_refs) & {b.source.ref_id for b in sniped})
    entries = _index_entries(snapshot)
    assert {tuple(entry["original_refs"]) for entry in entries} == {
        ("history-3:user",),
        ("history-3:assistant",),
    }
    assert all(entry["chain_depth"] == 0 for entry in entries)
    assert all(entry["strategy"] == "snip" for entry in entries)
    # 每个源 ref 至多一次有损变换。
    refs = [ref for entry in entries for ref in entry["original_refs"]]
    assert len(refs) == len(set(refs))
    listed = [ref for action in snapshot.truncation_actions for ref in [action.split(":", 1)[1]]]
    assert len(listed) == len(set(listed))


def test_collapse_replaces_one_turn_with_single_deterministic_block() -> None:
    snapshot = _build(1400, history=_history(1, 400))

    assert snapshot.excluded_refs == ()
    assert len(snapshot.truncation_actions) == 1
    action = snapshot.truncation_actions[0]
    assert re.fullmatch(r"collapse-v1:collapse:[0-9a-f]{64}", action) is not None

    collapse_blocks = [
        block
        for block in snapshot.blocks
        if block.content.startswith("[context collapsed by collapse-v1;")
    ]
    (collapse,) = collapse_blocks
    assert collapse.source.kind is SourceKind.SESSION_HISTORY
    assert collapse.role is MessageRole.USER
    assert collapse.trust is TrustLabel.UNTRUSTED_DATA
    assert collapse.semantic_type is ContextSemanticType.SESSION_SUMMARY
    assert collapse.zone is ContextZone.SEMI_STATIC
    assert collapse.injection_point is InjectionPoint.SEMI_STATIC_BEFORE_HISTORY
    assert collapse.update_policy is ContextUpdatePolicy.SUPERSEDE
    header, *lines = collapse.content.split("\n")
    assert _COLLAPSE_LINE.fullmatch(header) is not None
    assert len(lines) == 2
    assert lines[0].startswith("- history-0:user role=user excerpt=")
    assert lines[1].startswith("- history-0:assistant role=assistant excerpt=")
    assert "u" * 300 not in collapse.content
    assert "a" * 300 not in collapse.content
    assert collapse.content == collapse_content(
        [
            ("history-0:user", "user", "user turn 0 " + "u" * 400),
            ("history-0:assistant", "assistant", "assistant turn 0 " + "a" * 400),
        ]
    )
    assert action == f"{COLLAPSE_POLICY_VERSION}:{collapse_compressed_ref(collapse.content)}"
    (current,) = [block for block in snapshot.blocks if block.source.ref_id == "user-input"]
    assert snapshot.blocks.index(collapse) < snapshot.blocks.index(current)
    assert snapshot.estimated_input_tokens <= 1400 - 256

    (entry,) = _index_entries(snapshot)
    assert entry["compressed_ref"] == collapse_compressed_ref(collapse.content)
    assert tuple(entry["original_refs"]) == ("history-0:user", "history-0:assistant")
    assert entry["content_type"] == "session_history"
    assert entry["strategy"] == "collapse"
    assert entry["strategy_version"] == "collapse-v1"
    assert entry["chain_depth"] == 1
    assert entry["coverage"] == "history:0"
    assert dict(entry["scope"]) == {"session_id": "session-1", "run_id": "run-1"}


def test_destructive_fallback_is_explicit_and_keeps_nothing_indexed() -> None:
    snapshot = _build(900, history=_history(12, 4000))

    assert snapshot.truncation_actions == ()
    assert len(snapshot.excluded_refs) == 24
    assert snapshot.warnings == ("context_sources_excluded",)
    assert "compaction" not in snapshot.build_metadata
    assert snapshot.estimated_input_tokens == 456
    # 破坏性回退后投影中不再残留历史块，也没有留下不可验证的"已索引"声明。
    assert all(block.source.kind is not SourceKind.SESSION_HISTORY for block in snapshot.blocks)
    assert snapshot.blocks[-1].content_version is None


def test_non_overflow_snapshot_keeps_p4_shape_and_no_compaction_channel() -> None:
    snapshot = _build(4096, history=_history(1, 100))
    again = _build(4096, history=_history(1, 100))

    assert snapshot.truncation_actions == ()
    assert snapshot.excluded_refs == ()
    assert snapshot.warnings == ()
    assert "compaction" not in snapshot.build_metadata
    assert {
        "token_estimation_method",
        "budget_assessment",
        "instruction_fingerprint",
    } <= set(snapshot.build_metadata)
    assert snapshot.estimated_input_tokens == 1091
    assert snapshot.snapshot_hash == again.snapshot_hash


def test_build_metadata_compaction_is_json_safe_and_carries_no_raw_text() -> None:
    snapshot = _build(1500, memory_candidates=_memory(1, 600))
    payload = snapshot.to_dict()
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)

    assert "m" * 100 not in serialized
    original = "memory 0 " + "m" * 600
    assert original not in serialized
    assert "snip-v1:memory:0" in serialized
    # 序列化后的元数据可直接进入 Snapshot DTO / Journal payload。
    compaction = payload["build_metadata"]["compaction"]
    assert isolation_action_count(compaction) == 1


def isolation_action_count(compaction: Any) -> int:
    actions = compaction["actions"]
    assert isinstance(actions, (list, tuple))
    return len(actions)


def test_evaluate_and_build_share_the_same_deterministic_plan() -> None:
    builder = _builder(1500)
    kwargs: dict[str, Any] = {"memory_candidates": _memory(1, 600)}
    assessment = builder.evaluate(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="继续当前任务",
        user_ref="user-input",
        **kwargs,
    )
    snapshot = builder.build(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="继续当前任务",
        user_ref="user-input",
        **kwargs,
    )

    assert assessment.deterministic_actions == snapshot.truncation_actions
    assert assessment.estimated_input_tokens == snapshot.estimated_input_tokens
    assert assessment.required_input_tokens <= assessment.estimated_input_tokens
    assert assessment.untrimmed_input_tokens >= assessment.estimated_input_tokens
    assert assessment.allowed_input_tokens == 1500 - 256


def test_snips_and_collapse_are_deterministic_across_builds() -> None:
    first = _build(1600, history=_history(4, 400))
    second = _build(1600, history=_history(4, 400))

    assert first.snapshot_hash == second.snapshot_hash
    assert first.truncation_actions == second.truncation_actions
    assert first.excluded_refs == second.excluded_refs
    assert first.build_metadata["compaction"] == second.build_metadata["compaction"]


def test_single_block_has_at_most_one_lossy_transform() -> None:
    snapshot = _build(1600, history=_history(4, 400))
    metadata = _compaction(snapshot)
    actions = _actions(metadata)
    transformed = [
        ref
        for action in actions
        if action["level"] in {"microcompact", "snip", "collapse"}
        for ref in action["refs"]
    ]
    assert len(transformed) == len(set(transformed))
    assert all(entry["chain_depth"] <= 1 for entry in _index_entries(snapshot))
    assert sum(action["level"] == "collapse" for action in actions) <= 1


def test_non_history_collapse_entry_merges_sorted_source_kinds() -> None:
    blocks = (
        ContextBlock(
            role=MessageRole.USER,
            content="history body",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="h:user"),
            token_estimate=3,
        ),
        ContextBlock(
            role=MessageRole.USER,
            content="memory body",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.MEMORY, ref_id="memory:1"),
            token_estimate=3,
        ),
        ContextBlock(
            role=MessageRole.USER,
            content="fragment body",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="frag:1"),
            token_estimate=3,
        ),
    )
    entry = collapse_entry(
        compressed_ref="collapse:abc",
        originals=blocks,
        coverage="history:1+memory:memory:1+fragments:frag:1",
        session_id="session-1",
        run_id="run-1",
    )
    assert entry.content_type == "context_provider.memory.session_history"
    assert entry.original_refs == ("h:user", "memory:1", "frag:1")
    assert entry.strategy == "collapse"
    assert entry.chain_depth == 1
    assert entry.original_char_count == sum(len(block.content) for block in blocks)
    restored = ContextOriginalIndexEntry.from_dict(entry.to_dict())
    assert restored == entry


def test_snip_and_collapse_helpers_are_deterministic_and_scale_aware() -> None:
    assert snip_compressed_ref("memory:1") == "snip-v1:memory:1"
    placeholder = snip_placeholder("memory:1", "original body")
    assert placeholder == snip_placeholder("memory:1", "original body")
    assert snip_placeholder("memory:1", "different") != placeholder
    assert "original_chars=13" in placeholder

    assert collapse_content([]) is None
    assert collapse_content([("r", "user", "abc")]) is None
    text = collapse_content([("h:user", "user", "alpha  beta\n gamma " + "z" * 400)])
    assert text is not None
    header, line = text.split("\n")
    assert _COLLAPSE_LINE.fullmatch(header) is not None
    assert line.startswith("- h:user role=user excerpt=")
    assert "alpha beta gamma" in line
    excerpt = json.loads(line.split("excerpt=", 1)[1])
    assert excerpt.endswith("…")
    assert len(excerpt) <= COLLAPSE_MAX_EXCERPT_CHARS
    assert collapse_content([("h:user", "user", "x" * 10_000)]) is not None
    assert re.fullmatch(r"collapse:[0-9a-f]{64}", collapse_compressed_ref(text)) is not None


def test_provider_fragment_snip_keeps_trust_and_expiry_identity() -> None:
    fragments = _fragments(1, 2000)
    snapshot = _build(1600, fragments=fragments)

    (block,) = _sniped_blocks(snapshot)
    assert block.source.kind is SourceKind.CONTEXT_PROVIDER
    assert block.source.ref_id == "frag-0"
    assert block.trust is TrustLabel.UNTRUSTED_DATA
    (entry,) = _index_entries(snapshot)
    assert entry["content_type"] == "context_provider"
    assert tuple(entry["original_refs"]) == ("frag-0",)
    assert entry["coverage"] == "component:context_provider:user"


def test_previous_snapshot_keeps_prior_snip_and_only_appends_new_work() -> None:
    first = _build(1600, history=_history(4, 400))
    prior = {block.source.ref_id: block.content for block in _sniped_blocks(first)}
    assert prior

    # R1.1-A：新轮在窗口中有位置后，旧投影仍可复用；窗口必须同时容纳新轮与
    # 旧压缩区间，不得用旧区间挤掉新轮。
    second = _build(3000, history=_history(5, 400), previous_snapshot=first)

    for ref, content in prior.items():
        block = next(b for b in second.blocks if b.source.ref_id == ref)
        assert block.content == content
    reused = _compaction(second)["reuse"]
    assert reused["policy_version"] == COMPACTION_REUSE_POLICY_VERSION
    assert reused["source_snapshot_id"] == first.snapshot_id
    assert reused["reused_intervals"] >= 1
    assert reused["reused_refs"] >= len(prior)
    assert reused["rewrote_existing"] == 0
    recorded = {ref for action in _actions(_compaction(second)) for ref in action["refs"]}
    assert not (recorded & set(prior))


def test_previous_snapshot_keeps_prior_collapse_instead_of_recollapsing() -> None:
    first = _build(1400, history=_history(1, 400))
    (action,) = first.truncation_actions
    assert action.startswith(f"{COLLAPSE_POLICY_VERSION}:")
    compressed_ref = action.split(":", 1)[1]

    second = _build(2800, history=_history(2, 400), previous_snapshot=first)

    assert any(block.source.ref_id == compressed_ref for block in second.blocks)
    assert action not in second.truncation_actions
    reused = _compaction(second)["reuse"]
    assert reused["reused_intervals"] >= 1
    assert reused["rewrote_existing"] == 0


def test_reuse_metrics_and_budget_basis_record_incremental_projection() -> None:
    first = _build(1500, memory_candidates=_memory(1, 600))
    (sniped,) = _sniped_blocks(first)
    original = "memory 0 " + "m" * 600
    assert sniped.content == snip_placeholder("memory:0", original)

    second = _build(1500, memory_candidates=_memory(2, 600), previous_snapshot=first)

    metadata = _compaction(second)
    reuse = metadata["reuse"]
    assert reuse["reused_refs"] == 1
    assert reuse["reused_intervals"] == 1
    assert reuse["fallback_reason"] is None
    assert reuse["rewrote_existing"] == 0
    assessment = second.build_metadata["budget_assessment"]
    for record in _actions(metadata):
        assert record["budget_basis"] == {
            "required_input_tokens": assessment["required_input_tokens"],
            "allowed_input_tokens": 1500 - 256,
            "reserved_output_tokens": 256,
        }
    assert "memory:0" not in {ref for action in _actions(metadata) for ref in action["refs"]}


def test_unverifiable_carried_projection_never_replaces_raw_sources() -> None:
    """Planted microcompact bytes do not reproduce from the fresh source."""

    base = _build(4096, history=_history(2, 100))
    huge_ref = next(b for b in base.blocks if b.source.ref_id == "history-1:user")
    poisoned = replace(
        base,
        blocks=tuple(
            replace(
                block,
                content="x" * 12000,
                token_estimate=5000,
                content_version=f"{NoopCompactor().policy_version}:microcompact",
            )
            if block is huge_ref
            else block
            for block in base.blocks
        ),
    )
    builder = ContextBuilder(
        "Policy", 4096, 256, required_history_refs=("history-1:user",), compactor=NoopCompactor()
    )
    kwargs: dict[str, Any] = {"history": _history(2, 100)}
    arguments: dict[str, Any] = {
        "execution_context": make_context(),
        "model_call_id": "model-1",
        "user_text": "继续当前任务",
        "user_ref": "user-input",
    }
    with_previous = builder.build(**arguments, previous_snapshot=poisoned, **kwargs)
    fresh = builder.build(**arguments, **kwargs)

    assert with_previous.blocks == fresh.blocks
    assert with_previous.snapshot_hash == fresh.snapshot_hash
    required = next(b for b in with_previous.blocks if b.source.ref_id == "history-1:user")
    assert required.content == "user turn 1 " + "u" * 100
    assert required.content_version is None
    assert "compaction" not in with_previous.build_metadata


def test_required_history_stays_raw_when_carrying_projection() -> None:
    first = _build(1600, history=_history(4, 400))
    assert _sniped_blocks(first)
    builder = ContextBuilder(
        "Policy", 3000, 256, required_history_refs=("history-2:user",), compactor=NoopCompactor()
    )
    second = builder.build(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="继续当前任务",
        user_ref="user-input",
        history=_history(4, 400),
        previous_snapshot=first,
    )

    required = next(b for b in second.blocks if b.source.ref_id == "history-2:user")
    assert required.content == "user turn 2 " + "u" * 400
    assert required.content_version is None
    assert "history-2:user" not in second.excluded_refs
    assert second.build_metadata["compaction"]["reuse"]["fallback_reason"] is None


def test_snapshot_without_predecessor_has_no_reuse_channel_and_is_stable() -> None:
    first = _build(1600, history=_history(4, 400))
    again = _build(1600, history=_history(4, 400), previous_snapshot=None)

    assert first.snapshot_hash == again.snapshot_hash
    assert "compaction" in first.build_metadata
    assert "reuse" not in first.build_metadata["compaction"]
    assert again.build_metadata["compaction"] == first.build_metadata["compaction"]


def test_evaluate_matches_build_when_carrying_previous_projection() -> None:
    first = _build(1600, history=_history(4, 400))
    builder = _builder(1600)
    kwargs: dict[str, Any] = {
        "history": _history(5, 400),
        "previous_snapshot": first,
    }
    arguments: dict[str, Any] = {
        "execution_context": make_context(),
        "model_call_id": "model-1",
        "user_text": "继续当前任务",
        "user_ref": "user-input",
    }

    assessment = builder.evaluate(**arguments, **kwargs)
    snapshot = builder.build(**arguments, **kwargs)

    stored = snapshot.build_metadata["budget_assessment"]
    assert json.loads(json.dumps(assessment.to_dict())) == json.loads(json.dumps(dict(stored)))
    assert assessment.deterministic_actions == snapshot.truncation_actions
    assert assessment.estimated_input_tokens == snapshot.estimated_input_tokens


def test_carry_hop_keeps_compressed_bytes_and_next_call_recomputes() -> None:
    """第一跳复用上一投影的压缩字节；下一次调用必须按当前内容重算。"""

    arguments: dict[str, Any] = {
        "execution_context": make_context(),
        "model_call_id": "model-1",
        "user_text": "继续当前任务",
        "user_ref": "user-input",
    }
    builder = _builder(1500)
    history = _history(10, 400)
    first = builder.build(**arguments, history=history)
    assert any(block.content_version is not None for block in first.blocks)

    hop = builder.build(**arguments, history=history, previous_snapshot=first)
    reuse = _compaction(hop)["reuse"]
    assert reuse["fallback_reason"] is None
    assert reuse["reused_intervals"] > 0
    assert reuse["rewrote_existing"] == 0
    previous_compressed = {
        block.source.ref_id: block.content
        for block in first.blocks
        if block.content_version is not None
    }
    hop_compressed = {
        block.source.ref_id: block.content
        for block in hop.blocks
        if block.content_version is not None
    }
    for ref, content in previous_compressed.items():
        assert hop_compressed.get(ref) == content

    recomputed = builder.build(**arguments, history=history, previous_snapshot=hop)
    assert "reuse" not in (recomputed.build_metadata.get("compaction") or {})
    assert recomputed.blocks == hop.blocks
    assert recomputed.snapshot_hash == hop.snapshot_hash


def test_required_reference_and_current_input_stay_raw_despite_carry() -> None:
    """必需引用与当前输入永不由 carried 投影替代，即使上一投影已压缩它们。"""

    arguments: dict[str, Any] = {
        "execution_context": make_context(),
        "model_call_id": "model-1",
        "user_text": "继续当前任务",
        "user_ref": "user-input",
    }
    history = _history(12, 400)
    first = ContextBuilder("Policy", 1500, 256).build(**arguments, history=history)
    carried_refs = {
        block.source.ref_id for block in first.blocks if block.content_version is not None
    }
    assert carried_refs

    required = tuple(sorted(carried_refs))
    second = ContextBuilder("Policy", 2200, 256, required_history_refs=required).build(
        **arguments, history=history, previous_snapshot=first
    )

    by_ref = {block.source.ref_id: block for block in second.blocks}
    for ref in carried_refs:
        block = by_ref[ref]
        assert block.content_version is None
        assert "[context elided" not in block.content
    assert by_ref["user-input"].content == "继续当前任务"
    reuse = _compaction(second)["reuse"]
    assert reuse["rewrote_existing"] == 0


def test_tool_protocol_group_is_reused_instead_of_recompacted() -> None:
    from harness_core.context.compaction import DeterministicCompactor

    tool_call = AssistantToolCall(call_id="call-1", capability_id="search")
    exchange = (
        ContextMessage(
            role=MessageRole.ASSISTANT,
            content="",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.MODEL_OUTPUT, ref_id="response-1"),
            assistant_tool_calls=(tool_call,),
            continuation_ref="cont-1",
        ),
        ContextMessage(
            role=MessageRole.TOOL,
            content="result " * 200,
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.TOOL_RESULT, ref_id="invocation-1"),
            tool_call_id="call-1",
        ),
    )
    arguments: dict[str, Any] = {
        "execution_context": make_context(),
        "model_call_id": "model-1",
        "user_text": "继续当前任务",
        "user_ref": "user-input",
        "protocol_exchange": exchange,
    }
    builder = ContextBuilder("Policy", 1400, 128, compactor=DeterministicCompactor())
    first = builder.build(**arguments)
    assert first.truncation_actions == ("extractive-v1:invocation-1",)

    second = builder.build(**arguments, previous_snapshot=first)

    assert second.truncation_actions == ()
    reuse = _compaction(second)["reuse"]
    assert reuse["reused_intervals"] >= 1
    assert reuse["rewrote_existing"] == 0
    assert reuse["fallback_reason"] is None
    roles = [block.role for block in second.blocks if block.source.kind is SourceKind.TOOL_RESULT]
    assert roles == [MessageRole.TOOL]
    tool_block = next(
        block for block in second.blocks if block.source.kind is SourceKind.TOOL_RESULT
    )
    assert tool_block.tool_call_id == "call-1"
    assert tool_block.content == next(
        block.content for block in first.blocks if block.source.kind is SourceKind.TOOL_RESULT
    )


def test_window_growth_keeps_hop_prefix_and_recompute_matches_fresh() -> None:
    """LONG-02：窗口逐次增长、输入持续增长；跳步保持已压缩前缀，重算步等于
    无前序的确定性输出。窗口增长允许恢复 raw 信息，但不得由 carried 提供证据。"""

    snapshots: list[tuple[int, int, Any]] = []
    previous: Any = None
    for step in range(2, 11):
        # R1.1-A：窗口增长快于历史增长时，旧压缩前缀仍应保持；当新轮优先占满窗口而
        # 无法复用旧前缀时，本轮输出必须与无前序的确定性构建完全一致。
        window = 1500 + (step - 2) * 1500
        snapshot = _build(window, history=_history(step, 400), previous_snapshot=previous)
        snapshots.append((window, step, snapshot))
        previous = snapshot

    hops = 0
    for earlier, (window, step, later) in zip(snapshots, snapshots[1:], strict=False):
        metadata = later.build_metadata.get("compaction")
        reuse = (metadata.get("reuse") if isinstance(metadata, Mapping) else None) or None
        if reuse is not None and reuse["reused_intervals"] > 0:
            hops += 1
            assert reuse["fallback_reason"] is None
            earlier_compressed = {
                (block.source.kind, block.source.ref_id): block
                for block in earlier[2].blocks
                if block.content_version is not None
            }
            later_by_key = {
                (block.source.kind, block.source.ref_id): block for block in later.blocks
            }
            for key, block in earlier_compressed.items():
                assert later_by_key.get(key) == block
        else:
            fresh = _build(window, history=_history(step, 400))
            assert later.blocks == fresh.blocks
    assert hops > 0


def test_window_shrink_recompacts_carried_interval_and_counts_rewrites() -> None:
    """窗口收缩时 carried 区间被重新压缩或移除，必须计入 rewrote_existing。"""

    arguments: dict[str, Any] = {
        "execution_context": make_context(),
        "model_call_id": "model-1",
        "user_text": "继续当前任务",
        "user_ref": "user-input",
    }
    history = _history(12, 400)
    first = ContextBuilder("Policy", 1500, 256).build(**arguments, history=history)
    rewritten_refs = {
        block.source.ref_id for block in first.blocks if block.content_version is not None
    }
    assert rewritten_refs

    second = ContextBuilder("Policy", 1200, 256).build(
        **arguments, history=history, previous_snapshot=first
    )

    assert second.estimated_input_tokens <= 1200 - 256
    reuse = _compaction(second)["reuse"]
    assert reuse["fallback_reason"] is None
    assert reuse["rewrote_existing"] > 0


def test_continuous_growth_with_real_previous_snapshot_keeps_newest_turn() -> None:
    """R1.1-A：每轮把第 n−1 轮实际快照传给第 n 轮；最新一轮必须与对照同样可见。

    候选不得用已缩短的旧轮占据预算而把本轮新增历史排除；最新 user/assistant 引用
    在候选中的表示不得比同窗口无前序对照更差。
    """

    previous = None
    for turns in range(2, 11):
        history = _history(turns, 400)
        fresh = _build(1500, history=history)
        candidate = _build(1500, history=history, previous_snapshot=previous)
        latest = {f"history-{turns - 1}:user", f"history-{turns - 1}:assistant"}
        fresh_by = {block.source.ref_id: block for block in fresh.blocks}
        candidate_by = {block.source.ref_id: block for block in candidate.blocks}
        for ref in latest:
            assert ref in candidate_by, f"turn {turns}: newest reference {ref} was dropped"
            assert fresh_by[ref].content_version == candidate_by[ref].content_version, (
                f"turn {turns}: {ref} representation is worse than the fresh build"
            )
        previous = candidate


def test_continuous_growth_key_fact_stays_raw_when_window_allows() -> None:
    """R1.1-A：窗口足以容纳本轮原文时，携带旧投影不得让最新关键事实退化为占位符。"""

    history = _history(3, 400)
    fresh = _build(6000, history=history)
    second = _build(6000, history=history, previous_snapshot=fresh)
    user_text = "user turn 2 " + "u" * 400
    assistant_text = "assistant turn 2 " + "a" * 400

    for snapshot in (fresh, second):
        contents = {block.content for block in snapshot.blocks}
        assert user_text in contents
        assert assistant_text in contents
        by_ref = {block.source.ref_id: block for block in snapshot.blocks}
        assert by_ref["history-2:user"].content_version is None
        assert by_ref["history-2:assistant"].content_version is None
