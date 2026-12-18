"""End-to-end reasoning/continuation flow through the generic Runtime.

The fake model declares a provider-private continuation protocol.  These tests
exercise request assembly, native assistant/tool exchange replay, Journal
persistence, restart degradation and non-thinking regression without touching
provider code.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_reasoning_capabilities,
    scripted_continuation,
)
from harness_adapters.fakes.tools import FakeReadOnlySearchTool
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelStreamFact,
    ModelStreamFailed,
    ModelStreamOpened,
    ModelTextDelta,
    ToolProposal,
)
from harness_core.contracts.reasoning import ReasoningConfig, ReasoningMode
from harness_core.ports.journal import RunJournalPort

_CANARY = "PRIVATE-REASONING-CANARY-7f3a"


def _continuation(ref: str, *, protocol: str = "test.thinking.v1"):
    return scripted_continuation(ref=ref, protocol=protocol, reasoning=_CANARY)


def _final(content: str, *, continuation=None) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
        provider_continuation=continuation,
    )


def _invoke(proposals: Sequence[ToolProposal], *, continuation=None) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=tuple(proposals)),
        finish_reason=FinishReason.TOOL_PROPOSALS,
        provider_continuation=continuation,
    )


def _proposal(proposal_id: str, query: str = "科幻") -> ToolProposal:
    return ToolProposal(
        proposal_id=proposal_id,
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": query},
    )


def _reasoning_model(turns: Sequence[ScriptedTurn], *, stream: bool = True) -> ScriptedModel:
    capabilities = fake_reasoning_capabilities()
    if not stream:
        capabilities = replace(capabilities, supports_stream=False)
    return ScriptedModel(
        provider_id="fake-reasoning",
        model_id="fake-reasoning-1",
        turns=tuple(turns),
        capabilities=capabilities,
    )


class _InferOnlyModel:
    """Expose the scripted model without streaming so non-stream commits are used."""

    def __init__(self, model: ScriptedModel) -> None:
        self._model = model

    @property
    def provider_id(self) -> str:
        return self._model.provider_id

    @property
    def capabilities(self):
        return replace(self._model.capabilities, supports_stream=False)

    @property
    def requests(self):
        return self._model.requests

    async def infer(self, request):
        return await self._model.infer(request)


class _SimulatedCrash(RuntimeError):
    pass


class _CommitProxy:
    """Proxy one Journal so a commit can fail after it was durably written."""

    def __init__(self, journal: RunJournalPort, *, fail_after_model_completed: bool) -> None:
        self._journal = journal
        self._fail_after = fail_after_model_completed
        self._tripped = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._journal, name)

    async def commit(self, commit: JournalCommit) -> None:
        await self._journal.commit(commit)
        if (
            self._fail_after
            and not self._tripped
            and any(event.event_type == EventType.MODEL_COMPLETED for event in commit.events)
        ):
            self._tripped = True
            raise _SimulatedCrash("process stopped after committed model response")


class _DisconnectingModel:
    """Streams a partial text delta, then reports an interrupted response."""

    def __init__(self) -> None:
        self.capabilities = fake_reasoning_capabilities()
        self.provider_id = "fake-reasoning"
        self.requests = []

    async def infer(self, request):  # pragma: no cover - streaming path expected
        raise AssertionError("infer must not be used when streaming is supported")

    async def stream_control(self, request) -> AsyncIterator[ModelStreamFact]:
        self.requests.append(request)
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="fake-reasoning",
            ordered_offset=0,
        )
        yield ModelTextDelta(
            model_call_id=request.model_call_id,
            text="partial",
            ordered_offset=1,
        )
        yield ModelStreamFailed(
            model_call_id=request.model_call_id,
            error_code="provider_response_incomplete",
            ordered_offset=2,
        )

    async def stream(self, request):  # pragma: no cover - Runtime uses stream_control
        async for event in self.stream_control(request):
            yield event


def _assistant(messages: Sequence[ContextMessage]) -> ContextMessage:
    return next(message for message in messages if message.role is MessageRole.ASSISTANT)


def _tool(messages: Sequence[ContextMessage]) -> ContextMessage:
    return next(message for message in messages if message.role is MessageRole.TOOL)


def _continuation_refs(request) -> set[str]:
    return {continuation.ref for continuation in request.continuations}


def _assert_no_reasoning_canary(outcome) -> None:
    serialized = json.dumps([event.to_dict() for event in outcome.events], ensure_ascii=False)
    assert _CANARY not in serialized
    assert "reasoning_content" not in serialized


def test_streaming_final_answer_persists_private_continuation_only() -> None:
    async def scenario() -> None:
        continuation = _continuation("call-1")
        model = _reasoning_model([_final("done", continuation=continuation)])
        harness = make_runtime(model=model)

        outcome = await harness.runtime.run(
            make_run_request(),
            make_context(run_id="run-reasoning-final"),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(model.requests) == 1
        request = model.requests[0]
        assert request.reasoning.mode is ReasoningMode.AUTO
        assert request.continuations == ()
        assert request.messages  # a snapshot-backed request still carries messages

        stored = await harness.journal.load_latest_provider_continuation("run-reasoning-final")
        assert stored is not None
        assert stored.model_call_id == request.model_call_id
        assert stored.continuation.ref == continuation.ref
        assert stored.continuation.protocol == "test.thinking.v1"
        _assert_no_reasoning_canary(outcome)

    asyncio.run(scenario())


def test_streaming_tool_round_preserves_native_exchange_and_latest_continuation() -> None:
    async def scenario() -> None:
        first = _continuation("call-1")
        second = _continuation("call-2")
        model = _reasoning_model(
            [
                _invoke([_proposal("call-1")], continuation=first),
                _final("找到一部科幻动画。", continuation=second),
            ]
        )
        tool = FakeReadOnlySearchTool()
        harness = make_runtime(model=model, tool=tool)

        outcome = await harness.runtime.run(
            make_run_request(),
            make_context(run_id="run-reasoning-tools"),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert [invocation.capability_id for invocation in tool.invocations] == ["anime"]
        assert len(model.requests) == 2
        second_request = model.requests[1]
        assert first.ref in _continuation_refs(second_request)
        assistant = _assistant(second_request.messages)
        assert assistant.assistant_tool_calls[0].call_id == "call-1"
        assert assistant.continuation_ref == first.ref
        tool_message = _tool(second_request.messages)
        assert tool_message.tool_call_id == "call-1"
        assert tool_message.source.kind is SourceKind.TOOL_RESULT
        assert second_request.messages.index(assistant) < second_request.messages.index(
            tool_message
        )

        stored = await harness.journal.load_latest_provider_continuation("run-reasoning-tools")
        assert stored is not None
        assert stored.model_call_id == second_request.model_call_id
        assert stored.continuation.ref == second.ref
        _assert_no_reasoning_canary(outcome)

    asyncio.run(scenario())


def test_parallel_tool_calls_keep_call_ids_and_order() -> None:
    async def scenario() -> None:
        model = _reasoning_model(
            [
                _invoke(
                    [_proposal("call-a", "科幻"), _proposal("call-b", "治愈")],
                    continuation=_continuation("call-a-b"),
                ),
                _final("两部都推荐。", continuation=_continuation("call-final")),
            ]
        )
        tool = FakeReadOnlySearchTool()
        harness = make_runtime(model=model, tool=tool)

        outcome = await harness.runtime.run(
            make_run_request(),
            make_context(run_id="run-reasoning-parallel"),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(tool.invocations) == 2
        second_request = model.requests[1]
        assistant = _assistant(second_request.messages)
        assert [call.call_id for call in assistant.assistant_tool_calls] == ["call-a", "call-b"]
        tool_messages = [
            message for message in second_request.messages if message.role is MessageRole.TOOL
        ]
        assert [message.tool_call_id for message in tool_messages] == ["call-a", "call-b"]
        assert len(tool_messages) == 2

    asyncio.run(scenario())


def test_history_assistant_reasoning_replays_with_catalog_and_ref() -> None:
    async def scenario() -> None:
        history = (
            ContextMessage(
                role=MessageRole.ASSISTANT,
                content="上一轮回答",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="entry-1"),
                continuation_ref="entry-1",
            ),
        )
        model = _reasoning_model([_final("continued", continuation=_continuation("call-2"))])
        harness = make_runtime(model=model, reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED))
        catalog = {"entry-1": _continuation("entry-1")}

        outcome = await harness.runtime.run(
            make_run_request(),
            make_context(run_id="run-reasoning-history"),
            history=history,
            continuations=catalog,
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        request = model.requests[0]
        assistant = _assistant(request.messages)
        assert assistant.continuation_ref == "entry-1"
        assert "entry-1" in _continuation_refs(request)

    asyncio.run(scenario())


def test_history_without_continuation_is_degraded_not_fabricated() -> None:
    async def scenario() -> None:
        history = (
            ContextMessage(
                role=MessageRole.ASSISTANT,
                content="旧会话回答",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="entry-old"),
            ),
        )
        model = _reasoning_model([_final("new answer", continuation=_continuation("call-2"))])
        harness = make_runtime(model=model, reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED))

        outcome = await harness.runtime.run(
            make_run_request(),
            make_context(run_id="run-reasoning-old-history"),
            history=history,
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        request = model.requests[0]
        degraded = next(
            message
            for message in request.messages
            if message.role is MessageRole.USER and "旧会话回答" in message.content
        )
        assert degraded.content.startswith(
            "[continuation unavailable; prior assistant answer follows as data]\n"
        )
        assert degraded.trust is TrustLabel.UNTRUSTED_DATA
        assert all(
            message.continuation_ref is None
            for message in request.messages
            if message.role is MessageRole.ASSISTANT
        ) or not any(message.role is MessageRole.ASSISTANT for message in request.messages)
        _assert_no_reasoning_canary(outcome)

    asyncio.run(scenario())


def test_incompatible_continuation_protocol_is_degraded() -> None:
    async def scenario() -> None:
        history = (
            ContextMessage(
                role=MessageRole.ASSISTANT,
                content="外部 provider 回答",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="entry-x"),
                continuation_ref="entry-x",
            ),
        )
        model = _reasoning_model([_final("answer", continuation=_continuation("call-2"))])
        harness = make_runtime(model=model, reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED))
        catalog = {"entry-x": _continuation("entry-x", protocol="other.provider.v1")}

        outcome = await harness.runtime.run(
            make_run_request(),
            make_context(run_id="run-reasoning-switch"),
            history=history,
            continuations=catalog,
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        request = model.requests[0]
        assert any(
            message.content.startswith("[continuation unavailable;") for message in request.messages
        )
        assistant = [
            message for message in request.messages if message.role is MessageRole.ASSISTANT
        ]
        assert all(message.continuation_ref is None for message in assistant)

    asyncio.run(scenario())


def test_continuation_from_a_different_provider_is_degraded() -> None:
    async def scenario() -> None:
        history = (
            ContextMessage(
                role=MessageRole.ASSISTANT,
                content="prior provider answer",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="entry-provider"),
                continuation_ref="entry-provider",
            ),
        )
        model = _reasoning_model([_final("answer", continuation=_continuation("call-new"))])
        harness = make_runtime(model=model, reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED))
        catalog = {
            "entry-provider": replace(
                _continuation("entry-provider"),
                provider_id="different-provider",
                payload_digest=None,
            )
        }

        outcome = await harness.runtime.run(
            make_run_request(),
            make_context(run_id="run-reasoning-provider-switch"),
            history=history,
            continuations=catalog,
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert any(
            message.content.startswith("[continuation unavailable;")
            for message in model.requests[0].messages
        )

    asyncio.run(scenario())


def test_blank_final_answer_fails_the_run() -> None:
    async def scenario() -> None:
        model = _reasoning_model([_final("  \n")])
        harness = make_runtime(model=model)

        outcome = await harness.runtime.run(
            make_run_request(), make_context(run_id="run-blank-final")
        )

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.state.terminal_error == "empty_final_answer"
        assert outcome.final_answer is None

    asyncio.run(scenario())


def test_thinking_disabled_keeps_legacy_observation_projection() -> None:
    async def scenario() -> None:
        model = _reasoning_model(
            [
                _invoke([_proposal("call-1")], continuation=_continuation("call-1")),
                _final("plain answer", continuation=_continuation("call-2")),
            ],
            stream=False,
        )
        harness = make_runtime(model=model, reasoning=ReasoningConfig(mode=ReasoningMode.DISABLED))

        outcome = await harness.runtime.run(
            make_run_request(),
            make_context(run_id="run-reasoning-disabled"),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        second_request = model.requests[1]
        assert second_request.reasoning.mode is ReasoningMode.DISABLED
        assert all(message.role is not MessageRole.ASSISTANT for message in second_request.messages)
        assert all(message.role is not MessageRole.TOOL for message in second_request.messages)
        assert any(
            message.source.kind is SourceKind.TOOL_RESULT for message in second_request.messages
        )
        stored = await harness.journal.load_latest_provider_continuation("run-reasoning-disabled")
        assert stored is None

    asyncio.run(scenario())


def test_restart_after_committed_model_response_does_not_reexecute_tools(tmp_path) -> None:
    async def scenario() -> None:
        journal_path = tmp_path / "reasoning-restart.sqlite3"
        context = make_context(run_id="run-reasoning-restart")
        tool = FakeReadOnlySearchTool()
        first_model = _reasoning_model(
            [
                _invoke([_proposal("call-1")], continuation=_continuation("call-1")),
            ],
            stream=False,
        )
        with SQLiteRunJournal(journal_path) as journal:
            crashing = make_runtime(
                model=first_model,
                tool=tool,
                journal=_CommitProxy(journal, fail_after_model_completed=True),
            )
            with pytest.raises(_SimulatedCrash, match="after committed model response"):
                await crashing.runtime.run(make_run_request(), context)

            assert len(first_model.requests) == 1
            assert not tool.invocations
            state = await journal.load_run(context.run_id)
            assert state is not None
            assert state.status is RunStatus.RUNNING
            durable = await journal.load_latest_provider_continuation(context.run_id)
            assert durable is not None
            assert durable.model_call_id == first_model.requests[0].model_call_id
            checkpoint = await journal.load_checkpoint(context.run_id)
            assert checkpoint is not None

        resumed_model = _reasoning_model(
            [_final("resumed answer", continuation=_continuation("call-final"))],
            stream=False,
        )
        resumed = make_runtime(
            model=resumed_model,
            tool=tool,
            journal=SQLiteRunJournal(journal_path),
        )
        try:
            outcome = await resumed.runtime.resume(make_run_request(), context)
            latest = await resumed.journal.load_latest_provider_continuation(context.run_id)
        finally:
            resumed.journal.close()

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(tool.invocations) == 1
        assert len(resumed_model.requests) == 1
        assert latest is not None
        assert latest.model_call_id == resumed_model.requests[0].model_call_id
        resumed_request = resumed_model.requests[0]
        assert any(
            message.source.kind is SourceKind.TOOL_RESULT for message in resumed_request.messages
        )

    asyncio.run(scenario())


def test_interrupted_stream_does_not_persist_a_partial_continuation() -> None:
    async def scenario() -> None:
        model = _DisconnectingModel()
        tool = FakeReadOnlySearchTool()
        harness = make_runtime(model=model, tool=tool)

        outcome = await harness.runtime.run(
            make_run_request(),
            make_context(run_id="run-reasoning-interrupted"),
        )

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.state.terminal_error == "provider_response_incomplete"
        assert model.requests
        assert (
            await harness.journal.load_latest_provider_continuation("run-reasoning-interrupted")
            is None
        )
        assert not tool.invocations

    asyncio.run(scenario())


def test_continuation_tokens_are_budgeted_and_history_ref_survives_compaction() -> None:
    async def scenario() -> None:
        long_answer = "长篇历史回答。" * 200
        history = (
            ContextMessage(
                role=MessageRole.USER,
                content="之前的问题",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="entry-q"),
            ),
            ContextMessage(
                role=MessageRole.ASSISTANT,
                content=long_answer,
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="entry-a"),
                continuation_ref="entry-a",
            ),
        )
        model = _reasoning_model([_final("answer", continuation=_continuation("call-2"))])
        harness = make_runtime(
            model=model,
            definitions=(),
            reasoning=ReasoningConfig(mode=ReasoningMode.ENABLED),
            context_limit=3000,
        )
        catalog = {"entry-a": _continuation("entry-a")}

        outcome = await harness.runtime.run(
            make_run_request(),
            make_context(run_id="run-reasoning-budget"),
            history=history,
            continuations=catalog,
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        snapshot = outcome.snapshots[0]
        metadata = snapshot.build_metadata
        assert metadata["continuation_tokens"] > 0
        assert "entry-a" in metadata["continuation_ref_tokens"]
        history_blocks = [
            block for block in snapshot.blocks if block.source.kind is SourceKind.SESSION_HISTORY
        ]
        assert history_blocks
        assert any(block.continuation_ref == "entry-a" for block in history_blocks)
        assert all(block.role is not MessageRole.TOOL for block in history_blocks)

    asyncio.run(scenario())


__all__ = []
