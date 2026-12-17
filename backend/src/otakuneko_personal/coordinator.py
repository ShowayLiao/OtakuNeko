from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, Protocol

from otakuneko_personal.contracts import PersonalTask, TrustedPersonalContext
from otakuneko_personal.errors import (
    EvidenceConflict,
    IdempotencyConflict,
    InvalidPersonalPayload,
    PersonalAccessDenied,
    SourceConflict,
)
from otakuneko_personal.learning_contracts import TaskQuerySubmissionRecord
from otakuneko_personal.settings import (
    WRITE_SCOPE,
    normalize_background_budget,
    require_scope,
)
from otakuneko_personal.tasks import MAX_TASK_ATTEMPTS

if TYPE_CHECKING:
    from otakuneko_personal_infrastructure.task_repository import PersonalLearningRepository

TERMINAL_TASK_STATUSES = frozenset({"succeeded", "failed", "cancelled", "skipped"})
_Clock = Callable[[], datetime]


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class TaskSubmissionUnknown(RuntimeError):
    """The submission may or may not have reached the Runtime."""


@dataclass(frozen=True, slots=True)
class TaskQuerySubmission:
    query_id: str | None
    status: Literal[
        "accepted",
        "waiting_dependency",
        "ready",
        "run_bound",
        "closed",
        "rejected",
        "cancelled",
        "unknown",
    ]

    def __post_init__(self) -> None:
        if self.status != "unknown" and not self.query_id:
            raise InvalidPersonalPayload("a known task query submission requires a query id")


@dataclass(frozen=True, slots=True)
class AnalysisTaskDispatch:
    task: PersonalTask
    query_key: str
    request_hash: str
    profile_id: str = "personal.analysis"
    profile_version: int = 1
    input_ref: dict[str, object] | None = None
    input_version: str = "1"
    budget: dict[str, object] | None = None
    deadline: str | None = None
    authorization_ref: str = ""
    authorization_version: int = 0


class TaskQuerySubmitter(Protocol):
    async def submit(
        self, context: TrustedPersonalContext, dispatch: AnalysisTaskDispatch
    ) -> TaskQuerySubmission: ...


