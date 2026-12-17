"""Recording and replay gateways for the context benchmark.

Two modes are supported by the P2 plan:

* **recording** - wrap the *real* model gateway used in production (a live
  adapter during a paid run, or the scripted offline model during Offline mode)
  and persist the production-built ``ModelRequest`` digest together with the
  normalized ``ModelResponse``.  The wrapper is a transparent
  ``ModelGateway``: the Runtime still builds the request through the production
  Context Engine and consumes the response through the production path.
* **replay** - feed the recorded responses back into a Runtime that builds a
  *fresh* production request.  Matching is by the normalized request digest, so
  the replay run proves that request construction is reproducible (see C01) and
  reports the measured usage from the adapter evidence while marking Journal
  usage as simulated.

The files are append-only JSON Lines; each line is self-describing and carries
the provider capabilities so replay needs no live dependency.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from benchmark.datasets import canonical_json
from benchmark.reporting.call_records import (
    normalized_request_payload,
    request_fingerprints,
)
from harness_adapters.fakes.models import fake_model_capabilities
from harness_core.contracts.models import (
    ModelRequest,
    ModelRequestEvidence,
    ModelResponse,
    ProviderCapabilities,
)
from harness_core.ports.models import ModelCapabilityError

REPLAY_RECORD_SCHEMA_VERSION = "replay-record/1.0"


def _jsonable(value: Any) -> Any:
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        return _jsonable(to_dict())
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


class ReplayRecord:
    """One recorded model exchange."""

    __slots__ = (
        "sequence",
        "request_sha256",
        "provider_id",
        "model_id",
        "capabilities",
        "request",
        "response",
        "evidence",
    )

    def __init__(
        self,
        *,
        sequence: int,
        request_sha256: str,
        provider_id: str | None,
        model_id: str | None,
        capabilities: Mapping[str, Any] | None,
        request: Mapping[str, Any],
        response: Mapping[str, Any],
        evidence: Mapping[str, Any] | None = None,
    ) -> None:
        self.sequence = sequence
        self.request_sha256 = request_sha256
        self.provider_id = provider_id
        self.model_id = model_id
        self.capabilities = capabilities
        self.request = request
        self.response = response
        self.evidence = evidence

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": REPLAY_RECORD_SCHEMA_VERSION,
            "sequence": self.sequence,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "capabilities": dict(self.capabilities) if self.capabilities else None,
            "request_sha256": self.request_sha256,
            "request": dict(self.request),
            "response": dict(self.response),
            "evidence": dict(self.evidence) if self.evidence else None,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ReplayRecord:
        if not isinstance(data, Mapping):
            raise ValueError("replay record must be an object")
        schema_version = data.get("schema_version", REPLAY_RECORD_SCHEMA_VERSION)
        if schema_version != REPLAY_RECORD_SCHEMA_VERSION:
            raise ValueError(f"unsupported replay record schema: {schema_version}")
        request = data.get("request")
        response = data.get("response")
        if not isinstance(request, Mapping) or not isinstance(response, Mapping):
            raise ValueError("replay record requires request and response objects")
        capabilities = data.get("capabilities")
        evidence = data.get("evidence")
        return cls(
            sequence=int(data.get("sequence", 0)),
            request_sha256=str(data["request_sha256"]),
            provider_id=data.get("provider_id"),
            model_id=data.get("model_id"),
            capabilities=dict(capabilities) if isinstance(capabilities, Mapping) else None,
            request=dict(request),
            response=dict(response),
            evidence=dict(evidence) if isinstance(evidence, Mapping) else None,
        )


class ReplayStore:
    """Ordered collection of replay records with FIFO digest matching."""

    def __init__(self, records: Sequence[ReplayRecord] = ()) -> None:
        self._records: list[ReplayRecord] = list(records)
        self._used: set[int] = set()

    @property
    def records(self) -> tuple[ReplayRecord, ...]:
        return tuple(self._records)

    def __len__(self) -> int:
        return len(self._records)

    def record_response(self, request: Any, response: Any, *, sequence: int) -> ReplayRecord:
        provider_id = getattr(response, "provider_id", None)
        model_id = getattr(response, "model_id", None)
        fingerprints = request_fingerprints(request, provider_id=provider_id, model_id=model_id)
        evidence = getattr(response, "request_evidence", None)
        record = ReplayRecord(
            sequence=sequence,
            request_sha256=fingerprints["request_sha256"],
            provider_id=provider_id,
            model_id=model_id,
            capabilities=None,
            request=normalized_request_payload(request, provider_id=provider_id, model_id=model_id),
            response=_response_payload(response),
            evidence=evidence.to_dict() if evidence is not None else None,
        )
        self._records.append(record)
        return record

    def identity(self) -> tuple[str | None, str | None]:
        for record in self._records:
            if record.provider_id or record.model_id:
                return record.provider_id, record.model_id
        return None, None

    def consume(self, request_sha256: str) -> ReplayRecord | None:
        for index, record in enumerate(self._records):
            if index in self._used:
                continue
            if record.request_sha256 == request_sha256:
                self._used.add(index)
                return record
        return None

    def write_jsonl(self, path: Path) -> None:
        with path.open("w", encoding="utf-8") as handle:
            for record in self._records:
                record.capabilities = _jsonable(record.capabilities)
                handle.write(canonical_json(record.to_dict()))
                handle.write("\n")

    @classmethod
    def from_jsonl(cls, path: Path) -> ReplayStore:
        records: list[ReplayRecord] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            records.append(ReplayRecord.from_dict(json.loads(line)))
        return cls(records)

    def update_identity(self, provider_id: str, model_id: str, capabilities: Any) -> None:
        for record in self._records:
            if record.capabilities is None:
                record.capabilities = _jsonable(capabilities)
                break


def _response_payload(response: Any) -> dict[str, Any]:
    to_dict = getattr(response, "to_dict", None)
    if not callable(to_dict):
        raise TypeError(f"model response is not serializable: {type(response).__name__}")
    return cast(dict[str, Any], _jsonable(to_dict()))


class RecordingModelGateway:
    """Transparent ``ModelGateway`` wrapper that records every inference."""

    def __init__(self, gateway: Any, store: ReplayStore) -> None:
        self._gateway = gateway
        self._store = store
        # Recording relies on the non-streaming ``infer`` path so the Runtime
        # settles the response through the same code path replay uses; streaming
        # would need recorded deltas the benchmark does not persist.
        self._capabilities = _with_stream_disabled(gateway.capabilities)

    @property
    def provider_id(self) -> str:
        return cast(str, self._gateway.provider_id)

    @property
    def capabilities(self) -> Any:
        return self._capabilities

    @property
    def requests(self) -> list[Any]:
        return getattr(self._gateway, "requests", [])

    async def infer(self, request: Any) -> Any:
        response = await self._gateway.infer(request)
        self._store.record_response(request, response, sequence=len(self._store))
        return response

    def stream_control(self, request: Any) -> AsyncIterator[Any]:
        return cast(AsyncIterator[Any], self._gateway.stream_control(request))

    def stream(self, request: Any) -> AsyncIterator[Any]:
        return cast(AsyncIterator[Any], self._gateway.stream(request))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._gateway, name)


class ReplayModelGateway:
    """``ModelGateway`` that serves recorded responses by request digest."""

    def __init__(
        self,
        store: ReplayStore,
        *,
        capabilities: ProviderCapabilities | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
    ) -> None:
        if len(store) == 0:
            raise ValueError("replay store is empty")
        identity_provider, identity_model = store.identity()
        self._store = store
        self._requests: list[ModelRequest] = []
        self._provider_id = provider_id or identity_provider or "benchmark.replay"
        self._model_id = model_id or identity_model or "replay-v1"
        if capabilities is not None:
            self._capabilities = capabilities
        else:
            self._capabilities = fake_model_capabilities()
        # Replay only feeds recorded responses through ``infer``; streaming
        # would require recorded stream deltas that the benchmark does not
        # capture, so the capability is reported as unsupported.
        object.__setattr__(
            self,
            "_capabilities",
            _with_stream_disabled(self._capabilities),
        )

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    @property
    def requests(self) -> list[ModelRequest]:
        return list(self._requests)

    async def infer(self, request: Any) -> ModelResponse:
        self._requests.append(request)
        fingerprints = request_fingerprints(
            request, provider_id=self._provider_id, model_id=self._model_id
        )
        record = self._store.consume(fingerprints["request_sha256"])
        if record is None:
            raise ModelCapabilityError(
                f"replay record not found for request digest {fingerprints['request_sha256'][:16]}"
            )
        response = ModelResponse.from_dict(record.response)
        # The recorded response keeps the model_call_id of the recording run;
        # the fresh production request has its own call identity, and the
        # Runtime rejects a response whose id does not match the in-flight call.
        response = replace(
            response,
            model_call_id=request.model_call_id,
            provider_id=self._provider_id,
            model_id=self._model_id,
        )
        if record.evidence is not None:
            response = replace(
                response,
                request_evidence=ModelRequestEvidence.from_dict(record.evidence),
            )
        return response

    def stream_control(self, request: Any) -> AsyncIterator[Any]:
        async def _unsupported() -> AsyncIterator[Any]:
            if TYPE_CHECKING:
                yield None
            raise ModelCapabilityError("replay gateway does not support stream control")

        return _unsupported()

    def stream(self, request: Any) -> AsyncIterator[Any]:
        async def _unsupported() -> AsyncIterator[Any]:
            if TYPE_CHECKING:
                yield None
            raise ModelCapabilityError("replay gateway does not support streaming")

        return _unsupported()


def _with_stream_disabled(capabilities: ProviderCapabilities) -> ProviderCapabilities:
    payload = capabilities.to_dict()
    payload["supports_stream"] = False
    try:
        return ProviderCapabilities.from_dict(payload)
    except Exception:  # pragma: no cover - fake capabilities always round-trip
        return capabilities


__all__ = [
    "REPLAY_RECORD_SCHEMA_VERSION",
    "RecordingModelGateway",
    "ReplayModelGateway",
    "ReplayRecord",
    "ReplayStore",
]
