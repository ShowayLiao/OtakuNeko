"""Observation projection consistency across commit and Journal recovery."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA, FakeModelB
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.context import (
    ContextFragment,
    ContextMessage,
    ContextRunBudgetNotice,
    ContextSnapshot,
    ContextSourceManifest,
    SessionHistoryProjection,
    SourceKind,
    TrustLabel,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.message_input import InputReferenceProjection
from harness_core.contracts.tools import (
    ToolDefinitionProjection,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.events.observations import Observation
from harness_core.ports.journal import RunJournalPort

_RAW_OUTPUT = {
    "query": "科幻",
    "items": [{"title": "星际牛仔"}],
    "api_key": "synthetic-credential",
    "nested": {
        "password": "synthetic-password",
        "note": "this ordinary text is not scanned",
    },
}


class _ProjectionTool:
    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            attempt=invocation.attempt,
            status=ToolStatus.SUCCEEDED,
            output=_RAW_OUTPUT,
        )


@dataclass(frozen=True)
class _RecordingContextBuilder(ContextBuilder):
    system_instruction: str = "Observation projection test"
    model_context_limit: int = 4096
    reserved_output_tokens: int = 256
    observation_sets: list[tuple[Observation, ...]] = field(default_factory=list)
    snapshots: list[ContextSnapshot] = field(default_factory=list)

    def build(
        self,
        *,
        execution_context: ExecutionContext,
        model_call_id: str,
        user_text: str,
        user_ref: str,
        input_references: Sequence[InputReferenceProjection] = (),
        history: Sequence[ContextMessage] = (),
        observations: Sequence[Observation] = (),
        protocol_exchange: Sequence[ContextMessage] = (),
        continuation_tokens: Mapping[str, int] | None = None,
        controller_notes: Sequence[str] = (),
        tool_definitions: Sequence[ToolDefinitionProjection] = (),
        memory_candidates: Sequence[ContextMessage] = (),
        fragments: Sequence[ContextFragment] = (),
        source_versions: ContextSourceManifest | None = None,
        run_budget_notice: ContextRunBudgetNotice | None = None,
        history_projection: SessionHistoryProjection | None = None,
        previous_snapshot: ContextSnapshot | None = None,
    ) -> ContextSnapshot:
        self.observation_sets.append(tuple(observations))
        snapshot = super().build(
            execution_context=execution_context,
            model_call_id=model_call_id,
            user_text=user_text,
            user_ref=user_ref,
            input_references=input_references,
            history=history,
            observations=observations,
            protocol_exchange=protocol_exchange,
            continuation_tokens=continuation_tokens,
            controller_notes=controller_notes,
            tool_definitions=tool_definitions,
            memory_candidates=memory_candidates,
            fragments=fragments,
            source_versions=source_versions,
            run_budget_notice=run_budget_notice,
            history_projection=history_projection,
            previous_snapshot=previous_snapshot,
        )
        self.snapshots.append(snapshot)
        return snapshot


class _SimulatedCrash(RuntimeError):
    pass


class _CommitProxy:
    def __init__(
        self,
        journal: RunJournalPort,
        *,
        fail_before: bool = False,
        fail_after: bool = False,
    ) -> None:
        self._journal = journal
        self._fail_before = fail_before
        self._fail_after = fail_after
        self._tripped = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._journal, name)

    async def commit(self, commit: JournalCommit) -> None:
        is_tool_result = any(
            event.event_type in {EventType.TOOL_COMPLETED, EventType.TOOL_FAILED}
            for event in commit.events
        )
        if is_tool_result and not self._tripped and self._fail_before:
            self._tripped = True
            raise _SimulatedCrash("tool result commit failed before writing")
        await self._journal.commit(commit)
        if is_tool_result and not self._tripped and self._fail_after:
            self._tripped = True
            raise _SimulatedCrash("process stopped after tool result commit")


def _definition():
    return replace(
        FAKE_SEARCH_CAPABILITY,
        output_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "items": {"type": "array", "items": {"type": "object"}},
                "api_key": {"type": "string"},
                "nested": {"type": "object"},
            },
            "required": ["query", "items", "api_key"],
        },
    )


def test_observation_matches_journal_projection_during_run_and_after_sqlite_restart(
    tmp_path,
) -> None:
    async def scenario() -> None:
        definition = _definition()
        normal_model = FakeModelA()
        normal_tool = _ProjectionTool()
        normal_builder = _RecordingContextBuilder()
        normal = make_runtime(
            model=normal_model,
            definitions=(definition,),
            tool=normal_tool,
            context_builder=normal_builder,
        )
        normal_outcome = await normal.runtime.run(
            make_run_request(),
            make_context(run_id="run-observation-normal"),
        )

        assert normal_outcome.state.status is RunStatus.SUCCEEDED
        assert len(normal_outcome.observations) == 1
        normal_observation = normal_outcome.observations[0]
        normal_result = await normal.journal.load_result(normal_observation.invocation_id)
        assert normal_result is not None
        assert normal_result.output is not None
        assert "api_key" not in normal_result.output
        assert normal_observation == Observation.from_result(
            capability_id=definition.capability_id,
            action_id=definition.action_id,
            result=normal_result,
        )
        assert normal_builder.observation_sets[1] == (normal_observation,)

        journal_path = tmp_path / "observation-restart.sqlite3"
        model = FakeModelA()
        tool = _ProjectionTool()
        context = make_context(run_id="run-observation-restart")
        with SQLiteRunJournal(journal_path) as journal:
            crashing = make_runtime(
                model=model,
                definitions=(definition,),
                tool=tool,
                journal=_CommitProxy(journal, fail_after=True),
            )
            with pytest.raises(_SimulatedCrash, match="after tool result commit"):
                await crashing.runtime.run(make_run_request(), context)

            assert len(model.requests) == 1
            assert len(tool.invocations) == 1
            checkpoint = await journal.load_checkpoint(context.run_id)
            assert checkpoint is not None
            invocation_id = checkpoint.serialized_control_state["observation_refs"][0]
            stored_before_restart = await journal.load_result(invocation_id)
            assert stored_before_restart is not None
            assert stored_before_restart.output is not None
            assert "api_key" not in stored_before_restart.output
            assert "password" not in stored_before_restart.output["nested"]
            expected_observation = Observation.from_result(
                capability_id=definition.capability_id,
                action_id=definition.action_id,
                result=stored_before_restart,
            )

        resumed_builder = _RecordingContextBuilder()
        resumed_tool = _ProjectionTool()
        resumed = make_runtime(
            model=FakeModelB(),
            definitions=(definition,),
            tool=resumed_tool,
            journal=SQLiteRunJournal(journal_path),
            context_builder=resumed_builder,
        )
        try:
            resumed_outcome = await resumed.runtime.resume(make_run_request(), context)
            recovered_result = await resumed.journal.load_result(invocation_id)
        finally:
            resumed.journal.close()

        assert resumed_outcome.state.status is RunStatus.SUCCEEDED
        assert resumed_tool.invocations == []
        assert recovered_result == stored_before_restart
        assert resumed_outcome.observations == (expected_observation,)
        assert resumed_builder.observation_sets[0] == resumed_outcome.observations
        assert resumed_outcome.observations[0].content == normal_observation.content
        assert resumed_outcome.observations[0].output_digest == normal_observation.output_digest
        assert resumed_outcome.observations[0].observation_digest == (
            expected_observation.observation_digest
        )
        tool_block = next(
            block
            for block in resumed_builder.snapshots[0].blocks
            if block.source.kind is SourceKind.TOOL_RESULT
        )
        assert tool_block.source.ref_id == invocation_id
        assert tool_block.trust is TrustLabel.UNTRUSTED_DATA
        assert "synthetic-credential" not in tool_block.content
        assert "synthetic-password" not in tool_block.content
        assert "this ordinary text is not scanned" in tool_block.content
        # 恢复不重复注入：已提交的观测只恢复一次，来源引用唯一。
        resumed_refs = [block.source.ref_id for block in resumed_builder.snapshots[0].blocks]
        assert resumed_refs.count(invocation_id) == 1
        assert len(resumed_refs) == len(set(resumed_refs))
        assert len(resumed_outcome.observations) == 1

    asyncio.run(scenario())


def test_uncommitted_observation_does_not_reach_the_next_model_call_or_success() -> None:
    async def scenario() -> None:
        journal = InMemoryRunJournal()
        model = FakeModelA()
        tool = _ProjectionTool()
        crashing = make_runtime(
            model=model,
            definitions=(_definition(),),
            tool=tool,
            journal=_CommitProxy(journal, fail_before=True),
        )
        context = make_context(run_id="run-observation-uncommitted")

        with pytest.raises(_SimulatedCrash, match="before writing"):
            await crashing.runtime.run(make_run_request(), context)

        state = await journal.load_run(context.run_id)
        assert state is not None
        assert state.status is RunStatus.RUNNING
        assert len(model.requests) == 1
        assert len(tool.invocations) == 1

    asyncio.run(scenario())


def test_preexecution_rejection_observation_is_recoverable_without_tool_dispatch() -> None:
    async def scenario() -> None:
        journal = InMemoryRunJournal()

        class InferOnlyModel:
            def __init__(self) -> None:
                self._model = FakeModelA()
                self.capabilities = replace(
                    self._model.capabilities,
                    supports_stream=False,
                )

            @property
            def requests(self):
                return self._model.requests

            async def infer(self, request):
                return await self._model.infer(request)

        model = InferOnlyModel()
        tool = _ProjectionTool()
        crashing = make_runtime(
            model=model,
            definitions=(_definition(),),
            tool=tool,
            journal=_CommitProxy(journal, fail_after=True),
        )
        context = make_context(
            run_id="run-observation-rejection",
            capability_allowlist=(),
        )

        with pytest.raises(_SimulatedCrash, match="after tool result commit"):
            await crashing.runtime.run(make_run_request(), context)

        assert len(model.requests) == 1
        assert tool.invocations == []
        checkpoint = await journal.load_checkpoint(context.run_id)
        assert checkpoint is not None
        control = checkpoint.serialized_control_state
        assert control["tool_calls"] == 0
        invocation_id = control["observation_refs"][0]
        assert await journal.load_invocation(invocation_id) is None

        resumed_builder = _RecordingContextBuilder()
        resumed = make_runtime(
            model=model,
            definitions=(_definition(),),
            tool=tool,
            journal=journal,
            context_builder=resumed_builder,
        )
        outcome = await resumed.runtime.resume(make_run_request(), context)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(outcome.observations) == 1
        assert outcome.observations[0].status is ToolStatus.REJECTED
        assert outcome.observations[0].invocation_id == invocation_id
        # 恢复不重复注入：被拒绝的观测也只在快照中出现一次。
        resumed_refs = [block.source.ref_id for block in resumed_builder.snapshots[0].blocks]
        assert resumed_refs.count(invocation_id) == 1
        assert len(resumed_refs) == len(set(resumed_refs))
        assert resumed_builder.observation_sets[0] == outcome.observations
        assert tool.invocations == []
        assert len(model.requests) == 2

    asyncio.run(scenario())
