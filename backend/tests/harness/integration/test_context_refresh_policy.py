"""CCO-P5/CCO-R1：Memory 来源始终重读，并在发送前重新校验权限/有效期。

验收要点：
- 来源即使给出 ``valid_until`` 也不能证明“未被写入”；R1 取消跨调用复用，每次
  模型调用都重新读取，更正/删除/过期在无 TTL 过期补丁时也能被看到。
- 同一来源同一事实同一版本同一内容保持位置；版本变化把纠正内容追加到新位置。
- 不同来源（不同 memory_id / 不同工具调用）即使正文相同也不能按文本去重。
- 失效/删除/遗忘的来源不出现在后续请求与折叠块中；MemoryReader 与已注册
  贡献路径继续互斥。
- 时间线更新/删除必须留下可重放的 revision，恢复时按 revision 重放。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.context import FakeContextProvider
from harness_adapters.fakes.models import FakeModelA, FakeModelB
from harness_application.profiles import ProfileRegistry
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.codec import MAX_EVENT_PAYLOAD_BYTES, ContractValidationError
from harness_core.contracts.context import (
    CONTEXT_JOURNAL_FORMAT_FULL,
    CONTEXT_JOURNAL_FORMAT_KEY,
    CONTEXT_JOURNAL_FORMAT_REVISION,
    ContextBlock,
    ContextFragment,
    ContextMessage,
    ContextSnapshot,
    ContextTimelineRevision,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.memory import (
    MemoryQuery,
    MemoryQueryResult,
    MemoryRecord,
    MemoryStatus,
)
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_core.contracts.tools import ToolStatus
from harness_core.events.observations import Observation

_FIXTURE = Path(__file__).parents[1] / "fixtures/contracts/vertical_slice.json"


def _record(**overrides: Any) -> MemoryRecord:
    data = json.loads(_FIXTURE.read_text(encoding="utf-8"))["memory_record"]
    return replace(MemoryRecord.from_dict(data), **overrides)


def _future(minutes: int = 30) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _past(minutes: int = 5) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


class _TrackedMemory:
    """可编排的 MemoryReader：按次序返回记录集合，并统计实际查询次数。"""

    def __init__(self, batches: Sequence[Sequence[MemoryRecord]]) -> None:
        self._batches = tuple(tuple(items) for items in batches)
        self.calls = 0

    async def query(self, request: MemoryQuery, context: ExecutionContext) -> MemoryQueryResult:
        self.calls += 1
        batch = self._batches[min(self.calls - 1, len(self._batches) - 1)]
        active = tuple(record for record in batch if record.status is MemoryStatus.ACTIVE)
        source_refs: list[str] = []
        for record in active:
            for ref in record.source_refs:
                if ref not in source_refs:
                    source_refs.append(ref)
        return MemoryQueryResult(
            records=active,
            source_refs=tuple(source_refs),
            query_strategy="tracked-memory",
            retrieval_policy_version="tracked-memory-v1",
        )


class _CountingMemory:
    def __init__(self, records: Sequence[MemoryRecord] = ()) -> None:
        self._inner = _TrackedMemory((tuple(records),))
        self.calls = 0

    async def query(self, request: MemoryQuery, context: ExecutionContext) -> MemoryQueryResult:
        self.calls += 1
        return await self._inner.query(request, context)


def _memory_text(request_or_snapshot: Any) -> str:
    return "".join(block.content for block in request_or_snapshot.blocks)


def _blocks(ref_id: str, snapshot: Any) -> list[Any]:
    return [
        block
        for block in snapshot.blocks
        if block.source.kind is SourceKind.MEMORY and block.source.ref_id == ref_id
    ]


def test_memory_read_is_never_reused_even_when_the_source_proves_validity() -> None:
    record = _record(content="偏好：科幻题材。", valid_until=_future())
    memory = _TrackedMemory(((record,),))
    model = FakeModelA()
    harness = make_runtime(model=model, memory_reader=memory)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    assert len(model.requests) == 2
    # A future ``valid_until`` proves the record is still valid, not that the source
    # has not been written since the last completion: always re-read (CCO-R1 01).
    assert memory.calls == 2
    first, second = outcome.snapshots
    first_index = next(
        index for index, block in enumerate(first.blocks) if block.source.ref_id == record.memory_id
    )
    second_index = next(
        index
        for index, block in enumerate(second.blocks)
        if block.source.ref_id == record.memory_id
    )
    assert second_index == first_index
    assert "memory_query_reused" not in second.warnings
    assert record.content in "".join(message.content for message in model.requests[1].messages)


def test_memory_write_after_the_first_call_is_visible_despite_a_future_validity() -> None:
    first = _record(content="偏好：科幻题材。", version=1, valid_until=_future())
    corrected = _record(content="偏好：奇幻题材。", version=2, valid_until=_future())
    memory = _TrackedMemory(((first,), (corrected,)))
    model = FakeModelA()
    harness = make_runtime(model=model, memory_reader=memory)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    assert memory.calls == 2
    # The TTL did not expire, but the source changed: only a re-read observes it.
    assert corrected.content in memory_symbols(model.requests[1])
    assert first.content not in memory_symbols(model.requests[1])
    assert "memory_source_updated" in outcome.snapshots[1].warnings


def _journals(outcome: Any) -> list[dict[str, Any]]:
    return [
        event.payload
        for event in outcome.events
        if event.event_type == EventType.MODEL_STARTED.value
    ]


def test_memory_update_journals_a_replayable_timeline_revision() -> None:
    first = _record(content="偏好：科幻题材。", version=1)
    corrected = _record(content="偏好：奇幻题材。", version=2)
    memory = _TrackedMemory(((first,), (corrected,)))
    harness = make_runtime(model=FakeModelA(), memory_reader=memory)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    first_journal, second_journal = _journals(outcome)
    assert first_journal["context_timeline_revision"]["sequence"] == 1
    assert first_journal["context_timeline_revision"]["change_reason"] == "source_updated"
    assert second_journal["context_timeline_revision"]["sequence"] == 2
    assert second_journal["context_timeline_revision"]["change_reason"] == "source_updated"
    assert second_journal["context_timeline_revision"]["updated"][0]["content_version"].startswith(
        "sha256:"
    )
    assert second_journal["context_source_versions"]["accepted_facts"][0][
        "content_version"
    ].startswith("sha256:")


def test_removed_memory_source_journals_an_explicit_removal_revision() -> None:
    record = _record(content="偏好：科幻题材。")
    memory = _TrackedMemory(((record,), ()))
    harness = make_runtime(model=FakeModelA(), memory_reader=memory)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    second_journal = _journals(outcome)[1]
    revision = second_journal["context_timeline_revision"]
    assert second_journal["context_timeline_revision_count"] == 2
    assert revision["sequence"] == 2
    assert revision["change_reason"] in {"source_removed", "source_updated_and_removed"}
    assert revision["removed"][0]["source_ref"] == record.memory_id
    assert revision["removed"][0]["reason"] == "source_removed"


class _RestoreStub:
    """Minimal restart session: real Journal events, no in-memory Run state."""

    def __init__(self, events: Any) -> None:
        self.events = tuple(events)
        self.history: tuple[object, ...] = ()
        self.loop = SimpleNamespace(
            context_summary_model_call_id=None,
            context_summary_status="not_requested",
        )
        self.session_order_version = ""
        self.baseline_tool_definitions_version: str | None = None
        self.baseline_context_version: str | None = None
        self.baseline_fragment_versions: dict[str, str] = {}
        self.accepted_context_facts = ()
        self.context_timeline = ()


def _restore(harness: Any, events: Any) -> _RestoreStub:
    session = _RestoreStub(events)
    harness.runtime._restore_context_baseline(session)
    return session


def test_restore_replays_real_journaled_memory_update() -> None:
    first = _record(content="audit-v1", version=1)
    corrected = _record(content="audit-v2", version=2)
    harness = make_runtime(
        model=FakeModelA(), memory_reader=_TrackedMemory(((first,), (corrected,)))
    )
    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    session = _restore(harness, outcome.events)
    committed = outcome.snapshots[-1].source_versions
    assert session.accepted_context_facts == committed.accepted_facts
    assert [revision.sequence for revision in session.context_timeline] == [1, 2]
    memory_facts = [
        fact for fact in session.accepted_context_facts if fact.source_kind is SourceKind.MEMORY
    ]
    assert [fact.source_ref for fact in memory_facts] == [corrected.memory_id]


def test_restore_replays_real_journaled_memory_removal() -> None:
    record = _record(content="audit-v1")
    harness = make_runtime(model=FakeModelA(), memory_reader=_TrackedMemory(((record,), ())))
    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    session = _restore(harness, outcome.events)
    committed = outcome.snapshots[-1].source_versions
    assert session.accepted_context_facts == committed.accepted_facts
    assert not any(fact.source_kind is SourceKind.MEMORY for fact in session.accepted_context_facts)
    removal = next(revision for revision in session.context_timeline if revision.removed)
    assert removal.removed[0].source_ref == record.memory_id


def test_memory_is_reread_when_the_source_provides_no_validity_proof() -> None:
    record = _record(content="偏好：科幻题材。", valid_until=None)
    memory = _TrackedMemory(((record,),))
    model = FakeModelA()
    harness = make_runtime(model=model, memory_reader=memory)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    assert len(model.requests) == 2
    assert memory.calls == 2


def test_memory_version_change_updates_in_place_and_reports_the_reason() -> None:
    first = _record(content="偏好：科幻题材。", version=1, updated_at="2026-12-01T00:00:00Z")
    second = _record(content="偏好：奇幻题材。", version=2, updated_at="2026-12-02T00:00:00Z")
    memory = _TrackedMemory(((first,), (second,)))
    model = FakeModelA()
    harness = make_runtime(model=model, memory_reader=memory)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    assert memory.calls == 2
    first_snapshot, second_snapshot = outcome.snapshots
    prior = next(
        block
        for block in first_snapshot.blocks
        if block.source.kind is SourceKind.MEMORY and first.content in block.content
    )
    prior_index = first_snapshot.blocks.index(prior)
    corrected = next(
        block
        for block in second_snapshot.blocks
        if block.source.kind is SourceKind.MEMORY and second.content in block.content
    )
    # CCO-P2 accepted-fact contract: the same fact identity updates in place, so the
    # previous interval never moves and the corrected content replaces it once.
    assert second_snapshot.blocks[prior_index].content == corrected.content
    assert "memory_source_updated" in second_snapshot.warnings
    assert second.content in memory_symbols(model.requests[1])


def memory_symbols(request: Any) -> str:
    return "".join(message.content for message in request.messages)


def test_same_text_from_different_memory_sources_is_not_deduplicated() -> None:
    shared = "共同文本：用户喜欢科幻。"
    left = _record(memory_id="m-1", content=shared)
    right = _record(memory_id="m-2", content=shared, source_refs=("source-2",))
    memory = _TrackedMemory(((left, right),))
    model = FakeModelB()
    harness = make_runtime(model=model, memory_reader=memory)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    snapshot = outcome.snapshots[0]
    memory_blocks = [block for block in snapshot.blocks if block.source.kind is SourceKind.MEMORY]
    assert {block.source.ref_id for block in memory_blocks} == {"m-1", "m-2"}
    assert len(memory_blocks) == 2


def test_identical_tool_results_from_distinct_invocations_are_not_deduplicated() -> None:
    shared = "相同的工具结果正文。"
    observations = tuple(
        Observation(
            invocation_id=f"inv-{index}",
            capability_id="anime",
            action_id="search",
            status=ToolStatus.SUCCEEDED,
            content=shared,
        )
        for index in (1, 2)
    )
    builder = ContextBuilder("Policy", 6000, 256)
    snapshot = builder.build(
        execution_context=make_context(),
        model_call_id="model-1",
        user_text="继续当前任务",
        user_ref="input-1",
        observations=observations,
    )

    tool_blocks = [
        block for block in snapshot.blocks if block.source.kind is SourceKind.TOOL_RESULT
    ]
    assert {block.source.ref_id for block in tool_blocks} == {"inv-1", "inv-2"}
    assert len(tool_blocks) == 2


def _provider_profile() -> Profile:
    return Profile(
        profile_id="personal",
        version="1.0",
        input_schema={"type": "string"},
        output_schema={"type": "string"},
        system_instruction="Personal baseline instruction.",
        context_policy=ProfileContextPolicy(
            source_allowlist=frozenset({"session", "memory", "context_provider"}),
            include_session_history=True,
            max_history_messages=4,
        ),
        required_capabilities=frozenset({"anime"}),
        capability_allowlist=frozenset({"anime"}),
    )


def test_reader_and_contributor_paths_remain_mutually_exclusive() -> None:
    fragment = ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="provider:fact"),
        trust=TrustLabel.UNTRUSTED_DATA,
        content="provider fact: likes mecha",
        source_version="v1",
    )
    provider = FakeContextProvider(fragments=(fragment,))
    memory = _CountingMemory((_record(),))
    registry = ProfileRegistry()
    profile = _provider_profile()
    registry.register(profile)
    model = FakeModelB()
    harness = make_runtime(
        model=model,
        memory_reader=memory,
        context_provider=provider,
        profile_registry=registry,
    )
    context = make_context(profile_id="personal", profile_version="1.0")

    outcome = asyncio.run(harness.runtime.run(make_run_request(), context))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    assert memory.calls == 0
    assert len(provider.requests) == len(model.requests) == 1
    assert "provider fact: likes mecha" in "".join(
        message.content for message in model.requests[0].messages
    )


def test_removed_memory_source_is_absent_from_the_next_request() -> None:
    record = _record(content="偏好：科幻题材。")
    memory = _TrackedMemory(((record,), ()))
    model = FakeModelA()
    harness = make_runtime(model=model, memory_reader=memory)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    assert memory.calls == 2
    first, second = outcome.snapshots
    assert _blocks(record.memory_id, first)
    assert not _blocks(record.memory_id, second)
    assert "memory_source_removed" in second.warnings
    assert record.content not in "".join(message.content for message in model.requests[1].messages)
    manifest = second.source_versions
    assert manifest is not None
    assert record.memory_id not in dict(manifest.fragment_versions)


def test_expired_memory_is_dropped_before_any_request() -> None:
    record = _record(content="即将过期的偏好。", valid_until=_past())
    memory = _TrackedMemory(((record,),))
    model = FakeModelB()
    harness = make_runtime(model=model, memory_reader=memory)

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    assert memory.calls == 1
    snapshot = outcome.snapshots[0]
    assert not [block for block in snapshot.blocks if block.source.kind is SourceKind.MEMORY]
    assert "memory_source_expired" in snapshot.warnings
    assert record.content not in "".join(message.content for message in model.requests[0].messages)


def test_removed_fragment_is_not_retained_by_a_carried_collapse() -> None:
    def history(count: int, chars: int) -> tuple[ContextMessage, ...]:
        messages: list[ContextMessage] = []
        for index in range(count):
            messages.append(
                ContextMessage(
                    role=MessageRole.USER,
                    content=f"user turn {index} " + "u" * chars,
                    trust=TrustLabel.UNTRUSTED_DATA,
                    source=SourceRef(
                        kind=SourceKind.SESSION_HISTORY, ref_id=f"history-{index}:user"
                    ),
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

    collapsed_ref = "collapse:" + "a" * 64
    previous = ContextSnapshot(
        snapshot_id="snapshot-previous",
        snapshot_hash="sha256:" + "a" * 64,
        run_id="run-1",
        model_call_id="model-previous",
        blocks=(
            ContextBlock(
                role=MessageRole.USER,
                content="[context collapsed by collapse-v1; entries=3]",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=collapsed_ref),
                token_estimate=8,
            ),
        ),
        projected_tool_definitions=(),
        estimated_input_tokens=900,
        reserved_output_tokens=256,
        build_metadata={
            "compaction": {
                "original_index": {
                    "schema_version": "1.0",
                    "entries": [
                        {
                            "strategy": "collapse",
                            "compressed_ref": collapsed_ref,
                            "original_refs": [
                                "history-0:user",
                                "history-0:assistant",
                                "secret:fact",
                            ],
                        }
                    ],
                }
            }
        },
    )

    builder = ContextBuilder("Policy", 1400, 256)
    snapshot = builder.build(
        execution_context=make_context(),
        model_call_id="model-2",
        user_text="继续当前任务",
        user_ref="user-input",
        history=history(1, 400),
        previous_snapshot=previous,
    )

    rendered = "".join(block.content for block in snapshot.blocks)
    assert "SECRET" not in rendered
    assert not any(block.source.ref_id == "secret:fact" for block in snapshot.blocks)
    compaction = snapshot.build_metadata.get("compaction")
    if isinstance(compaction, Mapping):
        index = compaction.get("original_index", {})
        entries = index.get("entries", ()) if isinstance(index, Mapping) else ()
        for entry in entries:
            assert "secret:fact" not in str(entry.get("original_refs", ()))


def _started_events(outcome: Any) -> list[Any]:
    return [event for event in outcome.events if event.event_type == EventType.MODEL_STARTED.value]


def _tampered_event(event: Any, mutate: Any) -> Any:
    payload = dict(event.payload)
    mutate(payload)
    return replace(event, payload=payload)


def _real_memory_update() -> tuple[Any, list[Any], Any]:
    first = _record(content="偏好：科幻题材。", version=1)
    corrected = _record(content="偏好：奇幻题材。", version=2)
    harness = make_runtime(
        model=FakeModelA(),
        memory_reader=_TrackedMemory(((first,), (corrected,))),
    )
    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))
    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    started = _started_events(outcome)
    assert len(started) == 2
    return harness, started, outcome


def test_restore_rejects_a_compact_fact_count_that_does_not_match_replay() -> None:
    harness, started, _ = _real_memory_update()

    def mutate(payload: dict[str, Any]) -> None:
        versions = dict(payload["context_source_versions"])
        versions.pop("accepted_facts", None)
        versions.pop("timeline_policy_version", None)
        versions[CONTEXT_JOURNAL_FORMAT_KEY] = CONTEXT_JOURNAL_FORMAT_REVISION
        versions["accepted_fact_count"] = 99
        payload["context_source_versions"] = versions

    session = _RestoreStub((*started[:-1], _tampered_event(started[-1], mutate)))
    with pytest.raises(ContractValidationError, match="accepted fact count changed"):
        harness.runtime._restore_context_baseline(session)


def test_restore_rejects_a_compact_revision_without_revision_evidence() -> None:
    harness, started, _ = _real_memory_update()

    def mutate(payload: dict[str, Any]) -> None:
        versions = dict(payload["context_source_versions"])
        versions.pop("accepted_facts", None)
        versions.pop("timeline_policy_version", None)
        versions[CONTEXT_JOURNAL_FORMAT_KEY] = CONTEXT_JOURNAL_FORMAT_REVISION
        versions["accepted_fact_count"] = 2
        payload["context_source_versions"] = versions
        payload.pop("context_timeline_revision", None)
        payload.pop("context_timeline_revision_count", None)

    session = _RestoreStub((*started[:-1], _tampered_event(started[-1], mutate)))
    with pytest.raises(
        ContractValidationError, match="context timeline revision evidence is missing"
    ):
        harness.runtime._restore_context_baseline(session)


def test_restore_rejects_a_digest_change_without_revision_evidence() -> None:
    harness, started, _ = _real_memory_update()
    versions = dict(started[0].payload["context_source_versions"])
    versions["accepted_facts"] = [dict(fact) for fact in versions["accepted_facts"]]
    facts = versions["accepted_facts"]
    assert facts
    # Same identity and same version, different digest: only a revision can replay it.
    facts[0]["content_sha256"] = "sha256:" + "0" * 64

    def mutate(payload: dict[str, Any]) -> None:
        payload["context_source_versions"] = versions
        payload.pop("context_timeline_revision", None)
        payload.pop("context_timeline_revision_count", None)

    session = _RestoreStub((*started[:-1], _tampered_event(started[-1], mutate)))
    with pytest.raises(ContractValidationError, match="accepted context timeline changed"):
        harness.runtime._restore_context_baseline(session)


def test_restore_accepts_a_legacy_unmarked_full_manifest() -> None:
    harness, started, outcome = _real_memory_update()
    versions = dict(started[0].payload["context_source_versions"])
    assert versions[CONTEXT_JOURNAL_FORMAT_KEY] == CONTEXT_JOURNAL_FORMAT_FULL
    versions.pop(CONTEXT_JOURNAL_FORMAT_KEY)
    legacy = _tampered_event(
        started[0], lambda payload: payload.update({"context_source_versions": versions})
    )

    session = _RestoreStub((legacy,))
    harness.runtime._restore_context_baseline(session)

    committed = outcome.snapshots[0].source_versions
    assert committed is not None
    assert session.accepted_context_facts == committed.accepted_facts


def test_journal_fails_closed_before_dispatch_when_revision_cannot_fit(monkeypatch) -> None:
    harness, _, outcome = _real_memory_update()
    manifest = outcome.snapshots[-1].source_versions
    assert manifest is not None and manifest.accepted_facts
    revision = ContextTimelineRevision(
        sequence=1,
        change_reason="source_updated",
        updated=(manifest.accepted_facts[0],),
    )
    monkeypatch.setattr("harness_core.runtime.engine.MAX_EVENT_PAYLOAD_BYTES", 1_200)

    with pytest.raises(ContractValidationError, match="payload budget"):
        harness.runtime._journal_context_versions(manifest, (), revision)
    # The public event limit is unchanged: the writer fails instead of truncating.
    assert MAX_EVENT_PAYLOAD_BYTES == 32_768
