"""Personal-P6 security: forgotten source ranges never reach the model-visible context."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_context

from harness_adapters.fakes.context import FakeContextProvider
from harness_adapters.fakes.models import (
    FakeModelA,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_application.identity import AuthenticatedIdentity
from harness_application.profiles import ProfileRegistry
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.service import SessionService
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.context import (
    ContextFragment,
    ContextSummaryRequest,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
)
from harness_core.contracts.profile import Profile, ProfileContextPolicy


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


def _projection_text(messages) -> str:
    return "\n".join(message.content for message in messages)


def test_revoked_transcript_range_is_trimmed_from_projection_and_drops_summary() -> None:
    transcript = InMemoryTranscript()
    transcript.create_session("session-1", owner_ref="user-1", tenant_id="tenant-1")
    secret = "SECRET the user's passport number is 999-888-777"
    entries = tuple(
        TranscriptEntry(
            entry_id=f"entry-{index}",
            run_id=f"run-{index}",
            role=MessageRole.USER if index % 2 else MessageRole.ASSISTANT,
            content=secret if index == 1 else f"conversation fact {index}",
        )
        for index in range(1, 11)
    )
    for entry in entries:
        transcript.append("session-1", entry)

    projection = SessionContextProjection(transcript)
    # ADR-0032：摘要请求只由 Runtime 预算压力产生；这里显式构造一个覆盖
    # 最早两条记录（含 entry-1 秘密）的请求并保存派生摘要。
    first = projection.project("session-1", transcript.snapshot("session-1"))
    assert first.summary_request is None
    summary_request = ContextSummaryRequest(
        summary_version=1,
        source_version=SessionContextProjection._entries_version(entries[:2]),
        entry_refs=(entries[0].entry_id, entries[1].entry_id),
        source_messages=tuple(entry.as_context_message() for entry in entries[:2]),
    )
    projection.save_summary(
        "session-1",
        summary_request,
        text=f"Summary mentions {secret}",
        model_call_id="model-summary-1",
    )
    with_summary = projection.project("session-1", transcript.snapshot("session-1"))
    assert secret in _projection_text(with_summary.messages)
    assert any(
        message.source.kind is SourceKind.SESSION_SUMMARY for message in with_summary.messages
    )

    transcript.invalidate_source(
        "session-1",
        source_id="entry-1",
        source_version=entries[0].source_version,
        invalidated_at=FIXED_NOW,
    )

    # Durable entry positions are assigned on append; trimming keeps the
    # surviving positions, which is what the unread watermark relies on.
    assert transcript.snapshot("session-1") == tuple(
        replace(entry, position=index + 2) for index, entry in enumerate(entries[1:])
    )
    assert (
        transcript.get_owned_entry(
            owner_ref="user-1", tenant_id="tenant-1", session_id="session-1", entry_id="entry-1"
        )
        is None
    )
    assert (
        transcript.find_owned_entry(owner_ref="user-1", tenant_id="tenant-1", entry_id="entry-1")
        is None
    )
    page = transcript.search_messages(
        owner_ref="user-1",
        tenant_id="tenant-1",
        keywords=("passport",),
        limit=10,
        max_sessions=5,
        max_entries_per_session=20,
    )
    assert page.entries == ()

    after_forget = projection.project("session-1", transcript.snapshot("session-1"))
    assert secret not in _projection_text(after_forget.messages)
    assert all(
        message.source.kind is not SourceKind.SESSION_SUMMARY for message in after_forget.messages
    )


def test_next_run_projects_no_revoked_history_entry() -> None:
    async def scenario() -> None:
        secret = "SECRET the user's home address is 1-2-3"
        model = ScriptedModel(
            provider_id="scripted",
            model_id="scripted-forget-security",
            turns=(_turn("first answer"), _turn("second answer")),
            capabilities=fake_model_capabilities(),
        )
        harness = make_runtime(model=model)
        transcript = InMemoryTranscript()
        counter = iter(range(1, 100))
        service = SessionService(
            runtime=harness.runtime,
            journal=harness.journal,
            transcript=transcript,
            id_factory=lambda prefix: f"{prefix}-{next(counter)}",
            clock=lambda: FIXED_NOW,
        )
        identity = _identity()
        session = service.create_session(identity)
        first = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="forget-security-1",
                text=secret,
            ),
        )
        assert first.state.status is RunStatus.SUCCEEDED, first.result
        assert secret in _projection_text(model.requests[0].messages)

        entries = transcript.snapshot(session.session_id)
        target = next(entry for entry in entries if secret in entry.content)
        transcript.invalidate_source(
            session.session_id,
            source_id=target.entry_id,
            source_version=target.source_version,
            invalidated_at=FIXED_NOW,
        )

        second = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="forget-security-2",
                text="continue without the forgotten detail",
            ),
        )
        assert second.state.status is RunStatus.SUCCEEDED, second.result
        second_text = _projection_text(model.requests[1].messages)
        assert secret not in second_text
        assert "passport" not in second_text.lower()

    asyncio.run(scenario())


def test_unavailable_personal_context_provider_never_resends_forgotten_content() -> None:
    async def scenario() -> None:
        secret = "SECRET forgotten personal memory body"
        provider = FakeContextProvider(
            per_call=(
                (
                    ContextFragment(
                        source=SourceRef(
                            kind=SourceKind.CONTEXT_PROVIDER, ref_id="provider:memory"
                        ),
                        trust=TrustLabel.UNTRUSTED_DATA,
                        content=secret,
                        source_version="v1",
                    ),
                ),
                (),
            )
        )
        model = FakeModelA()
        registry = ProfileRegistry()
        registry.register(
            Profile(
                profile_id="personal",
                version="1.0",
                input_schema={"type": "string"},
                output_schema={"type": "string"},
                system_instruction="Answer using authorized context.",
                context_policy=ProfileContextPolicy(
                    source_allowlist=frozenset({"context_provider"}),
                ),
                required_capabilities=frozenset({"anime"}),
                capability_allowlist=frozenset({"anime"}),
            )
        )
        harness = make_runtime(model=model, context_provider=provider, profile_registry=registry)
        outcome = await harness.runtime.run(
            make_run_request(), make_context(profile_id="personal", profile_version="1.0")
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        assert secret in _projection_text(model.requests[0].messages)
        second_text = _projection_text(model.requests[1].messages)
        assert secret not in second_text
        assert "context_source_removed" in outcome.snapshots[1].warnings

    asyncio.run(scenario())
