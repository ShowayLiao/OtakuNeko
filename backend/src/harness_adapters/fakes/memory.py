"""作用域 Fake MemoryReader。

存储按 (tenant, owner) 隔离；查询作用域只来自可信 ``ExecutionContext``。
Memory 内容始终作为数据返回，不携带指令标签。
"""

from __future__ import annotations

from collections.abc import Sequence

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.memory import (
    MemoryQuery,
    MemoryQueryResult,
    MemoryRecord,
    MemoryStatus,
)


class ScopedFakeMemory:
    def __init__(self, records: Sequence[MemoryRecord] = ()) -> None:
        self._records = tuple(records)

    async def query(
        self,
        request: MemoryQuery,
        context: ExecutionContext,
    ) -> MemoryQueryResult:
        visible: list[MemoryRecord] = []
        for record in self._records:
            if record.status is not MemoryStatus.ACTIVE:
                continue
            if record.tenant_id != context.tenant_id:
                continue
            if record.owner_id != context.principal_id:
                continue
            if request.domain is not None and record.domain != request.domain:
                continue
            if request.kinds and record.kind not in request.kinds:
                continue
            if request.subjects and not set(request.subjects).intersection(record.subjects):
                continue
            if request.tags and not request.tags.intersection(record.tags):
                continue
            if request.keywords:
                haystack = " ".join((record.content, *record.subjects, *record.tags)).casefold()
                if not all(keyword.casefold() in haystack for keyword in request.keywords):
                    continue
            visible.append(record)
        visible.sort(key=lambda record: (record.updated_at, record.memory_id), reverse=True)
        selected = tuple(visible[: request.limit])
        source_refs: list[str] = []
        for record in selected:
            for ref in record.source_refs:
                if ref not in source_refs:
                    source_refs.append(ref)
        return MemoryQueryResult(
            records=selected,
            source_refs=tuple(source_refs),
            query_strategy="scoped_fake_keyword",
            retrieval_policy_version="fake-memory-v1",
            truncated=len(visible) > len(selected),
        )


__all__ = ["ScopedFakeMemory"]
