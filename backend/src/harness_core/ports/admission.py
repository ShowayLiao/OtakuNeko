"""Persistent run admission boundary used by the application service."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from harness_core.contracts.execution import RunRequest
from harness_core.contracts.session import CommandActor, CreateRunCommand


@dataclass(frozen=True, slots=True)
class AdmissionReservation:
    run_id: str
    created: bool


class AdmissionPhase(StrEnum):
    RESERVED = "reserved"
    USER_RECORDED = "user_recorded"
    RUN_CREATED = "run_created"
    ADMISSION_FAILED = "admission_failed"


@dataclass(frozen=True, slots=True)
class AdmissionState:
    run_id: str
    phase: AdmissionPhase
    history_version: int | None = None
    history_refs: tuple[str, ...] = ()
    failure_code: str | None = None


class AdmissionUnavailable(RuntimeError):
    """An older or incomplete admission cannot be safely replayed."""


@runtime_checkable
class RunAdmissionPort(Protocol):
    async def begin_session_delete(self, actor: CommandActor) -> None: ...

    async def end_session_delete(self, actor: CommandActor) -> None: ...

    async def reserve(self, command: CreateRunCommand, *, run_id: str) -> AdmissionReservation: ...

    async def get_admission(self, run_id: str) -> AdmissionState | None: ...

    async def freeze_history(
        self, run_id: str, *, history_version: int, history_refs: tuple[str, ...]
    ) -> AdmissionState: ...

    async def mark_user_recorded(self, run_id: str) -> None: ...

    async def mark_admission_failed(self, run_id: str, *, failure_code: str) -> None: ...

    async def complete(
        self,
        actor: CommandActor,
        *,
        run_id: str,
        terminal: bool,
        run_missing: bool,
    ) -> None: ...

    async def owner_for_run(self, run_id: str) -> CommandActor | None: ...

    async def owners_for_runs(self, run_ids: tuple[str, ...]) -> Mapping[str, CommandActor]:
        """Batch owner lookup for a bounded page of Runs."""
        ...

    async def unfinished_run_owners_for_owner(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
    ) -> Mapping[str, CommandActor]:
        """Unfinished Runs owned by one trusted ``(tenant, subject)`` scope."""
        ...

    async def client_request_id_for_run(self, run_id: str) -> str | None: ...

    async def client_request_ids_for_runs(self, run_ids: tuple[str, ...]) -> Mapping[str, str]:
        """Batch admission request-id lookup for a bounded page of Runs."""
        ...

    async def request_for_run(self, run_id: str) -> RunRequest | None:
        """Return the admitted request, or ``None`` when it was never stored."""

    async def verify_request(
        self,
        run_id: str,
        request: RunRequest,
        actor: CommandActor,
    ) -> None: ...

    async def list_run_ids(self, actor: CommandActor) -> tuple[str, ...]: ...


__all__ = [
    "AdmissionPhase",
    "AdmissionReservation",
    "AdmissionState",
    "AdmissionUnavailable",
    "RunAdmissionPort",
]