class AnalysisTaskCoordinator:
    """Turn a durable AnalysisTask into one stable Task Query submission."""

    def __init__(
        self,
        repository: PersonalLearningRepository,
        submitter: TaskQuerySubmitter,
        *,
        clock: _Clock | None = None,
    ) -> None:
        self._repository = repository
        self._submitter = submitter
        self._clock = clock or (lambda: datetime.now(UTC))

    async def dispatch(self, context: TrustedPersonalContext, task_id: str) -> PersonalTask:
        require_scope(context, WRITE_SCOPE)
        task = self._repository.get_task(context.tenant_id, context.subject_ref, task_id)
        if task is None:
            raise InvalidPersonalPayload("analysis task does not exist")
        if task.status in TERMINAL_TASK_STATUSES:
            return task
        if not self._authorization_is_current(context, task):
            if task.linked_query_id is None:
                return self._cancel_revoked_task(context, task)
            return task
        if task.linked_query_id is not None:
            return task
        self._revalidate(task)

        # The first attempt keeps the historical key. A retried task needs a fresh
        # key: the previous attempt's submission is terminal and resolving it again
        # would only replay the rejected query instead of admitting a new Run.
        query_key = f"personal-task:{task.task_id}"
        if task.attempt > 1:
            query_key = f"{query_key}:attempt-{task.attempt}"
        base_dispatch = AnalysisTaskDispatch(
            task=task,
            query_key=query_key,
            request_hash="",
            profile_id=task.workflow_profile_ref,
            profile_version=task.workflow_profile_version,
            input_ref={
                "task_id": task.task_id,
                "task_kind": task.task_kind,
                "source_scope": [
                    {
                        "source_ref_id": ref.source_ref_id,
                        "source_version": ref.source_version,
                    }
                    for ref in task.source_scope
                ],
                "evidence_refs": [
                    {"evidence_id": ref.evidence_id, "version": ref.version}
                    for ref in task.exact_evidence_refs
                ],
            },
            input_version="1",
            budget=dict(task.budget_snapshot),
            deadline=None,
            authorization_ref=task.authorization_ref,
            authorization_version=task.authorization_version,
        )
        digest = _dispatch_hash(base_dispatch)
        dispatch = replace(base_dispatch, request_hash=digest)
        existing = self._repository.get_submission(
            context.tenant_id, context.subject_ref, query_key
        )
        if existing is not None and existing.request_hash != digest:
            raise IdempotencyConflict("analysis task query key was reused with different content")

        learning_snapshot = task.budget_snapshot.get("personal_learning", {})
        is_background = (
            isinstance(learning_snapshot, dict) and learning_snapshot.get("background") is True
        )
        if is_background:
            settings = self._repository.get_settings(context.tenant_id, context.subject_ref)
            if settings is None:
                return self._cancel_revoked_task(context, task)
            limits = normalize_background_budget(settings.background_budget)
            now = self._clock().astimezone(UTC)
            reserved = self._repository.reserve_background_dispatch(
                task,
                utc_date=now.date().isoformat(),
                max_runs_per_day=limits["max_runs_per_day"],
                settings_version=settings.version,
                reserved_at=now.isoformat().replace("+00:00", "Z"),
                audit_ref=context.audit_ref,
            )
            if not reserved:
                if not self._authorization_is_current(context, task):
                    return self._cancel_revoked_task(context, task)
                raise PersonalAccessDenied("daily background run budget is exhausted")

        submission = await self._submit(context, dispatch)
        if submission.status == "unknown" or submission.query_id is None:
            self._repository.upsert_submission(
                context.tenant_id,
                context.subject_ref,
                TaskQuerySubmissionRecord(
                    query_key=query_key,
                    task_id=task.task_id,
                    query_id=existing.query_id if existing is not None else None,
                    request_hash=digest,
                ),
                submitted_at=utc_now(),
                audit_ref=context.audit_ref,
            )
            return task

        record = self._repository.upsert_submission(
            context.tenant_id,
            context.subject_ref,
            TaskQuerySubmissionRecord(
                query_key=query_key,
                task_id=task.task_id,
                query_id=submission.query_id,
                request_hash=digest,
            ),
            submitted_at=utc_now(),
            audit_ref=context.audit_ref,
        )
        if record.query_id is None:
            return task
        updated = replace(
            task,
            status="waiting_run",
            linked_query_id=record.query_id,
            updated_at=utc_now(),
            version=task.version + 1,
            audit_ref=context.audit_ref,
        )
        return self._repository.update_task(updated, expected_version=task.version)

    def retry_unfinished(
        self, context: TrustedPersonalContext, task_id: str
    ) -> PersonalTask | None:
        """Reopen a background task whose run ended without an analysis result."""
        require_scope(context, WRITE_SCOPE)
        task = self._repository.get_task(context.tenant_id, context.subject_ref, task_id)
        if (
            task is None
            or task.status not in {"failed", "skipped"}
            or task.attempt >= MAX_TASK_ATTEMPTS
        ):
            return None
        if task.status == "skipped" and task.result_ref != "evidence_unavailable":
            return None
        snapshot = task.budget_snapshot.get("personal_learning", {})
        if not isinstance(snapshot, dict) or snapshot.get("background") is not True:
            return None
        retried = replace(
            task,
            status="queued",
            attempt=task.attempt + 1,
            linked_query_id=None,
            linked_run_id=None,
            result_ref=None,
            receipt_refs=(),
            updated_at=utc_now(),
            version=task.version + 1,
            audit_ref=context.audit_ref,
        )
        return self._repository.update_task(retried, expected_version=task.version)

    async def _submit(
        self,
        context: TrustedPersonalContext,
        dispatch: AnalysisTaskDispatch,
    ) -> TaskQuerySubmission:
        try:
            return await self._submitter.submit(context, dispatch)
        except TaskSubmissionUnknown:
            return TaskQuerySubmission(query_id=None, status="unknown")
        except PersonalAccessDenied:
            raise
        except SourceConflict:
            raise

    def authorize_run_start(
        self,
        context: TrustedPersonalContext,
        task_id: str,
        *,
        query_id: str,
    ) -> PersonalTask | None:
        """Recheck a frozen background task immediately before its Runtime Run starts."""
        require_scope(context, WRITE_SCOPE)
        task = self._repository.get_task(context.tenant_id, context.subject_ref, task_id)
        if task is None or task.status in TERMINAL_TASK_STATUSES:
            return None
        if task.linked_query_id is not None and task.linked_query_id != query_id:
            return None
        if not self._authorization_is_current(context, task):
            return None
        self._revalidate(task)
        return task

    def _authorization_is_current(
        self, context: TrustedPersonalContext, task: PersonalTask
    ) -> bool:
        if (
            task.authorization_ref != context.authorization_ref
            or task.authorization_version != context.authorization_version
        ):
            raise PersonalAccessDenied("analysis task authorization is no longer current")
        snapshot = task.budget_snapshot.get("personal_learning", {})
        if not isinstance(snapshot, dict):
            return task.trigger_source == "user"
        required_scopes = snapshot.get("required_scopes", [])
        if not isinstance(required_scopes, list) or any(
            not isinstance(scope, str) for scope in required_scopes
        ):
            return False
        if not set(required_scopes) <= context.scopes:
            return False
        if snapshot.get("background") is not True:
            return task.trigger_source == "user"
        lane = snapshot.get("learning_lane")
        settings = self._repository.get_settings(context.tenant_id, context.subject_ref)
        if settings is None:
            return False
        lane_enabled = (
            settings.incremental_enabled
            if lane == "incremental"
            else settings.dreaming_enabled
            if lane == "dreaming"
            else False
        )
        try:
            limits = normalize_background_budget(settings.background_budget)
        except InvalidPersonalPayload:
            return False
        return bool(
            lane_enabled
            and len(task.exact_evidence_refs) <= limits["max_evidence_items_per_run"]
            and (
                not snapshot.get("requires_historical_lookback")
                or settings.historical_lookback_enabled
            )
            and (not snapshot.get("requires_external_source") or settings.external_sources_enabled)
        )

    def _cancel_revoked_task(
        self, context: TrustedPersonalContext, task: PersonalTask
    ) -> PersonalTask:
        updated = replace(
            task,
            status="cancelled",
            result_ref="authorization_revoked",
            updated_at=utc_now(),
            version=task.version + 1,
            audit_ref=context.audit_ref,
        )
        return self._repository.update_task(updated, expected_version=task.version)

    def skip_if_evidence_is_stale(
        self, context: TrustedPersonalContext, task_id: str
    ) -> PersonalTask | None:
        """Terminally skip a task whose frozen evidence can no longer be analyzed.

        Returns the terminal task when the frozen range changed (the task is marked
        ``skipped`` and its reserved dispatch slot is released), or ``None`` when the
        range is still current. Tasks that already own a Task Query are left to the
        run lifecycle and are never skipped here.
        """

        require_scope(context, WRITE_SCOPE)
        task = self._repository.get_task(context.tenant_id, context.subject_ref, task_id)
        if task is None:
            raise InvalidPersonalPayload("analysis task does not exist")
        if task.status in TERMINAL_TASK_STATUSES:
            return task
        if task.linked_query_id is not None:
            return None
        try:
            self._revalidate(task)
        except (EvidenceConflict, SourceConflict):
            return self._skip(context, task)
        return None

    def _skip(self, context: TrustedPersonalContext, task: PersonalTask) -> PersonalTask:
        released_at = utc_now()
        self._repository.release_background_dispatch(
            task.tenant_id,
            task.subject_ref,
            task.task_id,
            released_at=released_at,
            audit_ref=context.audit_ref,
        )
        updated = replace(
            task,
            status="skipped",
            result_ref="evidence_unavailable",
            updated_at=released_at,
            version=task.version + 1,
            audit_ref=context.audit_ref,
        )
        return self._repository.update_task(updated, expected_version=task.version)

    def _revalidate(self, task: PersonalTask) -> None:
        # The dispatch re-checks the exact frozen range before any external effect.
        for ref in task.exact_evidence_refs:
            evidence = self._repository.get_evidence(
                task.tenant_id, task.subject_ref, ref.evidence_id
            )
            if (
                evidence is None
                or evidence.version != ref.version
                or evidence.valid_status != "valid"
            ):
                raise EvidenceConflict("analysis task evidence changed before task query dispatch")
            if self._repository.is_forgotten_source_span(
                task.tenant_id,
                task.subject_ref,
                evidence.source_ref_id,
                evidence.source_span_ref,
            ):
                raise EvidenceConflict("analysis task references forgotten evidence")
        for source_ref in task.source_scope:
            source = self._repository.get_source(
                task.tenant_id, task.subject_ref, source_ref.source_ref_id
            )
            if source is None or source.source_version != source_ref.source_version:
                raise SourceConflict("analysis task source changed before task query dispatch")


def _dispatch_hash(dispatch: AnalysisTaskDispatch) -> str:
    payload = {
        "task_id": dispatch.task.task_id,
        "profile_id": dispatch.profile_id,
        "profile_version": dispatch.profile_version,
        "input_ref": dispatch.input_ref,
        "input_version": dispatch.input_version,
        "budget": dispatch.budget,
        "deadline": dispatch.deadline,
        "query_key": dispatch.query_key,
        "authorization_ref": dispatch.authorization_ref,
        "authorization_version": dispatch.authorization_version,
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
