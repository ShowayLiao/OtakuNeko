"""C1：Session 原文按引用分页展开（授权、越权拒绝、撤销后不可读）。"""

from __future__ import annotations

import asyncio

import pytest
from tests.harness.batch02_support import make_runtime
from tests.harness.support import FIXED_NOW, make_invocation

from harness_adapters.conversation_search import (
    SessionExpandAdapter,
    session_expand_definition,
)
from harness_adapters.fakes.models import FakeModelB
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.artifacts import SESSION_EXPAND_CAPABILITY_ID
from harness_core.contracts.context import MessageRole
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import ToolStatus

ORIGINAL_TEXT = "".join(f"line-{index:03d} conversation-fact-{index:03d}\n" for index in range(200))


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"session:read"}),
        capability_allowlist=frozenset({SESSION_EXPAND_CAPABILITY_ID}),
        policy_version="policy-1",
    )


def _context(identity: AuthenticatedIdentity, session_id: str) -> ExecutionContext:
    return identity.execution_context(
        run_id="expand-run",
        trace_id="expand-trace",
        session_id=session_id,
    )


def _invocation(context: ExecutionContext, arguments: dict[str, object]):
    return make_invocation(
        invocation_id="expand-invocation",
        run_id=context.run_id,
        capability_id=SESSION_EXPAND_CAPABILITY_ID,
        action_id="expand",
        arguments=arguments,
        trusted_scopes=frozenset({"session:read"}),
    )


def test_session_expand_returns_authorized_raw_slices_with_provenance() -> None:
    async def scenario() -> None:
        transcript = InMemoryTranscript()
        transcript.create_session("session-expand", owner_ref="user-1", tenant_id="tenant-1")
        entry = TranscriptEntry(
            entry_id="long-entry",
            run_id="seed-run",
            role=MessageRole.USER,
            content=ORIGINAL_TEXT,
        )
        transcript.append("session-expand", entry)
        runtime = make_runtime(model=FakeModelB())
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )
        identity = _identity()
        context = _context(identity, "session-expand")
        definition = session_expand_definition()
        assert definition.capability_id == SESSION_EXPAND_CAPABILITY_ID
        assert set(definition.input_schema["properties"]) == {"entry_ref", "offset", "limit"}
        assert definition.input_schema["additionalProperties"] is False
        adapter = SessionExpandAdapter(service)

        result = await adapter.invoke(
            _invocation(
                context,
                {"entry_ref": "long-entry", "offset": 600, "limit": 1000},
            ),
            context,
        )
        assert result.status is ToolStatus.SUCCEEDED
        assert result.output is not None
        assert result.output["text"] == ORIGINAL_TEXT[600:1600]
        assert result.output["offset"] == 600
        assert result.output["next_offset"] == 1600
        assert result.output["total_chars"] == len(ORIGINAL_TEXT)
        assert result.output["source_version"] == entry.source_version
        assert result.output["content_digest"] == entry.content_digest
        assert result.output["role"] == "user"

        last = await adapter.invoke(
            _invocation(
                context,
                {"entry_ref": "long-entry", "offset": len(ORIGINAL_TEXT), "limit": 100},
            ),
            context,
        )
        assert last.status is ToolStatus.SUCCEEDED
        assert last.output is not None
        assert last.output["text"] == ""
        assert "next_offset" not in last.output

        extra = await adapter.invoke(
            _invocation(
                context,
                {"entry_ref": "long-entry", "offset": 0, "limit": 100, "session_id": "other"},
            ),
            context,
        )
        assert extra.status is ToolStatus.FAILED
        assert extra.error_code == "invalid_arguments"

        missing = await adapter.invoke(
            _invocation(context, {"entry_ref": "missing-entry", "offset": 0, "limit": 100}),
            context,
        )
        assert missing.status is ToolStatus.FAILED
        assert missing.error_code == "source_not_found"

        with pytest.raises(SessionAccessDenied):
            await service.expand_transcript_context(
                _context(identity, "session-missing"),
                entry_ref="long-entry",
                offset=0,
                limit=100,
            )
        foreign = AuthenticatedIdentity(
            principal_id="user-2",
            principal_kind="user",
            tenant_id="tenant-1",
            roles=frozenset({"user"}),
            scopes=frozenset({"session:read"}),
            capability_allowlist=frozenset({SESSION_EXPAND_CAPABILITY_ID}),
            policy_version="policy-1",
        )
        with pytest.raises(SessionAccessDenied):
            await service.expand_transcript_context(
                _context(foreign, "session-expand"),
                entry_ref="long-entry",
                offset=0,
                limit=100,
            )

        with pytest.raises(ValueError):
            await service.expand_transcript_context(
                context,
                entry_ref="long-entry",
                offset=0,
                limit=4001,
            )
        with pytest.raises(ValueError):
            await service.expand_transcript_context(
                context,
                entry_ref="long-entry",
                offset=-1,
                limit=10,
            )

    asyncio.run(scenario())


