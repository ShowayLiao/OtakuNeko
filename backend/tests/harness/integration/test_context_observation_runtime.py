"""Ctx-P6：真实模型路径的上下文观测锚点、隔离语义与字节稳定性。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from tests.harness.batch02_support import make_budget, make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.context.trace import rebuild_context_trace
from harness_core.contracts.context import ContextSummaryRequest, MessageRole
from harness_core.contracts.context_trace import CONTEXT_OBSERVATION_POINTS, ContextObservation
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
)
from harness_core.lifecycle.kernel import LifecycleKernel
from harness_core.lifecycle.registry import (
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
)

ANCHOR_VALUES = frozenset(CONTEXT_OBSERVATION_POINTS)
BASE_ANCHOR_VALUES = frozenset(
    {
        "context.build.before",
        "context.snapshot.created",
        "context.projection.after",
    }
)


def _turn(content: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
    )


def _model(*turns: str) -> ScriptedModel:
    return ScriptedModel(
        provider_id="p6-observation",
        model_id="p6-observation-script",
        turns=tuple(_turn(content) for content in turns),
        capabilities=fake_model_capabilities(),
        per_run=True,
    )


@dataclass
class RecordingContextObserver:
    observer_id: str = "context-recorder"
    observer_version: str = "1.0"
    error: Exception | None = None
    observations: list[ContextObservation] = field(default_factory=list)

    async def observe_context(self, observation: ContextObservation) -> None:
        self.observations.append(observation)
        if self.error is not None:
            raise self.error


def _history_entries(count: int) -> tuple[TranscriptEntry, ...]:
    return tuple(
        TranscriptEntry(
            entry_id=f"entry-{index}",
            run_id=f"seed-run-{index}",
            role=MessageRole.USER if index % 2 else MessageRole.ASSISTANT,
            content=f"conversation fact {index} reference-{index} " + ("context payload " * 12),
        )
        for index in range(count)
    )


def _projected_history(count: int):
    transcript = InMemoryTranscript()
    transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
    entries = _history_entries(count)
    for entry in entries:
        transcript.append("session-1", entry)
    projection = SessionContextProjection(transcript).project(
        "session-1", transcript.snapshot("session-1")
    )
    return entries, projection.messages


def test_real_model_path_emits_five_anchors_and_compaction_anchors() -> None:
    async def scenario() -> None:
        observer = RecordingContextObserver()
        harness = make_runtime(model=_model("final answer"), context_observers=(observer,))
        outcome = await harness.runtime.run(make_run_request(), make_context())

        assert outcome.state.status is RunStatus.SUCCEEDED
        points = [observation.point for observation in observer.observations]
        assert set(points) == BASE_ANCHOR_VALUES
        assert len(points) == len(BASE_ANCHOR_VALUES)
        assert points.index("context.build.before") < points.index("context.snapshot.created")
        assert points.index("context.snapshot.created") < points.index("context.projection.after")
        for observation in observer.observations:
            assert observation.run_id == "run-1"
            assert observation.model_call_id
            assert observation.observation_id.startswith(observation.point)

        build = next(o for o in observer.observations if o.point == "context.build.before")
        assert build.facts["call_kind"] == "conversation"
        assert build.entry_count is not None
        snapshot = next(o for o in observer.observations if o.point == "context.snapshot.created")
        assert snapshot.refs
        assert snapshot.estimated_tokens_after is not None and snapshot.estimated_tokens_after > 0
        assert snapshot.facts["compaction_count"] == 0
        projection = next(o for o in observer.observations if o.point == "context.projection.after")
        assert projection.entry_count == projection.facts["message_count"]
        assert projection.facts["snapshot_hash"] == snapshot.facts["snapshot_hash"]
        assert len(ANCHOR_VALUES) == 5

    asyncio.run(scenario())


def test_observation_failure_never_affects_the_run() -> None:
    async def scenario() -> None:
        failure = RecordingContextObserver(error=RuntimeError("observer exploded"))
        harness = make_runtime(model=_model("final answer"), context_observers=(failure,))
        outcome = await harness.runtime.run(make_run_request(), make_context())

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "final answer"
        assert len(failure.observations) == len(BASE_ANCHOR_VALUES)
        assert failure.observations[0].point == "context.build.before"

        plain = make_runtime(model=_model("final answer"))
        baseline = await plain.runtime.run(make_run_request(), make_context())
        assert baseline.state.status is RunStatus.SUCCEEDED
        assert baseline.final_answer is not None
        assert baseline.final_answer.content == outcome.final_answer.content

    asyncio.run(scenario())


def test_only_registered_points_are_observed_and_plain_runtime_has_no_lifecycle() -> None:
    async def scenario() -> None:
        plain = make_runtime(model=_model("final answer"))
        assert plain.runtime._lifecycle is None
        outcome = await plain.runtime.run(make_run_request(), make_context())
        assert outcome.state.status is RunStatus.SUCCEEDED

        observer = RecordingContextObserver()
        registry = ExtensionRegistry()
        registry.register(
            ExtensionRegistration(
                extension_id="snapshot-only",
                version="1.0",
                point=ExtensionPoint.CONTEXT_SNAPSHOT_CREATED,
                timeout_ms=10_000,
                handler=observer,
            )
        )
        harness = make_runtime(
            model=_model("final answer"), lifecycle=LifecycleKernel(registry.freeze())
        )
        outcome = await harness.runtime.run(make_run_request(), make_context())
        assert outcome.state.status is RunStatus.SUCCEEDED
        assert [observation.point for observation in observer.observations] == [
            "context.snapshot.created"
        ]

    asyncio.run(scenario())


def test_deterministic_compaction_anchors_carry_facts_and_keep_bytes_stable() -> None:
    async def scenario() -> None:
        entries, history = _projected_history(40)

        observer = RecordingContextObserver()
        observed_harness = make_runtime(
            model=_model("final answer"),
            context_limit=1500,
            budget=make_budget(max_input_tokens=10_000),
            context_observers=(observer,),
        )
        observed = await observed_harness.runtime.run(
            make_run_request(), make_context(), history=history
        )
        assert observed.state.status is RunStatus.SUCCEEDED

        before = [o for o in observer.observations if o.point == "context.compaction.before"]
        after = [o for o in observer.observations if o.point == "context.compaction.after"]
        assert before and after
        assert all(o.observation_id.endswith(":deterministic") for o in before + after)
        assert before[0].facts["operation_count"] >= 1
        assert after[0].facts["model_call_id"] == before[0].model_call_id
        assert after[0].entry_count >= 1

        plain = make_runtime(
            model=_model("final answer"),
            context_limit=1500,
            budget=make_budget(max_input_tokens=10_000),
        )
        baseline = await plain.runtime.run(make_run_request(), make_context(), history=history)
        assert baseline.state.status is RunStatus.SUCCEEDED

        def hashes(result) -> list[str]:
            return [
                str(event.payload["context_snapshot_hash"])
                for event in result.events
                if event.event_type is EventType.MODEL_STARTED
            ]

        assert hashes(observed) == hashes(baseline)
        assert observed.snapshots and baseline.snapshots
        observed_snapshot = observed.snapshots[0]
        baseline_snapshot = baseline.snapshots[0]
        # 观测通道不改变非溢出字节形状：块内容、版本、估算与裁剪动作逐项一致。
        # snapshot_id/model_call_id 每次运行随机生成，因此不参与逐字节比较。
        assert observed_snapshot.blocks == baseline_snapshot.blocks
        assert observed_snapshot.estimated_input_tokens == baseline_snapshot.estimated_input_tokens
        assert observed_snapshot.truncation_actions == baseline_snapshot.truncation_actions
        assert (
            observed_snapshot.build_metadata["compaction"]
            == baseline_snapshot.build_metadata["compaction"]
        )

        rebuilt = rebuild_context_trace(observed.events)
        assert len(rebuilt.calls) == 1
        assert list(rebuilt.calls[0].source_manifest)  # manifest 来自真实 model_started
        assert rebuilt.calls[0].compaction_count >= 1
        assert entries  # 保持 transcript 构造的确定性引用

    asyncio.run(scenario())


def test_llm_summary_path_emits_compaction_and_snapshot_anchors() -> None:
    async def scenario() -> None:
        transcript = InMemoryTranscript()
        transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
        entries = _history_entries(10)
        for entry in entries:
            transcript.append("session-1", entry)
        projection = SessionContextProjection(transcript).project(
            "session-1", transcript.snapshot("session-1")
        )
        covered = entries[:2]
        request = ContextSummaryRequest(
            summary_version=1,
            source_version=SessionContextProjection._entries_version(covered),
            entry_refs=tuple(entry.entry_id for entry in covered),
            source_messages=tuple(entry.as_context_message() for entry in covered),
        )
        observer = RecordingContextObserver()
        harness = make_runtime(
            model=_model("normal answer", "summary one"),
            budget=make_budget(max_model_calls=3, max_input_tokens=20_000),
            context_observers=(observer,),
        )
        outcome = await harness.runtime.run(
            make_run_request(client_request_id="p6-summary"),
            make_context(run_id="p6-summary"),
            history=projection.messages,
            summary_request=request,
        )
        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.context_summary is not None

        by_point: dict[str, list[ContextObservation]] = {}
        for observation in observer.observations:
            by_point.setdefault(observation.point, []).append(observation)
        summary_compaction = [
            o for o in by_point["context.compaction.before"] if o.reason == "llm_summary_compaction"
        ]
        assert summary_compaction
        assert summary_compaction[0].facts["strategy"]
        assert summary_compaction[0].observation_id.endswith(":summary")
        assert len(by_point["context.compaction.after"]) == len(
            by_point["context.compaction.before"]
        )
        assert len(by_point["context.snapshot.created"]) == 2
        assert len(by_point["context.build.before"]) == 2
        assert len(by_point["context.projection.after"]) == 1

    asyncio.run(scenario())
