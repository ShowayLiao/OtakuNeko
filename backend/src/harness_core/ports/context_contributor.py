"""ContextContributor Port：受信执行上下文约束的动态上下文贡献边界。

Contributor 只把已授权来源转换为有界 ``ContextFragment``，随后统一经
``ContextBuilder`` 的来源检查、去重、预算和裁剪；它不组装 prompt、不调用模型、
不写 Runtime/Journal/Transcript，也不能提升信任标签或伪造来源。请求由 Core 从
服务端 ``ExecutionContext``、冻结 ``Profile`` 与 ``RunBudget`` 导出，Contributor
不能自行选择 owner、tenant、session 或权限范围。
"""

from __future__ import annotations

import re
from typing import Protocol, runtime_checkable

from harness_core.contracts.context import ContextProviderRequest, ContextProviderResult
from harness_core.contracts.execution import ExecutionContext

_SAFE_ERROR_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")


class ContextSourceUnavailable(RuntimeError):
    """来源已被撤销/过期/删除，无法在不发送失效内容的前提下继续装配。

    ``safe_error_code`` 在必需来源失败时进入受控停止的 RunOutcome，在可选来源
    失败时作为固定 warning 码；非法或描述性文本会回退为
    ``context_source_unavailable``，避免把敏感内容带进事件载荷。
    """

    def __init__(
        self, message: str, *, safe_error_code: str = "context_source_unavailable"
    ) -> None:
        self.safe_error_code = (
            safe_error_code
            if _SAFE_ERROR_CODE.fullmatch(safe_error_code)
            else "context_source_unavailable"
        )
        super().__init__(message)


@runtime_checkable
class ContextContributor(Protocol):
    """只读动态上下文贡献 Port；同一模型调用内按注册顺序调用一次。"""

    contributor_id: str
    contributor_version: str

    async def contribute(
        self, request: ContextProviderRequest, context: ExecutionContext
    ) -> ContextProviderResult: ...


__all__ = ["ContextContributor", "ContextSourceUnavailable"]
