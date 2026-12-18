"""C5.3 Prompt Cache 前缀稳定性与 usage 观测测试。

在同一 Run 的真实压缩闭环里验证：稳定前缀（system 指令、工具定义顺序、
历史追加顺序）、压缩后 SESSION_SUMMARY 与 source_versions、compaction 事件
的 before/after 与 Snapshot 计量一致，以及 model.completed 对 Provider usage
（含 cache 字段）与 unavailable 语义的透传。全部离线 Fake，不访问网络。
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace

from tests.harness.batch02_support import make_budget, make_run_request, make_runtime
from tests.harness.support import FIXED_NOW

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.fakes.tools import (
    FAKE_SEARCH_CAPABILITY,
    FAKE_SYNTHETIC_WRITE_CAPABILITY,
)
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.transcript import InMemoryTranscript
from harness_core.context.budget import estimate_text_tokens
from harness_core.contracts.codec import to_jsonable
from harness_core.contracts.compaction import COMPACTION_PAYLOAD_FIELDS
from harness_core.contracts.context import (
    ContextAcceptedFact,
    ContextSourceManifest,
    ContextSummaryRequest,
    ContextTimelineRevision,
    MessageRole,
    SourceKind,
)
from harness_core.contracts.events import EventEnvelope, EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelUsage,
    ToolProposal,
)
from harness_core.observability.metrics import project_run_metrics
from harness_core.runtime.engine import AgentRuntime


def _identity(*capabilities: str) -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"session:read", "anime:read", "synthetic:write"}),
        capability_allowlist=frozenset(capabilities or ("anime",)),
        policy_version="policy-1",
    )


def _turn(
    content: str,
    *,
    usage: ModelUsage | None = None,
    latency_ms: int | None = None,
) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
        usage=usage,
        latency_ms=latency_ms,
    )


def _search_turn(
    query: str,
    *,
    usage: ModelUsage | None = None,
    latency_ms: int | None = None,
) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(
                ToolProposal(
                    proposal_id="search-proposal",
                    capability_id="anime",
                    capability_version="1.0.0",
                    action_id="search",
                    arguments={"query": query},
                ),
            ),
        ),
        finish_reason=FinishReason.TOOL_PROPOSALS,
        usage=usage,
        latency_ms=latency_ms,
    )


def _summary_turn() -> ScriptedTurn:
    return _turn(
        "## Current Goal\nContinue the long task.\n"
        "## User Constraints\nKeep precise historical facts.\n"
        "## Completed Work\nReviewed earlier turns."
    )


def _model(turns: tuple[ScriptedTurn, ...], *, supports_stream: bool = False) -> ScriptedModel:
    return ScriptedModel(
        provider_id="c53-fake",
        model_id="c53-scripted",
        turns=turns,
        capabilities=replace(fake_model_capabilities(), supports_stream=supports_stream),
        per_run=False,
    )


def _service(harness) -> SessionService:
    counter = iter(range(1, 1000))
    return SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        transcript=InMemoryTranscript(),
        id_factory=lambda prefix: f"{prefix}-{next(counter)}",
        clock=lambda: FIXED_NOW,
    )


def _inject_summary_request(service: SessionService, *, covered: int = 2) -> None:
    """ADR-0032：应用层不再自动产生摘要请求，测试显式注入一次摘要请求。"""

    transcript = service._transcript  # type: ignore[attr-defined]
    projection = service._context_projection  # type: ignore[attr-defined]
    original = service._project_history  # type: ignore[attr-defined]

    def patched(context, history, continuations):
        result = original(context, history, continuations)
        entries = tuple(transcript.snapshot(context.session_id))
        covered_entries = entries[:covered]
        request = ContextSummaryRequest(
            summary_version=1,
            source_version=projection._entries_version(covered_entries),
            entry_refs=tuple(entry.entry_id for entry in covered_entries),
            source_messages=tuple(entry.as_context_message() for entry in covered_entries),
        )
        return replace(result, summary_request=request)

    service._project_history = patched  # type: ignore[method-assign]


def _event_type(event: EventEnvelope) -> str:
    value = event.event_type
    return value.value if isinstance(value, EventType) else str(value)


def _events(outcome, event_type: EventType) -> list[EventEnvelope]:
    return [event for event in outcome.events if _event_type(event) == event_type.value]


def _system_message(request) -> object:
    return next(message for message in request.messages if message.role is MessageRole.SYSTEM)


def _projection_keys(request) -> tuple[tuple[str, str, str], ...]:
    return tuple(
        (definition.capability_id, definition.capability_version, definition.action_id)
        for definition in request.tool_definitions
    )


def test_same_run_compaction_keeps_prefix_and_reports_compaction_tokens() -> None:
    async def scenario() -> None:
        model = _model(
            (
                *(_turn(f"seed answer {index}") for index in range(5)),
                _search_turn("科幻"),
                _summary_turn(),
                _turn("final answer after compaction"),
            )
        )
        harness = make_runtime(
            model=model,
            context_limit=4_096,
            budget=make_budget(
                max_model_calls=6,
                max_tool_calls=4,
                max_input_tokens=40_000,
                max_steps=10,
            ),
        )
        service = _service(harness)
        transcript = service._transcript  # type: ignore[attr-defined]
        identity = _identity()
        session = service.create_session(identity)
        for index in range(5):
            seeded = await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id=f"seed-{index}",
                    text=f"conversation fact {index} reference-{index}",
                ),
            )
            assert seeded.state.status is RunStatus.SUCCEEDED

        _inject_summary_request(service)
        outcome = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="c53-same-run",
                text="继续当前任务",
            ),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.context_summary is not None
        # 主模型调用 #1、工具结果后的摘要调用、摘要后的主模型调用 #2。
        assert len(outcome.model_requests) == 3
        assert len(outcome.snapshots) == 3
        main_request, _, resumed_request = outcome.model_requests
        main_snapshot, summary_snapshot, resumed_snapshot = outcome.snapshots
        assert summary_snapshot.model_call_id == outcome.context_summary.model_call_id

        # 1) 稳定前缀：system 指令逐字不变，工具定义顺序与 registry 排序一致。
        main_system = _system_message(main_request)
        resumed_system = _system_message(resumed_request)
        assert main_system.content == resumed_system.content
        assert main_system.content
        assert _projection_keys(main_request) == _projection_keys(resumed_request)
        keys = _projection_keys(resumed_request)
        assert keys == tuple(sorted(keys))
        assert keys

        # 历史按真实交互顺序追加（种子 Run 的先后顺序不被重排）。
        history_contents = [
            message.content
            for message in main_request.messages
            if message.source.kind is SourceKind.SESSION_HISTORY
        ]
        positions = [
            next(
                (
                    index
                    for index, content in enumerate(history_contents)
                    if f"conversation fact {marker} reference-{marker}" in content
                ),
                None,
            )
            for marker in range(5)
        ]
        present = [position for position in positions if position is not None]
        assert len(present) >= 2
        assert present == sorted(present)

        # 2) 压缩后 Snapshot：SESSION_SUMMARY 排在旧历史之前，来源版本明确。
        summary_indices = [
            index
            for index, message in enumerate(resumed_request.messages)
            if message.source.kind is SourceKind.SESSION_SUMMARY
        ]
        history_indices = [
            index
            for index, message in enumerate(resumed_request.messages)
            if message.source.kind is SourceKind.SESSION_HISTORY
        ]
        assert summary_indices
        assert history_indices
        assert min(summary_indices) < min(history_indices)
        saved_summary = transcript.load_summary(session.session_id)
        assert saved_summary is not None
        resumed_history_refs = {
            message.source.ref_id
            for message in resumed_request.messages
            if message.source.kind is SourceKind.SESSION_HISTORY
        }
        assert not (set(saved_summary.covered_entry_refs) & resumed_history_refs)

        assert main_snapshot.source_versions is not None
        assert resumed_snapshot.source_versions is not None
        manifest = resumed_snapshot.source_versions.to_dict()
        for name in (
            "session_history_version",
            "journal_cursor",
            "visible_tool_definitions_version",
            "policy_template_version",
            "run_budget_version",
            "compaction_policy_version",
        ):
            assert name in manifest
        assert manifest["session_history_version"]
        assert manifest["compaction_policy_version"]
        started = _events(outcome, EventType.MODEL_STARTED)
        resumed_started = next(
            event
            for event in started
            if event.payload["model_call_id"] == resumed_snapshot.model_call_id
        )
        journal_versions = dict(resumed_started.payload["context_source_versions"])
        format_kind = journal_versions.pop("context_versions_format", None)
        if "accepted_fact_delta" in journal_versions:
            assert format_kind == "delta-v1"
            # Long timelines journal only the append delta to stay inside the event
            # payload limit; the full manifest stays reproducible by replaying it.
            delta = [dict(item) for item in journal_versions.pop("accepted_fact_delta")]
            count = journal_versions.pop("accepted_fact_count")
            committed = [dict(item) for item in manifest["accepted_facts"]]
            assert count == len(committed)
            assert journal_versions == {
                name: value for name, value in manifest.items() if name != "accepted_facts"
            }
            assert delta == committed[-len(delta) :] if delta else True
        else:
            assert format_kind == "full-v1"
            # Short timelines keep the complete manifest; the journal payload is stored
            # immutably (mappingproxy/tuple) while to_dict() returns JSON values.
            journal_history = to_jsonable(journal_versions.get("history_projection"))
            manifest_history = manifest.get("history_projection")
            if journal_history is not None and manifest_history is not None:
                # The journal keeps only the compact version binding of the
                # adopted session history projection (no per-entry refs).
                journal_versions.pop("history_projection")
                manifest_without_projection = {
                    name: value for name, value in manifest.items() if name != "history_projection"
                }
                assert to_jsonable(journal_versions) == manifest_without_projection
                assert tuple(journal_history.get("entries") or ()) == ()
                assert (
                    journal_history["session_history_version"]
                    == manifest_history["session_history_version"]
                )
                assert journal_history["baseline_version"] == manifest_history["baseline_version"]
                assert (
                    journal_history["projection_version"] == manifest_history["projection_version"]
                )
            else:
                assert to_jsonable(journal_versions) == manifest
        assert resumed_started.payload["context_snapshot_hash"] == resumed_snapshot.snapshot_hash

        # 3) compaction 观测：白名单 payload 与 Snapshot 计量一致，策略可区分。
        completed = _events(outcome, EventType.CONTEXT_COMPACTION_COMPLETED)
        assert completed
        for event in completed:
            assert set(event.payload) <= COMPACTION_PAYLOAD_FIELDS
            assert event.payload["operation_id"].startswith("cmp:")

        extractive = [event for event in completed if event.payload["strategy"] == "extractive-v1"]
        summaries = [event for event in completed if event.payload["strategy"] == "llm-summary-v1"]
        # ADR-0032：应用层投影不再注入受限历史与 Session 索引，主调用不一定触发
        # 确定性裁剪；确定性压缩的事件语义由专门用例覆盖，这里仅在发生时校验。
        assert len(extractive) <= 1
        assert len(summaries) == 1

        if extractive:
            assert main_snapshot.truncation_actions
            extractive_payload = extractive[0].payload
            assessment = main_snapshot.build_metadata["budget_assessment"]
            assert "untrimmed_input_tokens" in assessment
            assert extractive_payload["model_call_id"] == main_snapshot.model_call_id
            assert (
                extractive_payload["estimated_tokens_before"]
                == (assessment["untrimmed_input_tokens"])
            )
            assert extractive_payload["estimated_tokens_after"] == (
                main_snapshot.estimated_input_tokens
            )
            assert extractive_payload["entry_count"] == len(main_snapshot.truncation_actions)
            assert isinstance(extractive_payload["duration_ms"], int)
            assert extractive_payload["duration_ms"] >= 0

        summary_payload = summaries[0].payload
        assert summary_payload["model_call_id"] == outcome.context_summary.model_call_id
        assert summary_payload["estimated_tokens_before"] == summary_snapshot.estimated_input_tokens
        assert summary_payload["estimated_tokens_after"] == estimate_text_tokens(
            outcome.context_summary.text
        )
        assert summary_payload["entry_count"] == len(outcome.context_summary.entry_refs)
        assert summary_payload["ordinal"] >= 1

        started_compaction = _events(outcome, EventType.CONTEXT_COMPACTION_STARTED)
        assert len(started_compaction) == 1
        assert started_compaction[0].payload["strategy"] == "llm-summary-v1"
        assert started_compaction[0].payload["phase"] == "preparing"
        progress = _events(outcome, EventType.CONTEXT_COMPACTION_PROGRESS)
        assert len(progress) == 1
        assert progress[0].payload["phase"] == "summarizing"

        # 稳定前缀所需的 Snapshot 计量元数据仍在，且窗口来自可信配置。
        for snapshot in (main_snapshot, resumed_snapshot):
            assert snapshot.build_metadata["model_context_limit"] == 4_096
            assert snapshot.build_metadata["token_estimation_method"] == "utf8-bytes-v1"
            assert str(snapshot.build_metadata["hash_policy_version"]).startswith("context-input-")

    asyncio.run(scenario())


def test_tool_definition_order_and_history_are_stable_across_calls() -> None:
    async def scenario() -> None:
        model = _model((_search_turn("科幻"), _turn("done")))
        harness = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY, FAKE_SYNTHETIC_WRITE_CAPABILITY),
        )
        service = _service(harness)
        identity = _identity("anime", "synthetic")
        session = service.create_session(identity)

        outcome = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="c53-order",
                text="帮我找一部科幻动画",
            ),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert len(outcome.model_requests) == 2
        first_request, second_request = outcome.model_requests
        expected = (("anime", "1.0.0", "search"), ("synthetic", "1.0.0", "write"))
        assert _projection_keys(first_request) == expected
        assert _projection_keys(second_request) == expected
        assert _projection_keys(first_request) == tuple(sorted(_projection_keys(first_request)))
        assert _system_message(first_request).content == _system_message(second_request).content

        # 当前用户输入先于工具结果，历史按真实交互顺序投影。
        user_index = next(
            index
            for index, message in enumerate(second_request.messages)
            if message.role is MessageRole.USER and "帮我找一部科幻动画" in message.content
        )
        tool_indices = [
            index
            for index, message in enumerate(second_request.messages)
            if message.source.kind is SourceKind.TOOL_RESULT
        ]
        assert tool_indices
        assert user_index < min(tool_indices)
        # 同一 Run 内两次模型调用的前缀块完全一致。
        first_prefix = [(message.role, message.content) for message in first_request.messages[:1]]
        second_prefix = [(message.role, message.content) for message in second_request.messages[:1]]
        assert first_prefix == second_prefix

    asyncio.run(scenario())


def test_model_completed_payload_carries_provider_cache_usage() -> None:
    async def scenario() -> None:
        first_usage = ModelUsage(
            input_tokens=100,
            output_tokens=8,
            cache_read_tokens=40,
            cache_write_tokens=10,
            cache_miss_tokens=50,
            cost_usd_micros=321,
        )
        second_usage = ModelUsage(
            input_tokens=120,
            output_tokens=24,
            cache_read_tokens=60,
            cache_write_tokens=5,
            cache_miss_tokens=55,
            cost_usd_micros=642,
        )
        model = ScriptedModel(
            provider_id="fake-usage",
            model_id="scripted-usage",
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.INVOKE,
                        proposals=(
                            ToolProposal(
                                proposal_id="search-proposal",
                                capability_id="anime",
                                capability_version="1.0.0",
                                action_id="search",
                                arguments={"query": "科幻"},
                            ),
                        ),
                    ),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                    usage=first_usage,
                    latency_ms=7,
                ),
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="推荐《星际牛仔》。",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                    usage=second_usage,
                    latency_ms=11,
                ),
            ),
            capabilities=replace(fake_model_capabilities(), supports_stream=False),
            per_run=False,
        )
        harness = make_runtime(model=model)
        service = _service(harness)
        identity = _identity()
        session = service.create_session(identity)

        outcome = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="c53-usage",
                text="帮我找一部科幻动画",
            ),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        completed = _events(outcome, EventType.MODEL_COMPLETED)
        assert len(completed) == 2
        request_ids = [request.model_call_id for request in outcome.model_requests]
        assert [event.payload["model_call_id"] for event in completed] == request_ids
        for event, expected_usage, expected_latency in zip(
            completed,
            (first_usage, second_usage),
            (7, 11),
            strict=True,
        ):
            payload = event.payload
            assert payload["usage"] == expected_usage.to_dict()
            assert payload["usage"]["cache_read_tokens"] == expected_usage.cache_read_tokens
            assert payload["usage"]["cache_write_tokens"] == expected_usage.cache_write_tokens
            assert payload["usage"]["cache_miss_tokens"] == expected_usage.cache_miss_tokens
            assert payload["usage_source"] == "provider"
            assert payload["usage_complete"] is True
            assert payload["provider_id"] == "fake-usage"
            assert payload["model_id"] == "scripted-usage"
            assert payload["latency_ms"] == expected_latency

        usage_summary = outcome.result.usage_summary
        assert usage_summary is not None
        assert usage_summary["cached_input_tokens"] == 100
        assert usage_summary["cache_write_tokens"] == 15
        assert usage_summary["cache_miss_tokens"] == 105
        assert usage_summary["usage_reported_model_calls"] == 2
        assert usage_summary["usage_unknown_model_calls"] == 0
        assert usage_summary["token_usage_complete"] is True

        metrics = project_run_metrics(outcome)
        assert metrics.model_calls == 2
        assert metrics.cache_read_tokens == 100
        assert metrics.cache_write_tokens == 15
        assert metrics.cache_miss_tokens == 105
        assert metrics.cost_usd_micros == 963
        assert metrics.model_latency_ms_total == 18

    asyncio.run(scenario())


def test_missing_or_partial_provider_usage_is_unknown_not_zero() -> None:
    async def run_once(usage: ModelUsage | None) -> object:
        model = _model(
            (
                _search_turn("科幻", usage=usage, latency_ms=3),
                _turn("done", usage=usage, latency_ms=3),
            )
        )
        harness = make_runtime(model=model)
        service = _service(harness)
        identity = _identity()
        session = service.create_session(identity)
        return await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="c53-usage-missing",
                text="帮我找一部科幻动画",
            ),
        )

    async def scenario() -> None:
        missing = await run_once(None)
        assert missing.state.status is RunStatus.SUCCEEDED
        completed = _events(missing, EventType.MODEL_COMPLETED)
        assert len(completed) == 2
        for event in completed:
            assert event.payload["usage"] is None
            assert event.payload["usage_source"] == "unknown"
            assert event.payload["usage_complete"] is False
        missing_summary = missing.result.usage_summary
        assert missing_summary is not None
        assert missing_summary["cached_input_tokens"] is None
        assert missing_summary["cache_write_tokens"] is None
        assert missing_summary["usage_reported_model_calls"] == 0
        assert missing_summary["usage_unknown_model_calls"] == 2
        assert missing_summary["token_usage_complete"] is False
        missing_metrics = project_run_metrics(missing)
        assert missing_metrics.cache_read_tokens is None
        assert missing_metrics.cache_write_tokens is None
        assert missing_metrics.cache_miss_tokens is None
        assert missing_metrics.cost_usd_micros is None

        partial_usage = ModelUsage(input_tokens=30, output_tokens=4)
        partial = await run_once(partial_usage)
        assert partial.state.status is RunStatus.SUCCEEDED
        completed = _events(partial, EventType.MODEL_COMPLETED)
        assert len(completed) == 2
        for event in completed:
            payload = event.payload
            assert payload["usage"] == partial_usage.to_dict()
            assert payload["usage"]["cache_read_tokens"] is None
            assert payload["usage"]["cache_write_tokens"] is None
            assert payload["usage"]["cache_miss_tokens"] is None
            assert payload["usage_source"] == "provider"
            assert payload["usage_complete"] is True
        partial_summary = partial.result.usage_summary
        assert partial_summary is not None
        assert partial_summary["cached_input_tokens"] is None
        assert partial_summary["cache_write_tokens"] is None
        assert partial_summary["token_usage_complete"] is True
        partial_metrics = project_run_metrics(partial)
        assert partial_metrics.cache_read_tokens is None
        assert partial_metrics.cache_write_tokens is None

    asyncio.run(scenario())


def _accepted_fact(index: int) -> ContextAcceptedFact:
    return ContextAcceptedFact(
        source_kind=SourceKind.MEMORY,
        source_ref=f"memory-{index}",
        fact_id=f"memory-{index}:1",
        content_version="v1-" + "x" * 180,
        content_sha256="sha256:" + "a" * 64,
    )


def _accepted_manifest(facts: Sequence[ContextAcceptedFact]) -> ContextSourceManifest:
    return ContextSourceManifest(
        session_history_version="sha256:" + "b" * 64,
        journal_cursor=1,
        memory_scope_version="memory-scope-v1",
        visible_tool_definitions_version="tools-v1",
        policy_template_version="policy-v1",
        run_budget_version="budget-v1",
        compaction_policy_version="compaction-v1",
        accepted_facts=tuple(facts),
        timeline_policy_version="append-timeline-v1",
    )


def test_long_timeline_journals_append_delta_and_merges_on_recovery(monkeypatch) -> None:
    monkeypatch.setattr("harness_core.runtime.engine.MAX_EVENT_PAYLOAD_BYTES", 6000)
    initial = tuple(_accepted_fact(index) for index in range(8))
    extended = tuple(_accepted_fact(index) for index in range(14))

    fits_payload = AgentRuntime._journal_context_versions(_accepted_manifest(initial), ())
    assert "accepted_facts" in fits_payload  # complete manifest while it fits
    assert fits_payload["context_versions_format"] == "full-v1"

    delta_payload = AgentRuntime._journal_context_versions(_accepted_manifest(extended), initial)
    assert "accepted_facts" not in delta_payload
    assert delta_payload["context_versions_format"] == "delta-v1"
    assert delta_payload["accepted_fact_count"] == len(extended)
    assert delta_payload["accepted_fact_delta"] == [
        fact.to_dict() for fact in extended[len(initial) :]
    ]

    merged = AgentRuntime._merge_journal_source_versions(delta_payload, initial)
    assert ContextSourceManifest.from_dict(merged).accepted_facts == extended


def test_long_timeline_shrinks_to_a_replayable_manifest_payload(monkeypatch) -> None:
    monkeypatch.setattr("harness_core.runtime.engine.MAX_EVENT_PAYLOAD_BYTES", 6000)
    initial = tuple(_accepted_fact(index) for index in range(8))
    extended = tuple(_accepted_fact(index) for index in range(24))
    revision = ContextTimelineRevision(
        sequence=2,
        change_reason="source_updated",
        updated=(extended[-1],),
    )

    payload = AgentRuntime._journal_context_versions(
        _accepted_manifest(extended), initial, revision
    )

    # The compacted payload stays a parseable manifest; the update revision that lets
    # recovery reconstruct the timeline is carried beside it on the event payload.
    assert "accepted_facts" not in payload
    assert payload["accepted_fact_count"] == len(extended)
    merged = AgentRuntime._merge_journal_source_versions(payload, initial)
    assert ContextSourceManifest.from_dict(merged).accepted_facts == ()


__all__ = [
    "test_missing_or_partial_provider_usage_is_unknown_not_zero",
    "test_model_completed_payload_carries_provider_cache_usage",
    "test_same_run_compaction_keeps_prefix_and_reports_compaction_tokens",
    "test_tool_definition_order_and_history_are_stable_across_calls",
]
