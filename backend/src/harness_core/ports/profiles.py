"""Read-only port for application-trusted Profile versions."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.profile import Profile, ProfileRef


@runtime_checkable
class ProfileReader(Protocol):
    def resolve(self, ref: ProfileRef) -> Profile: ...


__all__ = ["ProfileReader"]
