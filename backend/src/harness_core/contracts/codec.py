"""JSON-safe 编解码、schema 版本与载荷上限。

Batch01 实现约定（见 ``CONTRACTS.md`` 附录 A）：

- ``schema_version`` 形如 ``major.minor``；未知**主版本**拒绝，未知次版本接受。
- 持久化/跨进程对象必须 JSON-safe：禁止 NaN/Infinity、非字符串键、bytes、
  任意自定义对象以及超深嵌套。
- 契约对象使用冻结 dataclass；任意 JSON payload 使用深层冻结的 Mapping。
- 载荷上限是安全边界，不是性能提示；超限必须显式拒绝。
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from enum import Enum
from hashlib import sha256
from types import MappingProxyType
from typing import Any, cast

CURRENT_SCHEMA_VERSION = "1.0"
SUPPORTED_SCHEMA_MAJOR = 1
MAX_NESTING_DEPTH = 32

#: 通用单对象载荷上限（canonical JSON UTF-8 字节）。
MAX_PAYLOAD_BYTES = 262_144
#: 模型提议的工具参数上限；执行器在 Batch02 会再按 capability 收紧。
MAX_TOOL_ARGUMENT_BYTES = 65_536
#: 工具输出上限。
MAX_TOOL_OUTPUT_BYTES = 262_144
#: 公开事件单个 payload 上限。
MAX_EVENT_PAYLOAD_BYTES = 32_768
#: 单条 Memory 内容上限。
MAX_MEMORY_CONTENT_BYTES = 16_384

#: canonical JSON 算法版本；Batch06 的审批摘要若变更必须新增版本。
CANONICAL_JSON_VERSION = "canonical-json-v1"
DIGEST_ALGORITHM = "sha256"

_SCHEMA_VERSION_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

JsonScalar = str | int | float | bool | None
JsonValue = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject = dict[str, JsonValue]


class ContractError(ValueError):
    """契约层错误基类；调用方不得把其静默降级为成功。"""


class ContractValidationError(ContractError):
    """字段缺失、类型错误或语义不变量被破坏。"""


class SchemaVersionError(ContractError):
    """schema_version 格式非法或主版本不受支持。"""


class InvalidJsonValueError(ContractError):
    """值不是 JSON-safe。"""


class PayloadTooLargeError(ContractError):
    """canonical payload 超过声明上限。"""


def require_str(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ContractValidationError(f"{label} must be a string")
    return value


def require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractValidationError(f"{label} must be a non-empty string")
    return value


def require_optional_str(value: Any, label: str) -> str | None:
    if value is None:
        return None
    return require_str(value, label)


def require_int(
    value: Any,
    label: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractValidationError(f"{label} must be an integer")
    if minimum is not None and value < minimum:
        raise ContractValidationError(f"{label} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ContractValidationError(f"{label} must be <= {maximum}")
    return value


def require_optional_int(
    value: Any,
    label: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int | None:
    if value is None:
        return None
    return require_int(value, label, minimum=minimum, maximum=maximum)


def require_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ContractValidationError(f"{label} must be a boolean")
    return value


def require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ContractValidationError(f"{label} must be a mapping")
    return value


def require_sequence(value: Any, label: str) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise ContractValidationError(f"{label} must be a list or tuple")
    return tuple(value)


def reject_unknown_fields(data: Mapping[str, Any], allowed: Iterable[str]) -> None:
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        raise ContractValidationError(f"unknown fields: {', '.join(unknown)}")


def parse_schema_version(version: Any) -> tuple[int, int]:
    if not isinstance(version, str):
        raise SchemaVersionError("schema_version must be a string")
    match = _SCHEMA_VERSION_RE.match(version)
    if match is None:
        raise SchemaVersionError(f"invalid schema_version: {version!r}")
    return int(match.group(1)), int(match.group(2))


def require_supported_version(version: Any) -> str:
    major, _minor = parse_schema_version(version)
    if major != SUPPORTED_SCHEMA_MAJOR:
        raise SchemaVersionError(
            f"unsupported schema major version {major}; supported major is {SUPPORTED_SCHEMA_MAJOR}"
        )
    return cast(str, version)


def validate_digest(value: Any, label: str) -> str:
    text = require_str(value, label)
    if not _DIGEST_RE.match(text):
        raise ContractValidationError(f"{label} must be 'sha256:<64 hex chars>'")
    return text


def parse_utc(value: Any, label: str = "timestamp") -> datetime:
    text = require_non_empty_str(value, label)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractValidationError(f"{label} must be ISO-8601: {text!r}") from exc
    if parsed.tzinfo is None:
        raise ContractValidationError(f"{label} must include a UTC offset")
    return parsed.astimezone(UTC)


def validate_utc_timestamp(value: Any, label: str = "timestamp") -> str:
    parse_utc(value, label)
    return cast(str, value)


def format_utc(value: datetime) -> str:
    if value.tzinfo is None:
        raise ContractValidationError("datetime must be timezone-aware")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def utc_now() -> str:
    return format_utc(datetime.now(UTC))


def ensure_json_safe(
    value: Any,
    *,
    label: str = "payload",
    max_depth: int = MAX_NESTING_DEPTH,
) -> None:
    """拒绝任何无法稳定 JSON 往返或可能消耗异常资源的值。"""

    def walk(node: Any, depth: int) -> None:
        if depth > max_depth:
            raise InvalidJsonValueError(f"{label} exceeds max nesting depth {max_depth}")
        if node is None or isinstance(node, (str, bool, int)):
            return
        if isinstance(node, float):
            if not math.isfinite(node):
                raise InvalidJsonValueError(f"{label} contains a non-finite float")
            return
        if isinstance(node, Mapping):
            for key, item in node.items():
                if not isinstance(key, str):
                    raise InvalidJsonValueError(f"{label} contains a non-string mapping key")
                walk(item, depth + 1)
            return
        if isinstance(node, (list, tuple)):
            for item in node:
                walk(item, depth + 1)
            return
        raise InvalidJsonValueError(
            f"{label} contains non-JSON value of type {type(node).__name__}"
        )

    walk(value, 0)


def _freeze(node: Any) -> Any:
    if isinstance(node, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in node.items()})
    if isinstance(node, (list, tuple)):
        return tuple(_freeze(item) for item in node)
    return node


def deep_freeze(value: Any, *, label: str = "payload") -> Any:
    ensure_json_safe(value, label=label)
    return _freeze(value)


def freeze_json_object(value: Any, *, label: str) -> Mapping[str, JsonValue]:
    if not isinstance(value, Mapping):
        raise ContractValidationError(f"{label} must be a mapping")
    return cast("Mapping[str, JsonValue]", deep_freeze(value, label=label))


def to_jsonable(value: Any) -> JsonValue:
    """把冻结/契约值转换为 json.dumps 可稳定处理的结构。"""
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [to_jsonable(item) for item in sorted(value, key=str)]
    if isinstance(value, Enum):
        return to_jsonable(value.value)
    if isinstance(value, datetime):
        return format_utc(value)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidJsonValueError("payload contains a non-finite float")
        return value
    raise InvalidJsonValueError(f"payload contains non-JSON type {type(value).__name__}")


def canonical_json_bytes(value: Any) -> bytes:
    ensure_json_safe(value)
    return json.dumps(
        to_jsonable(value),
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")


def digest_json(value: Any) -> str:
    """稳定摘要；算法与 canonical JSON 版本在 Batch06 审批契约中正式固化。"""
    return f"{DIGEST_ALGORITHM}:{sha256(canonical_json_bytes(value)).hexdigest()}"


def payload_size(value: Any) -> int:
    return len(canonical_json_bytes(value))


def check_payload_limit(value: Any, *, limit: int, label: str) -> None:
    size = payload_size(value)
    if size > limit:
        raise PayloadTooLargeError(f"{label} is {size} bytes; limit is {limit}")
