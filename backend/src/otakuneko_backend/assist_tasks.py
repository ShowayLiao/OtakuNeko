"""Independent background tool tasks: admission, dispatch context and projection.

A task is one immutable frozen input (owner, media id, purpose version, declared
tools, model target, budget, deadline) plus one Core Task Query. The Core Task
Query / Run Journal is the only execution ledger; the frozen input exists so a
worker can rebuild a trusted ExecutionContext after the browser leaves the page.

The credential is an in-process, single-use authorization bound to the tenant,
subject, frozen input and model target. It is never persisted; after a restart
the query has no credential, so dispatch is refused and the browser can submit a
new task.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from harness_adapters.model.credentials import use_model_credential
from harness_adapters.model.targets import ModelTarget, use_model_target
from harness_application.assist import (
    AssistError,
    AssistPurpose,
    AssistTaskInput,
    AssistTaskStore,
    build_task_input,
    effective_tool_capabilities,
    idempotency_scope_key,
    task_request_digest,
    task_status_from_query,
)
from harness_application.identity import AuthenticatedIdentity
from harness_core.contracts.execution import (
    TERMINAL_RUN_STATUSES,
    ExecutionContext,
    RunResult,
    RunState,
)
from harness_core.contracts.identity import normalize_identity_binding
from harness_core.contracts.reasoning import ReasoningSelection
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryReceipt,
    TaskQueryRecord,
    TaskQueryRequest,
    TaskRunStart,
)
from harness_core.ports.journal import RunJournalPort
from harness_core.ports.task_query import TaskQueryQueuePort
from harness_core.runtime.task_query import TaskQueryAdmission
from otakuneko_backend.assist_purposes import (
    ASSIST_TASK_CONTEXT_POLICY_VERSION,
    ASSIST_TASK_INPUT_KIND,
    ASSIST_TASK_INPUT_VERSION,
    ASSIST_TASK_PRODUCER_ID,
    ASSIST_TASK_PROFILE_ID,
    ASSIST_TASK_PROFILE_VERSION,
)
from otakuneko_backend.trial_model import TrialCallContext, use_trial_context


class AssistJournal(RunJournalPort, TaskQueryQueuePort, Protocol):
    """Journal surface used by the assist task service (Run facts + Task Query)."""


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _parse_instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistTaskAuthorization:
    """One in-process BYOK authorization for a single frozen task."""

    task_id: str
    tenant_id: str
    subject_ref: str
    media_id: str
    target: ModelTarget
    credential: str
    reasoning: ReasoningSelection | None
    deadline: str
    generation: int
    trial_context: TrialCallContext | None = None


class AssistTaskAuthorizations:
    """In-memory registry; a restart intentionally drops every authorization."""

    def __init__(self) -> None:
        self._entries: dict[str, AssistTaskAuthorization] = {}
        self._run_tasks: dict[str, str] = {}
        self._generation = 0

    def authorize(
        self,
        *,
        task: AssistTaskInput,
        target: ModelTarget,
        credential: str,
        reasoning: ReasoningSelection | None,
        trial_context: TrialCallContext | None = None,
    ) -> AssistTaskAuthorization:
        self._generation += 1
        authorization = AssistTaskAuthorization(
            task_id=task.task_id,
            tenant_id=task.tenant_id,
            subject_ref=task.subject_ref,
            media_id=task.media_id,
            target=target,
            credential=credential,
            reasoning=reasoning,
            deadline=task.deadline,
            generation=self._generation,
            trial_context=trial_context,
        )
        self._entries[task.task_id] = authorization
        return authorization

    def get(self, task_id: str) -> AssistTaskAuthorization | None:
        return self._entries.get(task_id)

    def valid(self, task_id: str, *, now: str | None = None) -> AssistTaskAuthorization | None:
        authorization = self._entries.get(task_id)
        if authorization is None:
            return None
        try:
            expired = _parse_instant(authorization.deadline) <= _parse_instant(now or _now())
        except ValueError:
            return None
        return None if expired else authorization

    def drop(self, task_id: str) -> None:
        self._entries.pop(task_id, None)

    def bind_run(self, run_id: str, task_id: str) -> None:
        self._run_tasks[run_id] = task_id

    def task_for_run(self, run_id: str) -> str | None:
        return self._run_tasks.get(run_id)

    def release_run(self, run_id: str) -> None:
        self._run_tasks.pop(run_id, None)


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistTaskSubmission:
    task_id: str
    status: str
    run_id: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class AssistTaskStatus:
    task_id: str
    status: str
    run_id: str | None
    output: dict[str, str] | None = None
    safe_error_code: str | None = None


class AssistTaskService:
    def __init__(
        self,
        *,
        store: AssistTaskStore,
        journal: AssistJournal,
        authorizations: AssistTaskAuthorizations,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self._store = store
        self._journal = journal
        self._authorizations = authorizations
        self._clock = clock or _now

    async def submit(
        self,
        *,
        identity: AuthenticatedIdentity,
        purpose: AssistPurpose,
        media_id: str,
        tool_capability_ids: tuple[str, ...],
        target: ModelTarget,
        credential: str,
        reasoning: ReasoningSelection | None,
        idempotency_key: str,
        trial_context: TrialCallContext | None = None,
    ) -> AssistTaskSubmission:
        if purpose.entry != "tasks":
            raise AssistError("purpose_unavailable", 503)
        effective = effective_tool_capabilities(purpose, tool_capability_ids, identity)
        if not effective:
            raise AssistError("tool_scope_invalid", 400)
        timestamp = self._clock()
        scope_key = _scope_key(
            tenant_id=identity.tenant_id,
            principal_id=identity.principal_id,
            idempotency_key=idempotency_key,
        )
        digest = task_request_digest(
            purpose=purpose,
            media_id=media_id,
            tool_capability_ids=tuple(sorted(effective)),
            model_name=target.model,
            model_endpoint=target.endpoint_url,
            reasoning=None if reasoning is None else reasoning.value,
        )
        task_id = f"assist-task-{uuid.uuid4().hex}"
        task = build_task_input(
            identity=identity,
            purpose=purpose,
            task_id=task_id,
            scope_key=scope_key,
            request_digest=digest,
            media_id=media_id,
            tool_capability_ids=tuple(sorted(effective)),
            model_name=target.model,
            model_endpoint=target.endpoint_url,
            reasoning=reasoning,
            input_version=ASSIST_TASK_INPUT_VERSION,
            now=timestamp,
        )
        stored, created = await self._store.reserve_task(task)
        if not created:
            if stored.request_digest != digest:
                raise AssistError("idempotency_conflict", 409, task_id=stored.task_id)
            if stored.query_id is not None:
                existing = await self._journal.get_by_id(stored.query_id)
                receipt = None if existing is None else existing.receipt
                return AssistTaskSubmission(
                    task_id=stored.task_id,
                    status="queued" if receipt is None else _submission_status(receipt),
                    run_id=None if receipt is None else receipt.run_id,
                )
            # A previous submit reserved the frozen input but lost the admission
            # acknowledgement; retry the original submission key and deadline.
            self._authorizations.authorize(
                task=stored,
                target=target,
                credential=credential,
                reasoning=reasoning,
                trial_context=trial_context,
            )
            record = await self._admit(stored)
            await self._store.attach_query(stored.task_id, query_id=record.query_id)
            return AssistTaskSubmission(
                task_id=stored.task_id,
                status=_submission_status(record),
                run_id=record.run_id,
            )

        self._authorizations.authorize(
            task=stored,
            target=target,
            credential=credential,
            reasoning=reasoning,
            trial_context=trial_context,
        )
        record = await self._admit(stored)
        await self._store.attach_query(stored.task_id, query_id=record.query_id)
        return AssistTaskSubmission(
            task_id=stored.task_id,
            status=_submission_status(record),
            run_id=record.run_id,
        )

    async def _admit(self, task: AssistTaskInput) -> TaskQueryReceipt:
        authority = _task_authority(task)
        request = TaskQueryRequest(
            submission_key=f"assist-task:{task.task_id}",
            profile_id=ASSIST_TASK_PROFILE_ID,
            profile_version=ASSIST_TASK_PROFILE_VERSION,
            input_ref={"kind": ASSIST_TASK_INPUT_KIND, "ref": task.task_id},
            input_version=ASSIST_TASK_INPUT_VERSION,
            budget=task.budget,
            deadline=task.deadline,
            reasoning=None if task.reasoning is None else ReasoningSelection(task.reasoning),
        )
        admission = TaskQueryAdmission(self._journal)
        return await admission.submit(authority, request)

    async def status(
        self, *, identity: AuthenticatedIdentity, task_id: str
    ) -> AssistTaskStatus | None:
        task = await self._store.get_task(task_id)
        if task is None or not _owns(task, identity):
            return None
        record: TaskQueryRecord | None = None
        if task.query_id is not None:
            record = await self._journal.get_by_id(task.query_id)
        run_id = task.run_id
        if run_id is None and record is not None:
            run_id = record.receipt.run_id
        run_state: RunState | None = None
        result: RunResult | None = None
        if run_id is not None:
            run_state = await self._journal.load_run(run_id)
            if run_state is not None and run_state.status in TERMINAL_RUN_STATUSES:
                result = await self._journal.load_run_result(run_id)
        status = _project_status(record, run_state)
        output: dict[str, str] | None = None
        safe_error_code: str | None = None
        if status == "succeeded" and run_id is not None:
            answer = await self._journal.load_final_answer(run_id)
            output = _parse_task_output(answer.content if answer is not None else None)
        if result is not None:
            safe_error_code = result.safe_error_code
        elif status in {"failed", "cancelled", "timed_out", "interrupted"}:
            # A Query rejected before binding has no RunResult; report the safe
            # reason derived from the query receipt instead.
            safe_error_code = "task_rejected" if record is not None else "task_unavailable"
        return AssistTaskStatus(
            task_id=task_id,
            status=status,
            run_id=run_id,
            output=output,
            safe_error_code=safe_error_code,
        )


def _scope_key(*, tenant_id: str, principal_id: str, idempotency_key: str) -> str:
    return idempotency_scope_key(
        tenant_id=tenant_id,
        principal_id=principal_id,
        entry="tasks",
        idempotency_key=idempotency_key,
    )


def _task_authority(task: AssistTaskInput) -> TaskQueryAuthority:
    return TaskQueryAuthority(
        producer_id=ASSIST_TASK_PRODUCER_ID,
        tenant_id=task.tenant_id,
        principal_id=task.principal_id,
        principal_kind="user",
        authorization_subject_ref=task.subject_ref,
        delegation_ref=task.delegation_ref,
        authorization_version=ASSIST_TASK_CONTEXT_POLICY_VERSION,
    )


def _owns(task: AssistTaskInput, identity: AuthenticatedIdentity) -> bool:
    subject = normalize_identity_binding(
        principal_id=identity.principal_id,
        principal_kind=identity.principal_kind,
        authorization_subject_ref=identity.authorization_subject_ref,
        delegation_ref=identity.delegation_ref,
    )
    return task.tenant_id == identity.tenant_id and task.subject_ref == subject


def _project_status(record: TaskQueryRecord | None, run_state: RunState | None) -> str:
    query_status = "accepted" if record is None else record.receipt.status.value
    run_status = None if run_state is None else run_state.status.value
    return task_status_from_query(query_status, run_status)


def _submission_status(record: TaskQueryReceipt) -> str:
    return task_status_from_query(record.status.value, None)


def _parse_task_output(content: str | None) -> dict[str, str] | None:
    if not content:
        return None
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    summary = parsed.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        return None
    return {"summary": summary}


class AssistTaskContextFactory:
    """Build the trusted ExecutionContext for an admitted assist tool task.

    Returns ``None`` when the frozen input, live authorization or model target no
    longer match; the dispatcher then rejects the query instead of dispatching.
    """

    def __init__(
        self,
        *,
        store: AssistTaskStore,
        authorizations: AssistTaskAuthorizations,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self._store = store
        self._authorizations = authorizations
        self._clock = clock or _now

    async def __call__(
        self,
        authority: TaskQueryAuthority,
        start: TaskRunStart,
        run_id: str,
    ) -> ExecutionContext | None:
        if authority.producer_id != ASSIST_TASK_PRODUCER_ID:
            return None
        if (
            start.profile_id != ASSIST_TASK_PROFILE_ID
            or start.profile_version != ASSIST_TASK_PROFILE_VERSION
        ):
            return None
        if start.input_ref.get("kind") != ASSIST_TASK_INPUT_KIND:
            return None
        task = await self._store.get_task(str(start.input_ref.get("ref", "")))
        if task is None:
            return None
        if (
            task.tenant_id != authority.tenant_id
            or task.principal_id != authority.principal_id
            or task.subject_ref != authority.authorization_subject_ref
        ):
            return None
        if start.input_version != task.input_version:
            return None
        if _parse_instant(task.deadline) <= _parse_instant(self._clock()):
            return None
        if task.purpose_id != ASSIST_TASK_PROFILE_ID or task.tool_capability_ids == ():
            return None
        authorization = self._authorizations.valid(task.task_id)
        if authorization is None:
            return None
        if (
            authorization.target.model != task.model_name
            or authorization.target.endpoint_url != task.model_endpoint
        ):
            return None
        self._authorizations.bind_run(run_id, task.task_id)
        await self._store.attach_run(task.task_id, run_id=run_id)
        return ExecutionContext(
            principal_id=task.principal_id,
            principal_kind="user",
            tenant_id=task.tenant_id,
            roles=frozenset(),
            scopes=frozenset(task.scopes),
            run_id=run_id,
            trace_id=run_id,
            session_id=None,
            capability_allowlist=frozenset(task.tool_capability_ids),
            policy_version=ASSIST_TASK_CONTEXT_POLICY_VERSION,
            run_kind="task",
            task_query_id=start.query_id,
            profile_id=start.profile_id,
            profile_version=start.profile_version,
            authorization_subject_ref=task.subject_ref,
            delegation_ref=task.delegation_ref,
            deadline=start.deadline,
        )


class AssistTaskRunScope:
    """Bind the task's model target and re-resolve its credential per provider call."""

    def __init__(self, authorizations: AssistTaskAuthorizations) -> None:
        self._authorizations = authorizations

    def __call__(self, context: ExecutionContext) -> Any:
        task_id = self._authorizations.task_for_run(context.run_id)
        authorization = None if task_id is None else self._authorizations.valid(task_id)

        def _credential() -> str | None:
            current = None if task_id is None else self._authorizations.valid(task_id)
            return None if current is None else current.credential

        @contextmanager
        def _scope() -> Iterator[None]:
            try:
                with (
                    use_model_target(None if authorization is None else authorization.target),
                    use_model_credential(_credential),
                    use_trial_context(
                        None if authorization is None else authorization.trial_context
                    ),
                ):
                    yield
            finally:
                self._authorizations.release_run(context.run_id)

        return _scope()


