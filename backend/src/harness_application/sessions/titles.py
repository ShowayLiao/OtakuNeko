"""Durable Session title generation.

A Session title is display metadata owned by this application layer.  The
trigger is the committed assistant Transcript entry, never the front-end's view
of a Run, so a closed browser, a switched Session, or a restarted backend cannot
lose a pending title.  The job rows live in the Transcript SQLite file, which
lets registration share one transaction with the assistant entry.

Credentials never reach this module: the injected ``generator`` resolves the
model access of the surrounding request context.
"""

from __future__ import annotations

import asyncio
import logging
import random
import sqlite3
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

from harness_application.sessions.serialized import serialized
from harness_core.contracts.codec import format_utc, utc_now
from harness_core.contracts.context import MessageRole

from .transcript import (
    FALLBACK_TITLE_CHARACTERS,
    TranscriptStore,
    fallback_session_title,
)

__all__ = [
    "FALLBACK_TITLE_CHARACTERS",
    "SessionTitleService",
    "SqliteTitleJobStore",
    "InMemoryTitleJobStore",
    "TitleGenerationError",
    "TitleGenerator",
    "TitleJob",
    "TitleJobStatus",
    "TitleJobStore",
    "TitleNotReady",
    "TitleRequest",
    "TitleSource",
    "fallback_session_title",
]

LOGGER = logging.getLogger("otakuneko.session_title")

#: Bounded retries: five attempts cost at most five cheap title requests.
TITLE_JOB_MAX_ATTEMPTS = 5
TITLE_JOB_LEASE_SECONDS = 60.0
TITLE_RETRY_BACKOFF_SECONDS: tuple[float, ...] = (15.0, 60.0, 300.0, 1800.0)
TITLE_RETRY_JITTER_RATIO = 0.2
TITLE_SCAN_LIMIT = 20
TITLE_SCAN_PERIOD_SECONDS = 30.0
TITLE_BACKFILL_LIMIT = 10
TITLE_BACKFILL_PERIOD_SECONDS = 300.0
TITLE_MIN_CHARACTERS = 1
TITLE_MAX_CHARACTERS = 80


def _offset(timestamp: str, seconds: float) -> str:
    """Return ``timestamp`` (UTC ISO-8601) shifted by ``seconds``."""

    parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return format_utc(parsed.astimezone(UTC) + timedelta(seconds=seconds))


class TitleGenerationError(Exception):
    """Safe title-generation failure with a public code and retry classification."""

    def __init__(self, code: str, *, status: int = 503, retryable: bool = True) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.retryable = retryable


class TitleNotReady(Exception):
    """The Session has no committed user/assistant pair to title from."""


@dataclass(frozen=True, slots=True)
class TitleSource:
    """First-round text for title generation, or the already persisted title."""

    existing_title: str | None = None
    user_text: str | None = None
    assistant_text: str | None = None


@dataclass(frozen=True, slots=True)
class TitleRequest:
    """Content handed to the model generator; carries no credential or identity."""

    session_id: str
    user_text: str
    assistant_text: str


TitleGenerator = Callable[[TitleRequest], Awaitable[str]]


class TitleJobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    EXHAUSTED = "exhausted"


@dataclass(frozen=True, slots=True)
class TitleJob:
    session_id: str
    status: TitleJobStatus
    attempts: int
    next_retry_at: str | None = None
    last_error_code: str | None = None


@runtime_checkable
class TitleJobStore(Protocol):
    def ensure(self, session_id: str, *, at: str) -> TitleJob | None: ...

    def rearm(self, session_id: str, *, at: str) -> None: ...

    def get(self, session_id: str) -> TitleJob | None: ...

    def claim(
        self,
        session_id: str,
        *,
        at: str,
        lease_owner: str,
        lease_expires_at: str,
        force: bool = False,
    ) -> TitleJob | None: ...

    def claim_due(
        self,
        *,
        at: str,
        lease_owner: str,
        lease_expires_at: str,
        limit: int,
    ) -> tuple[TitleJob, ...]: ...

    def complete(self, session_id: str, *, at: str) -> None: ...

    def fail(
        self,
        session_id: str,
        *,
        at: str,
        attempts: int,
        next_retry_at: str | None,
        exhausted: bool,
        error_code: str,
    ) -> None: ...

    def release(self, session_id: str, *, at: str) -> None: ...

    def drop(self, session_id: str) -> None: ...

    def missing(self, *, after: str | None, limit: int) -> tuple[str, ...]: ...


