"""Managed attachment storage for structured composer messages.

Security boundary
-----------------
This module owns the only place where client-supplied bytes and names become
server resources:

* An attachment id is generated on the server (``att_`` plus a UUID4 hex); the
  object key is always that id, never a client path. Reads resolve the id
  through the owner-scoped metadata row before the filesystem is touched.
* The filename is display metadata only. It is reduced to its basename, control
  characters and path separators are removed, and the result is capped at
  ``MAX_FILENAME_LENGTH``. It is never used to build a path.
* The client ``Content-Type`` is not trusted. The declared type must be on a
  fixed allowlist and the bytes must match its signature (PNG, JPEG, WebP, PDF)
  or be valid UTF-8 text for the text family. Unknown or mismatched content is
  rejected before any metadata row exists.
* Uploads enforce both the per-request byte limit and the per-owner quota while
  the body is streamed, so an oversized request never completes a file.
* Bytes are written to a temporary file below the storage root, flushed, and
  atomically renamed into ``objects/<attachment_id>`` before the metadata row is
  written. A crash leaves either an orphan temporary/object file (reclaimed by
  :meth:`AttachmentService.cleanup_orphans`) or a row whose bytes are missing
  (reported as not found), never a row that claims a partially written object.
* Every lookup is scoped by ``(tenant_id, owner_ref)``. A foreign or missing id
  maps to the same :class:`AttachmentNotFound`, so existence is not leaked.

The service keeps persistence injected: it never writes SQL itself, so the
business distribution stays free of infrastructure imports.
"""

from __future__ import annotations

import codecs
import contextlib
import hashlib
import os
import re
import threading
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from otakuneko_services.contracts import utc_now

MAX_FILENAME_LENGTH = 200

TEXT_CONTENT_TYPES = frozenset(
    {
        "text/plain",
        "text/markdown",
        "text/csv",
        "application/json",
    }
)
BINARY_CONTENT_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "application/pdf",
    }
)
ALLOWED_CONTENT_TYPES = TEXT_CONTENT_TYPES | BINARY_CONTENT_TYPES

_ATTACHMENT_ID_PATTERN = re.compile(r"^att_[0-9a-f]{32}$")
_MAGIC_HEAD_BYTES = 16
_TEMPORARY_SUFFIX = ".part"


class AttachmentStatus(StrEnum):
    """Lifecycle state of a managed attachment."""

    UPLOADING = "uploading"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AttachmentError(Exception):
    """Base class for attachment failures with a stable, non-sensitive code."""

    code = "attachment_error"


class AttachmentNotFound(AttachmentError):
    code = "attachment_not_found"


class AttachmentNotReady(AttachmentError):
    code = "attachment_not_ready"


class AttachmentQuotaExceeded(AttachmentError):
    code = "attachment_quota_exceeded"


class AttachmentTooLarge(AttachmentError):
    code = "attachment_too_large"


class AttachmentUnsupported(AttachmentError):
    code = "attachment_unsupported"


class AttachmentLinked(AttachmentError):
    code = "attachment_linked"


class AttachmentIdentity(Protocol):
    """The authenticated principal slice the attachment service needs.

    ``harness_application.identity.AuthenticatedIdentity`` satisfies this
    structurally. Depending on the data contract instead of the harness type
    keeps the business distribution independent from the harness packages.
    """

    @property
    def owner_ref(self) -> str:
        """The resource owner subject used for authorization."""

    @property
    def tenant_id(self) -> str:
        """The tenant the owner belongs to."""


