"""Unit tests for the streaming archive index builder, reader and lookup."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from otakuneko_infrastructure.archive_index import (
    ArchiveImportError,
    ArchiveIndexBuilder,
    ArchiveIndexLookup,
    ArchiveIndexReader,
    import_archive_zip,
)
from otakuneko_services.provider_contracts import (
    ProviderDetailRequest,
    ProviderEntityRef,
    ProviderError,
    ProviderSearchRequest,
)

_SUBJECT = {
    "id": 12,
    "type": 2,
    "name": "Frieren: Beyond Journey's End",
    "name_cn": "葬送的芙莉莲",
    "summary": "An elf mage retraces a journey.",
    "date": "2023-09-29",
    "platform": "TV",
    "eps": 28,
    "volumes": 0,
    "rating": {"score": 8.9, "count": 1234},
    "tags": [{"name": "fantasy", "count": 100}, {"name": "travel", "count": 40}],
    "images": {"large": "https://lain.bgm.tv/pic/cover/l/frieren.jpg"},
}
_BOOK = {
    "id": 7,
    "type": 1,
    "name": "A Quiet Book",
    "name_cn": "",
    "date": "2019-01-01",
}
_UNKNOWN_TYPE = {"id": 99, "type": 42, "name": "Mystery Show"}
_EPISODES = [
    {
        "id": 1001,
        "subject_id": 12,
        "sort": 1.0,
        "name": "Episode 1",
        "name_cn": "第一话",
        "airdate": "2023-09-29",
        "type": 0,
        "duration": "00:24:00",
        "ep": 1,
        "subject_type": 2,
        "dub": "",
        "crt": "",
    },
    {
        "id": 1002,
        "subject_id": 12,
        "sort": 2.0,
        "name": "Episode 2",
        "name_cn": "第二话",
        "airdate": "2023-10-06",
        "type": 0,
        "duration": "00:24:00",
        "ep": 2,
        "subject_type": 2,
        "dub": "",
        "crt": "",
    },
]


def _lines(records: list[dict]) -> str:
    return "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n"


def _write_archive(
    path: Path,
    *,
    subjects: list[dict],
    episodes: list[dict] | None = None,
    extra_subject_lines: tuple[str, ...] = (),
    extras: dict[str, str] | None = None,
) -> Path:
    subject_payload = _lines(subjects) + "".join(line + "\n" for line in extra_subject_lines)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("subject.jsonlines", subject_payload)
        if episodes:
            archive.writestr("episode.jsonlines", _lines(episodes))
        for name, content in (extras or {}).items():
            archive.writestr(name, content)
    return path


def _make_zip(tmp_path: Path) -> Path:
    return _write_archive(
        tmp_path / "bangumi-archive.zip",
        subjects=[_SUBJECT, _BOOK, _UNKNOWN_TYPE],
        episodes=_EPISODES,
        extra_subject_lines=("this is not json",),
        extras={
            "person.jsonlines": _lines([{"id": 5, "name": "A"}, {"id": 6, "name": "B"}]),
            "README.txt": "not a record file\n",
        },
    )


def test_streaming_import_counts_records_failures_and_skips(tmp_path: Path) -> None:
    archive_path = _make_zip(tmp_path)
    index_path = tmp_path / "index.sqlite3"
    progress_batches: list[int] = []

    stats = import_archive_zip(
        archive_path,
        index_path,
        batch_size=2,
        progress_cb=lambda current: progress_batches.append(current.record_count),
    )

    assert stats.subject_count == 3
    assert stats.episode_count == 2
    assert stats.record_count == 5
    assert stats.failed_records == 1
    assert stats.skipped_records == 2
    assert stats.file_count == 3
    assert stats.total_bytes > 0
    assert progress_batches
    assert index_path.is_file()

    reader = ArchiveIndexReader(index_path)
    try:
        stored = reader.stats()
        assert stored["subject_count"] == 3
        assert stored["episode_count"] == 2
        assert stored["failed_records"] == 1
        assert stored["skipped_records"] == 2
    finally:
        reader.close()


def test_reader_returns_normalized_subjects_and_episodes(tmp_path: Path) -> None:
    index_path = tmp_path / "index.sqlite3"
    import_archive_zip(_make_zip(tmp_path), index_path)
    reader = ArchiveIndexReader(index_path)
    try:
        subject = reader.lookup_subject("12")
        assert subject is not None
        assert subject["title"] == "Frieren: Beyond Journey's End"
        assert subject["title_cn"] == "葬送的芙莉莲"
        assert subject["media_type"] == "anime"
        assert subject["rating_score"] == pytest.approx(8.9)
        assert subject["rating_count"] == 1234
        assert subject["tags"] == ["fantasy", "travel"]
        assert subject["eps"] == 28
        assert subject["image_url"].endswith("frieren.jpg")
        assert subject["date"] == "2023-09-29"

        assert reader.lookup_subject("99")["media_type"] == "other"
        assert reader.lookup_subject("missing") is None

        episodes = reader.list_episodes("12")
        assert [episode["episode_id"] for episode in episodes] == ["1001", "1002"]
        assert episodes[0]["name_cn"] == "第一话"
        assert episodes[1]["ep"] == 2
    finally:
        reader.close()


def test_search_subjects_fts_media_filter_and_pagination(tmp_path: Path) -> None:
    index_path = tmp_path / "index.sqlite3"
    import_archive_zip(_make_zip(tmp_path), index_path)
    reader = ArchiveIndexReader(index_path)
    try:
        by_translated = reader.search_subjects("芙莉莲")
        assert by_translated["total"] == 1
        assert by_translated["items"][0]["subject_id"] == "12"

        by_latin = reader.search_subjects("Frieren")
        assert by_latin["total"] == 1

        books_only = reader.search_subjects("", media_types=["book"])
        assert books_only["total"] == 1
        assert books_only["items"][0]["subject_id"] == "7"

        page = reader.search_subjects("", limit=2)
        assert page["total"] == 3
        assert page["limit"] == 2
        assert len(page["items"]) == 2
        assert page["offset"] == 0

        second = reader.search_subjects("", limit=2, offset=2)
        assert len(second["items"]) == 1
        assert {item["subject_id"] for item in page["items"]} & {
            item["subject_id"] for item in second["items"]
        } == set()

        short_prefix = reader.search_subjects("神", limit=5)
        assert short_prefix["total"] == 0
    finally:
        reader.close()


def test_builder_api_round_trips(tmp_path: Path) -> None:
    index_path = tmp_path / "custom" / "index.sqlite3"
    builder = ArchiveIndexBuilder(index_path)
    builder.open()
    builder.initialize()
    builder.add_subjects(
        [
            {
                "subject_id": "1",
                "type": 2,
                "media_type": "anime",
                "title": "Direct Subject",
                "title_cn": "直接主题",
                "summary": None,
                "date": "2020",
                "platform": None,
                "eps": 1,
                "volumes": 0,
                "rating_score": None,
                "rating_count": None,
                "tags_json": "[]",
                "image_url": None,
                "raw_json": None,
            }
        ]
    )
    builder.add_episodes(
        [
            {
                "episode_id": "e1",
                "subject_id": "1",
                "sort": 1.0,
                "ep": 1,
                "name": "Direct Episode",
                "name_cn": None,
                "airdate": None,
                "type": 0,
                "duration": None,
                "dub": None,
                "crt": None,
                "subject_type": 2,
                "raw_json": None,
            }
        ]
    )
    builder.set_meta("custom", "value")
    builder.finalize()

    reader = ArchiveIndexReader(index_path)
    try:
        assert reader.stats()["subject_count"] == 1
        assert reader.stats()["episode_count"] == 1
        assert reader.lookup_subject("1")["title"] == "Direct Subject"
        assert reader.lookup_episode("e1")["name"] == "Direct Episode"
    finally:
        reader.close()


def test_lookup_requires_active_dataset_and_serves_provider_contracts(tmp_path: Path) -> None:
    index_path = tmp_path / "index.sqlite3"
    import_archive_zip(_make_zip(tmp_path), index_path)
    lookup = ArchiveIndexLookup()
    try:
        with pytest.raises(ProviderError) as unavailable:
            asyncio.run(lookup.search(ProviderSearchRequest("frieren")))
        assert unavailable.value.kind == "unavailable"

        lookup.set_active(index_path)
        page = asyncio.run(lookup.search(ProviderSearchRequest("frieren", limit=10)))
        assert len(page.items) == 1
        item = page.items[0]
        assert item.ref.provider == "bangumi"
        assert item.ref.entity_type == "subject"
        assert item.ref.external_id == "12"
        assert item.media_type == "anime"
        assert item.release_year == 2023
        assert item.score == pytest.approx(8.9)
        assert item.titles[0].title == "Frieren: Beyond Journey's End"

        filtered = asyncio.run(
            lookup.search(ProviderSearchRequest("", media_types=frozenset({"book"})))
        )
        assert [entry.ref.external_id for entry in filtered.items] == ["7"]

        entity = asyncio.run(
            lookup.get_entity(ProviderDetailRequest(ProviderEntityRef("bangumi", "subject", "12")))
        )
        assert entity.media_type == "anime"
        assert entity.entity_kind == "work"
        assert entity.titles[0].is_primary is True
        assert entity.titles[1].title == "葬送的芙莉莲"
        assert entity.titles[1].language == "zh"
        assert entity.fields["summary"].value == "An elf mage retraces a journey."
        assert entity.fields["tags"].value == ["fantasy", "travel"]
        assert entity.fields["eps"].value == 28
        assert entity.ratings[0].score == pytest.approx(8.9)
        assert entity.ratings[0].vote_count == 1234
        assert entity.ref.url == "https://bgm.tv/subject/12"

        episode = asyncio.run(
            lookup.get_entity(
                ProviderDetailRequest(ProviderEntityRef("bangumi", "episode", "1001"))
            )
        )
        assert episode.entity_kind == "episode"
        assert episode.titles[0].title == "Episode 1"

        with pytest.raises(ProviderError) as missing:
            asyncio.run(
                lookup.get_entity(
                    ProviderDetailRequest(ProviderEntityRef("bangumi", "subject", "404"))
                )
            )
        assert missing.value.kind == "not_found"

        with pytest.raises(ProviderError) as unsupported:
            asyncio.run(
                lookup.get_entity(
                    ProviderDetailRequest(ProviderEntityRef("anilist", "subject", "12"))
                )
            )
        assert unsupported.value.kind == "unsupported"
    finally:
        lookup.close()

    with pytest.raises(ProviderError) as after_close:
        asyncio.run(lookup.search(ProviderSearchRequest("frieren")))
    assert after_close.value.kind == "unavailable"


def test_search_cursor_and_invalid_cursor(tmp_path: Path) -> None:
    index_path = tmp_path / "index.sqlite3"
    import_archive_zip(_make_zip(tmp_path), index_path)
    lookup = ArchiveIndexLookup(index_path)
    try:
        first = asyncio.run(lookup.search(ProviderSearchRequest("", limit=2)))
        assert len(first.items) == 2
        assert first.next_cursor == "2"

        second = asyncio.run(
            lookup.search(ProviderSearchRequest("", limit=2, cursor=first.next_cursor))
        )
        assert len(second.items) == 1
        assert second.next_cursor is None

        with pytest.raises(ProviderError) as invalid:
            asyncio.run(lookup.search(ProviderSearchRequest("", cursor="not-a-number")))
        assert invalid.value.kind == "invalid_response"

        with pytest.raises(ProviderError) as negative:
            asyncio.run(lookup.search(ProviderSearchRequest("", cursor="-1")))
        assert negative.value.kind == "invalid_response"
    finally:
        lookup.close()


def test_import_rejects_invalid_and_traversing_zips(tmp_path: Path) -> None:
    with pytest.raises(ArchiveImportError):
        import_archive_zip(tmp_path / "missing.zip", tmp_path / "index.sqlite3")

    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"this is not a zip file")
    with pytest.raises(ArchiveImportError):
        import_archive_zip(broken, tmp_path / "broken-index.sqlite3")

    traversal = tmp_path / "traversal.zip"
    with zipfile.ZipFile(traversal, "w") as archive:
        archive.writestr("../escape.jsonlines", "{}\n")
    with pytest.raises(ArchiveImportError):
        import_archive_zip(traversal, tmp_path / "traversal-index.sqlite3")

    absolute = tmp_path / "absolute.zip"
    with zipfile.ZipFile(absolute, "w") as archive:
        archive.writestr("/tmp/escape.jsonlines", "{}\n")
    with pytest.raises(ArchiveImportError):
        import_archive_zip(absolute, tmp_path / "absolute-index.sqlite3")

    no_records = tmp_path / "no-records.zip"
    with zipfile.ZipFile(no_records, "w") as archive:
        archive.writestr("person.jsonlines", "{}\n")
    with pytest.raises(ArchiveImportError):
        import_archive_zip(no_records, tmp_path / "no-records-index.sqlite3")


def _two_indexes(tmp_path: Path) -> tuple[Path, Path]:
    first = tmp_path / "v1" / "index.sqlite3"
    first.parent.mkdir()
    import_archive_zip(_write_archive(tmp_path / "v1.zip", subjects=[_SUBJECT]), first)
    second = tmp_path / "v2" / "index.sqlite3"
    second.parent.mkdir()
    import_archive_zip(
        _write_archive(
            tmp_path / "v2.zip",
            subjects=[{**_SUBJECT, "id": 13, "name": "Second Show"}],
        ),
        second,
    )
    return first, second


def test_lookup_leases_keep_retired_reader_until_released(tmp_path: Path) -> None:
    first, second = _two_indexes(tmp_path)
    lookup = ArchiveIndexLookup(first)
    try:
        path, reader = lookup.acquire()
        assert path == first
        assert lookup.path_in_use(first) is True
        assert reader.lookup_subject("12") is not None

        lookup.set_active(second)
        assert lookup.active_index_path == second
        # The lease keeps the retired reader (and its Windows file handle) alive.
        assert lookup.path_in_use(first) is True
        assert lookup.releases_pending(first) == 1
        assert reader.closed is False
        assert asyncio.run(lookup.search(ProviderSearchRequest("Second"))) is not None

        lookup.release(first)
        assert lookup.path_in_use(first) is False
        assert reader.closed is True
        with pytest.raises(sqlite3.ProgrammingError):
            reader.lookup_subject("12")
    finally:
        lookup.close()


def test_lookup_close_path_and_wait_idle(tmp_path: Path) -> None:
    first, _ = _two_indexes(tmp_path)
    lookup = ArchiveIndexLookup(first)
    try:
        path, reader = lookup.acquire()
        assert asyncio.run(lookup.wait_idle(first, timeout=0.02)) is False
        assert lookup.close_path(first) is False

        lookup.release(path)
        assert lookup.close_path(first) is True
        assert reader.closed is True
        assert lookup.path_in_use(first) is False
        assert asyncio.run(lookup.wait_idle(first, timeout=0.02)) is True

        lookup.set_active(None)
        with pytest.raises(ProviderError) as unavailable:
            lookup.acquire()
        assert unavailable.value.kind == "unavailable"
    finally:
        lookup.close()