_SQLITE_CLAIMABLE = "status IN ('pending', 'running')"


class SqliteTitleJobStore:
    """Durable title jobs stored beside the Session transcript."""

    def __init__(
        self, connection: sqlite3.Connection, *, lock: threading.RLock | None = None
    ) -> None:
        self._connection = connection
        self._lock = lock or threading.RLock()

    @serialized
    def ensure(self, session_id: str, *, at: str) -> TitleJob | None:
        # Creating the row in the same statement as the eligibility check keeps a
        # concurrent writer from registering a job for an already titled Session.
        self._connection.execute(
            """INSERT OR IGNORE INTO session_title_jobs(
                   session_id, status, attempts, created_at, updated_at
               )
               SELECT ?, 'pending', 0, ?, ?
               WHERE EXISTS (
                   SELECT 1 FROM application_sessions AS session
                   WHERE session.session_id = ? AND session.title IS NULL
               )""",
            (session_id, at, at, session_id),
        )
        return self.get(session_id)

    @serialized
    def rearm(self, session_id: str, *, at: str) -> None:
        self._connection.execute(
            """UPDATE session_title_jobs
               SET status = 'pending', attempts = 0, next_retry_at = NULL,
                   lease_owner = NULL, lease_expires_at = NULL, last_error_code = NULL,
                   completed_at = NULL, updated_at = ?
               WHERE session_id = ? AND status = 'exhausted'""",
            (at, session_id),
        )

    @serialized
    def get(self, session_id: str) -> TitleJob | None:
        row = self._connection.execute(
            """SELECT session_id, status, attempts, next_retry_at, last_error_code
               FROM session_title_jobs WHERE session_id = ?""",
            (session_id,),
        ).fetchone()
        return None if row is None else _job_from_row(row)

    @serialized
    def claim(
        self,
        session_id: str,
        *,
        at: str,
        lease_owner: str,
        lease_expires_at: str,
        force: bool = False,
    ) -> TitleJob | None:
        # One conditional UPDATE is the whole claim: two writers cannot both win,
        # and an expired lease is reclaimable without a read-then-write race.
        due = "" if force else " AND (next_retry_at IS NULL OR next_retry_at <= ?)"
        lease = "" if force else " AND (lease_expires_at IS NULL OR lease_expires_at <= ?)"
        parameters: list[Any] = [lease_owner, lease_expires_at, at, session_id]
        if not force:
            parameters.extend((at, at))
        cursor = self._connection.execute(
            f"""UPDATE session_title_jobs
                SET status = 'running', lease_owner = ?, lease_expires_at = ?, updated_at = ?
                WHERE session_id = ? AND {_SQLITE_CLAIMABLE}{due}{lease}""",
            tuple(parameters),
        )
        return self.get(session_id) if cursor.rowcount else None

    @serialized
    def claim_due(
        self,
        *,
        at: str,
        lease_owner: str,
        lease_expires_at: str,
        limit: int,
    ) -> tuple[TitleJob, ...]:
        rows = self._connection.execute(
            """SELECT session_id FROM session_title_jobs
               WHERE status IN ('pending', 'running')
                 AND (next_retry_at IS NULL OR next_retry_at <= ?)
                 AND (lease_expires_at IS NULL OR lease_expires_at <= ?)
               ORDER BY COALESCE(next_retry_at, created_at), session_id
               LIMIT ?""",
            (at, at, limit),
        ).fetchall()
        claimed: list[TitleJob] = []
        for row in rows:
            job = self.claim(
                str(row["session_id"]),
                at=at,
                lease_owner=lease_owner,
                lease_expires_at=lease_expires_at,
            )
            if job is not None:
                claimed.append(job)
        return tuple(claimed)

    @serialized
    def complete(self, session_id: str, *, at: str) -> None:
        self._connection.execute(
            """UPDATE session_title_jobs
               SET status = 'succeeded', attempts = attempts + 1, completed_at = ?,
                   next_retry_at = NULL, lease_owner = NULL, lease_expires_at = NULL,
                   last_error_code = NULL, updated_at = ?
               WHERE session_id = ?""",
            (at, at, session_id),
        )

    @serialized
    def fail(
        self,
        session_id: str,
        *,
        at: str,
        attempts: int,
        next_retry_at: str | None,
        exhausted: bool,
        error_code: str,
    ) -> None:
        self._connection.execute(
            """UPDATE session_title_jobs
               SET status = ?, attempts = ?, next_retry_at = ?, last_error_code = ?,
                   lease_owner = NULL, lease_expires_at = NULL,
                   completed_at = CASE WHEN ? THEN ? ELSE NULL END, updated_at = ?
               WHERE session_id = ?""",
            (
                TitleJobStatus.EXHAUSTED.value if exhausted else TitleJobStatus.PENDING.value,
                attempts,
                next_retry_at,
                error_code,
                1 if exhausted else 0,
                at,
                at,
                session_id,
            ),
        )

    @serialized
    def release(self, session_id: str, *, at: str) -> None:
        self._connection.execute(
            """UPDATE session_title_jobs
               SET status = 'pending', lease_owner = NULL, lease_expires_at = NULL,
                   updated_at = ?
               WHERE session_id = ? AND status IN ('pending', 'running')""",
            (at, session_id),
        )

    @serialized
    def drop(self, session_id: str) -> None:
        self._connection.execute(
            "DELETE FROM session_title_jobs WHERE session_id = ?", (session_id,)
        )

    @serialized
    def missing(self, *, after: str | None, limit: int) -> tuple[str, ...]:
        rows = self._connection.execute(
            """SELECT session.session_id
               FROM application_sessions AS session
               WHERE session.title IS NULL
                 AND session.session_id > ?
                 AND EXISTS (
                     SELECT 1 FROM transcript_entries AS entry
                     WHERE entry.session_id = session.session_id AND entry.role = 'user'
                 )
                 AND EXISTS (
                     SELECT 1 FROM transcript_entries AS entry
                     WHERE entry.session_id = session.session_id AND entry.role = 'assistant'
                 )
                 AND NOT EXISTS (
                     SELECT 1 FROM session_title_jobs AS job
                     WHERE job.session_id = session.session_id
                 )
               ORDER BY session.session_id
               LIMIT ?""",
            (after or "", limit),
        ).fetchall()
        return tuple(str(row["session_id"]) for row in rows)


