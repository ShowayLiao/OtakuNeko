"""从已提交的运行事实安全投影公开事件。

Projector 不读取原始 provider payload/reasoning；工具输出只以 digest 和状态
进入公开事件，完整输出只作为内部 Observation 交给 Context。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from harness_core.contracts.approval import (
    ApprovalRequest,
    ApprovalReviewRecord,
    ApprovalStatus,
    approval_review_projection,
)
from harness_core.contracts.approval_reviewer import ApprovalReviewEvidence
from harness_core.contracts.codec import (
    MAX_EVENT_PAYLOAD_BYTES,
    ContractValidationError,
    payload_size,
    require_bool,
    require_int,
    require_mapping,
    require_non_empty_str,
)
from harness_core.contracts.compaction import (
    CompactionOperation,
    compaction_completed_payload,
    compaction_failed_payload,
    compaction_progress_payload,
    compaction_started_payload,
    validate_compaction_payload,
)
from harness_core.contracts.context import ContextSourceManifest
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.interaction import AskUserQuestion, question_projection
from harness_core.contracts.models import ModelUsage
from harness_core.contracts.reconciliation import ReconciliationOutcome, ReconciliationSource
from harness_core.contracts.tools import ToolResult, ToolStatus
from harness_core.contracts.web_retrieval import WEB_RETRIEVAL_CAPABILITY_ID
from harness_core.tools.web_retrieval import web_result_facts

MAX_FINAL_ANSWER_EVENT_CHARS = 6_000
# 调用类别用于把同一 Run 内的主对话、摘要、审批审查与子 Run 调用区分开。
MODEL_CALL_KINDS = frozenset(
    {"conversation", "summarization", "approval_review", "subagent", "background"}
)


class EventProjector:
    def approval_requested(
        self,
        *,
        event_id: str,
        approval: ApprovalRequest,
        sequence: int,
        occurred_at: str,
        step_id: str,
        model_call_id: str,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        payload: dict[str, Any] = {
            "approval_id": approval.approval_id,
            "invocation_id": approval.invocation_id,
            "capability_id": approval.capability_id,
            "action_id": approval.action_id,
            "expires_at": approval.expires_at,
        }
        if approval.capability_description is not None:
            payload["capability_description"] = approval.capability_description
        if approval.review is not None:
            payload["review"] = approval_review_projection(approval.review)
        return self._envelope(
            event_id=event_id,
            run_id=approval.run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.APPROVAL_REQUESTED,
            payload_type="ApprovalRequested",
            payload=payload,
            step_id=step_id,
            model_call_id=model_call_id,
            invocation_id=approval.invocation_id,
            correlation_id=correlation_id,
        )

    def approval_resolved(
        self,
        *,
        event_id: str,
        approval: ApprovalRequest,
        status: ApprovalStatus,
        sequence: int,
        occurred_at: str,
        step_id: str | None = None,
        model_call_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        return self._envelope(
            event_id=event_id,
            run_id=approval.run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.APPROVAL_RESOLVED,
            payload_type="ApprovalResolved",
            payload={
                "approval_id": approval.approval_id,
                "invocation_id": approval.invocation_id,
                "status": status.value,
            },
            step_id=step_id,
            model_call_id=model_call_id,
            invocation_id=approval.invocation_id,
            correlation_id=correlation_id,
        )

    def approval_review_started(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        review_id: str,
        invocation_id: str,
        reviewer_id: str,
        reviewer_version: str,
        model_call_id: str,
        policy_version: str,
        reserved_input_tokens: int,
        reserved_output_tokens: int,
        estimator_version: str,
        step_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.APPROVAL_REVIEW_STARTED,
            payload_type="ApprovalReviewStarted",
            payload={
                "review_id": review_id,
                "invocation_id": invocation_id,
                "reviewer_id": reviewer_id,
                "reviewer_version": reviewer_version,
                "policy_version": policy_version,
                "reserved_input_tokens": reserved_input_tokens,
                "reserved_output_tokens": reserved_output_tokens,
                "estimator_version": estimator_version,
            },
            step_id=step_id,
            model_call_id=model_call_id,
            invocation_id=invocation_id,
            correlation_id=correlation_id,
        )

    def approval_review_resolved(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        review_id: str,
        invocation_id: str,
        reviewer_id: str,
        reviewer_version: str,
        elapsed_ms: int,
        evidence: ApprovalReviewEvidence | None,
        review_record: ApprovalReviewRecord | None,
        step_id: str | None = None,
        model_call_id: str | None = None,
        correlation_id: str | None = None,
        usage: Mapping[str, Any] | None = None,
        review_context_snapshot_ref: str | None = None,
    ) -> EventEnvelope:
        payload: dict[str, object] = {
            "review_id": review_id,
            "invocation_id": invocation_id,
            "reviewer_id": reviewer_id,
            "reviewer_version": reviewer_version,
            "elapsed_ms": elapsed_ms,
            # Durable internal facts: recovery reuses a committed decision
            # instead of calling the reviewer a second time. Public event
            # consumers only receive the safe review projection.
            "evidence": None if evidence is None else evidence.to_dict(),
            "review_record": None if review_record is None else review_record.to_dict(),
        }
        if usage is not None:
            payload["usage"] = dict(require_mapping(usage, "usage"))
        if review_context_snapshot_ref is not None:
            payload["review_context_snapshot_ref"] = require_non_empty_str(
                review_context_snapshot_ref, "review_context_snapshot_ref"
            )
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.APPROVAL_REVIEW_RESOLVED,
            payload_type="ApprovalReviewResolved",
            payload=payload,
            step_id=step_id,
            model_call_id=model_call_id,
            invocation_id=invocation_id,
            correlation_id=correlation_id,
        )

    def approval_review_applied(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        review_id: str,
        invocation_id: str,
        decision: str,
        reviewer_id: str,
        reviewer_version: str,
        step_id: str | None = None,
        model_call_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.APPROVAL_REVIEW_APPLIED,
            payload_type="ApprovalReviewApplied",
            payload={
                "review_id": review_id,
                "invocation_id": invocation_id,
                "decision": decision,
                "reviewer_id": reviewer_id,
                "reviewer_version": reviewer_version,
            },
            step_id=step_id,
            model_call_id=model_call_id,
            invocation_id=invocation_id,
            correlation_id=correlation_id,
        )

    def user_input_requested(
        self,
        *,
        event_id: str,
        run_id: str,
        question: AskUserQuestion,
        sequence: int,
        occurred_at: str,
        step_id: str,
        model_call_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        projection = question_projection(question)
        payload: dict[str, Any] = {
            "question_id": question.question_id,
            "invocation_id": question.invocation_id,
            "expires_at": question.expires_at,
            "questions": projection["questions"],
        }
        if len(question.questions) == 1:
            payload["kind"] = question.kind.value
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.USER_INPUT_REQUESTED,
            payload_type="UserInputRequested",
            payload=payload,
            step_id=step_id,
            model_call_id=model_call_id,
            invocation_id=question.invocation_id,
            correlation_id=correlation_id,
        )

    def user_input_answered(
        self,
        *,
        event_id: str,
        run_id: str,
        question: AskUserQuestion,
        sequence: int,
        occurred_at: str,
        step_id: str | None = None,
        model_call_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.USER_INPUT_ANSWERED,
            payload_type="UserInputAnswered",
            payload={
                "question_id": question.question_id,
                "invocation_id": question.invocation_id,
                "kind": question.kind.value,
                "status": question.status.value,
            },
            step_id=step_id,
            model_call_id=model_call_id,
            invocation_id=question.invocation_id,
            correlation_id=correlation_id,
        )

    def run_recovery_status(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        status: RunStatus,
        reason_code: str,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        event_type, payload_type = {
            RunStatus.INTERRUPTED: (EventType.RUN_INTERRUPTED, "RunInterrupted"),
            RunStatus.RECOVERING: (EventType.RUN_RECOVERING, "RunRecovering"),
            RunStatus.RUNNING: (EventType.RUN_RESUMED, "RunResumed"),
        }[status]
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=event_type,
            payload_type=payload_type,
            payload={"status": status.value, "reason_code": reason_code},
            correlation_id=correlation_id,
        )

    def run_paused(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        pause_ref: str,
        reason_code: str,
        extension_id: str | None = None,
        extension_version: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        payload: dict[str, Any] = {
            "status": RunStatus.WAITING_PAUSE.value,
            "pause_ref": pause_ref,
            "reason_code": reason_code,
        }
        if extension_id is not None and extension_version is not None:
            payload["extension_id"] = extension_id
            payload["extension_version"] = extension_version
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.RUN_PAUSED,
            payload_type="RunPaused",
            payload=payload,
            correlation_id=correlation_id,
        )

    def run_continued(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        continuation_index: int,
        extension_id: str,
        extension_version: str,
        reason_code: str,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.RUN_CONTINUED,
            payload_type="RunContinued",
            payload={
                "continuation_index": continuation_index,
                "extension_id": extension_id,
                "extension_version": extension_version,
                "reason_code": reason_code,
            },
            correlation_id=correlation_id,
        )

    def run_started(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.RUN_STARTED,
            payload_type="RunStarted",
            payload={"status": RunStatus.RUNNING.value},
            correlation_id=correlation_id,
        )

    def model_started(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        model_call_id: str,
        snapshot_id: str,
        snapshot_hash: str,
        compaction_count: int = 0,
        source_versions: ContextSourceManifest | None = None,
        journal_source_versions: Mapping[str, Any] | None = None,
        timeline_revision: Mapping[str, Any] | None = None,
        timeline_revision_count: int | None = None,
        context_budget: Mapping[str, int | str] | None = None,
        step_id: str | None = None,
        correlation_id: str | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
        call_kind: str | None = None,
        attempt: int | None = None,
        retried_from_model_call_id: str | None = None,
    ) -> EventEnvelope:
        require_int(compaction_count, "compaction_count", minimum=0)
        payload: dict[str, Any] = {
            "model_call_id": model_call_id,
            "context_snapshot_ref": snapshot_id,
            "context_snapshot_hash": snapshot_hash,
            "compaction_count": compaction_count,
        }
        if journal_source_versions is not None:
            payload["context_source_versions"] = dict(journal_source_versions)
        elif source_versions is not None:
            payload["context_source_versions"] = source_versions.to_dict()
        if timeline_revision is not None:
            # Kept beside the manifest so existing readers of
            # ``context_source_versions`` keep parsing it as a complete manifest.
            payload["context_timeline_revision"] = dict(timeline_revision)
            if timeline_revision_count is None:
                raise ContractValidationError(
                    "timeline_revision_count is required with timeline_revision"
                )
            require_int(timeline_revision_count, "timeline_revision_count", minimum=1)
            payload["context_timeline_revision_count"] = timeline_revision_count
        if context_budget is not None:
            payload["context_budget"] = self._context_budget_payload(context_budget)
        if provider_id is not None:
            payload["provider_id"] = require_non_empty_str(provider_id, "provider_id")
        if model_id is not None:
            payload["model_id"] = require_non_empty_str(model_id, "model_id")
        payload.update(
            self._model_call_metadata(
                call_kind=call_kind,
                attempt=attempt,
                retried_from_model_call_id=retried_from_model_call_id,
            )
        )
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.MODEL_STARTED,
            payload_type="ModelStarted",
            payload=payload,
            step_id=step_id,
            model_call_id=model_call_id,
            correlation_id=correlation_id,
        )

    def model_completed(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        model_call_id: str,
        decision_kind: str,
        finish_reason: str,
        usage: ModelUsage | None,
        latency_ms: int | None = None,
        first_token_latency_ms: int | None = None,
        step_id: str | None = None,
        correlation_id: str | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
        usage_source: str | None = None,
        usage_complete: bool | None = None,
        call_kind: str | None = None,
        attempt: int | None = None,
        retried_from_model_call_id: str | None = None,
        request_evidence: Mapping[str, Any] | None = None,
    ) -> EventEnvelope:
        payload: dict[str, Any] = {
            "model_call_id": model_call_id,
            "decision": decision_kind,
            "finish_reason": finish_reason,
            "usage": None if usage is None else usage.to_dict(),
            "latency_ms": latency_ms,
            "first_token_latency_ms": first_token_latency_ms,
        }
        if provider_id is not None:
            payload["provider_id"] = require_non_empty_str(provider_id, "provider_id")
        if model_id is not None:
            payload["model_id"] = require_non_empty_str(model_id, "model_id")
        if usage_source is not None:
            payload["usage_source"] = require_non_empty_str(usage_source, "usage_source")
        if usage_complete is not None:
            payload["usage_complete"] = require_bool(usage_complete, "usage_complete")
        payload.update(
            self._model_call_metadata(
                call_kind=call_kind,
                attempt=attempt,
                retried_from_model_call_id=retried_from_model_call_id,
            )
        )
        if request_evidence is not None:
            payload["request_evidence"] = dict(request_evidence)
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.MODEL_COMPLETED,
            payload_type="ModelCompleted",
            payload=payload,
            step_id=step_id,
            model_call_id=model_call_id,
            correlation_id=correlation_id,
        )

    def model_failed(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        model_call_id: str,
        error_code: str,
        step_id: str | None = None,
        correlation_id: str | None = None,
        limit: str | None = None,
        frames: int | None = None,
        content_bytes: int | None = None,
        usage: Mapping[str, Any] | None = None,
        usage_source: str | None = None,
        usage_complete: bool | None = None,
        context_snapshot_ref: str | None = None,
        request_evidence: Mapping[str, Any] | None = None,
        call_kind: str | None = None,
        attempt: int | None = None,
        retried_from_model_call_id: str | None = None,
    ) -> EventEnvelope:
        payload: dict[str, object] = {
            "model_call_id": model_call_id,
            "error_code": error_code,
        }
        if limit is not None:
            payload["limit"] = limit
        if frames is not None:
            payload["frames"] = frames
        if content_bytes is not None:
            payload["content_bytes"] = content_bytes
        if usage is not None:
            payload["usage"] = dict(require_mapping(usage, "usage"))
        if usage_source is not None:
            payload["usage_source"] = require_non_empty_str(usage_source, "usage_source")
        if usage_complete is not None:
            payload["usage_complete"] = require_bool(usage_complete, "usage_complete")
        if context_snapshot_ref is not None:
            payload["context_snapshot_ref"] = require_non_empty_str(
                context_snapshot_ref, "context_snapshot_ref"
            )
        payload.update(
            self._model_call_metadata(
                call_kind=call_kind,
                attempt=attempt,
                retried_from_model_call_id=retried_from_model_call_id,
            )
        )
        if request_evidence is not None:
            payload["request_evidence"] = dict(
                require_mapping(request_evidence, "request_evidence")
            )
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.MODEL_FAILED,
            payload_type="ModelFailed",
            payload=payload,
            step_id=step_id,
            model_call_id=model_call_id,
            correlation_id=correlation_id,
        )

    def context_compaction_started(
        self,
        *,
        event_id: str,
        operation: CompactionOperation,
        sequence: int,
        occurred_at: str,
        estimated_tokens_before: int | None = None,
        entry_count: int | None = None,
        step_id: str | None = None,
        model_call_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        payload = compaction_started_payload(
            operation,
            estimated_tokens_before=estimated_tokens_before,
            entry_count=entry_count,
        )
        validate_compaction_payload(EventType.CONTEXT_COMPACTION_STARTED, payload)
        return self._envelope(
            event_id=event_id,
            run_id=operation.run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.CONTEXT_COMPACTION_STARTED,
            payload_type="ContextCompactionStarted",
            payload=payload,
            step_id=step_id,
            model_call_id=model_call_id,
            correlation_id=correlation_id,
        )

    def context_compaction_progress(
        self,
        *,
        event_id: str,
        operation: CompactionOperation,
        sequence: int,
        occurred_at: str,
        model_call_id: str,
        estimated_tokens_before: int | None = None,
        entry_count: int | None = None,
        step_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        payload = compaction_progress_payload(
            operation,
            model_call_id=model_call_id,
            estimated_tokens_before=estimated_tokens_before,
            entry_count=entry_count,
        )
        validate_compaction_payload(EventType.CONTEXT_COMPACTION_PROGRESS, payload)
        return self._envelope(
            event_id=event_id,
            run_id=operation.run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.CONTEXT_COMPACTION_PROGRESS,
            payload_type="ContextCompactionProgress",
            payload=payload,
            step_id=step_id,
            model_call_id=model_call_id,
            correlation_id=correlation_id,
        )

    def context_compaction_completed(
        self,
        *,
        event_id: str,
        operation: CompactionOperation,
        sequence: int,
        occurred_at: str,
        estimated_tokens_before: int | None = None,
        estimated_tokens_after: int | None = None,
        duration_ms: int | None = None,
        entry_count: int | None = None,
        step_id: str | None = None,
        model_call_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        payload = compaction_completed_payload(
            operation,
            estimated_tokens_before=estimated_tokens_before,
            estimated_tokens_after=estimated_tokens_after,
            duration_ms=duration_ms,
            entry_count=entry_count,
            model_call_id=model_call_id,
        )
        validate_compaction_payload(EventType.CONTEXT_COMPACTION_COMPLETED, payload)
        return self._envelope(
            event_id=event_id,
            run_id=operation.run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.CONTEXT_COMPACTION_COMPLETED,
            payload_type="ContextCompactionCompleted",
            payload=payload,
            step_id=step_id,
            model_call_id=model_call_id,
            correlation_id=correlation_id,
        )

    def context_compaction_failed(
        self,
        *,
        event_id: str,
        operation: CompactionOperation,
        sequence: int,
        occurred_at: str,
        error_code: str,
        duration_ms: int | None = None,
        entry_count: int | None = None,
        step_id: str | None = None,
        model_call_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        payload = compaction_failed_payload(
            operation,
            error_code=error_code,
            duration_ms=duration_ms,
            entry_count=entry_count,
            model_call_id=model_call_id,
        )
        validate_compaction_payload(EventType.CONTEXT_COMPACTION_FAILED, payload)
        return self._envelope(
            event_id=event_id,
            run_id=operation.run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.CONTEXT_COMPACTION_FAILED,
            payload_type="ContextCompactionFailed",
            payload=payload,
            step_id=step_id,
            model_call_id=model_call_id,
            correlation_id=correlation_id,
        )

    def tool_intent(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        invocation_id: str,
        capability_id: str,
        action_id: str,
        step_id: str | None = None,
        model_call_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.TOOL_INTENT,
            payload_type="ToolIntent",
            payload={
                "invocation_id": invocation_id,
                "capability_id": capability_id,
                "action_id": action_id,
            },
            step_id=step_id,
            model_call_id=model_call_id,
            invocation_id=invocation_id,
            correlation_id=correlation_id,
        )

    def tool_finished(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        result: ToolResult,
        capability_id: str | None = None,
        action_id: str | None = None,
        step_id: str | None = None,
        model_call_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        if result.status is ToolStatus.SUCCEEDED:
            event_type = EventType.TOOL_COMPLETED
            payload_type = "ToolCompleted"
        elif result.status is ToolStatus.UNKNOWN_OUTCOME:
            event_type = EventType.TOOL_UNKNOWN_OUTCOME
            payload_type = "ToolUnknownOutcome"
        else:
            event_type = EventType.TOOL_FAILED
            payload_type = "ToolFailed"
        payload: dict[str, object] = {
            "invocation_id": result.invocation_id,
            "status": result.status.value,
            "latency_ms": result.latency_ms,
            "output_digest": result.output_digest,
        }
        if capability_id is not None:
            payload["capability_id"] = capability_id
        if action_id is not None:
            payload["action_id"] = action_id
        if result.error_category is not None:
            payload["error_category"] = result.error_category.value
        if result.error_code is not None:
            payload["error_code"] = result.error_code
        if capability_id == WEB_RETRIEVAL_CAPABILITY_ID:
            web_facts = web_result_facts(result)
            if web_facts:
                payload["web_facts"] = web_facts
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=event_type,
            payload_type=payload_type,
            payload=payload,
            step_id=step_id,
            model_call_id=model_call_id,
            invocation_id=result.invocation_id,
            correlation_id=correlation_id,
        )

    def tool_reconciled(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        invocation_id: str,
        outcome: ReconciliationOutcome,
        source: ReconciliationSource,
        command_id: str,
        command_digest: str,
        actor_principal_id: str,
        output_digest: str | None,
        step_id: str,
        model_call_id: str,
        correlation_id: str,
    ) -> EventEnvelope:
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=EventType.TOOL_RECONCILED,
            payload_type="ToolReconciled",
            payload={
                "invocation_id": invocation_id,
                "outcome": outcome.value,
                "source": source.value,
                "command_id": command_id,
                "command_digest": command_digest,
                "actor_principal_id": actor_principal_id,
                "output_digest": output_digest,
            },
            step_id=step_id,
            model_call_id=model_call_id,
            invocation_id=invocation_id,
            correlation_id=correlation_id,
        )

    def run_finished(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        status: RunStatus,
        final_answer: str | None = None,
        error_code: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        if status is RunStatus.SUCCEEDED:
            event_type = EventType.RUN_COMPLETED
            payload_type = "RunCompleted"
            payload: dict[str, Any] = {"status": status.value}
            if final_answer is not None:
                answer = final_answer[:MAX_FINAL_ANSWER_EVENT_CHARS]
                if len(answer) < len(final_answer):
                    payload["final_answer_truncated"] = True
                payload["final_answer"] = answer
        elif status is RunStatus.CANCELLED:
            event_type = EventType.RUN_CANCELLED
            payload_type = "RunCancelled"
            payload = {"status": status.value}
        elif status is RunStatus.TIMED_OUT:
            event_type = EventType.RUN_TIMED_OUT
            payload_type = "RunTimedOut"
            payload = {"status": status.value}
        else:
            event_type = EventType.RUN_FAILED
            payload_type = "RunFailed"
            payload = {"status": status.value}
        if error_code is not None:
            payload["error_code"] = error_code
        if (
            status is RunStatus.SUCCEEDED
            and final_answer is not None
            and payload_size(payload) > MAX_EVENT_PAYLOAD_BYTES
        ):
            payload["final_answer_truncated"] = True
            original = payload["final_answer"]
            assert isinstance(original, str)
            low, high = 0, len(original)
            while low < high:
                middle = (low + high + 1) // 2
                payload["final_answer"] = original[:middle]
                if payload_size(payload) <= MAX_EVENT_PAYLOAD_BYTES:
                    low = middle
                else:
                    high = middle - 1
            payload["final_answer"] = original[:low]
        return self._envelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=event_type,
            payload_type=payload_type,
            payload=payload,
            correlation_id=correlation_id,
        )

    @staticmethod
    def _model_call_metadata(
        *,
        call_kind: str | None,
        attempt: int | None,
        retried_from_model_call_id: str | None,
    ) -> dict[str, object]:
        payload: dict[str, object] = {}
        if call_kind is not None:
            if call_kind not in MODEL_CALL_KINDS:
                raise ValueError("call_kind is not supported")
            payload["call_kind"] = call_kind
        if attempt is not None:
            payload["attempt"] = require_int(attempt, "attempt", minimum=1)
        if retried_from_model_call_id is not None:
            payload["retried_from_model_call_id"] = require_non_empty_str(
                retried_from_model_call_id, "retried_from_model_call_id"
            )
        return payload

    @staticmethod
    def _context_budget_payload(context_budget: Mapping[str, int | str]) -> dict[str, int | str]:
        payload: dict[str, int | str] = {}
        for raw_key, raw_value in context_budget.items():
            key = require_non_empty_str(raw_key, "context_budget key")
            if isinstance(raw_value, bool) or not isinstance(raw_value, (int, str)):
                raise ValueError("context_budget values must be integers or strings")
            if isinstance(raw_value, int):
                require_int(raw_value, f"context_budget.{key}", minimum=0)
                payload[key] = raw_value
            else:
                payload[key] = require_non_empty_str(raw_value, f"context_budget.{key}")
        return payload

    def _envelope(
        self,
        *,
        event_id: str,
        run_id: str,
        sequence: int,
        occurred_at: str,
        event_type: EventType,
        payload_type: str,
        payload: Mapping[str, Any],
        step_id: str | None = None,
        model_call_id: str | None = None,
        invocation_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        return EventEnvelope(
            event_id=event_id,
            run_id=run_id,
            sequence=sequence,
            occurred_at=occurred_at,
            event_type=event_type.value,
            payload_type=payload_type,
            durability=EventDurability.DURABLE_FACT,
            step_id=step_id,
            model_call_id=model_call_id,
            invocation_id=invocation_id,
            correlation_id=correlation_id,
            payload=payload,
        )


__all__ = ["EventProjector", "MAX_FINAL_ANSWER_EVENT_CHARS"]
