"""Streaming, read-optimized index over a Bangumi Archive snapshot.

The index lives in a dedicated SQLite database so that a full archive import
never touches the business database. The importer streams ZIP members line by
line; nothing larger than a record batch is materialized in memory.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import threading
import zipfile
from collections.abc import Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from otakuneko_services.provider_contracts import (
    ProviderDetailRequest,
    ProviderEntity,
    ProviderEntityRef,
    ProviderError,
    ProviderField,
    ProviderImage,
    ProviderRating,
    ProviderSearchItem,
    ProviderSearchPage,
    ProviderSearchRequest,
    ProviderTitle,
)

ARCHIVE_SCHEMA_VERSION = "1"
ARCHIVE_PROVIDER_ID = "bangumi"
ARCHIVE_SOURCE_ID = "bangumi.archive"

TYPE_TO_MEDIA: dict[int, str] = {
    1: "book",
    2: "anime",
    3: "music",
    4: "game",
    6: "tv",
}

SUBJECT_COLUMNS: tuple[str, ...] = (
    "subject_id",
    "type",
    "media_type",
    "title",
    "title_cn",
    "summary",
    "date",
    "platform",
    "eps",
    "volumes",
    "rating_score",
    "rating_count",
    "tags_json",
    "image_url",
    "raw_json",
)
EPISODE_COLUMNS: tuple[str, ...] = (
    "episode_id",
    "subject_id",
    "sort",
    "ep",
    "name",
    "name_cn",
    "airdate",
    "type",
    "duration",
    "dub",
    "crt",
    "subject_type",
    "raw_json",
)

_SUBJECT_MEMBER = "subject.jsonlines"
_EPISODE_MEMBER = "episode.jsonlines"
_SUPPORTED_MEMBERS = frozenset({_SUBJECT_MEMBER, _EPISODE_MEMBER})
_RAW_RECORD_LIMIT = 16_384
_MAX_SEARCH_LIMIT = 100

_ARCHIVE_SCHEMA = (
    "CREATE TABLE archive_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID",
    """
    CREATE TABLE archive_subjects(
        subject_id TEXT PRIMARY KEY,
        type INTEGER NULL,
        media_type TEXT NOT NULL,
        title TEXT NOT NULL,
        title_cn TEXT NULL,
        summary TEXT NULL,
        date TEXT NULL,
        platform TEXT NULL,
        eps INTEGER NULL,
        volumes INTEGER NULL,
        rating_score REAL NULL,
        rating_count INTEGER NULL,
        tags_json TEXT NULL,
        image_url TEXT NULL,
        raw_json TEXT NULL
    )
    """,
    """
    CREATE TABLE archive_episodes(
        episode_id TEXT PRIMARY KEY,
        subject_id TEXT NULL,
        sort REAL NULL,
        ep INTEGER NULL,
        name TEXT NULL,
        name_cn TEXT NULL,
        airdate TEXT NULL,
        type INTEGER NULL,
        duration TEXT NULL,
        dub TEXT NULL,
        crt TEXT NULL,
        subject_type INTEGER NULL,
        raw_json TEXT NULL
    )
    """,
    "CREATE INDEX archive_subjects_media ON archive_subjects(media_type, type)",
    "CREATE INDEX archive_subjects_title ON archive_subjects(title)",
    "CREATE INDEX archive_subjects_title_cn ON archive_subjects(title_cn)",
    "CREATE INDEX archive_episodes_subject ON archive_episodes(subject_id, sort)",
    """
    CREATE VIRTUAL TABLE archive_subject_search USING fts5(
        subject_id UNINDEXED,
        text,
        tokenize='trigram'
    )
    """,
)

_SUBJECT_INSERT = (
    f"INSERT OR REPLACE INTO archive_subjects({', '.join(SUBJECT_COLUMNS)}) "
    f"VALUES({', '.join('?' for _ in SUBJECT_COLUMNS)})"
)
_EPISODE_INSERT = (
    f"INSERT OR REPLACE INTO archive_episodes({', '.join(EPISODE_COLUMNS)}) "
    f"VALUES({', '.join('?' for _ in EPISODE_COLUMNS)})"
)
_SUBJECT_SEARCH_INSERT = "INSERT INTO archive_subject_search(subject_id, text) VALUES(?, ?)"


class ArchiveImportError(ValueError):
    """A bounded, safe archive failure (invalid ZIP, traversal, no records)."""


@dataclass(slots=True)
class ImportStats:
    subject_count: int = 0
    episode_count: int = 0
    skipped_records: int = 0
    failed_records: int = 0
    file_count: int = 0
    total_bytes: int = 0

    @property
    def record_count(self) -> int:
        return self.subject_count + self.episode_count

    def as_dict(self) -> dict[str, int]:
        return {
            "subject_count": self.subject_count,
            "episode_count": self.episode_count,
            "record_count": self.record_count,
            "skipped_records": self.skipped_records,
            "failed_records": self.failed_records,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
        }


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _identifier(value: Any) -> str | None:
    candidate = _text(value)
    if candidate is None or len(candidate) > 128:
        return None
    return candidate


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        stripped = value.strip()
        if stripped and stripped.lstrip("-").isdigit():
            with suppress(ValueError):
                return int(stripped)
    return None


def _float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        with suppress(ValueError):
            return float(value.strip())
    return None


def media_type_for(record: Mapping[str, Any]) -> str:
    """Map an official archive subject type; unknown/missing types become 'other'."""
    return TYPE_TO_MEDIA.get(_int(record.get("type")) or -1, "other")


def _json_text(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as error:
        raise ValueError("record contains a non-JSON value") from error


def _raw_json(record: Mapping[str, Any]) -> str | None:
    raw = _json_text(record)
    if raw is None or len(raw) > _RAW_RECORD_LIMIT:
        return None
    return raw


def _tag_names(value: Any) -> list[str]:
    names: list[str] = []
    if isinstance(value, list):
        for item in value:
            name = item.get("name") if isinstance(item, Mapping) else item
            text = _text(name)
            if text is not None and text not in names:
                names.append(text)
    return names


def _image_url(value: Any) -> str | None:
    if not isinstance(value, Mapping):
        return None
    for key in ("large", "common", "medium", "small", "grid"):
        text = _text(value.get(key))
        if text is not None:
            return text
    return None


def _rating_parts(value: Any) -> tuple[float | None, int | None]:
    if not isinstance(value, Mapping):
        return None, None
    score = _float(value.get("score"))
    count = _int(value.get("count"))
    if count is None:
        count = _int(value.get("total"))
    return score, count


def normalize_subject(record: Mapping[str, Any]) -> dict[str, Any]:
    """Map one official subject record onto ``archive_subjects`` columns."""
    subject_id = _identifier(record.get("id"))
    if subject_id is None:
        raise ValueError("subject record has no usable id")
    title = _text(record.get("name")) or _text(record.get("name_cn"))
    if title is None:
        raise ValueError("subject record has no usable title")
    rating_score, rating_count = _rating_parts(record.get("rating"))
    tags = _tag_names(record.get("tags"))
    return {
        "subject_id": subject_id,
        "type": _int(record.get("type")),
        "media_type": media_type_for(record),
        "title": title,
        "title_cn": _text(record.get("name_cn")),
        "summary": _text(record.get("summary")),
        "date": _text(record.get("date")),
        "platform": _text(record.get("platform")),
        "eps": _int(record.get("eps")),
        "volumes": _int(record.get("volumes")),
        "rating_score": rating_score,
        "rating_count": rating_count,
        "tags_json": _json_text(tags) if tags else None,
        "image_url": _image_url(record.get("images")),
        "raw_json": _raw_json(record),
    }


def normalize_episode(record: Mapping[str, Any]) -> dict[str, Any]:
    """Map one official episode record onto ``archive_episodes`` columns."""
    episode_id = _identifier(record.get("id"))
    if episode_id is None:
        raise ValueError("episode record has no usable id")
    sort = _float(record.get("sort"))
    if sort is None:
        sort = _float(record.get("ep"))
    return {
        "episode_id": episode_id,
        "subject_id": _identifier(record.get("subject_id")),
        "sort": sort,
        "ep": _int(record.get("ep")),
        "name": _text(record.get("name")),
        "name_cn": _text(record.get("name_cn")),
        "airdate": _text(record.get("airdate")),
        "type": _int(record.get("type")),
        "duration": _text(record.get("duration")),
        "dub": _text(record.get("dub")),
        "crt": _text(record.get("crt")),
        "subject_type": _int(record.get("subject_type")),
        "raw_json": _raw_json(record),
    }


def _subject_search_text(row: Mapping[str, Any]) -> str:
    parts = [row.get("title"), row.get("title_cn")]
    tags_json = row.get("tags_json")
    if isinstance(tags_json, str):
        with suppress(json.JSONDecodeError, TypeError):
            parsed = json.loads(tags_json)
            if isinstance(parsed, list):
                parts.extend(item for item in parsed if isinstance(item, str))
    return " ".join(part for part in parts if isinstance(part, str) and part)


def _subject_row_values(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return tuple(row.get(column) for column in SUBJECT_COLUMNS)


def _episode_row_values(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return tuple(row.get(column) for column in EPISODE_COLUMNS)


def _is_safe_member(name: str) -> bool:
    if not name or "\\" in name or "\x00" in name:
        return False
    if name.startswith("/") or name.startswith("//"):
        return False
    parts = name.split("/")
    return all(part not in {"", ".", ".."} for part in parts)


def _member_kind(info: zipfile.ZipInfo) -> str | None:
    name = info.filename
    if name.endswith("/"):
        return None
    basename = name.rsplit("/", 1)[-1]
    if basename in _SUPPORTED_MEMBERS:
        return basename
    if basename.lower().endswith(".jsonlines"):
        return "unsupported"
    return None


def _validate_members(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    selected: list[zipfile.ZipInfo] = []
    for info in archive.infolist():
        if info.is_dir():
            continue
        if not _is_safe_member(info.filename):
            raise ArchiveImportError("archive member path escapes the archive root")
        mode = info.external_attr >> 16
        if mode and (mode & 0o170000) == 0o120000:
            raise ArchiveImportError("archive contains a symbolic link")
        if _member_kind(info) is not None:
            selected.append(info)
    if not any(_member_kind(info) in _SUPPORTED_MEMBERS for info in selected):
        raise ArchiveImportError("archive contains no supported subject/episode records")
    return selected


class ArchiveIndexBuilder:
    """Bulk writer for one archive index database."""

    def __init__(self, index_path: str | Path) -> None:
        self.index_path = Path(index_path)
        self._connection: sqlite3.Connection | None = None
        self._subject_count = 0
        self._episode_count = 0
        self._skipped_records = 0
        self._failed_records = 0

    def open(self) -> ArchiveIndexBuilder:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            with suppress(OSError):
                Path(f"{self.index_path}{suffix}").unlink(missing_ok=True)
        connection = sqlite3.connect(self.index_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        for statement in _ARCHIVE_SCHEMA:
            connection.execute(statement)
        connection.commit()
        self._connection = connection
        return self

    def initialize(self) -> ArchiveIndexBuilder:
        """Discard any existing index file and start from an empty database."""
        self.close()
        return self.open()

    @property
    def is_open(self) -> bool:
        return self._connection is not None

    def _require(self) -> sqlite3.Connection:
        if self._connection is None:
            raise RuntimeError("archive index builder is not open")
        return self._connection

    def add_subjects(self, rows: Iterable[Mapping[str, Any]]) -> int:
        connection = self._require()
        materialized = [dict(row) for row in rows]
        values = [_subject_row_values(row) for row in materialized]
        if not values:
            return 0
        connection.executemany(_SUBJECT_INSERT, values)
        connection.executemany(
            _SUBJECT_SEARCH_INSERT,
            [(row["subject_id"], _subject_search_text(row)) for row in materialized],
        )
        self._subject_count += len(values)
        return len(values)

    def add_episodes(self, rows: Iterable[Mapping[str, Any]]) -> int:
        connection = self._require()
        values = [_episode_row_values(row) for row in rows]
        if not values:
            return 0
        connection.executemany(_EPISODE_INSERT, values)
        self._episode_count += len(values)
        return len(values)

    def set_meta(self, key: str, value: Any) -> None:
        self._require().execute(
            "INSERT OR REPLACE INTO archive_meta(key, value) VALUES(?, ?)",
            (str(key), str(value)),
        )

    def set_stats(self, stats: ImportStats) -> None:
        self._subject_count = stats.subject_count
        self._episode_count = stats.episode_count
        self._skipped_records = stats.skipped_records
        self._failed_records = stats.failed_records

    def finalize(self) -> None:
        connection = self._require()
        connection.commit()
        self.set_meta("schema_version", ARCHIVE_SCHEMA_VERSION)
        self.set_meta("subject_count", self._subject_count)
        self.set_meta("episode_count", self._episode_count)
        self.set_meta("skipped_records", self._skipped_records)
        self.set_meta("failed_records", self._failed_records)
        self.set_meta("imported_at", datetime.now(UTC).isoformat())
        connection.commit()
        connection.execute("ANALYZE")
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.close()
        self._connection = None

    def close(self) -> None:
        connection = self._connection
        if connection is None:
            return
        self._connection = None
        with suppress(sqlite3.Error):
            connection.rollback()
        connection.close()

    def abort(self) -> None:
        self.close()
        for suffix in ("", "-wal", "-shm"):
            with suppress(OSError):
                Path(f"{self.index_path}{suffix}").unlink(missing_ok=True)


def _decode_line(raw_line: bytes) -> Any:
    try:
        text = raw_line.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("record is not valid UTF-8") from error
    return json.loads(text)


def _flush(
    builder: ArchiveIndexBuilder,
    stats: ImportStats,
    subject_rows: list[dict[str, Any]],
    episode_rows: list[dict[str, Any]],
    progress_cb: Any,
) -> None:
    if subject_rows:
        builder.add_subjects(subject_rows)
        subject_rows.clear()
    if episode_rows:
        builder.add_episodes(episode_rows)
        episode_rows.clear()
    if progress_cb is not None:
        progress_cb(stats)


def import_archive_zip(
    zip_path: str | Path,
    index_path: str | Path,
    *,
    batch_size: int = 1000,
    max_records: int | None = None,
    progress_cb: Any = None,
) -> ImportStats:
    """Stream a Bangumi Archive ZIP into a fresh index database.

    ``progress_cb`` receives the growing :class:`ImportStats` after every batch;
    an exception raised by the callback aborts the import (used for cancellation)
    and the partially written index is discarded.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    if max_records is not None and max_records < 0:
        raise ValueError("max_records must be non-negative")
    source = Path(zip_path)
    if not source.is_file():
        raise ArchiveImportError("archive file does not exist")
    try:
        archive = zipfile.ZipFile(source)
    except (zipfile.BadZipFile, OSError) as error:
        raise ArchiveImportError("archive is not a readable ZIP file") from error
    stats = ImportStats()
    builder = ArchiveIndexBuilder(index_path)
    try:
        with archive:
            members = _validate_members(archive)
            stats.file_count = len(members)
            stats.total_bytes = sum(info.file_size for info in members)
            builder.open()
            subject_rows: list[dict[str, Any]] = []
            episode_rows: list[dict[str, Any]] = []
            limit_reached = False
            for info in members:
                if limit_reached:
                    break
                kind = _member_kind(info)
                if kind == "unsupported":
                    with archive.open(info) as stream:
                        for raw_line in stream:
                            if raw_line.strip():
                                stats.skipped_records += 1
                    if progress_cb is not None:
                        progress_cb(stats)
                    continue
                with archive.open(info) as stream:
                    for raw_line in stream:
                        if not raw_line.strip():
                            continue
                        if max_records is not None and stats.record_count >= max_records:
                            limit_reached = True
                            break
                        try:
                            record = _decode_line(raw_line)
                        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                            stats.failed_records += 1
                            continue
                        if not isinstance(record, dict):
                            stats.failed_records += 1
                            continue
                        try:
                            if kind == _SUBJECT_MEMBER:
                                subject_rows.append(normalize_subject(record))
                            else:
                                episode_rows.append(normalize_episode(record))
                        except (ValueError, TypeError):
                            stats.failed_records += 1
                            continue
                        if kind == _SUBJECT_MEMBER:
                            stats.subject_count += 1
                            rows = subject_rows
                        else:
                            stats.episode_count += 1
                            rows = episode_rows
                        if len(rows) >= batch_size:
                            _flush(
                                builder,
                                stats,
                                subject_rows,
                                episode_rows,
                                progress_cb,
                            )
                            if max_records is not None and stats.record_count >= max_records:
                                limit_reached = True
                                break
                if limit_reached:
                    break
            _flush(builder, stats, subject_rows, episode_rows, progress_cb)
            builder.set_stats(stats)
            builder.finalize()
    except BaseException:
        builder.abort()
        raise
    return stats


