"""Port types for reading already-authorized attachment bytes during model projection.

Model adapters never open attachment storage themselves. The Host or application
layer installs a reader for the duration of one model call and the gateway asks it
for the verified bytes of a single attachment. Failures carry a stable, safe code
so diagnostics never include storage paths, credentials or content.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class AttachmentContent:
    """Verified attachment bytes and metadata; held in memory only for one call."""

    data: bytes
    mime_type: str
    filename: str


class AttachmentReadError(RuntimeError):
    """Attachment bytes could not be read; ``code`` is a safe diagnostic token."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message if message is not None else code)


class AttachmentContentReader(Protocol):
    """Reads one already-authorized attachment by its stable identifier."""

    async def read(self, attachment_id: str) -> AttachmentContent: ...


_READER: ContextVar[AttachmentContentReader | None] = ContextVar(
    "harness_attachment_content_reader",
    default=None,
)


@contextmanager
def use_attachment_reader(reader: AttachmentContentReader | None) -> Iterator[None]:
    """Install ``reader`` for the duration of the block and restore the previous one."""

    token = _READER.set(reader)
    try:
        yield
    finally:
        _READER.reset(token)


def current_attachment_reader() -> AttachmentContentReader | None:
    """Return the reader installed for the current model call, if any."""

    return _READER.get()


__all__ = [
    "AttachmentContent",
    "AttachmentContentReader",
    "AttachmentReadError",
    "current_attachment_reader",
    "use_attachment_reader",
]
