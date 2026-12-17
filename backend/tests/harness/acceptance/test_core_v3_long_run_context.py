"""C5.4 长程上下文场景验收：100+ 轮、超限工具结果回读、精确历史恢复、有界压缩、失效与多窗口。

这些测试只使用离线 Fake/Scripted Model 与 InMemory 存储，每个场景独立构造，
不依赖执行顺序或真实网络。参考 ``test_core_v3_compaction_runtime.py`` 与
``test_core_v3_compaction_recovery.py`` 的装配方式。
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.harness.batch02_support import make_budget, make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_context, make_invocation

from harness_adapters.conversation_search import (
    SessionExpandAdapter,
)
from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_adapters.tool_result_read import (
    TOOL_RESULT_READ_CAPABILITY_ID,
    ToolResultReadAdapter,
)
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.artifacts import SESSION_EXPAND_CAPABILITY_ID
from harness_core.contracts.codec import digest_json
from harness_core.contracts.context import ContextSummaryRequest, MessageRole, SourceKind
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
from harness_core.contracts.tools import ToolStatus

_LONG_RUN_ENTRIES = 100


def _summary_request(
    entries: tuple[TranscriptEntry, ...],
) -> ContextSummaryRequest:
    """按 ADR-0032 手工构造旧版应用层会把 backlog 交给 Runtime 的等价请求。

    应用层不再按条数阈值自动生成摘要请求；测试显式注入请求以覆盖
    Runtime 同 Run 摘要与恢复路径。
    """

    return ContextSummaryRequest(
        summary_version=1,
        source_version=SessionContextProjection._entries_version(entries),
        entry_refs=tuple(entry.entry_id for entry in entries),
        source_messages=tuple(entry.as_context_message() for entry in entries),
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
                    proposal_id=f"search-proposal-{query}",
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
        "## Current Goal\nContinue the long-running Session.\n"
        "## User Constraints\nPreserve precise historical facts by reference.\n"
        "## Completed Work\nCompacted earlier turns deterministically."
    )


def _model(*turns: ScriptedTurn) -> ScriptedModel:
    return ScriptedModel(
        provider_id="c5-long-run",
        model_id="c5-long-run-script",
        turns=turns,
        capabilities=replace(fake_model_capabilities(), supports_stream=False),
        per_run=False,
    )


def _seed_script(count: int) -> list[ScriptedTurn]:
    """每个 seed Run 一次模型调用（ADR-0032 下应用层不再自动产生摘要调用）。"""

    return [_turn(f"seed answer {index}") for index in range(1, count + 1)]


def _service(harness, *, transcript: InMemoryTranscript | None = None) -> SessionService:
    counter = iter(range(1, 1000))
    return SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        transcript=transcript if transcript is not None else InMemoryTranscript(),
        id_factory=lambda prefix: f"{prefix}-{next(counter)}",
        clock=lambda: FIXED_NOW,
    )


def _entries(
    count: int = _LONG_RUN_ENTRIES,
    *,
    run_id_prefix: str = "seed-run",
) -> tuple[TranscriptEntry, ...]:
    return tuple(
        TranscriptEntry(
            entry_id=f"entry-{index}",
            run_id=f"{run_id_prefix}-{index}",
            role=MessageRole.USER if index % 2 else MessageRole.ASSISTANT,
            content=f"conversation fact {index} reference-{index}",
        )
        for index in range(1, count + 1)
    )


def _compaction_events(events, event_type: EventType) -> list:
    return [event for event in events if str(event.event_type) == event_type.value]


def _long_total_entries() -> tuple[TranscriptEntry, ...]:
    """100+ 条历史，其中一条远超 600 字符，用来验证按引用读取完整原文。"""

    entries = list(_entries())
    entries[6] = TranscriptEntry(
        entry_id="entry-7",
        run_id="seed-run-7",
        role=MessageRole.ASSISTANT,
        content="early precise fact reference-7 " + "z" * 1_500,
    )
    return tuple(entries)


def test_hundred_turn_session_compacts_and_continues_deterministically() -> None:
    """场景 A：100 轮 Session -> 确定性投影 + LLM 摘要 -> 最终继续。"""

    async def scenario() -> None:
        transcript = InMemoryTranscript()
        transcript.create_session("session-a", owner_ref="user-1", tenant_id="tenant-1")
        for entry in _long_total_entries():
            transcript.append("session-a", entry)
        projection = SessionContextProjection(transcript).project(
            "session-a", transcript.snapshot("session-a")
        )
        assert projection.summary_request is None
        # ADR-0032：应用层不再按条数阈值请求摘要；测试模拟 Runtime 压力候选
        # 覆盖「除最近 8 条以外的旧历史」。
        request = _summary_request(transcript.snapshot("session-a")[:-8])

        model = _model(_search_turn("科幻"), _summary_turn(), _turn("answer after 100 turns"))
        harness = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=FakeReadOnlySearchTool(),
            context_limit=32_768,
            budget=make_budget(
                max_model_calls=6,
                max_tool_calls=4,
                max_input_tokens=60_000,
                max_steps=12,
            ),
        )
        context = make_context(run_id="c5-100-turns", session_id="session-a")
        outcome = await harness.runtime.run(
            make_run_request(session_id="session-a", client_request_id="c5-100-turns"),
            context,
            history=projection.messages,
            summary_request=request,
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "answer after 100 turns"
        assert outcome.context_summary is not None
        # 主模型调用 #1、摘要调用、主模型调用 #2（摘要后继续）。
        assert len(outcome.model_requests) == 3

        first_history = {
            message.source.ref_id
            for message in outcome.model_requests[0].messages
            if message.source.kind is SourceKind.SESSION_HISTORY
        }
        # ADR-0032：投影注入全部未被摘要覆盖的原文，首个快照包含全部 100 条历史。
        assert len(first_history) == _LONG_RUN_ENTRIES
        assert not any(
            message.source.kind is SourceKind.SESSION_INDEX
            for message in outcome.model_requests[0].messages
        )

        _, summary_request, resumed_request = outcome.model_requests
        summary_sources = {message.source.ref_id for message in summary_request.messages}
        assert any(ref.startswith("summary-request:") for ref in summary_sources)
        covered = set(outcome.context_summary.entry_refs)
        assert covered

        resumed_history = {
            message.source.ref_id
            for message in resumed_request.messages
            if message.source.kind is SourceKind.SESSION_HISTORY
        }
        assert not (covered & resumed_history)
        assert any(
            message.source.kind is SourceKind.SESSION_SUMMARY
            for message in resumed_request.messages
        )
        assert "conversation fact 1 reference-1" not in {
            message.content for message in resumed_request.messages
        }
        # 权威 Transcript 不被压缩改写，仍保留 100 条原始历史。
        raw = transcript.snapshot("session-a")
        assert len(raw) == _LONG_RUN_ENTRIES
        assert any(entry.content == "conversation fact 1 reference-1" for entry in raw)

        completed = _compaction_events(outcome.events, EventType.CONTEXT_COMPACTION_COMPLETED)
        summaries = [
            event for event in completed if event.payload.get("strategy") == "llm-summary-v1"
        ]
        assert len(summaries) == 1
        assert summaries[0].payload["model_call_id"] == outcome.context_summary.model_call_id
        assert summaries[0].payload["entry_count"] == len(covered)
        assert "conversation fact" not in repr(summaries[0].payload)

    asyncio.run(scenario())


def test_expand_recovers_precise_early_content_after_compaction() -> None:
    """场景 C：压缩后仍可按 entry_ref 精确取回早期原文（超过 600 字符片段限制）。"""

    async def scenario() -> None:
        transcript = InMemoryTranscript()
        transcript.create_session("session-c", owner_ref="user-1", tenant_id="tenant-1")
        entries = _long_total_entries()
        for entry in entries:
            transcript.append("session-c", entry)
        long_entry = entries[6]
        assert len(long_entry.content) > 600

        projection = SessionContextProjection(transcript).project(
            "session-c", transcript.snapshot("session-c")
        )
        assert projection.summary_request is None
        request = _summary_request(tuple(entries)[:-8])
        model = _model(_search_turn("科幻"), _summary_turn(), _turn("answer after compaction"))
        harness = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=FakeReadOnlySearchTool(),
            context_limit=32_768,
            budget=make_budget(
                max_model_calls=6,
                max_tool_calls=4,
                max_input_tokens=60_000,
                max_steps=12,
            ),
        )
        outcome = await harness.runtime.run(
            make_run_request(session_id="session-c", client_request_id="c5-expand-after"),
            make_context(run_id="c5-expand-after", session_id="session-c"),
            history=projection.messages,
            summary_request=request,
        )
        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.context_summary is not None
        assert long_entry.entry_id in set(outcome.context_summary.entry_refs)

        service = _service(harness, transcript=transcript)
        context = make_context(
            run_id="c5-expand-after",
            session_id="session-c",
            scopes=frozenset({"session:read", "anime:read"}),
        )
        adapter = SessionExpandAdapter(service)
        invocation = make_invocation(
            invocation_id="expand-after-compaction",
            run_id="c5-expand-after",
            capability_id=SESSION_EXPAND_CAPABILITY_ID,
            action_id="expand",
            arguments={"entry_ref": long_entry.entry_id, "offset": 0, "limit": 4_000},
            trusted_scopes=frozenset({"session:read"}),
        )
        result = await adapter.invoke(invocation, context)

        assert result.status is ToolStatus.SUCCEEDED
        assert result.output is not None
        text = str(result.output["text"])
        assert text.startswith("early precise fact reference-7 ")
        assert len(text) > 600
        assert text.strip() == long_entry.content.strip()
        assert result.output["entry_ref"] == long_entry.entry_id
        assert result.output["role"] == "assistant"
        assert result.output["source_version"] == long_entry.source_version
        assert result.output["content_digest"] == long_entry.content_digest
        assert result.output["total_chars"] == len(long_entry.content)
        assert "next_offset" not in result.output

        # 原始 Transcript 内容未因压缩而改变，digest 与读取结果一致。
        stored = {entry.entry_id: entry for entry in transcript.snapshot("session-c")}[
            long_entry.entry_id
        ]
        assert stored.content == long_entry.content
        assert stored.source_version == result.output["source_version"]

    asyncio.run(scenario())


def test_source_invalidation_and_session_deletion_make_old_references_unreadable() -> None:
    """场景 F：来源撤销/会话删除后旧引用不可读。"""

    async def scenario() -> None:
        harness = make_runtime(model=_model(_turn("unused")))
        transcript = InMemoryTranscript()
        transcript.create_session("session-f", owner_ref="user-1", tenant_id="tenant-1")
        entry = TranscriptEntry(
            entry_id="revocable-entry",
            run_id="seed-run-revocable",
            role=MessageRole.USER,
            content="secret early fact " + "q" * 900,
        )
        transcript.append("session-f", entry)
        service = _service(harness, transcript=transcript)
        context = make_context(
            run_id="c5-invalidated",
            session_id="session-f",
            scopes=frozenset({"session:read", "anime:read"}),
        )
        adapter = SessionExpandAdapter(service)
        invocation = make_invocation(
            invocation_id="expand-revocable",
            run_id="c5-invalidated",
            capability_id=SESSION_EXPAND_CAPABILITY_ID,
            action_id="expand",
            arguments={"entry_ref": entry.entry_id, "offset": 0, "limit": 1_000},
            trusted_scopes=frozenset({"session:read"}),
        )

        readable = await adapter.invoke(invocation, context)
        assert readable.status is ToolStatus.SUCCEEDED
        assert readable.output is not None
        assert str(readable.output["text"]).startswith("secret early fact ")

        transcript.invalidate_source(
            "session-f",
            source_id=entry.entry_id,
            source_version=entry.source_version,
            invalidated_at=FIXED_NOW,
        )
        assert (
            await service.expand_transcript_context(
                context, entry_ref=entry.entry_id, offset=0, limit=1_000
            )
            is None
        )
        revoked = await adapter.invoke(invocation, context)
        assert revoked.status is ToolStatus.FAILED
        assert revoked.error_code == "source_not_found"

        # 会话被删除后，即使旧 entry_ref 仍被持有也不可读。
        fresh_transcript = InMemoryTranscript()
        fresh_transcript.create_session(
            "session-f-deleted", owner_ref="user-1", tenant_id="tenant-1"
        )
        deleted_entry = TranscriptEntry(
            entry_id="deleted-entry",
            run_id="seed-run-deleted",
            role=MessageRole.USER,
            content="deleted session fact",
        )
        fresh_transcript.append("session-f-deleted", deleted_entry)
        deleted_service = _service(harness, transcript=fresh_transcript)
        deleted_context = make_context(
            run_id="c5-deleted",
            session_id="session-f-deleted",
            scopes=frozenset({"session:read", "anime:read"}),
        )
        assert (
            await deleted_service.expand_transcript_context(
                deleted_context, entry_ref=deleted_entry.entry_id, offset=0, limit=100
            )
            is not None
        )
        fresh_transcript.delete_session("session-f-deleted")
        with pytest.raises(SessionAccessDenied):
            await deleted_service.expand_transcript_context(
                deleted_context, entry_ref=deleted_entry.entry_id, offset=0, limit=100
            )

    asyncio.run(scenario())


def test_provider_window_is_wired_into_context_builder() -> None:
    """场景 G：不同 Provider 窗口经 ContextBuilder 进入 Snapshot 元数据。"""

    async def scenario() -> None:
        for limit in (2_048, 4_096, 8_192):
            harness = make_runtime(
                model=_model(_turn("window answer")),
                context_limit=limit,
                budget=make_budget(max_model_calls=2, max_input_tokens=16_000),
            )
            outcome = await harness.runtime.run(
                make_run_request(
                    session_id="session-g",
                    client_request_id=f"c5-window-{limit}",
                ),
                make_context(run_id=f"c5-window-{limit}", session_id="session-g"),
            )
            assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
            first = outcome.snapshots[0]
            assert first.build_metadata["model_context_limit"] == limit
            assert outcome.snapshots[0].build_metadata["model_context_limit"] == limit

    asyncio.run(scenario())


def test_multi_tool_results_compact_and_read_back_without_replay() -> None:
    """场景 B：多轮工具结果与长历史累计超过窗口，压缩后按引用回读且不重放工具。"""

    async def scenario() -> None:
        model = _model(
            *_seed_script(10),
            _search_turn("科幻"),
            _summary_turn(),
            _search_turn("攻壳机动队"),
            _search_turn("虫师"),
            _turn("answer after tool-heavy compaction"),
        )
        harness = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=FakeReadOnlySearchTool(),
            context_limit=6_000,
            budget=make_budget(
                max_model_calls=16,
                max_tool_calls=8,
                max_input_tokens=80_000,
                max_output_tokens=8_192,
                max_steps=32,
            ),
        )
        service = _service(harness)
        identity = _identity()
        session = service.create_session(identity)
        for index in range(1, 11):
            seed = await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id=f"c5-b-seed-{index}",
                    text=f"conversation fact {index} reference-{index}",
                ),
            )
            assert seed.state.status is RunStatus.SUCCEEDED, seed.state.terminal_error

        # ADR-0032：应用层不再自动请求摘要。测试显式注入覆盖较早历史的摘要
        # 请求，并先把该 Run 登记到应用层 admission，使工具结果回读仍走真实
        # SessionService（Runtime 直接 run 不会创建 admission 所有者）。
        request = make_run_request(
            session_id=session.session_id,
            client_request_id="c5-b-main",
            text="search several anime with tools",
        )
        entries = tuple(service._transcript.snapshot(session.session_id))
        projection = service._context_projection.project(session.session_id, entries)
        run_id = "run-c5-b-main"
        command = service._create_command(
            identity,
            request,
            run_id,
            profile=service._resolve_request_profile(request),
        )
        await service._admission.reserve(command, run_id=run_id)
        outcome = await harness.runtime.run(
            request,
            identity.execution_context(
                run_id=run_id,
                trace_id="c5-b-trace",
                session_id=session.session_id,
            ),
            history=projection.messages,
            summary_request=_summary_request(entries[:-8]),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "answer after tool-heavy compaction"
        assert outcome.context_summary is not None
        assert len(outcome.model_requests) == 5

        tool = harness.tool
        assert isinstance(tool, FakeReadOnlySearchTool)
        assert len(tool.invocations) == 3
        completed = _compaction_events(outcome.events, EventType.TOOL_COMPLETED)
        assert len(completed) == 3

        # ADR-0032：应用层注入全部未覆盖原文；预算紧张时 Runtime 主动摘要。
        first_messages = outcome.model_requests[0].messages
        recent_history = [
            message
            for message in first_messages
            if message.source.kind is SourceKind.SESSION_HISTORY
        ]
        assert 0 < len(recent_history) <= 20
        assert not any(
            message.source.kind is SourceKind.SESSION_INDEX for message in first_messages
        )
        covered = set(outcome.context_summary.entry_refs)
        assert covered
        assert covered <= {
            entry.entry_id for entry in service._transcript.snapshot(session.session_id)
        }
        resumed_messages = outcome.model_requests[-1].messages
        resumed_kinds = [message.source.kind for message in resumed_messages]
        assert SourceKind.SESSION_SUMMARY in resumed_kinds
        assert not (
            covered
            & {
                message.source.ref_id
                for message in resumed_messages
                if message.source.kind is SourceKind.SESSION_HISTORY
            }
        )
        tool_results = [
            message for message in resumed_messages if message.source.kind is SourceKind.TOOL_RESULT
        ]
        assert len(tool_results) == 3
        assert sum(len(message.content) for message in tool_results) > 0
        summaries = [
            event
            for event in _compaction_events(outcome.events, EventType.CONTEXT_COMPACTION_COMPLETED)
            if event.payload.get("strategy") == "llm-summary-v1"
        ]
        assert len(summaries) == 1

        invocation_ids = [str(event.payload["invocation_id"]) for event in completed]
        assert len(set(invocation_ids)) == 3
        context = identity.execution_context(
            run_id=outcome.state.run_id,
            trace_id="c5-b-trace",
            session_id=session.session_id,
        )
        reader = ToolResultReadAdapter(service)
        for index, invocation_id in enumerate(invocation_ids):
            invocation = make_invocation(
                invocation_id=f"read-{index}",
                run_id=outcome.state.run_id,
                capability_id=TOOL_RESULT_READ_CAPABILITY_ID,
                action_id="read",
                arguments={"invocation_id": invocation_id, "offset": 0, "limit": 4_000},
                trusted_scopes=frozenset({"session:read"}),
            )
            result = await reader.invoke(invocation, context)
            assert result.status is ToolStatus.SUCCEEDED, result.error_code
            assert result.output is not None
            assert result.output["source"] == "journal"
            assert result.output["invocation_id"] == invocation_id
            full_text = str(result.output["text"])
            assert result.output["content_digest"] == digest_json(full_text)
            assert result.output["total_chars"] == len(full_text)
            assert "items" in full_text

            # 分页读取同一份工具结果，逐页拼接必须还原完整原文。
            pages: list[str] = []
            offset = 0
            while True:
                page_invocation = make_invocation(
                    invocation_id=f"read-page-{index}-{offset}",
                    run_id=outcome.state.run_id,
                    capability_id=TOOL_RESULT_READ_CAPABILITY_ID,
                    action_id="read",
                    arguments={
                        "invocation_id": invocation_id,
                        "offset": offset,
                        "limit": 40,
                    },
                    trusted_scopes=frozenset({"session:read"}),
                )
                page = await reader.invoke(page_invocation, context)
                assert page.status is ToolStatus.SUCCEEDED, page.error_code
                assert page.output is not None
                pages.append(str(page.output["text"]))
                next_offset = page.output.get("next_offset")
                if next_offset is None:
                    break
                offset = int(next_offset)
            assert "".join(pages) == full_text

        # 回读只读 Journal/Artifact，不重放原始工具。
        assert len(tool.invocations) == 3

    asyncio.run(scenario())


def test_long_run_compaction_is_bounded_and_tools_do_not_replay() -> None:
    """场景 D：同一 Run 的压缩次数与模型调用有界，工具不重复执行。"""

    async def scenario() -> None:
        model = _model(
            *_seed_script(10),
            _search_turn("科幻"),
            _summary_turn(),
            _search_turn("攻壳机动队"),
            _search_turn("虫师"),
            _search_turn("玲音"),
            _search_turn("星际牛仔"),
            _turn("bounded final answer"),
        )
        harness = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=FakeReadOnlySearchTool(),
            context_limit=8_192,
            budget=make_budget(
                max_model_calls=16,
                max_tool_calls=8,
                max_input_tokens=80_000,
                max_output_tokens=8_192,
                max_steps=32,
            ),
        )
        service = _service(harness)
        identity = _identity()
        session = service.create_session(identity)
        for index in range(1, 11):
            seed = await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id=f"c5-d-seed-{index}",
                    text=f"conversation fact {index} reference-{index}",
                ),
            )
            assert seed.state.status is RunStatus.SUCCEEDED, seed.state.terminal_error

        # ADR-0032：显式注入覆盖 20 条 seed 历史的摘要请求。
        entries = tuple(service._transcript.snapshot(session.session_id))
        projection = service._context_projection.project(session.session_id, entries)
        outcome = await harness.runtime.run(
            make_run_request(
                session_id=session.session_id,
                client_request_id="c5-d-main",
                text="keep using tools within a bounded run",
            ),
            identity.execution_context(
                run_id="c5-d-main",
                trace_id="c5-d-trace",
                session_id=session.session_id,
            ),
            history=projection.messages,
            summary_request=_summary_request(entries),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "bounded final answer"

        tool = harness.tool
        assert isinstance(tool, FakeReadOnlySearchTool)
        assert len(tool.invocations) == 5
        assert len({invocation.invocation_id for invocation in tool.invocations}) == 5
        completed = _compaction_events(outcome.events, EventType.TOOL_COMPLETED)
        assert len(completed) == 5

        started = [
            event
            for event in _compaction_events(outcome.events, EventType.CONTEXT_COMPACTION_STARTED)
            if event.payload.get("strategy") == "llm-summary-v1"
        ]
        completed_summaries = [
            event
            for event in _compaction_events(outcome.events, EventType.CONTEXT_COMPACTION_COMPLETED)
            if event.payload.get("strategy") == "llm-summary-v1"
        ]
        failed = _compaction_events(outcome.events, EventType.CONTEXT_COMPACTION_FAILED)
        # 同一 Run 的连续压缩尝试有界（最多 3 次），不会无限重试。
        assert 1 <= len(started) <= 3
        assert len(completed_summaries) <= 3
        assert len(failed) <= 3
        assert len(outcome.model_requests) == 7
        # 压缩未导致工具重放：每个工具恰好一次。
        assert outcome.context_summary is not None

    asyncio.run(scenario())


__all__ = [
    "test_expand_recovers_precise_early_content_after_compaction",
    "test_hundred_turn_session_compacts_and_continues_deterministically",
    "test_long_run_compaction_is_bounded_and_tools_do_not_replay",
    "test_multi_tool_results_compact_and_read_back_without_replay",
    "test_provider_window_is_wired_into_context_builder",
    "test_source_invalidation_and_session_deletion_make_old_references_unreadable",
]
