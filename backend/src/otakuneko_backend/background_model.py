"""Process-local, subject-scoped model grants for Personal background Runs."""

from __future__ import annotations

from threading import RLock
from typing import Literal

from harness_adapters.model.targets import ModelTarget

ReasoningSelection = Literal["off", "auto", "low", "high", "max"]
BackgroundModelGrant = tuple[ModelTarget, str, ReasoningSelection]

_REASONING_SELECTIONS = frozenset({"off", "auto", "low", "high", "max"})


class BackgroundModelAuthorizations:
    """Keep explicitly authorized model credentials in process memory only."""

    def __init__(self) -> None:
        self._grants: dict[tuple[str, str], BackgroundModelGrant] = {}
        self._generations: dict[tuple[str, str], int] = {}
        self._lock = RLock()

    def authorize(
        self,
        *,
        tenant_id: str,
        subject_ref: str,
        target: ModelTarget,
        credential: str,
        reasoning: str,
    ) -> None:
        if not tenant_id.strip() or not subject_ref.strip():
            raise ValueError("tenant and subject are required")
        if not isinstance(target, ModelTarget):
            raise ValueError("an authorized model target is required")
        if not isinstance(credential, str) or not credential.strip():
            raise ValueError("a model credential is required")
        if reasoning not in _REASONING_SELECTIONS:
            raise ValueError("unsupported reasoning selection")
        grant: BackgroundModelGrant = (target, credential, reasoning)  # type: ignore[assignment]
        key = (tenant_id, subject_ref)
        with self._lock:
            self._grants[key] = grant
            self._generations[key] = self._generations.get(key, 0) + 1

    def get(self, tenant_id: str, subject_ref: str) -> BackgroundModelGrant | None:
        with self._lock:
            return self._grants.get((tenant_id, subject_ref))

    def revoke(self, tenant_id: str, subject_ref: str) -> None:
        key = (tenant_id, subject_ref)
        with self._lock:
            self._grants.pop(key, None)
            self._generations[key] = self._generations.get(key, 0) + 1

    def generation(self, tenant_id: str, subject_ref: str) -> int:
        with self._lock:
            return self._generations.get((tenant_id, subject_ref), 0)

    def snapshot(self, tenant_id: str, subject_ref: str) -> tuple[BackgroundModelGrant | None, int]:
        key = (tenant_id, subject_ref)
        with self._lock:
            return self._grants.get(key), self._generations.get(key, 0)

    def is_authorized(self, tenant_id: str, subject_ref: str) -> bool:
        with self._lock:
            return (tenant_id, subject_ref) in self._grants
