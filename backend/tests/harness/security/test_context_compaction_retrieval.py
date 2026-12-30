"""Ctx-P5 §12.2–§12.5：确定性压缩后的 original_ref 仍可经既有 search/expand 回读原文。

压缩只改变模型投影里"可见形状"，不伪造原文；ContextOriginalIndex 只保存验证引用。
回读必须逐次复验 Session ACL，来源撤销/越权时显式不可恢复。
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass

import pytest
from tests.harness.batch02_support import make_runtime
from tests.harness.support import FIXED_NOW, make_context, make_invocation

from harness_adapters.conversation_search import SessionExpandAdapter
from harness_adapters.fakes.models import FakeModelB
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.artifacts import SESSION_EXPAND_CAPABILITY_ID
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import ToolStatus


@dataclass(frozen=True, slots=True)
class _NoopCompactor:
    policy_version: str = "noop-v1"

    def compact(self, content: str) -> str:
        return content


def _identity(*, session_read: bool = True) -> AuthenticatedIdentity:
    scopes = (
        frozenset({"session:read", "anime:read"}) if session_read else frozenset({"anime:read"})
    )
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=scopes,
        capability_allowlist=frozenset({SESSION_EXPAND_CAPABILITY_ID}),
        policy_version="policy-1",
    )


def _context(identity: AuthenticatedIdentity, session_id: str) -> ExecutionContext:
    return identity.execution_context(
        run_id="p5-retrieval-run",
        trace_id="p5-retrieval-trace",
        session_id=session_id,
    )


def _invocation(context: ExecutionContext, entry_ref: str):
    return make_invocation(
        invocation_id=f"expand-{entry_ref}",
        run_id=context.run_id,
        capability_id=SESSION_EXPAND_CAPABILITY_ID,
        action_id="expand",
        arguments={"entry_ref": entry_ref, "offset": 0, "limit": 4_000},
        trusted_scopes=frozenset({"session:read"}),
    )


def _transcript() -> tuple[InMemoryTranscript, tuple[TranscriptEntry, ...]]:
    transcript = InMemoryTranscript()
    transcript.create_session("session-p5", owner_ref="user-1", tenant_id="tenant-1")
    entries = tuple(
        TranscriptEntry(
            entry_id=f"p5-entry-{index}",
            run_id="seed-run",
            role=MessageRole.USER if index % 2 == 0 else MessageRole.ASSISTANT,
            content=f"needle conversation fact {index} " + "x" * 900,
        )
        for index in range(8)
    )
    for entry in entries:
        transcript.append("session-p5", entry)
    return transcript, entries


def _history(entries: tuple[TranscriptEntry, ...]) -> tuple[ContextMessage, ...]:
    return tuple(
        ContextMessage(
            role=entry.role,
            content=entry.content,
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=entry.entry_id),
        )
        for entry in entries
    )


def _snip_entries(snapshot) -> list:
    return list(snapshot.build_metadata["compaction"]["original_index"]["entries"])


def test_snipped_original_refs_stay_retrievable_through_session_expand() -> None:
    async def scenario() -> None:
        transcript, entries = _transcript()
        stored = {entry.entry_id: entry for entry in entries}
        snapshot = ContextBuilder(
            "Only authorized reads.", 1600, 256, compactor=_NoopCompactor()
        ).build(
            execution_context=make_context(run_id="p5-run", session_id="session-p5"),
            model_call_id="model-1",
            user_text="继续当前任务",
            user_ref="user-input",
            history=_history(entries),
        )
        assert snapshot.truncation_actions
        assert all(action.startswith("snip-v1:") for action in snapshot.truncation_actions)
        original_refs = {ref for entry in _snip_entries(snapshot) for ref in entry["original_refs"]}
        assert original_refs

        runtime = make_runtime(model=FakeModelB())
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )
        context = _context(_identity(), "session-p5")
        adapter = SessionExpandAdapter(service)
        for ref in sorted(original_refs):
            result = await adapter.invoke(_invocation(context, ref), context)
            assert result.status is ToolStatus.SUCCEEDED
            assert result.output is not None
            assert result.output["text"] == stored[ref].content
            assert result.output["content_digest"] == stored[ref].content_digest

        placeholder = next(
            block
            for block in snapshot.blocks
            if block.source.kind is SourceKind.SESSION_HISTORY
            and block.content_version == "snip-v1"
        )
        ref = placeholder.source.ref_id
        digest = hashlib.sha256(stored[ref].content.encode("utf-8")).hexdigest()
        assert f"digest={digest}" in placeholder.content

        hits = await service.search_transcript_context(
            context, query="needle conversation fact 7", limit=10
        )
        match = [hit for hit in hits if hit["entry_ref"] == "p5-entry-7"]
        assert len(match) == 1
        assert len(match[0]["snippet"]) < len(stored["p5-entry-7"].content)

    asyncio.run(scenario())


@pytest.mark.parametrize("epoch", [False, True])
def test_snipped_refs_become_unreadable_after_invalidation_or_without_scope(epoch: bool) -> None:
    async def scenario() -> None:
        transcript, entries = _transcript()
        snapshot = ContextBuilder(
            "Only authorized reads.",
            4500 if epoch else 1600,
            256,
            compactor=_NoopCompactor(),
            cache_epoch_turns=2 if epoch else None,
            preserve_epoch_context=epoch,
        ).build(
            execution_context=make_context(run_id="p5-run", session_id="session-p5"),
            model_call_id="model-1",
            user_text="继续当前任务",
            user_ref="user-input",
            history=_history(entries),
        )
        if epoch:
            assert snapshot.build_metadata["compaction"]["cache_epoch"]["epochs_collapsed"] == 1
        original_refs = sorted(
            {ref for entry in _snip_entries(snapshot) for ref in entry["original_refs"]}
        )
        assert len(original_refs) >= 2
        revoked, retained = original_refs[0], original_refs[-1]

        runtime = make_runtime(model=FakeModelB())
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )
        context = _context(_identity(), "session-p5")
        adapter = SessionExpandAdapter(service)
        original = await adapter.invoke(_invocation(context, revoked), context)
        assert original.status is ToolStatus.SUCCEEDED
        assert original.output is not None
        assert original.output["text"] == next(e.content for e in entries if e.entry_id == revoked)

        transcript.invalidate_source(
            "session-p5",
            source_id=revoked,
            source_version=next(e for e in entries if e.entry_id == revoked).source_version,
            invalidated_at=FIXED_NOW,
        )
        broken = await adapter.invoke(_invocation(context, revoked), context)
        assert broken.status is ToolStatus.FAILED
        assert broken.error_code == "source_not_found"
        assert (
            await service.expand_transcript_context(
                context, entry_ref=revoked, offset=0, limit=4_000
            )
            is None
        )
        # 未被撤销的 ref 仍可读；压缩元数据中没有伪造的正文。
        assert (
            await adapter.invoke(_invocation(context, retained), context)
        ).status is ToolStatus.SUCCEEDED

        # 缺少 session:read 时 search/expand 逐次复验并拒绝。
        unauthorized = _context(_identity(session_read=False), "session-p5")
        with pytest.raises(SessionAccessDenied):
            await service.search_transcript_context(unauthorized, query="needle", limit=10)
        with pytest.raises(SessionAccessDenied):
            await service.expand_transcript_context(
                unauthorized, entry_ref=retained, offset=0, limit=100
            )
        denied = await adapter.invoke(_invocation(unauthorized, retained), unauthorized)
        assert denied.status is ToolStatus.FAILED
        assert denied.error_code is not None

    asyncio.run(scenario())
