"""Capability Registry 与 ToolExecution Ports。

Registry 只负责发现和模型可见投影；授权由 Policy 负责，资源所有权由领域
服务负责。Executor Adapter 接收的是已经过 Registry/Schema/Policy 的
``ToolInvocation``，以及独立传入的可信 ``ExecutionContext``。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import ReconciliationObservation
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ToolDefinitionProjection,
    ToolInvocation,
    ToolResult,
)


@runtime_checkable
class CapabilityRegistry(Protocol):
    def get(
        self,
        capability_id: str,
        capability_version: str,
        action_id: str,
    ) -> CapabilityDefinition | None: ...

    def list_visible(self, context: ExecutionContext) -> tuple[ToolDefinitionProjection, ...]: ...


@runtime_checkable
class ToolExecutionPort(Protocol):
    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult: ...


@runtime_checkable
class ToolReconciliationPort(Protocol):
    async def query_outcome(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ReconciliationObservation: ...


__all__ = ["CapabilityRegistry", "ToolExecutionPort", "ToolReconciliationPort"]
