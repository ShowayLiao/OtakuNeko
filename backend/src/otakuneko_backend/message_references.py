"""Authorized media and attachment reference resolution for structured messages.

Chat references name catalog media by stable local id or by an external
``provider/entity_type/external_id`` triple, and managed attachments by the
server-issued ``att_`` id. Resolution happens in the application layer, under
the trusted caller identity, and reuses the existing read authorization: the
Agent never receives a second permission system for business resources, and a
reference can only surface resources the user may already read. Failures
collapse to ``None`` so the Session layer can answer with a coarse,
non-enumerating availability code.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass

from harness_adapters.model.attachments import (
    AttachmentContent,
    AttachmentReadError,
)
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.reference_resolution import (
    MessageReferenceRejected,
    ReferenceStatus,
    ResolvedAttachmentReference,
    ResolvedMediaReference,
)
from harness_core.contracts.context import FilePart, ImagePart
from harness_core.contracts.message_input import (
    AttachmentTarget,
    ExternalMediaTarget,
    LocalMediaTarget,
    ReferenceItem,
    ReferenceType,
)
from otakuneko_infrastructure.attachment_parsers import (
    AttachmentParseError,
    extract_document_text,
)
from otakuneko_services.attachments import (
    AttachmentError,
    AttachmentNotFound,
    AttachmentNotReady,
    AttachmentRecord,
    AttachmentService,
    AttachmentStatus,
)
from otakuneko_services.catalog import CatalogService, MediaDetails
from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.provider_contracts import ProviderEntityRef

_MAX_REFERENCE_TEXT_CHARS = 4000
_MAX_EXTERNAL_REFS = 4
_MAX_RATINGS = 2

_MANAGED_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})
_MAX_ATTACHMENT_PROJECTION_CHARS = 12_000


class CatalogMediaReferenceResolver:
    """Resolve media references through the catalog's existing read ACL."""

    def __init__(self, catalog: CatalogService) -> None:
        self._catalog = catalog

    async def resolve_media(
        self,
        *,
        identity: AuthenticatedIdentity,
        session_id: str,
        target: LocalMediaTarget | ExternalMediaTarget,
    ) -> ResolvedMediaReference | None:
        context = _service_context(identity, session_id)
        try:
            if isinstance(target, LocalMediaTarget):
                media_id: str | None = target.media_id
            else:
                summary = await self._catalog.resolve_external_ref(
                    context,
                    ProviderEntityRef(
                        provider=target.provider,
                        entity_type=target.entity_type,
                        external_id=target.external_id,
                    ),
                )
                media_id = None if summary is None else summary.media_id
            if media_id is None:
                return None
            details = await self._catalog.get_media(context, media_id)
        except ServiceError:
            # Missing, private-to-another-owner and permission-denied resources
            # all collapse to "unavailable": callers must not learn whether a
            # resource they cannot read exists.
            return None
        return _reference_from_details(details)


def _service_context(identity: AuthenticatedIdentity, session_id: str) -> ServiceRequestContext:
    """Map the trusted Agent identity onto the business read context."""

    return ServiceRequestContext(
        principal_id=identity.principal_id,
        principal_kind=identity.principal_kind,
        tenant_id=identity.tenant_id,
        scopes=identity.scopes,
        auth_method="internal_harness",
        session_ref=None,
        authorization_subject_ref=identity.authorization_subject_ref,
        request_id=f"agent-reference:{session_id}",
        delegation_ref=identity.delegation_ref,
    )


def _reference_from_details(details: MediaDetails) -> ResolvedMediaReference:
    media = details.media
    subtitle_parts = [media.media_type]
    if media.release_year is not None:
        subtitle_parts.append(str(media.release_year))
    lines = [
        "Referenced media from the user's catalog:",
        f"- media_id: {media.media_id}",
        f"- media_type: {media.media_type}",
        f"- entity_kind: {media.entity_kind}",
        f"- title: {media.title}",
    ]
    if media.original_language is not None:
        lines.append(f"- original_language: {media.original_language}")
    if media.release_year is not None:
        lines.append(f"- release_year: {media.release_year}")
    if media.is_private:
        lines.append("- visibility: private")
    for title in details.titles[:1]:
        if title.title and title.title != media.title:
            lines.append(f"- primary_title: {title.title}")
    for ref in details.external_refs[:_MAX_EXTERNAL_REFS]:
        label = f"{ref.provider}/{ref.entity_type}"
        lines.append(f"- external_ref: {label}/{ref.external_id}")
    for rating in details.ratings[:_MAX_RATINGS]:
        lines.append(
            f"- rating: {rating.provider} {rating.score} "
            f"(scale {rating.scale_min}-{rating.scale_max})"
        )
    if details.library_item_id is not None:
        lines.append(f"- library_item_id: {details.library_item_id}")
    if details.resolved_from_media_id is not None:
        lines.append(f"- merged_from_media_id: {details.resolved_from_media_id}")
    text = "\n".join(lines)
    if len(text) > _MAX_REFERENCE_TEXT_CHARS:
        text = text[:_MAX_REFERENCE_TEXT_CHARS] + "\n[truncated]"
    return ResolvedMediaReference(
        title=media.title,
        subtitle=" · ".join(subtitle_parts),
        text=text,
        cover_url=details.cover_url,
    )


__all__ = [
    "CatalogMediaReferenceResolver",
    "ManagedAttachmentContentReader",
    "ManagedAttachmentReferenceResolver",
]


