from __future__ import annotations

from typing import Literal, Protocol, cast

from otakuneko_personal.contracts import TrustedPersonalContext
from otakuneko_personal.ingestion import (
    PersonalOutboxPosition,
    PersonalSourceEvent,
    PersonalSourceSnapshot,
    TranscriptOutboxEventView,
    TranscriptOutboxPositionView,
)


class _TranscriptRole(Protocol):
    value: str


class _TranscriptEntry(Protocol):
    entry_id: str
    role: _TranscriptRole
    source_version: str
    content_digest: str


class _TranscriptStore(Protocol):
    def owner(self, session_id: str) -> tuple[str, str] | None: ...

    def snapshot(self, session_id: str) -> tuple[_TranscriptEntry, ...]: ...

    def outbox_position(
        self, *, tenant_id: str, subject_ref: str
    ) -> TranscriptOutboxPositionView: ...

    def list_outbox_events(
        self,
        *,
        after_sequence: int,
        limit: int,
        tenant_id: str | None = None,
        subject_ref: str | None = None,
    ) -> tuple[TranscriptOutboxEventView, ...]: ...


class TranscriptSourceClient:
    """Read only the current, subject-owned transcript entry needed for evidence checks."""

    def __init__(self, transcript: _TranscriptStore, *, access_scope: str) -> None:
        if not access_scope.strip():
            raise ValueError("access_scope must not be empty")
        self._transcript = transcript
        self._access_scope = access_scope

    def verify_event(self, event: PersonalSourceEvent, context: TrustedPersonalContext) -> bool:
        if (
            event.owner_service != "session"
            or event.source_container_ref is None
            or (event.tenant_id, event.subject_ref) != (context.tenant_id, context.subject_ref)
        ):
            return False
        owner = self._transcript.owner(event.source_container_ref)
        if owner is None:
            # A deleted source cannot reassert its owner. Its invalidation record is the
            # durable commit that the Personal consumer still has to acknowledge, and the
            # outbox read below is already scoped to this trusted subject.
            if event.event_type != "source.invalidated":
                return False
        elif owner != (context.subject_ref, context.tenant_id):
            return False
        persisted = self._transcript.list_outbox_events(
            after_sequence=event.outbox_sequence - 1,
            limit=1,
            tenant_id=event.tenant_id,
            subject_ref=event.subject_ref,
        )
        return bool(persisted) and transcript_event_to_personal_event(persisted[0]) == event

    def read_current(
        self, event: PersonalSourceEvent, context: TrustedPersonalContext
    ) -> PersonalSourceSnapshot | None:
        if (
            event.owner_service != "session"
            or event.event_type != "conversation.message_committed"
            or event.source_container_ref is None
            or event.source_kind
            not in {"conversation.user_message", "conversation.assistant_message"}
            or self._access_scope not in context.scopes
        ):
            return None
        owner = self._transcript.owner(event.source_container_ref)
        if owner != (context.subject_ref, context.tenant_id):
            return None
        entry = next(
            (
                item
                for item in self._transcript.snapshot(event.source_container_ref)
                if item.entry_id == event.source_id
            ),
            None,
        )
        if entry is None:
            return None
        role = entry.role.value
        if role not in {"user", "assistant"}:
            return None
        expected_kind = (
            "conversation.user_message" if role == "user" else "conversation.assistant_message"
        )
        if event.source_kind != expected_kind:
            return None
        return PersonalSourceSnapshot(
            tenant_id=event.tenant_id,
            subject_ref=event.subject_ref,
            owner_service="session",
            source_kind=event.source_kind,
            source_id=event.source_id,
            source_version=entry.source_version,
            access_scope=self._access_scope,
            committed=True,
            role=cast(Literal["user", "assistant"], role),
            content_digest=entry.content_digest,
            occurred_at=None,
            updated_at=None,
        )


class TranscriptOutboxClient:
    """Expose only the authenticated subject's committed metadata events."""

    def __init__(self, transcript: _TranscriptStore) -> None:
        self._transcript = transcript

    def position(self, context: TrustedPersonalContext) -> PersonalOutboxPosition:
        position = self._transcript.outbox_position(
            tenant_id=context.tenant_id, subject_ref=context.subject_ref
        )
        return PersonalOutboxPosition(
            owner_service="session",
            outbox_sequence=position.sequence,
            subject_sequence=position.subject_sequence,
            event_id=position.event_id,
        )

    def list_after(
        self, context: TrustedPersonalContext, *, after_sequence: int, limit: int
    ) -> tuple[PersonalSourceEvent, ...]:
        events = self._transcript.list_outbox_events(
            after_sequence=after_sequence,
            limit=limit,
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
        )
        return tuple(transcript_event_to_personal_event(event) for event in events)


class TranscriptHistoryClient:
    """Read committed outbox events below an explicit anchor, never past it."""

    def __init__(self, transcript: _TranscriptStore) -> None:
        self._transcript = transcript

    def list_history(
        self,
        context: TrustedPersonalContext,
        *,
        after_sequence: int,
        before_sequence: int,
        limit: int,
    ) -> tuple[PersonalSourceEvent, ...]:
        if before_sequence <= after_sequence or limit < 1:
            return ()
        events = self._transcript.list_outbox_events(
            after_sequence=after_sequence,
            limit=limit,
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
        )
        return tuple(
            transcript_event_to_personal_event(event)
            for event in events
            if event.sequence < before_sequence
        )


def transcript_event_to_personal_event(event: TranscriptOutboxEventView) -> PersonalSourceEvent:
    return PersonalSourceEvent.from_transcript_outbox(event)


__all__ = [
    "TranscriptHistoryClient",
    "TranscriptOutboxClient",
    "TranscriptSourceClient",
    "transcript_event_to_personal_event",
]
