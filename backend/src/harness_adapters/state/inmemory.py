"""InMemory Run Journal。

只保证当前进程内的事件循环原子性：``commit`` 不含 ``await``，因此同一事件
循环中的并发提交要么完整生效，要么在 CAS 冲突时完全不生效。**不得**把它
声称为跨进程恢复或崩溃安全存储。
"""

from __future__ import annotations

from dataclasses import replace

from harness_core.contracts.approval import ApprovalCommandReceipt, ApprovalRequest
from harness_core.contracts.artifacts import (
    ARTIFACT_ERROR_RUN_QUOTA_EXCEEDED,
    MAX_RUN_ARTIFACT_BYTES,
    ArtifactError,
    StoredToolResultArtifact,
    ToolResultArtifactDraft,
)
from harness_core.contracts.codec import utc_now
from harness_core.contracts.events import EventEnvelope
from harness_core.contracts.execution import (
    TERMINAL_RUN_STATUSES,
    RunResult,
    RunState,
    StepRecord,
)
from harness_core.contracts.interaction import AskUserQuestion, UserInputCommandReceipt
from harness_core.contracts.journal import (
    CommitResult,
    JournalCommit,
    JournalError,
    LoopFactRecord,
    ProviderContinuationRecord,
)
from harness_core.contracts.models import FinalAnswer
from harness_core.contracts.recovery import RecoveryAttempt
from harness_core.contracts.session import (
    CancelCommandReceipt,
    PauseCommandReceipt,
    ResumeCommandReceipt,
)
from harness_core.contracts.task_query import (
    TaskQueryConflictError,
    TaskQueryKey,
    TaskQueryQueueFullError,
    TaskQueryRecord,
    TaskQueryStatus,
)
from harness_core.contracts.tools import ToolInvocation, ToolResult
from harness_core.ports.admission import AdmissionState
from harness_core.ports.recovery import JournalLease
from harness_core.ports.task_query import TaskQueryPort
from harness_core.state.checkpoint import RunCheckpoint
from harness_core.state.commit import project_tool_result_for_journal, validate_journal_commit

from .approvals import validate_approval_replay, validate_approval_update


