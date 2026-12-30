"""Synthetic paired projections. No provider cache hits or model answers are assumed."""

from dataclasses import replace
from os.path import commonprefix

from tests.harness.context.test_cache_epoch_compaction import (
    _tool_payload,
    _turn_history,
)
from tests.harness.support import make_context

from harness_core.context.builder import ContextBuilder
from harness_core.context.tokens import TokenEstimator
from harness_core.contracts.tools import ToolStatus
from harness_core.events.observations import Observation


def test_browser_epoch_paired_projection():
    estimator = TokenEstimator.calibrated()
    baseline = ContextBuilder("Policy", 6000, 256, token_estimator=estimator)
    history = tuple(
        replace(item, content=f"ID-{i} 禁止剧透 " + item.content * 4)
        for i, item in enumerate(_turn_history(24))
    )
    tool = Observation(
        invocation_id="large",
        capability_id="library_query",
        action_id="search",
        status=ToolStatus.SUCCEEDED,
        content=_tool_payload(),
    )
    for name, builder in (
        ("baseline", baseline),
        ("epoch", replace(baseline, cache_epoch_turns=4, preserve_epoch_context=True)),
        ("micro", replace(baseline, tool_microcompact_threshold_chars=512)),
    ):
        previous = ""
        shared = total = missed = correct = epochs = 0
        for n in range(1, 25):
            snapshot = builder.build(
                execution_context=make_context(run_id=f"run-{n}"),
                model_call_id=f"call-{n}",
                history=history[: 2 * n],
                user_text="继续",
                user_ref="current",
                observations=(tool,),
            )
            epochs += int("cache_epoch" in snapshot.build_metadata.get("compaction", {}))
            text = "".join(f"{b.role.value}\n{b.content}\n" for b in snapshot.blocks)
            prefix = commonprefix([previous, text])
            shared += estimator.count(prefix)
            total += estimator.count(text)
            missed += estimator.count(text[len(prefix) :])
            correct += int("ID-0 禁止剧透" in text and history[2 * n - 2].content in text)
            previous = text
            assert snapshot.estimated_input_tokens <= 5744
            assert tool.content == _tool_payload()
        print(name, "prefix/input/suffix/probes/epochs", shared, total, missed, correct, epochs)
        if name == "epoch":
            assert epochs > 0
            assert correct == 24