@dataclass(frozen=True, slots=True)
class _AttachmentIdentity:
    """The owner/tenant slice the attachment service authorizes against."""

    owner_ref: str
    tenant_id: str


class ManagedAttachmentContentReader:
    """Read verified attachment bytes for one Run's model projection.

    Installed by the Host around model calls; reads re-check the attachment's
    owner scope through :class:`AttachmentService`, so a stale id captured
    earlier cannot be used to read another user's bytes.
    """

    def __init__(self, attachments: AttachmentService, *, owner_ref: str, tenant_id: str) -> None:
        self._attachments = attachments
        self._identity = _AttachmentIdentity(owner_ref=owner_ref, tenant_id=tenant_id)

    async def read(self, attachment_id: str) -> AttachmentContent:
        try:
            record, data = await asyncio.to_thread(
                self._attachments.open_bytes, self._identity, attachment_id
            )
        except AttachmentNotFound:
            raise AttachmentReadError("attachment_not_found") from None
        except AttachmentNotReady:
            raise AttachmentReadError("attachment_not_ready") from None
        except AttachmentError as error:
            raise AttachmentReadError(error.code) from None
        return AttachmentContent(
            data=data,
            mime_type=record.content_type,
            filename=record.filename,
        )


class ManagedAttachmentReferenceResolver:
    """Resolve ready managed attachments and record their message retention."""

    def __init__(self, attachments: AttachmentService) -> None:
        self._attachments = attachments

    def content_reader(self, *, owner_ref: str, tenant_id: str) -> ManagedAttachmentContentReader:
        """Build the reader the model adapter uses for this Run."""

        return ManagedAttachmentContentReader(
            self._attachments,
            owner_ref=owner_ref,
            tenant_id=tenant_id,
        )

    async def resolve_attachment(
        self,
        *,
        identity: AuthenticatedIdentity,
        session_id: str,
        target: AttachmentTarget,
    ) -> ResolvedAttachmentReference | None:
        del session_id  # Attachment authorization is owner-scoped, not session-scoped.
        try:
            record = await asyncio.to_thread(self._attachments.get, identity, target.attachment_id)
        except AttachmentError:
            return None
        if record.status is not AttachmentStatus.READY:
            return None
        if record.content_type in _MANAGED_IMAGE_TYPES:
            return ResolvedAttachmentReference(
                title=record.filename,
                subtitle=f"{record.content_type} · {_size_label(record.size_bytes)}",
                projected_text=(
                    f"Referenced image attachment: {record.filename} "
                    f"({record.content_type}, {record.size_bytes} bytes)."
                ),
                parts=(
                    ImagePart(
                        attachment_id=record.attachment_id,
                        mime_type=record.content_type,
                    ),
                ),
            )
        return await self._resolve_document(identity, record)

    async def _resolve_document(
        self,
        identity: AuthenticatedIdentity,
        record: AttachmentRecord,
    ) -> ResolvedAttachmentReference | None:
        try:
            _, data = await asyncio.to_thread(
                self._attachments.open_bytes, identity, record.attachment_id
            )
        except AttachmentError:
            return None
        header = (
            f"Referenced document attachment: {record.filename} "
            f"({record.content_type}, {record.size_bytes} bytes)."
        )
        try:
            parsed = extract_document_text(mime_type=record.content_type, data=data)
        except AttachmentParseError as error:
            # The upload already passed signature verification; a document that
            # yields no text stays usable for a model with native document
            # support, and is reported as no-text otherwise.
            text = f"{header}\n\nThe document has no extractable text ({error.code})."
        else:
            text = f"{header}\n\n{parsed.text}"
            if parsed.truncated:
                text = f"{text}\n[truncated]"
        if len(text) > _MAX_ATTACHMENT_PROJECTION_CHARS:
            text = text[:_MAX_ATTACHMENT_PROJECTION_CHARS] + "\n[truncated]"
        return ResolvedAttachmentReference(
            title=record.filename,
            subtitle=f"{record.content_type} · {_size_label(record.size_bytes)}",
            projected_text=text,
            parts=(
                FilePart(
                    attachment_id=record.attachment_id,
                    mime_type=record.content_type,
                    filename=record.filename,
                ),
            ),
        )

    async def link_attachments(
        self,
        *,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
        entry_id: str,
        references: Sequence[ReferenceItem],
    ) -> None:
        del session_id
        attachment_ids: list[str] = []
        for reference in references:
            if reference.type not in {ReferenceType.IMAGE, ReferenceType.FILE}:
                continue
            target = reference.target
            if isinstance(target, AttachmentTarget):
                attachment_ids.append(target.attachment_id)
        if not attachment_ids:
            return
        try:
            await asyncio.to_thread(
                self._attachments.link_to_message,
                identity,
                attachment_ids=attachment_ids,
                run_id=run_id,
                entry_id=entry_id,
            )
        except AttachmentNotFound:
            raise MessageReferenceRejected(
                reason="reference_unavailable",
                status=ReferenceStatus.UNAVAILABLE,
            ) from None
        except AttachmentNotReady:
            raise MessageReferenceRejected(
                reason="reference_unavailable",
                status=ReferenceStatus.UNAVAILABLE,
            ) from None
        except AttachmentError as error:
            raise MessageReferenceRejected(
                reason=error.code,
                status=ReferenceStatus.UNAVAILABLE,
            ) from None


def _size_label(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.0f} KB"
    return f"{size_bytes} B"
