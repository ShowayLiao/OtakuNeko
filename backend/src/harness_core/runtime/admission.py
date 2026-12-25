"""单进程 Session Run 准入与 client request 去重。"""

from __future__ import annotations

from dataclasses import replace

from harness_core.contracts.codec import digest_json, require_non_empty_str
from harness_core.contracts.execution import RunRequest
from harness_core.contracts.session import CommandActor, CreateRunCommand
from harness_core.ports.admission import (
    AdmissionPhase,
    AdmissionReservation,
    AdmissionState,
)


class AdmissionError(ValueError):
    """Run admission was rejected."""


class SessionBusy(AdmissionError):
    """A Session already has an active Run in this process."""


class IdempotencyConflict(AdmissionError):
    """A request key was reused for a different canonical request."""


def admission_request_fingerprint(request: RunRequest, actor: CommandActor) -> str:
    """Bind delegated requests while preserving legacy direct-user dedupe records."""

    session_id = actor.require_session_id()

    if (
        actor.principal_kind == "user"
        and actor.authorization_subject_ref == actor.principal_id
        and actor.delegation_ref is None
    ):
        return digest_json(request.to_dict())
    return digest_json(
        {
            "request": request.to_dict(),
            "identity": {
                "principal_id": actor.principal_id,
                "principal_kind": actor.principal_kind,
                "authorization_subject_ref": actor.authorization_subject_ref,
                "delegation_ref": actor.delegation_ref,
                "tenant_id": actor.tenant_id,
                "session_id": session_id,
            },
        }
    )


