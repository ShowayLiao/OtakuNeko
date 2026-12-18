"""Session title generation wired to the host's browser-supplied model access.

The browser owns the model credential: it arrives per request and lives only in
the request context. A title job is registered from inside the Run task, so the
first attempt inherits that context. The worker keeps the most recent target and
credential in process memory so a bounded retry can still run after the request
finished, without ever persisting a secret.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from harness_adapters.model.credentials import current_model_credential
from harness_adapters.model.targets import ModelTarget, current_model_target
from harness_application.sessions.titles import (
    TITLE_BACKFILL_PERIOD_SECONDS,
    TITLE_JOB_MAX_ATTEMPTS,
    TITLE_SCAN_PERIOD_SECONDS,
    SessionTitleService,
    TitleGenerationError,
    TitleJobStore,
    TitleRequest,
)
from harness_application.sessions.transcript import TranscriptStore
from harness_host.session_title import SessionTitleError, generate_session_title

LOGGER = logging.getLogger("otakuneko.session_title")

#: Provider failures that a later attempt can plausibly fix.
_RETRYABLE_CODES = frozenset(
    {"provider_network_failed", "provider_unavailable", "title_generation_failed"}
)


def _env_seconds(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number of seconds") from None
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


@dataclass(frozen=True, slots=True)
class TitleRuntimeSettings:
    """Bounded title retry and scan cadence, overridable per deployment."""

    scan_period_seconds: float = TITLE_SCAN_PERIOD_SECONDS
    backfill_period_seconds: float = TITLE_BACKFILL_PERIOD_SECONDS
    max_attempts: int = TITLE_JOB_MAX_ATTEMPTS

    @classmethod
    def from_env(cls) -> TitleRuntimeSettings:
        raw_attempts = os.environ.get("HARNESS_TITLE_MAX_ATTEMPTS", "").strip()
        max_attempts = TITLE_JOB_MAX_ATTEMPTS
        if raw_attempts:
            try:
                max_attempts = int(raw_attempts)
            except ValueError:
                raise ValueError("HARNESS_TITLE_MAX_ATTEMPTS must be an integer") from None
            if max_attempts < 1:
                raise ValueError("HARNESS_TITLE_MAX_ATTEMPTS must be at least 1")
        return cls(
            scan_period_seconds=_env_seconds(
                "HARNESS_TITLE_SCAN_PERIOD_SECONDS", TITLE_SCAN_PERIOD_SECONDS
            ),
            backfill_period_seconds=_env_seconds(
                "HARNESS_TITLE_BACKFILL_PERIOD_SECONDS", TITLE_BACKFILL_PERIOD_SECONDS
            ),
            max_attempts=max_attempts,
        )


class RememberedModelAccess:
    """Generates titles with the latest seen model target and credential."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._credential: str | None = None
        self._target: ModelTarget | None = None

    def _access(self) -> tuple[str, ModelTarget] | None:
        credential = current_model_credential()
        target = current_model_target()
        with self._lock:
            if credential is not None and target is not None:
                self._credential = credential
                self._target = target
            else:
                credential = self._credential
                target = self._target
        if credential is None or target is None:
            return None
        return credential, target

    async def generate(self, request: TitleRequest) -> str:
        access = self._access()
        if access is None:
            raise TitleGenerationError("title_credential_unavailable", status=503)
        credential, target = access
        try:
            return await generate_session_title(
                target,
                credential,
                user_text=request.user_text,
                assistant_text=request.assistant_text,
            )
        except SessionTitleError as error:
            raise TitleGenerationError(
                error.code,
                status=error.status,
                retryable=error.code in _RETRYABLE_CODES,
            ) from None


class SessionTitleWorker:
    """Drives due title jobs and bounded legacy backfill for this process."""

    def __init__(
        self,
        service: SessionTitleService,
        *,
        period_seconds: float,
        backfill_period_seconds: float,
        sleep: Callable[[float], asyncio.Future[None]] | None = None,
    ) -> None:
        self._service = service
        self._period_seconds = period_seconds
        self._backfill_period_seconds = backfill_period_seconds
        self._sleep = sleep or asyncio.sleep
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is not None:
            return
        self._task = asyncio.get_running_loop().create_task(
            self._run(), name="session-title-worker"
        )

    async def aclose(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _run(self) -> None:
        next_backfill = 0.0
        while True:
            try:
                await self._service.run_due()
                if time.monotonic() >= next_backfill:
                    await self._service.backfill_once()
                    next_backfill = time.monotonic() + self._backfill_period_seconds
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the scan loop must survive one bad row
                LOGGER.exception("session_title.worker_error")
            await self._sleep(self._period_seconds)


def build_title_service(
    *,
    transcript: TranscriptStore,
    jobs: TitleJobStore,
    clock: Callable[[], str] | None = None,
    max_attempts: int = TITLE_JOB_MAX_ATTEMPTS,
) -> tuple[SessionTitleService, RememberedModelAccess]:
    """Compose the title service with the host's remembered model access."""

    access = RememberedModelAccess()
    service = SessionTitleService(
        transcript=transcript,
        jobs=jobs,
        generator=access.generate,
        clock=clock,
        max_attempts=max_attempts,
    )
    return service, access


__all__ = [
    "RememberedModelAccess",
    "SessionTitleService",
    "SessionTitleWorker",
    "TitleRuntimeSettings",
    "build_title_service",
]
