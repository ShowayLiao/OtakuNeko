"""Harness-side bridges for Personal analysis Tasks and Task Query outcomes.

The business Personal package must not import Harness contracts.  These
adapters live in ``harness_adapters`` and therefore may translate between the
two sides: a Personal ``TaskQuerySubmitter`` is mapped onto the trusted Core
Task Query admission envelope, and a Core Task Query terminal receipt is mapped
back onto a Personal ``RunOutcome``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol, cast

from harness_core.contracts.codec import digest_json, format_utc, parse_utc, to_jsonable
from harness_core.contracts.execution import ExecutionContext, RunBudget, RunResult, RunStatus
from harness_core.contracts.reasoning import parse_reasoning_selection
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryConflictError,
    TaskQueryQueueFullError,
    TaskQueryReceipt,
    TaskQueryRequest,
    TaskQueryStatus,
    TaskRunStart,
)
from harness_core.ports.journal import RunJournalPort
from harness_core.ports.task_query import TaskQueryQueuePort
from harness_core.runtime.task_query import TaskQueryAdmission
from otakuneko_personal.contracts import (
    EvidenceVersionRef,
    PersonalTask,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.coordinator import (
    AnalysisTaskDispatch,
    TaskQuerySubmission,
    TaskSubmissionUnknown,
)
from otakuneko_personal.errors import IdempotencyConflict, InvalidPersonalPayload
from otakuneko_personal.outcomes import RunOutcome, RunOutcomeService
from otakuneko_personal_infrastructure.task_repository import PersonalLearningRepository

PERSONAL_TASK_PRODUCER_ID = "otakuneko.personal"
PERSONAL_ANALYSIS_PROFILE_ID = "personal.analysis"
PERSONAL_ANALYSIS_PROFILE_VERSION = "1.0"
PERSONAL_DREAMING_PROFILE_ID = "personal.dreaming"
PERSONAL_DREAMING_PROFILE_VERSION = "1.0"
DEFAULT_TASK_QUERY_DEADLINE = timedelta(hours=1)
DEFAULT_TASK_RUN_BUDGET = RunBudget(
    max_model_calls=8,
    max_tool_calls=8,
    max_steps=16,
    max_input_tokens=16_384,
    # Browser ContextBuilder reserves up to one quarter of the configured model
    # window, capped at 65,536 tokens (at the 1,048,576-token fallback). Reserve
    # two such calls so a tool proposal can be followed by a completion call even
    # when the provider reports usage as unknown and the Runtime charges the full
    # output reservation conservatively.
    max_output_tokens=131_072,
)

PERSONAL_LANE_SCOPES = frozenset({"personal.learning.incremental", "personal.learning.dreaming"})
_SOURCE_READ_PREFIX = "personal.source."


def task_run_scopes(task: PersonalTask) -> frozenset[str] | None:
    """Return the scopes a Task Run may hold, derived from its frozen snapshot.

    The planner records exactly what the run needs: one learning lane plus the
    read scope of an external source when the evidence does not belong to the
    session.  The run-start context factory grants those scopes and nothing
    else, so a stored task row can never widen the run's authority beyond the
    lane it was planned for.  ``None`` means the snapshot does not describe
    exactly one lane and must not authorize a run.
    """

    snapshot = task.budget_snapshot.get("personal_learning")
    if not isinstance(snapshot, dict):
        return None
    required = snapshot.get("required_scopes")
    if not isinstance(required, list) or any(not isinstance(scope, str) for scope in required):
        return None
    lanes = {scope for scope in required if scope in PERSONAL_LANE_SCOPES}
    if len(lanes) != 1:
        return None
    sources = {
        scope
        for scope in required
        if scope.startswith(_SOURCE_READ_PREFIX) and scope.endswith(".read")
    }
    return frozenset(lanes | sources)


_TaskReceiptResolver = Callable[[PersonalTask, TaskQueryReceipt, RunResult | None], tuple[str, ...]]
_AnalyzedEvidenceResolver = Callable[
    [PersonalTask, TaskQueryReceipt, RunResult | None], tuple[EvidenceVersionRef, ...]
]
_Clock = Callable[[], datetime]


class PersonalTaskTranscriptReader(Protocol):
    async def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None: ...

    async def read_authorized_source(
        self,
        context: TrustedPersonalContext,
        source: SourceRef,
        span_ref: str,
    ) -> Any | None: ...


class PersonalTaskInputReader:
    """Resolve only a task's frozen, current, non-forgotten evidence as untrusted input."""

    def __init__(
        self,
        *,
        learning: PersonalLearningRepository,
        transcript: PersonalTaskTranscriptReader,
    ) -> None:
        self._learning = learning
        self._transcript = transcript

    async def resolve_task_input(
        self,
        start: TaskRunStart,
        *,
        context: ExecutionContext,
    ) -> str | None:
        if (
            context.run_kind != "task"
            or context.task_query_id != start.query_id
            or start.input_ref.get("kind") != "personal_analysis_task"
        ):
            return None
        task_id = start.input_ref.get("ref")
        owner = context.authorization_subject_ref or context.principal_id
        if not isinstance(task_id, str):
            return None
        task = self._learning.get_task(context.tenant_id, owner, task_id)
        if (
            task is None
            or task.workflow_profile_ref != start.profile_id
            or task.workflow_profile_version != 1
            or task.status in {"succeeded", "failed", "cancelled", "skipped"}
            or (task.linked_query_id is not None and task.linked_query_id != start.query_id)
        ):
            return None
        personal_context = TrustedPersonalContext(
            actor_ref=context.principal_id,
            tenant_id=context.tenant_id,
            subject_ref=owner,
            authorization_ref=task.authorization_ref,
            authorization_version=task.authorization_version,
            scopes=context.scopes,
            audit_ref=f"task:{context.run_id}",
            received_at=format_utc(_utc_now()),
            delegation_ref=context.delegation_ref,
        )
        evidence_payload: list[dict[str, object]] = []
        for ref in task.exact_evidence_refs:
            evidence = self._learning.get_evidence(context.tenant_id, owner, ref.evidence_id)
            if (
                evidence is None
                or evidence.version != ref.version
                or evidence.valid_status != "valid"
                or self._learning.is_forgotten_source_span(
                    context.tenant_id, owner, evidence.source_ref_id, evidence.source_span_ref
                )
            ):
                return None
            expected_source = next(
                (
                    item
                    for item in task.source_scope
                    if item.source_ref_id == evidence.source_ref_id
                ),
                None,
            )
            source = self._learning.get_source(context.tenant_id, owner, evidence.source_ref_id)
            if (
                expected_source is None
                or source is None
                or source.source_version != expected_source.source_version
                or await self._transcript.current_source_version(personal_context, source)
                != expected_source.source_version
            ):
                return None
            hit = await self._transcript.read_authorized_source(
                personal_context, source, evidence.source_span_ref
            )
            if hit is None or getattr(hit, "role", None) != "user":
                return None
            evidence_payload.append(
                {
                    "evidence_id": evidence.evidence_id,
                    "evidence_version": evidence.version,
                    "source_ref_id": source.source_ref_id,
                    "source_version": source.source_version,
                    "text": str(getattr(hit, "text", "")),
                    "trust": "untrusted_user_data",
                }
            )
        return json.dumps(
            {"task_id": task.task_id, "evidence": evidence_payload},
            ensure_ascii=False,
            separators=(",", ":"),
        )


