"""ModelGateway Port。

Adapter 负责 vendor SDK、认证、参数与错误归一；Gateway 不执行工具、不授予
权限、不推进 Run 状态。请求不支持的必需特性必须显式报错。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from harness_core.contracts.models import (
    ModelRequest,
    ModelResponse,
    ModelStreamEvent,
    ModelStreamFact,
    ProviderCapabilities,
)


class ModelCapabilityError(RuntimeError):
    """请求了 Provider 未声明支持的必需特性。"""


@runtime_checkable
class ModelGateway(Protocol):
    @property
    def provider_id(self) -> str: ...

    @property
    def capabilities(self) -> ProviderCapabilities: ...

    async def infer(self, request: ModelRequest) -> ModelResponse: ...

    def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]: ...

    def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]: ...


__all__ = ["ModelCapabilityError", "ModelGateway"]