class InMemoryRunJournal:
    def __init__(self) -> None:
        self._runs: dict[str, RunState] = {}
        self._events: dict[str, tuple[EventEnvelope, ...]] = {}
        self._steps: dict[str, dict[str, StepRecord]] = {}
        self._intents: dict[str, ToolInvocation] = {}
        self._results: dict[str, ToolResult] = {}
        self._run_results: dict[str, RunResult] = {}
        self._final_answers: dict[str, FinalAnswer] = {}
        self._checkpoints: dict[str, RunCheckpoint] = {}
        self._provider_continuations: dict[str, ProviderContinuationRecord] = {}
        self._cancel_receipts: dict[str, CancelCommandReceipt] = {}
        self._pause_receipts: dict[str, PauseCommandReceipt] = {}
        self._resume_receipts: dict[str, ResumeCommandReceipt] = {}
        self._approvals: dict[str, ApprovalRequest] = {}
        self._approval_receipts: dict[str, ApprovalCommandReceipt] = {}
        self._questions: dict[str, AskUserQuestion] = {}
        self._user_input_receipts: dict[str, UserInputCommandReceipt] = {}
        self._loop_facts: dict[str, list[LoopFactRecord]] = {}
        self._loop_facts_by_id: dict[tuple[str, str], LoopFactRecord] = {}
        self._recovery_attempts: dict[str, RecoveryAttempt] = {}
        self._lease: JournalLease | None = None

    async def commit(self, commit: JournalCommit) -> CommitResult:
        current = self._runs.get(commit.run_id)
        existing_events = self._events.get(commit.run_id, ())
        existing_steps = self._steps.get(commit.run_id, {})
        current_checkpoint = self._checkpoints.get(commit.run_id)
        max_fact_sequence = len(self._loop_facts.get(commit.run_id, ()))
        existing_approvals: dict[str, ApprovalRequest] = {}
        if commit.approval_request is not None:
            prior_approval = self._approvals.get(commit.approval_request.approval_id)
            if prior_approval is not None:
                existing_approvals[prior_approval.approval_id] = prior_approval
        existing_questions: dict[str, AskUserQuestion] = {}
        if commit.question is not None:
            prior_question = self._questions.get(commit.question.question_id)
            if prior_question is not None:
                existing_questions[prior_question.question_id] = prior_question
        last_sequence = validate_journal_commit(
            commit,
            current_state=current,
            existing_events=existing_events,
            existing_steps=existing_steps,
            existing_intents=self._intents,
            existing_results=self._results,
            existing_run_result=self._run_results.get(commit.run_id),
            existing_final_answer=self._final_answers.get(commit.run_id),
            existing_approvals=existing_approvals,
            existing_questions=existing_questions,
            current_checkpoint=current_checkpoint,
            max_accepted_fact_sequence=max_fact_sequence,
        )

        # 所有校验通过后才写入，保证冲突时没有任何部分提交。
        self._runs[commit.run_id] = commit.new_state
        if commit.events:
            self._events[commit.run_id] = existing_events + commit.events
        for intent in commit.invocation_intents:
            self._intents[intent.invocation_id] = intent
        for result in commit.invocation_results:
            self._results[result.invocation_id] = project_tool_result_for_journal(result)
        if commit.steps:
            run_steps = self._steps.setdefault(commit.run_id, {})
            for step in commit.steps:
                run_steps[step.step_id] = step
        if commit.run_result is not None:
            self._run_results.setdefault(commit.run_id, commit.run_result)
        if commit.final_answer is not None:
            self._final_answers.setdefault(commit.run_id, commit.final_answer)
        if commit.checkpoint is not None:
            self._checkpoints[commit.run_id] = commit.checkpoint
        if commit.provider_continuation is not None:
            # 只保留该 Run 最新一次已提交模型调用的续接状态。
            self._provider_continuations[commit.run_id] = commit.provider_continuation
        if commit.approval_request is not None:
            self._approvals[commit.approval_request.approval_id] = commit.approval_request
        if commit.question is not None:
            self._questions[commit.question.question_id] = commit.question
        if commit.user_input_receipt is not None:
            self._user_input_receipts[commit.user_input_receipt.command_id] = (
                commit.user_input_receipt
            )
        return CommitResult(
            run_id=commit.run_id,
            state_version=commit.new_state.state_version,
            last_durable_sequence=last_sequence,
            events_accepted=len(commit.events),
        )

    async def load_run(self, run_id: str) -> RunState | None:
        return self._runs.get(run_id)

    async def load_runs(self, run_ids: tuple[str, ...]) -> dict[str, RunState]:
        return {
            run_id: self._runs[run_id] for run_id in dict.fromkeys(run_ids) if run_id in self._runs
        }

    async def accept_fact(self, fact: LoopFactRecord) -> LoopFactRecord:
        if fact.fact_sequence != 0:
            raise JournalError("AcceptFact requests must not assign fact_sequence")
        if fact.run_id not in self._runs:
            raise JournalError("cannot accept a Loop fact for an unknown Run")
        key = (fact.run_id, fact.fact_id)
        existing = self._loop_facts_by_id.get(key)
        if existing is not None:
            if existing.fact_type != fact.fact_type or existing.fact_digest != fact.fact_digest:
                raise JournalError(f"fact_id {fact.fact_id!r} has different content")
            return existing
        records = self._loop_facts.setdefault(fact.run_id, [])
        accepted = replace(fact, fact_sequence=len(records) + 1)
        records.append(accepted)
        self._loop_facts_by_id[key] = accepted
        return accepted

    async def list_facts(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
    ) -> tuple[LoopFactRecord, ...]:
        return tuple(
            fact for fact in self._loop_facts.get(run_id, ()) if fact.fact_sequence > after_sequence
        )

    async def load_checkpoint(self, run_id: str) -> RunCheckpoint | None:
        return self._checkpoints.get(run_id)

    async def list_events(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int | None = None,
    ) -> tuple[EventEnvelope, ...]:
        events = tuple(
            event
            for event in self._events.get(run_id, ())
            if event.sequence is not None and event.sequence > after_sequence
        )
        if limit is None:
            return events
        return events[:limit]

    async def load_invocation(self, invocation_id: str) -> ToolInvocation | None:
        return self._intents.get(invocation_id)

    async def load_result(self, invocation_id: str) -> ToolResult | None:
        return self._results.get(invocation_id)

    async def list_steps(self, run_id: str) -> tuple[StepRecord, ...]:
        return tuple(self._steps.get(run_id, {}).values())

    async def load_run_result(self, run_id: str) -> RunResult | None:
        return self._run_results.get(run_id)

    async def load_final_answer(self, run_id: str) -> FinalAnswer | None:
        return self._final_answers.get(run_id)

    async def load_latest_provider_continuation(
        self, run_id: str
    ) -> ProviderContinuationRecord | None:
        return self._provider_continuations.get(run_id)

    async def load_cancel_receipt(self, command_id: str) -> CancelCommandReceipt | None:
        return self._cancel_receipts.get(command_id)

    async def has_cancel_receipt(self, run_id: str) -> bool:
        return any(receipt.run_id == run_id for receipt in self._cancel_receipts.values())

    async def save_cancel_receipt(self, receipt: CancelCommandReceipt) -> CancelCommandReceipt:
        existing = self._cancel_receipts.get(receipt.command_id)
        if existing is not None:
            if (
                existing.command_digest != receipt.command_digest
                or existing.run_id != receipt.run_id
            ):
                raise JournalError(f"command_id {receipt.command_id} has different content")
            return existing
        self._cancel_receipts[receipt.command_id] = receipt
        return receipt

    async def load_pause_receipt(self, command_id: str) -> PauseCommandReceipt | None:
        return self._pause_receipts.get(command_id)

    async def save_pause_receipt(self, receipt: PauseCommandReceipt) -> PauseCommandReceipt:
        existing = self._pause_receipts.get(receipt.command_id)
        if existing is not None:
            if (
                existing.command_digest != receipt.command_digest
                or existing.run_id != receipt.run_id
            ):
                raise JournalError(f"command_id {receipt.command_id} has different content")
            return existing
        self._pause_receipts[receipt.command_id] = receipt
        return receipt

    async def load_resume_receipt(self, command_id: str) -> ResumeCommandReceipt | None:
        return self._resume_receipts.get(command_id)

    async def claim_resume_receipt(
        self, receipt: ResumeCommandReceipt
    ) -> tuple[ResumeCommandReceipt, bool]:
        existing = self._resume_receipts.get(receipt.command_id)
        if existing is not None:
            if (
                existing.command_digest != receipt.command_digest
                or existing.run_id != receipt.run_id
            ):
                raise JournalError(f"command_id {receipt.command_id} has different content")
            return existing, False
        self._resume_receipts[receipt.command_id] = receipt
        return receipt, True

    async def complete_resume_receipt(self, receipt: ResumeCommandReceipt) -> ResumeCommandReceipt:
        existing = self._resume_receipts.get(receipt.command_id)
        if (
            existing is None
            or existing.run_id != receipt.run_id
            or existing.command_digest != receipt.command_digest
        ):
            raise JournalError(f"resume command {receipt.command_id} has no matching claim")
        if existing.phase == "completed":
            return existing
        self._resume_receipts[receipt.command_id] = receipt
        return receipt

    async def load_approval(self, approval_id: str) -> ApprovalRequest | None:
        return self._approvals.get(approval_id)

    async def load_approval_receipt(self, command_id: str) -> ApprovalCommandReceipt | None:
        return self._approval_receipts.get(command_id)

    async def commit_approval_resolution(
        self,
        *,
        expected_state_version: int,
        expected: ApprovalRequest,
        updated: ApprovalRequest,
        receipt: ApprovalCommandReceipt,
    ) -> ApprovalCommandReceipt:
        existing_receipt = self._approval_receipts.get(receipt.command_id)
        if existing_receipt is not None:
            return validate_approval_replay(existing_receipt, receipt)
        current_state = self._runs.get(expected.run_id)
        if (
            current_state is None
            or current_state.state_version != expected_state_version
            or current_state.status.value != "waiting_approval"
            or current_state.pending_approval_ref != expected.approval_id
        ):
            raise JournalError("approval command Run state changed")
        current = self._approvals.get(expected.approval_id)
        if current != expected:
            raise JournalError("approval request changed before command commit")
        validate_approval_update(expected, updated, receipt)
        self._approvals[updated.approval_id] = updated
        self._approval_receipts[receipt.command_id] = receipt
        return receipt

    async def load_question(self, question_id: str) -> AskUserQuestion | None:
        return self._questions.get(question_id)

    async def load_user_input_receipt(self, command_id: str) -> UserInputCommandReceipt | None:
        return self._user_input_receipts.get(command_id)

    async def commit_user_input(
        self,
        *,
        commit: JournalCommit,
        fact: LoopFactRecord,
    ) -> tuple[CommitResult, LoopFactRecord]:
        if commit.question is None or commit.user_input_receipt is None:
            raise JournalError("commit_user_input requires a question and its receipt")
        receipt = commit.user_input_receipt
        existing = self._user_input_receipts.get(receipt.command_id)
        if existing is not None:
            if (
                existing.command_digest != receipt.command_digest
                or existing.run_id != receipt.run_id
                or existing.question_id != receipt.question_id
            ):
                raise JournalError("user-input command was reused with different content")
            state = self._runs.get(commit.run_id)
            stored_fact = self._loop_facts_by_id.get((fact.run_id, fact.fact_id))
            if state is None or stored_fact is None:
                raise JournalError("replayed user-input command has no committed result")
            return (
                CommitResult(
                    run_id=commit.run_id,
                    state_version=state.state_version,
                    last_durable_sequence=state.last_durable_sequence,
                    events_accepted=0,
                ),
                stored_fact,
            )
        key = (fact.run_id, fact.fact_id)
        previous_fact = self._loop_facts_by_id.get(key)
        accepted_fact = await self.accept_fact(fact)
        try:
            result = await self.commit(commit)
        except BaseException:
            if previous_fact is None:
                self._loop_facts_by_id.pop(key, None)
                records = self._loop_facts.get(fact.run_id)
                if records is not None and records and records[-1] == accepted_fact:
                    records.pop()
                if records == []:
                    self._loop_facts.pop(fact.run_id, None)
            raise
        return result, accepted_fact

    # -- Host supervision surface (process-local test support only) --------

    async def list_unfinished_runs(self) -> tuple[RunState, ...]:
        return tuple(
            state for state in self._runs.values() if state.status not in TERMINAL_RUN_STATUSES
        )

    async def list_unfinished_admissions(self) -> tuple[AdmissionState, ...]:
        return ()

    async def count_steps(self, run_id: str) -> int:
        return len(self._steps.get(run_id, {}))

    async def load_recovery_attempt(self, run_id: str) -> RecoveryAttempt | None:
        return self._recovery_attempts.get(run_id)

    async def save_recovery_attempt(self, attempt: RecoveryAttempt) -> RecoveryAttempt:
        self._recovery_attempts[attempt.run_id] = attempt
        return attempt

    async def claim_journal_lease(
        self,
        owner_id: str,
        *,
        now: float,
        expires_at: float,
    ) -> JournalLease | None:
        current = self._lease
        if current is not None and current.owner_id != owner_id and current.expires_at > now:
            return None
        version = 1 if current is None else current.version + 1
        claimed_at = now
        if current is not None and current.owner_id == owner_id:
            claimed_at = current.claimed_at
        self._lease = JournalLease(
            name=current.name if current is not None else "run-execution",
            owner_id=owner_id,
            claimed_at=claimed_at,
            expires_at=expires_at,
            version=version,
        )
        return self._lease

    async def renew_journal_lease(
        self,
        lease: JournalLease,
        *,
        now: float,
        expires_at: float,
    ) -> JournalLease | None:
        current = self._lease
        if (
            current is None
            or current.name != lease.name
            or current.owner_id != lease.owner_id
            or current.version != lease.version
        ):
            return None
        self._lease = replace(current, expires_at=expires_at, version=current.version + 1)
        return self._lease

    async def release_journal_lease(self, lease: JournalLease) -> None:
        current = self._lease
        if current is None:
            return None
        if current.name == lease.name and current.owner_id == lease.owner_id:
            self._lease = None


