"""只读 Fake 工具与静态 Registry。

Fake 不产生任何外部副作用；它仍然验证可信身份与 allowlist，证明 Adapter
不能把模型参数当权限。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolDefinitionProjection,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)

_ANIME_CATALOG: tuple[Mapping[str, Any], ...] = (
    {"title": "星际牛仔", "tags": ["科幻", "冒险"]},
    {"title": "攻壳机动队", "tags": ["科幻", "赛博朋克"]},
    {"title": "玲音", "tags": ["科幻", "心理"]},
    {"title": "虫师", "tags": ["奇幻", "治愈"]},
    {"title": "四叠半神话大系", "tags": ["校园", "奇幻"]},
    {"title": "夏目友人帐", "tags": ["奇幻", "治愈"]},
)

FAKE_SEARCH_CAPABILITY = CapabilityDefinition(
    capability_id="anime",
    capability_version="1.0.0",
    action_id="search",
    description="按关键词搜索合成动画目录（只读）。",
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string", "minLength": 1}},
        "required": ["query"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "items": {"type": "array", "items": {"type": "object"}},
        },
        "required": ["query", "items"],
    },
    effect_class=EffectClass.READ,
    risk_class=RiskClass.LOW,
    permission_requirements=("anime:read",),
    approval_policy_ref=None,
    timeout_seconds=5.0,
    retry_class=RetryClass.READ_ONLY_RETRY,
    idempotency_requirement=IdempotencyRequirement.NONE,
    concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
)

FAKE_SYNTHETIC_WRITE_CAPABILITY = CapabilityDefinition(
    capability_id="synthetic",
    capability_version="1.0.0",
    action_id="write",
    description="写入独立的合成效果账本；仅用于离线 Harness 验收。",
    input_schema={
        "type": "object",
        "properties": {
            "resource_id": {"type": "string", "minLength": 1},
            "mode": {"type": "string", "default": "write"},
        },
        "required": ["resource_id"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "effect_id": {"type": "string"},
            "applied": {"type": "boolean"},
        },
        "required": ["effect_id", "applied"],
        "additionalProperties": False,
    },
    effect_class=EffectClass.WRITE,
    risk_class=RiskClass.MEDIUM,
    permission_requirements=("synthetic:write",),
    approval_policy_ref="synthetic-write-v1",
    timeout_seconds=5.0,
    retry_class=RetryClass.NO_RETRY,
    idempotency_requirement=IdempotencyRequirement.REQUIRED,
    concurrency_class=ConcurrencyClass.SERIAL,
)


class FakeStaticRegistry:
    """进程内静态能力定义；可见性按可信 allowlist 过滤。"""

    def __init__(self, definitions: Sequence[CapabilityDefinition] = (FAKE_SEARCH_CAPABILITY,)):
        self._definitions = {
            (
                item.capability_id,
                item.capability_version,
                item.action_id,
            ): item
            for item in definitions
        }

    def get(
        self,
        capability_id: str,
        capability_version: str,
        action_id: str,
    ) -> CapabilityDefinition | None:
        return self._definitions.get((capability_id, capability_version, action_id))

    def list_visible(self, context: ExecutionContext) -> tuple[ToolDefinitionProjection, ...]:
        return tuple(
            definition.to_projection()
            for definition in self._definitions.values()
            if context.allows_capability(definition.capability_id)
        )


class FakeReadOnlySearchTool:
    """确定性只读搜索；记录实际收到的调用，供安全测试断言。"""

    def __init__(self) -> None:
        self._invocations: list[ToolInvocation] = []

    @property
    def invocations(self) -> tuple[ToolInvocation, ...]:
        return tuple(self._invocations)

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        self._invocations.append(invocation)
        if (
            invocation.trusted_principal_id != context.principal_id
            or invocation.trusted_tenant_id != context.tenant_id
        ):
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.AUTHORIZATION,
                error_code="identity_mismatch",
            )
        if not context.allows_capability(invocation.capability_id):
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.AUTHORIZATION,
                error_code="capability_not_allowed",
            )
        query = invocation.arguments.get("query")
        if not isinstance(query, str) or not query:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.FAILED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.VALIDATION,
                error_code="invalid_query",
            )
        matches = [
            item
            for item in _ANIME_CATALOG
            if query in item["title"] or any(query in tag for tag in item["tags"])
        ]
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={"query": query, "items": matches[:5]},
            latency_ms=1,
        )


__all__ = [
    "FAKE_SEARCH_CAPABILITY",
    "FAKE_SYNTHETIC_WRITE_CAPABILITY",
    "FakeReadOnlySearchTool",
    "FakeStaticRegistry",
]