class ArchiveIndexReader:
    """Read-only access to one built archive index.

    One reader owns one SQLite connection and is reference-counted by
    :class:`ArchiveIndexLookup`; closing it while a query still uses it would
    pull the file handle out from under that query (and, on Windows, block
    deleting the superseded dataset directory).
    """

    def __init__(self, index_path: str | Path) -> None:
        self.index_path = Path(index_path)
        if not self.index_path.is_file():
            raise FileNotFoundError(f"archive index is missing: {self.index_path}")
        self._lock = threading.Lock()
        self._connection: sqlite3.Connection | None = None
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def _connect(self) -> sqlite3.Connection:
        if self._closed:
            raise sqlite3.ProgrammingError("archive index reader is closed")
        connection = self._connection
        if connection is None:
            connection = sqlite3.connect(f"{self.index_path.resolve().as_uri()}?mode=ro", uri=True)
            connection.row_factory = sqlite3.Row
            self._connection = connection
        return connection

    def close(self) -> None:
        with self._lock:
            connection = self._connection
            self._connection = None
            self._closed = True
        if connection is not None:
            connection.close()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            connection = self._connect()
            meta_rows = connection.execute("SELECT key, value FROM archive_meta").fetchall()
            meta = {str(row["key"]): str(row["value"]) for row in meta_rows}
            subject_count = connection.execute("SELECT COUNT(*) FROM archive_subjects").fetchone()
            episode_count = connection.execute("SELECT COUNT(*) FROM archive_episodes").fetchone()
        assert subject_count is not None and episode_count is not None
        return {
            "schema_version": meta.get("schema_version"),
            "subject_count": int(subject_count[0]),
            "episode_count": int(episode_count[0]),
            "skipped_records": _int(meta.get("skipped_records")) or 0,
            "failed_records": _int(meta.get("failed_records")) or 0,
            "imported_at": meta.get("imported_at"),
            "index_path": str(self.index_path),
        }

    def lookup_subject(self, subject_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = (
                self._connect()
                .execute("SELECT * FROM archive_subjects WHERE subject_id = ?", (str(subject_id),))
                .fetchone()
            )
        return _subject_result(row)

    def lookup_episode(self, episode_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = (
                self._connect()
                .execute("SELECT * FROM archive_episodes WHERE episode_id = ?", (str(episode_id),))
                .fetchone()
            )
        return _episode_result(row)

    def list_episodes(self, subject_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = (
                self._connect()
                .execute(
                    "SELECT * FROM archive_episodes WHERE subject_id = ? "
                    "ORDER BY CASE WHEN ep IS NULL THEN 1 ELSE 0 END, ep, sort, episode_id",
                    (str(subject_id),),
                )
                .fetchall()
            )
        return [result for row in rows if (result := _episode_result(row)) is not None]

    def search_subjects(
        self,
        query: str,
        media_types: Iterable[str] = (),
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        if limit < 1:
            limit = 1
        if limit > _MAX_SEARCH_LIMIT:
            limit = _MAX_SEARCH_LIMIT
        if offset < 0:
            offset = 0
        types = tuple(sorted({str(item) for item in media_types if item}))
        type_clause = ""
        if types:
            type_clause = f" AND s.media_type IN ({', '.join('?' for _ in types)})"
        text = (query or "").strip()
        with self._lock:
            connection = self._connect()
            if text:
                match = _fts_match_expression(text)
                if match is not None:
                    base = (
                        " FROM archive_subject_search f JOIN archive_subjects s "
                        "ON s.subject_id = f.subject_id WHERE f.text MATCH ?"
                    )
                    count_sql = f"SELECT COUNT(*){base}{type_clause}"
                    rows_sql = (
                        f"SELECT s.*{base}{type_clause}"
                        " ORDER BY COALESCE(s.rating_score, -1) DESC, s.title"
                        " LIMIT ? OFFSET ?"
                    )
                    parameters: list[Any] = [match, *types]
                    total_row = connection.execute(count_sql, parameters).fetchone()
                    rows = connection.execute(rows_sql, [*parameters, limit, offset]).fetchall()
                else:
                    like = _like_prefix(text)
                    base = " FROM archive_subjects s WHERE (s.title LIKE ? ESCAPE '\\'"
                    like_parameters: list[Any] = [like, like]
                    base += " OR s.title_cn LIKE ? ESCAPE '\\')"
                    count_sql = f"SELECT COUNT(*){base}{type_clause}"
                    rows_sql = (
                        f"SELECT s.*{base}{type_clause}"
                        " ORDER BY COALESCE(s.rating_score, -1) DESC, s.title"
                        " LIMIT ? OFFSET ?"
                    )
                    parameters = [*like_parameters, *types]
                    total_row = connection.execute(count_sql, parameters).fetchone()
                    rows = connection.execute(rows_sql, [*parameters, limit, offset]).fetchall()
            else:
                base = " FROM archive_subjects s WHERE 1 = 1"
                count_sql = f"SELECT COUNT(*){base}{type_clause}"
                rows_sql = (
                    f"SELECT s.*{base}{type_clause}"
                    " ORDER BY COALESCE(s.rating_score, -1) DESC, s.title"
                    " LIMIT ? OFFSET ?"
                )
                parameters = list(types)
                total_row = connection.execute(count_sql, parameters).fetchone()
                rows = connection.execute(rows_sql, [*parameters, limit, offset]).fetchall()
        total = int(total_row[0]) if total_row is not None else 0
        items = [_subject_result(row) for row in rows]
        return {"items": items, "total": total, "limit": limit, "offset": offset}


def _fts_match_expression(text: str) -> str | None:
    if len(text) < 3:
        return None
    escaped = text.replace('"', '""')
    return f'"{escaped}"'


def _like_prefix(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _subject_result(row: Any | None) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    tags_json = result.get("tags_json")
    tags: list[str] = []
    if isinstance(tags_json, str):
        with suppress(json.JSONDecodeError, TypeError):
            parsed = json.loads(tags_json)
            if isinstance(parsed, list):
                tags = [str(item) for item in parsed]
    result["tags"] = tags
    return result


def _episode_result(row: Any | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def _titles_from_subject(row: Mapping[str, Any]) -> tuple[ProviderTitle, ...]:
    title = str(row.get("title") or "")
    titles = [ProviderTitle(title, None, "primary", True)]
    name_cn = row.get("title_cn")
    if isinstance(name_cn, str) and name_cn and name_cn != title:
        titles.append(ProviderTitle(name_cn, "zh", "translated", False))
    return tuple(titles)


def _release_year(value: Any) -> int | None:
    if not isinstance(value, str) or len(value) < 4:
        return None
    year = value[:4]
    return int(year) if year.isdigit() else None


def _subject_entity(row: Mapping[str, Any]) -> ProviderEntity:
    subject_id = str(row["subject_id"])
    fields: dict[str, ProviderField] = {}
    subject_fields: tuple[tuple[str, Literal["string", "date", "integer"]], ...] = (
        ("summary", "string"),
        ("date", "date"),
        ("platform", "string"),
        ("eps", "integer"),
        ("volumes", "integer"),
    )
    for name, field_type in subject_fields:
        value = row.get(name)
        if value is None or value == "":
            continue
        if field_type == "integer" and not isinstance(value, int):
            continue
        fields[name] = ProviderField(value, field_type)
    tags = row.get("tags")
    if isinstance(tags, list) and tags:
        fields["tags"] = ProviderField([str(item) for item in tags], "string_list")
    ratings: tuple[ProviderRating, ...] = ()
    score = row.get("rating_score")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        vote_count = row.get("rating_count")
        ratings = (
            ProviderRating(
                float(score),
                0.0,
                10.0,
                int(vote_count) if isinstance(vote_count, int) else None,
            ),
        )
    images: tuple[ProviderImage, ...] = ()
    image_url = row.get("image_url")
    if isinstance(image_url, str) and image_url:
        images = (ProviderImage("poster", image_url),)
    return ProviderEntity(
        ref=ProviderEntityRef(
            ARCHIVE_PROVIDER_ID, "subject", subject_id, f"https://bgm.tv/subject/{subject_id}"
        ),
        media_type=str(row.get("media_type") or "other"),
        entity_kind="work",
        titles=_titles_from_subject(row),
        fields=fields,
        ratings=ratings,
        images=images,
    )


def _episode_entity(row: Mapping[str, Any], media_type: str) -> ProviderEntity:
    episode_id = str(row["episode_id"])
    title = row.get("name") or row.get("name_cn") or episode_id
    titles = [ProviderTitle(str(title), None, "primary", True)]
    name_cn = row.get("name_cn")
    if isinstance(name_cn, str) and name_cn and name_cn != title:
        titles.append(ProviderTitle(name_cn, "zh", "translated", False))
    fields: dict[str, ProviderField] = {}
    episode_fields: tuple[tuple[str, Literal["string", "date", "integer"]], ...] = (
        ("airdate", "date"),
        ("duration", "string"),
        ("ep", "integer"),
    )
    for name, field_type in episode_fields:
        value = row.get(name)
        if value is None or value == "":
            continue
        if field_type == "integer" and not isinstance(value, int):
            continue
        fields[name] = ProviderField(value, field_type)
    return ProviderEntity(
        ref=ProviderEntityRef(
            ARCHIVE_PROVIDER_ID, "episode", episode_id, f"https://bgm.tv/episode/{episode_id}"
        ),
        media_type=media_type,
        entity_kind="episode",
        titles=tuple(titles),
        fields=fields,
    )


class ArchiveIndexLookup:
    """CatalogLookup over the active archive index; version switches are a pointer swap."""

    provider = ARCHIVE_PROVIDER_ID
    source_id = ARCHIVE_SOURCE_ID

    def __init__(self, index_path: str | Path | None = None) -> None:
        self._lock = threading.Lock()
        self._active_path = Path(index_path) if index_path is not None else None
        self._reader: ArchiveIndexReader | None = None
        self._leases: dict[Path, int] = {}
        self._retired: dict[Path, ArchiveIndexReader] = {}

    @property
    def active_index_path(self) -> Path | None:
        return self._active_path

    def set_active(self, index_path: str | Path | None) -> None:
        """Publish a new active index; the previous reader drains its leases."""
        new_path = Path(index_path) if index_path is not None else None
        with self._lock:
            previous = self._active_path
            self._active_path = new_path
            reader = self._reader
            if reader is not None and (previous != new_path or new_path is None):
                # The reader stops being the active one but in-flight queries
                # still have a lease on it; it closes when the last one ends.
                previous_path = reader.index_path
                if not reader.closed:
                    self._retired[previous_path] = reader
                self._reader = None
            self._release_retired_locked()

    def close(self) -> None:
        """Forced shutdown close: drops leases and closes every reader."""
        with self._lock:
            readers = list(self._retired.values())
            reader = self._reader
            self._reader = None
            self._active_path = None
            self._retired.clear()
            self._leases.clear()
        if reader is not None:
            readers.append(reader)
        for cached in readers:
            cached.close()

    def acquire(self) -> tuple[Path, ArchiveIndexReader]:
        """Lease the current active reader for the duration of one query."""
        with self._lock:
            path = self._active_path
            if path is None:
                raise ProviderError("unavailable")
            reader = self._reader
            if reader is None or reader.index_path != path or reader.closed:
                if reader is not None and not reader.closed:
                    self._retired[reader.index_path] = reader
                reader = ArchiveIndexReader(path)
                self._reader = reader
            self._leases[path] = self._leases.get(path, 0) + 1
            return path, reader

    def release(self, index_path: str | Path) -> None:
        """Release one query lease acquired through :meth:`acquire`."""
        path = Path(index_path)
        with self._lock:
            remaining = self._leases.get(path, 0) - 1
            if remaining > 0:
                self._leases[path] = remaining
            else:
                self._leases.pop(path, None)
            self._release_retired_locked()

    def releases_pending(self, index_path: str | Path) -> int:
        path = Path(index_path)
        with self._lock:
            return self._leases.get(path, 0)

    def path_in_use(self, index_path: str | Path) -> bool:
        """True while a query lease or an open reader pins this index path."""
        path = Path(index_path)
        with self._lock:
            if self._leases.get(path, 0) > 0:
                return True
            reader = self._reader
            if reader is not None and reader.index_path == path and not reader.closed:
                return True
            retired = self._retired.get(path)
            return retired is not None and not retired.closed

    def close_path(self, index_path: str | Path) -> bool:
        """Close the cached reader for one path if idle; False while in use."""
        path = Path(index_path)
        with self._lock:
            if self._leases.get(path, 0) > 0:
                return False
            reader = self._reader
            if reader is not None and reader.index_path == path:
                self._reader = None
                reader.close()
            retired = self._retired.pop(path, None)
            if retired is not None:
                retired.close()
            return True

    async def wait_idle(self, index_path: str | Path, *, timeout: float = 10.0) -> bool:
        """Yield to in-flight queries until the path has no leases left."""
        path = Path(index_path)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.0, timeout)
        while True:
            if self.close_path(path):
                return True
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(0.01)

    def _release_retired_locked(self) -> None:
        active = self._active_path
        for path, reader in list(self._retired.items()):
            if path == active:
                # The path became active again: promote the cached reader.
                if self._reader is None and not reader.closed:
                    self._reader = reader
                else:
                    reader.close()
                del self._retired[path]
                continue
            if self._leases.get(path, 0) > 0:
                continue
            reader.close()
            del self._retired[path]

    async def search(self, request: ProviderSearchRequest) -> ProviderSearchPage:
        limit = request.limit
        if limit < 1:
            limit = 1
        if limit > _MAX_SEARCH_LIMIT:
            limit = _MAX_SEARCH_LIMIT
        offset = 0
        if request.cursor is not None:
            try:
                offset = int(request.cursor)
            except (TypeError, ValueError) as error:
                raise ProviderError("invalid_response") from error
            if offset < 0:
                raise ProviderError("invalid_response")
        media_types = frozenset(str(item) for item in request.media_types if item)
        path, reader = self.acquire()
        try:
            result = reader.search_subjects(
                request.query, media_types=media_types, limit=limit, offset=offset
            )
        except sqlite3.Error as error:
            raise ProviderError("unavailable") from error
        finally:
            self.release(path)
        items = tuple(
            ProviderSearchItem(
                ref=ProviderEntityRef(
                    ARCHIVE_PROVIDER_ID,
                    "subject",
                    str(row["subject_id"]),
                    f"https://bgm.tv/subject/{row['subject_id']}",
                ),
                media_type=str(row.get("media_type") or "other"),
                entity_kind="work",
                titles=_titles_from_subject(row),
                release_year=_release_year(row.get("date")),
                score=float(row["rating_score"])
                if isinstance(row.get("rating_score"), (int, float))
                else None,
            )
            for row in result["items"]
        )
        consumed = offset + len(items)
        next_cursor = str(consumed) if consumed < int(result["total"]) else None
        return ProviderSearchPage(
            items=items,
            next_cursor=next_cursor,
            partial=False,
            fetched_at=datetime.now(UTC).isoformat(),
        )

    async def get_entity(self, request: ProviderDetailRequest) -> ProviderEntity:
        ref = request.ref
        if ref.provider != ARCHIVE_PROVIDER_ID:
            raise ProviderError("unsupported")
        path, reader = self.acquire()
        try:
            if ref.entity_type == "subject":
                row = reader.lookup_subject(ref.external_id)
                if row is None:
                    raise ProviderError("not_found")
                return _subject_entity(row)
            if ref.entity_type == "episode":
                row = reader.lookup_episode(ref.external_id)
                if row is None:
                    raise ProviderError("not_found")
                parent_id = row.get("subject_id")
                parent = reader.lookup_subject(str(parent_id)) if parent_id else None
                media_type = str(parent.get("media_type") or "other") if parent else "other"
                return _episode_entity(row, media_type)
        except sqlite3.Error as error:
            raise ProviderError("unavailable") from error
        finally:
            self.release(path)
        raise ProviderError("unsupported")


def sha256_file(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Stream a file digest without loading it into memory."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


__all__ = [
    "ARCHIVE_SCHEMA_VERSION",
    "ARCHIVE_SOURCE_ID",
    "TYPE_TO_MEDIA",
    "ArchiveImportError",
    "ArchiveIndexBuilder",
    "ArchiveIndexLookup",
    "ArchiveIndexReader",
    "ImportStats",
    "import_archive_zip",
    "media_type_for",
    "normalize_episode",
    "normalize_subject",
    "sha256_file",
]
