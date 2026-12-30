from __future__ import annotations

import asyncio
from dataclasses import dataclass

import httpx
import pytest

from harness_host.model_probe import ModelProbeError
from otakuneko_backend import agent_http_api
from otakuneko_backend.trial_model import TrialCallContext, probe_managed_trial
from otakuneko_services.trial import TrialProfile


@dataclass
class _StubReservation:
    ledger_id: str = "ledger-1"


class _StubTrialService:
    def __init__(self) -> None:
        self.events: list[str] = []

    def reserve(
        self,
        _user_id: str,
        _run_id: str | None,
        _call_id: str,
        _profile_id: str,
        _estimate: int,
    ) -> _StubReservation:
        self.events.append("reserve")
        return _StubReservation()

    def release(self, _ledger_id: str) -> None:
        self.events.append("release")

    def mark_pending(self, _ledger_id: str) -> None:
        self.events.append("mark_pending")


def test_safe_provider_errors_include_stream_and_protocol_codes() -> None:
    expected = {
        "provider_response_incomplete",
        "provider_timeout",
        "provider_transport_error",
        "provider_rate_limited",
        "provider_protocol_error",
        "provider_stream_protocol_error",
        "context_length_exceeded",
    }
    assert expected.issubset(agent_http_api._SAFE_PROVIDER_ERRORS)
    assert expected.issubset(agent_http_api._SAFE_TERMINAL_ERRORS)
    assert {"context_capacity_exceeded", "context_recovery_exhausted"}.issubset(
        agent_http_api._SAFE_TERMINAL_ERRORS
    )


def test_trial_probe_warning_log_omits_upstream_api_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_key = "synthetic-trial-credential-fixture"
    profile = TrialProfile(
        profile_id="deepseek_chat",
        display_name="Managed Trial",
        model_name="deepseek-chat",
        endpoint="https://api.deepseek.com/chat/completions",
        upstream_api_key=secret_key,
        cache_hit_micro_per_1m=100_000,
        cache_miss_micro_per_1m=1_000_000,
        output_micro_per_1m=2_000_000,
        max_output_tokens=4096,
    )
    service = _StubTrialService()
    context = TrialCallContext(user_id="user-1", profile=profile)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timeout {secret_key}", request=request)

    with (
        caplog.at_level("WARNING", logger="otakuneko_backend.trial_model"),
        pytest.raises(ModelProbeError) as caught,
    ):
        asyncio.run(
            probe_managed_trial(
                service,  # type: ignore[arg-type]
                context,
                transport=httpx.MockTransport(handler),
            )
        )

    assert (caught.value.code, caught.value.status) == ("provider_network_failed", 502)
    assert service.events == ["reserve", "mark_pending"]
    assert any("ReadTimeout" in record.getMessage() for record in caplog.records)
    assert all(secret_key not in record.getMessage() for record in caplog.records)
