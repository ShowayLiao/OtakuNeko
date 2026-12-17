"""Fake context contributor：可编排的只读来源装配，用于离线契约/恢复测试。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from harness_core.contracts.context import (
    ContextFragment,
    ContextProviderRequest,
    ContextProviderResult,
    SourceRef,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.ports.context_contributor import ContextSourceUnavailable


class FakeContextProvider:
    """按调用次序返回固定或编排的片段集合。

    可通过 ``unavailable_from_call`` 模拟来源被撤销后无法安全重建，通过
    ``malformed_result`` 模拟违反 Port 契约的 Contributor 实现。
    """

    contributor_id = "fake.context-provider"
    contributor_version = "1.0"

    def __init__(
        self,
        fragments: Sequence[ContextFragment] = (),
        *,
        per_call: Sequence[Sequence[ContextFragment]] | None = None,
        excluded_sources: Sequence[SourceRef] = (),
        warnings: Sequence[str] = (),
        unavailable_from_call: int | None = None,
        malformed_result: bool = False,
    ) -> None:
        self._fragments = tuple(fragments)
        self._per_call = None if per_call is None else tuple(tuple(items) for items in per_call)
        self._excluded_sources = tuple(excluded_sources)
        self._warnings = tuple(warnings)
        self._unavailable_from_call = unavailable_from_call
        self._malformed_result = malformed_result
        self.requests: list[ContextProviderRequest] = []

    async def contribute(
        self, request: ContextProviderRequest, context: ExecutionContext
    ) -> ContextProviderResult:
        return await self.provide(request, context)

    async def provide(
        self, request: ContextProviderRequest, context: ExecutionContext
    ) -> ContextProviderResult:
        self.requests.append(request)
        call_index = len(self.requests) - 1
        if self._unavailable_from_call is not None and call_index >= self._unavailable_from_call:
            raise ContextSourceUnavailable(
                "a required context source was revoked",
                safe_error_code="context_source_revoked",
            )
        if self._malformed_result:
            return cast(ContextProviderResult, object())
        if self._per_call is None:
            fragments = self._fragments
        else:
            fragments = self._per_call[min(call_index, len(self._per_call) - 1)]
        return ContextProviderResult(
            fragments=fragments,
            excluded_sources=self._excluded_sources,
            warnings=self._warnings,
        )


__all__ = ["FakeContextProvider"]
