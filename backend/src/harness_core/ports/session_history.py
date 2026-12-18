"""Port for revalidating the frozen Session History view before model use."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.execution import ExecutionContext


@runtime_checkable
class SessionHistoryAccess(Protocol):
    """Validate current access to the exact Session History view admitted for a Run.

    The application scopes an implementation to one Run and its frozen references.
    It must fail closed if the actor, delegation, ACL, references, or content changed;
    it cannot add new references to the Run.
    """

    async def ensure_current(self, context: ExecutionContext) -> None: ...


__all__ = ["SessionHistoryAccess"]
