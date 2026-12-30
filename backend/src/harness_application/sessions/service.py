"""Session owner checks, request admission, and Runtime command composition."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractContextManager, asynccontextmanager, nullcontext
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from harness_application.identity import AuthenticatedIdentity
from harness_application.profiles import ProfileRegistry
from harness_application.sessions.context_projection import (
    SessionContextProjection,
    SessionProjection,
)
from harness_application.sessions.history_reader import (
    HistoryReferenceUnavailable,
    SessionHistoryReader,
    SessionHistorySnapshot,
)
from harness_application.sessions.reference_resolution import (
    AttachmentReferenceLinker,
    MessageReferenceRejected,
    ReferenceStatus,
    ResolvedReference,
    SessionReferenceResolver,
    input_reference_projections,
    require_resolved_references,
)
from harness_application.sessions.run_admission import (
    RunAdmissionController,
    RunCapacityExceeded,
)
from harness_application.sessions.titles import SessionTitleService
from harness_application.sessions.transcript import (
    AuthorizedTranscriptHit,
    AuthorizedTranscriptSearchPage,
    InMemoryTranscript,
    RetryAttemptConflict,
    SessionReadState,
    TranscriptAttempt,
    TranscriptConflict,
    TranscriptEntry,
    TranscriptSessionSummary,
    TranscriptStore,
    fallback_session_title,
)
from harness_core.contracts.application_events import (
    ApplicationEvent,
    RunActivityProjection,
)
from harness_core.contracts.approval import (
    ApprovalCommandReceipt,
    ApprovalDecision,
    ApprovalRequest,
    SubmitApprovalCommand,
)
from harness_core.contracts.artifacts import MAX_ARTIFACT_READ_CHARS
from harness_core.contracts.codec import (
    ContractValidationError,
    canonical_json_bytes,
    digest_json,
    utc_now,
)
from harness_core.contracts.context import (
    ContextMessage,
    ContextSummaryRequest,
    MessageRole,
    SessionHistoryProjection,
    SourceKind,
)
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import (
    TERMINAL_RUN_STATUSES,
    ExecutionContext,
    RunRequest,
    RunState,
    RunStatus,
    SessionRef,
    StepRecord,
)
from harness_core.contracts.interaction import (
    AskUserQuestion,
    QuestionKind,
    SubmitUserInputCommand,
    UserInputAnswer,
    UserInputCommandReceipt,
)
from harness_core.contracts.journal import JournalError
from harness_core.contracts.message_input import InputReferenceProjection, ReferenceType
from harness_core.contracts.models import ModelStreamEvent, ProviderCapabilities, StreamEventKind
from harness_core.contracts.profile import Profile, ProfileRef
from harness_core.contracts.reasoning import (
    ProviderContinuation,
    ReasoningCapabilities,
    ReasoningSelection,
    ReasoningSelectionUnsupported,
    selection_supported,
)
from harness_core.contracts.reconciliation import (
    ReconcileInvocationCommand,
    ReconciliationOutcome,
)
from harness_core.contracts.rich_output_v3 import (
    supported_genui_v3_spec_version as supported_genui_spec_version,
)
from harness_core.contracts.session import (
    CancelRunCommand,
    CommandActor,
    CreateRunCommand,
    PauseRunCommand,
    ResumeCommandReceipt,
)
from harness_core.contracts.task_query import TaskQueryAuthority, TaskQueryStatus, TaskRunStart
from harness_core.contracts.tools import ToolInvocation, ToolResult
from harness_core.loop.state import LoopStateError
from harness_core.ports.admission import (
    AdmissionPhase,
    AdmissionState,
    AdmissionUnavailable,
    RunAdmissionPort,
)
from harness_core.ports.application_events import ApplicationEventSource, RunProjectionReader
from harness_core.ports.artifacts import ToolResultArtifactPort
from harness_core.ports.context_contributor import ContextSourceUnavailable
from harness_core.ports.identity import DelegationVerifier
from harness_core.ports.journal import RunJournalPort
from harness_core.ports.session_history import SessionHistoryAccess
from harness_core.ports.task_query import TaskQueryQueuePort
from harness_core.runtime.admission import (
    IdempotencyConflict,
    InMemoryRunAdmission,
    SessionBusy,
)
from harness_core.runtime.approval import ApprovalCommandError, validate_approval_actor
from harness_core.runtime.commands import (
    CommandReplayConflict,
    CommandVersionConflict,
    RuntimeCommandService,
    can_cancel_run,
    can_pause_run,
)
from harness_core.runtime.engine import (
    AgentRuntime,
    ModelProgressSink,
    RunOutcome,
)
from harness_core.runtime.recovery import RecoveryPolicy
from harness_core.runtime.store_executor import StoreExecutorClosed
from harness_core.state.recovery import RecoveryError

logger = logging.getLogger(__name__)


class SessionAccessDenied(PermissionError):
    """The authenticated principal does not own this session or run."""


class SessionAdmissionFailed(RuntimeError):
    """A persisted admission failed before Runtime created a Run."""


class ExecutionUnavailable(RuntimeError):
    """This Host does not currently hold exclusive Journal execution rights."""


class ArtifactUnavailable(RuntimeError):
    """A referenced ToolResult artifact is missing or no longer readable."""


class RetryRejected(RuntimeError):
    """A requested chat retry cannot reuse the targeted Run's logical turn."""

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class SessionRunView:
    session_id: str
    run_id: str
    state: RunState | None
    steps: tuple[StepRecord, ...]
    admission_phase: AdmissionPhase | None = None
    admission_failure_code: str | None = None


@dataclass(frozen=True, slots=True)
class SessionTitleSource:
    """First-round text for title generation, or the already persisted title."""

    existing_title: str | None = None
    user_text: str | None = None
    assistant_text: str | None = None


@dataclass(frozen=True, slots=True)
class SessionSummaryView:
    """Session listing row: persisted metadata plus live Run/unread projection."""

    session_id: str
    created_at: str | None
    title: str | None
    fallback_title: str | None
    last_run: RunActivityProjection | None
    active_run_id: str | None
    read_state: SessionReadState


RunScopeResolver = Callable[[ExecutionContext, RunRequest], ExecutionContext]
"""Trusted per-Run narrowing of the execution context from ``RunRequest.run_options``."""