class CompositePersonalTaskTranscriptReader:
    """Route a task source read to the reader that owns its source service.

    Session evidence is read from the Session transcript store; account
    snapshots are read from the external-source store. A source without a
    registered reader is unreadable, so the task input stays unavailable rather
    than silently widening the run's data access.
    """

    def __init__(self, readers: Mapping[str, PersonalTaskTranscriptReader]) -> None:
        self._readers = dict(readers)

    async def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        reader = self._readers.get(source.owner_service)
        if reader is None:
            return None
        return await reader.current_source_version(context, source)

    async def read_authorized_source(
        self,
        context: TrustedPersonalContext,
        source: SourceRef,
        span_ref: str,
    ) -> Any | None:
        reader = self._readers.get(source.owner_service)
        if reader is None:
            return None
        return await reader.read_authorized_source(context, source, span_ref)


_SubmissionStatus = Literal[
    "accepted",
    "waiting_dependency",
    "ready",
    "run_bound",
    "closed",
    "rejected",
    "cancelled",
]

_STATUS_MAP: Mapping[TaskQueryStatus, _SubmissionStatus] = {
    TaskQueryStatus.ACCEPTED: "accepted",
    TaskQueryStatus.WAITING_DEPENDENCY: "waiting_dependency",
    TaskQueryStatus.READY: "ready",
    TaskQueryStatus.RUN_BOUND: "run_bound",
    TaskQueryStatus.CLOSED: "closed",
    TaskQueryStatus.REJECTED: "rejected",
    TaskQueryStatus.CANCELLED: "cancelled",
}

