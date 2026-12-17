"""Host title runtime: bounded settings, credential memory, and safe error mapping."""

from __future__ import annotations

import asyncio

import pytest

from harness_adapters.model.credentials import use_model_credential
from harness_adapters.model.targets import ModelTarget, use_model_target
from harness_application.sessions.titles import (
    TitleGenerationError,
    TitleRequest,
)
from harness_host import session_title_runtime
from harness_host.session_title import SessionTitleError
from harness_host.session_title_runtime import (
    RememberedModelAccess,
    SessionTitleWorker,
    TitleRuntimeSettings,
)

_TARGET = ModelTarget(endpoint_url="https://provider.example/v1/chat/completions", model="m-1")
_REQUEST = TitleRequest(
    session_id="session-1",
    user_text="推荐近两年内最好看的治愈系动画",
    assistant_text="可以先看《异国日记》。",
)


def test_settings_default_to_the_bounded_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "HARNESS_TITLE_SCAN_PERIOD_SECONDS",
        "HARNESS_TITLE_BACKFILL_PERIOD_SECONDS",
        "HARNESS_TITLE_MAX_ATTEMPTS",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = TitleRuntimeSettings.from_env()

    assert settings.scan_period_seconds == 30.0
    assert settings.backfill_period_seconds == 300.0
    assert settings.max_attempts == 5


def test_settings_accept_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARNESS_TITLE_SCAN_PERIOD_SECONDS", "5")
    monkeypatch.setenv("HARNESS_TITLE_BACKFILL_PERIOD_SECONDS", "60")
    monkeypatch.setenv("HARNESS_TITLE_MAX_ATTEMPTS", "2")

    settings = TitleRuntimeSettings.from_env()

    assert settings.scan_period_seconds == 5.0
    assert settings.backfill_period_seconds == 60.0
    assert settings.max_attempts == 2


@pytest.mark.parametrize(
    ("name", "value", "message"),
    (
        ("HARNESS_TITLE_SCAN_PERIOD_SECONDS", "0", "must be positive"),
        ("HARNESS_TITLE_SCAN_PERIOD_SECONDS", "soon", "must be a number of seconds"),
        ("HARNESS_TITLE_MAX_ATTEMPTS", "many", "must be an integer"),
        ("HARNESS_TITLE_MAX_ATTEMPTS", "0", "must be at least 1"),
    ),
)
def test_settings_reject_invalid_values(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str, message: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=message):
        TitleRuntimeSettings.from_env()


def test_generation_without_any_seen_access_defers() -> None:
    access = RememberedModelAccess()

    with pytest.raises(TitleGenerationError) as captured:
        asyncio.run(access.generate(_REQUEST))

    assert captured.value.code == "title_credential_unavailable"
    assert captured.value.retryable is True


def test_generation_caches_the_last_seen_request_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[ModelTarget, str, str, str]] = []

    async def fake_generate(
        target: ModelTarget,
        credential: str,
        *,
        user_text: str,
        assistant_text: str,
    ) -> str:
        calls.append((target, credential, user_text, assistant_text))
        return "治愈系动画推荐"

    monkeypatch.setattr(session_title_runtime, "generate_session_title", fake_generate)
    access = RememberedModelAccess()

    async def scenario() -> None:
        with use_model_credential("browser-key"), use_model_target(_TARGET):
            assert await access.generate(_REQUEST) == "治愈系动画推荐"
        # The request scope is gone; the remembered access keeps the worker usable.
        assert await access.generate(_REQUEST) == "治愈系动画推荐"

    asyncio.run(scenario())

    assert len(calls) == 2
    for target, credential, user_text, assistant_text in calls:
        assert target == _TARGET
        assert credential == "browser-key"
        assert user_text == _REQUEST.user_text
        assert assistant_text == _REQUEST.assistant_text


def test_provider_errors_keep_their_retry_classification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raised = SessionTitleError("provider_authentication_failed", 401)

    async def fake_generate(*_args: object, **_kwargs: object) -> str:
        raise raised

    monkeypatch.setattr(session_title_runtime, "generate_session_title", fake_generate)
    access = RememberedModelAccess()

    async def scenario() -> None:
        with use_model_credential("browser-key"), use_model_target(_TARGET):
            with pytest.raises(TitleGenerationError) as captured:
                await access.generate(_REQUEST)
            assert captured.value.code == "provider_authentication_failed"
            assert captured.value.status == 401
            assert captured.value.retryable is False

    asyncio.run(scenario())


def test_network_errors_stay_retryable(monkeypatch: pytest.MonkeyPatch) -> None:
    raised = SessionTitleError("provider_network_failed", 502)

    async def fake_generate(*_args: object, **_kwargs: object) -> str:
        raise raised

    monkeypatch.setattr(session_title_runtime, "generate_session_title", fake_generate)
    access = RememberedModelAccess()

    async def scenario() -> None:
        with use_model_credential("browser-key"), use_model_target(_TARGET):
            with pytest.raises(TitleGenerationError) as captured:
                await access.generate(_REQUEST)
            assert captured.value.retryable is True

    asyncio.run(scenario())


def test_the_worker_scans_and_stops_cleanly() -> None:
    class _Service:
        def __init__(self) -> None:
            self.scans = 0
            self.backfills = 0

        async def run_due(self) -> int:
            self.scans += 1
            return 0

        async def backfill_once(self) -> int:
            self.backfills += 1
            return 0

    service = _Service()
    slept = asyncio.Event()

    async def sleep(seconds: float) -> None:
        assert seconds == 1.0
        slept.set()
        await asyncio.Event().wait()

    async def scenario() -> None:
        worker = SessionTitleWorker(
            service, period_seconds=1.0, backfill_period_seconds=0.0, sleep=sleep
        )
        worker.start()
        await asyncio.wait_for(slept.wait(), timeout=1.0)
        await worker.aclose()

    asyncio.run(scenario())

    assert service.scans >= 1
    assert service.backfills >= 1
