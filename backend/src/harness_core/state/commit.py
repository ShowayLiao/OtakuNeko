"""Shared validation for atomic Run Journal commits."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from harness_core.contracts.approval import (
    ApprovalCommandReceipt,
    ApprovalRequest,
    ApprovalStatus,
    validate_approval_update,
)
from harness_core.contracts.events import EventEnvelope, EventType
from harness_core.contracts.execution import (
    TERMINAL_RUN_STATUSES,
    TERMINAL_STEP_STATUSES,
    RunResult,
    RunState,
    RunStatus,
    StepRecord,
    StepStatus,
)
from harness_core.contracts.interaction import (
    AskUserQuestion,
    QuestionStatus,
    UserInputCommandReceipt,
    validate_question_update,
)
from harness_core.contracts.journal import JournalCommit, JournalConflict, JournalError
from harness_core.contracts.models import FinalAnswer
from harness_core.contracts.tools import ToolInvocation, ToolResult
from harness_core.events.observations import project_tool_result_for_observation
from harness_core.state.checkpoint import RunCheckpoint


def project_tool_result_for_journal(result: ToolResult) -> ToolResult:
    """Persist the same versioned result projection used by Runtime and Context."""
    return project_tool_result_for_observation(result)


@dataclass(frozen=True, slots=True)
class JournalEventFacts:
    """Durable event facts a Commit needs, without loading the whole event history."""

    known_event_ids: frozenset[str]
    last_sequence: int
    reconciliation_by_invocation: Mapping[str, tuple[EventEnvelope, ...]] = field(
        default_factory=dict
    )

    @classmethod
    def from_events(cls, events: Sequence[EventEnvelope]) -> JournalEventFacts:
        reconciliations: dict[str, list[EventEnvelope]] = {}
        for event in events:
            if event.event_type == EventType.TOOL_RECONCILED.value and event.invocation_id:
                reconciliations.setdefault(event.invocation_id, []).append(event)
        last_sequence = events[-1].sequence if events else 0
        return cls(
            known_event_ids=frozenset(event.event_id for event in events),
            last_sequence=0 if last_sequence is None else last_sequence,
            reconciliation_by_invocation={
                invocation_id: tuple(items) for invocation_id, items in reconciliations.items()
            },
        )


def validate_budget_continuity(current: RunState, new: RunState) -> None:
    """Reject commits that widen an existing Run's cumulative budget.

    CAS only guarantees version consistency; it does not authorize a larger
    budget. Cumulative limits are fixed at Run creation (or tightened during the
    queued-to-running transition) and may never be raised or removed afterwards.
    Used/reserved counters still move normally between commits.
    """

    previous = current.budget_snapshot
    updated = new.budget_snapshot
    for name in (
        "max_model_calls",
        "max_tool_calls",
        "max_steps",
        "max_input_tokens",
        "max_output_tokens",
    ):
        before = getattr(previous, name)
        after = getattr(updated, name)
        if before is None:
            continue
        if after is None:
            raise JournalError(f"budget snapshot cannot raise {name} to unbounded")
        if after > before:
            raise JournalError(f"budget snapshot cannot raise {name}")


def validate_journal_commit(
    commit: JournalCommit,
    *,
    current_state: RunState | None,
    existing_events: Sequence[EventEnvelope] | None = None,
    existing_steps: Mapping[str, StepRecord],
    existing_intents: Mapping[str, ToolInvocation],
    existing_results: Mapping[str, ToolResult],
    existing_run_result: RunResult | None,
    existing_final_answer: FinalAnswer | None,
    existing_approvals: Mapping[str, ApprovalRequest] | None = None,
    existing_questions: Mapping[str, AskUserQuestion] | None = None,
    current_checkpoint: RunCheckpoint | None = None,
    max_accepted_fact_sequence: int = 0,
    event_facts: JournalEventFacts | None = None,
) -> int:
    """Validate CAS and append-only facts; return the last durable sequence."""

    if event_facts is None:
        if existing_events is None:
            raise ValueError("validate_journal_commit requires existing_events or event_facts")
        event_facts = JournalEventFacts.from_events(existing_events)

    current_version = 0 if current_state is None else current_state.state_version
    if current_version != commit.expected_state_version:
        raise JournalConflict(
            run_id=commit.run_id,
            expected_state_version=commit.expected_state_version,
            current_state_version=current_version,
        )
    if current_state is not None:
        validate_budget_continuity(current_state, commit.new_state)

    known_event_ids = set(event_facts.known_event_ids)
    last_sequence = event_facts.last_sequence
    assert last_sequence is not None
    for event in commit.events:
        if event.event_id in known_event_ids:
            raise JournalError(f"duplicate event_id: {event.event_id}")
        assert event.sequence is not None
        if event.sequence <= last_sequence:
            raise JournalError(
                f"event sequence {event.sequence} is not greater than {last_sequence}"
            )
        known_event_ids.add(event.event_id)
        last_sequence = event.sequence
    if commit.new_state.last_durable_sequence != last_sequence:
        raise JournalError(
            "new_state.last_durable_sequence must match the committed durable event stream"
        )

    if commit.provider_continuation is not None:
        record = commit.provider_continuation
        if record.run_id != commit.run_id:
            raise JournalError("provider continuation run_id must match commit.run_id")
        if not any(
            event.event_type == EventType.MODEL_COMPLETED.value
            and event.payload.get("model_call_id") == record.model_call_id
            for event in commit.events
        ):
            raise JournalError(
                "provider continuation must pair with a model_completed event in the same commit"
            )

    if commit.checkpoint is not None:
        checkpoint_state = commit.checkpoint.serialized_control_state
        accepted_cursor = checkpoint_state.get("accepted_fact_cursor", 0)
        if not isinstance(accepted_cursor, int) or isinstance(accepted_cursor, bool):
            raise JournalError("checkpoint accepted_fact_cursor must be an integer")
        if accepted_cursor < 0 or accepted_cursor > max_accepted_fact_sequence:
            raise JournalError("checkpoint accepted_fact_cursor exceeds accepted Loop facts")
        previous_cursor = 0
        if current_checkpoint is not None:
            previous = current_checkpoint.serialized_control_state.get("accepted_fact_cursor", 0)
            if not isinstance(previous, int) or isinstance(previous, bool) or previous < 0:
                raise JournalError("existing checkpoint has an invalid accepted_fact_cursor")
            previous_cursor = previous
        if accepted_cursor < previous_cursor:
            raise JournalError("checkpoint accepted_fact_cursor cannot move backwards")

    for step in commit.steps:
        previous_step = existing_steps.get(step.step_id)
        if previous_step is None or previous_step == step:
            continue
        same_identity = (
            previous_step.run_id == step.run_id
            and previous_step.kind is step.kind
            and previous_step.parent_step_id == step.parent_step_id
            and previous_step.started_at == step.started_at
            and previous_step.correlation_ref == step.correlation_ref
            and previous_step.schema_version == step.schema_version
        )
        if (
            not same_identity
            or previous_step.status is not StepStatus.STARTED
            or step.status not in TERMINAL_STEP_STATUSES
        ):
            raise JournalError(f"step_id {step.step_id} cannot be rewritten")

    known_intents = dict(existing_intents)
    for intent in commit.invocation_intents:
        previous_intent = existing_intents.get(intent.invocation_id)
        if previous_intent is not None and previous_intent != intent:
            immutable_fields = (
                "run_id",
                "step_id",
                "model_call_id",
                "capability_id",
                "capability_version",
                "action_id",
                "arguments_digest",
                "trusted_principal_id",
                "trusted_principal_kind",
                "trusted_authorization_subject_ref",
                "trusted_delegation_ref",
                "trusted_tenant_id",
                "trusted_scopes",
                "idempotency_key",
                "deadline",
                "approval_ref",
                "schema_version",
            )
            if (
                any(
                    getattr(previous_intent, name) != getattr(intent, name)
                    for name in immutable_fields
                )
                or intent.attempt != previous_intent.attempt + 1
            ):
                raise JournalError(
                    f"invocation_id {intent.invocation_id} is bound to different content"
                )
            known_intents[intent.invocation_id] = intent
        else:
            known_intents.setdefault(intent.invocation_id, intent)

    for result in commit.invocation_results:
        matched_intent = known_intents.get(result.invocation_id)
        if matched_intent is None or matched_intent.run_id != commit.run_id:
            raise JournalError(
                f"invocation result {result.invocation_id} has no matching intent in this run"
            )
        if matched_intent.attempt != result.attempt:
            raise JournalError(f"result {result.invocation_id} does not match the latest attempt")
        journal_result = project_tool_result_for_journal(result)
        previous_result = existing_results.get(result.invocation_id)
        if previous_result is not None and previous_result != journal_result:
            reconciliation_events = [
                event
                for event in (
                    *event_facts.reconciliation_by_invocation.get(result.invocation_id, ()),
                    *commit.events,
                )
                if event.event_type == "tool.reconciled"
                and event.invocation_id == result.invocation_id
            ]
            latest_reconciliation = reconciliation_events[-1] if reconciliation_events else None
            reconciled_success = (
                latest_reconciliation is not None
                and latest_reconciliation.payload.get("outcome") == "confirmed_succeeded"
                and latest_reconciliation in commit.events
                and journal_result.status.value == "succeeded"
            )
            confirmed_not_applied_retry = (
                latest_reconciliation is not None
                and latest_reconciliation.payload.get("outcome") == "confirmed_not_applied"
                and result.attempt > previous_result.attempt
                and any(
                    event.invocation_id == result.invocation_id
                    and event.event_type
                    in {"tool.completed", "tool.failed", "tool.unknown_outcome"}
                    for event in commit.events
                )
            )
            if previous_result.status.value != "unknown_outcome" or not (
                reconciled_success or confirmed_not_applied_retry
            ):
                raise JournalError(
                    f"invocation_id {result.invocation_id} already has a different result"
                )

    if commit.approval_request is not None:
        approval = commit.approval_request
        prior_approval = (existing_approvals or {}).get(approval.approval_id)
        if approval.status is ApprovalStatus.PENDING:
            if (
                commit.new_state.status is not RunStatus.WAITING_APPROVAL
                or commit.new_state.pending_approval_ref != approval.approval_id
                or commit.new_state.pending_invocation_ref != approval.invocation_id
            ):
                raise JournalError("pending approval does not match the waiting Run references")
            approval_intent = known_intents.get(approval.invocation_id)
            if approval_intent is None or approval_intent.run_id != approval.run_id:
                raise JournalError("pending approval has no matching invocation intent")
        if prior_approval is None:
            if approval.status is not ApprovalStatus.PENDING:
                raise JournalError("approval cannot be updated before it is created")
        else:
            if approval.status is ApprovalStatus.APPROVED:
                raise JournalError("approval decisions require a trusted approval command")
            if approval.status is ApprovalStatus.CONSUMED:
                if (
                    commit.new_state.status is not RunStatus.RUNNING
                    or commit.new_state.pending_invocation_ref != approval.invocation_id
                    or commit.new_state.pending_approval_ref is not None
                    or not any(
                        intent.invocation_id == approval.invocation_id
                        for intent in commit.invocation_intents
                    )
                ):
                    raise JournalError("consumed approval must accompany its dispatched invocation")
            elif approval.status in {
                ApprovalStatus.REJECTED,
                ApprovalStatus.EXPIRED,
                ApprovalStatus.REVOKED,
            } and (
                commit.new_state.status not in TERMINAL_RUN_STATUSES
                or commit.new_state.pending_invocation_ref is not None
                or commit.new_state.pending_approval_ref is not None
            ):
                raise JournalError("closed approval must accompany a terminal Run")
            if approval != prior_approval:
                try:
                    validate_approval_update(prior_approval, approval)
                except ValueError as exc:
                    raise JournalError(str(exc)) from exc

    if commit.new_state.status is RunStatus.WAITING_INPUT:
        waiting_input_invocation = commit.new_state.pending_invocation_ref
        if waiting_input_invocation is None or waiting_input_invocation not in known_intents:
            raise JournalError("waiting input requires a pending invocation intent")
        if commit.new_state.pending_question_ref is None:
            raise JournalError("waiting input requires a pending question reference")

    receipt: UserInputCommandReceipt | None = commit.user_input_receipt
    if commit.question is None:
        if receipt is not None:
            raise JournalError("user-input receipt requires a question update")
    else:
        question = commit.question
        if question.run_id != commit.run_id:
            raise JournalError("question run_id must match commit.run_id")
        prior_question = (existing_questions or {}).get(question.question_id)
        if question.status is QuestionStatus.PENDING:
            if (
                commit.new_state.status is not RunStatus.WAITING_INPUT
                or commit.new_state.pending_question_ref != question.question_id
                or commit.new_state.pending_invocation_ref != question.invocation_id
            ):
                raise JournalError("pending question does not match the waiting Run references")
            question_intent = known_intents.get(question.invocation_id)
            if question_intent is None or question_intent.run_id != question.run_id:
                raise JournalError("pending question has no matching invocation intent")
        if prior_question is None:
            if question.status is not QuestionStatus.PENDING:
                raise JournalError("question cannot be updated before it is created")
        else:
            if question != prior_question:
                try:
                    validate_question_update(prior_question, question)
                except ValueError as exc:
                    raise JournalError(str(exc)) from exc
        if question.status is QuestionStatus.ANSWERED:
            if commit.new_state.status is not RunStatus.RECOVERING:
                raise JournalError("answered question must accompany a recovering Run")
            if (
                receipt is None
                or receipt.command_id != question.command_id
                or receipt.question_id != question.question_id
                or receipt.run_id != question.run_id
                or receipt.status is not QuestionStatus.ANSWERED
            ):
                raise JournalError("answered question requires its matching command receipt")
            answered_result = next(
                (
                    item
                    for item in commit.invocation_results
                    if item.invocation_id == question.invocation_id
                ),
                None,
            )
            if answered_result is None:
                raise JournalError("answered question requires its invocation result")
        elif question.status in {QuestionStatus.CANCELLED, QuestionStatus.EXPIRED} and (
            commit.new_state.status not in TERMINAL_RUN_STATUSES
            or commit.new_state.pending_question_ref is not None
        ):
            raise JournalError("closed question must accompany a terminal Run")

    if commit.new_state.status is RunStatus.WAITING_RECONCILIATION:
        invocation_id = commit.new_state.pending_invocation_ref
        if invocation_id is None or invocation_id not in known_intents:
            raise JournalError("waiting reconciliation requires a pending invocation intent")
        waiting_result = next(
            (item for item in commit.invocation_results if item.invocation_id == invocation_id),
            existing_results.get(invocation_id),
        )
        if waiting_result is None or waiting_result.status.value != "unknown_outcome":
            raise JournalError("waiting reconciliation requires an unknown invocation result")

    if existing_run_result is not None and existing_run_result != commit.run_result:
        raise JournalError(f"run {commit.run_id} already has a different RunResult")
    if existing_final_answer is not None and existing_final_answer != commit.final_answer:
        raise JournalError(f"run {commit.run_id} already has a different final answer")
    return last_sequence


def validate_approval_command_commit(
    *,
    expected: ApprovalRequest,
    updated: ApprovalRequest,
    receipt: ApprovalCommandReceipt,
) -> None:
    if expected.approval_id != updated.approval_id:
        raise JournalError("approval command cannot change the approval id")
    if (
        receipt.approval_id != updated.approval_id
        or receipt.run_id != updated.run_id
        or receipt.command_id != updated.command_id
        or receipt.status is not updated.status
    ):
        raise JournalError("approval command receipt does not match the update")
    try:
        validate_approval_update(expected, updated)
    except ValueError as exc:
        raise JournalError(str(exc)) from exc


__all__ = ["validate_journal_commit"]
