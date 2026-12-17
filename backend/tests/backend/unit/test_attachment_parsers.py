"""Attachment document parsing: decompression is bounded per document."""

from __future__ import annotations

import zlib

import pytest

from otakuneko_infrastructure.attachment_parsers import (
    MAX_DECOMPRESSED_BYTES,
    AttachmentParseError,
    extract_document_text,
)


def _pdf_with_flate(payload: bytes) -> bytes:
    return (
        b"%PDF-1.4\n1 0 obj\n<< /Length "
        + str(len(payload)).encode()
        + b" /Filter /FlateDecode >>\nstream\n"
        + payload
        + b"\nendstream\nendobj\nstartxref\n0\n%%EOF\n"
    )


def test_flate_stream_text_is_extracted() -> None:
    content = zlib.compress(b"BT /F1 12 Tf (Hello from PDF) Tj ET")

    document = extract_document_text(mime_type="application/pdf", data=_pdf_with_flate(content))

    assert document.text == "Hello from PDF"
    assert document.truncated is False


def test_flate_decompression_bomb_is_rejected_without_inflating() -> None:
    # Compresses to a few KiB but expands past the shared document budget.
    bomb = zlib.compress(b"0" * (MAX_DECOMPRESSED_BYTES + 1))

    with pytest.raises(AttachmentParseError) as raised:
        extract_document_text(mime_type="application/pdf", data=_pdf_with_flate(bomb))

    assert raised.value.code == "attachment_no_text"
