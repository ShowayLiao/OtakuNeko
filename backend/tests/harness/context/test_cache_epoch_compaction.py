"""Cache-aware deterministic history epochs and proactive tool-body compaction."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.harness.support import make_context

from harness_core.context.builder import CACHE_EPOCH_POLICY_VERSION, ContextBuilder
from harness_core.contracts.context import (
    ContextBlock,
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.tools import ToolStatus
from harness_core.events.observations import Observation

_FILLER = "背景档案：记忆编辑技术会重写个体对过去的归属感，因此身份更像持续被确认的过程。"


def _turn_history(count: int) -> tuple[ContextMessage, ...]:
    messages: list[ContextMessage] = []
    for index in range(count):
        user = f"第{index + 1}轮背景：{_FILLER * 3} 请只回复收到。"
        messages.append(
            ContextMessage(
                role=MessageRole.USER,
                content=user,
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=f"entry-{index}:user"),
            )
        )
        messages.append(
            ContextMessage(
                role=MessageRole.ASSISTANT,
                content=f"收到-{index + 1:02d}",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(
                    kind=SourceKind.SESSION_HISTORY, ref_id=f"entry-{index}:assistant"
                ),
            )
        )
    return tuple(messages)


def _build(builder: ContextBuilder, history: tuple[ContextMessage, ...], user: str) -> Any:
    return builder.build(
        execution_context=make_context(),
        model_call_id="model-epoch",
        user_text=user,
        user_ref="current-input",
        history=history,
    )


def _prefix_length(previous: tuple[ContextBlock, ...], current: tuple[ContextBlock, ...]) -> int:
    length = 0
    for old, new in zip(previous, current, strict=False):
        if (old.role, old.content) != (new.role, new.content):
            break
        length += 1
    return length


def test_cache_epoch_rejects_invalid_configuration() -> None:
    with pytest.raises(ValueError, match="cache_epoch_turns"):
        ContextBuilder("Policy", 4096, 256, cache_epoch_turns=1)
    with pytest.raises(ValueError, match="cache_epoch_turns"):
        ContextBuilder("Policy", 4096, 256, cache_epoch_turns=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="tool_microcompact_threshold_chars"):
        ContextBuilder("Policy", 4096, 256, tool_microcompact_threshold_chars=1)


def test_cache_epoch_preserves_summary_prefix_and_beats_sliding_window() -> None:
    limit, reserved, epoch = 4096, 256, 4
    history = _turn_history(24)
    legacy = ContextBuilder("Policy", limit, reserved)
    cached = ContextBuilder("Policy", limit, reserved, cache_epoch_turns=epoch)
    legacy_snapshots = []
    epoch_snapshots = []
    for ended in range(1, 25):
        user = f"第{ended + 1}轮背景：{_FILLER * 3} 请只回复收到。"
        consumed = history[: 2 * ended]
        legacy_snapshots.append(_build(legacy, consumed, user))
        epoch_snapshots.append(_build(cached, consumed, user))
    legacy_prefixes = [
        _prefix_length(a.blocks, b.blocks)
        for a, b in zip(legacy_snapshots, legacy_snapshots[1:], strict=False)
    ]
    epoch_prefixes = [
        _prefix_length(a.blocks, b.blocks)
        for a, b in zip(epoch_snapshots, epoch_snapshots[1:], strict=False)
    ]
    # The legacy recent-turn window slides at message index 1 once the budget is
    # full, so only the static system block survives as a shared prefix.
    assert 1 in legacy_prefixes
    assert all(a.estimated_input_tokens + reserved <= limit for a in legacy_snapshots)
    assert all(a.estimated_input_tokens + reserved <= limit for a in epoch_snapshots)
    # The epoch policy first compacts only after the untrimmed history no longer
    # fits; afterwards every transition keeps at least the previous summary
    # prefix (system + already materialized epoch summaries) byte-identical.
    first_epoch = next(
        index
        for index, snapshot in enumerate(epoch_snapshots)
        if snapshot.build_metadata.get("compaction", {}).get("cache_epoch") is not None
    )
    assert first_epoch > 0
    for index in range(first_epoch, len(epoch_snapshots) - 1):
        metadata = epoch_snapshots[index].build_metadata["compaction"]["cache_epoch"]
        assert metadata["policy_version"] == CACHE_EPOCH_POLICY_VERSION
        if index > first_epoch:
            # Every transition after the first collapse keeps the static system
            # block plus at least the older frozen epoch summaries; only the
            # boundary summary/tail after that stable prefix may be rewritten.
            following = epoch_snapshots[index + 1].build_metadata["compaction"]["cache_epoch"]
            shared_summaries = min(metadata["epochs_collapsed"], following["epochs_collapsed"])
            assert epoch_prefixes[index] >= 1 + shared_summaries
            assert epoch_prefixes[index] > 1
    assert max(epoch_prefixes) >= 5
    final = epoch_snapshots[-1]
    metadata = final.build_metadata["compaction"]
    assert metadata["cache_epoch"]["turns_per_epoch"] == epoch
    assert metadata["cache_epoch"]["epochs_collapsed"] >= 1
    summarized_turns = metadata["cache_epoch"]["summarized_turns"]
    if metadata["cache_epoch"]["tail_provisional"]:
        assert summarized_turns == 24
    else:
        assert summarized_turns == metadata["cache_epoch"]["epochs_collapsed"] * epoch
    assert summarized_turns + metadata["cache_epoch"]["raw_tail_turns"] == 24
    assert "lossy_context_compaction" in final.warnings
    actions = metadata["actions"]
    assert any(
        action["level"] == "collapse" and action["policy_version"] == CACHE_EPOCH_POLICY_VERSION
        for action in actions
    )
    entries = metadata["original_index"]["entries"]
    assert entries and all(entry["strategy"] == "collapse" for entry in entries)
    # The raw original turns remain immutable inputs; index coverage is auditable.
    assert history[0].content.startswith("第1轮背景")
    assert metadata["cache_epoch"]["raw_tail_turns"] == 0


def test_cache_epoch_does_not_trigger_when_untrimmed_history_fits() -> None:
    builder = ContextBuilder("Policy", 32768, 256, cache_epoch_turns=4)
    history = _turn_history(8)
    snapshot = _build(builder, history, "当前问题")
    assert "compaction" not in snapshot.build_metadata
    assert not snapshot.truncation_actions
    raw = [block for block in snapshot.blocks if block.source.kind is SourceKind.SESSION_HISTORY]
    assert len(raw) == 16


def _tool_payload() -> str:
    return json.dumps(
        {"items": [{"id": index, "title": "t" * 200} for index in range(40)]},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def test_proactive_tool_threshold_shrinks_large_results_before_budget_pressure() -> None:
    original = _tool_payload()
    observation = Observation(
        invocation_id="invocation-large",
        capability_id="library_query",
        action_id="search",
        status=ToolStatus.SUCCEEDED,
        content=original,
    )
    plain = ContextBuilder("Policy", 60000, 256)
    baseline = plain.build(
        execution_context=make_context(),
        model_call_id="model-plain",
        user_text="继续",
        user_ref="input",
        observations=(observation,),
    )
    baseline_block = next(b for b in baseline.blocks if b.source.ref_id == "invocation-large")
    assert baseline_block.content_version is None
    assert len(baseline_block.content) > len(original)
    assert not baseline.truncation_actions
    governed = ContextBuilder("Policy", 60000, 256, tool_microcompact_threshold_chars=512)
    compacted = governed.build(
        execution_context=make_context(),
        model_call_id="model-governed",
        user_text="继续",
        user_ref="input",
        observations=(observation,),
    )
    result = next(b for b in compacted.blocks if b.source.ref_id == "invocation-large")
    assert result.content_version == "extractive-v1:microcompact"
    assert len(result.content) < len(baseline_block.content)
    assert "more items omitted" in result.content
    assert compacted.estimated_input_tokens < baseline.estimated_input_tokens
    assert compacted.truncation_actions and "lossy_context_compaction" in compacted.warnings
    assert observation.content == original
    metadata = compacted.build_metadata["compaction"]
    assert any(
        action["level"] == "microcompact" and list(action["refs"]) == ["invocation-large"]
        for action in metadata["actions"]
    )


def test_small_tool_results_stay_raw_under_proactive_threshold() -> None:
    observation = Observation(
        invocation_id="invocation-small",
        capability_id="library_query",
        action_id="search",
        status=ToolStatus.SUCCEEDED,
        content='{"ok":true}',
    )
    builder = ContextBuilder("Policy", 60000, 256, tool_microcompact_threshold_chars=512)
    snapshot = builder.build(
        execution_context=make_context(),
        model_call_id="model-small",
        user_text="继续",
        user_ref="input",
        observations=(observation,),
    )
    result = next(b for b in snapshot.blocks if b.source.ref_id == "invocation-small")
    assert result.content_version is None
    assert not snapshot.truncation_actions
    assert "compaction" not in snapshot.build_metadata