class SessionService:
    """Composes owned Session, Transcript, admission, and Runtime boundaries."""

    _PROGRESS_EVENTS_PER_RUN = 1024
    _PROGRESS_RUNS = 64
    _SUMMARY_FAILURE_LIMIT = 64

    def __init__(
        self,
        *,
        runtime: AgentRuntime,
        journal: RunJournalPort,
        transcript: TranscriptStore | None = None,
        admission: RunAdmissionPort | None = None,
        artifacts: ToolResultArtifactPort | None = None,
        delegation_verifier: DelegationVerifier | None = None,
        profile_registry: ProfileRegistry | None = None,
        id_factory: Callable[[str], str] | None = None,
        clock: Callable[[], str] | None = None,
        task_context_cleanup: Callable[[], None] | None = None,
        run_exit_notifier: Callable[[str], None] | None = None,
        title_service: SessionTitleService | None = None,
        execution_gate: Callable[[], bool] | None = None,
        task_queries: TaskQueryQueuePort | None = None,
        task_context_factory: (
            Callable[[TaskQueryAuthority, TaskRunStart, str], Awaitable[ExecutionContext | None]]
            | None
        ) = None,
        task_run_scope_factory: (
            Callable[[ExecutionContext], AbstractContextManager[object] | None] | None
        ) = None,
        run_admission: RunAdmissionController | None = None,
        application_events: ApplicationEventSource | None = None,
        run_projections: RunProjectionReader | None = None,
        reference_resolver: SessionReferenceResolver | None = None,
        attachment_scope_factory: (
            Callable[[ExecutionContext], AbstractContextManager[None]] | None
        ) = None,
        attachment_linker: AttachmentReferenceLinker | None = None,
        run_scope_resolver: RunScopeResolver | None = None,
        tool_result_read_guard: (
            Callable[[ExecutionContext, ToolInvocation], Awaitable[None]] | None
        ) = None,
        conversation_retention_days: int = 0,
        retention_clock: Callable[[], datetime] | None = None,
        rule_based_title_when: Callable[[], bool] | None = None,
    ) -> None:
        self._runtime = runtime
        self._journal = journal
        self._delegation_verifier = delegation_verifier
        self._profile_registry = profile_registry
        if admission is not None:
            self._admission = admission
        elif isinstance(journal, RunAdmissionPort):
            self._admission = journal
        else:
            self._admission = InMemoryRunAdmission()
        self._commands = RuntimeCommandService(
            runtime=runtime,
            journal=journal,
            admission=self._admission,
        )
        self._id_factory = id_factory or (lambda prefix: f"{prefix}-{uuid4().hex}")
        self._clock = clock or utc_now
        self._task_context_cleanup = task_context_cleanup or (lambda: None)
        self._run_exit_notifier = run_exit_notifier
        self._execution_gate = execution_gate
        self._task_queries = task_queries
        self._task_context_factory = task_context_factory
        self._task_run_scope_factory = task_run_scope_factory or (lambda _context: nullcontext())
        self._titles = title_service
        self._transcript = transcript if transcript is not None else InMemoryTranscript()
        self._artifacts = artifacts
        self._history_reader = SessionHistoryReader(self._transcript, journal, self._admission)
        self._context_projection = SessionContextProjection(self._transcript)
        self._tasks: dict[str, asyncio.Task[RunOutcome]] = {}
        self._run_locks: dict[str, asyncio.Lock] = {}
        self._run_lock_waiters: dict[str, int] = {}
        self._run_admission = run_admission
        self._application_events = (
            application_events
            if application_events is not None
            else (journal if isinstance(journal, ApplicationEventSource) else None)
        )
        self._run_projections = (
            run_projections
            if run_projections is not None
            else (journal if isinstance(journal, RunProjectionReader) else None)
        )
        self._run_slots: dict[str, str] = {}
        self._reference_resolver = reference_resolver
        self._attachment_scope_factory = attachment_scope_factory
        self._attachment_linker = attachment_linker
        self._run_scope_resolver = run_scope_resolver
        # Trusted re-read check: an already-stored result can still depend on a
        # current deployment authorization (e.g. a web retrieval deployment that
        # was paused or removed after the invocation committed).
        self._tool_result_read_guard = tool_result_read_guard
        if conversation_retention_days < 0:
            raise ValueError("conversation_retention_days must be non-negative")
        self._conversation_retention_days = conversation_retention_days
        self._retention_clock = retention_clock or (lambda: datetime.now(UTC))
        self._rule_based_title_when = rule_based_title_when
        self._progress: OrderedDict[str, deque[EventEnvelope]] = OrderedDict()
        self._summary_failures: OrderedDict[tuple[str, int], str] = OrderedDict()

    @property
    def title_service(self) -> SessionTitleService | None:
        """The Session title worker, so the host can drive its own scan loop."""

        return self._titles

    @property
    def summary_persistence_failures(self) -> Mapping[tuple[str, int], str]:
        """Best-effort summary saves that failed; the next Run retries them."""

        return dict(self._summary_failures)

    async def aclose(self) -> None:
        """Request Runtime cancellation and wait for active execution tasks."""

        tasks = tuple(self._tasks.items())
        for run_id, task in tasks:
            if not task.done():
                await self._runtime.cancel(run_id)
        active = [task for _, task in tasks if not task.done()]
        if active:
            await asyncio.gather(*active, return_exceptions=True)
        self._progress.clear()
        if self._titles is not None:
            await self._titles.aclose()

    def create_session(
        self,
        identity: AuthenticatedIdentity,
        *,
        idempotency_key: str | None = None,
    ) -> SessionRef:
        if idempotency_key is not None:
            existing = self._transcript.session_for_creation_key(
                owner_ref=identity.owner_ref,
                tenant_id=identity.tenant_id,
                creation_key=idempotency_key,
            )
            if existing is not None:
                return existing
        session_id = self._id_factory("session")
        created_at = self._clock()
        ref = SessionRef(
            session_id=session_id,
            owner_ref=identity.owner_ref,
            created_at=created_at,
        )
        # Session creation happens once per conversation, not per Run step; it
        # keeps the synchronous store call so the public API stays synchronous.
        self._transcript.create_session(
            session_id,
            owner_ref=identity.owner_ref,
            tenant_id=identity.tenant_id,
            created_at=created_at,
            creation_key=idempotency_key,
        )
        return ref

    async def list_sessions(
        self,
        identity: AuthenticatedIdentity,
        *,
        limit: int | None = None,
        after: tuple[str | None, str] | None = None,
    ) -> tuple[TranscriptSessionSummary, ...]:
        """List owner-scoped Sessions with batched retention checks and optional cutoff."""

        if limit is not None and limit < 1:
            raise ValueError("limit must be positive")
        sessions = self._transcript.list_sessions(
            owner_ref=identity.owner_ref,
            tenant_id=identity.tenant_id,
        )
        if after is not None:
            after_created_at, after_session_id = after
            after_index = next(
                (
                    index
                    for index, session in enumerate(sessions)
                    if session.session_id == after_session_id
                    and session.created_at == after_created_at
                ),
                None,
            )
            if after_index is None:
                raise ValueError("invalid session cursor")
            cursor_session = sessions[after_index]
            if self._session_expired(cursor_session.session_id):
                raise ValueError("invalid session cursor")
            sessions = sessions[after_index + 1 :]
        if not sessions:
            return ()
        activities: Mapping[str, str | None] | None = None
        if self._conversation_retention_days > 0:
            batch_getter = getattr(self._transcript, "last_activities", None)
            if callable(batch_getter):
                activities = batch_getter(tuple(session.session_id for session in sessions))
        visible: list[TranscriptSessionSummary] = []
        for session in sessions:
            if activities is not None:
                if self._activity_expired(activities.get(session.session_id)):
                    continue
            elif self._session_expired(session.session_id):
                continue
            self._require_session(identity, session.session_id, allow_expired=True)
            await self._require_delegated_read(identity, session.session_id)
            visible.append(session)
            if limit is not None and len(visible) >= limit:
                break
        return tuple(visible)

    async def title_generation_source(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
    ) -> SessionTitleSource:
        """Return the persisted title, or the first user/assistant turn to title from."""

        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        summaries = self._transcript.list_sessions(
            owner_ref=identity.owner_ref,
            tenant_id=identity.tenant_id,
        )
        existing_title = next(
            (item.title for item in summaries if item.session_id == session_id),
            None,
        )
        if existing_title is not None:
            return SessionTitleSource(existing_title=existing_title)
        entries = self._transcript.snapshot(session_id)
        user_text = next(
            (entry.content for entry in entries if entry.role is MessageRole.USER),
            None,
        )
        assistant_text = next(
            (entry.content for entry in entries if entry.role is MessageRole.ASSISTANT),
            None,
        )
        return SessionTitleSource(
            user_text=user_text,
            assistant_text=assistant_text,
        )

    async def save_session_title(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        title: str,
    ) -> str:
        """Persist a generated title for an owner-scoped Session."""

        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        normalized = title.strip()
        if not 1 <= len(normalized) <= 80 or any(ord(character) < 32 for character in normalized):
            raise ValueError("session title is outside its bounded contract")
        await self._transcript.set_session_title_async(session_id, normalized)
        return normalized

    async def generate_session_title(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
    ) -> str:
        """Generate and persist a title now, under the caller's model credential."""

        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        if self._titles is None:
            raise RuntimeError("session title generation is not configured")
        return await self._titles.generate_now(session_id)

    async def generate_rule_based_title(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
    ) -> str:
        """Persist a zero-model title derived only from the first user message."""

        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        entries = self._transcript.snapshot(session_id)
        first_user = next(
            (entry.content for entry in entries if entry.role is MessageRole.USER),
            None,
        )
        title = fallback_session_title(first_user) or "New conversation"
        await self._transcript.set_session_title_async(session_id, title)
        return title

    async def delete_session(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
    ) -> None:
        """Delete an owner-scoped Session and its transcript; active Runs block deletion."""

        self._require_session(identity, session_id, allow_expired=True)
        await self._require_delegated_read(identity, session_id)
        await self._repair_session_state(session_id)
        actor = identity.actor(session_id=session_id)
        await self._admission.begin_session_delete(actor)
        try:
            for view in await self.list_runs(identity, session_id):
                if view.state is not None and view.state.status not in TERMINAL_RUN_STATUSES:
                    raise SessionBusy(f"session {session_id!r} already has an active run")
                if view.state is None and view.admission_phase in {
                    AdmissionPhase.RESERVED,
                    AdmissionPhase.USER_RECORDED,
                }:
                    raise SessionBusy(f"session {session_id!r} already has an active run")
            await self._transcript.delete_session_async(session_id)
            await self._purge_session_artifacts(identity, session_id)
        finally:
            await self._admission.end_session_delete(actor)

    async def run(
        self,
        identity: AuthenticatedIdentity,
        request: RunRequest,
    ) -> RunOutcome:
        result = await self._run(identity, request, accept_only=False)
        if not isinstance(result, RunOutcome):
            raise RuntimeError("blocking Session run returned an acceptance view")
        return result

    async def accept_run(
        self,
        identity: AuthenticatedIdentity,
        request: RunRequest,
    ) -> SessionRunView:
        """Durably admit and schedule a Run without waiting for its completion."""

        result = await self._run(identity, request, accept_only=True)
        if not isinstance(result, SessionRunView):
            raise RuntimeError("Session run acceptance returned an outcome")
        return result

    async def _run(
        self,
        identity: AuthenticatedIdentity,
        request: RunRequest,
        *,
        accept_only: bool,
    ) -> RunOutcome | SessionRunView:
        self._require_execution_right()
        self._require_session(identity, request.session_id)
        await self._repair_session_state(request.session_id)
        self._validate_reasoning_selection(request.reasoning)
        retry_of_run_id = self._retry_target(request)

        profile = self._resolve_request_profile(request)
        candidate_run_id = self._id_factory("run")
        command = self._create_command(
            identity,
            request,
            candidate_run_id,
            profile=profile,
        )
        reservation = await self._admission.reserve(command, run_id=candidate_run_id)
        run_id = reservation.run_id
        existing_state = await self._journal.load_run(run_id)
        profile_ref = None
        if existing_state is not None and existing_state.profile_id is not None:
            profile = self._resolve_state_profile(existing_state)
            profile_ref = ProfileRef(
                profile_id=existing_state.profile_id,
                version=existing_state.profile_version or "",
            )
        command = self._create_command(
            identity,
            request,
            run_id,
            profile=profile,
            profile_ref=profile_ref,
        )
        admission = await self._admission.get_admission(run_id)
        try:
            await self._require_current_delegation(identity, request.session_id, run_id)
        except SessionAccessDenied:
            if admission is not None and await self._journal.load_run(run_id) is None:
                await self._admission.mark_admission_failed(
                    run_id,
                    failure_code="delegation_unavailable",
                )
            raise
        if admission is not None and admission.phase is AdmissionPhase.ADMISSION_FAILED:
            raise SessionAdmissionFailed(
                f"admission {run_id!r} failed with {admission.failure_code or 'unknown'}"
            )

        async with self._run_lock(run_id):
            task = self._tasks.get(run_id)
            if task is not None and not task.done():
                if accept_only:
                    return await self._accepted_view(request.session_id, run_id, task)
                return await asyncio.shield(task)
            if task is not None:
                self._forget_task(run_id, task)
            state = await self._journal.load_run(run_id)
            if state is not None:
                if state.status not in TERMINAL_RUN_STATUSES:
                    if accept_only:
                        return await self._accepted_view(request.session_id, run_id, None)
                    raise SessionBusy(f"run {run_id!r} is durable but not terminal")
                if accept_only:
                    return SessionRunView(
                        session_id=request.session_id,
                        run_id=run_id,
                        state=state,
                        steps=await self._journal.list_steps(run_id),
                    )
                return await self._restore_outcome(request.session_id, state)

            admission = await self._admission.get_admission(run_id)
            if admission is None:
                raise AdmissionUnavailable(
                    f"admission {run_id!r} predates durable Session history and cannot be replayed"
                )
            if admission.phase is AdmissionPhase.ADMISSION_FAILED:
                raise SessionAdmissionFailed(
                    f"admission {run_id!r} failed with {admission.failure_code or 'unknown'}"
                )
            if admission.phase is AdmissionPhase.RUN_CREATED:
                await self._admission.mark_admission_failed(
                    run_id,
                    failure_code="run_state_missing",
                )
                raise AdmissionUnavailable(f"admission {run_id!r} has no matching RunState")

            admission_reserved = False
            try:
                if self._run_admission is not None:
                    # Reserve only when this call is about to start a *new* Run; the
                    # slot is released by ``_forget_task`` once the task finishes.
                    self._run_admission.reserve("interactive")
                    admission_reserved = True
                recorded_attempt = self._transcript.attempt_for_run(request.session_id, run_id)
                retry_attempt: TranscriptAttempt | None = None
                if retry_of_run_id is not None and recorded_attempt is None:
                    retry_attempt = await self._retry_attempt(
                        identity,
                        request,
                        retry_of_run_id,
                    )
                retry_turn_id = (
                    recorded_attempt.turn_id
                    if recorded_attempt is not None
                    else retry_attempt.turn_id
                    if retry_attempt is not None
                    else None
                )
                if retry_turn_id == run_id:
                    # A first attempt stores no turn id; keep recovery replays byte-identical.
                    retry_turn_id = None
                if admission.history_version is None:
                    snapshot = await self._history_snapshot(
                        identity,
                        request.session_id,
                        exclude_run_id=run_id,
                        exclude_turn_id=retry_turn_id,
                    )
                    admission = await self._admission.freeze_history(
                        run_id,
                        history_version=snapshot.version,
                        history_refs=snapshot.refs,
                    )
                else:
                    snapshot = await self._read_admission_history(
                        identity,
                        request.session_id,
                        admission,
                    )
                history = snapshot.messages
                continuations = snapshot.continuations
                resolved_references: tuple[ResolvedReference, ...] = ()
                if request.input.references:
                    # Resolve on every attempt, including crash replays: the Run
                    # about to be (re)created must project the currently authorized
                    # content, matching the recovery path in ``_start_resume_task``.
                    resolved_references = await self._resolve_input_references(identity, request)
                    if self._attachment_linker is not None:
                        await self._attachment_linker.link_attachments(
                            identity=identity,
                            session_id=request.session_id,
                            run_id=run_id,
                            entry_id=f"{run_id}:user",
                            references=request.input.references,
                        )
                await self._transcript.append_committed_async(
                    request.session_id,
                    TranscriptEntry(
                        entry_id=f"{run_id}:user",
                        run_id=run_id,
                        role=MessageRole.USER,
                        content=request.input.text,
                        turn_id=retry_turn_id,
                        retry_of_run_id=retry_of_run_id,
                        references=request.input.references,
                        display=tuple(item.display for item in resolved_references),
                    ),
                    committed_at=self._clock(),
                    expected_previous_run_id=retry_of_run_id,
                )
                await self._admission.mark_user_recorded(run_id)
                session_history_access = _SessionHistoryAccess(
                    self,
                    identity=identity,
                    session_id=request.session_id,
                    run_id=run_id,
                    history=history,
                )
                task = asyncio.create_task(
                    self._execute(
                        command,
                        history=history,
                        continuations=continuations,
                        session_history_access=session_history_access,
                        input_references=input_reference_projections(resolved_references),
                    )
                )
            except BaseException as error:
                if self._run_admission is not None and admission_reserved:
                    self._run_admission.release("interactive")
                state = await self._journal.load_run(run_id)
                if state is None and isinstance(error, RunCapacityExceeded):
                    await self._admission.mark_admission_failed(
                        run_id,
                        failure_code="run_capacity_exceeded",
                    )
                elif state is None and isinstance(error, HistoryReferenceUnavailable):
                    await self._admission.mark_admission_failed(
                        run_id,
                        failure_code="history_reference_unavailable",
                    )
                elif state is None and isinstance(error, SessionAccessDenied):
                    await self._admission.mark_admission_failed(
                        run_id,
                        failure_code="delegation_unavailable",
                    )
                elif state is None and isinstance(error, TranscriptConflict):
                    await self._admission.mark_admission_failed(
                        run_id,
                        failure_code="transcript_entry_conflict",
                    )
                elif state is None and isinstance(error, RetryRejected):
                    await self._admission.mark_admission_failed(
                        run_id,
                        failure_code=f"retry_rejected:{error.reason}",
                    )
                elif state is None and isinstance(error, RetryAttemptConflict):
                    await self._admission.mark_admission_failed(
                        run_id,
                        failure_code="retry_attempt_conflict",
                    )
                elif state is None and isinstance(error, MessageReferenceRejected):
                    await self._admission.mark_admission_failed(
                        run_id,
                        failure_code=f"reference_rejected:{error.reason}",
                    )
                await self._admission.complete(
                    command.actor,
                    run_id=run_id,
                    terminal=state is not None and state.status in TERMINAL_RUN_STATUSES,
                    run_missing=state is None,
                )
                raise
            self._tasks[run_id] = task
            if self._run_admission is not None:
                self._run_slots[run_id] = "interactive"
            task.add_done_callback(lambda completed: self._forget_task(run_id, completed))
        if accept_only:
            return await self._accepted_view(request.session_id, run_id, task)
        return await asyncio.shield(task)

    async def _accepted_view(
        self,
        session_id: str,
        run_id: str,
        task: asyncio.Task[RunOutcome] | None,
    ) -> SessionRunView:
        """Wait only for Runtime's first committed state, never for its result."""

        while True:
            state = await self._journal.load_run(run_id)
            if state is not None:
                return SessionRunView(
                    session_id=session_id,
                    run_id=run_id,
                    state=state,
                    steps=await self._journal.list_steps(run_id),
                )
            if task is not None and task.done():
                task.result()
                raise SessionAdmissionFailed("Runtime finished without a committed Run state")
            await asyncio.sleep(0)

    async def fail_admission(
        self,
        identity: AuthenticatedIdentity,
        run_id: str,
    ) -> AdmissionState:
        owner = await self._admission.owner_for_run(run_id)
        if (
            owner is None
            or owner.owner_ref != identity.owner_ref
            or owner.tenant_id != identity.tenant_id
        ):
            raise SessionAccessDenied("admission does not exist in the actor's session scope")
        self._require_session(identity, owner.require_session_id())
        await self._require_current_delegation(identity, owner.require_session_id(), run_id)
        async with self._run_lock(run_id):
            task = self._tasks.get(run_id)
            if task is not None and not task.done():
                raise SessionBusy(f"run {run_id!r} is currently being admitted")
            if await self._journal.load_run(run_id) is not None:
                raise SessionBusy(f"run {run_id!r} already exists and cannot be abandoned")
            admission = await self._admission.get_admission(run_id)
            if admission is not None and admission.phase is AdmissionPhase.RUN_CREATED:
                raise AdmissionUnavailable(f"admission {run_id!r} has no matching RunState")
            await self._admission.mark_admission_failed(
                run_id,
                failure_code="owner_abandoned",
            )
            failed = await self._admission.get_admission(run_id)
            if failed is None:
                raise AdmissionUnavailable(f"admission {run_id!r} disappeared after failure")
            return failed

    async def resume_run(
        self,
        identity: AuthenticatedIdentity,
        run_id: str,
        request: RunRequest,
        *,
        policy: RecoveryPolicy | None = None,
    ) -> RunOutcome:
        """Resume an owned Run with the original request and freshly resolved identity."""

        self._require_execution_right()
        owner = await self._admission.owner_for_run(run_id)
        if owner is None or not owner.same_execution_identity(
            identity.actor(session_id=owner.require_session_id())
        ):
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        owner_session_id = owner.require_session_id()
        self._require_session(identity, owner_session_id)
        await self._require_current_delegation(identity, owner_session_id, run_id)
        if request.session_id != owner_session_id:
            raise SessionAccessDenied("resume request does not match the Run session")
        await self._admission.verify_request(
            run_id,
            request,
            identity.actor(session_id=owner_session_id),
        )

        task = self._tasks.get(run_id)
        if task is not None and not task.done():
            return await asyncio.shield(task)
        if task is not None:
            self._forget_task(run_id, task)

        state = await self._journal.load_run(run_id)
        if state is None:
            raise RuntimeError(f"run {run_id!r} has no durable RunState")
        if state.status in TERMINAL_RUN_STATUSES:
            return await self._restore_outcome(owner_session_id, state)

        task = await self._start_resume_task(
            identity,
            run_id,
            request,
            state,
            policy=policy,
        )
        return await asyncio.shield(task)

    async def _start_resume_task(
        self,
        identity: AuthenticatedIdentity,
        run_id: str,
        request: RunRequest,
        state: RunState,
        *,
        policy: RecoveryPolicy | None = None,
    ) -> asyncio.Task[RunOutcome]:
        owner_session_id = request.session_id
        command = self._create_command(
            identity,
            request,
            run_id,
            profile=self._resolve_state_profile(state),
            profile_ref=(
                None
                if state.profile_id is None
                else ProfileRef(
                    profile_id=state.profile_id,
                    version=state.profile_version or "",
                )
            ),
        )
        snapshot = await self._history_for_run(identity, owner_session_id, run_id)
        history = snapshot.messages
        # References are re-resolved (and re-authorized) on recovery: content that
        # was readable when the Run was admitted must not keep flowing after the
        # source was renamed, edited, deleted, or revoked.
        resolved_references = await self._resolve_input_references(identity, request)
        session_history_access = _SessionHistoryAccess(
            self,
            identity=identity,
            session_id=owner_session_id,
            run_id=run_id,
            history=history,
        )
        task = asyncio.create_task(
            self._resume(
                command,
                history=history,
                continuations=snapshot.continuations,
                policy=policy,
                session_history_access=session_history_access,
                input_references=input_reference_projections(resolved_references),
            )
        )
        self._tasks[run_id] = task
        task.add_done_callback(lambda completed: self._forget_task(run_id, completed))
        return task

    async def recover_run(
        self,
        identity: AuthenticatedIdentity,
        run_id: str,
        *,
        policy: RecoveryPolicy | None = None,
    ) -> bool:
        """Dispatch Runtime recovery for an unfinished, currently idle Run.

        Re-verifies the Run owner against the current trusted identity and
        delegation, restores the *admitted* request from durable admission
        facts, then starts the shared Runtime resume path without blocking the
        supervision loop.  Returns whether a recovery was started.
        """

        if not self._execution_ready():
            return False
        snapshot = await self._journal.load_run(run_id)
        if snapshot is None or snapshot.status in TERMINAL_RUN_STATUSES:
            return False
        if snapshot.run_kind == "task":
            return await self._recover_task_run(run_id, snapshot, policy=policy)
        if snapshot.run_kind != "conversation":
            return False
        owner = await self._admission.owner_for_run(run_id)
        if owner is None:
            return False
        session_id = owner.require_session_id()
        actor = identity.actor(session_id=session_id)
        if not owner.same_execution_identity(actor):
            return False
        self._require_session(identity, session_id)
        await self._require_current_delegation(identity, session_id, run_id)
        async with self._run_lock(run_id):
            task = self._tasks.get(run_id)
            if task is not None and not task.done():
                return False
            if task is not None:
                self._forget_task(run_id, task)
            state = await self._journal.load_run(run_id)
            if state is None or state.status in TERMINAL_RUN_STATUSES:
                return False
            admission = await self._admission.get_admission(run_id)
            request = await self._admission.request_for_run(run_id)
            if (
                admission is None
                or admission.phase is AdmissionPhase.RESERVED
                or request is None
                or request.session_id != session_id
            ):
                return False
            if not any(
                entry.run_id == run_id and entry.role is MessageRole.USER
                for entry in self._transcript.snapshot(session_id)
            ):
                return False
            await self._admission.verify_request(run_id, request, actor)
            await self._start_resume_task(identity, run_id, request, state, policy=policy)
            return True

    async def start_reserved_task_run(self, run_id: str) -> bool:
        """Start execution for a Run already reserved by Task Query dispatch.

        Dispatch persists the RUN_BOUND Query and its QUEUED Run as one durable
        handoff; execution must still revalidate that binding and the trusted
        context through the shared start path before the Runtime starts.
        The execution gate keeps this entry closed after lease loss or shutdown.
        """

        if not self._execution_ready():
            return False
        state = await self._journal.load_run(run_id)
        if state is None or state.run_kind != "task":
            raise JournalError(f"reserved Task Run {run_id!r} is not a durable task Run")
        return await self._recover_task_run(run_id, state, policy=None, start_fresh=True)

    async def settle_unstarted_task_run(self, run_id: str, *, reason_code: str) -> RunState | None:
        """Settle a Task Run that was reserved but provably never started.

        A restart loses in-process one-time model authorization.  The QUEUED
        reservation would otherwise occupy a Task Query queue slot forever, so
        the Host settles exactly that case; every other Run is left alone.
        """

        if self._task_queries is None:
            return None
        async with self._run_lock(run_id):
            task = self._tasks.get(run_id)
            if task is not None and not task.done():
                return None
            if task is not None:
                self._forget_task(run_id, task)
            state = await self._journal.load_run(run_id)
            if state is None:
                return None
            query_id = await self._task_query_id_for_run(run_id)
            if query_id is None:
                return None
            record = await self._task_queries.get_by_id(query_id)
            if (
                record is None
                or record.receipt.run_id != run_id
                or record.receipt.status is not TaskQueryStatus.RUN_BOUND
            ):
                return None
            return await self._runtime.settle_unstarted_task(run_id, reason_code=reason_code)

    async def _recover_task_run(
        self,
        run_id: str,
        state: RunState,
        *,
        policy: RecoveryPolicy | None,
        start_fresh: bool = False,
    ) -> bool:
        """Recover a Task Run from its durable Query binding.

        ``recover_run`` keeps the existing resume semantics for a bound Task Run.
        The Host dispatch entry passes ``start_fresh`` so a fresh dispatch
        reservation (QUEUED, checkpoint strategy ``task-reservation``) starts
        through the Runtime's reserved-task entry instead of the loop-checkpoint
        resume path, which only applies to an already-started Run. Task Runs live
        outside Session admission, so the trusted Task Query authority is
        revalidated by the configured context factory instead.
        """

        if self._task_queries is None or self._task_context_factory is None:
            return False
        async with self._run_lock(run_id):
            task = self._tasks.get(run_id)
            if task is not None and not task.done():
                return False
            if task is not None:
                self._forget_task(run_id, task)
            query_id = await self._task_query_id_for_run(run_id)
            if query_id is None:
                return False
            record = await self._task_queries.get_by_id(query_id)
            if (
                record is None
                or record.receipt.run_id != run_id
                or record.receipt.status is not TaskQueryStatus.RUN_BOUND
            ):
                return False
            start = await self._task_queries.load_run_start(query_id)
            if start is None or start != TaskRunStart.from_query(
                query_id=query_id, request=record.request
            ):
                return False
            context = await self._task_context_factory(record.authority, start, run_id)
            if context is None:
                return False
            profile = self._resolve_state_profile(state)
            if self._run_admission is not None:
                # Background Runs draw from their own simultaneous-Run pool; when
                # the pool is full the dispatch loop retries this query later.
                self._run_admission.reserve("background")
            try:
                scope = self._task_run_scope_factory(context)
                if scope is None:
                    if self._run_admission is not None:
                        self._run_admission.release("background")
                    return False
                with scope:
                    if start_fresh and state.status is RunStatus.QUEUED:
                        task = asyncio.create_task(
                            self._start_task_run(start, context, profile=profile)
                        )
                    else:
                        task = asyncio.create_task(
                            self._resume_task_run(start, context, profile=profile, policy=policy)
                        )
            except BaseException:
                if self._run_admission is not None:
                    self._run_admission.release("background")
                raise
            self._tasks[run_id] = task
            if self._run_admission is not None:
                self._run_slots[run_id] = "background"
            task.add_done_callback(lambda completed: self._forget_task(run_id, completed))
            return True

    async def _start_task_run(
        self,
        start: TaskRunStart,
        context: ExecutionContext,
        *,
        profile: Profile | None,
    ) -> RunOutcome:
        try:
            return await self._runtime.run_task(start, context, profile=profile)
        finally:
            self._task_context_cleanup()

    async def _resume_task_run(
        self,
        start: TaskRunStart,
        context: ExecutionContext,
        *,
        profile: Profile | None,
        policy: RecoveryPolicy | None,
    ) -> RunOutcome:
        try:
            return await self._runtime.resume_task(
                start,
                context,
                profile=profile,
                policy=policy,
            )
        finally:
            self._task_context_cleanup()

    async def _task_query_id_for_run(self, run_id: str) -> str | None:
        for event in reversed(await self._journal.list_events(run_id)):
            if event.event_type != EventType.RUN_RESERVED:
                continue
            if event.payload.get("run_kind") != "task":
                continue
            query_id = event.payload.get("query_id")
            if isinstance(query_id, str) and query_id:
                return query_id
        return None

    async def resolve_admission(self, run_id: str) -> str | None:
        """Settle one durable admission using the existing admission protocol."""

        admission = await self._admission.get_admission(run_id)
        if admission is None or admission.phase is AdmissionPhase.ADMISSION_FAILED:
            return None if admission is None else admission.phase.value
        task = self._tasks.get(run_id)
        if task is not None and not task.done():
            return admission.phase.value
        owner = await self._admission.owner_for_run(run_id)
        if owner is None:
            return None
        state = await self._journal.load_run(run_id)
        if state is not None:
            await self._admission.complete(
                owner,
                run_id=run_id,
                terminal=state.status in TERMINAL_RUN_STATUSES,
                run_missing=False,
            )
            return AdmissionPhase.RUN_CREATED.value
        if admission.phase is AdmissionPhase.RUN_CREATED:
            await self._admission.mark_admission_failed(run_id, failure_code="run_state_missing")
            return AdmissionPhase.ADMISSION_FAILED.value
        if admission.phase is AdmissionPhase.RESERVED:
            recorded = any(
                entry.run_id == run_id and entry.role is MessageRole.USER
                for entry in self._transcript.snapshot(owner.require_session_id())
            )
            if recorded:
                await self._admission.mark_user_recorded(run_id)
                return AdmissionPhase.USER_RECORDED.value
        return admission.phase.value

    async def recover_admission(
        self,
        identity: AuthenticatedIdentity,
        run_id: str,
    ) -> bool:
        """Advance a durable admission that never produced a RunState.

        Reuses the original admitted request and the admission-frozen history,
        mirroring the accepted-start protocol.  Returns whether execution was
        started.
        """

        if not self._execution_ready():
            return False
        owner = await self._admission.owner_for_run(run_id)
        if owner is None:
            return False
        session_id = owner.require_session_id()
        actor = identity.actor(session_id=session_id)
        if not owner.same_execution_identity(actor):
            return False
        self._require_session(identity, session_id)
        await self._require_current_delegation(identity, session_id, run_id)
        async with self._run_lock(run_id):
            task = self._tasks.get(run_id)
            if task is not None and not task.done():
                return False
            if task is not None:
                self._forget_task(run_id, task)
            if await self._journal.load_run(run_id) is not None:
                return False
            admission = await self._admission.get_admission(run_id)
            if admission is None or admission.phase not in {
                AdmissionPhase.RESERVED,
                AdmissionPhase.USER_RECORDED,
            }:
                return False
            request = await self._admission.request_for_run(run_id)
            if request is None:
                await self._admission.mark_admission_failed(
                    run_id,
                    failure_code="request_unavailable",
                )
                return False
            if request.session_id != session_id:
                return False
            user_entry = next(
                (
                    entry
                    for entry in self._transcript.snapshot(session_id)
                    if entry.run_id == run_id and entry.role is MessageRole.USER
                ),
                None,
            )
            if user_entry is None:
                return False
            await self._admission.verify_request(run_id, request, actor)
            command = self._create_command(
                identity,
                request,
                run_id,
                profile=self._resolve_request_profile(request),
            )
            if admission.phase is AdmissionPhase.RESERVED:
                await self._admission.mark_user_recorded(run_id)
            try:
                snapshot = await self._history_for_run(identity, session_id, run_id)
            except HistoryReferenceUnavailable:
                await self._admission.mark_admission_failed(
                    run_id,
                    failure_code="history_reference_unavailable",
                )
                return False
            session_history_access = _SessionHistoryAccess(
                self,
                identity=identity,
                session_id=session_id,
                run_id=run_id,
                history=snapshot.messages,
            )
            task = asyncio.create_task(
                self._execute(
                    command,
                    history=snapshot.messages,
                    continuations=snapshot.continuations,
                    session_history_access=session_history_access,
                )
            )
            self._tasks[run_id] = task
            task.add_done_callback(lambda completed: self._forget_task(run_id, completed))
            return True

    async def resume_agent_run(
        self,
        identity: AuthenticatedIdentity,
        run_id: str,
        *,
        command_id: str,
        session_id: str | None = None,
        agent_profile_ref: str,
        expected_state_version: int | None = None,
        policy: RecoveryPolicy | None = None,
    ) -> RunOutcome:
        """Rebuild the fixed browser request from the Run's durable facts."""

        self._require_execution_right()
        owner = await self._admission.owner_for_run(run_id)
        if owner is None or not owner.same_execution_identity(
            identity.actor(session_id=owner.require_session_id())
        ):
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        owner_session_id = owner.require_session_id()
        if session_id is not None and session_id != owner_session_id:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        self._require_session(identity, owner_session_id)
        await self._require_current_delegation(identity, owner_session_id, run_id)
        command_digest = digest_json(
            {
                "run_id": run_id,
                "session_id": owner_session_id,
                "agent_profile_ref": agent_profile_ref,
                "expected_state_version": expected_state_version,
            }
        )
        async with self._run_lock(run_id):
            prior = await self._journal.load_resume_receipt(command_id)
            if prior is not None:
                if prior.run_id != run_id or prior.command_digest != command_digest:
                    raise CommandReplayConflict(
                        f"command_id {command_id!r} was reused with different content"
                    )
                if prior.phase == "completed":
                    return await self._replay_completed_receipt(owner_session_id, prior.state)
                current = await self._journal.load_run(run_id)
                if current is None:
                    raise AdmissionUnavailable("claimed Resume RunState is unavailable")
                return await self._resume_outcome_snapshot(current)

            state = await self._journal.load_run(run_id)
            if state is None:
                raise SessionAccessDenied("run does not exist in the actor's session scope")
            if expected_state_version is not None and state.state_version != expected_state_version:
                raise CommandVersionConflict(
                    run_id=run_id,
                    expected=expected_state_version,
                    actual=state.state_version,
                )
            claim = ResumeCommandReceipt(
                command_id=command_id,
                command_digest=command_digest,
                run_id=run_id,
                state=state,
                phase="claimed",
            )
            try:
                receipt, claimed = await self._journal.claim_resume_receipt(claim)
            except JournalError as error:
                if "different content" in str(error):
                    raise CommandReplayConflict(str(error)) from error
                raise
            if not claimed:
                if receipt.phase == "completed":
                    return await self._replay_completed_receipt(owner_session_id, receipt.state)
                current = await self._journal.load_run(run_id)
                if current is None:
                    raise AdmissionUnavailable("claimed Resume RunState is unavailable")
                return await self._resume_outcome_snapshot(current)

            request = await self._admission.request_for_run(run_id)
            if request is None or request.session_id != owner_session_id:
                raise AdmissionUnavailable("original request is unavailable for resume")
            user_entry = next(
                (
                    entry
                    for entry in self._transcript.snapshot(owner_session_id)
                    if entry.run_id == run_id and entry.role is MessageRole.USER
                ),
                None,
            )
            if user_entry is None:
                raise AdmissionUnavailable("original user entry is unavailable for resume")
            outcome = await self.resume_run(identity, run_id, request, policy=policy)
            completed = ResumeCommandReceipt(
                command_id=command_id,
                command_digest=command_digest,
                run_id=run_id,
                state=outcome.state,
                phase="completed",
            )
            await self._journal.complete_resume_receipt(completed)
            return outcome

    async def answer_question(
        self,
        identity: AuthenticatedIdentity,
        run_id: str,
        *,
        command_id: str,
        question_id: str,
        answers: tuple[UserInputAnswer, ...],
        agent_profile_ref: str,
        expected_state_version: int,
        session_id: str | None = None,
        policy: RecoveryPolicy | None = None,
    ) -> tuple[RunOutcome, UserInputCommandReceipt]:
        """Commit one owned answer, then drive the original Run to continue."""

        owner = await self._admission.owner_for_run(run_id)
        if owner is None or not owner.same_execution_identity(
            identity.actor(session_id=owner.require_session_id())
        ):
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        owner_session_id = owner.require_session_id()
        if session_id is not None and session_id != owner_session_id:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        self._require_session(identity, owner_session_id)
        await self._require_current_delegation(identity, owner_session_id, run_id)

        command = SubmitUserInputCommand(
            command_id=command_id,
            expected_state_version=expected_state_version,
            actor=identity.actor(session_id=owner_session_id),
            run_id=run_id,
            question_id=question_id,
            answers=answers,
        )
        receipt = await self._commands.submit_user_input(command)
        question = await self._journal.load_question(question_id)
        await self._commit_answer_turn(owner_session_id, run_id, question, answers)
        outcome = await self.resume_agent_run(
            identity,
            run_id,
            command_id=f"{command_id}:resume",
            session_id=owner_session_id,
            agent_profile_ref=agent_profile_ref,
            policy=policy,
        )
        return outcome, receipt

    async def pending_question(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
    ) -> AskUserQuestion | None:
        """Return the owned Run's pending question, if it is still waiting for input."""

        owner = await self._admission.owner_for_run(run_id)
        if owner is None or not owner.same_execution_identity(
            identity.actor(session_id=owner.require_session_id())
        ):
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        owner_session_id = owner.require_session_id()
        if owner_session_id != session_id:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        self._require_session(identity, owner_session_id)
        state = await self._journal.load_run(run_id)
        if state is None or state.pending_question_ref is None:
            return None
        question = await self._journal.load_question(state.pending_question_ref)
        if question is None or question.run_id != run_id:
            return None
        return question

    async def approval_detail(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
        approval_id: str,
    ) -> ApprovalRequest:
        """Return one owned Run's approval record for the public detail view."""

        owner = await self._admission.owner_for_run(run_id)
        if owner is None or not owner.same_execution_identity(
            identity.actor(session_id=owner.require_session_id())
        ):
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        owner_session_id = owner.require_session_id()
        if owner_session_id != session_id:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        self._require_session(identity, owner_session_id)
        approval = await self._journal.load_approval(approval_id)
        if approval is None or approval.run_id != run_id or approval.session_id != owner_session_id:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        try:
            validate_approval_actor(approval, identity.actor(session_id=owner_session_id))
        except ApprovalCommandError as exc:
            raise SessionAccessDenied("run does not exist in the actor's session scope") from exc
        return approval

    async def _replay_completed_receipt(self, session_id: str, state: RunState) -> RunOutcome:
        """Replay the recorded Resume response; only terminal Runs own a RunResult."""

        if state.status in TERMINAL_RUN_STATUSES:
            return await self._restore_outcome(session_id, state)
        return await self._resume_outcome_snapshot(state)

    async def _resume_outcome_snapshot(self, state: RunState) -> RunOutcome:
        return RunOutcome(
            state=state,
            result=await self._journal.load_run_result(state.run_id),
            final_answer=await self._journal.load_final_answer(state.run_id),
            events=await self._journal.list_events(state.run_id),
            observations=(),
            steps=await self._journal.list_steps(state.run_id),
            model_requests=(),
            snapshots=(),
        )

    async def reconcile_run(
        self,
        identity: AuthenticatedIdentity,
        run_id: str,
        request: RunRequest,
        *,
        command_id: str,
        expected_state_version: int,
        outcome: ReconciliationOutcome | None = None,
        output: Mapping[str, object] | None = None,
        policy: RecoveryPolicy | None = None,
    ) -> RunOutcome:
        """Reconcile one owned pending Invocation, then resume through Runtime."""

        self._require_execution_right()
        owner = await self._admission.owner_for_run(run_id)
        if owner is None or not owner.same_execution_identity(
            identity.actor(session_id=owner.require_session_id())
        ):
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        owner_session_id = owner.require_session_id()
        self._require_session(identity, owner_session_id)
        await self._require_current_delegation(identity, owner_session_id, run_id)
        if request.session_id != owner_session_id:
            raise SessionAccessDenied("reconciliation request does not match the Run session")
        await self._admission.verify_request(
            run_id,
            request,
            identity.actor(session_id=owner_session_id),
        )
        state = await self._journal.load_run(run_id)
        if state is None:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        invocation_id = state.pending_invocation_ref
        if invocation_id is None:
            replay = next(
                (
                    event
                    for event in reversed(await self._journal.list_events(run_id))
                    if event.event_type == EventType.TOOL_RECONCILED
                    and event.payload.get("command_id") == command_id
                ),
                None,
            )
            if replay is None or replay.invocation_id is None:
                raise SessionAccessDenied("run has no pending invocation to reconcile")
            invocation_id = replay.invocation_id

        task = self._tasks.get(run_id)
        if task is not None and not task.done():
            return await asyncio.shield(task)
        if task is not None:
            self._forget_task(run_id, task)

        command = self._create_command(
            identity,
            request,
            run_id,
            profile=self._resolve_state_profile(state),
            profile_ref=(
                None
                if state.profile_id is None
                else ProfileRef(
                    profile_id=state.profile_id,
                    version=state.profile_version or "",
                )
            ),
        )
        reconciliation = ReconcileInvocationCommand(
            command_id=command_id,
            expected_state_version=expected_state_version,
            actor=identity.actor(session_id=owner_session_id),
            run_id=run_id,
            invocation_id=invocation_id,
            outcome=outcome,
            output=output,
        )
        snapshot = await self._history_for_run(identity, owner_session_id, run_id)
        history = snapshot.messages
        session_history_access = _SessionHistoryAccess(
            self,
            identity=identity,
            session_id=owner_session_id,
            run_id=run_id,
            history=history,
        )
        task = asyncio.create_task(
            self._resume(
                command,
                history=history,
                continuations=snapshot.continuations,
                policy=policy,
                reconciliation=reconciliation,
                session_history_access=session_history_access,
            )
        )
        self._tasks[run_id] = task
        task.add_done_callback(lambda completed: self._forget_task(run_id, completed))
        return await asyncio.shield(task)

    async def cancel_run(
        self,
        identity: AuthenticatedIdentity,
        run_id: str,
        *,
        session_id: str | None = None,
        command_id: str,
        expected_state_version: int,
    ) -> RunState:
        owner = await self._admission.owner_for_run(run_id)
        if owner is None or not can_cancel_run(
            owner, identity.actor(session_id=owner.require_session_id())
        ):
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        owner_session_id = owner.require_session_id()
        if session_id is not None and session_id != owner_session_id:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        self._require_session(identity, owner_session_id)
        await self._require_current_delegation(identity, owner_session_id, run_id)
        state = await self._journal.load_run(run_id)
        if state is None:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        profile = self._resolve_state_profile(state)
        context = identity.execution_context(
            run_id=run_id,
            trace_id=self._id_factory("trace"),
            session_id=owner_session_id,
        )
        if state.profile_id is not None:
            context = replace(
                context,
                profile_id=state.profile_id,
                profile_version=state.profile_version,
            )
        command = CancelRunCommand(
            command_id=command_id,
            expected_state_version=expected_state_version,
            actor=identity.actor(session_id=owner_session_id),
            run_id=run_id,
        )
        if state.status is RunStatus.WAITING_CHILD:
            return await self._commands.cancel(command, context=context, profile=profile)
        return await self._commands.cancel(command)

    async def pause_run(
        self,
        identity: AuthenticatedIdentity,
        run_id: str,
        *,
        session_id: str | None = None,
        command_id: str,
        expected_state_version: int,
    ) -> RunState:
        owner = await self._admission.owner_for_run(run_id)
        if owner is None or not can_pause_run(
            owner, identity.actor(session_id=owner.require_session_id())
        ):
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        owner_session_id = owner.require_session_id()
        if session_id is not None and session_id != owner_session_id:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        self._require_session(identity, owner_session_id)
        await self._require_current_delegation(identity, owner_session_id, run_id)
        state = await self._journal.load_run(run_id)
        if state is None:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        command = PauseRunCommand(
            command_id=command_id,
            expected_state_version=expected_state_version,
            actor=identity.actor(session_id=owner_session_id),
            run_id=run_id,
        )
        return await self._commands.pause(command)

    async def approve_run(
        self,
        identity: AuthenticatedIdentity,
        run_id: str,
        *,
        session_id: str | None = None,
        approval_id: str,
        command_id: str,
        expected_state_version: int,
        decision: ApprovalDecision,
    ) -> ApprovalCommandReceipt:
        owner = await self._admission.owner_for_run(run_id)
        if owner is None or owner.tenant_id != identity.tenant_id:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        approval = await self._journal.load_approval(approval_id)
        owner_session_id = owner.require_session_id()
        if session_id is not None and session_id != owner_session_id:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        if approval is None or approval.run_id != run_id or approval.session_id != owner_session_id:
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        self._require_session(identity, owner_session_id)
        try:
            validate_approval_actor(approval, identity.actor(session_id=owner_session_id))
        except ApprovalCommandError as exc:
            raise SessionAccessDenied("run does not exist in the actor's session scope") from exc
        return await self._commands.submit_approval(
            SubmitApprovalCommand(
                command_id=command_id,
                expected_state_version=expected_state_version,
                actor=identity.actor(session_id=owner_session_id),
                run_id=run_id,
                approval_id=approval_id,
                decision=decision,
            )
        )

    async def approve_task_run(
        self,
        run_id: str,
        *,
        approval_id: str,
        command_id: str,
        expected_state_version: int,
        decision: ApprovalDecision,
    ) -> ApprovalCommandReceipt:
        """Decide a pending approval on an independent task Run.

        A task Run has no Session; its trusted identity comes from the durable
        Task Query record admitted by the Host. After the decision is committed
        the Run continues through the same recovery entry as a reserved task Run.
        """

        if self._task_queries is None:
            raise SessionAccessDenied("run does not exist in the task Run scope")
        state = await self._journal.load_run(run_id)
        if state is None or state.run_kind != "task":
            raise SessionAccessDenied("run does not exist in the task Run scope")
        approval = await self._journal.load_approval(approval_id)
        if approval is None or approval.run_kind != "task" or approval.run_id != run_id:
            raise SessionAccessDenied("run does not exist in the task Run scope")
        task_query_id = approval.task_query_id
        if task_query_id is None:
            raise SessionAccessDenied("run does not exist in the task Run scope")
        record = await self._task_queries.get_by_id(task_query_id)
        if record is None:
            raise SessionAccessDenied("run does not exist in the task Run scope")
        actor = CommandActor(
            principal_id=record.authority.principal_id,
            principal_kind=record.authority.principal_kind,
            authorization_subject_ref=record.authority.authorization_subject_ref,
            delegation_ref=record.authority.delegation_ref,
            tenant_id=record.authority.tenant_id,
            session_id=None,
            run_kind="task",
            task_query_id=task_query_id,
        )
        try:
            validate_approval_actor(approval, actor, task_query=record)
        except ApprovalCommandError as exc:
            raise SessionAccessDenied("run does not exist in the task Run scope") from exc
        receipt = await self._commands.submit_approval(
            SubmitApprovalCommand(
                command_id=command_id,
                expected_state_version=expected_state_version,
                actor=actor,
                run_id=run_id,
                approval_id=approval_id,
                decision=decision,
            )
        )
        if self._execution_ready():
            await self._recover_task_run(run_id, state, policy=None)
        return receipt

    async def list_runs(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
    ) -> tuple[SessionRunView, ...]:
        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        views: list[SessionRunView] = []
        actor = identity.actor(session_id=session_id)
        for run_id in await self._admission.list_run_ids(actor):
            state = await self._journal.load_run(run_id)
            admission = await self._admission.get_admission(run_id)
            if state is None:
                views.append(
                    SessionRunView(
                        session_id=session_id,
                        run_id=run_id,
                        state=None,
                        steps=(),
                        admission_phase=None if admission is None else admission.phase,
                        admission_failure_code=None
                        if admission is None
                        else admission.failure_code,
                    )
                )
                continue
            views.append(
                SessionRunView(
                    session_id=session_id,
                    run_id=run_id,
                    state=state,
                    steps=await self._journal.list_steps(run_id),
                    admission_phase=None if admission is None else admission.phase,
                    admission_failure_code=None if admission is None else admission.failure_code,
                )
            )
        return tuple(views)

    async def list_active_runs(
        self,
        identity: AuthenticatedIdentity,
        *,
        limit: int = 100,
    ) -> tuple[SessionRunView, ...]:
        """Runs of the authorized principal that have not reached a terminal status.

        The active set is inherently small, so this reads the Journal's unfinished
        Runs (indexed by status) instead of scanning Session history.
        """

        if limit < 1:
            raise ValueError("limit must be positive")
        # This is a principal-wide history read: a delegated actor must still
        # hold session:read and a current grant even when no Runs match.
        await self._require_current_search_delegation(identity)
        owners = await self._admission.unfinished_run_owners_for_owner(
            tenant_id=identity.tenant_id,
            owner_ref=identity.owner_ref,
        )
        states = await self._load_owned_run_states(owners)
        views: list[SessionRunView] = []
        for state in states:
            if len(views) >= limit:
                break
            owner = owners.get(state.run_id)
            if owner is None:
                continue
            session_id = owner.session_id
            if not session_id:
                # Session-less Task Runs have no Session projection; they must not
                # break the global active-run listing.
                continue
            # User-visible active Runs follow exactly the same resource policy as
            # a single Run read: the Session must still belong to the actor and
            # not be retention-expired, and the per-Run delegation check must pass.
            # Inaccessible candidates are omitted; they must never come back via
            # this list after a Session expires.
            session_owner = self._transcript.owner(session_id)
            if session_owner != (identity.owner_ref, identity.tenant_id):
                continue
            if self._session_expired(session_id):
                continue
            await self._require_delegated_read(identity, session_id, state.run_id)
            admission = await self._admission.get_admission(state.run_id)
            views.append(
                SessionRunView(
                    session_id=session_id,
                    run_id=state.run_id,
                    state=state,
                    steps=(),
                    admission_phase=None if admission is None else admission.phase,
                    admission_failure_code=None if admission is None else admission.failure_code,
                )
            )
        return tuple(views)

    async def list_active_run_ids_for_reconciliation(
        self, identity: AuthenticatedIdentity
    ) -> frozenset[str]:
        """Authoritative unfinished Run ids owned by the actor for lease safety.

        This is deliberately NOT the user-visible listing. Concurrency leases
        must remain held while an owned Run is unfinished even if its Session is
        retention-expired, a delegation was revoked, or it is a session-less
        Task Run. Applying read-policy filters here could release a live lease
        and over-admit concurrent work.
        """

        active: set[str] = set()
        owners = await self._admission.unfinished_run_owners_for_owner(
            tenant_id=identity.tenant_id,
            owner_ref=identity.owner_ref,
        )
        for state in await self._load_owned_run_states(owners):
            owner = owners.get(state.run_id)
            if owner is not None and owner.tenant_id == identity.tenant_id:
                active.add(state.run_id)
        return frozenset(active)

    async def list_owned_active_runs(
        self, identity: AuthenticatedIdentity, *, limit: int = 100
    ) -> tuple[SessionRunView, ...]:
        """Owner-scoped authoritative active Runs for trusted lifecycle/control callers.

        Unlike list_active_runs this intentionally does not apply retention or
        delegation read policy. It is only for account deletion cancellation and
        local control-plane inspection, never for direct user API projections.
        """

        if limit < 1:
            raise ValueError("limit must be positive")
        owners = await self._admission.unfinished_run_owners_for_owner(
            tenant_id=identity.tenant_id,
            owner_ref=identity.owner_ref,
        )
        states = await self._load_owned_run_states(owners)
        views: list[SessionRunView] = []
        for state in states:
            if len(views) >= limit:
                break
            owner = owners.get(state.run_id)
            if owner is None:
                continue
            session_id = owner.session_id
            if not session_id:
                continue
            admission = await self._admission.get_admission(state.run_id)
            views.append(
                SessionRunView(
                    session_id=session_id,
                    run_id=state.run_id,
                    state=state,
                    steps=(),
                    admission_phase=None if admission is None else admission.phase,
                    admission_failure_code=None if admission is None else admission.failure_code,
                )
            )
        return tuple(views)

    async def _load_owned_run_states(
        self, owners: Mapping[str, CommandActor]
    ) -> tuple[RunState, ...]:
        """Load only the unfinished states already scoped to one owner/tenant."""

        if not owners:
            return ()
        run_ids = tuple(owners)
        loader = getattr(self._journal, "load_runs", None)
        if callable(loader):
            loaded = await loader(run_ids)
            states = [loaded[run_id] for run_id in run_ids if run_id in loaded]
        else:
            states = []
            for run_id in run_ids:
                state = await self._journal.load_run(run_id)
                if state is not None:
                    states.append(state)
        return tuple(state for state in states if state.status not in TERMINAL_RUN_STATUSES)

    async def _authorize_run_read(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
    ) -> None:
        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id, run_id)
        owner = await self._admission.owner_for_run(run_id)
        if (
            owner is None
            or owner.require_session_id() != session_id
            or owner.owner_ref != identity.owner_ref
            or owner.tenant_id != identity.tenant_id
        ):
            raise SessionAccessDenied("run does not exist in the actor's session scope")

    async def list_events(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
        *,
        after: int = 0,
        limit: int | None = None,
    ) -> tuple[EventEnvelope, ...]:
        await self._authorize_run_read(identity, session_id, run_id)
        return await self._journal.list_events(run_id, after_sequence=after, limit=limit)

    async def get_run_view(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
    ) -> SessionRunView:
        """Read one Run's durable status without repairing or listing Session history."""

        await self._authorize_run_read(identity, session_id, run_id)
        state = await self._journal.load_run(run_id)
        admission = await self._admission.get_admission(run_id)
        return SessionRunView(
            session_id=session_id,
            run_id=run_id,
            state=state,
            steps=(),
            admission_phase=None if admission is None else admission.phase,
            admission_failure_code=None if admission is None else admission.failure_code,
        )

    async def authorize_inspector_list(self, identity: AuthenticatedIdentity) -> None:
        """Authorize a principal-wide Run list read (Inspector list page)."""

        await self._require_current_search_delegation(identity)

    async def authorize_inspector_run(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
    ) -> None:
        """Authorize one Inspector Run read without repair or mutation."""

        await self._authorize_run_read(identity, session_id, run_id)

    async def list_progress(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
    ) -> tuple[EventEnvelope, ...]:
        """Return bounded, process-local text deltas after the regular Run access check."""

        await self._authorize_run_read(identity, session_id, run_id)
        events = self._progress.get(run_id)
        if events is None:
            return ()
        self._progress.move_to_end(run_id)
        return tuple(events)

    async def get_transcript(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
    ) -> tuple[TranscriptEntry, ...]:
        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        # A transcript read is an explicit repair entry point: it may surface a
        # durable final answer whose assistant entry was lost to a transient
        # commit failure. Repair is write-free once state is healthy, and it is
        # not on the SSE/status hot path (those use get_run_view).
        await self._repair_session_state(session_id, publish_readable_events=False)
        return self._transcript.snapshot(session_id)

    async def get_transcript_page(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        *,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[tuple[TranscriptEntry, ...], bool]:
        """Read one bounded user/assistant page with targeted abnormal-only repair."""
        if offset < 0 or limit < 1:
            raise ValueError("offset must be non-negative and limit must be positive")
        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        await self._repair_session_state(session_id, publish_readable_events=False)
        pager = getattr(self._transcript, "snapshot_page", None)
        if callable(pager):
            page, has_more = pager(session_id, offset=offset, limit=limit)
            return tuple(page), bool(has_more)
        visible = [
            entry
            for entry in self._transcript.snapshot(session_id)
            if entry.role.value in {"user", "assistant"}
        ]
        return tuple(visible[offset : offset + limit]), offset + limit < len(visible)

    # -- Application events, session summaries and unread projections --------

    def _require_application_events(self) -> ApplicationEventSource:
        if self._application_events is None:
            raise ExecutionUnavailable("application event source is not configured")
        return self._application_events

    async def list_application_events(
        self,
        identity: AuthenticatedIdentity,
        *,
        after_sequence: int,
        limit: int,
        session_id: str | None = None,
    ) -> tuple[ApplicationEvent, ...]:
        """Owner-scoped incremental read of durable application events."""

        if after_sequence < 0 or not 1 <= limit <= 200:
            raise ValueError("event cursor and limit are outside supported bounds")
        if session_id is not None:
            self._require_session(identity, session_id)
            await self._require_delegated_read(identity, session_id)
        else:
            # The owner-wide stream spans every Session and Run of the caller.
            # A delegated actor must satisfy the same ``session:read`` scope and
            # current-grant revalidation as an explicit per-session read;
            # otherwise it would learn about Runs it was never authorized to
            # read. Summaries, active Run projections and event metadata are
            # all covered by this guard.
            await self._require_current_search_delegation(identity)
        return await self._require_application_events().list_application_events(
            tenant_id=identity.tenant_id,
            principal_id=identity.owner_ref,
            after_sequence=after_sequence,
            limit=limit,
            session_id=session_id,
        )

    async def application_event_position(self, identity: AuthenticatedIdentity) -> tuple[int, int]:
        """Return ``(head, earliest)`` positions visible to this owner."""

        # Positions are derived from the same owner-wide event surface as
        # ``list_application_events``; revalidate delegation before exposing
        # even the cursor/count metadata.
        await self._require_current_search_delegation(identity)
        source = self._require_application_events()
        head = await source.application_event_position(
            tenant_id=identity.tenant_id, principal_id=identity.owner_ref
        )
        earliest = await source.application_event_earliest_position(
            tenant_id=identity.tenant_id, principal_id=identity.owner_ref
        )
        return head, earliest

    async def list_session_summaries(
        self,
        identity: AuthenticatedIdentity,
        *,
        limit: int | None = None,
        after: tuple[str | None, str] | None = None,
    ) -> tuple[SessionSummaryView, ...]:
        """Session listing enriched with bounded live Run activity and unread projection."""

        summaries = await self.list_sessions(identity, limit=limit, after=after)
        session_ids = tuple(summary.session_id for summary in summaries)
        last_runs: dict[str, RunActivityProjection] = {}
        if self._run_projections is not None and session_ids:
            for offset in range(0, len(session_ids), 100):
                chunk = session_ids[offset : offset + 100]
                last_runs.update(
                    await self._run_projections.latest_runs_for_sessions(
                        tenant_id=identity.tenant_id,
                        principal_id=identity.owner_ref,
                        session_ids=chunk,
                    )
                )
        views: list[SessionSummaryView] = []
        terminal = {status.value for status in TERMINAL_RUN_STATUSES}
        read_states_batch = getattr(self._transcript, "read_states", None)
        read_states: dict[str, SessionReadState] = {}
        if callable(read_states_batch):
            for offset in range(0, len(session_ids), 100):
                chunk = session_ids[offset : offset + 100]
                read_states.update(
                    read_states_batch(
                        chunk,
                        tenant_id=identity.tenant_id,
                        principal_id=identity.owner_ref,
                    )
                )
        else:
            read_states = {
                session_id: self._transcript.read_state(
                    session_id,
                    tenant_id=identity.tenant_id,
                    principal_id=identity.owner_ref,
                )
                for session_id in session_ids
            }
        # list_sessions already checked ownership, retention, and current
        # delegation for every visible summary. Repeating those checks here
        # doubled owner/expiry/delegation queries on every snapshot request.
        for summary in summaries:
            last_run = last_runs.get(summary.session_id)
            active_run_id = (
                None if last_run is None or last_run.status in terminal else last_run.run_id
            )
            views.append(
                SessionSummaryView(
                    session_id=summary.session_id,
                    created_at=summary.created_at,
                    title=summary.title,
                    fallback_title=summary.fallback_title,
                    last_run=last_run,
                    active_run_id=active_run_id,
                    read_state=read_states[summary.session_id],
                )
            )
        return tuple(views)

    async def run_statuses(
        self, identity: AuthenticatedIdentity, run_ids: tuple[str, ...]
    ) -> tuple[SessionRunView, ...]:
        """Authoritative batch status read for reconciliation.

        Only Runs owned by the caller are returned; unknown, unauthorized and
        session-less (Task) Runs are omitted rather than failing the batch.
        """

        if len(run_ids) > 100:
            raise ValueError("at most 100 run ids may be queried at once")
        wanted = tuple(dict.fromkeys(run_id for run_id in run_ids if run_id))
        if not wanted:
            return ()
        states: Mapping[str, RunState] = {}
        owners: Mapping[str, CommandActor] = {}
        if self._run_projections is not None:
            states = await self._run_projections.load_runs(wanted)
            owners = await self._run_projections.owners_for_runs(wanted)
        else:
            loaded: dict[str, RunState] = {}
            found: dict[str, CommandActor] = {}
            for run_id in wanted:
                state = await self._journal.load_run(run_id)
                if state is not None:
                    loaded[run_id] = state
                owner = await self._admission.owner_for_run(run_id)
                if owner is not None:
                    found[run_id] = owner
            states, owners = loaded, found
        views: list[SessionRunView] = []
        for run_id in wanted:
            state = states.get(run_id)
            owner = owners.get(run_id)
            if state is None or owner is None:
                continue
            if owner.owner_ref != identity.owner_ref or owner.tenant_id != identity.tenant_id:
                continue
            session_id = owner.session_id
            if not session_id:
                continue
            try:
                self._require_session(identity, session_id)
                await self._require_delegated_read(identity, session_id, run_id)
            except SessionAccessDenied:
                continue
            views.append(
                SessionRunView(
                    session_id=session_id,
                    run_id=run_id,
                    state=state,
                    steps=(),
                    admission_phase=None,
                    admission_failure_code=None,
                )
            )
        return tuple(views)

    async def session_read_state(
        self, identity: AuthenticatedIdentity, session_id: str
    ) -> SessionReadState:
        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        return self._transcript.read_state(
            session_id, tenant_id=identity.tenant_id, principal_id=identity.owner_ref
        )

    async def mark_session_read(
        self, identity: AuthenticatedIdentity, session_id: str, position: int
    ) -> SessionReadState:
        """Advance the unread watermark; the store keeps it monotonic."""

        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        return await self._transcript.mark_read_async(
            session_id,
            tenant_id=identity.tenant_id,
            principal_id=identity.owner_ref,
            position=position,
            updated_at=self._clock(),
        )

    async def _record_result_readable(self, session_id: str, run_id: str) -> None:
        """Publish ``run.result_readable`` once the answer is durably stored.

        The transcript commit and the event write live in different databases, so
        this is a commit-then-publish step: a crash in between leaves the answer
        readable but unannounced, which startup repair re-publishes idempotently.
        """

        source = self._application_events
        if source is None:
            return
        try:
            state = await self._journal.load_run(run_id)
            if state is None or state.status not in TERMINAL_RUN_STATUSES:
                return
            owner = await self._admission.owner_for_run(run_id)
            if owner is None:
                return
            answers = [
                entry
                for entry in self._transcript.entries_for_run(session_id, run_id)
                if entry.role is MessageRole.ASSISTANT
            ]
            if not answers:
                return
            await source.record_result_readable(
                tenant_id=owner.tenant_id,
                principal_id=owner.principal_id,
                session_id=session_id,
                run_id=run_id,
                position=answers[-1].position,
                state_version=state.state_version,
                occurred_at=self._clock(),
            )
        except Exception:  # noqa: BLE001 - notification plumbing must not fail the turn
            logger.warning("failed to publish result-readable event for %s", run_id, exc_info=True)

    async def get_client_request_id(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
    ) -> str | None:
        """Return a Run's admission key only within its authorized Transcript scope."""

        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id, run_id)
        if not any(
            entry.run_id == run_id and entry.role is MessageRole.USER
            for entry in self._transcript.snapshot(session_id)
        ):
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        owner = await self._admission.owner_for_run(run_id)
        if owner is None:
            return None
        if (
            owner.require_session_id() != session_id
            or owner.owner_ref != identity.owner_ref
            or owner.tenant_id != identity.tenant_id
        ):
            raise SessionAccessDenied("run does not exist in the actor's session scope")
        return await self._admission.client_request_id_for_run(run_id)

    async def get_client_request_ids(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_ids: tuple[str, ...] | list[str],
    ) -> dict[str, str | None]:
        """Resolve a transcript page's user-run admission keys with one snapshot.

        Each distinct run still gets its delegation and authoritative admission
        ownership checks; only the repeated full Transcript scans are removed.
        """
        self._require_session(identity, session_id)
        unique_ids = tuple(dict.fromkeys(run_ids))
        if not unique_ids:
            return {}
        user_run_lookup = getattr(self._transcript, "user_run_ids", None)
        if callable(user_run_lookup):
            user_runs: frozenset[str] = user_run_lookup(session_id, unique_ids)
        else:
            entries = self._transcript.snapshot(session_id)
            user_runs = frozenset(
                entry.run_id for entry in entries if entry.role is MessageRole.USER
            )
        results: dict[str, str | None] = {}
        for run_id in unique_ids:
            await self._require_delegated_read(identity, session_id, run_id)
            if run_id not in user_runs:
                raise SessionAccessDenied("run does not exist in the actor's session scope")
        owners = await self._admission.owners_for_runs(unique_ids)
        request_ids = await self._admission.client_request_ids_for_runs(unique_ids)
        for run_id in unique_ids:
            owner = owners.get(run_id)
            if owner is None:
                results[run_id] = None
                continue
            if (
                owner.require_session_id() != session_id
                or owner.owner_ref != identity.owner_ref
                or owner.tenant_id != identity.tenant_id
            ):
                raise SessionAccessDenied("run does not exist in the actor's session scope")
            results[run_id] = request_ids.get(run_id)
        return results

    async def search_transcript_context(
        self,
        context: ExecutionContext,
        *,
        query: str,
        limit: int,
    ) -> tuple[Mapping[str, str], ...]:
        """Search original entries only after rechecking trusted Session ACLs."""

        session_id = context.require_session_id()
        if "session:read" not in context.scopes:
            raise SessionAccessDenied("conversation search requires an authorized Session read")
        identity = self._trusted_identity(context)
        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id, context.run_id)
        entries = self._transcript.snapshot(session_id)
        results = self._context_projection.search(
            session_id,
            entries,
            query=query,
            limit=limit,
        )
        return tuple(
            {"entry_ref": item.entry_ref, "role": item.role, "snippet": item.snippet}
            for item in results
        )

    async def expand_transcript_context(
        self,
        context: ExecutionContext,
        *,
        entry_ref: str,
        offset: int,
        limit: int,
    ) -> Mapping[str, object] | None:
        """Return one authorized raw Transcript slice with provenance metadata."""

        session_id = context.require_session_id()
        if "session:read" not in context.scopes:
            raise SessionAccessDenied("conversation expand requires an authorized Session read")
        identity = self._trusted_identity(context)
        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id, context.run_id)
        expansion = self._context_projection.expand(
            session_id,
            self._transcript.snapshot(session_id),
            entry_ref=entry_ref,
            offset=offset,
            limit=limit,
        )
        if expansion is None:
            return None
        return {
            "entry_ref": expansion.entry_ref,
            "role": expansion.role,
            "text": expansion.text,
            "offset": expansion.offset,
            "next_offset": expansion.next_offset,
            "total_chars": expansion.total_chars,
            "source_version": expansion.source_version,
            "content_digest": expansion.content_digest,
        }

    async def read_tool_result(
        self,
        context: ExecutionContext,
        *,
        invocation_id: str,
        offset: int,
        limit: int,
    ) -> Mapping[str, object] | None:
        """Read a stored ToolResult by reference; never re-executes the tool."""

        session_id = context.require_session_id()
        if "session:read" not in context.scopes:
            raise SessionAccessDenied("tool result read requires an authorized Session read")
        if not isinstance(invocation_id, str) or not invocation_id.strip():
            raise ValueError("invocation_id must be a non-empty string")
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        if (
            not isinstance(limit, int)
            or isinstance(limit, bool)
            or not 1 <= limit <= MAX_ARTIFACT_READ_CHARS
        ):
            raise ValueError(f"limit must be between 1 and {MAX_ARTIFACT_READ_CHARS}")
        identity = self._trusted_identity(context)
        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id, context.run_id)
        invocation = await self._journal.load_invocation(invocation_id)
        if invocation is None:
            return None
        if self._tool_result_read_guard is not None:
            await self._tool_result_read_guard(context, invocation)
        owner = await self._admission.owner_for_run(invocation.run_id)
        if owner is None:
            return None
        if (
            owner.require_session_id() != session_id
            or owner.owner_ref != identity.owner_ref
            or owner.tenant_id != identity.tenant_id
        ):
            raise SessionAccessDenied("tool result belongs to a different Session scope")
        result = await self._journal.load_result(invocation_id)
        if result is None:
            return None
        artifact_ref: str | None = None
        total_bytes: int | None = None
        if result.artifact_ref is not None:
            if self._artifacts is None:
                raise ArtifactUnavailable("no tool result artifact store is configured")
            stored = await self._artifacts.load(
                result.artifact_ref,
                tenant_id=identity.tenant_id,
                principal_id=identity.owner_ref,
                run_id=invocation.run_id,
            )
            if stored is None or stored.run_id != invocation.run_id:
                raise ArtifactUnavailable("tool result artifact is no longer available")
            text = stored.content
            source = "artifact"
            artifact_ref = stored.artifact_ref
            total_bytes = stored.byte_size
        else:
            text = _journal_result_text(result)
            source = "journal"
        start = min(offset, len(text))
        chunk = text[start : start + limit]
        end = start + len(chunk)
        return {
            "invocation_id": invocation.invocation_id,
            "capability_id": invocation.capability_id,
            "action_id": invocation.action_id,
            "status": result.status.value,
            "source": source,
            "artifact_ref": artifact_ref,
            "total_chars": len(text),
            "total_bytes": total_bytes if total_bytes is not None else len(text.encode("utf-8")),
            "offset": start,
            "next_offset": end if end < len(text) else None,
            "text": chunk,
            "content_digest": digest_json(text),
        }

    @staticmethod
    def _trusted_identity(context: ExecutionContext) -> AuthenticatedIdentity:
        return AuthenticatedIdentity(
            principal_id=context.principal_id,
            principal_kind=context.principal_kind,
            authorization_subject_ref=context.authorization_subject_ref,
            delegation_ref=context.delegation_ref,
            tenant_id=context.tenant_id,
            roles=context.roles,
            scopes=context.scopes,
            capability_allowlist=context.capability_allowlist,
            policy_version=context.policy_version,
        )

    async def _purge_session_artifacts(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
    ) -> None:
        if self._artifacts is None:
            return
        try:
            await self._artifacts.purge_session(
                tenant_id=identity.tenant_id,
                principal_id=identity.owner_ref,
                session_id=session_id,
            )
        except Exception:
            # Transcript deletion already makes every reference unreadable; a
            # failed best-effort purge must not resurrect the Session.
            logger.warning(
                "session artifact purge failed: session_id=%s",
                session_id,
                exc_info=True,
            )

    async def search_authorized_messages(
        self,
        identity: AuthenticatedIdentity,
        *,
        keywords: tuple[str, ...],
        limit: int,
    ) -> AuthorizedTranscriptSearchPage:
        """Search bounded original messages across Sessions owned by the trusted subject."""

        _validate_authorized_search(keywords, limit)
        if "session:read" not in identity.scopes:
            raise SessionAccessDenied("conversation search requires Session read access")
        await self._require_current_search_delegation(identity)
        page = self._transcript.search_messages(
            owner_ref=identity.owner_ref,
            tenant_id=identity.tenant_id,
            keywords=keywords,
            limit=limit,
            max_sessions=50,
            max_entries_per_session=1000,
        )
        results: list[AuthorizedTranscriptHit] = []
        for session_id, entry in page.entries:
            self._require_session(identity, session_id)
            await self._require_delegated_read(identity, session_id)
            results.append(
                AuthorizedTranscriptHit(
                    session_id=session_id,
                    entry_id=entry.entry_id,
                    role=entry.role.value,
                    text=entry.content[:600],
                    source_version=entry.source_version,
                )
            )
        await self._require_current_search_delegation(identity)
        return AuthorizedTranscriptSearchPage(tuple(results), page.truncated)

    async def read_authorized_message(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        entry_id: str,
    ) -> AuthorizedTranscriptHit | None:
        if "session:read" not in identity.scopes:
            raise SessionAccessDenied("conversation read requires Session read access")
        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        entry = self._transcript.get_owned_entry(
            owner_ref=identity.owner_ref,
            tenant_id=identity.tenant_id,
            session_id=session_id,
            entry_id=entry_id,
        )
        if entry is None:
            return None
        return AuthorizedTranscriptHit(
            session_id=session_id,
            entry_id=entry.entry_id,
            role=entry.role.value,
            text=entry.content[:600],
            source_version=entry.source_version,
        )

    async def read_authorized_source(
        self,
        identity: AuthenticatedIdentity,
        *,
        source_id: str,
        source_version: str,
        span_ref: str,
    ) -> AuthorizedTranscriptHit | None:
        """Re-read one Session-owned source span and require the registered version."""

        if "session:read" not in identity.scopes or source_id != span_ref:
            raise SessionAccessDenied("source span is outside the Session read scope")
        located = self._transcript.find_owned_entry(
            owner_ref=identity.owner_ref,
            tenant_id=identity.tenant_id,
            entry_id=span_ref,
        )
        if located is None:
            return None
        session_id, entry = located
        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        if entry.role is not MessageRole.USER or entry.source_version != source_version:
            return None
        return AuthorizedTranscriptHit(
            session_id=session_id,
            entry_id=entry.entry_id,
            role=entry.role.value,
            text=entry.content[:600],
            source_version=entry.source_version,
        )

    async def current_source_version(
        self,
        identity: AuthenticatedIdentity,
        *,
        source_id: str,
        span_ref: str,
    ) -> str | None:
        """Return a live user-entry version after owner and delegation checks."""

        if "session:read" not in identity.scopes or source_id != span_ref:
            raise SessionAccessDenied("source version is outside the Session read scope")
        located = self._transcript.find_owned_entry(
            owner_ref=identity.owner_ref,
            tenant_id=identity.tenant_id,
            entry_id=span_ref,
        )
        if located is None:
            return None
        session_id, entry = located
        self._require_session(identity, session_id)
        await self._require_delegated_read(identity, session_id)
        if entry.role is not MessageRole.USER:
            return None
        return entry.source_version

    async def repair_all_transcripts(self) -> None:
        """Actively reconcile admission facts and terminal answers into known Transcripts."""

        for session_id in self._transcript.session_ids():
            await self._repair_session_state(session_id)

    async def _repair_session_state(
        self, session_id: str, *, publish_readable_events: bool = True
    ) -> None:
        owner = self._transcript.owner(session_id)
        if owner is None:
            return
        owner_ref, tenant_id = owner
        actor = CommandActor(
            tenant_id=tenant_id,
            principal_id=owner_ref,
            session_id=session_id,
        )
        repair_snapshot = getattr(self._admission, "session_repair_snapshot", None)
        assistant_lookup = getattr(self._transcript, "assistant_run_ids", None)
        if callable(repair_snapshot) and callable(assistant_lookup):
            needs_admission, terminal_runs = await repair_snapshot(actor)
            existing_assistants: frozenset[str] = assistant_lookup(session_id)
            missing_assistants = tuple(
                run_id for run_id in terminal_runs if run_id not in existing_assistants
            )
            if not needs_admission and not missing_assistants and not publish_readable_events:
                # Healthy history fast path: zero writes and zero full snapshots.
                return
            user_entry_ids: set[str] | None = None
            for run_id in needs_admission:
                admission = await self._admission.get_admission(run_id)
                if admission is None:
                    continue
                state = await self._journal.load_run(run_id)
                if state is not None:
                    await self._admission.complete(
                        actor,
                        run_id=run_id,
                        terminal=state.status in TERMINAL_RUN_STATUSES,
                        run_missing=False,
                    )
                    continue
                if admission.phase is AdmissionPhase.ADMISSION_FAILED:
                    await self._admission.mark_admission_failed(
                        run_id,
                        failure_code=admission.failure_code or "admission_failed",
                    )
                elif admission.phase is AdmissionPhase.RUN_CREATED:
                    await self._admission.mark_admission_failed(
                        run_id,
                        failure_code="run_state_missing",
                    )
                elif admission.phase is AdmissionPhase.RESERVED:
                    if user_entry_ids is None:
                        user_entry_ids = {
                            entry.entry_id for entry in self._transcript.snapshot(session_id)
                        }
                    if f"{run_id}:user" in user_entry_ids:
                        await self._admission.mark_user_recorded(run_id)
            for run_id in missing_assistants:
                answer = await self._journal.load_final_answer(run_id)
                if answer is not None and answer.content.strip():
                    await self._commit_assistant_turn(
                        session_id,
                        run_id,
                        answer.content,
                        generate_title=False,
                        interactive_ui_version=await self._interactive_ui_version_for_run(run_id),
                    )
            if publish_readable_events:
                for run_id in terminal_runs:
                    if run_id in existing_assistants:
                        await self._record_result_readable(session_id, run_id)
            return

        entries = {entry.entry_id: entry for entry in self._transcript.snapshot(session_id)}
        for run_id in await self._admission.list_run_ids(actor):
            admission = await self._admission.get_admission(run_id)
            if admission is None:
                continue
            state = await self._journal.load_run(run_id)
            if state is not None:
                await self._admission.complete(
                    actor,
                    run_id=run_id,
                    terminal=state.status in TERMINAL_RUN_STATUSES,
                    run_missing=False,
                )
                continue
            if admission.phase is AdmissionPhase.ADMISSION_FAILED:
                await self._admission.mark_admission_failed(
                    run_id,
                    failure_code=admission.failure_code or "admission_failed",
                )
            elif admission.phase is AdmissionPhase.RUN_CREATED:
                await self._admission.mark_admission_failed(
                    run_id,
                    failure_code="run_state_missing",
                )
            elif admission.phase is AdmissionPhase.RESERVED and f"{run_id}:user" in entries:
                await self._admission.mark_user_recorded(run_id)
        await self._repair_assistant_entries(
            session_id, entries, publish_readable_events=publish_readable_events
        )

    @staticmethod
    def _retry_target(request: RunRequest) -> str | None:
        value = request.run_options.get("retry_of_run_id")
        if value is None:
            return None
        if not isinstance(value, str) or not value:
            raise ValueError("run option 'retry_of_run_id' must be a non-empty string")
        return value

    async def _retry_attempt(
        self,
        identity: AuthenticatedIdentity,
        request: RunRequest,
        retry_of_run_id: str,
    ) -> TranscriptAttempt:
        """Validate that a chat retry continues the target Run's logical turn."""

        session_id = request.session_id
        owner = await self._admission.owner_for_run(retry_of_run_id)
        if (
            owner is None
            or owner.require_session_id() != session_id
            or owner.owner_ref != identity.owner_ref
            or owner.tenant_id != identity.tenant_id
        ):
            raise RetryRejected("retry target is not a Run of this session", reason="unknown_run")
        state = await self._journal.load_run(retry_of_run_id)
        if state is None or state.status is not RunStatus.FAILED:
            raise RetryRejected("retry target is not a failed Run", reason="not_failed")
        attempt = self._transcript.attempt_for_run(session_id, retry_of_run_id)
        if attempt is None:
            raise RetryRejected("retry target has no recorded user turn", reason="missing_turn")
        latest = self._transcript.latest_attempt(session_id, attempt.turn_id)
        if latest is None or latest.run_id != retry_of_run_id:
            raise RetryRejected(
                "retry target is no longer the latest attempt of its turn",
                reason="stale_attempt",
            )
        if request.input.text != attempt.content or (
            request.input.references != attempt.references
        ):
            raise RetryRejected(
                "retry input differs from the original turn", reason="input_mismatch"
            )
        return attempt

    async def _resolve_input_references(
        self,
        identity: AuthenticatedIdentity,
        request: RunRequest,
    ) -> tuple[ResolvedReference, ...]:
        """Resolve the admitted structured references for admission or recovery."""

        if not request.input.references:
            return ()
        if any(
            reference.type is ReferenceType.UI_SELECTION for reference in request.input.references
        ):
            # The reference kind follows this Run's GenUI enablement fact: a Run that
            # did not declare ``genui`` cannot submit a card selection.
            try:
                enabled = supported_genui_spec_version(request.run_options) is not None
            except ValueError:
                enabled = False
            if not enabled:
                raise MessageReferenceRejected(
                    reason="reference_type_unavailable",
                    status=ReferenceStatus.INVALID,
                )
        if self._reference_resolver is None:
            # A structured input must never be silently projected without
            # authorization; an unconfigured resolver is an unavailable feature.
            raise MessageReferenceRejected(
                reason="reference_type_unavailable",
                status=ReferenceStatus.INVALID,
            )
        resolved = await self._reference_resolver.resolve(
            identity,
            session_id=request.session_id,
            references=request.input.references,
        )
        return require_resolved_references(resolved)

    def _attachment_scope(self, context: ExecutionContext) -> AbstractContextManager[None]:
        """Bind a request-scoped attachment reader for this Run's model calls.

        The Scope factory is supplied by the host composition so this layer stays
        independent of the attachment implementation.
        """

        factory = self._attachment_scope_factory
        if factory is None:
            return nullcontext()
        return factory(context)

    async def _history(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        *,
        exclude_run_id: str,
    ) -> SessionHistorySnapshot:
        return await self._history_snapshot(
            identity,
            session_id,
            exclude_run_id=exclude_run_id,
        )

    async def _history_snapshot(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        *,
        exclude_run_id: str,
        exclude_turn_id: str | None = None,
    ) -> SessionHistorySnapshot:
        entries = self._transcript.snapshot(session_id)
        if identity.delegation_ref is not None and "session:read" not in identity.scopes:
            return SessionHistorySnapshot(version=len(entries), refs=(), messages=())
        owner = self._transcript.owner(session_id)
        if owner is None:
            return SessionHistorySnapshot(version=len(entries), refs=(), messages=())
        owner_ref, tenant_id = owner
        return await self._history_reader.snapshot(
            CommandActor(
                tenant_id=tenant_id,
                principal_id=owner_ref,
                session_id=session_id,
            ),
            exclude_run_id=exclude_run_id,
            exclude_turn_id=exclude_turn_id,
        )

    async def _read_admission_history(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        admission: AdmissionState,
    ) -> SessionHistorySnapshot:
        if admission.history_version is None:
            return await self._history(
                identity,
                session_id,
                exclude_run_id=admission.run_id,
            )
        if not admission.history_refs:
            return SessionHistorySnapshot(
                version=admission.history_version,
                refs=(),
                messages=(),
            )
        if identity.delegation_ref is not None and "session:read" not in identity.scopes:
            raise SessionAccessDenied("delegation no longer authorizes frozen Session history")
        owner = self._transcript.owner(session_id)
        if owner is None:
            raise HistoryReferenceUnavailable("Session owner is missing for frozen history")
        owner_ref, tenant_id = owner
        return await self._history_reader.snapshot_refs(
            CommandActor(
                tenant_id=tenant_id,
                principal_id=owner_ref,
                session_id=session_id,
            ),
            admission.history_refs,
        )

    async def _history_for_run(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
    ) -> SessionHistorySnapshot:
        admission = await self._admission.get_admission(run_id)
        if admission is None:
            return await self._history(identity, session_id, exclude_run_id=run_id)
        return await self._read_admission_history(identity, session_id, admission)

    async def _repair_assistant_entries(
        self,
        session_id: str,
        entries: dict[str, TranscriptEntry],
        *,
        publish_readable_events: bool = True,
    ) -> None:
        owner = self._transcript.owner(session_id)
        if owner is None:
            return
        owner_ref, tenant_id = owner
        actor = CommandActor(
            tenant_id=tenant_id,
            principal_id=owner_ref,
            session_id=session_id,
        )
        for run_id in await self._admission.list_run_ids(actor):
            if f"{run_id}:assistant" in entries:
                if publish_readable_events:
                    # The answer is already readable; make sure its readable event was
                    # published (it may have been lost to a crash after the append).
                    await self._record_result_readable(session_id, run_id)
                continue
            state = await self._journal.load_run(run_id)
            if state is None or state.status not in TERMINAL_RUN_STATUSES:
                continue
            answer = await self._journal.load_final_answer(run_id)
            if answer is not None and answer.content.strip():
                await self._commit_assistant_turn(
                    session_id,
                    run_id,
                    answer.content,
                    generate_title=False,
                    interactive_ui_version=await self._interactive_ui_version_for_run(run_id),
                )

    async def _interactive_ui_version_for_run(self, run_id: str) -> int | None:
        """Read the persisted per-Run GenUI enablement fact; old Runs stay None."""

        request = await self._admission.request_for_run(run_id)
        if request is None:
            return None
        try:
            return supported_genui_spec_version(request.run_options)
        except ValueError:
            return None

    async def _commit_assistant_turn(
        self,
        session_id: str,
        run_id: str,
        content: str,
        *,
        generate_title: bool,
        interactive_ui_version: int | None = None,
    ) -> None:
        """Commit the assistant turn, registering its title job in the same write."""

        attempt = self._transcript.attempt_for_run(session_id, run_id)
        rule_only_title = bool(
            self._rule_based_title_when is not None and self._rule_based_title_when()
        )
        await self._transcript.append_committed_async(
            session_id,
            TranscriptEntry(
                entry_id=f"{run_id}:assistant",
                run_id=run_id,
                role=MessageRole.ASSISTANT,
                content=content,
                turn_id=(None if attempt is None or attempt.turn_id == run_id else attempt.turn_id),
                attempt_no=1 if attempt is None else attempt.attempt_no,
                interactive_ui_version=interactive_ui_version,
            ),
            committed_at=self._clock(),
            ensure_title_job=not rule_only_title,
        )
        if rule_only_title:
            first_user = next(
                (
                    entry.content
                    for entry in self._transcript.snapshot(session_id)
                    if entry.role is MessageRole.USER
                ),
                None,
            )
            title = fallback_session_title(first_user)
            if title is not None:
                await self._transcript.set_session_title_async(session_id, title)
        elif generate_title and self._titles is not None:
            self._titles.schedule(session_id)
        await self._record_result_readable(session_id, run_id)

    async def _commit_answer_turn(
        self,
        session_id: str,
        run_id: str,
        question: AskUserQuestion | None,
        answers: tuple[UserInputAnswer, ...],
    ) -> None:
        """Record an answered AskUser interaction in Session history.

        The question and answers otherwise live only in the answered Run's
        journal, so a follow-up Run (e.g. after cancel) and a reloaded chat
        transcript would lose them.
        """

        items = question.questions if question is not None else ()
        rendered: list[str] = []
        for answer in answers:
            item = next(
                (candidate for candidate in items if candidate.question_id == answer.question_id),
                None,
            )
            prompt = f"「{item.question}」" if item is not None else ""
            if answer.kind is QuestionKind.TEXT:
                reply = answer.text or ""
            elif answer.kind is QuestionKind.MULTI_CHOICE:
                labels = [
                    option.label
                    for option in (item.options if item is not None else ())
                    if option.option_id in answer.option_ids
                ]
                reply = "、".join(labels) or "、".join(answer.option_ids)
                if answer.text:
                    reply = f"{reply}，其他：{answer.text}"
            else:
                label = None
                if item is not None:
                    label = next(
                        (
                            option.label
                            for option in item.options
                            if option.option_id == answer.option_id
                        ),
                        None,
                    )
                reply = f"选择「{label or answer.option_id or ''}」"
            rendered.append(f"回答提问{prompt}：{reply}")
        content = "；".join(rendered) if rendered else "回答提问"
        first_question_id = answers[0].question_id if answers else run_id
        attempt = self._transcript.attempt_for_run(session_id, run_id)
        await self._transcript.append_committed_async(
            session_id,
            TranscriptEntry(
                entry_id=f"{run_id}:answer:{first_question_id}",
                run_id=run_id,
                role=MessageRole.USER,
                content=content,
                turn_id=(None if attempt is None or attempt.turn_id == run_id else attempt.turn_id),
                attempt_no=1 if attempt is None else attempt.attempt_no,
            ),
            committed_at=self._clock(),
        )

    async def _restore_outcome(self, session_id: str, state: RunState) -> RunOutcome:
        result = await self._journal.load_run_result(state.run_id)
        if result is None:
            raise RuntimeError(f"terminal run {state.run_id!r} has no durable RunResult")
        answer = await self._journal.load_final_answer(state.run_id)
        events = await self._journal.list_events(state.run_id)
        steps = await self._journal.list_steps(state.run_id)
        if answer is not None and answer.content.strip():
            await self._commit_assistant_turn(
                session_id,
                state.run_id,
                answer.content,
                generate_title=False,
                interactive_ui_version=await self._interactive_ui_version_for_run(state.run_id),
            )
        return RunOutcome(
            state=state,
            result=result,
            final_answer=answer,
            events=events,
            observations=(),
            steps=steps,
            model_requests=(),
            snapshots=(),
        )

    async def _execute(
        self,
        command: CreateRunCommand,
        *,
        history: tuple[ContextMessage, ...],
        continuations: Mapping[str, ProviderContinuation] | None = None,
        session_history_access: SessionHistoryAccess,
        input_references: tuple[InputReferenceProjection, ...] = (),
    ) -> RunOutcome:
        run_id = command.execution_context.run_id
        session_id = command.request.session_id

        async def summary_sink(
            request: ContextSummaryRequest, text: str, model_call_id: str
        ) -> None:
            if (
                projection.summary_request is not None
                and projection.summary_request.summary_version == request.summary_version
            ):
                # Application-requested summaries keep their established end-of-Run
                # persistence/retry contract; eager persistence is for the proactive
                # Runtime-originated summaries that have no projection request.
                return
            self._save_summary_best_effort(
                session_id,
                request,
                text=text,
                model_call_id=model_call_id,
                run_id=run_id,
            )

        try:
            projection = self._project_history(command.execution_context, history, continuations)
            with self._attachment_scope(command.execution_context):
                outcome = await self._commands.create(
                    command,
                    profile=self._resolve_context_profile(command.execution_context),
                    history=projection.messages,
                    continuations=projection.continuations,
                    summary_request=projection.summary_request,
                    summary_coverage=projection.summary_coverage,
                    summary_sink=summary_sink,
                    persisted_summary=projection.persisted_summary,
                    history_projection=projection.history_projection,
                    session_history_access=session_history_access,
                    progress_sink=self._progress_sink(run_id),
                    input_references=input_references,
                )
            if outcome.final_answer is not None and outcome.final_answer.content.strip():
                await self._commit_assistant_turn(
                    command.request.session_id,
                    run_id,
                    outcome.final_answer.content,
                    generate_title=True,
                    interactive_ui_version=command.execution_context.genui_spec_version,
                )
            self._commit_context_summary(
                command.request.session_id,
                projection,
                outcome,
            )
            # Publish only after the assistant turn is durably committed: a
            # publication that named a not-yet-committed turn would claim a
            # baseline the next Run cannot rebuild from the Transcript.
            await self._publish_history_projection(
                command.request.session_id,
                projection,
                outcome,
            )
            return outcome
        except (
            LoopStateError,
            ContractValidationError,
            TypeError,
            ValueError,
            KeyError,
            AttributeError,
            AssertionError,
        ):
            try:
                await self._runtime.fail_unexpected(run_id, error_code="internal_error")
            except Exception:
                logger.warning("unexpected run failure settlement skipped: run_id=%s", run_id)
            raise
        finally:
            await self._settle_run_durably(command, run_id)

    async def _resume(
        self,
        command: CreateRunCommand,
        *,
        history: tuple[ContextMessage, ...],
        continuations: Mapping[str, ProviderContinuation] | None = None,
        policy: RecoveryPolicy | None,
        session_history_access: SessionHistoryAccess,
        reconciliation: ReconcileInvocationCommand | None = None,
        input_references: tuple[InputReferenceProjection, ...] = (),
    ) -> RunOutcome:
        run_id = command.execution_context.run_id
        session_id = command.request.session_id

        async def summary_sink(
            request: ContextSummaryRequest, text: str, model_call_id: str
        ) -> None:
            if (
                projection.summary_request is not None
                and projection.summary_request.summary_version == request.summary_version
            ):
                return
            self._save_summary_best_effort(
                session_id,
                request,
                text=text,
                model_call_id=model_call_id,
                run_id=run_id,
            )

        try:
            projection = self._project_history(command.execution_context, history, continuations)
            with self._attachment_scope(command.execution_context):
                try:
                    outcome = await self._runtime.resume(
                        command.request,
                        command.execution_context,
                        history=projection.messages,
                        continuations=projection.continuations,
                        summary_request=projection.summary_request,
                        summary_coverage=projection.summary_coverage,
                        summary_sink=summary_sink,
                        persisted_summary=projection.persisted_summary,
                        history_projection=projection.history_projection,
                        policy=policy,
                        reconciliation=reconciliation,
                        profile=self._resolve_context_profile(command.execution_context),
                        session_history_access=session_history_access,
                        progress_sink=self._progress_sink(run_id),
                        input_references=input_references,
                    )
                except RecoveryError:
                    parked = await self._journal.load_run(run_id)
                    if parked is not None and parked.status is RunStatus.WAITING_RECONCILIATION:
                        return await self._resume_outcome_snapshot(parked)
                    raise
            if outcome.final_answer is not None and outcome.final_answer.content.strip():
                await self._commit_assistant_turn(
                    command.request.session_id,
                    run_id,
                    outcome.final_answer.content,
                    generate_title=True,
                    interactive_ui_version=command.execution_context.genui_spec_version,
                )
            self._commit_context_summary(
                command.request.session_id,
                projection,
                outcome,
            )
            # Publish only after the assistant turn is durably committed: a
            # publication that named a not-yet-committed turn would claim a
            # baseline the next Run cannot rebuild from the Transcript.
            await self._publish_history_projection(
                command.request.session_id,
                projection,
                outcome,
            )
            return outcome
        except (
            LoopStateError,
            ContractValidationError,
            TypeError,
            ValueError,
            KeyError,
            AttributeError,
            AssertionError,
        ):
            try:
                await self._runtime.fail_unexpected(run_id, error_code="internal_error")
            except Exception:
                logger.warning(
                    "unexpected resume failure settlement skipped: run_id=%s",
                    run_id,
                )
            raise
        finally:
            await self._settle_run_durably(command, run_id)

    async def _settle_run_durably(self, command: CreateRunCommand, run_id: str) -> None:
        """Release the Session slot from durable state even when the caller is cancelled.

        A cancelled Session task must not leave the Session slot occupied. The store
        transaction runs on the journal executor and its outcome is resolved from the
        durable RunState, so cancellation of *this* coroutine never decides whether the
        Run was terminal.
        """
        # Clear the per-Run credential in the caller's context before handing the
        # settlement to a separate Task: the Task only sees a copy of the context,
        # so clearing there would leave the caller's context (and any later work in
        # it) holding the credential.
        self._task_context_cleanup()
        settlement = asyncio.ensure_future(self._release_admission(command, run_id))
        try:
            await asyncio.shield(settlement)
        except asyncio.CancelledError:
            # Wait for the durable settlement before propagating: skipping it would
            # leave the Session permanently busy.
            await settlement
            raise

    async def _release_admission(self, command: CreateRunCommand, run_id: str) -> None:
        try:
            state = await self._journal.load_run(run_id)
            await self._admission.complete(
                command.actor,
                run_id=run_id,
                terminal=state is not None and state.status in TERMINAL_RUN_STATUSES,
                run_missing=state is None,
            )
        except (StoreExecutorClosed, sqlite3.ProgrammingError):
            # Shutdown may close the store while a shielded settlement is still
            # in flight; the durable state is re-read on the next startup instead
            # of reporting a spurious failure from a run that already finished.
            logger.warning("durable settlement skipped: store closed run_id=%s", run_id)

    def _commit_context_summary(
        self,
        session_id: str,
        projection: SessionProjection,
        outcome: RunOutcome,
    ) -> None:
        """Persist a derived summary after the final answer is already durable.

        A failed summary save must not lose the answer: the next Run rebuilds
        ``summary_request`` from the Transcript and retries.
        """

        candidate = outcome.context_summary
        if candidate is None:
            return
        # The Runtime may request a summary proactively, before the Transcript
        # projection asks for one; the committed request is then carried on the
        # outcome instead of the projection.
        request = projection.summary_request
        if request is None or request.summary_version != candidate.summary_version:
            request = outcome.context_summary_request
        if request is None or request.summary_version != candidate.summary_version:
            return
        self._save_summary_best_effort(
            session_id,
            request,
            text=candidate.text,
            model_call_id=candidate.model_call_id,
            run_id=outcome.state.run_id,
        )

    def _save_summary_best_effort(
        self,
        session_id: str,
        request: ContextSummaryRequest,
        *,
        text: str,
        model_call_id: str,
        run_id: str,
    ) -> None:
        """Persist a committed derived summary without masking the Run result."""

        try:
            self._context_projection.save_summary(
                session_id,
                request,
                text=text,
                model_call_id=model_call_id,
            )
        except Exception as error:
            self._summary_failures[(session_id, request.summary_version)] = type(error).__name__
            while len(self._summary_failures) > self._SUMMARY_FAILURE_LIMIT:
                self._summary_failures.popitem(last=False)
            logger.warning(
                "context summary save failed: session_id=%s run_id=%s error=%s",
                session_id,
                run_id,
                type(error).__name__,
            )
        else:
            self._summary_failures.pop((session_id, request.summary_version), None)

    async def _publish_history_projection(
        self,
        session_id: str,
        projection: SessionProjection,
        outcome: RunOutcome,
    ) -> None:
        """Adopt the Runner-bound history projection after a successful Run.

        The projection published by the Runtime extends the served baseline with
        the committed entries of this Run. Failing to persist it only skips one
        reuse opportunity: the next projection rebuilds from the Transcript.
        """

        status = getattr(outcome.state, "status", None)
        if status is not RunStatus.SUCCEEDED:
            return
        if projection.history_projection is None:
            return
        adopted: SessionHistoryProjection | None = None
        summary_call_ids = {
            str(payload.get("model_call_id") or event.model_call_id)
            for event in outcome.events
            if event.event_type == EventType.MODEL_STARTED.value
            and (payload := event.payload).get("call_kind") == "summarization"
        }
        main_snapshots = [
            snapshot
            for snapshot in outcome.snapshots
            if snapshot.model_call_id not in summary_call_ids
        ]
        selected = (
            main_snapshots[-1]
            if main_snapshots
            else (outcome.snapshots[-1] if outcome.snapshots else None)
        )
        if selected is not None:
            manifest = selected.source_versions
            adopted = None if manifest is None else manifest.history_projection
        if adopted is None:
            return
        try:
            await self._transcript.save_history_projection_async(
                session_id,
                adopted,
                expected_version=projection.base_projection_version,
            )
        except TranscriptConflict:
            logger.warning(
                "session history projection superseded: session_id=%s run_id=%s",
                session_id,
                outcome.state.run_id,
            )
        except Exception as error:
            # The assistant turn is already durably committed. A derived
            # projection persistence/parse/validation failure can only cost one
            # reuse opportunity; it must never turn the committed answer into a
            # failed call. CancelledError is a BaseException and still propagates.
            logger.warning(
                "history projection save failed: run_id=%s error=%s",
                outcome.state.run_id,
                type(error).__name__,
            )

    def _progress_sink(self, run_id: str) -> ModelProgressSink:
        async def publish(event: ModelStreamEvent) -> None:
            if event.kind is not StreamEventKind.TEXT_DELTA:
                return
            text = event.safe_payload.get("text")
            if not isinstance(text, str) or not text:
                return
            events = self._progress.get(run_id)
            if events is None:
                events = deque(maxlen=self._PROGRESS_EVENTS_PER_RUN)
                self._progress[run_id] = events
                while len(self._progress) > self._PROGRESS_RUNS:
                    self._progress.popitem(last=False)
            self._progress.move_to_end(run_id)
            events.append(
                EventEnvelope(
                    event_id=self._id_factory("event"),
                    run_id=run_id,
                    occurred_at=self._clock(),
                    event_type=EventType.MESSAGE_DELTA,
                    payload_type="MessageDelta",
                    durability=EventDurability.EPHEMERAL_DELTA,
                    sequence=None,
                    model_call_id=event.model_call_id,
                    payload={"text": text},
                )
            )

        return publish

    def _project_history(
        self,
        context: ExecutionContext,
        history: tuple[ContextMessage, ...],
        continuations: Mapping[str, ProviderContinuation] | None = None,
    ) -> SessionProjection:
        catalog = {} if continuations is None else dict(continuations)
        if context.run_kind == "task":
            return SessionProjection(messages=(), summary_request=None)
        if context.delegation_ref is not None and "session:read" not in context.scopes:
            return SessionProjection(
                messages=history,
                summary_request=None,
                continuations=catalog,
            )
        session_id = context.require_session_id()
        refs = [
            message.source.ref_id
            for message in history
            if message.source.kind.value == "session_history"
        ]
        by_ref = {entry.entry_id: entry for entry in self._transcript.snapshot(session_id)}
        try:
            entries = tuple(by_ref[ref] for ref in refs)
        except KeyError as error:
            raise HistoryReferenceUnavailable("frozen history entry missing") from error
        authorization_version = digest_json(
            {
                "tenant_id": context.tenant_id,
                "principal_id": context.principal_id,
                "roles": sorted(context.roles),
                "scopes": sorted(context.scopes),
                "authorization_subject_ref": context.authorization_subject_ref,
                "delegation_ref": context.delegation_ref,
                "profile_id": context.profile_id,
                "profile_version": context.profile_version,
                "policy_version": context.policy_version,
                "source_allowlist": sorted(context.source_allowlist),
                "run_kind": context.run_kind,
            }
        )
        return self._context_projection.project(
            session_id,
            entries,
            catalog,
            authorization_version=authorization_version,
        )

    def _create_command(
        self,
        identity: AuthenticatedIdentity,
        request: RunRequest,
        run_id: str,
        *,
        profile: Profile | None = None,
        profile_ref: ProfileRef | None = None,
    ) -> CreateRunCommand:
        context = identity.execution_context(
            run_id=run_id,
            trace_id=self._id_factory("trace"),
            session_id=request.session_id,
        )
        if profile is not None:
            profile_ref = profile.ref
        if profile_ref is not None:
            context = replace(
                context,
                profile_id=profile_ref.profile_id,
                profile_version=profile_ref.version,
            )
        if self._run_scope_resolver is not None:
            # The resolver only narrows: it derives scopes and the capability
            # allowlist from trusted config and the frozen per-Run consent.
            context = self._run_scope_resolver(context, request)
        genui_spec_version = supported_genui_spec_version(request.run_options)
        if genui_spec_version is not None:
            # Persisted per-Run enablement fact; ordinary Runs leave the field None
            # so their ContextSnapshot bytes stay unchanged.
            context = replace(context, genui_spec_version=genui_spec_version)
        return CreateRunCommand(
            command_id=request.client_request_id,
            expected_state_version=0,
            actor=identity.actor(session_id=request.session_id),
            request=request,
            execution_context=context,
        )

    def _validate_reasoning_selection(self, selection: ReasoningSelection | None) -> None:
        """Reject unsupported levels before admission creates any durable fact."""

        if selection is None:
            return
        if not selection_supported(selection, self._runtime.model_capabilities.reasoning):
            raise ReasoningSelectionUnsupported(
                f"reasoning level {selection.value!r} is unsupported by the selected model"
            )

    def reasoning_capabilities(self) -> ReasoningCapabilities:
        """Capabilities the Host advertises for the currently bound Model target."""

        return self._runtime.model_capabilities.reasoning

    def model_capabilities(self) -> ProviderCapabilities:
        """Provider capabilities for the currently bound Model target."""

        return self._runtime.model_capabilities

    def _resolve_request_profile(self, request: RunRequest) -> Profile | None:
        if request.agent_profile_ref is None or self._profile_registry is None:
            return None
        return self._profile_registry.resolve_request_ref(request.agent_profile_ref)

    def _resolve_state_profile(self, state: RunState) -> Profile | None:
        if state.profile_id is None or self._profile_registry is None:
            return None
        return self._profile_registry.resolve(
            ProfileRef(profile_id=state.profile_id, version=state.profile_version or "")
        )

    def _resolve_context_profile(self, context: ExecutionContext) -> Profile | None:
        if context.profile_id is None or self._profile_registry is None:
            return None
        return self._profile_registry.resolve(
            ProfileRef(profile_id=context.profile_id, version=context.profile_version or "")
        )

    @asynccontextmanager
    async def _run_lock(self, run_id: str) -> AsyncIterator[None]:
        """Serialize admission/command handling for one Run.

        The per-Run lock object is reclaimed when neither a holder nor a waiter
        remains, so ``_run_locks`` does not grow with the lifetime Run count.
        Deleting a lock while a granted waiter has not resumed yet would create
        a second Lock for the same Run and break mutual exclusion, so the waiter
        count is decremented only after this task resumes holding the lock.
        """

        lock = self._run_locks.setdefault(run_id, asyncio.Lock())
        self._run_lock_waiters[run_id] = self._run_lock_waiters.get(run_id, 0) + 1
        acquired = False
        try:
            await lock.acquire()
            acquired = True
            remaining = self._run_lock_waiters.get(run_id, 1) - 1
            if remaining <= 0:
                self._run_lock_waiters.pop(run_id, None)
            else:
                self._run_lock_waiters[run_id] = remaining
        finally:
            if not acquired:
                remaining = self._run_lock_waiters.get(run_id, 1) - 1
                if remaining <= 0:
                    self._run_lock_waiters.pop(run_id, None)
                else:
                    self._run_lock_waiters[run_id] = remaining
        try:
            yield
        finally:
            lock.release()
            if not self._run_lock_waiters.get(run_id) and self._run_locks.get(run_id) is lock:
                del self._run_locks[run_id]

    def _forget_task(
        self,
        run_id: str,
        task: asyncio.Task[RunOutcome],
    ) -> None:
        if self._tasks.get(run_id) is task:
            del self._tasks[run_id]
        kind = self._run_slots.pop(run_id, None)
        if kind is not None and self._run_admission is not None:
            self._run_admission.release(kind)  # type: ignore[arg-type]
        if self._run_exit_notifier is not None:
            self._run_exit_notifier(run_id)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            # 后台 run 任务的未预期异常此前被静默吞掉，run 会永久停留在 running。
            logger.error("run task failed unexpectedly: run_id=%s", run_id, exc_info=error)

    def bind_execution_gate(self, gate: Callable[[], bool] | None) -> None:
        """Bind new execution to the Host's Journal execution right.

        The Host calls this during startup so a Host that never owned the lease,
        lost it, or is shutting down cannot accept or resume Runs.
        """

        self._execution_gate = gate

    def _execution_ready(self) -> bool:
        return self._execution_gate is None or self._execution_gate()

    def _require_execution_right(self) -> None:
        if not self._execution_ready():
            raise ExecutionUnavailable("this Host does not hold the Journal execution lease")

    def _activity_expired(self, last_activity: str | None) -> bool:
        if self._conversation_retention_days <= 0 or not last_activity:
            return False
        try:
            parsed = datetime.fromisoformat(str(last_activity).replace("Z", "+00:00"))
        except ValueError:
            return False
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        cutoff = self._retention_clock().astimezone(UTC) - timedelta(
            days=self._conversation_retention_days
        )
        return parsed.astimezone(UTC) <= cutoff

    def _session_expired(self, session_id: str) -> bool:
        if self._conversation_retention_days <= 0:
            return False
        getter = getattr(self._transcript, "last_activity_at", None)
        if not callable(getter):
            return False
        return self._activity_expired(getter(session_id))

    def _require_session(
        self, identity: AuthenticatedIdentity, session_id: str, *, allow_expired: bool = False
    ) -> None:
        owner = self._transcript.owner(session_id)
        if owner is None or owner != (identity.owner_ref, identity.tenant_id):
            raise SessionAccessDenied("session does not exist in the actor's scope")
        if not allow_expired and self._session_expired(session_id):
            raise SessionAccessDenied("session is no longer available under the retention policy")

    async def _require_delegated_read(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str | None = None,
    ) -> None:
        if identity.delegation_ref is None:
            return
        if "session:read" not in identity.scopes:
            raise SessionAccessDenied("delegation does not authorize session history")
        await self._require_current_delegation(identity, session_id, run_id)

    async def _require_current_search_delegation(self, identity: AuthenticatedIdentity) -> None:
        if identity.delegation_ref is None:
            return
        if "session:read" not in identity.scopes:
            raise SessionAccessDenied("delegation does not authorize session history")
        await self._require_current_delegation(
            identity,
            session_id=self._id_factory("session_search"),
        )

    async def _require_current_delegation(
        self,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str | None = None,
    ) -> None:
        if identity.delegation_ref is None:
            return
        verifier = self._delegation_verifier
        if verifier is None:
            raise SessionAccessDenied("delegation verifier is unavailable")
        context = identity.execution_context(
            run_id=run_id or self._id_factory("session_access"),
            trace_id=self._id_factory("trace"),
            session_id=session_id,
        )
        try:
            current = await verifier.is_current(context)
        except Exception:
            current = False
        if not current:
            raise SessionAccessDenied("delegation is no longer current")


