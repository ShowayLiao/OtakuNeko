"""`run.pause` Hook 的 Port：只读状态快照进，类型化暂停建议出。"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.pause import PauseHookRequest, PauseSuggestion


@runtime_checkable
class PauseHook(Protocol):
    """可信 Native 暂停策略；不能修改 Run、预算或持久化状态。"""

    hook_id: str
    hook_version: str

    async def suggest(self, request: PauseHookRequest) -> PauseSuggestion: ...


__all__ = ["PauseHook"]