class InMemoryTaskQueryStore(TaskQueryPort):
    """Single-process Task Query store; it does not provide crash recovery."""

    def __init__(self) -> None:
        self._by_scope: dict[TaskQueryKey, TaskQueryRecord] = {}
        self._by_id: dict[str, TaskQueryRecord] = {}

    async def accept(
        self,
        record: TaskQueryRecord,
        *,
        queue_capacity: int = 100,
    ) -> TaskQueryRecord:
        # No await occurs between these checks and writes, so one process event loop
        # observes an atomic scoped admission. This is not cross-process durability.
        existing = self._by_scope.get(record.scope_key)
        if existing is not None:
            if existing.receipt.request_digest != record.receipt.request_digest:
                raise TaskQueryConflictError(
                    "submission key was already used for different content"
                )
            return existing

        query_id = record.receipt.query_id
        if query_id in self._by_id:
            raise TaskQueryConflictError("query_id is already assigned")
        pending = sum(
            value.receipt.status
            in {
                TaskQueryStatus.ACCEPTED,
                TaskQueryStatus.WAITING_DEPENDENCY,
                TaskQueryStatus.READY,
            }
            for value in self._by_scope.values()
        )
        if pending >= queue_capacity:
            raise TaskQueryQueueFullError("Task Query queue is full")
        self._by_scope[record.scope_key] = record
        self._by_id[query_id] = record
        return record

    async def get_by_submission(self, scope_key: TaskQueryKey) -> TaskQueryRecord | None:
        return self._by_scope.get(scope_key)

    async def get_by_id(self, query_id: str) -> TaskQueryRecord | None:
        return self._by_id.get(query_id)