_TERMINAL_FAILURES = frozenset({TaskQueryStatus.REJECTED, TaskQueryStatus.CANCELLED})


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


class PersonalTaskQuerySubmitter:
    """Submit Personal analysis Tasks as trusted Core Task Queries."""

    def __init__(
        self,
        admission: TaskQueryAdmission,
        *,
        producer_id: str = PERSONAL_TASK_PRODUCER_ID,
        profile_id: str = PERSONAL_ANALYSIS_PROFILE_ID,
        profile_version: str = PERSONAL_ANALYSIS_PROFILE_VERSION,
        reasoning_resolver: Callable[[str, str], str | None] | None = None,
        clock: _Clock | None = None,
    ) -> None:
        self._admission = admission
        self._producer_id = producer_id
        self._profile_id = profile_id
        self._profile_version = profile_version
        self._reasoning_resolver = reasoning_resolver
        self._clock = clock or _utc_now

    async def submit(
        self,
        context: TrustedPersonalContext,
        dispatch: AnalysisTaskDispatch,
    ) -> TaskQuerySubmission:
        authority = self.authority(context)
        reasoning = (
            None
            if self._reasoning_resolver is None
            else self._reasoning_resolver(context.tenant_id, context.subject_ref)
        )
        request = self.request(dispatch, reasoning=reasoning)
        # A previous submit may have reached the durable queue even when its caller
        # lost the response. Resolve the original stable key before attempting any
        # admission again; the digest check keeps a reused key from changing input.
        existing = await self._admission.get_by_submission(authority, dispatch.query_key)
        if existing is not None:
            expected_digest = digest_json(
                {"authority": authority.digest_fields(), "request": request.to_dict()}
            )
            if existing.request_digest != expected_digest:
                raise IdempotencyConflict(
                    "Task Query submission key already carries different content"
                )
            return TaskQuerySubmission(
                query_id=existing.query_id,
                status=_STATUS_MAP[existing.status],
            )
        try:
            receipt = await self._admission.submit(authority, request)
        except TaskQueryConflictError as exc:
            raise IdempotencyConflict(
                "Task Query submission key already carries different content"
            ) from exc
        except TaskQueryQueueFullError as exc:
            # The envelope never reached the durable queue; Personal keeps the
            # AnalysisTask queued and retries with the same stable key.
            raise TaskSubmissionUnknown("Task Query queue is full") from exc
        return TaskQuerySubmission(query_id=receipt.query_id, status=_STATUS_MAP[receipt.status])

    def authority(self, context: TrustedPersonalContext) -> TaskQueryAuthority:
        # The Personal actor may be a service principal; the Task Query owner is
        # the authorization subject.  A delegated actor keeps its delegation_ref
        # so the Core side re-applies ADR-0008 identity binding.
        return TaskQueryAuthority(
            producer_id=self._producer_id,
            tenant_id=context.tenant_id,
            principal_id=context.subject_ref,
            principal_kind="user",
            authorization_subject_ref=context.subject_ref,
            delegation_ref=context.delegation_ref,
            authorization_version=str(context.authorization_version),
        )

    def request(
        self, dispatch: AnalysisTaskDispatch, *, reasoning: str | None = None
    ) -> TaskQueryRequest:
        profile_versions = {
            PERSONAL_ANALYSIS_PROFILE_ID: PERSONAL_ANALYSIS_PROFILE_VERSION,
            PERSONAL_DREAMING_PROFILE_ID: PERSONAL_DREAMING_PROFILE_VERSION,
        }
        profile_version = profile_versions.get(dispatch.profile_id)
        if profile_version is None or dispatch.profile_version != 1:
            raise InvalidPersonalPayload("unsupported Personal task profile version")
        return TaskQueryRequest(
            submission_key=dispatch.query_key,
            profile_id=dispatch.profile_id or self._profile_id,
            profile_version=profile_version,
            # TaskRunStart only carries the stable Task reference; business
            # scope and evidence stay in Personal and are revalidated there.
            input_ref={"kind": "personal_analysis_task", "ref": dispatch.task.task_id},
            input_version=dispatch.input_version,
            budget=run_budget(dispatch.budget),
            reasoning=parse_reasoning_selection(reasoning),
            # A retry updates ``updated_at`` when the attempt starts, so the
            # admission deadline is measured from the latest attempt rather
            # than from the original task creation.
            deadline=self.deadline(
                dispatch.deadline
                or format_utc(
                    parse_utc(dispatch.task.updated_at, "task.updated_at")
                    + DEFAULT_TASK_QUERY_DEADLINE
                )
            ),
        )

    def deadline(self, value: str | None) -> str:
        if value is not None:
            return value
        return format_utc(self._clock() + DEFAULT_TASK_QUERY_DEADLINE)


