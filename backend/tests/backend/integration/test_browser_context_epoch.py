from dataclasses import replace

import pytest
from tests.backend.integration.test_browser_agent_bangumi_tools import (
    ScriptedModel,
    _agent_config,
    _final_turn,
    fake_model_capabilities,
)
from tests.harness.context.test_cache_epoch_compaction import _turn_history
from tests.harness.support import make_context

from harness_core.contracts.context import ContextFragment, SourceKind, SourceRef
from otakuneko_backend.browser_agent import build_browser_agent


@pytest.mark.parametrize("enabled", [True, False])
def test_browser_epoch_policy(tmp_path, monkeypatch, enabled):
    monkeypatch.delenv("OTAKUNEKO_CACHE_EPOCH_ENABLED", raising=False)
    if not enabled:
        monkeypatch.setenv("OTAKUNEKO_CACHE_EPOCH_ENABLED", "0")
    model = ScriptedModel(
        provider_id="offline",
        model_id="fixture",
        capabilities=fake_model_capabilities(),
        turns=(_final_turn("unused"),),
    )
    app = build_browser_agent(_agent_config(tmp_path), model=model)
    assert app is not None
    try:
        base = app.sessions._runtime._context_builder
        turns = _turn_history(14)
        history = tuple(
            replace(m, content="实体 ID-123 禁止剧透 " + m.content * 6 + " 必须保留结局")
            if i % 2 == 0
            else m
            for i, m in enumerate(turns)
        )
        builder = replace(base, model_context_limit=5500, reserved_output_tokens=256)

        def render(count, policy=builder, messages=history, **kwargs):
            return policy.build(
                execution_context=make_context(run_id=f"run-{count}"),
                model_call_id=f"call-{count}",
                user_text="继续",
                user_ref="current",
                history=messages[: 2 * count],
                **kwargs,
            )

        roomy = render(14, replace(base, model_context_limit=100000, reserved_output_tokens=256))
        assert not roomy.truncation_actions
        assert history[0].content in [block.content for block in roomy.blocks]
        first = render(13)
        if not enabled:
            assert "cache_epoch" not in first.build_metadata.get("compaction", {})
            return
        following = render(14)
        for snapshot in (first, following):
            metadata = snapshot.build_metadata["compaction"]["cache_epoch"]
            assert metadata["policy_version"] == "epoch-collapse-v1"
            assert metadata["raw_tail_turns"] >= 1
            assert snapshot.estimated_input_tokens <= 5244
        assert first.blocks[1].content == following.blocks[1].content
        assert "ID-123" in first.blocks[1].content and "必须保留结局" in first.blocks[1].content
        assert history[-2].content in [block.content for block in following.blocks]
        changed = replace(history[0], content="已撤回")
        updated = render(14, messages=(changed, *history[1:]))
        assert first.blocks[1].content not in [block.content for block in updated.blocks]
        summary = replace(changed, source=SourceRef(kind=SourceKind.SESSION_SUMMARY, ref_id="s"))
        memory = replace(changed, source=SourceRef(kind=SourceKind.MEMORY, ref_id="m"))
        fragment = ContextFragment(
            source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="fragment"),
            trust=changed.trust,
            content="data",
            source_version="1",
        )
        for fallback in (
            render(14, memory_candidates=(memory,)),
            render(14, fragments=(fragment,)),
            render(14, replace(builder, required_history_refs=(history[0].source.ref_id,))),
            render(14, messages=(summary, *history[1:])),
        ):
            assert "cache_epoch" not in fallback.build_metadata.get("compaction", {})
    finally:
        app.close()
