"""Completion Hook Port：成功候选通过既有校验后，由可信 Host 扩展给出接受或受限继续。"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.completion import CompletionRequest, CompletionSuggestion


@runtime_checkable
class CompletionHook(Protocol):
    """只接收成功候选的安全投影；结果由 Runtime 校验、限次并持久化。"""

    hook_id: str
    hook_version: str

    async def review(self, request: CompletionRequest) -> CompletionSuggestion: ...


__all__ = ["CompletionHook"]
