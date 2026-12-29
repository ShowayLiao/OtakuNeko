"""Connection probe for browser-selected model targets.

The probe performs a minimal non-streaming chat completion with the caller's
credential so the browser can distinguish an invalid key, an unavailable model
and a network failure.  It never returns or logs the credential or the upstream
response body; callers only receive a safe ``ModelProbeError`` code.
"""

from __future__ import annotations

import logging
import os
import time

import httpx

from harness_adapters.model.targets import ModelTarget

__all__ = [
    "PROBE_CONNECT_TIMEOUT_SECONDS",
    "PROBE_TIMEOUT_SECONDS",
    "ModelProbeError",
    "probe_model_target",
    "probe_model_tool_call",
]

logger = logging.getLogger(__name__)

PROBE_CONNECT_TIMEOUT_SECONDS = 10.0
PROBE_TIMEOUT_SECONDS = 30.0
_PROBE_PROMPT = "ping"
_PROBE_MAX_TOKENS = 8
_TOOL_PROBE_NAME = "otakuneko_tool_call_probe"
_TOOL_PROBE_MAX_TOKENS = 1024
_AUTHENTICATION_FAILURE_STATUSES = frozenset({401, 403})
_MODEL_UNAVAILABLE_STATUSES = frozenset({400, 404, 422})


class ModelProbeError(Exception):
    """Safe probe failure carrying the public error code and HTTP status."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _has_choices(response: httpx.Response) -> bool:
    try:
        payload = response.json()
    except ValueError:
        return False
    if not isinstance(payload, dict):
        return False
    choices = payload.get("choices")
    return isinstance(choices, list) and bool(choices)


def _environment_proxy() -> str | None:
    for name in (
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
    ):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def _probe_timeout(timeout: float) -> httpx.Timeout:
    return httpx.Timeout(timeout, connect=min(timeout, PROBE_CONNECT_TIMEOUT_SECONDS))


def _create_client(
    *,
    transport: httpx.AsyncBaseTransport | None,
    timeout: float,
) -> httpx.AsyncClient:
    client_timeout = _probe_timeout(timeout)
    if transport is not None:
        return httpx.AsyncClient(transport=transport, timeout=client_timeout)
    try:
        return httpx.AsyncClient(timeout=client_timeout)
    except httpx.InvalidURL:
        # Malformed ambient proxy settings must not turn a probe into a server error.
        # Keep the configured proxy while bypassing httpx's NO_PROXY parsing.
        try:
            return httpx.AsyncClient(
                timeout=client_timeout, proxy=_environment_proxy(), trust_env=False
            )
        except (httpx.InvalidURL, ValueError):
            return httpx.AsyncClient(timeout=client_timeout, trust_env=False)


async def probe_model_target(
    target: ModelTarget,
    credential: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = PROBE_TIMEOUT_SECONDS,
) -> None:
    """Raise ``ModelProbeError`` unless the target accepts a tiny completion."""

    payload = {
        "model": target.model,
        "messages": [{"role": "user", "content": _PROBE_PROMPT}],
        "max_tokens": _PROBE_MAX_TOKENS,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {credential}"}
    started = time.perf_counter()
    try:
        async with _create_client(transport=transport, timeout=timeout) as client:
            response = await client.post(
                target.endpoint_url,
                json=payload,
                headers=headers,
                follow_redirects=False,
            )
    except (httpx.TimeoutException, httpx.TransportError) as error:
        elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
        logger.warning(
            "model probe failed: model=%s exc=%s elapsed_ms=%d",
            target.model,
            type(error).__name__,
            elapsed_ms,
        )
        raise ModelProbeError("provider_network_failed", 502) from error
    elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
    if response.status_code in _AUTHENTICATION_FAILURE_STATUSES:
        logger.warning(
            "model probe rejected: model=%s http_status=%d elapsed_ms=%d",
            target.model,
            response.status_code,
            elapsed_ms,
        )
        raise ModelProbeError("provider_authentication_failed", 401)
    if response.status_code in _MODEL_UNAVAILABLE_STATUSES:
        logger.warning(
            "model probe rejected: model=%s http_status=%d elapsed_ms=%d",
            target.model,
            response.status_code,
            elapsed_ms,
        )
        raise ModelProbeError("model_not_available", 400)
    if 200 <= response.status_code < 300:
        if not _has_choices(response):
            logger.warning(
                "model probe invalid response: model=%s http_status=%d elapsed_ms=%d",
                target.model,
                response.status_code,
                elapsed_ms,
            )
            raise ModelProbeError("model_not_available", 400)
        return
    logger.warning(
        "model probe unavailable: model=%s http_status=%d elapsed_ms=%d",
        target.model,
        response.status_code,
        elapsed_ms,
    )
    raise ModelProbeError("provider_unavailable", 503)


async def probe_model_tool_call(
    target: ModelTarget,
    credential: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = PROBE_TIMEOUT_SECONDS,
) -> None:
    """Confirm the selected target returns a function call with default tool choice."""

    payload = {
        "model": target.model,
        "messages": [
            {
                "role": "user",
                "content": f"Call {_TOOL_PROBE_NAME} once with no arguments and no text.",
            }
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": _TOOL_PROBE_NAME,
                    "description": "A no-op tool capability probe.",
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                },
            }
        ],
        # Leave tool choice at the API default, as in normal runs. The output
        # limit also covers any reasoning the model emits before the tool call.
        "max_tokens": _TOOL_PROBE_MAX_TOKENS,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {credential}"}
    started = time.perf_counter()
    try:
        async with _create_client(transport=transport, timeout=timeout) as client:
            response = await client.post(
                target.endpoint_url,
                json=payload,
                headers=headers,
                follow_redirects=False,
            )
    except (httpx.TimeoutException, httpx.TransportError) as error:
        elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
        logger.warning(
            "model tool probe failed: model=%s exc=%s elapsed_ms=%d",
            target.model,
            type(error).__name__,
            elapsed_ms,
        )
        raise ModelProbeError("provider_network_failed", 502) from error
    elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
    if response.status_code in _AUTHENTICATION_FAILURE_STATUSES:
        logger.warning(
            "model tool probe rejected: model=%s http_status=%d elapsed_ms=%d",
            target.model,
            response.status_code,
            elapsed_ms,
        )
        raise ModelProbeError("provider_authentication_failed", 401)
    if response.status_code in _MODEL_UNAVAILABLE_STATUSES:
        logger.warning(
            "model tool probe rejected: model=%s http_status=%d elapsed_ms=%d",
            target.model,
            response.status_code,
            elapsed_ms,
        )
        raise ModelProbeError("model_tool_call_unsupported", 400)
    if 200 <= response.status_code < 300:
        try:
            payload_value = response.json()
        except ValueError:
            payload_value = None
        if isinstance(payload_value, dict):
            choices = payload_value.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                message = choices[0].get("message")
                if isinstance(message, dict):
                    calls = message.get("tool_calls")
                    if isinstance(calls, list) and any(
                        isinstance(call, dict)
                        and isinstance(call.get("function"), dict)
                        and call["function"].get("name") == _TOOL_PROBE_NAME
                        for call in calls
                    ):
                        return
        raise ModelProbeError("model_tool_call_unsupported", 400)
    logger.warning(
        "model tool probe unavailable: model=%s http_status=%d elapsed_ms=%d",
        target.model,
        response.status_code,
        elapsed_ms,
    )
    raise ModelProbeError("provider_unavailable", 503)
