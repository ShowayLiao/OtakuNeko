"""Authorized resolution of structured message references.

Core carries only the user's reference *targets*. The Session application
layer owns authorization and materialization: each target is re-authorized
against the current trusted identity, converted into an untrusted
model-facing projection for the current Run input, and into a
server-generated display snapshot committed with the Transcript entry.

Resolution is deterministic and repeatable. It runs at admission and again on
Run recovery, so a reference that was readable when admitted cannot keep
injecting content after the source is renamed, edited, deleted, or revoked.
Failure codes stay coarse on purpose: an unauthorized target and a missing
target share the same safe code so the API cannot be used to probe other
users' resources.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.transcript import (
    TranscriptReferenceDisplay,
    TranscriptStore,
    require_optional_cover_url,
)
from harness_core.contracts.context import MessageContentPart
from harness_core.contracts.genui_output import GenuiSelectionError, resolve_genui_selection
from harness_core.contracts.message_input import (
    ATTACHMENT_REFERENCE_TYPES,
    AttachmentTarget,
    ExternalMediaTarget,
    InputReferenceProjection,
    LocalMediaTarget,
    QuoteTarget,
    ReferenceItem,
    ReferenceType,
    UiSelectionTarget,
)
from harness_core.contracts.rich_output import resolve_rich_selection
from harness_core.contracts.rich_output_v3 import resolve_rich_v3_selection

_MAX_DISPLAY_EXCERPT_CODE_POINTS = 60


class ReferenceStatus(StrEnum):
    """Outcome of resolving one reference target."""

    RESOLVED = "resolved"
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"


class MessageReferenceRejected(RuntimeError):
    """A structured reference cannot be admitted or resumed.

    ``reason`` is a public, coarse safe code; it never carries source text or
    resource identifiers.
    """

    def __init__(self, *, reason: str, status: ReferenceStatus) -> None:
        self.reason = reason
        self.status = status
        super().__init__(f"message reference rejected: {reason}")


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedMediaReference:
    """Authorized media material supplied by the business resolver."""

    title: str
    text: str
    subtitle: str | None = None
    #: Optional cover image URL surfaced beside the reference chip/detail.
    cover_url: str | None = None

    def __post_init__(self) -> None:
        if not self.title.strip() or "\x00" in self.title:
            raise ValueError("resolved media title must be non-empty text")
        if not self.text.strip() or "\x00" in self.text:
            raise ValueError("resolved media text must be non-empty text")
        require_optional_cover_url(self.cover_url, "resolved media cover_url")


class MediaReferenceResolver(Protocol):
    """Business resolver for authorized media references (read-only)."""

    async def resolve_media(
        self,
        *,
        identity: AuthenticatedIdentity,
        session_id: str,
        target: LocalMediaTarget | ExternalMediaTarget,
    ) -> ResolvedMediaReference | None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedAttachmentReference:
    """Authorized managed attachment material supplied by the business resolver.

    Documents may be projected either as extracted text or as a native file
    part; the business resolver decides from the managed upload's verified
    type. Image bytes are never read here: the model adapter resolves the
    attachment id through the request-scoped attachment reader.
    """

    title: str
    projected_text: str
    subtitle: str | None = None
    parts: tuple[MessageContentPart, ...] = ()

    def __post_init__(self) -> None:
        if not self.title.strip() or "\x00" in self.title:
            raise ValueError("resolved attachment title must be non-empty text")
        if not self.projected_text.strip() or "\x00" in self.projected_text:
            raise ValueError("resolved attachment projection must be non-empty text")


class AttachmentReferenceResolver(Protocol):
    """Business resolver for authorized managed attachment references."""

    async def resolve_attachment(
        self,
        *,
        identity: AuthenticatedIdentity,
        session_id: str,
        target: AttachmentTarget,
    ) -> ResolvedAttachmentReference | None: ...


class AttachmentReferenceLinker(Protocol):
    """Records that a committed message retained the referenced attachments."""

    async def link_attachments(
        self,
        *,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
        entry_id: str,
        references: Sequence[ReferenceItem],
    ) -> None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedReference:
    """One reference with its admission status and model-facing projection."""

    reference: ReferenceItem
    status: ReferenceStatus
    display: TranscriptReferenceDisplay
    projected_text: str | None = None
    safe_error_code: str | None = None
    parts: tuple[MessageContentPart, ...] = ()

    def __post_init__(self) -> None:
        if self.status is ReferenceStatus.RESOLVED:
            if self.projected_text is None or not self.projected_text.strip():
                raise ValueError("resolved references need projected text")
        elif self.safe_error_code is None:
            raise ValueError("unresolved references need a safe error code")
        if self.parts and self.reference.type not in ATTACHMENT_REFERENCE_TYPES:
            raise ValueError("only attachment references may project message parts")


class SessionReferenceResolver:
    """Resolve structured references inside one owned Session."""

    def __init__(
        self,
        transcript: TranscriptStore,
        media_resolver: MediaReferenceResolver | None = None,
        attachment_resolver: AttachmentReferenceResolver | None = None,
    ) -> None:
        self._transcript = transcript
        self._media_resolver = media_resolver
        self._attachment_resolver = attachment_resolver

    async def resolve(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        references: Sequence[ReferenceItem],
    ) -> tuple[ResolvedReference, ...]:
        """Resolve every reference in order; the caller decides how to reject."""

        return tuple(
            [await self._resolve_one(identity, session_id, reference) for reference in references]
        )

    async def _resolve_one(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        reference: ReferenceItem,
    ) -> ResolvedReference:
        if reference.type is ReferenceType.MEDIA:
            return await self._resolve_media(identity, session_id, reference)
        if reference.type is ReferenceType.QUOTE:
            return self._resolve_quote(identity, session_id, reference)
        if reference.type is ReferenceType.UI_SELECTION:
            return self._resolve_ui_selection(identity, session_id, reference)
        return await self._resolve_attachment(identity, session_id, reference)

    async def _resolve_media(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        reference: ReferenceItem,
    ) -> ResolvedReference:
        if self._media_resolver is None:
            return self._unavailable(reference, "reference_unavailable")
        target = reference.target
        if not isinstance(target, (LocalMediaTarget, ExternalMediaTarget)):
            return self._unavailable(reference, "reference_unavailable")
        resolved = await self._media_resolver.resolve_media(
            identity=identity,
            session_id=session_id,
            target=target,
        )
        if resolved is None:
            return self._unavailable(reference, "reference_unavailable")
        return ResolvedReference(
            reference=reference,
            status=ReferenceStatus.RESOLVED,
            display=TranscriptReferenceDisplay(
                reference_id=reference.id,
                type=reference.type,
                title=resolved.title,
                subtitle=resolved.subtitle,
                cover_url=resolved.cover_url,
            ),
            projected_text=resolved.text,
        )

    async def _resolve_attachment(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        reference: ReferenceItem,
    ) -> ResolvedReference:
        if self._attachment_resolver is None:
            # Attachment references stay a well-formed but not-yet-enabled input
            # until the managed upload feature is configured.
            return self._invalid(reference, "reference_type_unavailable")
        target = reference.target
        if not isinstance(target, AttachmentTarget):
            return self._unavailable(reference, "reference_unavailable")
        resolved = await self._attachment_resolver.resolve_attachment(
            identity=identity,
            session_id=session_id,
            target=target,
        )
        if resolved is None:
            return self._unavailable(reference, "reference_unavailable")
        return ResolvedReference(
            reference=reference,
            status=ReferenceStatus.RESOLVED,
            display=TranscriptReferenceDisplay(
                reference_id=reference.id,
                type=reference.type,
                title=resolved.title,
                subtitle=resolved.subtitle,
            ),
            projected_text=resolved.projected_text,
            parts=resolved.parts,
        )

    def _resolve_quote(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        reference: ReferenceItem,
    ) -> ResolvedReference:
        target = reference.target
        if not isinstance(target, QuoteTarget):
            return self._unavailable(reference, "reference_unavailable")
        entry = self._transcript.get_owned_entry(
            owner_ref=identity.owner_ref,
            tenant_id=identity.tenant_id,
            session_id=session_id,
            entry_id=target.message_id,
        )
        if entry is None or entry.role.value not in {"user", "assistant"}:
            # Missing, deleted, and cross-user targets share one safe code so the
            # API cannot be used to probe other users' transcripts.
            return self._unavailable(reference, "reference_unavailable")
        if entry.source_version != target.revision_id:
            return self._unavailable(reference, "reference_stale")
        if entry.content[target.start : target.end] != target.selected_text:
            return ResolvedReference(
                reference=reference,
                status=ReferenceStatus.INVALID,
                display=TranscriptReferenceDisplay(
                    reference_id=reference.id,
                    type=reference.type,
                    available=False,
                    unavailable_reason="reference_selection_invalid",
                ),
                safe_error_code="reference_selection_invalid",
            )
        projection = f"Selected text from message {target.message_id}:\n{target.selected_text}"
        return ResolvedReference(
            reference=reference,
            status=ReferenceStatus.RESOLVED,
            display=TranscriptReferenceDisplay(
                reference_id=reference.id,
                type=reference.type,
                title="Quoted chat message",
                subtitle=_display_excerpt(target.selected_text),
            ),
            projected_text=projection,
        )

    def _resolve_ui_selection(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        reference: ReferenceItem,
    ) -> ResolvedReference:
        target = reference.target
        if not isinstance(target, UiSelectionTarget):
            return self._unavailable(reference, "reference_unavailable")
        entry = self._transcript.get_owned_entry(
            owner_ref=identity.owner_ref,
            tenant_id=identity.tenant_id,
            session_id=session_id,
            entry_id=target.message_id,
        )
        if entry is None or entry.role.value != "assistant" or entry.interactive_ui_version is None:
            # Missing, deleted, cross-user, and non-GenUI assistant entries share
            # one safe code so the API cannot probe other users' transcripts.
            return self._unavailable(reference, "reference_unavailable")
        if entry.source_version != target.revision_id:
            return self._unavailable(reference, "reference_stale")
        try:
            if entry.interactive_ui_version == 3:
                snapshot = resolve_rich_v3_selection(
                    entry.content,
                    block_index=target.block_index,
                    control_id=target.control_id,
                    values=target.values,
                )
            elif entry.interactive_ui_version == 2:
                snapshot = resolve_rich_selection(
                    entry.content,
                    block_index=target.block_index,
                    control_id=target.control_id,
                    values=target.values,
                )
            else:
                snapshot = resolve_genui_selection(
                    entry.content,
                    block_index=target.block_index,
                    control_id=target.control_id,
                    values=target.values,
                )
        except GenuiSelectionError:
            return self._invalid(reference, "reference_ui_invalid")
        return ResolvedReference(
            reference=reference,
            status=ReferenceStatus.RESOLVED,
            display=TranscriptReferenceDisplay(
                reference_id=reference.id,
                type=reference.type,
                title=snapshot.title,
                subtitle=snapshot.subtitle,
            ),
            projected_text=snapshot.projected_text,
        )

    @staticmethod
    def _unavailable(reference: ReferenceItem, code: str) -> ResolvedReference:
        return ResolvedReference(
            reference=reference,
            status=ReferenceStatus.UNAVAILABLE,
            display=TranscriptReferenceDisplay(
                reference_id=reference.id,
                type=reference.type,
                available=False,
                unavailable_reason=code,
            ),
            safe_error_code=code,
        )

    @staticmethod
    def _invalid(reference: ReferenceItem, code: str) -> ResolvedReference:
        return ResolvedReference(
            reference=reference,
            status=ReferenceStatus.INVALID,
            display=TranscriptReferenceDisplay(
                reference_id=reference.id,
                type=reference.type,
                available=False,
                unavailable_reason=code,
            ),
            safe_error_code=code,
        )


def require_resolved_references(
    resolutions: Sequence[ResolvedReference],
) -> tuple[ResolvedReference, ...]:
    """Reject the whole input when any reference is invalid or unavailable."""

    for resolved in resolutions:
        if resolved.status is not ReferenceStatus.RESOLVED:
            raise MessageReferenceRejected(
                reason=resolved.safe_error_code or "reference_unavailable",
                status=resolved.status,
            )
    return tuple(resolutions)


def input_reference_projections(
    resolutions: Sequence[ResolvedReference],
) -> tuple[InputReferenceProjection, ...]:
    """Model-facing projections for resolved references, preserving order."""

    projections: list[InputReferenceProjection] = []
    for resolved in resolutions:
        if resolved.status is not ReferenceStatus.RESOLVED:
            continue
        projections.append(
            InputReferenceProjection(
                reference_id=resolved.reference.id,
                type=resolved.reference.type,
                text=_projection_text(resolved),
                title=resolved.display.title,
                parts=resolved.parts,
            )
        )
    return tuple(projections)


def _projection_text(resolved: ResolvedReference) -> str:
    """Resolved material plus the user's per-reference comment, as one block."""

    text = resolved.projected_text or ""
    annotation = resolved.reference.annotation
    if annotation:
        text = f"{text}\n\nUser comment on this reference:\n{annotation}"
    return text


def _display_excerpt(text: str) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= _MAX_DISPLAY_EXCERPT_CODE_POINTS:
        return collapsed
    return collapsed[:_MAX_DISPLAY_EXCERPT_CODE_POINTS] + "…"