class InMemoryTitleJobStore:
    """Title job store for the in-memory transcript."""

    def __init__(
        self,
        *,
        session_ids: Callable[[], tuple[str, ...]],
        eligible: Callable[[str], bool],
    ) -> None:
        self._session_ids = session_ids
        self._eligible = eligible
        self._rows: dict[str, TitleJob] = {}
        self._leases: dict[str, str] = {}

    def _lease_active(self, session_id: str, at: str) -> bool:
        expires_at = self._leases.get(session_id)
        return expires_at is not None and expires_at > at

    def ensure(self, session_id: str, *, at: str) -> TitleJob | None:
        del at
        if session_id in self._rows:
            return self._rows[session_id]
        if not self._eligible(session_id):
            return None
        self._rows[session_id] = TitleJob(session_id, TitleJobStatus.PENDING, 0)
        return self._rows[session_id]

    def rearm(self, session_id: str, *, at: str) -> None:
        del at
        job = self._rows.get(session_id)
        if job is not None and job.status is TitleJobStatus.EXHAUSTED:
            self._rows[session_id] = TitleJob(session_id, TitleJobStatus.PENDING, 0)

    def get(self, session_id: str) -> TitleJob | None:
        return self._rows.get(session_id)

    def claim(
        self,
        session_id: str,
        *,
        at: str,
        lease_owner: str,
        lease_expires_at: str,
        force: bool = False,
    ) -> TitleJob | None:
        del lease_owner
        job = self._rows.get(session_id)
        if job is None or job.status not in {TitleJobStatus.PENDING, TitleJobStatus.RUNNING}:
            return None
        if not force and (job.next_retry_at is not None and job.next_retry_at > at):
            return None
        if not force and self._lease_active(session_id, at):
            return None
        self._leases[session_id] = lease_expires_at
        claimed = TitleJob(
            session_id,
            TitleJobStatus.RUNNING,
            job.attempts,
            job.next_retry_at,
            job.last_error_code,
        )
        self._rows[session_id] = claimed
        return claimed

    def claim_due(
        self,
        *,
        at: str,
        lease_owner: str,
        lease_expires_at: str,
        limit: int,
    ) -> tuple[TitleJob, ...]:
        due = [
            job
            for job in sorted(self._rows.values(), key=lambda item: item.session_id)
            if job.status in {TitleJobStatus.PENDING, TitleJobStatus.RUNNING}
            and (job.next_retry_at is None or job.next_retry_at <= at)
        ][:limit]
        claimed: list[TitleJob] = []
        for job in due:
            result = self.claim(
                job.session_id,
                at=at,
                lease_owner=lease_owner,
                lease_expires_at=lease_expires_at,
            )
            if result is not None:
                claimed.append(result)
        return tuple(claimed)

    def complete(self, session_id: str, *, at: str) -> None:
        del at
        job = self._rows.get(session_id)
        if job is None:
            return
        self._leases.pop(session_id, None)
        self._rows[session_id] = TitleJob(session_id, TitleJobStatus.SUCCEEDED, job.attempts + 1)

    def fail(
        self,
        session_id: str,
        *,
        at: str,
        attempts: int,
        next_retry_at: str | None,
        exhausted: bool,
        error_code: str,
    ) -> None:
        del at
        self._leases.pop(session_id, None)
        self._rows[session_id] = TitleJob(
            session_id,
            TitleJobStatus.EXHAUSTED if exhausted else TitleJobStatus.PENDING,
            attempts,
            None if exhausted else next_retry_at,
            error_code,
        )

    def release(self, session_id: str, *, at: str) -> None:
        del at
        job = self._rows.get(session_id)
        if job is None:
            return
        self._leases.pop(session_id, None)
        self._rows[session_id] = TitleJob(
            session_id, TitleJobStatus.PENDING, job.attempts, job.next_retry_at, job.last_error_code
        )

    def drop(self, session_id: str) -> None:
        self._rows.pop(session_id, None)
        self._leases.pop(session_id, None)

    def missing(self, *, after: str | None, limit: int) -> tuple[str, ...]:
        candidates = [
            session_id
            for session_id in self._session_ids()
            if session_id > (after or "")
            and session_id not in self._rows
            and self._eligible(session_id)
        ]
        return tuple(sorted(candidates)[:limit])


