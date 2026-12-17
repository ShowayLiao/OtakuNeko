"""Per-Run reasoning selection through the generic Runtime."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
    fake_reasoning_capabilities,
    scripted_continuation,
)
from harness_adapters.fakes.tools import FakeReadOnlySearchTool
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.reasoning import (
    ReasoningConfig,
    ReasoningMode,
    ReasoningSelection,
    ReasoningSelectionUnsupported,
)
from harness_core.ports.journal import RunJournalPort


def _final(content: str, *, continuation=None) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
        provider_continuation=continuation,
    )


def _invoke(continuation=None) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(
                ToolProposal(
                    proposal_id="call-1",
                    capability_id="anime",
                    capability_version="1.0.0",
                    action_id="search",
                    arguments={"query": "科幻"},
                ),
            ),
        ),
        finish_reason=FinishReason.TOOL_PROPOSALS,
        provider_continuation=continuation,
    )


def _continuation(ref: str):
    return scripted_continuation(ref=ref, protocol="test.thinking.v1", reasoning="private")


def _reasoning_model(turns: Sequence[ScriptedTurn], *, efforts: tuple[str, ...] = ("low", "high")):
    capabilities = fake_reasoning_capabilities()
    reasoning = capabilities.reasoning
    assert reasoning is not None
    capabilities = replace(
        capabilities,
        supports_stream=False,
        reasoning=replace(reasoning, supported_efforts=efforts),
    )
    return ScriptedModel(
        provider_id="fake-reasoning",
        model_id="fake-reasoning-1",
        turns=tuple(turns),
        capabilities=capabilities,
    )


def test_off_selection_disables_thinking_for_the_run() -> None:
    async def scenario() -> None:
        model = _reasoning_model([_final("plain answer", continuation=_continuation("call-1"))])
        harness = make_runtime(
            model=model,
            reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED),
        )

        outcome = await harness.runtime.run(
            replace(make_run_request(), reasoning=ReasoningSelection.OFF),
            make_context(run_id="run-selection-off"),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert model.requests[0].reasoning.mode is ReasoningMode.DISABLED
        assert outcome.state.reasoning_requested is ReasoningSelection.OFF
        assert outcome.state.reasoning_effective is ReasoningSelection.OFF
        assert await harness.journal.load_latest_provider_continuation("run-selection-off") is None

    asyncio.run(scenario())


def test_high_selection_maps_to_enabled_effort_and_keeps_continuation() -> None:
    async def scenario() -> None:
        model = _reasoning_model([_final("answer", continuation=_continuation("call-1"))])
        harness = make_runtime(model=model)

        request = make_run_request()
        outcome = await harness.runtime.run(
            replace(request, reasoning=ReasoningSelection.HIGH),
            make_context(run_id="run-selection-high"),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        reasoning = model.requests[0].reasoning
        assert reasoning.mode is ReasoningMode.ENABLED
        assert reasoning.effort == "high"
        assert outcome.state.reasoning_requested is ReasoningSelection.HIGH
        assert outcome.state.reasoning_effective is ReasoningSelection.HIGH
        assert outcome.state.schema_version == "1.3"
        assert (
            await harness.journal.load_latest_provider_continuation("run-selection-high")
            is not None
        )

    asyncio.run(scenario())


def test_unsupported_selection_is_rejected_instead_of_silently_downgraded() -> None:
    async def scenario() -> None:
        model = _reasoning_model([_final("answer")], efforts=("low", "high"))
        harness = make_runtime(model=model)

        with pytest.raises(ReasoningSelectionUnsupported):
            await harness.runtime.run(
                replace(make_run_request(), reasoning=ReasoningSelection.MAX),
                make_context(run_id="run-selection-unsupported"),
            )
        assert not model.requests

    asyncio.run(scenario())


def test_auto_on_a_non_reasoning_model_resolves_to_off() -> None:
    async def scenario() -> None:
        model = ScriptedModel(
            provider_id="fake-plain",
            model_id="fake-plain-1",
            turns=(_final("answer"),),
            capabilities=replace(fake_model_capabilities(), supports_stream=False),
        )
        harness = make_runtime(model=model)

        outcome = await harness.runtime.run(
            replace(make_run_request(), reasoning=ReasoningSelection.AUTO),
            make_context(run_id="run-selection-auto-plain"),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert model.requests[0].reasoning.mode is ReasoningMode.DISABLED
        assert outcome.state.reasoning_requested is ReasoningSelection.AUTO
        assert outcome.state.reasoning_effective is ReasoningSelection.OFF

    asyncio.run(scenario())


def test_concurrent_selections_do_not_leak_between_runs() -> None:
    async def scenario() -> None:
        model = _reasoning_model([_final("first"), _final("second")])
        harness = make_runtime(
            model=model,
            reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED),
        )

        first = await harness.runtime.run(
            replace(make_run_request(), reasoning=ReasoningSelection.LOW),
            make_context(run_id="run-selection-first"),
        )
        second = await harness.runtime.run(
            replace(make_run_request(), reasoning=ReasoningSelection.AUTO),
            make_context(run_id="run-selection-second"),
        )

        assert first.state.reasoning_effective is ReasoningSelection.LOW
        assert second.state.reasoning_effective is ReasoningSelection.AUTO
        assert model.requests[0].reasoning.mode is ReasoningMode.ENABLED
        assert model.requests[0].reasoning.effort == "low"
        assert model.requests[1].reasoning.mode is ReasoningMode.AUTO
        assert model.requests[1].reasoning.effort is None

    asyncio.run(scenario())


class _SimulatedCrash(RuntimeError):
    pass


class _CommitProxy:
    def __init__(self, journal: RunJournalPort) -> None:
        self._journal = journal
        self._tripped = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._journal, name)

    async def commit(self, commit: JournalCommit) -> None:
        await self._journal.commit(commit)
        if self._tripped:
            return
        if any(event.event_type == EventType.MODEL_COMPLETED for event in commit.events):
            self._tripped = True
            raise _SimulatedCrash("process stopped after committed model response")


def test_resume_restores_the_persisted_selection_over_the_process_default() -> None:
    async def scenario() -> None:
        context = make_context(run_id="run-selection-resume")
        tool = FakeReadOnlySearchTool()
        first_model = _reasoning_model([_invoke(_continuation("call-1"))])
        crashing = make_runtime(
            model=first_model,
            tool=tool,
            reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED),
        )
        crashing_with_proxy = make_runtime(
            model=first_model,
            tool=tool,
            journal=_CommitProxy(crashing.journal),
            reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED),
        )
        with pytest.raises(_SimulatedCrash):
            await crashing_with_proxy.runtime.run(
                replace(make_run_request(), reasoning=ReasoningSelection.HIGH),
                context,
            )
        assert len(first_model.requests) == 1
        stopped = await crashing.journal.load_run(context.run_id)
        assert stopped is not None
        assert stopped.reasoning_effective is ReasoningSelection.HIGH

        resumed_model = _reasoning_model([_final("resumed answer")])
        resumed = make_runtime(
            model=resumed_model,
            tool=tool,
            journal=crashing.journal,
            reasoning=ReasoningConfig(mode=ReasoningMode.DISABLED),
        )
        outcome = await resumed.runtime.resume(make_run_request(), context)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(tool.invocations) == 1
        assert resumed_model.requests[0].reasoning.mode is ReasoningMode.ENABLED
        assert resumed_model.requests[0].reasoning.effort == "high"
        assert outcome.state.reasoning_requested is ReasoningSelection.HIGH
        assert outcome.state.reasoning_effective is ReasoningSelection.HIGH

    asyncio.run(scenario())


__all__: list[str] = []
