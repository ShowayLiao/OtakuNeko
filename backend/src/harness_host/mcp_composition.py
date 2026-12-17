"""Composition seams for dynamically registered MCP tools.

The Harness Core stays business-agnostic: it only sees extra
``CapabilityDefinition`` objects, a policy gate and an execution port.  The
actual registry of third-party MCP servers, credentials and discovery results
lives in the business backend (``otakuneko_backend.mcp``).  This module is the
thin adapter between both sides and must not import the MCP SDK or the
business packages.
"""

from __future__ import annotations

from typing import Protocol

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ToolDefinitionProjection,
    ToolInvocation,
    ToolResult,
)
from harness_core.policy.authorization import PolicyDecision, ToolPolicy
from harness_core.ports.tools import CapabilityRegistry, ToolExecutionPort

MCP_CAPABILITY_PREFIX = "mcp_"
# Server-side namespace grant used by the trusted ExecutionContext/Profile
# allowlists.  Individual MCP capability ids are resolved from the catalog.
MCP_CAPABILITY_GRANT = "mcp_*"


def is_mcp_capability(capability_id: str) -> bool:
    """Return whether ``capability_id`` belongs to the dynamic MCP namespace."""

    return capability_id.startswith(MCP_CAPABILITY_PREFIX)


class McpToolSource(Protocol):
    """Dynamic tool source supplied by the business backend."""

    def get_definition(
        self,
        capability_id: str,
        capability_version: str,
        action_id: str,
    ) -> CapabilityDefinition | None: ...

    def visible_definitions(
        self, context: ExecutionContext
    ) -> tuple[CapabilityDefinition, ...]: ...

    def blocking_reason(
        self, definition: CapabilityDefinition, context: ExecutionContext
    ) -> str | None: ...

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult: ...


def _mcp_sort_key(definition: CapabilityDefinition) -> tuple[str, str, str]:
    return (
        definition.capability_id,
        definition.capability_version,
        definition.action_id,
    )


class McpAugmentedRegistry:
    """Wrap a static registry and append the dynamic MCP definitions.

    Static definitions always win on the same triple; the dynamic source is
    only consulted for ``mcp_`` capability ids.  Dynamic projections are
    appended in a deterministic order so the model-facing tool list (and the
    prompt cache) stays stable while the catalog does not change.
    """

    def __init__(
        self,
        inner: CapabilityRegistry,
        source: McpToolSource | None = None,
    ) -> None:
        self._inner = inner
        self._source = source

    def get(
        self,
        capability_id: str,
        capability_version: str,
        action_id: str,
    ) -> CapabilityDefinition | None:
        definition = self._inner.get(capability_id, capability_version, action_id)
        if definition is not None:
            return definition
        if self._source is None or not is_mcp_capability(capability_id):
            return None
        return self._source.get_definition(capability_id, capability_version, action_id)

    def list_visible(self, context: ExecutionContext) -> tuple[ToolDefinitionProjection, ...]:
        projections = list(self._inner.list_visible(context))
        if self._source is not None:
            dynamic = sorted(self._source.visible_definitions(context), key=_mcp_sort_key)
            projections.extend(definition.to_projection() for definition in dynamic)
        return tuple(projections)


class AvailabilityGatedToolPolicy(ToolPolicy):
    """Deny calls to MCP tools that are currently unavailable.

    A non-read adapter result of ``FAILED`` is rewritten to
    ``UNKNOWN_OUTCOME`` by ``ToolExecutor``, so an unavailable registration
    (deleted/disabled/degraded/removed/definition changed) has to be rejected
    before dispatch.  The reason codes come straight from the business
    catalog service and are surfaced unchanged in the journal.
    """

    def __init__(self, inner: ToolPolicy, source: McpToolSource) -> None:
        self._inner = inner
        self._source = source

    def authorize(
        self,
        definition: CapabilityDefinition,
        context: ExecutionContext,
        *,
        approved: bool = False,
        approval_bypassed: bool = False,
    ) -> PolicyDecision:
        if is_mcp_capability(definition.capability_id):
            reason = self._source.blocking_reason(definition, context)
            if reason is not None:
                return PolicyDecision.deny(reason)
        return self._inner.authorize(
            definition,
            context,
            approved=approved,
            approval_bypassed=approval_bypassed,
        )


class McpRoutingToolExecutor:
    """Route ``mcp_`` invocations to the dynamic executor, everything else inward."""

    def __init__(self, inner: ToolExecutionPort, source: McpToolSource) -> None:
        self._inner = inner
        self._source = source

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        if is_mcp_capability(invocation.capability_id):
            return await self._source.invoke(invocation, context)
        return await self._inner.invoke(invocation, context)