def _job_from_row(row: sqlite3.Row) -> TitleJob:
    return TitleJob(
        session_id=str(row["session_id"]),
        status=TitleJobStatus(str(row["status"])),
        attempts=int(row["attempts"]),
        next_retry_at=None if row["next_retry_at"] is None else str(row["next_retry_at"]),
        last_error_code=(None if row["last_error_code"] is None else str(row["last_error_code"])),
    )


def _normalized_title(raw: object) -> str | None:
    """Apply the durable title contract to a generated value."""

    if not isinstance(raw, str):
        return None
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if not lines:
        return None
    text = lines[0].strip("\"'“”‘’`").strip()
    if not TITLE_MIN_CHARACTERS <= len(text) <= TITLE_MAX_CHARACTERS:
        return None
    if any(ord(character) < 32 for character in text):
        return None
    return text


class SessionTitleService:
    """Registers, reclaims, retries, and commits Session title jobs."""

    def __init__(
        self,
        *,
        transcript: TranscriptStore,
        jobs: TitleJobStore,
        generator: TitleGenerator,
        clock: Callable[[], str] | None = None,
        lease_owner: str | None = None,
        max_attempts: int = TITLE_JOB_MAX_ATTEMPTS,
        backoff_seconds: tuple[float, ...] = TITLE_RETRY_BACKOFF_SECONDS,
        jitter: Callable[[], float] | None = None,
    ) -> None:
        self._transcript = transcript
        self._jobs = jobs
        self._generator = generator
        self._clock = clock or utc_now
        self._lease_owner = lease_owner or f"title-{uuid4().hex}"
        self._max_attempts = max_attempts
        self._backoff_seconds = backoff_seconds
        self._jitter = jitter or random.random
        self._tasks: set[asyncio.Task[None]] = set()
        self._in_flight: set[str] = set()
        self._backfill_cursor: str | None = None
        self._closed = False

    @property
    def lease_owner(self) -> str:
        return self._lease_owner

    def read_source(self, session_id: str) -> TitleSource:
        """Return the persisted title, or the first user/assistant turn."""

        existing = self._transcript.session_title(session_id)
        if existing is not None:
            return TitleSource(existing_title=existing)
        entries = self._transcript.snapshot(session_id)
        user_text = next(
            (entry.content for entry in entries if entry.role is MessageRole.USER),
            None,
        )
        assistant_text = next(
            (entry.content for entry in entries if entry.role is MessageRole.ASSISTANT),
            None,
        )
        return TitleSource(user_text=user_text, assistant_text=assistant_text)

    def ensure(self, session_id: str, *, rearm: bool = False) -> TitleJob | None:
        if rearm:
            self._jobs.rearm(session_id, at=self._clock())
        return self._jobs.ensure(session_id, at=self._clock())

    def schedule(self, session_id: str, *, rearm: bool = False) -> None:
        """Try the job immediately in this process without blocking the caller."""

        if self._closed:
            return
        job = self.ensure(session_id, rearm=rearm)
        if job is None or job.status is not TitleJobStatus.PENDING:
            return
        if session_id in self._in_flight:
            return
        try:
            task = asyncio.get_running_loop().create_task(self._background(session_id))
        except RuntimeError:  # no running loop: the durable job is retried by the worker
            return
        self._in_flight.add(session_id)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def generate_now(self, session_id: str) -> str:
        """Generate and persist a title for an explicit request."""

        source = self.read_source(session_id)
        if source.existing_title is not None:
            return source.existing_title
        if not source.user_text or not source.assistant_text:
            raise TitleNotReady()
        self._jobs.ensure(session_id, at=self._clock())
        self._jobs.rearm(session_id, at=self._clock())
        title = await self._attempt(session_id, strict=True)
        if title is None:
            raise TitleGenerationError("title_generation_failed", status=502)
        return title

    async def run_due(self, *, limit: int = TITLE_SCAN_LIMIT) -> int:
        """Attempt every job that is due, including expired leases."""

        if self._closed:
            return 0
        now = self._clock()
        claimed = self._jobs.claim_due(
            at=now,
            lease_owner=self._lease_owner,
            lease_expires_at=_offset(now, TITLE_JOB_LEASE_SECONDS),
            limit=limit,
        )
        for job in claimed:
            await self._attempt_claimed(job.session_id)
        return len(claimed)

    async def backfill_once(self, *, limit: int = TITLE_BACKFILL_LIMIT) -> int:
        """Register jobs for eligible legacy Sessions in bounded batches."""

        if self._closed:
            return 0
        candidates = self._jobs.missing(after=self._backfill_cursor, limit=limit)
        self._backfill_cursor = candidates[-1] if len(candidates) >= limit else None
        for session_id in candidates:
            self.ensure(session_id)
            self.schedule(session_id)
        return len(candidates)

    async def aclose(self) -> None:
        self._closed = True
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._in_flight.clear()

    async def _background(self, session_id: str) -> None:
        try:
            await self._attempt(session_id, strict=False)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a title failure must never escape the task
            LOGGER.exception("session_title.failed session_id=%s", session_id)
        finally:
            self._in_flight.discard(session_id)

    async def _attempt_claimed(self, session_id: str) -> None:
        try:
            await self._attempt(session_id, strict=False, claimed=True)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the worker must survive one bad Session
            LOGGER.exception("session_title.failed session_id=%s", session_id)

    async def _attempt(
        self,
        session_id: str,
        *,
        strict: bool,
        claimed: bool = False,
    ) -> str | None:
        job = self._jobs.get(session_id)
        if job is None:
            if strict:
                raise TitleGenerationError("title_not_ready", status=409, retryable=False)
            return None
        source = self.read_source(session_id)
        if source.existing_title is not None:
            self._jobs.complete(session_id, at=self._clock())
            return source.existing_title
        if not source.user_text or not source.assistant_text:
            self._jobs.release(session_id, at=self._clock())
            if strict:
                raise TitleNotReady()
            return None
        if not claimed:
            now = self._clock()
            job = self._jobs.claim(
                session_id,
                at=now,
                lease_owner=self._lease_owner,
                lease_expires_at=_offset(now, TITLE_JOB_LEASE_SECONDS),
                force=strict,
            )
            if job is None:
                if strict:
                    raise TitleGenerationError("title_generation_in_progress", status=409)
                return None
        started = time.monotonic()
        attempt = job.attempts + 1
        LOGGER.info(
            "session_title.started session_id=%s attempt=%s model_call=title",
            session_id,
            attempt,
        )
        try:
            raw = await self._generator(
                TitleRequest(
                    session_id=session_id,
                    user_text=source.user_text,
                    assistant_text=source.assistant_text,
                )
            )
        except TitleGenerationError as error:
            return self._record_failure(job, error, started=started, strict=strict)
        except asyncio.CancelledError:
            self._jobs.release(session_id, at=self._clock())
            raise
        except Exception as error:  # noqa: BLE001 - the generator is a trust boundary
            LOGGER.warning(
                "session_title.generator_error session_id=%s error_type=%s",
                session_id,
                type(error).__name__,
            )
            return self._record_failure(
                job,
                TitleGenerationError("title_generation_failed", status=502),
                started=started,
                strict=strict,
            )
        title = _normalized_title(raw)
        if title is None:
            return self._record_failure(
                job,
                TitleGenerationError("title_generation_failed", status=502),
                started=started,
                strict=strict,
            )
        duration_ms = int((time.monotonic() - started) * 1000)
        if self._transcript.set_generated_title(session_id, title):
            self._jobs.complete(session_id, at=self._clock())
            LOGGER.info(
                "session_title.succeeded session_id=%s attempt=%s duration_ms=%s",
                session_id,
                attempt,
                duration_ms,
            )
            return title
        # A user title landed first; the generated value is dropped.
        self._jobs.complete(session_id, at=self._clock())
        LOGGER.info(
            "session_title.skipped session_id=%s reason=title_present duration_ms=%s",
            session_id,
            duration_ms,
        )
        return self._transcript.session_title(session_id)

    def _record_failure(
        self,
        job: TitleJob,
        error: TitleGenerationError,
        *,
        started: float,
        strict: bool,
    ) -> str | None:
        now = self._clock()
        duration_ms = int((time.monotonic() - started) * 1000)
        if error.code == "title_credential_unavailable":
            # No model access in this process right now: keep the job pending without
            # spending one of its bounded attempts.  A later request re-arms it.
            self._jobs.release(job.session_id, at=now)
            LOGGER.info(
                "session_title.deferred session_id=%s reason=credential_unavailable",
                job.session_id,
            )
            if strict:
                raise error
            return None
        attempt = job.attempts + 1
        if not error.retryable or attempt >= self._max_attempts:
            self._jobs.fail(
                job.session_id,
                at=now,
                attempts=attempt,
                next_retry_at=None,
                exhausted=True,
                error_code=error.code,
            )
            LOGGER.warning(
                "session_title.exhausted session_id=%s attempt=%s error_code=%s duration_ms=%s",
                job.session_id,
                attempt,
                error.code,
                duration_ms,
            )
        else:
            base = self._backoff_seconds[min(attempt - 1, len(self._backoff_seconds) - 1)]
            delay = base * (1.0 + self._jitter() * TITLE_RETRY_JITTER_RATIO)
            next_retry_at = _offset(now, delay)
            self._jobs.fail(
                job.session_id,
                at=now,
                attempts=attempt,
                next_retry_at=next_retry_at,
                exhausted=False,
                error_code=error.code,
            )
            LOGGER.info(
                "session_title.retry_scheduled session_id=%s attempt=%s error_code=%s "
                "delay_seconds=%s duration_ms=%s",
                job.session_id,
                attempt,
                error.code,
                round(delay, 1),
                duration_ms,
            )
        if strict:
            raise error
        return None
