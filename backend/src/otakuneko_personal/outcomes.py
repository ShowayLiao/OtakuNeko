from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from otakuneko_personal.contracts import EvidenceVersionRef, PersonalTask, TrustedPersonalContext
from otakuneko_personal.errors import (
    EvidenceConflict,
    IdempotencyConflict,
    InvalidPersonalPayload,
)
from otakuneko_personal.learning_contracts import EvidenceProgressRecord, RunOutcomeRecord
from otakuneko_personal.settings import (
    WRITE_SCOPE,
    normalize_background_budget,
    require_scope,
)

if TYPE_CHECKING:
    from otakuneko_personal_infrastructure.task_repository import PersonalLearningRepository

TERMINAL_TASK_STATUSES = frozenset({"succeeded", "failed", "cancelled", "skipped"})


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class RunOutcome:
    run_id: str
    task_id: str
    status: Literal["terminal", "waiting", "unknown"]
    succeeded: bool | None = None
    result_ref: str | None = None
    receipt_refs: tuple[str, ...] = ()
    analyzed_evidence_refs: tuple[EvidenceVersionRef, ...] = ()
    partial: bool = False
    failure_code: str | None = None
    observed_at: str | None = None
    audit_ref: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "receipt_refs", tuple(self.receipt_refs))
        object.__setattr__(self, "analyzed_evidence_refs", tuple(self.analyzed_evidence_refs))
        if self.status not in {"terminal", "waiting", "unknown"}:
            raise InvalidPersonalPayload("unsupported run outcome status")
        if self.status == "terminal" and self.succeeded is None:
            raise InvalidPersonalPayload("terminal run outcome requires a success flag")


def _payload(outcome: RunOutcome) -> dict[str, object]:
    return {
        "run_id": outcome.run_id,
        "task_id": outcome.task_id,
        "status": outcome.status,
        "succeeded": outcome.succeeded,
        "result_ref": outcome.result_ref,
        "receipt_refs": list(outcome.receipt_refs),
        "analyzed_evidence_refs": [
            {"evidence_id": ref.evidence_id, "version": ref.version}
            for ref in outcome.analyzed_evidence_refs
        ],
        "partial": outcome.partial,
        "failure_code": outcome.failure_code,
    }