class InMemoryRunAdmission:
    """Process-local admission; it does not provide cross-process deduplication."""

    def __init__(self) -> None:
        self._requests: dict[tuple[str, str, str, str], tuple[str, str]] = {}
        self._active: dict[tuple[str, str, str], str] = {}
        self._owners: dict[str, CommandActor] = {}
        self._fingerprints_by_run: dict[str, str] = {}
        self._request_ids_by_run: dict[str, str] = {}
        self._requests_by_run: dict[str, RunRequest] = {}
        self._admissions: dict[str, AdmissionState] = {}
        self._deleting: set[tuple[str, str, str]] = set()
        self._terminal_runs: set[str] = set()

    async def begin_session_delete(self, actor: CommandActor) -> None:
        session_id = actor.require_session_id()
        scope = (actor.tenant_id, actor.owner_ref, session_id)
        if scope in self._active or scope in self._deleting:
            raise SessionBusy(f"session {session_id!r} is active or already being deleted")
        self._deleting.add(scope)

    async def end_session_delete(self, actor: CommandActor) -> None:
        scope = (actor.tenant_id, actor.owner_ref, actor.require_session_id())
        self._deleting.discard(scope)

    async def reserve(self, command: CreateRunCommand, *, run_id: str) -> AdmissionReservation:
        require_non_empty_str(run_id, "run_id")
        actor = command.actor
        session_id = actor.require_session_id()
        request_scope = (actor.tenant_id, actor.principal_id, session_id)
        scope = (actor.tenant_id, actor.owner_ref, session_id)
        if scope in self._deleting:
            raise SessionBusy(f"session {session_id!r} is being deleted")
        key = (*request_scope, command.request.client_request_id)
        fingerprint = admission_request_fingerprint(command.request, actor)
        existing = self._requests.get(key)
        if existing is not None:
            known_fingerprint, known_run_id = existing
            if known_fingerprint != fingerprint:
                raise IdempotencyConflict(
                    "same client_request_id was used with a different request"
                )
            return AdmissionReservation(run_id=known_run_id, created=False)

        if scope in self._active:
            raise SessionBusy(f"session {session_id!r} already has an active run")

        self._requests[key] = (fingerprint, run_id)
        self._active[scope] = run_id
        self._owners[run_id] = actor
        self._fingerprints_by_run[run_id] = fingerprint
        self._request_ids_by_run[run_id] = command.request.client_request_id
        self._requests_by_run[run_id] = command.request
        self._terminal_runs.discard(run_id)
        self._admissions[run_id] = AdmissionState(
            run_id=run_id,
            phase=AdmissionPhase.RESERVED,
        )
        return AdmissionReservation(run_id=run_id, created=True)

    async def get_admission(self, run_id: str) -> AdmissionState | None:
        return self._admissions.get(run_id)

    async def freeze_history(
        self,
        run_id: str,
        *,
        history_version: int,
        history_refs: tuple[str, ...],
    ) -> AdmissionState:
        state = self._require_admission(run_id)
        if state.history_version is not None:
            if (state.history_version, state.history_refs) != (history_version, history_refs):
                raise IdempotencyConflict("admission history snapshot cannot be changed")
            return state
        if state.phase is not AdmissionPhase.RESERVED:
            raise IdempotencyConflict("admission history must be frozen before user recording")
        state = replace(
            state,
            history_version=history_version,
            history_refs=history_refs,
        )
        self._admissions[run_id] = state
        return state

    async def mark_user_recorded(self, run_id: str) -> None:
        state = self._require_admission(run_id)
        if state.phase in {AdmissionPhase.USER_RECORDED, AdmissionPhase.RUN_CREATED}:
            return
        if state.phase is not AdmissionPhase.RESERVED or state.history_version is None:
            raise IdempotencyConflict("user entry requires a frozen admission history")
        self._admissions[run_id] = replace(state, phase=AdmissionPhase.USER_RECORDED)

    async def mark_admission_failed(self, run_id: str, *, failure_code: str) -> None:
        state = self._require_admission(run_id)
        if state.phase is AdmissionPhase.RUN_CREATED:
            return
        self._admissions[run_id] = replace(
            state,
            phase=AdmissionPhase.ADMISSION_FAILED,
            failure_code=failure_code,
        )
        owner = self._owners[run_id]
        scope = (owner.tenant_id, owner.owner_ref, owner.require_session_id())
        if self._active.get(scope) == run_id:
            del self._active[scope]

    async def complete(
        self,
        actor: CommandActor,
        *,
        run_id: str,
        terminal: bool,
        run_missing: bool,
    ) -> None:
        scope = (actor.tenant_id, actor.owner_ref, actor.require_session_id())
        state = self._admissions.get(run_id)
        if (
            not run_missing
            and state is not None
            and state.phase is not AdmissionPhase.ADMISSION_FAILED
        ):
            self._admissions[run_id] = replace(state, phase=AdmissionPhase.RUN_CREATED)
        if terminal and self._active.get(scope) == run_id:
            del self._active[scope]
        if terminal:
            self._terminal_runs.add(run_id)

    def _require_admission(self, run_id: str) -> AdmissionState:
        state = self._admissions.get(run_id)
        if state is None:
            raise ValueError(f"admission {run_id!r} does not exist")
        return state

    async def owner_for_run(self, run_id: str) -> CommandActor | None:
        return self._owners.get(run_id)

    async def owners_for_runs(self, run_ids: tuple[str, ...]) -> dict[str, CommandActor]:
        return {
            run_id: self._owners[run_id]
            for run_id in dict.fromkeys(run_ids)
            if run_id in self._owners
        }

    async def unfinished_run_owners_for_owner(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
    ) -> dict[str, CommandActor]:
        result: dict[str, CommandActor] = {}
        for run_id, owner in self._owners.items():
            admission = self._admissions.get(run_id)
            if (
                owner.tenant_id == tenant_id
                and owner.owner_ref == owner_ref
                and run_id not in self._terminal_runs
                and (admission is None or admission.phase is not AdmissionPhase.ADMISSION_FAILED)
            ):
                result[run_id] = owner
        return result

    async def client_request_id_for_run(self, run_id: str) -> str | None:
        return self._request_ids_by_run.get(run_id)

    async def client_request_ids_for_runs(self, run_ids: tuple[str, ...]) -> dict[str, str]:
        return {
            run_id: self._request_ids_by_run[run_id]
            for run_id in dict.fromkeys(run_ids)
            if run_id in self._request_ids_by_run
        }

    async def request_for_run(self, run_id: str) -> RunRequest | None:
        return self._requests_by_run.get(run_id)

    async def verify_request(
        self,
        run_id: str,
        request: RunRequest,
        actor: CommandActor,
    ) -> None:
        stored = self._fingerprints_by_run.get(run_id)
        owner = self._owners.get(run_id)
        if (
            stored is None
            or owner is None
            or not owner.same_execution_identity(actor)
            or stored != admission_request_fingerprint(request, actor)
        ):
            raise IdempotencyConflict("resume request does not match the admitted Run request")

    async def list_run_ids(self, actor: CommandActor) -> tuple[str, ...]:
        session_id = actor.require_session_id()
        scope = (actor.tenant_id, actor.owner_ref, session_id)
        return tuple(
            run_id
            for run_id, owner in self._owners.items()
            if (owner.tenant_id, owner.owner_ref, owner.require_session_id()) == scope
        )


__all__ = [
    "AdmissionError",
    "AdmissionReservation",
    "admission_request_fingerprint",
    "IdempotencyConflict",
    "InMemoryRunAdmission",
    "SessionBusy",
]