class _SessionHistoryAccess:
    """Run-scoped verifier for the exact history refs frozen at admission/resume."""

    def __init__(
        self,
        service: SessionService,
        *,
        identity: AuthenticatedIdentity,
        session_id: str,
        run_id: str,
        history: tuple[ContextMessage, ...],
    ) -> None:
        self._service = service
        self._identity = identity
        self._session_id = session_id
        self._run_id = run_id
        self._refs = tuple(
            message.source.ref_id
            for message in history
            if message.source.kind is SourceKind.SESSION_HISTORY
        )
        self._expected = tuple(
            message for message in history if message.source.kind is SourceKind.SESSION_HISTORY
        )

    async def ensure_current(self, context: ExecutionContext) -> None:
        identity = self._identity
        if (
            context.run_id != self._run_id
            or context.session_id != self._session_id
            or context.principal_id != identity.principal_id
            or context.principal_kind != identity.principal_kind
            or context.authorization_subject_ref != identity.authorization_subject_ref
            or context.delegation_ref != identity.delegation_ref
            or context.tenant_id != identity.tenant_id
        ):
            raise ContextSourceUnavailable(
                "Session history access binding changed",
                safe_error_code="session_history_unavailable",
            )
        try:
            self._service._require_session(identity, self._session_id)
            if (
                self._refs
                and identity.delegation_ref is not None
                and "session:read" not in identity.scopes
            ):
                raise SessionAccessDenied("delegation no longer authorizes Session history")
            await self._service._require_current_delegation(
                identity, self._session_id, self._run_id
            )
            owner = self._service._transcript.owner(self._session_id)
            if owner is None:
                raise HistoryReferenceUnavailable("Session owner is missing")
            owner_ref, tenant_id = owner
            actor = CommandActor(
                principal_id=owner_ref,
                tenant_id=tenant_id,
                session_id=self._session_id,
            )
            await self._service._history_reader.verify_refs(
                actor,
                self._refs,
                self._expected,
            )
        except HistoryReferenceUnavailable as error:
            raise ContextSourceUnavailable(
                "Session history references changed",
                safe_error_code="session_history_changed",
            ) from error
        except Exception as error:
            raise ContextSourceUnavailable(
                "Session history is no longer available",
                safe_error_code="session_history_unavailable",
            ) from error


def _validate_authorized_search(keywords: tuple[str, ...], limit: int) -> None:
    if (
        not isinstance(keywords, tuple)
        or not 1 <= len(keywords) <= 8
        or any(not term.strip() or len(term.strip()) > 128 for term in keywords)
        or isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= 51
    ):
        raise ValueError("authorized transcript search must be bounded")


def _journal_result_text(result: ToolResult) -> str:
    """Render a Journal ToolResult as the canonical text the model may re-read."""

    payload: dict[str, Any] = {"status": result.status.value}
    if result.output is not None:
        payload["output"] = result.output
    if result.error_category is not None:
        payload["error_category"] = result.error_category.value
    if result.error_code is not None:
        payload["error_code"] = result.error_code
    return canonical_json_bytes(payload).decode("utf-8")


__all__ = [
    "ArtifactUnavailable",
    "CommandVersionConflict",
    "IdempotencyConflict",
    "SessionAccessDenied",
    "SessionAdmissionFailed",
    "SessionBusy",
    "SessionRunView",
    "SessionService",
]
