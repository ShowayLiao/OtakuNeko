"""Durable Session title jobs: registration, leases, retries, and title protection."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.titles import (
    TITLE_JOB_LEASE_SECONDS,
    TITLE_RETRY_BACKOFF_SECONDS,
    SessionTitleService,
    TitleGenerationError,
    TitleJobStatus,
    TitleRequest,
    fallback_session_title,
)
from harness_application.sessions.transcript import (
    FALLBACK_TITLE_CHARACTERS,
    InMemoryTranscript,
    TranscriptEntry,
)
from harness_core.contracts.codec import format_utc
from harness_core.contracts.context import MessageRole

_OWNER = "owner-1"
_TENANT = "tenant-1"
_USER_TEXT = "推荐近两年内最好看的治愈系动画"
_ASSISTANT_TEXT = "可以先看《异国日记》，再看《末日酒店》。"


class _Clock:
    def __init__(self) -> None:
        self._moment = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)

    def __call__(self) -> str:
        return format_utc(self._moment)

    def advance(self, seconds: float) -> None:
        self._moment += timedelta(seconds=seconds)


class _Generator:
    """Scripted title generator: the last result repeats once the script is spent."""

    def __init__(self, *results: object) -> None:
        self._results = list(results)
        self.requests: list[TitleRequest] = []

    async def __call__(self, request: TitleRequest) -> str:
        self.requests.append(request)
        result = self._results[min(len(self.requests) - 1, len(self._results) - 1)]
        if isinstance(result, BaseException):
            raise result
        return str(result)


def _new_session(transcript: InMemoryTranscript, session_id: str = "session-1") -> str:
    transcript.create_session(session_id, owner_ref=_OWNER, tenant_id=_TENANT)
    return session_id


def _append_turn(
    transcript: InMemoryTranscript,
    session_id: str,
    *,
    clock: _Clock,
    ensure_title_job: bool = True,
) -> None:
    transcript.append_committed(
        session_id,
        TranscriptEntry(
            entry_id=f"{session_id}:user",
            run_id=f"{session_id}:run",
            role=MessageRole.USER,
            content=_USER_TEXT,
        ),
        committed_at=clock(),
        ensure_title_job=False,
    )
    transcript.append_committed(
        session_id,
        TranscriptEntry(
            entry_id=f"{session_id}:assistant",
            run_id=f"{session_id}:run",
            role=MessageRole.ASSISTANT,
            content=_ASSISTANT_TEXT,
        ),
        committed_at=clock(),
        ensure_title_job=ensure_title_job,
    )


def _service(
    transcript: InMemoryTranscript,
    generator: _Generator,
    clock: _Clock,
    *,
    max_attempts: int = 3,
) -> SessionTitleService:
    return SessionTitleService(
        transcript=transcript,
        jobs=transcript.title_jobs,
        generator=generator,
        clock=clock,
        max_attempts=max_attempts,
        jitter=lambda: 0.0,
    )


def test_committed_assistant_turn_registers_one_pending_job() -> None:
    clock = _Clock()
    transcript = InMemoryTranscript()
    session_id = _new_session(transcript)
    transcript.append_committed(
        session_id,
        TranscriptEntry(
            entry_id="turn:user",
            run_id="turn",
            role=MessageRole.USER,
            content=_USER_TEXT,
        ),
        committed_at=clock(),
        ensure_title_job=True,
    )
    assert transcript.title_jobs.get(session_id) is None

    _append_turn(transcript, session_id, clock=clock)

    job = transcript.title_jobs.get(session_id)
    assert job is not None
    assert job.status is TitleJobStatus.PENDING
    assert job.attempts == 0


def test_ensure_skips_a_session_that_already_has_a_title() -> None:
    clock = _Clock()
    transcript = InMemoryTranscript()
    session_id = _new_session(transcript)
    transcript.set_session_title(session_id, "手写标题")

    _append_turn(transcript, session_id, clock=clock)

    assert transcript.title_jobs.get(session_id) is None
    assert transcript.title_jobs.ensure(session_id, at=clock()) is None


def test_generate_now_commits_the_title_and_reuses_it() -> None:
    async def scenario() -> None:
        clock = _Clock()
        transcript = InMemoryTranscript()
        session_id = _new_session(transcript)
        _append_turn(transcript, session_id, clock=clock)
        generator = _Generator("治愈系动画推荐")
        service = _service(transcript, generator, clock)

        title = await service.generate_now(session_id)

        assert title == "治愈系动画推荐"
        assert transcript.session_title(session_id) == "治愈系动画推荐"
        job = transcript.title_jobs.get(session_id)
        assert job is not None and job.status is TitleJobStatus.SUCCEEDED
        assert generator.requests[0].user_text == _USER_TEXT

        assert await service.generate_now(session_id) == "治愈系动画推荐"
        assert len(generator.requests) == 1
        await service.aclose()

    asyncio.run(scenario())


def test_a_retryable_failure_is_retried_after_the_backoff() -> None:
    async def scenario() -> None:
        clock = _Clock()
        transcript = InMemoryTranscript()
        session_id = _new_session(transcript)
        _append_turn(transcript, session_id, clock=clock)
        generator = _Generator(
            TitleGenerationError("provider_unavailable", status=503),
            "治愈系动画推荐",
        )
        service = _service(transcript, generator, clock)

        with pytest.raises(TitleGenerationError):
            await service.generate_now(session_id)

        job = transcript.title_jobs.get(session_id)
        assert job is not None
        assert job.status is TitleJobStatus.PENDING
        assert job.attempts == 1
        assert job.last_error_code == "provider_unavailable"
        assert await service.run_due() == 0

        clock.advance(TITLE_RETRY_BACKOFF_SECONDS[0] + 1)
        assert await service.run_due() == 1

        assert transcript.session_title(session_id) == "治愈系动画推荐"
        assert transcript.title_jobs.get(session_id).status is TitleJobStatus.SUCCEEDED
        await service.aclose()

    asyncio.run(scenario())


def test_a_non_retryable_failure_exhausts_without_retrying() -> None:
    async def scenario() -> None:
        clock = _Clock()
        transcript = InMemoryTranscript()
        session_id = _new_session(transcript)
        _append_turn(transcript, session_id, clock=clock)
        generator = _Generator(
            TitleGenerationError("model_not_available", status=400, retryable=False)
        )
        service = _service(transcript, generator, clock)

        with pytest.raises(TitleGenerationError):
            await service.generate_now(session_id)

        job = transcript.title_jobs.get(session_id)
        assert job is not None
        assert job.status is TitleJobStatus.EXHAUSTED
        assert job.last_error_code == "model_not_available"

        clock.advance(3600.0)
        assert await service.run_due() == 0
        assert len(generator.requests) == 1
        await service.aclose()

    asyncio.run(scenario())


def test_attempts_stop_at_the_configured_maximum() -> None:
    async def scenario() -> None:
        clock = _Clock()
        transcript = InMemoryTranscript()
        session_id = _new_session(transcript)
        _append_turn(transcript, session_id, clock=clock)
        generator = _Generator(TitleGenerationError("provider_network_failed", status=502))
        service = _service(transcript, generator, clock, max_attempts=2)

        with pytest.raises(TitleGenerationError):
            await service.generate_now(session_id)
        clock.advance(TITLE_RETRY_BACKOFF_SECONDS[0] + 1)
        assert await service.run_due() == 1

        job = transcript.title_jobs.get(session_id)
        assert job is not None
        assert job.status is TitleJobStatus.EXHAUSTED
        assert job.attempts == 2
        assert await service.run_due() == 0
        assert len(generator.requests) == 2
        await service.aclose()

    asyncio.run(scenario())


def test_a_leaked_lease_blocks_a_second_worker_until_it_expires() -> None:
    clock = _Clock()
    transcript = InMemoryTranscript()
    session_id = _new_session(transcript)
    _append_turn(transcript, session_id, clock=clock)
    jobs = transcript.title_jobs
    lease = format_utc(
        datetime(2026, 11, 21, 12, 0, tzinfo=UTC) + timedelta(seconds=TITLE_JOB_LEASE_SECONDS)
    )

    claimed = jobs.claim(session_id, at=clock(), lease_owner="worker-a", lease_expires_at=lease)
    assert claimed is not None
    assert (
        jobs.claim(session_id, at=clock(), lease_owner="worker-b", lease_expires_at=lease) is None
    )

    clock.advance(TITLE_JOB_LEASE_SECONDS + 1.0)
    reclaimed = jobs.claim(
        session_id,
        at=clock(),
        lease_owner="worker-b",
        lease_expires_at=format_utc(
            datetime(2026, 11, 21, 13, 0, tzinfo=UTC) + timedelta(seconds=60)
        ),
    )
    assert reclaimed is not None


def test_the_worker_reclaims_a_job_whose_worker_died() -> None:
    async def scenario() -> None:
        clock = _Clock()
        transcript = InMemoryTranscript()
        session_id = _new_session(transcript)
        _append_turn(transcript, session_id, clock=clock)
        expired = format_utc(datetime(2026, 11, 21, 12, 0, 5, tzinfo=UTC))
        transcript.title_jobs.claim(
            session_id, at=clock(), lease_owner="worker-dead", lease_expires_at=expired
        )
        generator = _Generator("治愈系动画推荐")
        service = _service(transcript, generator, clock)

        clock.advance(6.0)
        assert await service.run_due() == 1
        assert transcript.session_title(session_id) == "治愈系动画推荐"
        await service.aclose()

    asyncio.run(scenario())


def test_a_manual_title_is_never_overwritten_by_a_generation() -> None:
    async def scenario() -> None:
        clock = _Clock()
        transcript = InMemoryTranscript()
        session_id = _new_session(transcript)
        _append_turn(transcript, session_id, clock=clock)

        async def racing_generator(_request: TitleRequest) -> str:
            transcript.set_session_title(session_id, "用户改写的标题")
            return "自动生成的标题"

        service = SessionTitleService(
            transcript=transcript,
            jobs=transcript.title_jobs,
            generator=racing_generator,
            clock=clock,
            jitter=lambda: 0.0,
        )

        assert await service.generate_now(session_id) == "用户改写的标题"
        assert transcript.session_title(session_id) == "用户改写的标题"
        job = transcript.title_jobs.get(session_id)
        assert job is not None and job.status is TitleJobStatus.SUCCEEDED
        await service.aclose()

    asyncio.run(scenario())


def test_missing_credentials_defer_without_spending_an_attempt() -> None:
    async def scenario() -> None:
        clock = _Clock()
        transcript = InMemoryTranscript()
        session_id = _new_session(transcript)
        _append_turn(transcript, session_id, clock=clock)
        generator = _Generator(TitleGenerationError("title_credential_unavailable", status=503))
        service = _service(transcript, generator, clock)

        with pytest.raises(TitleGenerationError):
            await service.generate_now(session_id)

        job = transcript.title_jobs.get(session_id)
        assert job is not None
        assert job.status is TitleJobStatus.PENDING
        assert job.attempts == 0
        assert job.last_error_code is None

        assert await service.run_due() == 1
        assert transcript.title_jobs.get(session_id).attempts == 0
        await service.aclose()

    asyncio.run(scenario())


def test_backfill_registers_jobs_for_untitled_legacy_sessions() -> None:
    async def scenario() -> None:
        clock = _Clock()
        transcript = InMemoryTranscript()
        eligible = _new_session(transcript, "session-eligible")
        pending = _new_session(transcript, "session-pending")
        titled = _new_session(transcript, "session-titled")
        _append_turn(transcript, eligible, clock=clock, ensure_title_job=False)
        _append_turn(transcript, pending, clock=clock)
        transcript.set_session_title(titled, "已有标题")
        _append_turn(transcript, titled, clock=clock, ensure_title_job=False)
        generator = _Generator("治愈系动画推荐")
        service = _service(transcript, generator, clock)

        assert transcript.title_jobs.get(eligible) is None
        assert await service.backfill_once() == 1

        job = transcript.title_jobs.get(eligible)
        assert job is not None and job.status is TitleJobStatus.PENDING
        assert transcript.title_jobs.get(titled) is None
        await service.aclose()

    asyncio.run(scenario())


def test_fallback_title_normalizes_whitespace_and_truncates() -> None:
    assert (
        fallback_session_title("  推荐近两年内\n最好看的治愈系动画  ")
        == "推荐近两年内 最好看的治愈系动画"
    )
    assert fallback_session_title("") is None
    assert fallback_session_title("   \n\t ") is None

    fallback = fallback_session_title("治" * 40)
    assert fallback is not None
    assert len(fallback) == FALLBACK_TITLE_CHARACTERS
    assert fallback.endswith("…")


def test_sqlite_jobs_survive_a_restart_and_titles_stay_append_only(
    tmp_path: Path,
) -> None:
    clock = _Clock()
    path = tmp_path / "session-transcript.sqlite3"
    transcript = SQLiteTranscript(path)
    session_id = "session-sqlite"
    transcript.create_session(session_id, owner_ref=_OWNER, tenant_id=_TENANT)
    _append_turn(transcript, session_id, clock=clock)
    assert transcript.title_jobs.get(session_id) is not None
    transcript.close()

    reopened = SQLiteTranscript(path)
    try:
        job = reopened.title_jobs.get(session_id)
        assert job is not None
        assert job.status is TitleJobStatus.PENDING
        assert reopened.set_generated_title(session_id, "自动标题") is True
        assert reopened.set_generated_title(session_id, "另一个标题") is False
        assert reopened.session_title(session_id) == "自动标题"
    finally:
        reopened.close()
