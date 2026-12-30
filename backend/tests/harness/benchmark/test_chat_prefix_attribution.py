"""Paired synthetic chat replay. Run pytest -s for aggregate-only per-call estimates."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.integration.test_context_append_timeline import base_manifest, facts, placement
from tests.harness.integration.test_core_v2_reasoning_flow import (
    _continuation,
    _final,
    _invoke,
    _proposal,
    _reasoning_model,
)
from tests.harness.support import make_context

from harness_core.context.builder import ContextBuilder
from harness_core.context.tokens import TokenEstimator
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    AssistantToolCall,
    ContextFragment,
    ContextMessage,
    ContextProviderResult,
    ContextSemanticType,
    InjectionPoint,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.reasoning import ReasoningMode
from harness_core.runtime.engine import AgentRuntime

ESTIMATOR = TokenEstimator.calibrated()
FRAGMENTS = (
    ContextFragment(
        source=SourceRef(kind=SourceKind.MEMORY, ref_id="memory:preference"),
        trust=TrustLabel.UNTRUSTED_DATA,
        content="【基本偏好】" + "偏好科幻。" * 32,
        source_version="1",
    ),
    ContextFragment(
        source=SourceRef(kind=SourceKind.MEMORY, ref_id="memory:note"),
        trust=TrustLabel.UNTRUSTED_DATA,
        content="【临时便签】请勿剧透。",
        source_version="1",
    ),
    ContextFragment(
        source=SourceRef(kind=SourceKind.MEMORY, ref_id="memory:fact"),
        trust=TrustLabel.UNTRUSTED_DATA,
        content="【长期记忆】" + "已看过的作品。" * 32,
        source_version="1",
    ),
    ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="grants"),
        trust=TrustLabel.AUTHORIZED_DATA,
        content="Active settings draft metadata " * 8,
        source_version="1",
    ),
)


def _history(turns):
    return tuple(
        ContextMessage(
            role=role,
            content=f"{i}: " + "背景资料。" * 40,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=f"history-{i}-{role.value}"),
            trust=TrustLabel.UNTRUSTED_DATA,
        )
        for i in range(turns)
        for role in (MessageRole.USER, MessageRole.ASSISTANT)
    )


def _exchange(i):
    call = AssistantToolCall(call_id=f"call-{i}", capability_id="anime")
    return (
        ContextMessage(
            role=MessageRole.ASSISTANT,
            content="",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=f"assistant-{i}"),
            assistant_tool_calls=(call,),
            continuation_ref=f"continuation-{i}",
        ),
        ContextMessage(
            role=MessageRole.TOOL,
            content=f"result-{i}",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.TOOL_RESULT, ref_id=f"invocation-{i}"),
            tool_call_id=call.call_id,
        ),
    )


def _snapshot(
    history,
    *,
    run=1,
    step=0,
    previous=None,
    fragments=FRAGMENTS,
    point=None,
    window=32000,
    reasoning=0,
):
    builder = ContextBuilder("Policy " * 100, window, 256, token_estimator=ESTIMATOR)
    rules = (
        ()
        if point is None
        else tuple(
            placement(f.source, point, order=i, semantic_type=ContextSemanticType.MEMORY)
            for i, f in enumerate(fragments)
            if f.source.kind is SourceKind.MEMORY
        )
    )
    return builder.build(
        execution_context=make_context(run_id=f"run-{run}"),
        model_call_id=f"model-{run}-{step}",
        user_text=f"question-{run}",
        user_ref=f"input-{run}",
        history=history,
        fragments=fragments,
        protocol_exchange=tuple(m for i in range(step) for m in _exchange(i)),
        source_rules=rules,
        source_versions=base_manifest(*(facts(previous) if previous else ())),
        previous_snapshot=previous,
        continuation_tokens={f"continuation-{i}": reasoning for i in range(step)}
        if reasoning
        else {},
    )


def _measure(case, snapshots, reasoning=0):
    """Conservative common whole-block prefix, excluding margin and request wrapper."""
    prior = ()
    readings = []
    for step, snapshot in enumerate(snapshots):
        blocks = tuple(
            (
                (b.role, b.content, b.assistant_tool_calls, b.tool_call_id, b.continuation_ref),
                b.token_estimate + (reasoning if b.continuation_ref else 0),
            )
            for b in snapshot.blocks
        )
        total = sum(cost for _, cost in blocks)
        base = total + ESTIMATOR.request_wrapper_tokens
        assert base + ESTIMATOR.margin(base) == snapshot.estimated_input_tokens
        hit = 0
        for before, after in zip(prior, blocks, strict=False):
            if before != after:
                break
            hit += after[1]
        readings.append((total, hit, total - hit))
        print(case, step, total, hit, total - hit)
        prior = blocks
    return readings


def test_runtime_preserves_memory_and_appends_late_grants():
    class Contributor:
        contributor_version = "1"

        def __init__(self, contributor_id, deliveries):
            self.contributor_id = contributor_id
            self.deliveries = iter(deliveries)

        async def contribute(self, request, context):
            return ContextProviderResult(fragments=next(self.deliveries))

    model = _reasoning_model(
        [
            _invoke([_proposal("call-1")], continuation=_continuation("call-1")),
            _invoke([_proposal("call-2", "历史")], continuation=_continuation("call-2")),
            _final("done", continuation=_continuation("call-3")),
        ]
    )
    harness = make_runtime(
        model=model,
        context_builder=ContextBuilder("Policy", 32000, 256, token_estimator=ESTIMATOR),
        context_provider=Contributor("memory-provider", [FRAGMENTS[:3]] * 3),
        context_contributors=(Contributor("settings-provider", [(), FRAGMENTS[3:], ()]),),
    )
    context = make_context(source_allowlist=frozenset({"memory", "context_provider"}))
    outcome = asyncio.run(harness.runtime.run(make_run_request(), context))
    assert outcome.final_answer is not None, outcome.result.safe_error_code
    assert len(outcome.model_requests) == 3
    refs = [[m.source.ref_id for m in request.messages] for request in outcome.model_requests]
    assert ["grants" in row for row in refs] == [False, True, False]
    for row in refs:
        assert [ref for ref in row if ref.startswith("memory:")] == [
            f.source.ref_id for f in FRAGMENTS[:3]
        ]
    assert refs[1].index("memory:fact") == refs[0].index("memory:fact")
    assert refs[2].index("memory:fact") == refs[0].index("memory:fact")


def test_chat_tool_append_vs_reordering_and_reasoning_cost():
    history = _history(8)
    baseline = []
    for case, reset, reasoning in (
        ("default", False, 0),
        ("reset", True, 0),
        ("thinking", False, 2048),
    ):
        calls = []
        for step in range(4):
            previous = calls[-1] if calls and not reset else None
            calls.append(_snapshot(history, step=step, previous=previous, reasoning=reasoning))
        readings = _measure(case, calls, reasoning)
        if case == "default":
            baseline = readings
            assert all(facts(call)[:4] == facts(calls[0]) for call in calls)
        else:
            for (_, _, miss), (_, _, original) in zip(readings[1:], baseline[1:], strict=True):
                if reset:
                    assert miss > original
                else:
                    assert miss - original == reasoning


def test_cross_run_placement_and_invalidation():
    # Rebuild each Run from its authorized transcript. No timeline is carried across Runs.
    history = _history(8)
    extended = history + (
        replace(
            history[0],
            content="question-1",
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="q"),
        ),
        replace(
            history[1],
            content="answer-1",
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="a"),
        ),
    )
    results = {}
    for point in (
        None,
        InjectionPoint.DYNAMIC_BEFORE_USER_INPUT,
        InjectionPoint.SEMI_STATIC_BEFORE_HISTORY,
    ):
        first = _snapshot(history, point=point)
        for changed in (False, True):
            fragments = FRAGMENTS if not changed else (FRAGMENTS[0], *FRAGMENTS[2:])
            second = _snapshot(extended, run=2, point=point, fragments=fragments)
            results[point, changed] = _measure(f"{point}-{changed}", (first, second))[-1][2]
            if changed:
                assert all(b.source.ref_id != "memory:note" for b in second.blocks)
        if point is not None:
            with pytest.raises(ContractValidationError, match="cannot re-insert"):
                _snapshot(
                    history,
                    step=1,
                    previous=first,
                    point=point,
                    fragments=(
                        *FRAGMENTS,
                        replace(
                            FRAGMENTS[0], source=SourceRef(kind=SourceKind.MEMORY, ref_id="late")
                        ),
                    ),
                )
    early = InjectionPoint.SEMI_STATIC_BEFORE_HISTORY
    assert results[early, False] < results[None, False]
    assert results[early, True] > results[None, True]


def test_history_degradation_and_compaction():
    history = _history(8)
    model = SimpleNamespace(
        capabilities=SimpleNamespace(
            reasoning=SimpleNamespace(
                requires_continuation_with_tools=True, continuation_protocol="synthetic"
            )
        )
    )
    degraded, warnings = AgentRuntime._degraded_history(
        SimpleNamespace(_model=model),
        SimpleNamespace(history=history),
        effective_mode=ReasoningMode.ENABLED,
        tool_definitions=(object(),),
        catalog={},
    )
    assert warnings == ("continuation_degraded",)
    first = _snapshot(history)
    unchanged = _measure("unchanged", (first, _snapshot(history, run=2)))[1][1]
    reduced = _snapshot(history, run=2, window=3000)
    assert reduced.truncation_actions
    for name, snapshot in (("degraded", _snapshot(degraded, run=2)), ("compressed", reduced)):
        assert _measure(name, (first, snapshot))[1][1] < unchanged
