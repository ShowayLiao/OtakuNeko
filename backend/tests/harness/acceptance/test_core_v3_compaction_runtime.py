"""C4 同 Run 压缩闭环与 C2 压缩事件的 Runtime 端到端验收。"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.harness.batch02_support import make_budget, make_run_request, make_runtime
from tests.harness.support import FIXED_NOW

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.service import SessionService
from harness_application.sessions.transcript import InMemoryTranscript
from harness_core.contracts.context import ContextSummaryRequest, SourceKind
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"session:read", "anime:read"}),
        capability_allowlist=frozenset({"anime"}),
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


def _search_turn(query: str) -> ScriptedTurn:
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
    )


def _summary_turn() -> ScriptedTurn:
    return _turn(
        "## Current Goal\nContinue the long task.\n"
        "## User Constraints\nKeep precise historical facts.\n"
        "## Completed Work\nReviewed earlier turns."
    )


def _model(turns: tuple[ScriptedTurn, ...]) -> ScriptedModel:
    return ScriptedModel(
        provider_id="c4-fake",
        model_id="c4-script",
        turns=turns,
        capabilities=replace(fake_model_capabilities(), supports_stream=False),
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


def _compaction_events(events, event_type: EventType) -> list:
    return [event for event in events if str(event.event_type) == event_type.value]


def _summary_request(entries) -> ContextSummaryRequest:
    """ADR-0032：应用层不再按条数阈值自动请求摘要，测试显式注入请求。"""

    return ContextSummaryRequest(
        summary_version=1,
        source_version=SessionContextProjection._entries_version(entries),
        entry_refs=tuple(entry.entry_id for entry in entries),
        source_messages=tuple(entry.as_context_message() for entry in entries),
    )


def test_summary_within_run_removes_covered_history_from_next_snapshot() -> None:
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

        entries = tuple(transcript.snapshot(session.session_id))
        projection = service._context_projection.project(  # type: ignore[attr-defined]
            session.session_id, entries
        )
        assert projection.summary_request is None
        outcome = await harness.runtime.run(
            make_run_request(
                session_id=session.session_id,
                client_request_id="c4-same-run",
                text="继续当前任务",
            ),
            identity.execution_context(
                run_id="c4-same-run",
                trace_id="c4-same-run-trace",
                session_id=session.session_id,
            ),
            history=projection.messages,
            summary_request=_summary_request(entries),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "final answer after compaction"
        # 主模型调用 #1、工具结果后的摘要调用、摘要后的主模型调用 #2。
        assert len(outcome.model_requests) == 3
        assert outcome.context_summary is not None

        covered = set(outcome.context_summary.entry_refs)
        assert covered

        _, summary_request, resumed_request = outcome.model_requests
        summary_refs = {message.source.ref_id for message in summary_request.messages}
        assert any(ref.startswith("summary-request:") for ref in summary_refs)
        resumed_history_refs = {
            message.source.ref_id
            for message in resumed_request.messages
            if message.source.kind is SourceKind.SESSION_HISTORY
        }
        # 新 Snapshot 不再注入被摘要覆盖的旧正文，但仍保留摘要与近期原文。
        assert not (covered & resumed_history_refs)
        assert any(
            message.source.kind is SourceKind.SESSION_SUMMARY
            for message in resumed_request.messages
        )
        assert "conversation fact 0 reference-0" not in {
            message.content for message in resumed_request.messages
        }
        # 原始 Transcript 未被压缩改写。
        raw = transcript.snapshot(session.session_id)
        assert any(entry.content == "conversation fact 0 reference-0" for entry in raw)
        # 压缩边界丢弃不适用的 Provider continuation，并在 Snapshot 中留下安全 warning。
        assert any("continuation_degraded" in snapshot.warnings for snapshot in outcome.snapshots)

        events = outcome.events
        started = _compaction_events(events, EventType.CONTEXT_COMPACTION_STARTED)
        progress = _compaction_events(events, EventType.CONTEXT_COMPACTION_PROGRESS)
        completed = _compaction_events(events, EventType.CONTEXT_COMPACTION_COMPLETED)
        assert len(started) == 1
        assert len(progress) == 1
        # 首个 Snapshot 的确定性裁剪是否发生取决于工具体预算；这里只要求
        # 至多 1 次 extractive 完成，且本次 Run 的 LLM 摘要完成恰好 1 次。
        extractive = [
            event for event in completed if event.payload.get("strategy") == "extractive-v1"
        ]
        summaries = [
            event for event in completed if event.payload.get("strategy") == "llm-summary-v1"
        ]
        assert len(extractive) <= 1
        assert len(summaries) == 1
        payload = summaries[0].payload
        assert payload["operation_id"].startswith("cmp:")
        assert payload["entry_count"] == len(covered)
        assert isinstance(payload["estimated_tokens_before"], int)
        assert isinstance(payload["estimated_tokens_after"], int)
        assert payload["estimated_tokens_after"] < payload["estimated_tokens_before"]
        assert payload["model_call_id"] == outcome.context_summary.model_call_id
        assert "Current Goal" not in repr(payload)
        assert "conversation fact" not in repr(payload)
        assert set(payload) <= {
            "operation_id",
            "strategy",
            "phase",
            "ordinal",
            "summary_version",
            "estimated_tokens_before",
            "estimated_tokens_after",
            "entry_count",
            "duration_ms",
            "error_code",
            "model_call_id",
        }

    asyncio.run(scenario())


@pytest.mark.parametrize("inflated", [0, 6000, 17000])
def test_proactive_summary_is_requested_before_the_snapshot_exhausts_history(inflated: int) -> None:
    async def scenario() -> None:
        model = _model(
            (
                _turn("seed answer 0 " + "x" * 320),
                _turn("seed answer 1 " + "x" * 320),
                _turn("seed answer 2 " + "x" * 320),
                _search_turn("科幻"),
                _turn("x" * inflated) if inflated else _summary_turn(),
                _turn("answer after proactive compaction"),
            )
        )
        harness = make_runtime(
            model=model,
            context_limit=3_000,
            budget=make_budget(
                max_model_calls=8,
                max_tool_calls=4,
                max_input_tokens=60_000,
                max_steps=12,
            ),
        )
        service = _service(harness)
        transcript = service._transcript  # type: ignore[attr-defined]
        identity = _identity()
        session = service.create_session(identity)
        for index in range(3):
            seeded = await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id=f"proactive-seed-{index}",
                    text=f"seed turn {index} " + "y" * 320,
                ),
            )
            assert seeded.state.status is RunStatus.SUCCEEDED

        outcome = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="c4-proactive",
                text="继续并保留精确事实",
            ),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        if inflated:
            assert outcome.context_summary is None
            assert transcript.load_summary(session.session_id) is None
            assert outcome.final_answer.content == "answer after proactive compaction"
            return
        if outcome.context_summary is None:
            raise AssertionError(
                "proactive summary was not requested; "
                f"requests={len(outcome.model_requests)} snapshots={len(outcome.snapshots)}"
            )
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "answer after proactive compaction"
        assert len(outcome.model_requests) == 3
        _, summary_request, resumed_request = outcome.model_requests
        assert any(
            message.source.ref_id.startswith("summary-request:")
            for message in summary_request.messages
        )
        started = _compaction_events(outcome.events, EventType.CONTEXT_COMPACTION_STARTED)
        completed = _compaction_events(outcome.events, EventType.CONTEXT_COMPACTION_COMPLETED)
        assert len(started) == 1
        # Ctx-P5：确定性 Snip/Collapse 也会产生 extractive 完成事件；本 Run 的 LLM
        # 摘要完成仍必须恰好 1 次，确定性裁剪至多 1 次。
        extractive = [
            event for event in completed if event.payload.get("strategy") == "extractive-v1"
        ]
        summaries = [
            event for event in completed if event.payload.get("strategy") == "llm-summary-v1"
        ]
        assert len(extractive) <= 1
        assert len(summaries) == 1
        assert started[0].payload["strategy"] == "llm-summary-v1"
        assert started[0].payload["entry_count"] == len(outcome.context_summary.entry_refs)
        saved = transcript.load_summary(session.session_id)
        assert saved is not None
        resumed_history_refs = {
            message.source.ref_id
            for message in resumed_request.messages
            if message.source.kind is SourceKind.SESSION_HISTORY
        }
        assert not (set(saved.covered_entry_refs) & resumed_history_refs)
        assert any(
            message.source.kind is SourceKind.SESSION_SUMMARY
            for message in resumed_request.messages
        )
        # The Runtime-originated request must use the same canonical entry hash as the
        # application projection, otherwise a later Run can never prove the saved summary
        # current and would re-summarize (or drop) the same history.
        covered_entries = tuple(
            entry
            for entry in transcript.snapshot(session.session_id)
            if entry.entry_id in set(saved.covered_entry_refs)
        )
        assert saved.source_version == service._context_projection._entries_version(covered_entries)

    asyncio.run(scenario())


def test_proactive_summary_yields_the_last_model_call_to_the_final_answer() -> None:
    """With one model call left, an internal summary must not consume the answer opportunity."""

    async def scenario() -> None:
        model = _model(
            (
                _turn("seed answer 0 " + "x" * 320),
                _turn("seed answer 1 " + "x" * 320),
                _turn("seed answer 2 " + "x" * 320),
                _search_turn("科幻"),
                _turn("final answer after budget yield"),
            )
        )
        harness = make_runtime(
            model=model,
            context_limit=3_000,
            budget=make_budget(
                max_model_calls=2,
                max_tool_calls=4,
                max_input_tokens=60_000,
                max_steps=8,
            ),
        )
        service = _service(harness)
        identity = _identity()
        session = service.create_session(identity)
        for index in range(3):
            seeded = await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id=f"budget-yield-seed-{index}",
                    text=f"seed turn {index} " + "y" * 320,
                ),
            )
            assert seeded.state.status is RunStatus.SUCCEEDED

        outcome = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="c4-proactive-budget-yield",
                text="继续并保留精确事实",
            ),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.context_summary is None
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "final answer after budget yield"
        assert len(outcome.model_requests) == 2
        started = _compaction_events(outcome.events, EventType.CONTEXT_COMPACTION_STARTED)
        assert started == []

    asyncio.run(scenario())


def test_application_projection_does_not_request_summary_on_run_path() -> None:
    """ADR-0032：应用层投影不再按 backlog 自动请求摘要。"""

    async def scenario() -> None:
        seed_turns = tuple(_turn(f"seed answer {index} " + "x" * 320) for index in range(9))
        model = _model(
            (
                *seed_turns,
                _search_turn("科幻"),
                _turn("final answer without projection summary"),
            )
        )
        harness = make_runtime(
            model=model,
            context_limit=4_096,
            budget=make_budget(
                max_model_calls=2,
                max_tool_calls=4,
                max_input_tokens=60_000,
                max_steps=8,
            ),
        )
        service = _service(harness)
        identity = _identity()
        session = service.create_session(identity)
        for index in range(9):
            seeded = await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id=f"projection-no-summary-seed-{index}",
                    text=f"seed turn {index} " + "y" * 320,
                ),
            )
            assert seeded.state.status is RunStatus.SUCCEEDED

        transcript = service._transcript  # type: ignore[attr-defined]
        projection = service._context_projection.project(  # type: ignore[attr-defined]
            session.session_id, transcript.snapshot(session.session_id)
        )
        assert projection.summary_request is None

        outcome = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="c4-projection-no-summary",
                text="继续并保留精确事实",
            ),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.context_summary is None
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "final answer without projection summary"
        assert len(outcome.model_requests) == 2
        assert _compaction_events(outcome.events, EventType.CONTEXT_COMPACTION_STARTED) == []
        assert _compaction_events(outcome.events, EventType.CONTEXT_COMPACTION_FAILED) == []

    asyncio.run(scenario())


__all__ = [
    "test_application_projection_does_not_request_summary_on_run_path",
    "test_proactive_summary_is_requested_before_the_snapshot_exhausts_history",
    "test_proactive_summary_yields_the_last_model_call_to_the_final_answer",
    "test_summary_within_run_removes_covered_history_from_next_snapshot",
]
