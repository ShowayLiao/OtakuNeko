"""Port for opt-in Debug Payload Capture storage (P8).

The Runtime writes bounded, redacted capture facts; the Host owns the store,
retention, tenant isolation and authorized reads. Captures are diagnostic data
only: they never encode Run authority and never block a Run.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.debug_capture import DebugCaptureFact


@runtime_checkable
class DebugPayloadCapture(Protocol):
    async def capture(self, fact: DebugCaptureFact) -> None: ...


__all__ = ["DebugPayloadCapture"]
