"""Ports for revalidating trusted actor and delegation bindings at dispatch time."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.execution import ExecutionContext


@runtime_checkable
class DelegationVerifier(Protocol):
    """Verify a delegated ExecutionContext is still current before an effect.

    Implementations must return true only while the grant is active and its
    effective scopes still match the immutable context. Resource ACL remains
    the responsibility of the tool's domain service.
    """

    async def is_current(self, context: ExecutionContext) -> bool: ...


__all__ = ["DelegationVerifier"]
