"""Best-effort capture of the payload a real Chat Completions adapter would send.

Benchmark runs dispatch model calls through a gateway.  This module wraps such a
gateway and, before the wrapped call runs, replays the same ``ModelRequest``
through a second, fully local ``ChatCompletionsModelGateway`` whose transport is
an ``httpx.MockTransport``.  The mock handler records the rendered OpenAI
payload and returns a synthetic completion, so the capture observes exactly the
bytes a configured Chat Completions endpoint would receive at the transport
boundary — without touching the network.

The probe is strictly a side channel: it never mutates or replaces the wrapped
response, and any probe failure is recorded as ``probe_failed`` instead of
propagating into the measured inference path.

Captured payloads are normalised before recording: synthetic ``run-<id>`` /
``inv-<id>`` identifiers and ``collapse:<digest>`` segment ids are replaced with
markers so two identical executions fingerprint identically, while every real
content byte stays in the capture.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator, Mapping
from contextvars import ContextVar
from typing import Any

import httpx

from benchmark.reporting.call_records import canonicalize_volatile_identifiers
from benchmark.trajectory import WireCapture
from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.features import (
    MODEL_POLICY_PARAMETERS,
    ChatCompletionsFeatureProfile,
)
from harness_core.contracts.models import (
    ModelRequest,
    ModelResponse,
    ModelStreamFact,
    ProviderCapabilities,
    UsageAvailability,
)
from harness_core.ports.models import ModelGateway

PROBE_ENDPOINT_URL = "http://localhost/v1/chat/completions"
PROBE_MODEL = "probe-model"
PROBE_PROVIDER_ID = "probe-provider"
PROBE_API_KEY = "offline-probe-key"

CAPTURED = "captured"
PROBE_FAILED = "probe_failed"
STREAM_UNSUPPORTED = "stream_unsupported"


def normalize_wire_payload(value: Any) -> Any:
    """Replace volatile run/invocation ids and collapse digests in a wire payload.

    The capture records what a real adapter would send, but the synthetic ids
    minted for one execution would otherwise make two identical runs fingerprint
    differently.  Normalising them keeps capture digests comparable across
    repeats while leaving every content byte that actually differs untouched.
    """

    if isinstance(value, str):
        return canonicalize_volatile_identifiers(value)
    if isinstance(value, list):
        return [normalize_wire_payload(item) for item in value]
    if isinstance(value, Mapping):
        return {key: normalize_wire_payload(item) for key, item in value.items()}
    return value


def wire_payload_sha256(payload: Mapping[str, Any]) -> str:
    """Canonical digest of a rendered wire payload (stable across runs)."""

    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


_PROBE_RESPONSE: dict[str, Any] = {
    "id": "probe-capture",
    "object": "chat.completion",
    "created": 0,
    "model": PROBE_MODEL,
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "offline probe"},
            "finish_reason": "stop",
        }
    ],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}

_ACTIVE_MODEL_CALL_ID: ContextVar[str | None] = ContextVar("wire_probe_model_call_id", default=None)


def probe_feature_profile() -> ChatCompletionsFeatureProfile:
    """Features the offline scripted model declares, so probe validation passes."""

    return ChatCompletionsFeatureProfile(
        supports_tools=True,
        supports_stream=True,
        supports_structured_output=True,
        supports_parallel_tool_calls=False,
        usage_availability=UsageAvailability.AVAILABLE,
        max_context_tokens=8192,
        supported_model_parameters=MODEL_POLICY_PARAMETERS,
    )


class WireProbeRecorder:
    """Ordered, in-memory captures of probe payloads, keyed by model call."""

    def __init__(self) -> None:
        self._captures: list[WireCapture] = []
        self._by_call_id: dict[str, WireCapture] = {}

    def record(
        self,
        *,
        model_call_id: str,
        payload: Mapping[str, Any] | None,
        request_sha256: str | None,
        status: str = CAPTURED,
        error: str | None = None,
    ) -> None:
        capture = WireCapture(
            model_call_id=model_call_id,
            payload=payload,
            request_sha256=request_sha256,
            status=status,
            error=error,
        )
        self._captures.append(capture)
        self._by_call_id[model_call_id] = capture

    @property
    def captures(self) -> tuple[WireCapture, ...]:
        return tuple(self._captures)

    def by_call_id(self) -> dict[str, WireCapture]:
        return dict(self._by_call_id)

    def __len__(self) -> int:
        return len(self._captures)


class WireProbeGateway:
    """Model gateway wrapper that captures wire payloads without changing results."""

    def __init__(self, gateway: ModelGateway, recorder: WireProbeRecorder) -> None:
        self._gateway = gateway
        self._recorder = recorder
        self._probe_calls = 0
        self._client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle_probe))
        self._probe_gateway = ChatCompletionsModelGateway(
            config=ChatCompletionsConfig(
                endpoint_url=PROBE_ENDPOINT_URL,
                model=PROBE_MODEL,
                provider_id=PROBE_PROVIDER_ID,
                api_key=PROBE_API_KEY,
            ),
            feature_profile=probe_feature_profile(),
            client=self._client,
        )

    @property
    def provider_id(self) -> str:
        return self._gateway.provider_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._gateway.capabilities

    @property
    def requests(self) -> tuple[ModelRequest, ...]:
        return tuple(getattr(self._gateway, "requests", ()))

    @property
    def probe_calls(self) -> int:
        return self._probe_calls

    def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        return self._gateway.stream_control(request)

    async def infer(self, request: ModelRequest) -> ModelResponse:
        if request.stream:
            self._recorder.record(
                model_call_id=request.model_call_id,
                payload=None,
                request_sha256=None,
                status=STREAM_UNSUPPORTED,
            )
            return await self._gateway.infer(request)
        self._probe_calls += 1
        recorded_before = len(self._recorder)
        token = _ACTIVE_MODEL_CALL_ID.set(request.model_call_id)
        try:
            await self._probe_gateway.infer(request)
        except Exception as error:  # noqa: BLE001 - capture is best-effort diagnostics
            if len(self._recorder) == recorded_before:
                self._recorder.record(
                    model_call_id=request.model_call_id,
                    payload=None,
                    request_sha256=None,
                    status=PROBE_FAILED,
                    error=str(error),
                )
        finally:
            _ACTIVE_MODEL_CALL_ID.reset(token)
        return await self._gateway.infer(request)

    async def aclose(self) -> None:
        await self._client.aclose()

    def _handle_probe(self, request: httpx.Request) -> httpx.Response:
        model_call_id = _ACTIVE_MODEL_CALL_ID.get()
        if model_call_id is None:
            raise RuntimeError("probe transport invoked without an active model call")
        payload = json.loads(request.content)
        if not isinstance(payload, Mapping):
            raise ValueError("probe payload must be a JSON object")
        normalized = normalize_wire_payload(payload)
        if not isinstance(normalized, Mapping):
            raise ValueError("normalised probe payload must be a JSON object")
        self._recorder.record(
            model_call_id=model_call_id,
            payload=normalized,
            request_sha256=wire_payload_sha256(normalized),
            status=CAPTURED,
        )
        return httpx.Response(200, json=_PROBE_RESPONSE)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._gateway, name)


__all__ = [
    "CAPTURED",
    "PROBE_FAILED",
    "STREAM_UNSUPPORTED",
    "WireProbeGateway",
    "WireProbeRecorder",
    "normalize_wire_payload",
    "probe_feature_profile",
    "wire_payload_sha256",
]
