"""Application-owned SQLite session metadata and raw transcript storage."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from os import PathLike
from typing import Literal, cast

from harness_application.sessions.serialized import new_lock, serialized
from harness_core.contracts.codec import (
    ContractValidationError,
    canonical_json_bytes,
    require_sequence,
)
from harness_core.contracts.context import MessageRole, SessionHistoryProjection
from harness_core.contracts.execution import SessionRef
from harness_core.contracts.message_input import (
    ReferenceItem,
    reference_item_from_dict,
    reference_items_to_dict,
)
from harness_core.runtime.store_executor import SyncStoreExecutor

from .titles import SqliteTitleJobStore
from .transcript import (
    RetryAttemptConflict,
    SessionReadState,
    TranscriptAttempt,
    TranscriptConflict,
    TranscriptEntry,
    TranscriptIndex,
    TranscriptIndexTerm,
    TranscriptOutboxEvent,
    TranscriptOutboxPosition,
    TranscriptReferenceDisplay,
    TranscriptSearchPage,
    TranscriptSessionSummary,
    TranscriptSummary,
    _attempt_from_entry,
    _source_event_id,
    _source_kind,
    _transcript_source_version,
    _validate_transcript_search,
    fallback_session_title,
)

_SCHEMA_VERSION = 15

_ENTRY_COLUMNS = (
    "entry_id, run_id, role, content, schema_version, turn_id, attempt_no, retry_of_run_id, "
    "position, references_json, display_json, interactive_ui_version"
)


def _entry_columns(prefix: str = "") -> str:
    return ",".join(f"{prefix}{name.strip()}" for name in _ENTRY_COLUMNS.split(","))


class SQLiteTranscript:
    """Stores session ownership and user/assistant text separately from the Journal."""

    def __init__(self, path: str | PathLike[str]) -> None:
        # Writes are owned by the store thread; reads stay on the calling thread.
        self._connection = sqlite3.connect(
            str(path),
            timeout=5.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        # One connection is shared by the store thread and rare loop-thread
        # call sites; every connection access serializes on this re-entrant lock.
        self._lock = new_lock()
        try:
            self._configure()
            self._migrate()
        except BaseException:
            self._connection.close()
            raise
        self.title_jobs = SqliteTitleJobStore(self._connection, lock=self._lock)
        # Transcript writes are multi-statement fsync transactions. They run on a
        # single dedicated thread so the Agent event loop never waits for the
        # disk, while read paths keep the synchronous, cheap access they had.
        self._store = SyncStoreExecutor("transcript", retry_on_busy=True)

    async def append_committed_async(
        self,
        session_id: str,
        entry: TranscriptEntry,
        *,
        committed_at: str,
        ensure_title_job: bool = False,
        expected_previous_run_id: str | None = None,
    ) -> TranscriptOutboxEvent:
        return await self._store.run(
            lambda: self.append_committed(
                session_id,
                entry,
                committed_at=committed_at,
                ensure_title_job=ensure_title_job,
                expected_previous_run_id=expected_previous_run_id,
            )
        )

    async def append_async(self, session_id: str, entry: TranscriptEntry) -> None:
        await self._store.run(lambda: self.append(session_id, entry))

    async def create_session_async(
        self,
        session_id: str,
        *,
        owner_ref: str,
        tenant_id: str,
        created_at: str | None = None,
        creation_key: str | None = None,
    ) -> None:
        await self._store.run(
            lambda: self.create_session(
                session_id,
                owner_ref=owner_ref,
                tenant_id=tenant_id,
                created_at=created_at,
                creation_key=creation_key,
            )
        )

    async def delete_session_async(self, session_id: str) -> None:
        await self._store.run(lambda: self.delete_session(session_id))

    async def set_session_title_async(self, session_id: str, title: str) -> None:
        await self._store.run(lambda: self.set_session_title(session_id, title))

    async def save_summary_async(self, summary: TranscriptSummary) -> None:
        await self._store.run(lambda: self.save_summary(summary))

    async def save_index_async(self, index: TranscriptIndex) -> None:
        await self._store.run(lambda: self.save_index(index))

    def _configure(self) -> None:
        self._connection.execute("PRAGMA foreign_keys = ON")
        foreign_keys = int(self._connection.execute("PRAGMA foreign_keys").fetchone()[0])
        mode = str(self._connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]).lower()
        self._connection.execute("PRAGMA synchronous = FULL")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        synchronous = int(self._connection.execute("PRAGMA synchronous").fetchone()[0])
        if foreign_keys != 1 or mode != "wal" or synchronous != 2:
            raise RuntimeError(
                "SQLite Transcript requires foreign_keys=ON, journal_mode=WAL, synchronous=FULL"
            )

    def _migrate(self) -> None:
        version = int(self._connection.execute("PRAGMA user_version").fetchone()[0])
        if version > _SCHEMA_VERSION:
            raise ValueError(
                f"Transcript schema version {version} is newer than supported {_SCHEMA_VERSION}"
            )
        if version == _SCHEMA_VERSION:
            return
        if version not in {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14}:
            raise ValueError(f"Transcript schema version {version} has no migration")
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            if version == 0:
                self._connection.execute(
                    """CREATE TABLE application_sessions (
                           session_id TEXT PRIMARY KEY,
                           principal_id TEXT NOT NULL,
                           tenant_id TEXT NOT NULL,
                           created_at TEXT,
                           creation_key TEXT,
                           title TEXT
                       )"""
                )
                self._connection.execute(
                    """CREATE TABLE transcript_entries (
                           session_id TEXT NOT NULL REFERENCES application_sessions(session_id)
                               ON DELETE CASCADE,
                           position INTEGER NOT NULL CHECK (position > 0),
                           entry_id TEXT NOT NULL,
                           run_id TEXT NOT NULL,
                           role TEXT NOT NULL,
                           content TEXT NOT NULL,
                           schema_version TEXT NOT NULL,
                           references_json TEXT,
                           display_json TEXT,
                           PRIMARY KEY (session_id, entry_id),
                           UNIQUE (session_id, position)
                       )"""
                )
            if version in {0, 1}:
                self._connection.execute(
                    """CREATE TABLE transcript_summaries (
                           session_id TEXT NOT NULL REFERENCES application_sessions(session_id)
                               ON DELETE CASCADE,
                           version INTEGER NOT NULL CHECK (version > 0),
                           source_version TEXT NOT NULL,
                           covered_entry_refs_json TEXT NOT NULL,
                           model_call_id TEXT NOT NULL,
                           content TEXT NOT NULL,
                           PRIMARY KEY (session_id, version),
                           UNIQUE (session_id, model_call_id)
                       )"""
                )
                self._connection.execute(
                    """CREATE TABLE transcript_indexes (
                           session_id TEXT PRIMARY KEY REFERENCES application_sessions(session_id)
                               ON DELETE CASCADE,
                           version INTEGER NOT NULL CHECK (version > 0),
                           source_version TEXT NOT NULL,
                           covered_entry_refs_json TEXT NOT NULL
                       )"""
                )
                self._connection.execute(
                    """CREATE TABLE transcript_index_terms (
                           session_id TEXT NOT NULL REFERENCES application_sessions(session_id)
                               ON DELETE CASCADE,
                           term TEXT NOT NULL,
                           entry_id TEXT NOT NULL,
                           PRIMARY KEY (session_id, term, entry_id)
                       )"""
                )
            if version < 3:
                self._connection.execute(
                    """CREATE TABLE transcript_outbox (
                           sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                           subject_sequence INTEGER NOT NULL CHECK (subject_sequence > 0),
                           event_id TEXT NOT NULL UNIQUE,
                           event_type TEXT NOT NULL CHECK (
                           event_type IN (
                               'conversation.message_committed', 'source.invalidated'
                           )
                           ),
                           session_id TEXT NOT NULL,
                           tenant_id TEXT NOT NULL,
                           subject_ref TEXT NOT NULL,
                           source_kind TEXT NOT NULL,
                           source_id TEXT NOT NULL,
                           source_version TEXT NOT NULL,
                           committed_at TEXT NOT NULL,
                           UNIQUE (tenant_id, subject_ref, subject_sequence)
                       )"""
                )
            session_columns = {
                str(row["name"])
                for row in self._connection.execute(
                    "PRAGMA table_info(application_sessions)"
                ).fetchall()
            }
            if 0 < version < 4 and "created_at" not in session_columns:
                self._connection.execute(
                    "ALTER TABLE application_sessions ADD COLUMN created_at TEXT"
                )
            if 0 < version < 5 and "creation_key" not in session_columns:
                self._connection.execute(
                    "ALTER TABLE application_sessions ADD COLUMN creation_key TEXT"
                )
            if version < 5:
                self._connection.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS application_session_creation_key "
                    "ON application_sessions(principal_id, tenant_id, creation_key)"
                )
            if version < 6:
                self._connection.execute(
                    "CREATE INDEX IF NOT EXISTS application_sessions_owner_order "
                    "ON application_sessions("
                    "principal_id, tenant_id, created_at DESC, session_id DESC)"
                )
            if version < 7:
                self._connection.execute(
                    "CREATE INDEX IF NOT EXISTS transcript_entries_entry_id_session "
                    "ON transcript_entries(entry_id, session_id)"
                )
            if 0 < version < 8 and "title" not in session_columns:
                self._connection.execute("ALTER TABLE application_sessions ADD COLUMN title TEXT")
            if 0 < version < 9:
                self._connection.execute(
                    "ALTER TABLE transcript_outbox RENAME TO transcript_outbox_v8"
                )
                self._connection.execute(
                    """CREATE TABLE transcript_outbox (
                           sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                           subject_sequence INTEGER NOT NULL CHECK (subject_sequence > 0),
                           event_id TEXT NOT NULL UNIQUE,
                           event_type TEXT NOT NULL CHECK (
                               event_type IN (
                                   'conversation.message_committed', 'source.invalidated'
                               )
                           ),
                           session_id TEXT NOT NULL,
                           tenant_id TEXT NOT NULL,
                           subject_ref TEXT NOT NULL,
                           source_kind TEXT NOT NULL,
                           source_id TEXT NOT NULL,
                           source_version TEXT NOT NULL,
                           committed_at TEXT NOT NULL,
                           UNIQUE (tenant_id, subject_ref, subject_sequence)
                       )"""
                )
                self._connection.execute(
                    """INSERT INTO transcript_outbox(
                           sequence, subject_sequence, event_id, event_type, session_id,
                           tenant_id, subject_ref, source_kind, source_id, source_version,
                           committed_at
                       ) SELECT sequence, subject_sequence, event_id, event_type, session_id,
                                tenant_id, subject_ref, source_kind, source_id, source_version,
                                committed_at
                         FROM transcript_outbox_v8"""
                )
                self._connection.execute("DROP TABLE transcript_outbox_v8")
            if version < 10:
                self._connection.execute(
                    """CREATE TABLE IF NOT EXISTS session_title_jobs (
                           session_id TEXT PRIMARY KEY REFERENCES application_sessions(session_id)
                               ON DELETE CASCADE,
                           status TEXT NOT NULL CHECK (
                               status IN ('pending', 'running', 'succeeded', 'exhausted')
                           ),
                           attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
                           next_retry_at TEXT,
                           lease_owner TEXT,
                           lease_expires_at TEXT,
                           last_error_code TEXT,
                           created_at TEXT NOT NULL,
                           updated_at TEXT NOT NULL,
                           completed_at TEXT
                       )"""
                )
                self._connection.execute(
                    "CREATE INDEX IF NOT EXISTS session_title_jobs_due "
                    "ON session_title_jobs(status, next_retry_at)"
                )
            if version < 11:
                entry_columns = {
                    str(row["name"])
                    for row in self._connection.execute(
                        "PRAGMA table_info(transcript_entries)"
                    ).fetchall()
                }
                if "turn_id" not in entry_columns:
                    self._connection.execute(
                        "ALTER TABLE transcript_entries ADD COLUMN turn_id TEXT"
                    )
                if "attempt_no" not in entry_columns:
                    self._connection.execute(
                        "ALTER TABLE transcript_entries ADD COLUMN attempt_no INTEGER "
                        "NOT NULL DEFAULT 1"
                    )
                if "retry_of_run_id" not in entry_columns:
                    self._connection.execute(
                        "ALTER TABLE transcript_entries ADD COLUMN retry_of_run_id TEXT"
                    )
                # Legacy entries keep turn_id NULL: they resolve to an independent
                # single-attempt turn. No Turn association is inferred, and legacy
                # rows whose ids do not follow the ``<run_id>:<kind>`` convention
                # stay ungrouped rather than being guessed at or dropped.
                self._connection.execute(
                    "CREATE INDEX IF NOT EXISTS transcript_entries_turn_attempt "
                    "ON transcript_entries(session_id, turn_id, attempt_no)"
                )
            if version < 12:
                self._connection.execute(
                    """CREATE TABLE IF NOT EXISTS session_read_state (
                           session_id TEXT PRIMARY KEY REFERENCES application_sessions(session_id)
                               ON DELETE CASCADE,
                           tenant_id TEXT NOT NULL,
                           principal_id TEXT NOT NULL,
                           read_position INTEGER NOT NULL DEFAULT 0 CHECK (read_position >= 0),
                           updated_at TEXT NOT NULL
                       )"""
                )
                self._connection.execute(
                    "CREATE INDEX IF NOT EXISTS transcript_entries_run "
                    "ON transcript_entries(run_id)"
                )
                self._connection.execute(
                    "CREATE INDEX IF NOT EXISTS transcript_entries_session_role_position "
                    "ON transcript_entries(session_id, role, position)"
                )
            if version < 13:
                entry_columns = {
                    str(row["name"])
                    for row in self._connection.execute(
                        "PRAGMA table_info(transcript_entries)"
                    ).fetchall()
                }
                if "references_json" not in entry_columns:
                    self._connection.execute(
                        "ALTER TABLE transcript_entries ADD COLUMN references_json TEXT"
                    )
                if "display_json" not in entry_columns:
                    self._connection.execute(
                        "ALTER TABLE transcript_entries ADD COLUMN display_json TEXT"
                    )
            if version < 14:
                self._connection.execute(
                    """CREATE TABLE IF NOT EXISTS transcript_history_projections (
                           session_id TEXT PRIMARY KEY
                               REFERENCES application_sessions(session_id) ON DELETE CASCADE,
                           session_history_version TEXT NOT NULL,
                           projection_version INTEGER NOT NULL CHECK (projection_version > 0),
                           payload TEXT NOT NULL,
                           updated_at TEXT NOT NULL
                       )"""
                )
            if version < 15:
                entry_columns = {
                    str(row["name"])
                    for row in self._connection.execute(
                        "PRAGMA table_info(transcript_entries)"
                    ).fetchall()
                }
                if "interactive_ui_version" not in entry_columns:
                    self._connection.execute(
                        "ALTER TABLE transcript_entries ADD COLUMN interactive_ui_version INTEGER"
                    )
            self._connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise

    def close(self) -> None:
        store = getattr(self, "_store", None)
        if store is not None:
            store.close()
        self._connection.close()

    def __enter__(self) -> SQLiteTranscript:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @serialized
    def create_session(
        self,
        session_id: str,
        *,
        owner_ref: str,
        tenant_id: str,
        created_at: str | None = None,
        creation_key: str | None = None,
    ) -> None:
        self._connection.execute(
            """INSERT INTO application_sessions(
                   session_id, principal_id, tenant_id, created_at, creation_key
               ) VALUES (?, ?, ?, ?, ?)""",
            (session_id, owner_ref, tenant_id, created_at, creation_key),
        )

    @serialized
    def owner(self, session_id: str) -> tuple[str, str] | None:
        row = self._connection.execute(
            "SELECT principal_id, tenant_id FROM application_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        return None if row is None else (row["principal_id"], row["tenant_id"])

    @serialized
    def last_activity_at(self, session_id: str) -> str | None:
        """Return GREATEST(created_at, last committed message) as UTC ISO text.

        The outbox records every committed conversation entry, so retention does
        not need to scan or rewrite raw messages. Missing history degrades to the
        session creation timestamp; a missing session returns None.
        """

        row = self._connection.execute(
            """SELECT session.created_at AS created_at,
                      (SELECT MAX(outbox.committed_at) FROM transcript_outbox AS outbox
                        WHERE outbox.session_id = session.session_id
                          AND outbox.event_type = 'conversation.message_committed') AS last_at
               FROM application_sessions AS session WHERE session.session_id = ?""",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        candidates: list[datetime] = []
        for raw in (row["created_at"], row["last_at"]):
            if raw is None:
                continue
            try:
                parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except ValueError:
                continue
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            candidates.append(parsed.astimezone(UTC))
        return max(candidates).isoformat() if candidates else None

    @serialized
    def last_activities(self, session_ids: tuple[str, ...]) -> dict[str, str | None]:
        """Batch equivalent of last_activity_at for bounded session pages."""
        ids = tuple(dict.fromkeys(session_ids))
        if not ids:
            return {}
        output: dict[str, str | None] = {}
        for start in range(0, len(ids), 200):
            chunk = ids[start : start + 200]
            placeholders = ",".join("?" for _ in chunk)
            rows = self._connection.execute(
                f"""SELECT session.session_id AS session_id,
                           session.created_at AS created_at,
                           MAX(outbox.committed_at) AS last_at
                    FROM application_sessions AS session
                    LEFT JOIN transcript_outbox AS outbox
                      ON outbox.session_id = session.session_id
                     AND outbox.event_type = 'conversation.message_committed'
                    WHERE session.session_id IN ({placeholders})
                    GROUP BY session.session_id, session.created_at""",
                chunk,
            ).fetchall()
            for row in rows:
                candidates: list[datetime] = []
                for raw in (row["created_at"], row["last_at"]):
                    if raw is None:
                        continue
                    try:
                        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                    except ValueError:
                        continue
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=UTC)
                    candidates.append(parsed.astimezone(UTC))
                output[str(row["session_id"])] = max(candidates).isoformat() if candidates else None
        for session_id in ids:
            output.setdefault(session_id, None)
        return output

    @serialized
    def session_ids(self) -> tuple[str, ...]:
        rows = self._connection.execute(
            "SELECT session_id FROM application_sessions ORDER BY session_id"
        ).fetchall()
        return tuple(row["session_id"] for row in rows)

    @serialized
    def list_expired_sessions(
        self, before_iso: str, *, limit: int = 100
    ) -> tuple[tuple[str, str, str], ...]:
        """Return ``(session_id, tenant_id, principal_id)`` whose last activity <= cutoff."""

        rows = self._connection.execute(
            """SELECT session.session_id, session.tenant_id, session.principal_id,
                      session.created_at,
                      (SELECT MAX(outbox.committed_at) FROM transcript_outbox AS outbox
                        WHERE outbox.session_id = session.session_id
                          AND outbox.event_type = 'conversation.message_committed')
                          AS last_committed_at
               FROM application_sessions AS session
               WHERE session.created_at IS NOT NULL
                 AND COALESCE(
                     (SELECT MAX(outbox.committed_at) FROM transcript_outbox AS outbox
                       WHERE outbox.session_id = session.session_id
                         AND outbox.event_type = 'conversation.message_committed'),
                     session.created_at
                 ) <= ?
               ORDER BY session.created_at ASC
               LIMIT ?""",
            (before_iso, max(1, int(limit))),
        ).fetchall()
        return tuple(
            (str(row["session_id"]), str(row["tenant_id"]), str(row["principal_id"]))
            for row in rows
        )

    def list_sessions(
        self, *, owner_ref: str, tenant_id: str
    ) -> tuple[TranscriptSessionSummary, ...]:
        rows = self._connection.execute(
            """SELECT session.session_id, session.principal_id, session.created_at,
                      session.title,
                      (SELECT entry.content FROM transcript_entries AS entry
                        WHERE entry.session_id = session.session_id AND entry.role = 'user'
                        ORDER BY entry.position LIMIT 1) AS first_user_text
               FROM application_sessions AS session
               WHERE session.principal_id = ? AND session.tenant_id = ?
               ORDER BY session.created_at DESC, session.session_id DESC""",
            (owner_ref, tenant_id),
        ).fetchall()
        return tuple(
            TranscriptSessionSummary(
                session_id=str(row["session_id"]),
                owner_ref=str(row["principal_id"]),
                created_at=None if row["created_at"] is None else str(row["created_at"]),
                title=None if row["title"] is None else str(row["title"]),
                fallback_title=fallback_session_title(
                    None if row["first_user_text"] is None else str(row["first_user_text"])
                ),
            )
            for row in rows
        )

    @serialized
    def session_title(self, session_id: str) -> str | None:
        row = self._connection.execute(
            "SELECT title FROM application_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown session {session_id!r}")
        return None if row["title"] is None else str(row["title"])

    @serialized
    def set_generated_title(self, session_id: str, title: str) -> bool:
        # Conditional write: a title that already exists (user-authored or an earlier
        # generation) always wins over a late background result.
        cursor = self._connection.execute(
            "UPDATE application_sessions SET title = ? WHERE session_id = ? AND title IS NULL",
            (title, session_id),
        )
        if cursor.rowcount:
            return True
        if (
            self._connection.execute(
                "SELECT 1 FROM application_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            is None
        ):
            raise KeyError(f"unknown session {session_id!r}")
        return False

    @serialized
    def set_session_title(self, session_id: str, title: str) -> None:
        cursor = self._connection.execute(
            "UPDATE application_sessions SET title = ? WHERE session_id = ?",
            (title, session_id),
        )
        if cursor.rowcount == 0:
            raise KeyError(f"unknown session {session_id!r}")

    @serialized
    def delete_session(self, session_id: str) -> None:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            owner = connection.execute(
                "SELECT principal_id, tenant_id FROM application_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if owner is None:
                raise KeyError(f"unknown session {session_id!r}")
            rows = connection.execute(
                f"SELECT {_ENTRY_COLUMNS} "
                "FROM transcript_entries WHERE session_id = ? ORDER BY position",
                (session_id,),
            ).fetchall()
            invalidated_at = datetime.now(UTC).isoformat()
            for row in rows:
                entry = _transcript_entry_from_row(row)
                self._insert_outbox_event(
                    session_id=session_id,
                    tenant_id=str(owner["tenant_id"]),
                    subject_ref=str(owner["principal_id"]),
                    source_kind=_source_kind(entry),
                    source_id=entry.entry_id,
                    source_version=_transcript_source_version(entry),
                    event_type="source.invalidated",
                    committed_at=invalidated_at,
                )
            # Do not deliver stale creation events after deletion. Keep the
            # invalidation records until the Personal consumer advances its cursor.
            connection.execute(
                "DELETE FROM transcript_outbox WHERE session_id = ? "
                "AND event_type = 'conversation.message_committed'",
                (session_id,),
            )
            cursor = connection.execute(
                "DELETE FROM application_sessions WHERE session_id = ?", (session_id,)
            )
            if cursor.rowcount == 0:
                raise KeyError(f"unknown session {session_id!r}")
            self.title_jobs.drop(session_id)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @serialized
    def _invalidated_sources(self, session_id: str) -> set[tuple[str, str]]:
        rows = self._connection.execute(
            "SELECT source_id, source_version FROM transcript_outbox "
            "WHERE session_id = ? AND event_type = 'source.invalidated'",
            (session_id,),
        ).fetchall()
        return {(str(row["source_id"]), str(row["source_version"])) for row in rows}

    @serialized
    def search_messages(
        self,
        *,
        owner_ref: str,
        tenant_id: str,
        keywords: tuple[str, ...],
        limit: int,
        max_sessions: int,
        max_entries_per_session: int,
    ) -> TranscriptSearchPage:
        _validate_transcript_search(keywords, limit, max_sessions, max_entries_per_session)
        session_rows = self._connection.execute(
            "SELECT session_id FROM application_sessions WHERE principal_id=? AND tenant_id=? "
            "ORDER BY created_at DESC,session_id DESC LIMIT ?",
            (owner_ref, tenant_id, max_sessions + 1),
        ).fetchall()
        truncated = len(session_rows) > max_sessions
        terms = tuple(term.casefold() for term in keywords)
        results: list[tuple[str, TranscriptEntry]] = []
        for session_row in session_rows[:max_sessions]:
            session_id = str(session_row["session_id"])
            entry_rows = self._connection.execute(
                f"SELECT {_ENTRY_COLUMNS} FROM transcript_entries "
                "WHERE session_id=? ORDER BY position DESC LIMIT ?",
                (session_id, max_entries_per_session + 1),
            ).fetchall()
            if len(entry_rows) > max_entries_per_session:
                truncated = True
            invalidated = self._invalidated_sources(session_id)
            for row in entry_rows[:max_entries_per_session]:
                content = str(row["content"])
                if not all(term in content.casefold() for term in terms):
                    continue
                entry = _transcript_entry_from_row(row)
                if (entry.entry_id, _transcript_source_version(entry)) in invalidated:
                    continue
                if len(results) >= limit:
                    return TranscriptSearchPage(tuple(results), True)
                results.append((session_id, entry))
        return TranscriptSearchPage(tuple(results), truncated)

    @serialized
    def get_owned_entry(
        self, *, owner_ref: str, tenant_id: str, session_id: str, entry_id: str
    ) -> TranscriptEntry | None:
        row = self._connection.execute(
            f"SELECT {_entry_columns('entry.')} "
            "FROM transcript_entries AS entry JOIN application_sessions AS session "
            "USING (session_id) WHERE session.principal_id=? AND session.tenant_id=? "
            "AND entry.session_id=? AND entry.entry_id=? LIMIT 1",
            (owner_ref, tenant_id, session_id, entry_id),
        ).fetchone()
        if row is None:
            return None
        entry = _transcript_entry_from_row(row)
        if (entry.entry_id, _transcript_source_version(entry)) in (
            self._invalidated_sources(session_id)
        ):
            return None
        return entry

    @serialized
    def find_owned_entry(
        self, *, owner_ref: str, tenant_id: str, entry_id: str
    ) -> tuple[str, TranscriptEntry] | None:
        rows = self._connection.execute(
            f"SELECT entry.session_id,{_entry_columns('entry.')} "
            "FROM transcript_entries AS entry "
            "JOIN application_sessions AS session USING (session_id) "
            "WHERE session.principal_id=? AND session.tenant_id=? AND entry.entry_id=? "
            "LIMIT 2",
            (owner_ref, tenant_id, entry_id),
        ).fetchall()
        if len(rows) != 1:
            return None
        session_id = str(rows[0]["session_id"])
        entry = _transcript_entry_from_row(rows[0])
        if (entry.entry_id, _transcript_source_version(entry)) in (
            self._invalidated_sources(session_id)
        ):
            return None
        return session_id, entry

    @serialized
    def session_for_creation_key(
        self, *, owner_ref: str, tenant_id: str, creation_key: str
    ) -> SessionRef | None:
        row = self._connection.execute(
            """SELECT session_id, principal_id, created_at FROM application_sessions
               WHERE principal_id = ? AND tenant_id = ? AND creation_key = ?""",
            (owner_ref, tenant_id, creation_key),
        ).fetchone()
        if row is None or row["created_at"] is None:
            return None
        return SessionRef(
            session_id=str(row["session_id"]),
            owner_ref=str(row["principal_id"]),
            created_at=str(row["created_at"]),
        )

    @serialized
    def append(self, session_id: str, entry: TranscriptEntry) -> None:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            existing = connection.execute(
                f"""SELECT {_ENTRY_COLUMNS}
                   FROM transcript_entries WHERE session_id = ? AND entry_id = ?""",
                (session_id, entry.entry_id),
            ).fetchone()
            if existing is not None:
                stored = _transcript_entry_from_row(existing)
                if stored != replace(entry, position=stored.position):
                    raise TranscriptConflict(
                        f"transcript entry {entry.entry_id!r} has different content"
                    )
                connection.rollback()
                return
            position = int(
                connection.execute(
                    """SELECT COALESCE(MAX(position), 0) + 1 FROM transcript_entries
                       WHERE session_id = ?""",
                    (session_id,),
                ).fetchone()[0]
            )
            connection.execute(
                """INSERT INTO transcript_entries(
                       session_id, position, entry_id, run_id, role, content, schema_version,
                       turn_id, attempt_no, retry_of_run_id, references_json, display_json,
                       interactive_ui_version
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session_id,
                    position,
                    entry.entry_id,
                    entry.run_id,
                    entry.role.value,
                    entry.content,
                    entry.schema_version,
                    entry.turn_id,
                    entry.attempt_no,
                    entry.retry_of_run_id,
                    _references_json(entry.references),
                    _display_json(entry.display),
                    entry.interactive_ui_version,
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @serialized
    def append_committed(
        self,
        session_id: str,
        entry: TranscriptEntry,
        *,
        committed_at: str,
        ensure_title_job: bool = False,
        expected_previous_run_id: str | None = None,
    ) -> TranscriptOutboxEvent:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            owner = connection.execute(
                "SELECT principal_id, tenant_id FROM application_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if owner is None:
                raise KeyError(f"unknown session {session_id!r}")
            if ensure_title_job:
                # Registered inside the same transaction as the committed turn: a
                # crash can neither lose the job nor invent one for a missing turn.
                self.title_jobs.ensure(session_id, at=committed_at)
            entry = self._resolve_attempt(connection, session_id, entry, expected_previous_run_id)
            existing = connection.execute(
                f"""SELECT {_ENTRY_COLUMNS}
                   FROM transcript_entries WHERE session_id = ? AND entry_id = ?""",
                (session_id, entry.entry_id),
            ).fetchone()
            if existing is not None:
                stored = _transcript_entry_from_row(existing)
                if stored != replace(entry, position=stored.position):
                    raise TranscriptConflict(
                        f"transcript entry {entry.entry_id!r} has different content"
                    )
            else:
                position = int(
                    connection.execute(
                        """SELECT COALESCE(MAX(position), 0) + 1 FROM transcript_entries
                           WHERE session_id = ?""",
                        (session_id,),
                    ).fetchone()[0]
                )
                connection.execute(
                    """INSERT INTO transcript_entries(
                           session_id, position, entry_id, run_id, role, content, schema_version,
                           turn_id, attempt_no, retry_of_run_id, references_json, display_json,
                           interactive_ui_version
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        session_id,
                        position,
                        entry.entry_id,
                        entry.run_id,
                        entry.role.value,
                        entry.content,
                        entry.schema_version,
                        entry.turn_id,
                        entry.attempt_no,
                        entry.retry_of_run_id,
                        _references_json(entry.references),
                        _display_json(entry.display),
                        entry.interactive_ui_version,
                    ),
                )
            event = self._insert_outbox_event(
                session_id=session_id,
                tenant_id=owner["tenant_id"],
                subject_ref=owner["principal_id"],
                source_kind=_source_kind(entry),
                source_id=entry.entry_id,
                source_version=_transcript_source_version(entry),
                event_type="conversation.message_committed",
                committed_at=committed_at,
            )
            connection.commit()
            return event
        except BaseException:
            connection.rollback()
            raise

    @serialized
    def _resolve_attempt(
        self,
        connection: sqlite3.Connection,
        session_id: str,
        entry: TranscriptEntry,
        expected_previous_run_id: str | None,
    ) -> TranscriptEntry:
        if expected_previous_run_id is None:
            return entry
        if entry.role is not MessageRole.USER:
            raise ContractValidationError("a retry attempt entry must be a user entry")
        if entry.turn_id is None:
            raise ContractValidationError("a retry attempt entry must name its turn")
        if entry.retry_of_run_id != expected_previous_run_id:
            raise ContractValidationError("a retry attempt entry must record its retry target")
        existing = connection.execute(
            f"""SELECT {_ENTRY_COLUMNS}
               FROM transcript_entries WHERE session_id = ? AND entry_id = ?""",
            (session_id, entry.entry_id),
        ).fetchone()
        if existing is not None:
            stored = _transcript_entry_from_row(existing)
            if (
                stored.role is not entry.role
                or stored.content != entry.content
                or stored.resolved_turn_id != entry.turn_id
                or stored.references != entry.references
            ):
                raise TranscriptConflict(
                    f"transcript entry {entry.entry_id!r} has different content"
                )
            return stored
        latest = self._latest_attempt_row(connection, session_id, entry.turn_id)
        if latest is None:
            raise RetryAttemptConflict(
                f"retry target {expected_previous_run_id!r} has no recorded attempt"
            )
        latest_attempt = _attempt_from_entry(_transcript_entry_from_row(latest))
        if latest_attempt.run_id != expected_previous_run_id:
            raise RetryAttemptConflict("retry target is not the latest attempt of its turn")
        if entry.run_id == expected_previous_run_id:
            raise RetryAttemptConflict("a retry attempt must use a new run id")
        return replace(entry, attempt_no=latest_attempt.attempt_no + 1)

    @serialized
    def attempt_for_run(self, session_id: str, run_id: str) -> TranscriptAttempt | None:
        row = self._connection.execute(
            f"""SELECT {_ENTRY_COLUMNS} FROM transcript_entries
               WHERE session_id = ? AND entry_id = ?""",
            (session_id, f"{run_id}:user"),
        ).fetchone()
        if row is None or str(row["role"]) != MessageRole.USER.value:
            return None
        return _attempt_from_entry(_transcript_entry_from_row(row))

    @serialized
    def latest_attempt(self, session_id: str, turn_id: str) -> TranscriptAttempt | None:
        row = self._latest_attempt_row(self._connection, session_id, turn_id)
        if row is None:
            return None
        return _attempt_from_entry(_transcript_entry_from_row(row))

    @serialized
    def _latest_attempt_row(
        self, connection: sqlite3.Connection, session_id: str, turn_id: str
    ) -> sqlite3.Row | None:
        row: sqlite3.Row | None = connection.execute(
            f"""SELECT {_ENTRY_COLUMNS} FROM transcript_entries
               WHERE session_id = ? AND role = ? AND COALESCE(turn_id, run_id) = ?
                 AND entry_id = run_id || ':user'
               ORDER BY attempt_no DESC, position DESC LIMIT 1""",
            (session_id, MessageRole.USER.value, turn_id),
        ).fetchone()
        return row

    @serialized
    def invalidate_source(
        self,
        session_id: str,
        *,
        source_id: str,
        source_version: str,
        invalidated_at: str,
    ) -> TranscriptOutboxEvent:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            owner = connection.execute(
                "SELECT principal_id, tenant_id FROM application_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if owner is None:
                raise KeyError(f"unknown session {session_id!r}")
            row = connection.execute(
                f"SELECT {_ENTRY_COLUMNS} FROM transcript_entries "
                "WHERE session_id = ? AND entry_id = ?",
                (session_id, source_id),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown transcript source {source_id!r}")
            entry = _transcript_entry_from_row(row)
            if _transcript_source_version(entry) != source_version:
                raise TranscriptConflict("transcript source version does not match")
            event = self._insert_outbox_event(
                session_id=session_id,
                tenant_id=owner["tenant_id"],
                subject_ref=owner["principal_id"],
                source_kind=_source_kind(entry),
                source_id=source_id,
                source_version=source_version,
                event_type="source.invalidated",
                committed_at=invalidated_at,
            )
            connection.commit()
            return event
        except BaseException:
            connection.rollback()
            raise

    @serialized
    def _insert_outbox_event(
        self,
        *,
        session_id: str,
        tenant_id: str,
        subject_ref: str,
        source_kind: str,
        source_id: str,
        source_version: str,
        event_type: str,
        committed_at: str,
    ) -> TranscriptOutboxEvent:
        event_id = _source_event_id(event_type, session_id, source_id, source_version)
        subject_sequence = int(
            self._connection.execute(
                """SELECT COALESCE(MAX(subject_sequence), 0) + 1 FROM transcript_outbox
                   WHERE tenant_id = ? AND subject_ref = ?""",
                (tenant_id, subject_ref),
            ).fetchone()[0]
        )
        self._connection.execute(
            """INSERT INTO transcript_outbox(
                   subject_sequence, event_id, event_type, session_id, tenant_id, subject_ref,
                   source_kind, source_id, source_version, committed_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(event_id) DO NOTHING""",
            (
                subject_sequence,
                event_id,
                event_type,
                session_id,
                tenant_id,
                subject_ref,
                source_kind,
                source_id,
                source_version,
                committed_at,
            ),
        )
        row = self._connection.execute(
            "SELECT sequence, subject_sequence, event_id, event_type, session_id, tenant_id, "
            "subject_ref, source_kind, source_id, source_version, committed_at "
            "FROM transcript_outbox WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        if row is None:
            raise RuntimeError("Transcript outbox event was not persisted")
        return _outbox_event_from_row(row)

    @serialized
    def list_outbox_events(
        self,
        *,
        after_sequence: int,
        limit: int,
        tenant_id: str | None = None,
        subject_ref: str | None = None,
    ) -> tuple[TranscriptOutboxEvent, ...]:
        if after_sequence < 0 or not 1 <= limit <= 1000:
            raise ValueError("outbox cursor and limit are outside supported bounds")
        if (tenant_id is None) != (subject_ref is None):
            raise ValueError("tenant_id and subject_ref must be supplied together")
        where = "sequence > ?"
        parameters: tuple[object, ...] = (after_sequence,)
        if tenant_id is not None and subject_ref is not None:
            where += " AND tenant_id = ? AND subject_ref = ?"
            parameters += (tenant_id, subject_ref)
        rows = self._connection.execute(
            "SELECT sequence, subject_sequence, event_id, event_type, session_id, tenant_id, "
            "subject_ref, source_kind, source_id, source_version, committed_at "
            f"FROM transcript_outbox WHERE {where} ORDER BY sequence LIMIT ?",
            parameters + (limit,),
        ).fetchall()
        return tuple(_outbox_event_from_row(row) for row in rows)

    @serialized
    def outbox_position(self, *, tenant_id: str, subject_ref: str) -> TranscriptOutboxPosition:
        row = self._connection.execute(
            "SELECT sequence, subject_sequence, event_id FROM transcript_outbox "
            "WHERE tenant_id=? AND subject_ref=? ORDER BY sequence DESC LIMIT 1",
            (tenant_id, subject_ref),
        ).fetchone()
        return TranscriptOutboxPosition(
            sequence=int(row["sequence"]) if row is not None else 0,
            subject_sequence=int(row["subject_sequence"]) if row is not None else 0,
            event_id=str(row["event_id"]) if row is not None else None,
        )

    @serialized
    def snapshot(self, session_id: str) -> tuple[TranscriptEntry, ...]:
        if self.owner(session_id) is None:
            raise KeyError(f"unknown session {session_id!r}")
        rows = self._connection.execute(
            f"""SELECT {_ENTRY_COLUMNS}
               FROM transcript_entries WHERE session_id = ? ORDER BY position""",
            (session_id,),
        ).fetchall()
        invalidated = self._invalidated_sources(session_id)
        entries: list[TranscriptEntry] = []
        for row in rows:
            entry = _transcript_entry_from_row(row)
            if (entry.entry_id, _transcript_source_version(entry)) in invalidated:
                continue
            entries.append(entry)
        return tuple(entries)

    @serialized
    def snapshot_page(
        self, session_id: str, *, offset: int = 0, limit: int = 20
    ) -> tuple[tuple[TranscriptEntry, ...], bool]:
        """Bounded user/assistant transcript page pushed down to SQLite."""
        if offset < 0 or limit < 1:
            raise ValueError("offset must be non-negative and limit must be positive")
        if self.owner(session_id) is None:
            raise KeyError(f"unknown session {session_id!r}")
        invalidated = self._invalidated_sources(session_id)
        if not invalidated:
            rows = self._connection.execute(
                f"""SELECT {_ENTRY_COLUMNS}
                    FROM transcript_entries
                    WHERE session_id = ? AND role IN ('user', 'assistant')
                    ORDER BY position ASC
                    LIMIT ? OFFSET ?""",
                (session_id, limit + 1, offset),
            ).fetchall()
            page = tuple(_transcript_entry_from_row(row) for row in rows[:limit])
            return page, len(rows) > limit
        # Invalidated entries are rare; scan in bounded SQL chunks so we keep
        # exact offset semantics without loading an entire large transcript.
        chunk_size = max(limit + 1, 64)
        sql_offset = 0
        skipped = 0
        collected: list[TranscriptEntry] = []
        while len(collected) < limit + 1:
            rows = self._connection.execute(
                f"""SELECT {_ENTRY_COLUMNS}
                    FROM transcript_entries
                    WHERE session_id = ? AND role IN ('user', 'assistant')
                    ORDER BY position ASC
                    LIMIT ? OFFSET ?""",
                (session_id, chunk_size, sql_offset),
            ).fetchall()
            if not rows:
                break
            sql_offset += len(rows)
            for row in rows:
                entry = _transcript_entry_from_row(row)
                if (entry.entry_id, _transcript_source_version(entry)) in invalidated:
                    continue
                if skipped < offset:
                    skipped += 1
                    continue
                collected.append(entry)
                if len(collected) >= limit + 1:
                    break
            if len(rows) < chunk_size:
                break
        return tuple(collected[:limit]), len(collected) > limit

    @serialized
    def user_run_ids(self, session_id: str, run_ids: tuple[str, ...]) -> frozenset[str]:
        """Return the subset of run_ids that have a valid user entry in this session."""
        if self.owner(session_id) is None:
            raise KeyError(f"unknown session {session_id!r}")
        ids = tuple(dict.fromkeys(run_ids))
        if not ids:
            return frozenset()
        invalidated = self._invalidated_sources(session_id)
        found: set[str] = set()
        for start in range(0, len(ids), 200):
            chunk = ids[start : start + 200]
            placeholders = ",".join("?" for _ in chunk)
            if not invalidated:
                rows = self._connection.execute(
                    f"""SELECT DISTINCT run_id FROM transcript_entries
                        WHERE session_id = ? AND role = 'user' AND run_id IN ({placeholders})""",
                    (session_id, *chunk),
                ).fetchall()
                found.update(str(row["run_id"]) for row in rows)
            else:
                rows = self._connection.execute(
                    f"""SELECT {_ENTRY_COLUMNS} FROM transcript_entries
                        WHERE session_id = ? AND role = 'user' AND run_id IN ({placeholders})""",
                    (session_id, *chunk),
                ).fetchall()
                for row in rows:
                    entry = _transcript_entry_from_row(row)
                    if (entry.entry_id, _transcript_source_version(entry)) not in invalidated:
                        found.add(entry.run_id)
        return frozenset(found)

    @serialized
    def assistant_run_ids(self, session_id: str) -> frozenset[str]:
        """Return run_ids that already have their canonical assistant entry."""
        if self.owner(session_id) is None:
            raise KeyError(f"unknown session {session_id!r}")
        rows = self._connection.execute(
            """SELECT run_id FROM transcript_entries
               WHERE session_id = ? AND entry_id = run_id || ':assistant'""",
            (session_id,),
        ).fetchall()
        return frozenset(str(row["run_id"]) for row in rows)

    @serialized
    def entries_for_run(self, session_id: str, run_id: str) -> tuple[TranscriptEntry, ...]:
        if self.owner(session_id) is None:
            raise KeyError(f"unknown session {session_id!r}")
        rows = self._connection.execute(
            f"""SELECT {_ENTRY_COLUMNS} FROM transcript_entries
                WHERE session_id = ? AND run_id = ? ORDER BY position""",
            (session_id, run_id),
        ).fetchall()
        return tuple(_transcript_entry_from_row(row) for row in rows)

    def _read_state_row(
        self, session_id: str, *, tenant_id: str, principal_id: str
    ) -> SessionReadState:
        owner = self.owner(session_id)
        if owner != (principal_id, tenant_id):
            raise KeyError(f"unknown session {session_id!r}")
        row = self._connection.execute(
            """SELECT read_position, updated_at FROM session_read_state
               WHERE session_id = ?""",
            (session_id,),
        ).fetchone()
        read_position = int(row["read_position"]) if row is not None else 0
        updated_at = str(row["updated_at"]) if row is not None else None
        max_position = int(
            self._connection.execute(
                "SELECT COALESCE(MAX(position), 0) FROM transcript_entries WHERE session_id = ?",
                (session_id,),
            ).fetchone()[0]
        )
        unread_row = self._connection.execute(
            """SELECT COUNT(*) AS unread_count,
                      (SELECT run_id FROM transcript_entries
                        WHERE session_id = ? AND role = 'assistant' AND position > ?
                        ORDER BY position DESC LIMIT 1) AS unread_run_id
               FROM transcript_entries
               WHERE session_id = ? AND role = 'assistant' AND position > ?""",
            (session_id, read_position, session_id, read_position),
        ).fetchone()
        return SessionReadState(
            session_id=session_id,
            read_position=read_position,
            max_position=max_position,
            unread_count=int(unread_row["unread_count"]),
            unread_run_id=(
                str(unread_row["unread_run_id"])
                if unread_row["unread_run_id"] is not None
                else None
            ),
            updated_at=updated_at,
        )

    @serialized
    def read_state(self, session_id: str, *, tenant_id: str, principal_id: str) -> SessionReadState:
        return self._read_state_row(session_id, tenant_id=tenant_id, principal_id=principal_id)

    @serialized
    def read_states(
        self, session_ids: tuple[str, ...], *, tenant_id: str, principal_id: str
    ) -> dict[str, SessionReadState]:
        """Bounded batch projection: four queries per page instead of four per session."""
        ids = tuple(dict.fromkeys(session_ids))
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        connection = self._connection
        owned_rows = connection.execute(
            f"SELECT session_id FROM application_sessions WHERE principal_id=? "
            f"AND tenant_id=? AND session_id IN ({placeholders})",
            (principal_id, tenant_id, *ids),
        ).fetchall()
        owned = {str(row["session_id"]) for row in owned_rows}
        missing = next((session_id for session_id in ids if session_id not in owned), None)
        if missing is not None:
            raise KeyError(f"unknown session {missing!r}")
        read_rows = connection.execute(
            f"SELECT session_id, read_position, updated_at FROM session_read_state "
            f"WHERE tenant_id=? AND principal_id=? AND session_id IN ({placeholders})",
            (tenant_id, principal_id, *ids),
        ).fetchall()
        reads = {
            str(row["session_id"]): (
                int(row["read_position"]),
                None if row["updated_at"] is None else str(row["updated_at"]),
            )
            for row in read_rows
        }
        entry_rows = connection.execute(
            f"SELECT e.session_id AS session_id, COALESCE(MAX(e.position), 0) AS max_position, "
            f"COALESCE(SUM(CASE WHEN e.role='assistant' AND e.position > "
            f"COALESCE(r.read_position, 0) THEN 1 ELSE 0 END), 0) AS unread_count "
            f"FROM transcript_entries e LEFT JOIN session_read_state r "
            f"ON r.session_id=e.session_id AND r.tenant_id=? AND r.principal_id=? "
            f"WHERE e.session_id IN ({placeholders}) GROUP BY e.session_id",
            (tenant_id, principal_id, *ids),
        ).fetchall()
        entry_stats = {
            str(row["session_id"]): (int(row["max_position"]), int(row["unread_count"]))
            for row in entry_rows
        }
        newest_rows = connection.execute(
            f"SELECT session_id, run_id FROM ("
            f"SELECT e.session_id AS session_id, e.run_id AS run_id, "
            f"ROW_NUMBER() OVER (PARTITION BY e.session_id ORDER BY e.position DESC) AS rn "
            f"FROM transcript_entries e LEFT JOIN session_read_state r "
            f"ON r.session_id=e.session_id AND r.tenant_id=? AND r.principal_id=? "
            f"WHERE e.session_id IN ({placeholders}) AND e.role='assistant' "
            f"AND e.position > COALESCE(r.read_position, 0)"
            f") ranked WHERE rn=1",
            (tenant_id, principal_id, *ids),
        ).fetchall()
        newest = {str(row["session_id"]): str(row["run_id"]) for row in newest_rows}
        output: dict[str, SessionReadState] = {}
        for session_id in ids:
            read_position, updated_at = reads.get(session_id, (0, None))
            max_position, unread_count = entry_stats.get(session_id, (0, 0))
            output[session_id] = SessionReadState(
                session_id=session_id,
                read_position=read_position,
                max_position=max_position,
                unread_count=unread_count,
                unread_run_id=newest.get(session_id),
                updated_at=updated_at,
            )
        return output

    @serialized
    def mark_read(
        self,
        session_id: str,
        *,
        tenant_id: str,
        principal_id: str,
        position: int,
        updated_at: str,
    ) -> SessionReadState:
        if position < 0:
            raise ValueError("read position must not be negative")
        current = self._read_state_row(session_id, tenant_id=tenant_id, principal_id=principal_id)
        # The watermark is monotonic and can never pass content that does not exist.
        new_position = max(current.read_position, min(position, current.max_position))
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                """INSERT INTO session_read_state(
                       session_id, tenant_id, principal_id, read_position, updated_at
                   ) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                       read_position = MAX(read_position, excluded.read_position),
                       updated_at = excluded.updated_at""",
                (session_id, tenant_id, principal_id, new_position, updated_at),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        return self._read_state_row(session_id, tenant_id=tenant_id, principal_id=principal_id)

    async def mark_read_async(
        self,
        session_id: str,
        *,
        tenant_id: str,
        principal_id: str,
        position: int,
        updated_at: str,
    ) -> SessionReadState:
        return await self._store.run(
            lambda: self.mark_read(
                session_id,
                tenant_id=tenant_id,
                principal_id=principal_id,
                position=position,
                updated_at=updated_at,
            )
        )

    @serialized
    def load_summary(self, session_id: str) -> TranscriptSummary | None:
        if self.owner(session_id) is None:
            raise KeyError(f"unknown session {session_id!r}")
        row = self._connection.execute(
            """SELECT session_id, version, source_version, covered_entry_refs_json,
                      model_call_id, content
               FROM transcript_summaries WHERE session_id = ? ORDER BY version DESC LIMIT 1""",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        return TranscriptSummary(
            session_id=row["session_id"],
            version=int(row["version"]),
            source_version=row["source_version"],
            covered_entry_refs=tuple(json.loads(row["covered_entry_refs_json"])),
            model_call_id=row["model_call_id"],
            text=row["content"],
        )

    @serialized
    def save_summary(self, summary: TranscriptSummary) -> None:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            if self.owner(summary.session_id) is None:
                raise KeyError(f"unknown session {summary.session_id!r}")
            existing = connection.execute(
                """SELECT session_id, version, source_version, covered_entry_refs_json,
                          model_call_id, content
                   FROM transcript_summaries WHERE session_id = ? AND version = ?""",
                (summary.session_id, summary.version),
            ).fetchone()
            if existing is not None:
                stored = TranscriptSummary(
                    session_id=existing["session_id"],
                    version=int(existing["version"]),
                    source_version=existing["source_version"],
                    covered_entry_refs=tuple(json.loads(existing["covered_entry_refs_json"])),
                    model_call_id=existing["model_call_id"],
                    text=existing["content"],
                )
                if stored != summary:
                    raise TranscriptConflict("summary version was reused with different content")
                connection.rollback()
                return
            current_version = int(
                connection.execute(
                    "SELECT COALESCE(MAX(version), 0) "
                    "FROM transcript_summaries WHERE session_id = ?",
                    (summary.session_id,),
                ).fetchone()[0]
            )
            if summary.version <= current_version:
                raise TranscriptConflict("summary version must increase")
            connection.execute(
                """INSERT INTO transcript_summaries(
                       session_id, version, source_version, covered_entry_refs_json,
                       model_call_id, content
                   ) VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    summary.session_id,
                    summary.version,
                    summary.source_version,
                    json.dumps(summary.covered_entry_refs, separators=(",", ":")),
                    summary.model_call_id,
                    summary.text,
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @serialized
    def load_index(self, session_id: str) -> TranscriptIndex | None:
        if self.owner(session_id) is None:
            raise KeyError(f"unknown session {session_id!r}")
        row = self._connection.execute(
            """SELECT session_id, version, source_version, covered_entry_refs_json
               FROM transcript_indexes WHERE session_id = ?""",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        term_rows = self._connection.execute(
            """SELECT term, entry_id FROM transcript_index_terms
               WHERE session_id = ? ORDER BY term, entry_id""",
            (session_id,),
        ).fetchall()
        grouped: dict[str, list[str]] = {}
        for term_row in term_rows:
            grouped.setdefault(term_row["term"], []).append(term_row["entry_id"])
        return TranscriptIndex(
            session_id=row["session_id"],
            version=int(row["version"]),
            source_version=row["source_version"],
            covered_entry_refs=tuple(json.loads(row["covered_entry_refs_json"])),
            terms=tuple(
                TranscriptIndexTerm(term=term, entry_refs=tuple(refs))
                for term, refs in grouped.items()
            ),
        )

    @serialized
    def save_index(self, index: TranscriptIndex) -> None:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            if self.owner(index.session_id) is None:
                raise KeyError(f"unknown session {index.session_id!r}")
            current = self.load_index(index.session_id)
            if current is not None:
                if index.version < current.version:
                    raise TranscriptConflict("index version cannot move backwards")
                if index.version == current.version:
                    if current == index:
                        connection.rollback()
                        return
                    raise TranscriptConflict("index version was reused with different content")
            connection.execute(
                "DELETE FROM transcript_index_terms WHERE session_id = ?", (index.session_id,)
            )
            connection.execute(
                "DELETE FROM transcript_indexes WHERE session_id = ?", (index.session_id,)
            )
            connection.execute(
                """INSERT INTO transcript_indexes(
                       session_id, version, source_version, covered_entry_refs_json
                   ) VALUES (?, ?, ?, ?)""",
                (
                    index.session_id,
                    index.version,
                    index.source_version,
                    json.dumps(index.covered_entry_refs, separators=(",", ":")),
                ),
            )
            connection.executemany(
                "INSERT INTO transcript_index_terms(session_id, term, entry_id) VALUES (?, ?, ?)",
                (
                    (index.session_id, term.term, entry_ref)
                    for term in index.terms
                    for entry_ref in term.entry_refs
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @serialized
    def load_history_projection(self, session_id: str) -> SessionHistoryProjection | None:
        if self.owner(session_id) is None:
            raise KeyError(f"unknown session {session_id!r}")
        row = self._connection.execute(
            """SELECT payload FROM transcript_history_projections WHERE session_id = ?""",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        projection = SessionHistoryProjection.from_dict(json.loads(row["payload"]))
        if projection.journal_compact:
            raise ContractValidationError(
                "journal-compact history projection cannot be stored in a Transcript"
            )
        return projection

    @serialized
    def save_history_projection(
        self,
        session_id: str,
        projection: SessionHistoryProjection,
        *,
        expected_version: int | None = None,
    ) -> SessionHistoryProjection:
        if not isinstance(projection, SessionHistoryProjection):
            raise ContractValidationError("projection must be a SessionHistoryProjection")
        if projection.journal_compact:
            raise ContractValidationError(
                "journal-compact history projection cannot be stored in a Transcript"
            )
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            if self.owner(session_id) is None:
                raise KeyError(f"unknown session {session_id!r}")
            row = connection.execute(
                """SELECT session_history_version, projection_version, payload
                   FROM transcript_history_projections WHERE session_id = ?""",
                (session_id,),
            ).fetchone()
            current = (
                None
                if row is None
                else SessionHistoryProjection.from_dict(json.loads(row["payload"]))
            )
            current_version = 0 if current is None else current.projection_version
            if expected_version is not None and expected_version != current_version:
                raise TranscriptConflict("history projection was superseded by a newer write")
            if current is not None:
                if projection == current:
                    connection.rollback()
                    return current
                if projection.projection_version <= current.projection_version:
                    raise TranscriptConflict("history projection version must increase")
            connection.execute(
                """INSERT INTO transcript_history_projections(
                       session_id, session_history_version, projection_version,
                       payload, updated_at
                   ) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                       session_history_version = excluded.session_history_version,
                       projection_version = excluded.projection_version,
                       payload = excluded.payload,
                       updated_at = excluded.updated_at""",
                (
                    session_id,
                    projection.session_history_version,
                    projection.projection_version,
                    json.dumps(projection.to_dict(), separators=(",", ":")),
                    datetime.now(UTC).isoformat(),
                ),
            )
            connection.commit()
            return projection
        except BaseException:
            connection.rollback()
            raise

    async def save_history_projection_async(
        self,
        session_id: str,
        projection: SessionHistoryProjection,
        *,
        expected_version: int | None = None,
    ) -> SessionHistoryProjection:
        return await self._store.run(
            lambda: self.save_history_projection(
                session_id,
                projection,
                expected_version=expected_version,
            )
        )


def _outbox_event_from_row(row: sqlite3.Row) -> TranscriptOutboxEvent:
    event_type = str(row["event_type"])
    if event_type not in {"conversation.message_committed", "source.invalidated"}:
        raise ValueError("unsupported Transcript outbox event type")
    return TranscriptOutboxEvent(
        sequence=int(row["sequence"]),
        subject_sequence=int(row["subject_sequence"]),
        event_id=str(row["event_id"]),
        event_type=cast(
            Literal["conversation.message_committed", "source.invalidated"], event_type
        ),
        session_id=str(row["session_id"]),
        tenant_id=str(row["tenant_id"]),
        subject_ref=str(row["subject_ref"]),
        source_kind=str(row["source_kind"]),
        source_id=str(row["source_id"]),
        source_version=str(row["source_version"]),
        committed_at=str(row["committed_at"]),
    )


def _transcript_entry_from_row(row: sqlite3.Row) -> TranscriptEntry:
    return TranscriptEntry(
        entry_id=str(row["entry_id"]),
        run_id=str(row["run_id"]),
        role=MessageRole(str(row["role"])),
        content=str(row["content"]),
        schema_version=str(row["schema_version"]),
        turn_id=str(row["turn_id"]) if row["turn_id"] is not None else None,
        attempt_no=int(row["attempt_no"]),
        retry_of_run_id=(
            str(row["retry_of_run_id"]) if row["retry_of_run_id"] is not None else None
        ),
        position=int(row["position"]),
        references=_references_from_json(row["references_json"]),
        display=_display_from_json(row["display_json"]),
        interactive_ui_version=(
            int(row["interactive_ui_version"])
            if row["interactive_ui_version"] is not None
            else None
        ),
    )


def _references_json(references: tuple[ReferenceItem, ...]) -> str | None:
    if not references:
        return None
    return canonical_json_bytes(reference_items_to_dict(references)).decode("utf-8")


def _display_json(display: tuple[TranscriptReferenceDisplay, ...]) -> str | None:
    if not display:
        return None
    return canonical_json_bytes([item.to_dict() for item in display]).decode("utf-8")


def _references_from_json(raw: object) -> tuple[ReferenceItem, ...]:
    if raw is None:
        return ()
    try:
        data = json.loads(str(raw))
    except json.JSONDecodeError as error:
        raise ContractValidationError("stored transcript references are not valid JSON") from error
    items = require_sequence(data, "references")
    return tuple(reference_item_from_dict(item) for item in items)


def _display_from_json(raw: object) -> tuple[TranscriptReferenceDisplay, ...]:
    if raw is None:
        return ()
    try:
        data = json.loads(str(raw))
    except json.JSONDecodeError as error:
        raise ContractValidationError("stored transcript display is not valid JSON") from error
    items = require_sequence(data, "display")
    return tuple(TranscriptReferenceDisplay.from_dict(item) for item in items)


__all__ = ["SQLiteTranscript"]