@dataclass(frozen=True, slots=True)
class AttachmentRecord:
    """Owner-scoped attachment metadata; never exposes object keys or paths."""

    attachment_id: str
    owner_ref: str
    tenant_id: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    status: AttachmentStatus
    created_at: datetime
    updated_at: datetime
    failure_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the client-safe metadata projection (no storage details)."""

        return {
            "attachment_id": self.attachment_id,
            "filename": self.filename,
            "content_type": self.content_type,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "status": self.status.value,
            "created_at": _isoformat(self.created_at),
            "updated_at": _isoformat(self.updated_at),
            "failure_reason": self.failure_reason,
        }


def sanitize_filename(filename: str) -> str:
    """Reduce a client filename to safe display metadata.

    Only the basename survives; control characters and path separators are
    removed and the value is capped. The result is never used as a path.
    """

    candidate = filename.replace("\\", "/").rsplit("/", 1)[-1]
    candidate = "".join(
        character for character in candidate if character >= " " and character != "\x7f"
    )
    candidate = candidate.strip()
    if candidate in {"", ".", ".."}:
        raise AttachmentUnsupported()
    return candidate[:MAX_FILENAME_LENGTH]


def _isoformat(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _normalize_content_type(content_type: str) -> str:
    normalized = content_type.split(";", 1)[0].strip().lower()
    if normalized not in ALLOWED_CONTENT_TYPES:
        raise AttachmentUnsupported()
    return normalized


def _matches_binary_signature(content_type: str, head: bytes) -> bool:
    if content_type == "image/png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/jpeg":
        return head.startswith(b"\xff\xd8\xff")
    if content_type == "image/webp":
        return len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if content_type == "application/pdf":
        return head.startswith(b"%PDF-")
    return False


class AttachmentRepositoryPort(Protocol):
    """Persistence surface implemented by the infrastructure distribution.

    Keeping the contract as a Protocol lets this business module stay free of
    infrastructure imports while still type-checking the injected repository.
    Every method is owner-scoped; implementations enforce that themselves.
    """

    def create(self, record: AttachmentRecord) -> None: ...

    def find(
        self, *, tenant_id: str, owner_ref: str, attachment_id: str
    ) -> AttachmentRecord | None: ...

    def quota_used(self, *, tenant_id: str, owner_ref: str) -> int: ...

    def total_quota_used(self) -> int: ...

    def linked_message_count(self, attachment_id: str) -> int: ...

    def mark_cancelled(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        attachment_id: str,
        updated_at: datetime,
    ) -> bool: ...

    def link_many(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        run_id: str,
        entry_id: str,
        attachment_ids: list[str],
        created_at: datetime,
    ) -> None: ...

    def links_for_runs(
        self, *, tenant_id: str, owner_ref: str, run_ids: list[str]
    ) -> dict[str, tuple[str, ...]]: ...

    def list_orphans(self, cutoff: datetime) -> list[AttachmentRecord]: ...

    def delete_orphan(self, attachment_id: str, cutoff: datetime) -> bool: ...

    def delete_owner(self, *, tenant_id: str, owner_ref: str) -> tuple[str, ...]: ...


class AttachmentService:
    """Stream authenticated uploads into server-named objects plus metadata rows."""

    def __init__(
        self,
        repository: AttachmentRepositoryPort,
        storage_root: Path,
        *,
        max_bytes: int,
        quota_bytes: int,
        global_quota_bytes: int | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if (
            max_bytes <= 0
            or quota_bytes <= 0
            or (global_quota_bytes is not None and global_quota_bytes <= 0)
        ):
            raise ValueError("attachment byte limits must be positive")
        self._repository = repository
        self._storage_root = storage_root
        self._objects_root = storage_root / "objects"
        self._temporary_root = storage_root / "temporary"
        self._max_bytes = max_bytes
        self._quota_bytes = quota_bytes
        self._global_quota_bytes = global_quota_bytes
        self._clock = clock
        # SQLite/Postgres quotas are checked then written as two statements; the
        # lock serializes the local check-and-insert window so concurrent uploads
        # cannot both pass the same remaining quota in this process.
        self._quota_lock = threading.Lock()

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    @property
    def quota_bytes(self) -> int:
        return self._quota_bytes

    @property
    def storage_root(self) -> Path:
        return self._storage_root

    async def upload(
        self,
        identity: AttachmentIdentity,
        *,
        filename: str,
        content_type: str,
        declared_size: int | None,
        chunks: AsyncIterator[bytes],
    ) -> AttachmentRecord:
        """Stream one attachment to managed storage and record its metadata.

        The body is consumed incrementally; ``AttachmentTooLarge`` is raised as
        soon as the limit is crossed and no metadata row is written for rejected
        or unverifiable content.
        """

        owner_ref, tenant_id = _owner(identity)
        display_name = sanitize_filename(filename)
        normalized_type = _normalize_content_type(content_type)
        if declared_size is not None and declared_size > self._max_bytes:
            raise AttachmentTooLarge()

        attachment_id = f"att_{uuid.uuid4().hex}"
        object_path = self._objects_root / attachment_id
        temporary_path = self._temporary_root / f"{uuid.uuid4().hex}{_TEMPORARY_SUFFIX}"
        is_text = normalized_type in TEXT_CONTENT_TYPES
        decoder = codecs.getincrementaldecoder("utf-8")() if is_text else None
        head = bytearray()
        digest = hashlib.sha256()
        size = 0
        try:
            self._temporary_root.mkdir(parents=True, exist_ok=True)
            self._objects_root.mkdir(parents=True, exist_ok=True)
            with temporary_path.open("wb") as handle:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > self._max_bytes:
                        raise AttachmentTooLarge()
                    if is_text:
                        assert decoder is not None
                        if b"\x00" in chunk:
                            raise AttachmentUnsupported()
                        try:
                            decoder.decode(chunk)
                        except UnicodeDecodeError:
                            raise AttachmentUnsupported() from None
                    elif len(head) < _MAGIC_HEAD_BYTES:
                        head.extend(chunk[: _MAGIC_HEAD_BYTES - len(head)])
                    digest.update(chunk)
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            if size == 0:
                raise AttachmentUnsupported()
            if is_text:
                assert decoder is not None
                try:
                    decoder.decode(b"", final=True)
                except UnicodeDecodeError:
                    raise AttachmentUnsupported() from None
            elif not _matches_binary_signature(normalized_type, bytes(head)):
                raise AttachmentUnsupported()

            now = self._clock()
            record = AttachmentRecord(
                attachment_id=attachment_id,
                owner_ref=owner_ref,
                tenant_id=tenant_id,
                filename=display_name,
                content_type=normalized_type,
                size_bytes=size,
                sha256=digest.hexdigest(),
                status=AttachmentStatus.READY,
                created_at=now,
                updated_at=now,
            )
            with self._quota_lock:
                used = self._repository.quota_used(tenant_id=tenant_id, owner_ref=owner_ref)
                if used + size > self._quota_bytes:
                    raise AttachmentQuotaExceeded()
                if self._global_quota_bytes is not None:
                    total = self._repository.total_quota_used()
                    if total + size > self._global_quota_bytes:
                        raise AttachmentQuotaExceeded()
                os.replace(temporary_path, object_path)
                self._repository.create(record)
        except BaseException:
            with contextlib.suppress(OSError):
                temporary_path.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                object_path.unlink(missing_ok=True)
            raise
        return record

    def get(self, identity: AttachmentIdentity, attachment_id: str) -> AttachmentRecord:
        """Return the owner's attachment metadata or raise ``AttachmentNotFound``."""

        owner_ref, tenant_id = _owner(identity)
        record = self._repository.find(
            tenant_id=tenant_id,
            owner_ref=owner_ref,
            attachment_id=attachment_id,
        )
        if record is None:
            raise AttachmentNotFound()
        return record

    def open_bytes(
        self, identity: AttachmentIdentity, attachment_id: str
    ) -> tuple[AttachmentRecord, bytes]:
        """Authorize an attachment and return its metadata plus exact bytes."""

        record = self.get(identity, attachment_id)
        if record.status in {AttachmentStatus.FAILED, AttachmentStatus.CANCELLED}:
            raise AttachmentNotFound()
        if record.status is not AttachmentStatus.READY:
            raise AttachmentNotReady()
        try:
            data = self._object_path(record.attachment_id).read_bytes()
        except OSError:
            raise AttachmentNotFound() from None
        return record, data

    def cancel(self, identity: AttachmentIdentity, attachment_id: str) -> None:
        """Cancel an unlinked attachment and delete its object (idempotent)."""

        owner_ref, tenant_id = _owner(identity)
        record = self.get(identity, attachment_id)
        if record.status is AttachmentStatus.CANCELLED:
            return
        if record.status not in {AttachmentStatus.READY, AttachmentStatus.FAILED}:
            raise AttachmentNotReady()
        if self._repository.linked_message_count(attachment_id) > 0:
            raise AttachmentLinked()
        cancelled = self._repository.mark_cancelled(
            tenant_id=tenant_id,
            owner_ref=owner_ref,
            attachment_id=record.attachment_id,
            updated_at=self._clock(),
        )
        if not cancelled:
            raise AttachmentNotFound()
        with contextlib.suppress(OSError):
            self._object_path(record.attachment_id).unlink(missing_ok=True)

    def link_to_message(
        self,
        identity: AttachmentIdentity,
        *,
        attachment_ids: Sequence[str],
        run_id: str,
        entry_id: str,
    ) -> None:
        """Attach ready attachments to one message reference (idempotent)."""

        if not run_id or not entry_id:
            raise ValueError("run_id and entry_id are required")
        owner_ref, tenant_id = _owner(identity)
        ordered = list(dict.fromkeys(attachment_ids))
        for attachment_id in ordered:
            record = self._repository.find(
                tenant_id=tenant_id,
                owner_ref=owner_ref,
                attachment_id=attachment_id,
            )
            if record is None:
                raise AttachmentNotFound()
            if record.status is not AttachmentStatus.READY:
                raise AttachmentNotReady()
        if not ordered:
            return
        self._repository.link_many(
            tenant_id=tenant_id,
            owner_ref=owner_ref,
            run_id=run_id,
            entry_id=entry_id,
            attachment_ids=ordered,
            created_at=self._clock(),
        )

    def referenced_attachments(
        self, identity: AttachmentIdentity, *, run_ids: Sequence[str]
    ) -> dict[str, tuple[str, ...]]:
        """Map each requested run id to its referenced attachment ids."""

        owner_ref, tenant_id = _owner(identity)
        unique = list(dict.fromkeys(run_ids))
        if not unique:
            return {}
        links = self._repository.links_for_runs(
            tenant_id=tenant_id,
            owner_ref=owner_ref,
            run_ids=unique,
        )
        return {run_id: links.get(run_id, ()) for run_id in unique}

    def links_for_run(self, identity: AttachmentIdentity, run_id: str) -> tuple[str, ...]:
        """Return the attachment ids referenced by one run."""

        return self.referenced_attachments(identity, run_ids=(run_id,))[run_id]

    def cleanup_orphans(self, *, older_than_seconds: int) -> int:
        """Delete unlinked attachments and stale temporary files older than the TTL.

        Returns the number of metadata rows removed. Object files of remaining
        rows are left alone, and rows that gained a message link are skipped by
        the repository's check-and-delete guard.
        """

        cutoff = self._clock() - timedelta(seconds=max(0, older_than_seconds))
        removed = 0
        for record in self._repository.list_orphans(cutoff):
            if not self._repository.delete_orphan(record.attachment_id, cutoff):
                continue
            with contextlib.suppress(OSError):
                self._object_path(record.attachment_id).unlink(missing_ok=True)
            removed += 1
        self._cleanup_temporary_files(cutoff)
        return removed

    def purge_owner(self, identity: AttachmentIdentity) -> int:
        """Erase every attachment row and managed object for one owner."""

        owner_ref, tenant_id = _owner(identity)
        with self._quota_lock:
            attachment_ids = self._repository.delete_owner(tenant_id=tenant_id, owner_ref=owner_ref)
        for attachment_id in attachment_ids:
            with contextlib.suppress(OSError):
                self._object_path(attachment_id).unlink(missing_ok=True)
        return len(attachment_ids)

    def _object_path(self, attachment_id: str) -> Path:
        if _ATTACHMENT_ID_PATTERN.fullmatch(attachment_id) is None:
            raise AttachmentNotFound()
        return self._objects_root / attachment_id

    def _cleanup_temporary_files(self, cutoff: datetime) -> None:
        if not self._temporary_root.is_dir():
            return
        cutoff_timestamp = cutoff.timestamp()
        for path in self._temporary_root.glob(f"*{_TEMPORARY_SUFFIX}"):
            try:
                if path.stat().st_mtime < cutoff_timestamp:
                    path.unlink(missing_ok=True)
            except OSError:
                continue


def _owner(identity: AttachmentIdentity) -> tuple[str, str]:
    return identity.owner_ref, identity.tenant_id
