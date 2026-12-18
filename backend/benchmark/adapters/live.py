"""P3 live-model adapter: opt-in resolution of a real provider gateway.

This module never performs a model or network call by itself.  ``load_live_model``
only *constructs* the same external gateway the Host uses (``httpx`` client creation
is lazy), and hands it to the benchmark runner.  Live execution stays behind an
explicit CLI opt-in plus a benchmark-level budget; nothing here can widen that.

Credentials are read from ``HARNESS_MODEL_*`` environment values and are never
copied into ``LiveModel.settings_summary`` / ``describe_live_target`` provenance.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from harness_host.model_injection import ExternalModelSettings


class LiveModeUnavailable(RuntimeError):
    """Live model execution is not configured in this workspace."""


@dataclass(frozen=True, slots=True)
class LiveModel:
    """Resolved live target plus non-secret settings provenance."""

    gateway: Any
    provider_id: str
    model_id: str
    settings_summary: Mapping[str, str]


def model_settings_from_environ(
    environ: Mapping[str, str] | None = None,
) -> ExternalModelSettings | None:
    """Return external model settings, or ``None`` when live mode is not configured."""

    from harness_host.model_injection import load_external_model_settings

    return load_external_model_settings(environ)


def validate_live_mode(
    environ: Mapping[str, str] | None = None,
    *,
    budget_configured: bool,
) -> None:
    """Refuse live mode without an explicit benchmark budget.

    The benchmark budget controller is enforced by the caller; this helper makes
    the preconditions explicit before any live gateway is constructed.
    """

    from harness_host.model_injection import load_external_model_settings

    if not budget_configured:
        raise LiveModeUnavailable(
            "live mode requires an explicit benchmark budget (max_cases/max_cost_usd)"
        )
    if load_external_model_settings(environ) is None:
        raise LiveModeUnavailable("live model settings are not configured (HARNESS_MODEL_*)")


def load_live_model(
    environ: Mapping[str, str] | None = None,
    *,
    require_budget: bool = True,
) -> LiveModel:
    """Resolve the external gateway without performing any network call.

    ``require_budget`` documents that the caller owns benchmark budget
    enforcement; this adapter never executes a model call itself, so the flag is
    accepted for API clarity and validated by :func:`validate_live_mode`.
    """

    from harness_host.model_injection import build_external_model, load_external_model_settings

    settings = load_external_model_settings(environ)
    if settings is None:
        raise LiveModeUnavailable("live model settings are not configured (HARNESS_MODEL_*)")
    gateway = build_external_model(settings)
    return LiveModel(
        gateway=gateway,
        provider_id=settings.provider_id,
        model_id=settings.model,
        settings_summary=_settings_summary(settings),
    )


def describe_live_target(live: LiveModel) -> Mapping[str, str]:
    """JSON-safe, secret-free provenance for benchmark reports."""

    payload = {
        "provider_id": live.provider_id,
        "model_id": live.model_id,
    }
    payload.update({f"settings.{key}": value for key, value in live.settings_summary.items()})
    return payload


def _settings_summary(settings: Any) -> Mapping[str, str]:
    endpoint_host = urlsplit(settings.endpoint_url).netloc
    return {
        "provider": settings.provider_id,
        "model": settings.model,
        "endpoint_host": endpoint_host,
        "supports_tools": str(settings.supports_tools).lower(),
        "supports_stream": str(settings.supports_stream).lower(),
        "supports_structured_output": str(settings.supports_structured_output).lower(),
        "max_context_tokens": str(settings.max_context_tokens),
        "reasoning_mode": settings.reasoning_mode.value,
        "timeout_seconds": str(settings.timeout_seconds),
    }


__all__ = [
    "LiveModeUnavailable",
    "LiveModel",
    "describe_live_target",
    "load_live_model",
    "model_settings_from_environ",
    "validate_live_mode",
]
