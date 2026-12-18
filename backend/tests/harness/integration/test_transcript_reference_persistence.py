"""Transcript v13/v14 结构化引用持久化：往返、旧行兼容、版本敏感与迁移。"""

import sqlite3
from dataclasses import replace
from hashlib import sha256

import pytest

from harness_application.sessions.sqlite_transcript import (  # noqa: PLC2701 - schema guard
    _SCHEMA_VERSION,
    SQLiteTranscript,
)
from harness_application.sessions.transcript import (
    TranscriptEntry,
    TranscriptReferenceDisplay,
)
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import MessageRole
from harness_core.contracts.message_input import (
    LocalMediaTarget,
    QuoteTarget,
    ReferenceItem,
    ReferenceType,
)


def _media_reference(reference_id: str = "ref-media") -> ReferenceItem:
    return ReferenceItem(
        id=reference_id,
        type=ReferenceType.MEDIA,
        target=LocalMediaTarget(media_id="media-1"),
        annotation="重点看第二季",
    )


def _quote_reference(reference_id: str = "ref-quote") -> ReferenceItem:
    return ReferenceItem(
        id=reference_id,
        type=ReferenceType.QUOTE,
        target=QuoteTarget(
            message_id="run-0:assistant",
            revision_id="sha256:" + "0" * 64,
            selected_text="第二季",
            start=2,
            end=5,
        ),
    )


def _old_style_source_version(entry: TranscriptEntry) -> str:
    canonical = f"{entry.schema_version}\0{entry.role.value}\0{entry.content}"
    return f"sha256:{sha256(canonical.encode('utf-8')).hexdigest()}"


def test_references_and_display_roundtrip_through_sqlite(tmp_path) -> None:
    transcript = SQLiteTranscript(tmp_path / "transcript.db")
    transcript.create_session("session-1", owner_ref="subject-1", tenant_id="tenant-1")
    media = _media_reference()
    quote = _quote_reference()
    display = (
        TranscriptReferenceDisplay(
            reference_id="ref-media",
            type=ReferenceType.MEDIA,
            title="示例媒体",
            subtitle="2024 年动画",
            cover_url="https://cdn.example.test/covers/media-1.jpg",
            available=False,
            unavailable_reason="媒体已下架",
        ),
        TranscriptReferenceDisplay(
            reference_id="ref-quote",
            type=ReferenceType.QUOTE,
            title="历史回答节选",
        ),
    )
    assert display[0].to_dict()["cover_url"] == "https://cdn.example.test/covers/media-1.jpg"
    assert "cover_url" not in display[1].to_dict()
    entry = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="",
        references=(media, quote),
        display=display,
    )

    transcript.append("session-1", entry)
    transcript.close()

    reopened = SQLiteTranscript(tmp_path / "transcript.db")
    assert reopened.snapshot("session-1") == (replace(entry, position=1),)
    attempt = reopened.attempt_for_run("session-1", "run-1")
    assert attempt is not None
    assert attempt.references == (media, quote)
    assert attempt.content == ""
    reopened.close()


def test_display_cover_url_is_optional_and_validated() -> None:
    cover_url = "https://cdn.example.test/covers/media-1.jpg"
    display = TranscriptReferenceDisplay(
        reference_id="ref-media",
        type=ReferenceType.MEDIA,
        title="示例媒体",
        cover_url=cover_url,
    )
    assert display.to_dict() == {
        "reference_id": "ref-media",
        "type": "media",
        "title": "示例媒体",
        "cover_url": cover_url,
        "available": True,
    }
    assert TranscriptReferenceDisplay.from_dict(display.to_dict()) == display

    legacy = {"reference_id": "ref-media", "type": "media", "available": True}
    assert TranscriptReferenceDisplay.from_dict(legacy).cover_url is None
    assert TranscriptReferenceDisplay.from_dict({**legacy, "cover_url": ""}).cover_url is None
    assert TranscriptReferenceDisplay.from_dict({**legacy, "cover_url": "   "}).cover_url is None

    with pytest.raises(ContractValidationError, match="display cover_url"):
        TranscriptReferenceDisplay(reference_id="ref-media", type=ReferenceType.MEDIA, cover_url="")
    with pytest.raises(ContractValidationError, match="display cover_url"):
        TranscriptReferenceDisplay.from_dict({**legacy, "cover_url": "x" * 2049})
    with pytest.raises(ContractValidationError, match="display cover_url"):
        TranscriptReferenceDisplay.from_dict({**legacy, "cover_url": "https://a.test/\x00"})
    with pytest.raises(ContractValidationError, match="display cover_url"):
        TranscriptReferenceDisplay.from_dict({**legacy, "cover_url": "https://a.test/\x01"})
    with pytest.raises(ContractValidationError, match="display cover_url"):
        TranscriptReferenceDisplay.from_dict({**legacy, "cover_url": 42})
    with pytest.raises(ContractValidationError, match="unknown fields"):
        TranscriptReferenceDisplay.from_dict({**legacy, "cover": cover_url})


