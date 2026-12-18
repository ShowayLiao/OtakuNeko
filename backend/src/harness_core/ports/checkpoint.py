"""Read access to a checkpoint committed with its corresponding RunState."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.state.checkpoint import RunCheckpoint


@runtime_checkable
class CheckpointPort(Protocol):
    async def load_checkpoint(self, run_id: str) -> RunCheckpoint | None: ...


__all__ = ["CheckpointPort"]
