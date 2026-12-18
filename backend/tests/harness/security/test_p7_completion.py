"""P7：Completion Hook 在真实 Runtime 中的续跑、限次与故障恢复测试。"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.completion import (
    CompletionDecision,
    CompletionRequest,
    CompletionSuggestion,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
)

_ACCEPT = CompletionSuggestion(decision=CompletionDecision.ACCEPT)


class _Hook:
    """Returns scripted suggestions and records every review request."""

    def __init__(
        self,
        suggestions: tuple[CompletionSuggestion, ...],
        *,
        hook_id: str = "completion-hook",
        error: BaseException | None = None,
    ) -> None:
        self.hook_id = hook_id
        self.hook_version = "1.0"
        self._suggestions = suggestions
        self._error = error
        self.requests: list[CompletionRequest] = []

    async def review(self, request: CompletionRequest) -> CompletionSuggestion:
        self.requests.append(request)
        if self._error is not None:
            raise self._error
        index = min(len(self.requests) - 1, len(self._suggestions) - 1)
        return self._suggestions[index]


class _SimulatedCrash(BaseException):
    """Stops the process at the next commit that persists a continuation."""


class _CrashAfterContinued:
    def __init__(self, journal: SQLiteRunJournal) -> None:
        self._journal = journal

    def __getattr__(self, name: str) -> object:
        return getattr(self._journal, name)

    async def commit(self, commit: object) -> object:
        receipt = await self._journal.commit(commit)  # type: ignore[arg-type]
        events = getattr(commit, "events", ())
        if any(event.event_type == EventType.RUN_CONTINUED.value for event in events):
            raise _SimulatedCrash
        return receipt


def _final(content: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
    )


def _model(*turns: ScriptedTurn) -> ScriptedModel:
    return ScriptedModel(
        provider_id="fake",
        model_id="fake-a",
        turns=turns,
        capabilities=replace(fake_model_capabilities(), supports_stream=False),
    )


def _continue(instruction: str, reason_code: str = "completion_continued") -> CompletionSuggestion:
    return CompletionSuggestion(
        decision=CompletionDecision.CONTINUE,
        instruction=instruction,
        reason_code=reason_code,
    )


def _run(harness: object, *, run_id: str = "run-1") -> object:
    context = make_context(run_id=run_id)
    request = make_run_request(session_id=context.session_id, client_request_id=f"{run_id}-request")
    return asyncio.run(harness.runtime.run(request, context))  # type: ignore[attr-defined]


def _continued_events(outcome: object) -> list[object]:
    return [
        event
        for event in outcome.events  # type: ignore[attr-defined]
        if event.event_type == EventType.RUN_CONTINUED.value
    ]


def test_continuation_runs_once_before_the_terminal_transaction() -> None:
    hook = _Hook(
        (
            _continue("Check the remaining items.", "items_remaining"),
            _ACCEPT,
        )
    )
    model = _model(_final("First candidate."), _final("Final answer."))
    harness = make_runtime(model=model, completion_hooks=(hook,), max_continuations=2)

    outcome = _run(harness)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert outcome.final_answer is not None
    assert outcome.final_answer.content == "Final answer."
    assert len(hook.requests) == 2
    assert hook.requests[0].final_content == "First candidate."
    assert hook.requests[0].run_kind == "conversation"
    assert hook.requests[1].continuation_count == 1
    assert hook.requests[1].final_content == "Final answer."
    second_input = "\n".join(message.content for message in model.requests[1].messages)
    assert "<controller_continuation>" in second_input
    assert "Check the remaining items." in second_input
    continued = _continued_events(outcome)
    assert len(continued) == 1
    assert continued[0].payload["continuation_index"] == 1
    assert continued[0].payload["reason_code"] == "items_remaining"
    assert continued[0].payload["extension_id"] == "completion-hook"
    # The instruction stays in trusted controller context and private facts.
    assert "instruction" not in continued[0].payload
    assert "Check the remaining items." not in json.dumps(dict(continued[0].payload))


def test_completion_without_hooks_keeps_the_existing_terminal_path() -> None:
    model = _model(_final("Only answer."))
    harness = make_runtime(model=model)

    outcome = _run(harness)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert outcome.final_answer is not None
    assert outcome.final_answer.content == "Only answer."
    assert len(model.requests) == 1
    assert _continued_events(outcome) == []


def test_max_continuations_bounds_repeated_requests() -> None:
    hook = _Hook((_continue("Keep going."),))
    model = _model(_final("First candidate."), _final("Second candidate."))
    harness = make_runtime(model=model, completion_hooks=(hook,), max_continuations=1)

    outcome = _run(harness)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert outcome.final_answer is not None
    assert outcome.final_answer.content == "Second candidate."
    assert len(hook.requests) == 1
    assert len(_continued_events(outcome)) == 1


def test_duplicate_candidate_is_not_continued_twice() -> None:
    hook = _Hook((_continue("Keep going."),))
    model = _model(_final("Same answer."), _final("Same answer."))
    harness = make_runtime(model=model, completion_hooks=(hook,), max_continuations=5)

    outcome = _run(harness)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert outcome.final_answer is not None
    assert outcome.final_answer.content == "Same answer."
    assert len(hook.requests) == 1
    assert len(_continued_events(outcome)) == 1


def test_failed_hook_never_blocks_success() -> None:
    hook = _Hook((_continue("Keep going."),), error=RuntimeError("boom"))
    model = _model(_final("Answer."))
    harness = make_runtime(model=model, completion_hooks=(hook,))

    outcome = _run(harness)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert outcome.final_answer is not None
    assert outcome.final_answer.content == "Answer."
    assert len(hook.requests) == 1
    assert _continued_events(outcome) == []


def test_exhausted_budget_skips_the_completion_review() -> None:
    hook = _Hook((_continue("Keep going."),))
    model = _model(_final("Answer."))
    harness = make_runtime(
        model=model,
        completion_hooks=(hook,),
        budget=make_budget(max_model_calls=1),
    )

    outcome = _run(harness)

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert hook.requests == []
    assert _continued_events(outcome) == []


def test_committed_continuation_replays_without_reviewing_again(
    tmp_path: Path,
) -> None:
    path = tmp_path / "journal.sqlite3"
    first_hook = _Hook((_continue("Keep going.", "more"),))
    context = make_context(run_id="run-restart-continuation")
    request = make_run_request(
        session_id=context.session_id, client_request_id="restart-continuation"
    )
    with SQLiteRunJournal(path) as journal:
        crashing = make_runtime(
            model=_model(_final("First candidate.")),
            journal=_CrashAfterContinued(journal),  # type: ignore[arg-type]
            completion_hooks=(first_hook,),
            max_continuations=2,
        )
        with pytest.raises(_SimulatedCrash):
            asyncio.run(crashing.runtime.run(request, context))

    restarted_hook = _Hook((_ACCEPT,))
    restarted_model = _model(_final("Final answer."))
    with SQLiteRunJournal(path) as journal:
        restarted = make_runtime(
            model=restarted_model,
            journal=journal,
            completion_hooks=(restarted_hook,),
            max_continuations=2,
        )
        outcome = asyncio.run(restarted.runtime.resume(request, context))
        events = asyncio.run(journal.list_events(context.run_id))

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert outcome.final_answer is not None
    assert outcome.final_answer.content == "Final answer."
    assert len(restarted_model.requests) == 1
    assert len(restarted_hook.requests) == 1
    assert restarted_hook.requests[0].continuation_count == 1
    assert restarted_hook.requests[0].final_content == "Final answer."
    assert (
        len([event for event in events if event.event_type == EventType.RUN_CONTINUED.value]) == 1
    )
