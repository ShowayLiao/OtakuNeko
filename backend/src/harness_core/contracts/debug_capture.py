"""Opt-in Debug Payload Capture contract (P8).

Capture is explicitly enabled per Run by its creator and stores bounded,
redacted protocol payloads for authorized diagnostics only. Captured facts never
carry raw reasoning, credentials or provider secrets; the default SSE/Event/Trace
surfaces stay unchanged.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, cast

from harness_core.contracts.codec import (
    ContractValidationError,
    freeze_json_object,
    require_mapping,
    require_non_empty_str,
    require_supported_version,
    to_jsonable,
    validate_utc_timestamp,
)

CURRENT_SCHEMA_VERSION = "1.0"
# Local diagnostic capture keeps up to 256 KiB per payload so long model requests
# stay readable; the store's byte budget still bounds total in-process memory.
_MAX_PAYLOAD_BYTES = 262_144
_REDACTED = "[redacted]"
_SENSITIVE_KEY_MARKERS = frozenset(
    {
        "apikey",
        "api_key",
        "authorization",
        "cookie",
        "credential",
        "password",
        "reasoning",
        "secret",
        "token",
    }
)
_SECRET_VALUE = re.compile(r"(sk-[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._-]{8,})")


class DebugCaptureKind(StrEnum):
    MODEL_REQUEST = "model_request"
    MODEL_RESPONSE = "model_response"
    CONTEXT_CONTRIBUTION = "context_contribution"
    TOOL_DISPATCH = "tool_dispatch"
    TOOL_SETTLEMENT = "tool_settlement"


class DebugCaptureStatus(StrEnum):
    OK = "ok"
    REDACTED = "redacted"
    TRUNCATED = "truncated"


def _redact_text(value: str) -> tuple[str, bool]:
    if _SECRET_VALUE.search(value):
        return _REDACTED, True
    return value, False


def _redact_value(value: Any) -> tuple[Any, bool]:
    if isinstance(value, Mapping):
        redacted = False
        items: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            if any(marker in name.lower() for marker in _SENSITIVE_KEY_MARKERS):
                items[name] = _REDACTED
                redacted = True
                continue
            cleaned, changed = _redact_value(item)
            items[name] = cleaned
            redacted = redacted or changed
        return items, redacted
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, (list, tuple)):
        redacted = False
        cleaned_items: list[Any] = []
        for item in value:
            cleaned, changed = _redact_value(item)
            cleaned_items.append(cleaned)
            redacted = redacted or changed
        return cleaned_items, redacted
    if isinstance(value, (bool, int, float)) or value is None:
        return value, False
    return _redact_value(str(value))


def redact_capture_payload(payload: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    """Return a JSON-safe payload with reasoning/credential material removed."""

    raw = require_mapping(payload, "payload")
    cleaned, redacted = _redact_value(dict(raw))
    jsonable = to_jsonable(cleaned)
    if not isinstance(jsonable, dict):
        return {"value": jsonable}, redacted
    return jsonable, redacted


_TRIM_MARK = "…"
_TRIM_LADDER: tuple[tuple[int, int], ...] = (
    (8_000, 200),
    (2_000, 48),
    (800, 24),
    (300, 12),
    (120, 6),
)


def _json_bytes(payload: Any) -> int:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return len(encoded.encode("utf-8"))


def _trim_value(value: Any, *, max_chars: int, max_items: int) -> Any:
    if isinstance(value, Mapping):
        items = [(str(key), item) for key, item in value.items()]
        if len(items) > max_items:
            omitted = len(items) - (max_items - 1)
            items = items[: max_items - 1]
            trimmed_items: dict[str, Any] = {
                name: _trim_value(item, max_chars=max_chars, max_items=max_items)
                for name, item in items
            }
            trimmed_items["_omitted_keys"] = omitted
            return trimmed_items
        return {
            name: _trim_value(item, max_chars=max_chars, max_items=max_items)
            for name, item in items
        }
    if isinstance(value, str):
        if len(value) <= max_chars:
            return value
        return value[:max_chars] + _TRIM_MARK
    if isinstance(value, (list, tuple)):
        values = list(value)
        if len(values) > max_items:
            head_size = max(1, max_items // 4)
            tail_size = max_items - head_size
            head = [
                _trim_value(item, max_chars=max_chars, max_items=max_items)
                for item in values[:head_size]
            ]
            tail = [
                _trim_value(item, max_chars=max_chars, max_items=max_items)
                for item in values[-tail_size:]
            ]
            head.append({"_omitted_items": len(values) - max_items})
            return head + tail
        return [_trim_value(item, max_chars=max_chars, max_items=max_items) for item in values]
    return value


def _truncate(payload: dict[str, Any], *, max_bytes: int) -> tuple[dict[str, Any], bool]:
    """Keep a size-bounded structural prefix instead of collapsing to key names.

    Diagnostics need the beginning of long messages, not just "these keys existed".
    The ladder progressively shortens strings and caps list/dict sizes; only when
    even the smallest shape exceeds the byte budget do we fall back to keys-only.
    """

    if _json_bytes(payload) <= max_bytes:
        return payload, False
    for max_chars, max_items in _TRIM_LADDER:
        trimmed = _trim_value(payload, max_chars=max_chars, max_items=max_items)
        if not isinstance(trimmed, dict):
            trimmed = {"value": trimmed}
        candidate: dict[str, Any] = {**trimmed, "_capture_truncated": True}
        if _json_bytes(candidate) <= max_bytes:
            return candidate, True
    return {"truncated": True, "keys": sorted(payload)}, True


@dataclass(frozen=True, slots=True, kw_only=True)
class DebugCaptureFact:
    capture_id: str
    run_id: str
    tenant_id: str
    principal_id: str
    kind: DebugCaptureKind
    occurred_at: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    status: DebugCaptureStatus = DebugCaptureStatus.OK
    model_call_id: str | None = None
    invocation_id: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("capture_id", "run_id", "tenant_id", "principal_id"):
            require_non_empty_str(getattr(self, name), name)
        if not isinstance(self.kind, DebugCaptureKind):
            raise ContractValidationError("kind must be a DebugCaptureKind")
        if not isinstance(self.status, DebugCaptureStatus):
            raise ContractValidationError("status must be a DebugCaptureStatus")
        validate_utc_timestamp(self.occurred_at, "occurred_at")
        if self.model_call_id is not None:
            require_non_empty_str(self.model_call_id, "model_call_id")
        if self.invocation_id is not None:
            require_non_empty_str(self.invocation_id, "invocation_id")
        object.__setattr__(self, "payload", freeze_json_object(self.payload, label="payload"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "capture_id": self.capture_id,
            "run_id": self.run_id,
            "tenant_id": self.tenant_id,
            "principal_id": self.principal_id,
            "kind": self.kind.value,
            "status": self.status.value,
            "occurred_at": self.occurred_at,
            "payload": to_jsonable(self.payload),
            "model_call_id": self.model_call_id,
            "invocation_id": self.invocation_id,
        }

    @classmethod
    def from_dict(cls, data: Any) -> DebugCaptureFact:
        raw = require_mapping(data, "debug_capture")
        return cls(
            schema_version=raw.get("schema_version", CURRENT_SCHEMA_VERSION),
            capture_id=cast(str, raw.get("capture_id")),
            run_id=cast(str, raw.get("run_id")),
            tenant_id=cast(str, raw.get("tenant_id")),
            principal_id=cast(str, raw.get("principal_id")),
            kind=DebugCaptureKind(cast(str, raw.get("kind"))),
            status=DebugCaptureStatus(raw.get("status", DebugCaptureStatus.OK)),
            occurred_at=cast(str, raw.get("occurred_at")),
            payload=require_mapping(raw.get("payload", {}), "payload"),
            model_call_id=cast("str | None", raw.get("model_call_id")),
            invocation_id=cast("str | None", raw.get("invocation_id")),
        )


def create_debug_capture_fact(
    *,
    capture_id: str,
    run_id: str,
    tenant_id: str,
    principal_id: str,
    kind: DebugCaptureKind,
    occurred_at: str,
    payload: Mapping[str, Any],
    model_call_id: str | None = None,
    invocation_id: str | None = None,
    max_bytes: int = _MAX_PAYLOAD_BYTES,
) -> DebugCaptureFact:
    """Build one redacted, size-bounded capture fact."""

    cleaned, redacted = redact_capture_payload(payload)
    cleaned, truncated = _truncate(cleaned, max_bytes=max_bytes)
    status = DebugCaptureStatus.OK
    if redacted:
        status = DebugCaptureStatus.REDACTED
    if truncated:
        status = DebugCaptureStatus.TRUNCATED
    return DebugCaptureFact(
        capture_id=capture_id,
        run_id=run_id,
        tenant_id=tenant_id,
        principal_id=principal_id,
        kind=kind,
        occurred_at=occurred_at,
        payload=cleaned,
        status=status,
        model_call_id=model_call_id,
        invocation_id=invocation_id,
    )


__all__ = [
    "DebugCaptureFact",
    "DebugCaptureKind",
    "DebugCaptureStatus",
    "create_debug_capture_fact",
    "redact_capture_payload",
]
