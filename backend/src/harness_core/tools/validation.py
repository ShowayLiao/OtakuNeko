"""最小 JSON Schema 校验子集；错误只暴露安全的 reason code。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_ANNOTATION_KEYWORDS = frozenset({"title", "description", "default", "examples"})
_TYPE_KEYWORDS = {
    "object": frozenset({"properties", "required", "additionalProperties"}),
    "string": frozenset({"minLength", "maxLength"}),
    "integer": frozenset({"minimum", "maximum"}),
    "number": frozenset({"minimum", "maximum"}),
    "array": frozenset({"items"}),
    "boolean": frozenset(),
    "null": frozenset(),
}


class ToolArgumentException(ValueError):
    """参数不符合能力声明的 schema。"""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def validate_arguments(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> None:
    _validate_schema(schema)
    _validate(schema, arguments)


def _validate_schema(schema: Mapping[str, Any]) -> None:
    expected = schema.get("type")
    if expected is not None and not isinstance(expected, str):
        raise ToolArgumentException("unsupported_schema")
    supported = _ANNOTATION_KEYWORDS | {"enum"}
    if expected is not None:
        if expected not in _TYPE_KEYWORDS:
            raise ToolArgumentException("unsupported_schema")
        supported |= {"type"} | _TYPE_KEYWORDS[expected]
    if set(schema) - supported:
        raise ToolArgumentException("unsupported_schema")

    enum = schema.get("enum")
    if enum is not None and not isinstance(enum, (list, tuple)):
        raise ToolArgumentException("unsupported_schema")

    if expected == "object":
        properties = schema.get("properties", {})
        if not isinstance(properties, Mapping):
            raise ToolArgumentException("unsupported_schema")
        for child in properties.values():
            if not isinstance(child, Mapping):
                raise ToolArgumentException("unsupported_schema")
            _validate_schema(child)
        required = schema.get("required", ())
        if not isinstance(required, (list, tuple)) or not all(
            isinstance(item, str) for item in required
        ):
            raise ToolArgumentException("unsupported_schema")
        additional = schema.get("additionalProperties", True)
        if isinstance(additional, Mapping):
            _validate_schema(additional)
        elif not isinstance(additional, bool):
            raise ToolArgumentException("unsupported_schema")
    elif expected == "string":
        for bound in (schema.get("minLength"), schema.get("maxLength")):
            if bound is not None and (
                isinstance(bound, bool) or not isinstance(bound, int) or bound < 0
            ):
                raise ToolArgumentException("unsupported_schema")
    elif expected in {"integer", "number"}:
        for bound in (schema.get("minimum"), schema.get("maximum")):
            if bound is not None and (
                isinstance(bound, bool) or not isinstance(bound, (int, float))
            ):
                raise ToolArgumentException("unsupported_schema")
    elif expected == "array" and "items" in schema:
        items = schema["items"]
        if not isinstance(items, Mapping):
            raise ToolArgumentException("unsupported_schema")
        _validate_schema(items)


def _validate(schema: Mapping[str, Any], value: Any) -> None:
    expected = schema.get("type")
    enum = schema.get("enum")
    if isinstance(enum, (list, tuple)) and not any(_json_equal(value, item) for item in enum):
        raise ToolArgumentException("enum_mismatch")
    if expected is None:
        return
    if expected == "object":
        _validate_object(schema, value)
    elif expected == "string":
        _validate_string(schema, value)
    elif expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ToolArgumentException("wrong_type")
        _validate_number(schema, value)
    elif expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ToolArgumentException("wrong_type")
        _validate_number(schema, value)
    elif expected == "boolean":
        if not isinstance(value, bool):
            raise ToolArgumentException("wrong_type")
    elif expected == "array":
        _validate_array(schema, value)
    elif expected == "null":
        if value is not None:
            raise ToolArgumentException("wrong_type")
    else:
        raise ToolArgumentException("unsupported_schema")


def _json_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        return left.keys() == right.keys() and all(
            _json_equal(left[key], right[key]) for key in left
        )
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(
            _json_equal(left_item, right_item)
            for left_item, right_item in zip(left, right, strict=True)
        )
    return type(left) is type(right) and left == right


def _validate_object(schema: Mapping[str, Any], value: Any) -> None:
    if not isinstance(value, Mapping):
        raise ToolArgumentException("wrong_type")
    declared = schema.get("properties", {})
    for name in schema.get("required", ()):
        if name not in value:
            raise ToolArgumentException("missing_required")
    additional = schema.get("additionalProperties", True)
    for key, item in value.items():
        if key in declared:
            _validate(declared[key], item)
        elif additional is False:
            raise ToolArgumentException("unexpected_property")
        elif isinstance(additional, Mapping):
            _validate(additional, item)


def _validate_string(schema: Mapping[str, Any], value: Any) -> None:
    if not isinstance(value, str):
        raise ToolArgumentException("wrong_type")
    minimum = schema.get("minLength")
    maximum = schema.get("maxLength")
    if minimum is not None and len(value) < minimum:
        raise ToolArgumentException("too_short")
    if maximum is not None and len(value) > maximum:
        raise ToolArgumentException("too_long")


def _validate_number(schema: Mapping[str, Any], value: int | float) -> None:
    minimum = schema.get("minimum")
    maximum = schema.get("maximum")
    if minimum is not None and value < minimum:
        raise ToolArgumentException("below_minimum")
    if maximum is not None and value > maximum:
        raise ToolArgumentException("above_maximum")


def _validate_array(schema: Mapping[str, Any], value: Any) -> None:
    if not isinstance(value, (list, tuple)):
        raise ToolArgumentException("wrong_type")
    items = schema.get("items")
    if isinstance(items, Mapping):
        for item in value:
            _validate(items, item)


__all__ = ["ToolArgumentException", "validate_arguments"]
