"""C1：摘要保存与最终回复落盘解耦，最坏情况下最终回复仍可恢复。"""

from __future__ import annotations

import asyncio
from dataclasses import replace

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_budget

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.service import SessionService
from harness_application.sessions.transcript import InMemoryTranscript
from harness_core.contracts.context import ContextSummaryRequest, MessageRole
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
)


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"session:read"}),
        capability_allowlist=frozenset(),
        policy_version="policy-1",
    )


def _turn(content: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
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


def test_summary_save_failure_keeps_final_reply_and_is_diagnosable() -> None:
    async def scenario() -> None:
        # 5 个真实种子 Run 产生 10 条已提交历史，第 6 个 Run 触发一次摘要调用。
        model = ScriptedModel(
            provider_id="c1-summary",
            model_id="summary-failure-script",
            turns=(
                _turn("seed answer 1"),
                _turn("seed answer 2"),
                _turn("seed answer 3"),
                _turn("seed answer 4"),
                _turn("seed answer 5"),
                _turn("condensed summary of the conversation"),
                _turn("durable final answer"),
                _turn("condensed summary retry"),
                _turn("second durable answer"),
            ),
            capabilities=fake_model_capabilities(),
        )
        harness = make_runtime(
            model=model,
            budget=make_budget(max_model_calls=3, max_input_tokens=20_000),
        )
        transcript = InMemoryTranscript()
        counter = iter(range(1, 1000))
        service = SessionService(
            runtime=harness.runtime,
            journal=harness.journal,
            transcript=transcript,
            id_factory=lambda prefix: f"{prefix}-{next(counter)}",
            clock=lambda: FIXED_NOW,
        )
        identity = _identity()
        session = service.create_session(identity)
        for index in range(1, 6):
            seeded = await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id=f"summary-seed-{index}",
                    text=f"conversation fact {index} reference-{index}",
                ),
            )
            assert seeded.state.status.value == "succeeded"

        save_attempts: list[int] = []

        _inject_summary_request(service)

        def _failing_save(*args: object, **kwargs: object) -> None:
            save_attempts.append(1)
            raise RuntimeError("summary store unavailable")

        service._context_projection.save_summary = _failing_save  # type: ignore[method-assign]

        outcome = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="summary-failure-run",
            ),
        )
        assert outcome.state.status.value == "succeeded"
        assert outcome.context_summary is not None
        assert outcome.final_answer is not None
        assert save_attempts == [1]

        entries = transcript.snapshot(session.session_id)
        assistant_entries = [
            entry
            for entry in entries
            if entry.role is MessageRole.ASSISTANT and entry.run_id == outcome.state.run_id
        ]
        assert len(assistant_entries) == 1
        assert assistant_entries[0].entry_id == f"{outcome.state.run_id}:assistant"
        assert assistant_entries[0].content == outcome.final_answer.content

        failures = service.summary_persistence_failures
        assert failures[(session.session_id, outcome.context_summary.summary_version)] == (
            "RuntimeError"
        )

        durable = await harness.journal.load_final_answer(outcome.state.run_id)
        assert durable is not None
        assert durable.content == outcome.final_answer.content

        # 修复保存路径后（相当于下一次 Run 携带重试），摘要重新落盘并从诊断表中移除。
        service._context_projection.save_summary = SessionContextProjection(transcript).save_summary  # type: ignore[method-assign]
        second = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="summary-retry-run",
            ),
        )
        assert second.state.status.value == "succeeded"
        assert second.context_summary is not None
        assert service.summary_persistence_failures == {}
        stored_summary = transcript.load_summary(session.session_id)
        assert stored_summary is not None
        assert stored_summary.model_call_id == second.context_summary.model_call_id

    asyncio.run(scenario())