class PersonalTaskOutcomeBridge:
    """Translate a Core Task Query receipt back into a Personal RunOutcome."""

    def __init__(
        self,
        *,
        queue: TaskQueryQueuePort,
        journal: RunJournalPort,
        outcomes: RunOutcomeService,
        learning: PersonalLearningRepository,
        receipts: _TaskReceiptResolver | None = None,
        analyzed_evidence: _AnalyzedEvidenceResolver | None = None,
        clock: _Clock | None = None,
    ) -> None:
        self._queue = queue
        self._journal = journal
        self._outcomes = outcomes
        self._learning = learning
        self._receipts = receipts
        self._analyzed_evidence = analyzed_evidence
        self._clock = clock or _utc_now

    async def reconcile(self, context: TrustedPersonalContext, task_id: str) -> PersonalTask:
        task = self._learning.get_task(context.tenant_id, context.subject_ref, task_id)
        if task is None:
            raise InvalidPersonalPayload(f"Personal analysis Task {task_id} does not exist")
        query_id = task.linked_query_id
        if query_id is None:
            return task
        record = await self._queue.get_by_id(query_id)
        if record is None:
            return task
        receipt = record.receipt
        run_result = await self._load_run_result(receipt)
        outcome = self._build_outcome(context, task, receipt, run_result)
        return self._outcomes.ingest(context, outcome)

    async def reconcile_terminal(
        self, context: TrustedPersonalContext, task_id: str
    ) -> PersonalTask:
        """Apply only an immutable terminal receipt during background polling."""
        task = self._learning.get_task(context.tenant_id, context.subject_ref, task_id)
        if task is None:
            raise InvalidPersonalPayload(f"Personal analysis Task {task_id} does not exist")
        if task.linked_query_id is None:
            return task
        record = await self._queue.get_by_id(task.linked_query_id)
        if record is None or record.receipt.status not in {
            TaskQueryStatus.CLOSED,
            TaskQueryStatus.REJECTED,
            TaskQueryStatus.CANCELLED,
        }:
            return task
        return await self.reconcile(context, task_id)

    async def _load_run_result(self, receipt: TaskQueryReceipt) -> RunResult | None:
        if receipt.run_id is None:
            return None
        return await self._journal.load_run_result(receipt.run_id)

    def _build_outcome(
        self,
        context: TrustedPersonalContext,
        task: PersonalTask,
        receipt: TaskQueryReceipt,
        run_result: RunResult | None,
    ) -> RunOutcome:
        observed_at = format_utc(self._clock())
        if receipt.status is TaskQueryStatus.CLOSED:
            if run_result is None:
                return RunOutcome(
                    run_id=_outcome_run_id(receipt),
                    task_id=task.task_id,
                    status="unknown",
                    observed_at=observed_at,
                    audit_ref=context.audit_ref,
                )
            succeeded = run_result.status is RunStatus.SUCCEEDED
            receipts = self._receipts(task, receipt, run_result) if self._receipts else ()
            analyzed = (
                self._analyzed_evidence(task, receipt, run_result)
                if self._analyzed_evidence
                else ()
            )
            if not succeeded:
                receipts = ()
                analyzed = ()
            return RunOutcome(
                run_id=_outcome_run_id(receipt),
                task_id=task.task_id,
                status="terminal",
                succeeded=succeeded,
                result_ref=receipt.result_ref,
                receipt_refs=tuple(receipts),
                analyzed_evidence_refs=tuple(analyzed),
                failure_code=(None if succeeded else (run_result.safe_error_code or "run_failed")),
                observed_at=observed_at,
                audit_ref=context.audit_ref,
            )
        if receipt.status in _TERMINAL_FAILURES:
            return RunOutcome(
                run_id=_outcome_run_id(receipt),
                task_id=task.task_id,
                status="terminal",
                succeeded=False,
                failure_code=receipt.status.value,
                observed_at=observed_at,
                audit_ref=context.audit_ref,
            )
        return RunOutcome(
            run_id=_outcome_run_id(receipt),
            task_id=task.task_id,
            status="waiting",
            observed_at=observed_at,
            audit_ref=context.audit_ref,
        )