class RunOutcomeService:
    """Consume Runtime outcomes without letting partial work become 'learned'."""

    def __init__(self, repository: PersonalLearningRepository) -> None:
        self._repository = repository

    def ingest(self, context: TrustedPersonalContext, outcome: RunOutcome) -> PersonalTask:
        require_scope(context, WRITE_SCOPE)
        task = self._repository.get_task(context.tenant_id, context.subject_ref, outcome.task_id)
        if task is None:
            raise InvalidPersonalPayload("run outcome references an unknown analysis task")
        if task.linked_run_id is not None and task.linked_run_id != outcome.run_id:
            raise InvalidPersonalPayload("run outcome does not match the task run binding")

        payload = _payload(outcome)
        existing = self._repository.get_outcome(
            context.tenant_id, context.subject_ref, outcome.run_id
        )
        if existing is not None:
            if dict(existing.payload) != payload or existing.status != outcome.status:
                raise IdempotencyConflict("run outcome was already recorded with different content")
            if task.status in TERMINAL_TASK_STATUSES:
                return task

        if task.status in TERMINAL_TASK_STATUSES:
            raise InvalidPersonalPayload("analysis task is already terminal")
        if not self._learning_authorized(context, task):
            observed_at = (
                existing.observed_at if existing is not None else (outcome.observed_at or utc_now())
            )
            if existing is None:
                self._repository.add_outcome(
                    context.tenant_id,
                    context.subject_ref,
                    RunOutcomeRecord(
                        run_id=outcome.run_id,
                        task_id=outcome.task_id,
                        status=outcome.status,
                        payload=payload,
                        observed_at=observed_at,
                        audit_ref=outcome.audit_ref or context.audit_ref,
                    ),
                )
            return self._update_task(
                task,
                context,
                status="cancelled",
                linked_run_id=outcome.run_id,
                result_ref="authorization_revoked",
            )

        analyzed = self._validate_analyzed_refs(task, outcome)

        if existing is not None:
            # The outcome was recorded by an earlier attempt that crashed before
            # applying the task transition; reapply it now so the retry heals.
            observed_at = existing.observed_at
        else:
            observed_at = outcome.observed_at or utc_now()
            self._repository.add_outcome(
                context.tenant_id,
                context.subject_ref,
                RunOutcomeRecord(
                    run_id=outcome.run_id,
                    task_id=outcome.task_id,
                    status=outcome.status,
                    payload=payload,
                    observed_at=observed_at,
                    audit_ref=outcome.audit_ref or context.audit_ref,
                ),
            )

        if outcome.status in {"waiting", "unknown"}:
            if task.status == "waiting_run" and task.linked_run_id == outcome.run_id:
                return task
            return self._update_task(
                task,
                context,
                status="waiting_run",
                linked_run_id=outcome.run_id,
            )

        if outcome.succeeded is not True:
            if outcome.failure_code == "task_input_unavailable":
                # The frozen evidence of this task is gone; no retry can analyze it.
                # Release the reserved daily dispatch slot and close it as skipped
                # instead of a failure that keeps occupying the budget.
                self._repository.release_background_dispatch(
                    context.tenant_id,
                    context.subject_ref,
                    task.task_id,
                    released_at=observed_at,
                    audit_ref=outcome.audit_ref or context.audit_ref,
                )
                return self._update_task(
                    task,
                    context,
                    status="skipped",
                    linked_run_id=outcome.run_id,
                    result_ref="evidence_unavailable",
                    receipt_refs=_merge_receipts(task.receipt_refs, outcome.receipt_refs),
                )
            terminal_status: Literal["failed", "cancelled"] = (
                "failed" if outcome.failure_code != "cancelled" else "cancelled"
            )
            return self._update_task(
                task,
                context,
                status=terminal_status,
                linked_run_id=outcome.run_id,
                result_ref=outcome.result_ref,
                receipt_refs=_merge_receipts(task.receipt_refs, outcome.receipt_refs),
            )

        if not outcome.receipt_refs or not analyzed:
            return self._update_task(
                task,
                context,
                status="waiting_run",
                linked_run_id=outcome.run_id,
                result_ref=outcome.result_ref,
                receipt_refs=_merge_receipts(task.receipt_refs, outcome.receipt_refs),
            )

        analyzed_keys = {(ref.evidence_id, ref.version) for ref in analyzed}
        for ref in analyzed:
            source_ref_id = self._source_ref_id(task, ref)
            accepted = self._repository.add_evidence_progress(
                EvidenceProgressRecord(
                    progress_id=str(uuid4()),
                    tenant_id=context.tenant_id,
                    subject_ref=context.subject_ref,
                    task_id=task.task_id,
                    evidence_id=ref.evidence_id,
                    evidence_version=ref.version,
                    source_ref_id=source_ref_id,
                    analyzed_at=observed_at,
                    audit_ref=outcome.audit_ref or context.audit_ref,
                ),
                task=task,
                context=context,
            )
            if accepted is None:
                return self._update_task(
                    task,
                    context,
                    status="cancelled",
                    linked_run_id=outcome.run_id,
                    result_ref="authorization_revoked",
                )
        progress = self._repository.list_progress(
            context.tenant_id, context.subject_ref, task.task_id
        )
        covered = {(item.evidence_id, item.evidence_version) for item in progress}
        exact = {(ref.evidence_id, ref.version) for ref in task.exact_evidence_refs}
        complete = exact <= covered and analyzed_keys >= exact
        status: Literal["succeeded", "queued", "waiting_run"]
        if complete:
            status = "succeeded"
        elif outcome.partial or covered:
            status = "queued"
        else:
            status = "waiting_run"
        return self._update_task(
            task,
            context,
            status=status,
            linked_run_id=outcome.run_id,
            result_ref=outcome.result_ref if status == "succeeded" else None,
            receipt_refs=_merge_receipts(task.receipt_refs, outcome.receipt_refs),
        )

    def _validate_analyzed_refs(
        self, task: PersonalTask, outcome: RunOutcome
    ) -> tuple[EvidenceVersionRef, ...]:
        if task.status in TERMINAL_TASK_STATUSES:
            raise InvalidPersonalPayload("analysis task is already terminal")
        exact = {(ref.evidence_id, ref.version) for ref in task.exact_evidence_refs}
        for ref in outcome.analyzed_evidence_refs:
            if (ref.evidence_id, ref.version) not in exact:
                raise EvidenceConflict(
                    "run outcome analyzed evidence outside the frozen task range"
                )
        return outcome.analyzed_evidence_refs

    def _learning_authorized(self, context: TrustedPersonalContext, task: PersonalTask) -> bool:
        if task.trigger_source == "user":
            return True
        if (
            task.authorization_ref != context.authorization_ref
            or task.authorization_version != context.authorization_version
        ):
            return False
        snapshot = task.budget_snapshot.get("personal_learning", {})
        if not isinstance(snapshot, dict) or snapshot.get("background") is not True:
            return False
        required_scopes = snapshot.get("required_scopes", [])
        if not isinstance(required_scopes, list) or any(
            not isinstance(scope, str) for scope in required_scopes
        ):
            return False
        if not set(required_scopes) <= context.scopes:
            return False
        settings = self._repository.get_settings(context.tenant_id, context.subject_ref)
        if settings is None:
            return False
        lane = snapshot.get("learning_lane")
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
                snapshot.get("requires_historical_lookback") is not True
                or settings.historical_lookback_enabled
            )
            and (
                snapshot.get("requires_external_source") is not True
                or settings.external_sources_enabled
            )
        )

    def _source_ref_id(self, task: PersonalTask, ref: EvidenceVersionRef) -> str:
        evidence = self._repository.get_evidence(task.tenant_id, task.subject_ref, ref.evidence_id)
        if evidence is None or evidence.version != ref.version:
            raise EvidenceConflict("analyzed evidence changed before progress persistence")
        return evidence.source_ref_id

    def _update_task(
        self,
        task: PersonalTask,
        context: TrustedPersonalContext,
        *,
        status: Literal["queued", "waiting_run", "succeeded", "failed", "cancelled", "skipped"],
        linked_run_id: str,
        result_ref: str | None = None,
        receipt_refs: tuple[str, ...] | None = None,
    ) -> PersonalTask:
        updated = replace(
            task,
            status=status,
            linked_run_id=linked_run_id,
            result_ref=result_ref if result_ref is not None else task.result_ref,
            receipt_refs=(receipt_refs if receipt_refs is not None else task.receipt_refs),
            updated_at=utc_now(),
            version=task.version + 1,
            audit_ref=context.audit_ref,
        )
        return self._repository.update_task(updated, expected_version=task.version)


def _merge_receipts(current: tuple[str, ...], incoming: tuple[str, ...]) -> tuple[str, ...]:
    merged = list(current)
    for receipt in incoming:
        if receipt not in merged:
            merged.append(receipt)
    return tuple(merged)
