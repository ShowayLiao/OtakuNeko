from __future__ import annotations

import asyncio

import pytest
from tests.harness.batch02_support import make_runtime
from tests.harness.support import make_invocation

from harness_adapters.conversation_search import (
    CONVERSATION_SEARCH_CAPABILITY_ID,
    ConversationSearchAdapter,
    conversation_search_definition,
)
from harness_adapters.fakes.models import (
    FakeModelB,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.context import MessageRole
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import ExecutionContext, RunRequest, UserInput
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.tools import ToolInvocation, ToolResult, ToolStatus
from harness_core.events.projector import EventProjector


class _DelegationVerifier:
    def __init__(self) -> None:
        self.current = True
        self.calls = 0

    async def is_current(self, context) -> bool:
        self.calls += 1
        return self.current


def _owner(principal_id: str, tenant_id: str) -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal_id,
        principal_kind="user",
        tenant_id=tenant_id,
        roles=frozenset({"user"}),
        scopes=frozenset({"session:read"}),
        capability_allowlist=frozenset({CONVERSATION_SEARCH_CAPABILITY_ID}),
        policy_version="policy-1",
    )


class _DeferredAdapterPort:
    def __init__(self) -> None:
        self.adapter: ConversationSearchAdapter | None = None

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        if self.adapter is None:
            raise AssertionError("conversation search adapter was not connected")
        return await self.adapter.invoke(invocation, context)


def test_conversation_search_is_scoped_and_public_events_hide_snippets() -> None:
    async def scenario() -> None:
        transcript = InMemoryTranscript()
        original_text = "context " * 50 + "cobalt-needle-42 " + "tail " * 200
        transcript.create_session("session-owner", owner_ref="owner", tenant_id="tenant-1")
        transcript.create_session("session-other", owner_ref="other", tenant_id="tenant-2")
        transcript.append(
            "session-owner",
            TranscriptEntry(
                entry_id="stable-original-ref",
                run_id="prior-run",
                role=MessageRole.USER,
                content=original_text,
            ),
        )
        transcript.append(
            "session-other",
            TranscriptEntry(
                entry_id="other-session-ref",
                run_id="other-run",
                role=MessageRole.USER,
                content="The private archival code is cobalt-needle-42.",
            ),
        )
        owner = _owner("owner", "tenant-1")
        runtime = make_runtime(model=FakeModelB(), definitions=(conversation_search_definition(),))
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )
        adapter = ConversationSearchAdapter(service)
        definition = conversation_search_definition()
        assert set(definition.input_schema["properties"]) == {"query", "limit"}
        assert definition.input_schema["additionalProperties"] is False

        context = owner.execution_context(
            run_id="search-run",
            trace_id="search-trace",
            session_id="session-owner",
        )
        result = await adapter.invoke(
            make_invocation(
                invocation_id="search-invocation",
                run_id=context.run_id,
                capability_id=CONVERSATION_SEARCH_CAPABILITY_ID,
                arguments={"query": "cobalt-needle-42", "limit": 3},
                trusted_scopes=frozenset({"session:read"}),
            ),
            context,
        )
        assert result.status is ToolStatus.SUCCEEDED
        matches = result.output["results"]
        assert len(matches) == 1
        assert matches[0]["entry_ref"] == "stable-original-ref"
        assert matches[0]["role"] == "user"
        assert "cobalt-needle-42" in matches[0]["snippet"]
        assert len(matches[0]["snippet"]) <= 600

        invalid = await adapter.invoke(
            make_invocation(
                invocation_id="search-invocation-invalid",
                run_id=context.run_id,
                capability_id=CONVERSATION_SEARCH_CAPABILITY_ID,
                arguments={
                    "query": "cobalt-needle-42",
                    "limit": 3,
                    "session_id": "session-other",
                },
                trusted_scopes=frozenset({"session:read"}),
            ),
            context,
        )
        assert invalid.status is ToolStatus.FAILED
        assert invalid.error_code == "invalid_arguments"

        wrong_session = owner.execution_context(
            run_id="search-run",
            trace_id="search-trace",
            session_id="session-other",
        )
        with pytest.raises(SessionAccessDenied):
            await service.search_transcript_context(
                wrong_session,
                query="cobalt-needle-42",
                limit=3,
            )

        projected = EventProjector().tool_finished(
            event_id="search-result-event",
            run_id=context.run_id,
            sequence=1,
            occurred_at="2026-11-11T00:00:00Z",
            result=result,
            capability_id=CONVERSATION_SEARCH_CAPABILITY_ID,
            action_id="search",
            step_id="search-step",
            model_call_id="search-model-call",
            correlation_id=context.trace_id,
        )
        serialized = repr(projected.to_dict())
        assert projected.event_type == EventType.TOOL_COMPLETED
        assert "cobalt-needle-42" not in serialized
        assert "stable-original-ref" not in serialized

    asyncio.run(scenario())


