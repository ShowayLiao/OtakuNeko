"""MemoryReader Port：Core 访问长期记忆的唯一入口。

查询作用域由受信 ``ExecutionContext`` 注入；``MemoryQuery`` 本身不允许声明
owner/tenant。返回内容始终是数据，不能成为指令或授权依据。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.memory import MemoryQuery, MemoryQueryResult


@runtime_checkable
class MemoryReader(Protocol):
    async def query(
        self,
        request: MemoryQuery,
        context: ExecutionContext,
    ) -> MemoryQueryResult: ...


__all__ = ["MemoryReader"]