class InMemoryToolResultArtifacts:
    """InMemory Artifact store for offline tests; 不声称跨进程持久化。"""

    def __init__(self) -> None:
        # Keyed by (run_id, artifact_ref): a content address alone does not prove ownership, so
        # two Runs that capture identical bytes keep separate rows instead of sharing one.
        self._artifacts: dict[tuple[str, str], StoredToolResultArtifact] = {}
        self._run_ids: dict[str, set[str]] = {}

    async def store(self, draft: ToolResultArtifactDraft) -> StoredToolResultArtifact:
        existing = self._artifacts.get((draft.run_id, draft.artifact_ref))
        if existing is not None:
            return existing
        used = sum(
            value.byte_size for value in self._artifacts.values() if value.run_id == draft.run_id
        )
        if used + draft.byte_size > MAX_RUN_ARTIFACT_BYTES:
            raise ArtifactError(ARTIFACT_ERROR_RUN_QUOTA_EXCEEDED)
        stored = StoredToolResultArtifact(
            artifact_ref=draft.artifact_ref,
            run_id=draft.run_id,
            invocation_id=draft.invocation_id,
            tenant_id=draft.tenant_id,
            principal_id=draft.principal_id,
            capture_reason=draft.capture_reason,
            media_type=draft.media_type,
            byte_size=draft.byte_size,
            sha256=draft.sha256,
            preview=draft.preview,
            content=draft.content,
            created_at=draft.created_at if draft.created_at is not None else utc_now(),
        )
        self._artifacts[(stored.run_id, stored.artifact_ref)] = stored
        return stored

    async def load(
        self,
        artifact_ref: str,
        *,
        tenant_id: str,
        principal_id: str,
        run_id: str | None = None,
    ) -> StoredToolResultArtifact | None:
        if run_id is not None:
            stored = self._artifacts.get((run_id, artifact_ref))
        else:
            stored = next(
                (value for (_, ref), value in self._artifacts.items() if ref == artifact_ref),
                None,
            )
        if stored is None:
            return None
        if stored.tenant_id != tenant_id or stored.principal_id != principal_id:
            return None
        return stored

    async def purge_run(self, run_id: str) -> int:
        refs = [key for key, value in self._artifacts.items() if value.run_id == run_id]
        for key in refs:
            del self._artifacts[key]
        return len(refs)

    def bind_run(self, run_id: str, *, session_id: str) -> None:
        """Test wiring: remember which Session owns a Run for purge_session."""

        self._run_ids.setdefault(session_id, set()).add(run_id)

    async def purge_session(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        session_id: str,
    ) -> int:
        refs = [
            key
            for key, value in self._artifacts.items()
            if value.tenant_id == tenant_id
            and value.principal_id == principal_id
            and value.run_id in self._run_ids.get(session_id, set())
        ]
        for key in refs:
            del self._artifacts[key]
        return len(refs)

    async def prune_orphans(self, *, older_than_seconds: float = 86_400.0) -> int:
        return 0


__all__ = [
    "InMemoryRunJournal",
    "InMemoryTaskQueryStore",
    "InMemoryToolResultArtifacts",
]
