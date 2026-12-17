"""Restricted text extraction for managed attachment documents.

Only the formats the product accepts are parsed, and every parser is bounded so
a hostile or broken file cannot exhaust memory or produce unbounded prompt text:

* ``text/plain``, ``text/markdown``, ``text/csv`` and ``application/json`` are
  decoded as UTF-8.
* ``application/pdf`` is parsed with a tiny, allocation-bounded extractor that
  reads uncompressed or Flate-compressed content streams and collects the
  strings drawn by text-showing operators. Scanned pages simply contribute no
  text instead of failing the whole document.

Nothing here trusts the declared MIME type on its own: the attachment service
has already verified the bytes against the type before this module runs. The
extracted text is untrusted data and is projected as such by the ContextBuilder.
"""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass

MAX_EXTRACTED_CHARS = 200_000
MAX_DECOMPRESSED_BYTES = 8 * 1024 * 1024

_TEXT_TYPES = frozenset({"text/plain", "text/markdown", "text/csv", "application/json"})
_PDF_TYPE = "application/pdf"

_STREAM_PATTERN = re.compile(rb"<<(?P<dict>[^<>]*?)>>\s*stream\r?\n", re.DOTALL)


class AttachmentParseError(RuntimeError):
    """The attachment content could not be parsed; ``code`` is safe to expose."""

    def __init__(self, code: str = "attachment_parse_failed") -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True, kw_only=True)
class ParsedDocument:
    """Extracted document text plus the reason it was truncated, if any."""

    text: str
    truncated: bool = False


def extract_document_text(*, mime_type: str, data: bytes) -> ParsedDocument:
    """Extract bounded plain text from a verified document attachment."""

    normalized = mime_type.split(";", 1)[0].strip().lower()
    if normalized in _TEXT_TYPES:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise AttachmentParseError("attachment_parse_failed") from None
    elif normalized == _PDF_TYPE:
        text = _pdf_text(data)
    else:
        raise AttachmentParseError("attachment_unsupported")
    if "\x00" in text:
        text = text.replace("\x00", "")
    truncated = len(text) > MAX_EXTRACTED_CHARS
    if truncated:
        text = text[:MAX_EXTRACTED_CHARS]
    text = text.strip()
    if not text:
        raise AttachmentParseError("attachment_no_text")
    return ParsedDocument(text=text, truncated=truncated)


def _pdf_text(data: bytes) -> str:
    """Collect text drawn by uncompressed or Flate-compressed content streams.

    The decompressed budget is shared by every stream in the document, so many
    small-but-amplifying streams cannot multiply the per-stream bound.
    """

    collected: list[str] = []
    remaining = MAX_DECOMPRESSED_BYTES
    for match in _STREAM_PATTERN.finditer(data):
        dictionary = match.group("dict")
        start = match.end()
        end = data.find(b"endstream", start)
        if end < 0:
            continue
        content = data[start:end]
        if b"/FlateDecode" in dictionary:
            if remaining <= 0:
                break
            inflated = _inflate(content, limit=remaining)
            if inflated is None:
                continue
            remaining -= len(inflated)
            content = inflated
        collected.append(_content_stream_text(content))
    return "\n".join(part for part in collected if part.strip())


def _inflate(content: bytes, *, limit: int = MAX_DECOMPRESSED_BYTES) -> bytes | None:
    """Inflate one stream without ever materializing more than ``limit`` bytes."""

    if limit <= 0:
        return None
    stripped = content.strip(b"\r\n")
    decompressor = zlib.decompressobj()
    try:
        inflated = decompressor.decompress(stripped, limit + 1)
    except zlib.error:
        return None
    if len(inflated) > limit or decompressor.unconsumed_tail:
        return None
    return inflated if inflated else None


def _content_stream_text(content: bytes) -> str:
    """Extract strings from text-showing operators in one content stream."""

    pieces: list[str] = []
    index = 0
    length = len(content)
    while index < length:
        if content[index] == 0x28:  # "("
            value, index = _read_pdf_string(content, index + 1)
            if value is not None:
                pieces.append(value)
            continue
        index += 1
    return " ".join(pieces)


def _read_pdf_string(content: bytes, index: int) -> tuple[str | None, int]:
    depth = 1
    out = bytearray()
    while index < len(content):
        byte = content[index]
        if byte == 0x5C:  # backslash
            if index + 1 >= len(content):
                return None, len(content)
            escape = content[index + 1]
            if escape in b"nrtbf":
                escaped = {0x6E: b"\n", 0x72: b"\r", 0x74: b"\t", 0x62: b"\b", 0x66: b"\f"}
                out.extend(escaped[escape])
                index += 2
                continue
            if escape in b"()\\":
                out.append(escape)
                index += 2
                continue
            if 0x30 <= escape <= 0x37:
                digits = bytearray()
                while index + 1 < len(content) and len(digits) < 3:
                    candidate = content[index + 1]
                    if not 0x30 <= candidate <= 0x37:
                        break
                    digits.append(candidate)
                    index += 1
                out.append(int(digits.decode("ascii"), 8) & 0xFF)
                index += 1
                continue
            index += 2
            continue
        if byte == 0x28:  # nested "("
            depth += 1
        elif byte == 0x29:  # ")"
            depth -= 1
            if depth == 0:
                return _decode_pdf_string(bytes(out)), index + 1
        out.append(byte)
        index += 1
    return None, index


def _decode_pdf_string(raw: bytes) -> str | None:
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace")
    return raw.decode("latin-1", errors="replace")


__all__ = ["AttachmentParseError", "MAX_EXTRACTED_CHARS", "ParsedDocument", "extract_document_text"]
