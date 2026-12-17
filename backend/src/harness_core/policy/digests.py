"""Strict, versioned JSON normalization and digests for approval bindings."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from hashlib import sha256
from types import MappingProxyType
from typing import Any, cast

from harness_core.contracts.approval import APPROVAL_DIGEST_VERSION
from harness_core.tools.validation import ToolArgumentException, validate_arguments

_JSON_MAPPING_TYPES: tuple[type[Any], ...] = (dict, type(MappingProxyType({})))


class ApprovalDigestError(ValueError):
    """Approval arguments are not representable by the versioned JSON format."""


def _json_value(value: Any, *, path: str = "$") -> Any:
    if value is None or type(value) in {str, bool, int}:
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ApprovalDigestError(f"non-finite number at {path}")
        return value
    if type(value) in _JSON_MAPPING_TYPES:
        result: dict[str, Any] = {}
        for key, item in value.items():
            if type(key) is not str:
                raise ApprovalDigestError(f"non-string object key at {path}")
            result[key] = _json_value(item, path=f"{path}.{key}")
        return result
    if type(value) in {list, tuple}:
        return [_json_value(item, path=f"{path}[{index}]") for index, item in enumerate(value)]
    raise ApprovalDigestError(f"unsupported JSON value at {path}")


def canonical_approval_json(value: Any) -> bytes:
    """Encode JSON using sorted Unicode keys, compact separators, and finite numbers only."""

    normalized = _json_value(value)
    try:
        return json.dumps(
            normalized,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8", errors="strict")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise ApprovalDigestError("value cannot be encoded as approval JSON") from exc


def approval_digest(value: Any) -> str:
    return f"{APPROVAL_DIGEST_VERSION}:sha256:{sha256(canonical_approval_json(value)).hexdigest()}"


def resource_digest(arguments: Mapping[str, Any]) -> str:
    """Bind conventional top-level resource reference fields from the fixed arguments."""

    normalized = _json_value(arguments)
    if not isinstance(normalized, dict):
        raise ApprovalDigestError("tool arguments must be a JSON object")
    resource_fields = {
        key: value
        for key, value in normalized.items()
        if key in {"resource_id", "resource_ids", "resource_ref", "resource_refs"}
    }
    return approval_digest(resource_fields)


def parse_approval_json(raw: str | bytes) -> Any:
    """Parse strict JSON and reject duplicate keys and non-standard numeric constants."""

    def object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ApprovalDigestError("duplicate JSON object key")
            result[key] = value
        return result

    def reject_constant(_: str) -> None:
        raise ApprovalDigestError("non-standard JSON numeric constant")

    try:
        value = json.loads(
            raw,
            object_pairs_hook=object_without_duplicates,
            parse_constant=reject_constant,
        )
    except ApprovalDigestError:
        raise
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
        raise ApprovalDigestError("invalid approval JSON") from exc
    _json_value(value)
    return value


def normalize_arguments(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Apply JSON Schema defaults to a copy, then validate the exact bound parameters."""

    try:
        normalized = _add_defaults(schema, arguments)
        if not isinstance(normalized, dict):
            raise ApprovalDigestError("tool arguments must be a JSON object")
        validate_arguments(schema, normalized)
        _json_value(normalized)
        return cast(dict[str, Any], normalized)
    except (ToolArgumentException, ApprovalDigestError) as exc:
        raise ApprovalDigestError("tool arguments cannot be normalized for approval") from exc


def _add_defaults(schema: Mapping[str, Any], value: Any) -> Any:
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(value, Mapping):
            return value
        properties = schema.get("properties", {})
        if not isinstance(properties, Mapping):
            raise ApprovalDigestError("object schema properties must be a mapping")
        result = {key: _json_value(item, path=f"$.{key}") for key, item in value.items()}
        for key, child_schema in properties.items():
            if (
                key not in result
                and isinstance(child_schema, Mapping)
                and "default" in child_schema
            ):
                result[key] = _json_value(child_schema["default"], path=f"$.{key}")
            if key in result and isinstance(child_schema, Mapping):
                result[key] = _add_defaults(child_schema, result[key])
        return result
    if expected == "array" and isinstance(value, (list, tuple)):
        child_schema = schema.get("items")
        if isinstance(child_schema, Mapping):
            return [_add_defaults(child_schema, item) for item in value]
        return _json_value(value)
    return _json_value(value)


__all__ = [
    "APPROVAL_DIGEST_VERSION",
    "ApprovalDigestError",
    "approval_digest",
    "canonical_approval_json",
    "normalize_arguments",
    "parse_approval_json",
    "resource_digest",
]