def test_delegated_search_rechecks_current_acl_for_each_request() -> None:
    async def scenario() -> None:
        transcript = InMemoryTranscript()
        transcript.create_session("delegated-session", owner_ref="user-1", tenant_id="tenant-1")
        transcript.append(
            "delegated-session",
            TranscriptEntry(
                entry_id="delegated-entry",
                run_id="prior-run",
                role=MessageRole.USER,
                content="delegated-original phrase",
            ),
        )
        identity = AuthenticatedIdentity(
            principal_id="agent-1",
            principal_kind="system",
            authorization_subject_ref="user-1",
            delegation_ref="delegation-1",
            tenant_id="tenant-1",
            roles=frozenset({"agent"}),
            scopes=frozenset({"session:read"}),
            capability_allowlist=frozenset({CONVERSATION_SEARCH_CAPABILITY_ID}),
            policy_version="policy-1",
        )
        verifier = _DelegationVerifier()
        runtime = make_runtime(model=FakeModelB())
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
            delegation_verifier=verifier,
        )
        context = identity.execution_context(
            run_id="delegated-search-run",
            trace_id="delegated-search-trace",
            session_id="delegated-session",
        )

        first = await service.search_transcript_context(
            context,
            query="delegated-original",
            limit=2,
        )
        assert first[0]["entry_ref"] == "delegated-entry"
        assert verifier.calls == 1

        verifier.current = False
        with pytest.raises(SessionAccessDenied):
            await service.search_transcript_context(
                context,
                query="delegated-original",
                limit=2,
            )
        assert verifier.calls == 2

    asyncio.run(scenario())


def test_model_search_runs_through_w7_registry_executor_and_returns_original_snippet() -> None:
    async def scenario() -> None:
        proposal = ToolProposal(
            proposal_id="conversation-search-proposal",
            capability_id=CONVERSATION_SEARCH_CAPABILITY_ID,
            capability_version="1.0.0",
            action_id="search",
            arguments={"query": "original-needle", "limit": 2},
        )
        model = ScriptedModel(
            provider_id="w9-conversation-search",
            model_id="conversation-search-script",
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                ),
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="found original-needle",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
            ),
            capabilities=fake_model_capabilities(),
        )
        port = _DeferredAdapterPort()
        runtime = make_runtime(
            model=model,
            definitions=(conversation_search_definition(),),
            tool=port,
        )
        transcript = InMemoryTranscript()
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )
        identity = _owner("runtime-owner", "tenant-runtime")
        session = service.create_session(identity)
        transcript.append(
            session.session_id,
            TranscriptEntry(
                entry_id="original-needle-entry",
                run_id="committed-prior-run",
                role=MessageRole.USER,
                content="A previous user message contains original-needle in its source text.",
            ),
        )
        port.adapter = ConversationSearchAdapter(service)

        outcome = await service.run(
            identity,
            RunRequest(
                session_id=session.session_id,
                input=UserInput(text="find the earlier detail", input_ref="current-input"),
                agent_profile_ref="search-test",
                client_request_id="conversation-search-run",
            ),
        )

        assert outcome.state.status.value == "succeeded"
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "found original-needle"
        assert len(model.requests) == 2
        results = [
            block
            for block in outcome.snapshots[1].blocks
            if block.source.kind.value == "tool_result"
        ]
        assert len(results) == 1
        assert "original-needle-entry" in results[0].content
        assert "original-needle" in results[0].content
        assert all("A previous user message" not in repr(event.payload) for event in outcome.events)

    asyncio.run(scenario())


def test_chinese_substring_query_finds_original_transcript_entry() -> None:
    transcript = InMemoryTranscript()
    transcript.create_session("session-zh", owner_ref="owner", tenant_id="tenant-1")
    entry = TranscriptEntry(
        entry_id="zh-entry",
        run_id="zh-run",
        role=MessageRole.USER,
        content="我喜欢星际牛仔，也喜欢其他动画。",
    )
    transcript.append("session-zh", entry)

    results = SessionContextProjection(transcript).search(
        "session-zh",
        transcript.snapshot("session-zh"),
        query="星际牛仔",
        limit=3,
    )

    assert len(results) == 1
    assert results[0].entry_ref == "zh-entry"
    single_char_results = SessionContextProjection(transcript).search(
        "session-zh",
        transcript.snapshot("session-zh"),
        query="星",
        limit=3,
    )
    assert len(single_char_results) == 1
    assert single_char_results[0].entry_ref == "zh-entry"
    assert "星际牛仔" in results[0].snippet


def test_multi_term_query_snippet_contains_a_matched_term() -> None:
    transcript = InMemoryTranscript()
    transcript.create_session("session-terms", owner_ref="owner", tenant_id="tenant-1")
    entry = TranscriptEntry(
        entry_id="terms-entry",
        run_id="terms-run",
        role=MessageRole.USER,
        content=("unrelated text " * 80) + "alpha around the first hit; beta is another hit.",
    )
    transcript.append("session-terms", entry)

    results = SessionContextProjection(transcript).search(
        "session-terms",
        transcript.snapshot("session-terms"),
        query="alpha beta",
        limit=3,
    )

    assert len(results) == 1
    assert "alpha" in results[0].snippet or "beta" in results[0].snippet
