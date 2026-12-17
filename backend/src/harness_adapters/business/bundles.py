"""Bundle assembly for the Business MCP read capabilities.

The Business MCP directory used to reach the Runtime through the legacy
``additional_read_capabilities``/``additional_read_adapters`` Host arguments.
``business_read_bundles`` is the declarative form of that wiring: one bundle per
server, one executor per bundle, reusing the existing definitions and schemas.
"""

from __future__ import annotations

from typing import Any

from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.ports.tools import ToolReconciliationPort
from harness_host.tool_composition import ToolBundle

from .client import BusinessMCPDirectory
from .definitions import (
    BUSINESS_READ_CAPABILITIES,
    BUSINESS_SYNC_CAPABILITIES,
    BUSINESS_WRITE_CAPABILITIES,
    BUSINESS_WRITE_CAPABILITY_IDS,
    LIBRARY_SYNC_APPLY_CAPABILITY_ID,
)
from .executor import BusinessMCPExecutor, MCPBearerTokenProvider, ToolDirectoryRecorder

BUSINESS_MCP_PROVIDER_PREFIX = "business.mcp"


class _BusinessReconciler:
    """Route an unresolved call to the reconciler that owns its capability.

    A single Business MCP server exposes both the Library sync apply and the
    controlled local writes, and each family answers its own question.
    """

    def __init__(
        self,
        *,
        sync_reconciler: ToolReconciliationPort | None,
        write_reconciler: ToolReconciliationPort | None,
    ) -> None:
        self._sync_reconciler = sync_reconciler
        self._write_reconciler = write_reconciler

    async def query_outcome(self, invocation: Any, context: Any) -> ReconciliationObservation:
        capability_id = invocation.capability_id
        if capability_id == LIBRARY_SYNC_APPLY_CAPABILITY_ID and self._sync_reconciler is not None:
            return await self._sync_reconciler.query_outcome(invocation, context)
        if capability_id in BUSINESS_WRITE_CAPABILITY_IDS and self._write_reconciler is not None:
            return await self._write_reconciler.query_outcome(invocation, context)
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.UNKNOWN,
        )


def business_provider_id(server_id: str) -> str:
    """Stable provider id for one Business MCP server."""

    return f"{BUSINESS_MCP_PROVIDER_PREFIX}.{server_id}"


def business_read_bundles(
    directory: BusinessMCPDirectory,
    token_provider: MCPBearerTokenProvider,
    *,
    directory_recorder: ToolDirectoryRecorder | None = None,
    sync_reconciler: ToolReconciliationPort | None = None,
    write_reconciler: ToolReconciliationPort | None = None,
) -> tuple[ToolBundle, ...]:
    """Return one Bundle per configured Business MCP server.

    ``sync_reconciler`` answers "did the timed-out apply already run?" for the library
    sync capability; ``write_reconciler`` answers the same question for the controlled
    local writes by querying their idempotency receipts. A server that exposes a
    query-reconciled capability must be given the reconciler that owns it.
    """

    bundles: list[ToolBundle] = []
    for server in directory.servers:
        names = {definition.capability_id for definition in server.capabilities}
        definitions = tuple(
            definition
            for definition in (
                *BUSINESS_READ_CAPABILITIES,
                *BUSINESS_SYNC_CAPABILITIES,
                *BUSINESS_WRITE_CAPABILITIES,
            )
            if definition.capability_id in names
        )
        if not definitions:
            raise ValueError(f"business MCP server {server.server_id!r} exposes no capability")
        needs_sync = any(
            definition.capability_id == LIBRARY_SYNC_APPLY_CAPABILITY_ID
            for definition in definitions
        )
        needs_writes = any(
            definition.capability_id in BUSINESS_WRITE_CAPABILITY_IDS for definition in definitions
        )
        if (needs_sync and sync_reconciler is None) or (needs_writes and write_reconciler is None):
            raise ValueError(
                f"business MCP server {server.server_id!r} needs a reconciler for its "
                "query-reconciled capabilities"
            )
        reconciler = (
            _BusinessReconciler(
                sync_reconciler=sync_reconciler,
                write_reconciler=write_reconciler,
            )
            if needs_sync or needs_writes
            else None
        )
        bundles.append(
            ToolBundle(
                provider_id=business_provider_id(server.server_id),
                definitions=definitions,
                executor=BusinessMCPExecutor(
                    directory=directory,
                    token_provider=token_provider,
                    server_id=server.server_id,
                    directory_recorder=directory_recorder,
                ),
                reconciler=reconciler,
            )
        )
    return tuple(bundles)


def declared_mcp_bundles(
    directory: BusinessMCPDirectory,
    token_provider: MCPBearerTokenProvider,
    *,
    directory_recorder: ToolDirectoryRecorder | None = None,
) -> tuple[ToolBundle, ...]:
    """Create bundles from the trusted, statically declared tools of each first-party server."""

    bundles: list[ToolBundle] = []
    for server in directory.servers:
        if not server.capabilities:
            raise ValueError(f"first-party MCP server {server.server_id!r} exposes no tools")
        bundles.append(
            ToolBundle(
                provider_id=business_provider_id(server.server_id),
                definitions=server.capabilities,
                executor=BusinessMCPExecutor(
                    directory=directory,
                    token_provider=token_provider,
                    server_id=server.server_id,
                    directory_recorder=directory_recorder,
                ),
            )
        )
    return tuple(bundles)