class AssistTaskInputReader:
    """Resolve the frozen task input for the Run that is about to start."""

    def __init__(
        self,
        *,
        store: AssistTaskStore,
        authorizations: AssistTaskAuthorizations,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self._store = store
        self._authorizations = authorizations
        self._clock = clock or _now

    async def resolve_task_input(
        self, start: TaskRunStart, *, context: ExecutionContext
    ) -> str | None:
        if start.profile_id != ASSIST_TASK_PROFILE_ID:
            return None
        if start.input_ref.get("kind") != ASSIST_TASK_INPUT_KIND:
            return None
        task = await self._store.get_task(str(start.input_ref.get("ref", "")))
        if task is None:
            return None
        if (
            task.tenant_id != context.tenant_id
            or task.principal_id != context.principal_id
            or task.subject_ref != context.authorization_subject_ref
        ):
            return None
        if self._authorizations.valid(task.task_id) is None:
            return None
        payload = {"media_id": task.media_id, "task_id": task.task_id}
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)


__all__ = [
    "AssistTaskAuthorization",
    "AssistTaskAuthorizations",
    "AssistTaskContextFactory",
    "AssistTaskInputReader",
    "AssistTaskRunScope",
    "AssistTaskService",
    "AssistTaskStatus",
    "AssistTaskSubmission",
]
