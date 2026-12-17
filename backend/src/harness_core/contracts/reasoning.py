"""Provider 无关的 Reasoning / Thinking Mode 契约。

四类数据必须分离，本模块只承载其中两类，并且都不允许把厂商字段
（例如 ``reasoning_content``）提升为通用字段：

1. 模型最终输出：``models.FinalAnswer``；
2. 工具调用：``models.ToolProposal`` / ToolInvocation；
3. Provider 私有续接状态：``ProviderContinuation``（不透明、可持久化）；
4. 面向用户的公开推理摘要：本批不支持（能力位保留）。

``ProviderContinuation.payload`` 是 Adapter 私有协议数据，Core 只把它当作
不透明 JSON 保存/传递；它不得进入公共事件、SSE、checkpoint、Trace 或日志。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .codec import (
    CURRENT_SCHEMA_VERSION,
    ContractValidationError,
    check_payload_limit,
    digest_json,
    freeze_json_object,
    reject_unknown_fields,
    require_bool,
    require_mapping,
    require_non_empty_str,
    require_sequence,
    require_supported_version,
    to_jsonable,
    validate_digest,
)

REASONING_MODES: frozenset[str] = frozenset({"auto", "enabled", "disabled"})
#: Provider 续接 payload 上限（canonical JSON UTF-8）。它不是 loop fact 上限的替代品。
CONTINUATION_MAX_BYTES = 128 * 1024
REASONING_EFFORT_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


class ReasoningMode(StrEnum):
    AUTO = "auto"
    ENABLED = "enabled"
    DISABLED = "disabled"


class ReasoningSelection(StrEnum):
    """用户可选的思考强度档位；与 Provider 名称无关。

    ``auto`` 表示沿用模型/Provider 默认行为，``off`` 表示明确关闭思考。
    Adapter 只负责把已经校验过的档位映射成 Provider 参数。
    """

    OFF = "off"
    AUTO = "auto"
    LOW = "low"
    HIGH = "high"
    MAX = "max"

    def to_config(self) -> ReasoningConfig:
        if self is ReasoningSelection.OFF:
            return ReasoningConfig(mode=ReasoningMode.DISABLED)
        if self is ReasoningSelection.AUTO:
            return ReasoningConfig(mode=ReasoningMode.AUTO)
        return ReasoningConfig(mode=ReasoningMode.ENABLED, effort=self.value)


#: 展示与校验使用的固定顺序；“auto” 始终可用。
REASONING_SELECTIONS: tuple[ReasoningSelection, ...] = (
    ReasoningSelection.OFF,
    ReasoningSelection.AUTO,
    ReasoningSelection.LOW,
    ReasoningSelection.HIGH,
    ReasoningSelection.MAX,
)


class ReasoningSelectionInvalid(ContractValidationError):
    """请求携带了非法的思考强度档位。"""

    code = "reasoning_invalid"


class ReasoningSelectionUnsupported(ContractValidationError):
    """目标模型不支持请求的思考强度档位。"""

    code = "reasoning_unsupported"


def parse_reasoning_selection(value: Any) -> ReasoningSelection | None:
    if value is None:
        return None
    if isinstance(value, ReasoningSelection):
        return value
    if not isinstance(value, str):
        raise ReasoningSelectionInvalid("reasoning must be a string selection")
    try:
        return ReasoningSelection(value)
    except ValueError:
        raise ReasoningSelectionInvalid(f"{value!r} is not a valid reasoning selection") from None


def selection_supported(
    selection: ReasoningSelection,
    capabilities: ReasoningCapabilities,
) -> bool:
    """Return whether the model can honour this exact level (no silent fallback)."""

    if selection is ReasoningSelection.AUTO:
        return True
    if selection is ReasoningSelection.OFF:
        # A model without thinking can always honour "off" (it is a no-op).
        return not capabilities.supported or ReasoningMode.DISABLED in capabilities.supported_modes
    if (
        not capabilities.supported
        or ReasoningMode.ENABLED not in capabilities.supported_modes
        or not capabilities.supports_effort
    ):
        return False
    return selection.value in capabilities.supported_efforts


def available_selections(
    capabilities: ReasoningCapabilities,
) -> tuple[ReasoningSelection, ...]:
    """User-facing levels for a model, in canonical order."""

    if not capabilities.supported:
        return (ReasoningSelection.AUTO,)
    return tuple(
        selection
        for selection in REASONING_SELECTIONS
        if selection_supported(selection, capabilities)
    )


def _validate_effort(value: Any, label: str) -> str:
    if not isinstance(value, str) or REASONING_EFFORT_PATTERN.fullmatch(value) is None:
        raise ContractValidationError(f"{label} must be a safe lowercase effort token")
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class ReasoningConfig:
    """调用方对思考模式的 provider 无关意图；Adapter 负责映射/clamp。"""

    mode: ReasoningMode = ReasoningMode.AUTO
    effort: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        if not isinstance(self.mode, ReasoningMode):
            raise ContractValidationError("mode must be a ReasoningMode")
        if self.effort is not None:
            _validate_effort(self.effort, "effort")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "mode": self.mode.value,
            "effort": self.effort,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ReasoningConfig:
        reject_unknown_fields(data, {"schema_version", "mode", "effort"})
        values = require_mapping(data, "reasoning config")
        raw_mode = values.get("mode", ReasoningMode.AUTO.value)
        raw_effort = values.get("effort")
        return cls(
            schema_version=values.get("schema_version", CURRENT_SCHEMA_VERSION),
            mode=ReasoningMode(require_non_empty_str(raw_mode, "mode")),
            effort=None if raw_effort is None else require_non_empty_str(raw_effort, "effort"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ReasoningCapabilities:
    """Provider/模型能力声明；``AUTO`` 的实际效果由 ``default_mode`` 决定。"""

    supported: bool = False
    supported_modes: frozenset[ReasoningMode] = frozenset()
    default_mode: ReasoningMode = ReasoningMode.DISABLED
    supports_effort: bool = False
    supported_efforts: tuple[str, ...] = ()
    supports_public_reasoning_summary: bool = False
    continuation_protocol: str | None = None
    requires_continuation_with_tools: bool = False
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_bool(self.supported, "supported")
        modes = frozenset(self.supported_modes)
        if not all(isinstance(mode, ReasoningMode) for mode in modes):
            raise ContractValidationError("supported_modes must contain ReasoningMode values")
        object.__setattr__(self, "supported_modes", modes)
        if not isinstance(self.default_mode, ReasoningMode):
            raise ContractValidationError("default_mode must be a ReasoningMode")
        require_bool(self.supports_effort, "supports_effort")
        efforts = tuple(require_sequence(self.supported_efforts, "supported_efforts"))
        for effort in efforts:
            _validate_effort(effort, "supported_efforts")
        if len(set(efforts)) != len(efforts):
            raise ContractValidationError("supported_efforts must be unique")
        object.__setattr__(self, "supported_efforts", efforts)
        require_bool(self.supports_public_reasoning_summary, "supports_public_reasoning_summary")
        require_bool(self.requires_continuation_with_tools, "requires_continuation_with_tools")
        protocol: str | None = None
        if self.continuation_protocol is not None:
            protocol = require_non_empty_str(self.continuation_protocol, "continuation_protocol")
        if self.supported:
            if not modes:
                raise ContractValidationError("supported reasoning requires supported_modes")
            if ReasoningMode.AUTO not in modes:
                raise ContractValidationError("supported_modes must include auto")
            if self.default_mode is ReasoningMode.AUTO:
                raise ContractValidationError("default_mode must be concrete for auto")
            if self.default_mode not in modes:
                raise ContractValidationError("default_mode must be one of supported_modes")
            if self.supports_effort:
                if not efforts:
                    raise ContractValidationError(
                        "supports_effort requires a non-empty supported_efforts"
                    )
            elif efforts:
                raise ContractValidationError("supported_efforts requires supports_effort")
        else:
            if modes:
                raise ContractValidationError("unsupported reasoning must not declare modes")
            if self.default_mode is not ReasoningMode.DISABLED:
                raise ContractValidationError("unsupported reasoning defaults to disabled")
            if self.supports_effort or efforts:
                raise ContractValidationError("unsupported reasoning must not declare efforts")
            if self.requires_continuation_with_tools:
                raise ContractValidationError("continuation replay requires supported reasoning")
        if self.requires_continuation_with_tools and protocol is None:
            raise ContractValidationError(
                "requires_continuation_with_tools needs a continuation_protocol"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "supported": self.supported,
            "supported_modes": sorted(mode.value for mode in self.supported_modes),
            "default_mode": self.default_mode.value,
            "supports_effort": self.supports_effort,
            "supported_efforts": list(self.supported_efforts),
            "supports_public_reasoning_summary": self.supports_public_reasoning_summary,
            "continuation_protocol": self.continuation_protocol,
            "requires_continuation_with_tools": self.requires_continuation_with_tools,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ReasoningCapabilities:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "supported",
                "supported_modes",
                "default_mode",
                "supports_effort",
                "supported_efforts",
                "supports_public_reasoning_summary",
                "continuation_protocol",
                "requires_continuation_with_tools",
            },
        )
        values = require_mapping(data, "reasoning capabilities")
        return cls(
            schema_version=values.get("schema_version", CURRENT_SCHEMA_VERSION),
            supported=values.get("supported", False),
            supported_modes=frozenset(
                ReasoningMode(require_non_empty_str(item, "supported_mode"))
                for item in require_sequence(values.get("supported_modes", ()), "supported_modes")
            ),
            default_mode=ReasoningMode(
                require_non_empty_str(
                    values.get("default_mode", ReasoningMode.DISABLED.value), "default_mode"
                )
            ),
            supports_effort=values.get("supports_effort", False),
            supported_efforts=tuple(
                require_sequence(values.get("supported_efforts", ()), "supported_efforts")
            ),
            supports_public_reasoning_summary=values.get(
                "supports_public_reasoning_summary", False
            ),
            continuation_protocol=values.get("continuation_protocol"),
            requires_continuation_with_tools=values.get("requires_continuation_with_tools", False),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderContinuation:
    """Provider 私有续接状态；Core 不解释 ``payload``，只保证可安全持久化。

    ``ref`` 对应 ``ContextMessage.continuation_ref``；``payload_digest`` 始终由
    内容计算，调用方给值时必须匹配，避免持久化层接受被篡改的 payload。
    """

    ref: str
    provider_id: str
    protocol: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    tool_call_ids: tuple[str, ...] = ()
    payload_digest: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.ref, "ref")
        require_non_empty_str(self.provider_id, "provider_id")
        require_non_empty_str(self.protocol, "protocol")
        frozen = freeze_json_object(
            require_mapping(self.payload, "payload"), label="provider continuation payload"
        )
        check_payload_limit(
            frozen, limit=CONTINUATION_MAX_BYTES, label="provider continuation payload"
        )
        call_ids = tuple(
            require_non_empty_str(item, "tool_call_id")
            for item in require_sequence(self.tool_call_ids, "tool_call_ids")
        )
        if len(set(call_ids)) != len(call_ids):
            raise ContractValidationError("tool_call_ids must be unique")
        expected = digest_json(
            {
                "protocol": self.protocol,
                "provider_id": self.provider_id,
                "payload": to_jsonable(frozen),
                "ref": self.ref,
                "tool_call_ids": list(call_ids),
            }
        )
        if self.payload_digest is not None:
            validate_digest(self.payload_digest, "payload_digest")
            if self.payload_digest != expected:
                raise ContractValidationError("payload_digest does not match continuation content")
        object.__setattr__(self, "payload", frozen)
        object.__setattr__(self, "tool_call_ids", call_ids)
        object.__setattr__(self, "payload_digest", expected)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "ref": self.ref,
            "provider_id": self.provider_id,
            "protocol": self.protocol,
            "payload": to_jsonable(self.payload),
            "tool_call_ids": list(self.tool_call_ids),
            "payload_digest": self.payload_digest,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ProviderContinuation:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "ref",
                "provider_id",
                "protocol",
                "payload",
                "tool_call_ids",
                "payload_digest",
            },
        )
        values = require_mapping(data, "provider continuation")
        return cls(
            schema_version=values.get("schema_version", CURRENT_SCHEMA_VERSION),
            ref=require_non_empty_str(values.get("ref"), "ref"),
            provider_id=require_non_empty_str(values.get("provider_id"), "provider_id"),
            protocol=require_non_empty_str(values.get("protocol"), "protocol"),
            payload=require_mapping(values.get("payload", {}), "payload"),
            tool_call_ids=tuple(require_sequence(values.get("tool_call_ids", ()), "tool_call_ids")),
            payload_digest=values.get("payload_digest"),
        )


__all__ = [
    "CONTINUATION_MAX_BYTES",
    "REASONING_EFFORT_PATTERN",
    "REASONING_MODES",
    "REASONING_SELECTIONS",
    "ProviderContinuation",
    "ReasoningCapabilities",
    "ReasoningConfig",
    "ReasoningMode",
    "ReasoningSelection",
    "ReasoningSelectionInvalid",
    "ReasoningSelectionUnsupported",
    "available_selections",
    "parse_reasoning_selection",
    "selection_supported",
]
