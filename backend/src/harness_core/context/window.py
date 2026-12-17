"""Provider 模型窗口的可信解析：绝不隐式默认大窗口。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from harness_core.contracts.models import ProviderCapabilities


class ProviderContextWindowUnavailableError(ValueError):
    """Provider 未声明上下文窗口，且调用方没有提供显式配置值。"""


class ProviderContextSource(StrEnum):
    """窗口数值的可信来源，用于审计与事件载荷。"""

    CAPABILITIES = "capabilities"
    CONFIGURED = "configured"
    FALLBACK = "fallback"


@dataclass(frozen=True, slots=True)
class ProviderContextLimit:
    """一次 Run 可使用的模型上下文窗口（已扣除安全余量）。"""

    max_context_tokens: int
    max_output_tokens: int | None
    source: ProviderContextSource
    safety_margin_tokens: int


def _positive_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer")
    if value < 1:
        raise ValueError(f"{label} must be positive")
    return value


@dataclass(frozen=True, slots=True)
class ContextWindowOverride:
    """一次模型调用使用的 Host 声明窗口；只由 Runtime 应用到 ContextBuilder。

    BYOK Host 可能从自己的 ModelTarget 知道该 Run 的真实窗口。该值对象把声明
    限制在窗口字段内，避免 Host 通过回调直接构造/替换 Core 的 ContextBuilder。
    """

    model_context_limit: int
    reserved_output_tokens: int
    context_window_source: str | None = None

    def __post_init__(self) -> None:
        limit = _positive_int(self.model_context_limit, "model_context_limit")
        if isinstance(self.reserved_output_tokens, bool) or not isinstance(
            self.reserved_output_tokens, int
        ):
            raise ValueError("reserved_output_tokens must be an integer")
        if not 0 <= self.reserved_output_tokens < limit:
            raise ValueError("reserved_output_tokens must leave input capacity")
        if self.context_window_source is not None and not self.context_window_source.strip():
            raise ValueError("context_window_source must be non-empty when provided")


def resolve_provider_context_window(
    provider_capabilities: ProviderCapabilities,
    *,
    configured_limit: int | None = None,
    configured_output_tokens: int | None = None,
    fallback_limit: int | None = None,
    safety_margin_tokens: int = 0,
) -> ProviderContextLimit:
    """解析模型上下文窗口；未声明时失败关闭，而不是默认 1M。

    优先级：显式配置 > Provider 声明的 capabilities > 调用方显式 fallback。
    fallback 只允许离线 Fake/演示或测试显式传入，用于表达「已知的保守值」；
    任何来源都缺失时抛 ``ProviderContextWindowUnavailableError``。
    """

    if not isinstance(provider_capabilities, ProviderCapabilities):
        raise TypeError("provider_capabilities must be a ProviderCapabilities")
    if isinstance(safety_margin_tokens, bool) or not isinstance(safety_margin_tokens, int):
        raise ValueError("safety_margin_tokens must be an integer")
    if safety_margin_tokens < 0:
        raise ValueError("safety_margin_tokens must be non-negative")
    if configured_limit is not None:
        limit = _positive_int(configured_limit, "configured_limit")
        source = ProviderContextSource.CONFIGURED
    elif provider_capabilities.max_context_tokens is not None:
        limit = _positive_int(provider_capabilities.max_context_tokens, "max_context_tokens")
        source = ProviderContextSource.CAPABILITIES
    elif fallback_limit is not None:
        limit = _positive_int(fallback_limit, "fallback_limit")
        source = ProviderContextSource.FALLBACK
    else:
        raise ProviderContextWindowUnavailableError(
            "provider context window is undeclared; pass an explicit configuration "
            "or fallback_limit"
        )
    effective = limit - safety_margin_tokens
    if effective < 1:
        raise ValueError("safety_margin_tokens must leave a positive context window")
    output_tokens = (
        None
        if configured_output_tokens is None
        else _positive_int(configured_output_tokens, "configured_output_tokens")
    )
    if output_tokens is not None and output_tokens >= effective:
        raise ValueError("configured_output_tokens must leave input capacity")
    return ProviderContextLimit(
        max_context_tokens=effective,
        max_output_tokens=output_tokens,
        source=source,
        safety_margin_tokens=safety_margin_tokens,
    )


__all__ = [
    "ContextWindowOverride",
    "ProviderContextLimit",
    "ProviderContextSource",
    "ProviderContextWindowUnavailableError",
    "resolve_provider_context_window",
]