def test_legacy_display_json_without_cover_url_still_loads(tmp_path) -> None:
    path = tmp_path / "transcript.db"
    transcript = SQLiteTranscript(path)
    transcript.create_session("session-1", owner_ref="subject-1", tenant_id="tenant-1")
    transcript.append(
        "session-1",
        TranscriptEntry(
            entry_id="run-1:user",
            run_id="run-1",
            role=MessageRole.USER,
            content="",
            references=(_media_reference(),),
            display=(
                TranscriptReferenceDisplay(
                    reference_id="ref-media",
                    type=ReferenceType.MEDIA,
                    title="示例媒体",
                    subtitle="2024 年动画",
                ),
            ),
        ),
    )
    transcript.close()

    # 模拟本次改动之前写入的 display 快照：没有 cover_url 键。
    legacy_display_json = (
        '[{"reference_id": "ref-media", "type": "media", "title": "示例媒体",'
        ' "subtitle": "2024 年动画", "available": true}]'
    )
    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE transcript_entries SET display_json = ? WHERE entry_id = ?",
        (legacy_display_json, "run-1:user"),
    )
    connection.commit()
    connection.close()

    reopened = SQLiteTranscript(path)
    entries = reopened.snapshot("session-1")
    assert len(entries) == 1
    stored = entries[0]
    assert stored.display[0].cover_url is None
    assert stored.display[0].to_dict() == {
        "reference_id": "ref-media",
        "type": "media",
        "title": "示例媒体",
        "subtitle": "2024 年动画",
        "available": True,
    }
    reopened.close()


def test_v12_rows_without_reference_columns_migrate_to_current_schema(tmp_path) -> None:
    path = tmp_path / "transcript.db"
    transcript = SQLiteTranscript(path)
    transcript.create_session("session-1", owner_ref="subject-1", tenant_id="tenant-1")
    entry = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="旧版消息没有引用。",
    )
    transcript.append("session-1", entry)
    transcript.close()

    connection = sqlite3.connect(path)
    connection.execute("ALTER TABLE transcript_entries DROP COLUMN references_json")
    connection.execute("ALTER TABLE transcript_entries DROP COLUMN display_json")
    connection.execute("PRAGMA user_version = 12")
    connection.commit()
    connection.close()

    upgraded = SQLiteTranscript(path)
    entries = upgraded.snapshot("session-1")
    assert len(entries) == 1
    stored = entries[0]
    assert stored.entry_id == entry.entry_id
    assert stored.position == 1
    assert stored.references == ()
    assert stored.display == ()
    assert stored.source_version == _old_style_source_version(entry)
    assert stored.content_digest == f"sha256:{sha256(entry.content.encode('utf-8')).hexdigest()}"
    upgraded.close()

    # 再次打开不应重跑破坏性迁移，也不应改变数据。
    reopened = SQLiteTranscript(path)
    assert reopened.snapshot("session-1") == entries
    assert int(reopened._connection.execute("PRAGMA user_version").fetchone()[0]) == _SCHEMA_VERSION
    reopened.close()


def test_source_version_and_content_digest_depend_on_references_only() -> None:
    media = _media_reference()
    quote = _quote_reference()
    base = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="正文",
        references=(media, quote),
    )
    reordered = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="正文",
        references=(quote, media),
    )
    display_only = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="正文",
        references=(media, quote),
        display=(TranscriptReferenceDisplay(reference_id="ref-media", type=ReferenceType.MEDIA),),
    )
    plain = TranscriptEntry(
        entry_id="run-1:user",
        run_id="run-1",
        role=MessageRole.USER,
        content="正文",
    )

    assert base.source_version == display_only.source_version
    assert base.content_digest == display_only.content_digest
    assert base.source_version != reordered.source_version
    assert base.content_digest != reordered.content_digest
    assert base.source_version != plain.source_version
    assert base.content_digest != plain.content_digest
    assert plain.source_version == _old_style_source_version(plain)
    assert plain.content_digest == f"sha256:{sha256('正文'.encode()).hexdigest()}"


def test_reference_validation_and_corrupt_persisted_json(tmp_path) -> None:
    media = _media_reference()
    with pytest.raises(ContractValidationError, match="content"):
        TranscriptEntry(
            entry_id="run-1:user",
            run_id="run-1",
            role=MessageRole.USER,
            content="",
        )
    with pytest.raises(ContractValidationError, match="display"):
        TranscriptEntry(
            entry_id="run-1:user",
            run_id="run-1",
            role=MessageRole.USER,
            content="正文",
            references=(media,),
            display=(TranscriptReferenceDisplay(reference_id="other", type=ReferenceType.MEDIA),),
        )

    path = tmp_path / "transcript.db"
    transcript = SQLiteTranscript(path)
    transcript.create_session("session-1", owner_ref="subject-1", tenant_id="tenant-1")
    transcript.append(
        "session-1",
        TranscriptEntry(
            entry_id="run-1:user",
            run_id="run-1",
            role=MessageRole.USER,
            content="正文",
            references=(media,),
        ),
    )
    transcript.close()

    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE transcript_entries SET references_json = ? WHERE entry_id = ?",
        ("not-json", "run-1:user"),
    )
    connection.commit()
    connection.close()

    reopened = SQLiteTranscript(path)
    with pytest.raises(ContractValidationError, match="references"):
        reopened.snapshot("session-1")
    reopened.close()
