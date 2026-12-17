"""AskUser：结构化提问、等待、答案接纳、原 Run 续跑、取消与 SQLite 重启恢复。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.codec import to_jsonable
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus, StepKind, StepStatus
from harness_core.contracts.interaction import (
    QuestionKind,
    QuestionStatus,
    SubmitUserInputCommand,
    UserInputAnswer,
    question_projection,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamFact,
    ModelStreamOpened,
    ModelToolCallBlockClosed,
    ModelToolCallChunk,
    ToolProposal,
    ToolProposalReady,
)
from harness_core.contracts.session import CommandActor
from harness_core.runtime.interaction import (
    UserInputCommandError,
    UserInputReplayConflict,
    UserInputVersionConflict,
)
from harness_core.tools.ask_user import ASK_USER_DEFINITION

_ASK_PROPOSAL = ToolProposal(
    proposal_id="proposal-ask",
    capability_id="ask_user",
    capability_version="1.1.0",
    action_id="ask_user",
    arguments={
        "question": "你希望我如何继续？",
        "kind": "choice",
        "options": ["简洁", "详细"],
    },
)
_SEARCH_PROPOSAL = ToolProposal(
    proposal_id="proposal-search",
    capability_id="anime",
    capability_version="1.1.0",
    action_id="search",
    arguments={"query": "科幻"},
)

_ACTOR = CommandActor(
    principal_id="user-1",
    tenant_id="tenant-1",
    session_id="session-1",
    authorization_subject_ref="user-1",
)


def _context(run_id: str, trace_id: str = "trace-1"):
    return make_context(
        run_id=run_id,
        trace_id=trace_id,
        capability_allowlist=("ask_user", "anime"),
        scopes=frozenset({"session:ask_user", "anime:read"}),
    )


def _final_response(request: ModelRequest, answer: str) -> ModelResponse:
    return ModelResponse(
        model_call_id=request.model_call_id,
        provider_id="scripted",
        model_id="scripted-v1",
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=answer),
        ),
        finish_reason=FinishReason.STOP,
    )


class AskThenFinalModel:
    """First stream proposes tools, later streams answer a final message."""

    capabilities = fake_model_capabilities()

    def __init__(self, proposals: tuple[ToolProposal, ...] = (_ASK_PROPOSAL,)) -> None:
        self.requests: list[ModelRequest] = []
        self._proposals = proposals

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        self.requests.append(request)
        if len(self.requests) > 1:
            yield ModelStreamOpened(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                ordered_offset=0,
            )
            yield ModelCompleted(
                model_call_id=request.model_call_id,
                response=_final_response(request, "已按你的选择继续"),
                ordered_offset=1,
            )
            return
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        offset = 1
        for index, proposal in enumerate(self._proposals):
            yield ModelToolCallChunk(
                model_call_id=request.model_call_id,
                proposal_index=index,
                provider_tool_id=proposal.proposal_id,
                tool_name_delta=proposal.capability_id,
                arguments_delta=json.dumps(
                    to_jsonable(proposal.arguments),
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                ordered_offset=offset,
            )
            yield ModelToolCallBlockClosed(
                model_call_id=request.model_call_id,
                proposal_index=index,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=offset + 1,
            )
            yield ToolProposalReady(
                model_call_id=request.model_call_id,
                proposal_index=index,
                proposal=proposal,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=offset + 2,
            )
            offset += 3
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                model_id="scripted-v1",
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=self._proposals),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ordered_offset=offset,
        )


def _answer_command(
    *,
    run_id: str,
    question_id: str,
    state_version: int,
    command_id: str = "answer-1",
    option_id: str = "option-2",
) -> SubmitUserInputCommand:
    return SubmitUserInputCommand(
        command_id=command_id,
        expected_state_version=state_version,
        actor=_ACTOR,
        run_id=run_id,
        question_id=question_id,
        answers=(
            UserInputAnswer(
                question_id=question_id,
                kind=QuestionKind.CHOICE,
                option_id=option_id,
            ),
        ),
    )


class _SimulatedProcessStop(BaseException):
    """Stops at a committed Journal boundary without running Runtime cleanup."""


class _CrashAfterQuestionJournal:
    def __init__(self, journal: SQLiteRunJournal) -> None:
        self._journal = journal

    def __getattr__(self, name):
        return getattr(self._journal, name)

    async def load_checkpoint(self, run_id):
        return await self._journal.load_checkpoint(run_id)

    async def commit(self, commit):
        result = await self._journal.commit(commit)
        if any(event.event_type == EventType.USER_INPUT_REQUESTED for event in commit.events):
            raise _SimulatedProcessStop
        return result


class _CrashAfterAnswerJournal:
    def __init__(self, journal: SQLiteRunJournal) -> None:
        self._journal = journal

    def __getattr__(self, name):
        return getattr(self._journal, name)

    async def load_checkpoint(self, run_id):
        return await self._journal.load_checkpoint(run_id)

    async def commit_user_input(self, *, commit, fact):
        result = await self._journal.commit_user_input(commit=commit, fact=fact)
        raise _SimulatedProcessStop
        return result  # pragma: no cover


def test_choice_question_pauses_run_and_answer_resumes_it() -> None:
    async def scenario() -> None:
        model = AskThenFinalModel()
        harness = make_runtime(
            model=model,
            definitions=(ASK_USER_DEFINITION,),
            budget=make_budget(max_input_tokens=16384),
        )
        request = make_run_request(client_request_id="ask-choice")
        context = _context("run-ask-choice")

        waiting = await harness.runtime.run(request, context)

        assert waiting.state.status is RunStatus.WAITING_INPUT
        assert waiting.result is None
        question_id = waiting.state.pending_question_ref
        assert question_id is not None
        question = await harness.journal.load_question(question_id)
        assert question is not None
        assert question.status is QuestionStatus.PENDING
        assert question.kind is QuestionKind.CHOICE
        assert [option.option_id for option in question.options] == ["option-1", "option-2"]
        assert len(model.requests) == 1

        events = await harness.journal.list_events(context.run_id)
        assert any(event.event_type == EventType.USER_INPUT_REQUESTED for event in events)
        steps = await harness.journal.list_steps(context.run_id)
        input_steps = [step for step in steps if step.kind is StepKind.USER_INPUT]
        assert len(input_steps) == 1
        assert input_steps[0].status is StepStatus.STARTED

        command = _answer_command(
            run_id=context.run_id,
            question_id=question_id,
            state_version=waiting.state.state_version,
            option_id="option-2",
        )
        receipt = await harness.runtime.submit_user_input(command)

        assert receipt.status is QuestionStatus.ANSWERED
        answered = await harness.journal.load_question(question_id)
        assert answered is not None and answered.status is QuestionStatus.ANSWERED
        assert answered.answer is not None and answered.answer.option_id == "option-2"
        recovering = await harness.journal.load_run(context.run_id)
        assert recovering is not None
        assert recovering.status is RunStatus.RECOVERING
        assert recovering.pending_question_ref is None
        assert recovering.pending_invocation_ref is None
        assert await harness.journal.load_user_input_receipt(command.command_id) == receipt

        finished = await harness.runtime.resume(
            request,
            _context("run-ask-choice", trace_id="trace-2"),
        )

        assert finished.state.status is RunStatus.SUCCEEDED
        assert finished.final_answer is not None
        assert finished.final_answer.content == "已按你的选择继续"
        assert len(model.requests) == 2
        observed = repr(model.requests[1].messages)
        assert "option-2" in observed or "详细" in observed
        events = await harness.journal.list_events(context.run_id)
        assert sum(event.event_type == EventType.USER_INPUT_ANSWERED for event in events) == 1
        assert sum(event.event_type == EventType.TOOL_COMPLETED for event in events) == 1
        answered_steps = [
            step
            for step in await harness.journal.list_steps(context.run_id)
            if step.kind is StepKind.USER_INPUT
        ]
        assert answered_steps[0].status is StepStatus.SUCCEEDED

        replay = await harness.runtime.submit_user_input(command)
        assert replay == receipt
        conflict = SubmitUserInputCommand(
            command_id=command.command_id,
            expected_state_version=command.expected_state_version,
            actor=_ACTOR,
            run_id=command.run_id,
            question_id=command.question_id,
            answers=(
                UserInputAnswer(
                    question_id=command.question_id,
                    kind=QuestionKind.CHOICE,
                    option_id="option-1",
                ),
            ),
        )
        with pytest.raises(UserInputReplayConflict):
            await harness.runtime.submit_user_input(conflict)
        with pytest.raises(UserInputVersionConflict):
            await harness.runtime.submit_user_input(
                _answer_command(
                    run_id=context.run_id,
                    question_id=question_id,
                    state_version=waiting.state.state_version,
                    command_id="answer-stale",
                )
            )

    asyncio.run(scenario())


def test_multi_question_request_requires_all_answers_and_resumes_once() -> None:
    proposal = ToolProposal(
        proposal_id="proposal-ask-multi",
        capability_id="ask_user",
        capability_version="1.1.0",
        action_id="ask_user",
        arguments={
            "questions": [
                {
                    "question": "你喜欢哪些类型？",
                    "kind": "multi_choice",
                    "options": ["科幻", "奇幻", "日常"],
                },
                {"question": "还有什么补充？", "kind": "text"},
            ]
        },
    )

    async def scenario() -> None:
        model = AskThenFinalModel(proposals=(proposal,))
        harness = make_runtime(
            model=model,
            definitions=(ASK_USER_DEFINITION,),
            budget=make_budget(max_input_tokens=16384),
        )
        request = make_run_request(client_request_id="ask-multi")
        context = _context("run-ask-multi")

        waiting = await harness.runtime.run(request, context)
        assert waiting.state.status is RunStatus.WAITING_INPUT
        assert len(model.requests) == 1
        question_id = waiting.state.pending_question_ref
        assert isinstance(question_id, str)
        question = await harness.journal.load_question(question_id)
        assert question is not None
        assert question.status is QuestionStatus.PENDING
        assert [item.question_id for item in question.questions] == [
            f"{question_id}-q1",
            f"{question_id}-q2",
        ]
        assert [item.kind for item in question.questions] == [
            QuestionKind.MULTI_CHOICE,
            QuestionKind.TEXT,
        ]
        projection = question_projection(question)
        assert projection["questions"][0]["kind"] == "multi_choice"
        assert projection["questions"][1]["required"] is True
        assert "answer" not in projection

        incomplete = SubmitUserInputCommand(
            command_id="answer-multi-incomplete",
            expected_state_version=waiting.state.state_version,
            actor=_ACTOR,
            run_id=context.run_id,
            question_id=question_id,
            answers=(
                UserInputAnswer(
                    question_id=f"{question_id}-q1",
                    kind=QuestionKind.MULTI_CHOICE,
                    option_ids=("option-1", "option-3"),
                ),
            ),
        )
        with pytest.raises(UserInputCommandError):
            await harness.runtime.submit_user_input(incomplete)
        pending = await harness.journal.load_run(context.run_id)
        assert pending is not None and pending.status is RunStatus.WAITING_INPUT

        command = SubmitUserInputCommand(
            command_id="answer-multi",
            expected_state_version=waiting.state.state_version,
            actor=_ACTOR,
            run_id=context.run_id,
            question_id=question_id,
            answers=(
                UserInputAnswer(
                    question_id=f"{question_id}-q1",
                    kind=QuestionKind.MULTI_CHOICE,
                    option_ids=("option-1", "option-3"),
                ),
                UserInputAnswer(
                    question_id=f"{question_id}-q2",
                    kind=QuestionKind.TEXT,
                    text="紧凑",
                ),
            ),
        )
        receipt = await harness.runtime.submit_user_input(command)
        assert receipt.status is QuestionStatus.ANSWERED
        assert len(model.requests) == 1
        answered = await harness.journal.load_question(question_id)
        assert answered is not None
        assert [answer.question_id for answer in answered.answers] == [
            f"{question_id}-q1",
            f"{question_id}-q2",
        ]
        assert answered.answers[0].selected_option_ids() == ("option-1", "option-3")

        finished = await harness.runtime.resume(
            request,
            _context("run-ask-multi", trace_id="trace-2"),
        )
        assert finished.state.status is RunStatus.SUCCEEDED
        assert len(model.requests) == 2

    asyncio.run(scenario())


def test_invalid_option_is_rejected_without_consuming_question() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=AskThenFinalModel(), definitions=(ASK_USER_DEFINITION,))
        request = make_run_request(client_request_id="ask-invalid")
        context = _context("run-ask-invalid")
        waiting = await harness.runtime.run(request, context)
        question_id = waiting.state.pending_question_ref
        assert question_id is not None
        with pytest.raises(UserInputCommandError):
            await harness.runtime.submit_user_input(
                _answer_command(
                    run_id=context.run_id,
                    question_id=question_id,
                    state_version=waiting.state.state_version,
                    option_id="option-9",
                )
            )
        state = await harness.journal.load_run(context.run_id)
        assert state is not None and state.status is RunStatus.WAITING_INPUT
        question = await harness.journal.load_question(question_id)
        assert question is not None and question.status is QuestionStatus.PENDING

    asyncio.run(scenario())


def test_text_question_answer_round_trips() -> None:
    async def scenario() -> None:
        text_proposal = ToolProposal(
            proposal_id="proposal-text",
            capability_id="ask_user",
            capability_version="1.1.0",
            action_id="ask_user",
            arguments={"question": "请输入偏好", "kind": "text"},
        )
        model = AskThenFinalModel((text_proposal,))
        harness = make_runtime(
            model=model,
            definitions=(ASK_USER_DEFINITION,),
            budget=make_budget(max_input_tokens=16384),
        )
        request = make_run_request(client_request_id="ask-text")
        context = _context("run-ask-text")
        waiting = await harness.runtime.run(request, context)
        question_id = waiting.state.pending_question_ref
        assert question_id is not None
        command = SubmitUserInputCommand(
            command_id="answer-text-1",
            expected_state_version=waiting.state.state_version,
            actor=_ACTOR,
            run_id=context.run_id,
            question_id=question_id,
            answers=(
                UserInputAnswer(
                    question_id=question_id,
                    kind=QuestionKind.TEXT,
                    text="  尽量简短  ",
                ),
            ),
        )
        await harness.runtime.submit_user_input(command)
        finished = await harness.runtime.resume(
            request,
            _context("run-ask-text", trace_id="trace-2"),
        )
        assert finished.state.status is RunStatus.SUCCEEDED
        assert "尽量简短" in repr(model.requests[1].messages)

    asyncio.run(scenario())


def test_cancel_waiting_input_cancels_question_and_run() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=AskThenFinalModel(), definitions=(ASK_USER_DEFINITION,))
        request = make_run_request(client_request_id="ask-cancel")
        context = _context("run-ask-cancel")
        waiting = await harness.runtime.run(request, context)
        question_id = waiting.state.pending_question_ref
        assert question_id is not None

        cancelled = await harness.runtime.cancel(context.run_id)

        assert cancelled.status is RunStatus.CANCELLED
        assert cancelled.pending_question_ref is None
        question = await harness.journal.load_question(question_id)
        assert question is not None and question.status is QuestionStatus.CANCELLED
        with pytest.raises(UserInputCommandError):
            await harness.runtime.submit_user_input(
                _answer_command(
                    run_id=context.run_id,
                    question_id=question_id,
                    state_version=waiting.state.state_version,
                )
            )

    asyncio.run(scenario())


def test_standalone_call_rule_rejects_ask_user_beside_other_proposals() -> None:
    async def scenario() -> None:
        model = AskThenFinalModel((_ASK_PROPOSAL, _SEARCH_PROPOSAL))
        harness = make_runtime(
            model=model,
            definitions=(ASK_USER_DEFINITION, FAKE_SEARCH_CAPABILITY),
            budget=make_budget(max_input_tokens=16384),
        )
        request = make_run_request(client_request_id="ask-mixed")
        context = _context("run-ask-mixed")

        outcome = await harness.runtime.run(request, context)

        assert outcome.state.status is RunStatus.SUCCEEDED
        events = await harness.journal.list_events(context.run_id)
        rejections = [
            event
            for event in events
            if event.event_type == EventType.TOOL_FAILED
            and event.payload.get("error_code") == "ask_user_requires_standalone_call"
        ]
        assert len(rejections) == 1
        assert not any(event.event_type == EventType.USER_INPUT_REQUESTED for event in events)

    asyncio.run(scenario())


def test_choice_question_accepts_allow_custom_and_custom_answer() -> None:
    async def scenario() -> None:
        proposal = ToolProposal(
            proposal_id="proposal-ask-custom",
            capability_id="ask_user",
            capability_version="1.1.0",
            action_id="ask_user",
            arguments={
                "questions": [
                    {
                        "question": "你希望我如何继续？",
                        "kind": "choice",
                        "options": ["简洁", "详细"],
                        "allow_custom": True,
                    }
                ]
            },
        )
        model = AskThenFinalModel((proposal,))
        harness = make_runtime(
            model=model,
            definitions=(ASK_USER_DEFINITION,),
            budget=make_budget(max_input_tokens=16384),
        )
        request = make_run_request(client_request_id="ask-custom")
        context = _context("run-ask-custom")

        waiting = await harness.runtime.run(request, context)

        assert waiting.state.status is RunStatus.WAITING_INPUT
        question_id = waiting.state.pending_question_ref
        assert question_id is not None
        question = await harness.journal.load_question(question_id)
        assert question is not None
        item = question.questions[0]
        assert item.kind is QuestionKind.CHOICE
        assert item.allow_custom is True
        command = SubmitUserInputCommand(
            command_id="answer-custom-1",
            expected_state_version=waiting.state.state_version,
            actor=_ACTOR,
            run_id=context.run_id,
            question_id=question_id,
            answers=(
                UserInputAnswer(
                    question_id=question_id,
                    kind=QuestionKind.CHOICE,
                    text="先给我一部短的",
                ),
            ),
        )
        await harness.runtime.submit_user_input(command)
        finished = await harness.runtime.resume(
            request,
            _context("run-ask-custom", trace_id="trace-2"),
        )
        assert finished.state.status is RunStatus.SUCCEEDED
        assert "先给我一部短的" in repr(model.requests[1].messages)

    asyncio.run(scenario())


def test_invalid_ask_user_arguments_are_reported_as_invalid_arguments() -> None:
    async def scenario() -> None:
        invalid = ToolProposal(
            proposal_id="proposal-ask-invalid-args",
            capability_id="ask_user",
            capability_version="1.1.0",
            action_id="ask_user",
            arguments={"question": "请输入偏好", "kind": "text", "allow_custom": True},
        )
        model = AskThenFinalModel((invalid,))
        harness = make_runtime(model=model, definitions=(ASK_USER_DEFINITION,))
        request = make_run_request(client_request_id="ask-invalid-args")
        context = _context("run-ask-invalid-args")

        outcome = await harness.runtime.run(request, context)

        assert outcome.state.status is RunStatus.SUCCEEDED
        events = await harness.journal.list_events(context.run_id)
        failures = [event for event in events if event.event_type == EventType.TOOL_FAILED]
        assert [event.payload.get("error_code") for event in failures] == ["invalid_arguments"]
        assert not any(event.event_type == EventType.USER_INPUT_REQUESTED for event in events)

    asyncio.run(scenario())


def test_restart_while_question_is_pending_keeps_waiting_and_accepts_answer(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "journal.sqlite3"
        request = make_run_request(client_request_id="ask-restart-question")
        context = _context("run-ask-restart-question")
        model = AskThenFinalModel()
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(
                model=model,
                journal=_CrashAfterQuestionJournal(journal),
                definitions=(ASK_USER_DEFINITION,),
                budget=make_budget(max_input_tokens=16384),
            ).runtime
            with pytest.raises(_SimulatedProcessStop):
                await runtime.run(request, context)
        question_id = None
        with SQLiteRunJournal(path) as journal:
            state = await journal.load_run(context.run_id)
            assert state is not None and state.status is RunStatus.WAITING_INPUT
            question_id = state.pending_question_ref
            assert question_id is not None
            question = await journal.load_question(question_id)
            assert question is not None and question.status is QuestionStatus.PENDING

        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(
                model=model,
                journal=journal,
                definitions=(ASK_USER_DEFINITION,),
                budget=make_budget(max_input_tokens=16384),
            ).runtime
            still_waiting = await runtime.resume(
                request,
                _context("run-ask-restart-question", trace_id="trace-2"),
            )
            assert still_waiting.state.status is RunStatus.WAITING_INPUT
            assert len(model.requests) == 1

            receipt = await runtime.submit_user_input(
                _answer_command(
                    run_id=context.run_id,
                    question_id=question_id,
                    state_version=still_waiting.state.state_version,
                )
            )
            assert receipt.status is QuestionStatus.ANSWERED
            finished = await runtime.resume(
                request,
                _context("run-ask-restart-question", trace_id="trace-3"),
            )
            assert finished.state.status is RunStatus.SUCCEEDED
            events = await journal.list_events(context.run_id)
            assert sum(event.event_type == EventType.USER_INPUT_ANSWERED for event in events) == 1

    asyncio.run(scenario())


def test_restart_after_answer_commit_resumes_same_run_without_reasking(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "journal.sqlite3"
        request = make_run_request(client_request_id="ask-restart-answer")
        context = _context("run-ask-restart-answer")
        model = AskThenFinalModel()
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(
                model=model,
                journal=journal,
                definitions=(ASK_USER_DEFINITION,),
                budget=make_budget(max_input_tokens=16384),
            ).runtime
            waiting = await runtime.run(request, context)
        question_id = waiting.state.pending_question_ref
        assert question_id is not None
        with SQLiteRunJournal(path) as journal:
            runtime = make_runtime(
                model=model,
                journal=_CrashAfterAnswerJournal(journal),
                definitions=(ASK_USER_DEFINITION,),
                budget=make_budget(max_input_tokens=16384),
            ).runtime
            with pytest.raises(_SimulatedProcessStop):
                await runtime.submit_user_input(
                    _answer_command(
                        run_id=context.run_id,
                        question_id=question_id,
                        state_version=waiting.state.state_version,
                    )
                )

        with SQLiteRunJournal(path) as journal:
            state = await journal.load_run(context.run_id)
            assert state is not None and state.status is RunStatus.RECOVERING
            question = await journal.load_question(question_id)
            assert question is not None and question.status is QuestionStatus.ANSWERED
            runtime = make_runtime(
                model=model,
                journal=journal,
                definitions=(ASK_USER_DEFINITION,),
                budget=make_budget(max_input_tokens=16384),
            ).runtime
            finished = await runtime.resume(
                request,
                _context("run-ask-restart-answer", trace_id="trace-2"),
            )
            assert finished.state.status is RunStatus.SUCCEEDED
            events = await journal.list_events(context.run_id)
            assert sum(event.event_type == EventType.USER_INPUT_REQUESTED for event in events) == 1
            assert sum(event.event_type == EventType.USER_INPUT_ANSWERED for event in events) == 1
            assert sum(event.event_type == EventType.TOOL_COMPLETED for event in events) == 1

    asyncio.run(scenario())