def test_search_result_ref_can_be_expanded_to_full_original_text() -> None:
    """第 237 条历史消息：搜索结果只给片段，凭 entry_ref 授权展开可找回完整原文。"""

    async def scenario() -> None:
        transcript = InMemoryTranscript()
        transcript.create_session("session-expand", owner_ref="user-1", tenant_id="tenant-1")
        long_content = "header unique-needle-237 " + "".join(
            f"payload-{index:03d}\n" for index in range(120)
        )
        transcript.append(
            "session-expand",
            TranscriptEntry(
                entry_id="history-237",
                run_id="seed-run",
                role=MessageRole.USER,
                content=long_content,
            ),
        )
        for index in range(1, 250):
            if index == 237:
                continue
            transcript.append(
                "session-expand",
                TranscriptEntry(
                    entry_id=f"history-{index:03d}",
                    run_id="seed-run",
                    role=MessageRole.USER if index % 2 else MessageRole.ASSISTANT,
                    content=f"filler conversation record {index:03d}",
                ),
            )
        runtime = make_runtime(model=FakeModelB())
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )
        identity = _identity()
        context = _context(identity, "session-expand")

        hits = await service.search_transcript_context(
            context,
            query="unique-needle-237",
            limit=10,
        )
        match = [hit for hit in hits if hit["entry_ref"] == "history-237"]
        assert len(match) == 1
        snippet = match[0]["snippet"]
        assert len(snippet) < len(long_content)

        adapter = SessionExpandAdapter(service)
        pages: list[str] = []
        offset = 0
        while True:
            page = await adapter.invoke(
                _invocation(
                    context,
                    {"entry_ref": "history-237", "offset": offset, "limit": 2000},
                ),
                context,
            )
            assert page.status is ToolStatus.SUCCEEDED
            assert page.output is not None
            pages.append(page.output["text"])
            next_offset = page.output.get("next_offset")
            if next_offset is None:
                break
            offset = int(next_offset)
        expanded = "".join(pages)
        assert expanded == long_content
        assert len(expanded) > 600

    asyncio.run(scenario())


def test_expand_after_source_invalidation_is_unreadable() -> None:
    async def scenario() -> None:
        transcript = InMemoryTranscript()
        transcript.create_session("session-expand", owner_ref="user-1", tenant_id="tenant-1")
        entry = TranscriptEntry(
            entry_id="revoked-entry",
            run_id="seed-run",
            role=MessageRole.USER,
            content=ORIGINAL_TEXT,
        )
        transcript.append("session-expand", entry)
        runtime = make_runtime(model=FakeModelB())
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )
        identity = _identity()
        context = _context(identity, "session-expand")
        adapter = SessionExpandAdapter(service)
        first = await adapter.invoke(
            _invocation(context, {"entry_ref": "revoked-entry", "offset": 0, "limit": 100}),
            context,
        )
        assert first.status is ToolStatus.SUCCEEDED

        transcript.invalidate_source(
            "session-expand",
            source_id="revoked-entry",
            source_version=entry.source_version,
            invalidated_at=FIXED_NOW,
        )
        revoked = await adapter.invoke(
            _invocation(context, {"entry_ref": "revoked-entry", "offset": 0, "limit": 100}),
            context,
        )
        assert revoked.status is ToolStatus.FAILED
        assert revoked.error_code == "source_not_found"
        assert (
            await service.expand_transcript_context(
                context,
                entry_ref="revoked-entry",
                offset=0,
                limit=100,
            )
        ) is None

    asyncio.run(scenario())