def _outcome_run_id(receipt: TaskQueryReceipt) -> str:
    return receipt.run_id if receipt.run_id is not None else f"query:{receipt.query_id}"


def run_budget(snapshot: Mapping[str, object] | None) -> RunBudget:
    """Map a Personal budget snapshot onto the Core RunBudget contract."""

    if not snapshot:
        return DEFAULT_TASK_RUN_BUDGET
    overrides: dict[str, Any] = {}
    for name in (
        "max_model_calls",
        "max_tool_calls",
        "max_steps",
        "max_input_tokens",
        "max_output_tokens",
    ):
        value = snapshot.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            overrides[name] = value
    if not overrides:
        return DEFAULT_TASK_RUN_BUDGET
    values = DEFAULT_TASK_RUN_BUDGET.to_dict()
    values.update(overrides)
    return RunBudget(**values)


def authority_payload(authority: TaskQueryAuthority) -> dict[str, Any]:
    """Small projection useful for audit assertions in boundary tests."""

    return cast(dict[str, Any], to_jsonable(authority.digest_fields()))


__all__ = [
    "DEFAULT_TASK_QUERY_DEADLINE",
    "DEFAULT_TASK_RUN_BUDGET",
    "PERSONAL_ANALYSIS_PROFILE_ID",
    "PERSONAL_ANALYSIS_PROFILE_VERSION",
    "PERSONAL_TASK_PRODUCER_ID",
    "PersonalTaskOutcomeBridge",
    "PersonalTaskQuerySubmitter",
    "authority_payload",
    "run_budget",
]
