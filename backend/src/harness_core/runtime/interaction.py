"""Runtime helpers for creating, revalidating, and resolving user questions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from harness_core.contracts.codec import ContractValidationError, format_utc, parse_utc
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.interaction import (
    AskUserOption,
    AskUserQuestion,
    AskUserQuestionItem,
    QuestionKind,
    QuestionStatus,
    UserInputAnswer,
    cancel_question,
    expire_question,
    resolve_question,
)
from harness_core.contracts.session import CommandActor
from harness_core.contracts.task_query import TaskQueryRecord, TaskQueryStatus
from harness_core.contracts.tools import CapabilityDefinition, ToolInvocation
from harness_core.tools.ask_user import ASK_USER_CAPABILITY_ID, AskUserIntent

QUESTION_TTL = timedelta(minutes=10)


class UserInputValidationError(ValueError):
    """A pending question no longer matches its original trusted invocation."""


class UserInputCommandError(RuntimeError):
    """A trusted user-input command does not match the pending Run request."""


class UserInputConflict(UserInputCommandError):
    """A user-input command loses a state/version/idempotency race (HTTP 409)."""


class UserInputReplayConflict(UserInputConflict):
    """A user-input command id was reused with different content."""


class UserInputVersionConflict(UserInputConflict):
    """The Run or question state no longer matches the command's expectation."""


class UserInputExpired(UserInputConflict):
    """The question expired before the answer command was accepted."""


class UserInputQuestionNotFound(UserInputCommandError):
    """No question with the requested id belongs to the Run."""


def create_question(
    *,
    question_id: str,
    invocation: ToolInvocation,
    definition: CapabilityDefinition,
    context: ExecutionContext,
    intent: AskUserIntent,
    now: datetime,
) -> AskUserQuestion:
    """Build the durable question record for a pending INTERACTION invocation."""

    if definition.capability_id != ASK_USER_CAPABILITY_ID:
        raise UserInputValidationError("only the built-in ask_user capability may ask")
    if context.session_id is None:
        raise UserInputValidationError("ask_user requires a session-bound Run")
    now = now.astimezone(UTC)
    expiry = now + QUESTION_TTL
    if context.deadline is not None:
        expiry = min(expiry, parse_utc(context.deadline))
    if expiry <= now:
        raise UserInputValidationError("run deadline has passed")
    items: list[AskUserQuestionItem] = []
    for index, intent_item in enumerate(intent.questions, start=1):
        options: tuple[AskUserOption, ...] = ()
        if intent_item.kind in (QuestionKind.CHOICE, QuestionKind.MULTI_CHOICE):
            options = tuple(
                AskUserOption(option_id=f"option-{option_index}", label=label)
                for option_index, label in enumerate(intent_item.option_texts, start=1)
            )
        items.append(
            AskUserQuestionItem(
                # Legacy single-question requests keep the request id as the item
                # id so older clients can answer without the item suffix.
                question_id=(
                    question_id if len(intent.questions) == 1 else f"{question_id}-q{index}"
                ),
                question=intent_item.question,
                kind=intent_item.kind,
                options=options,
                required=intent_item.required,
                allow_custom=intent_item.allow_custom,
            )
        )
    return AskUserQuestion(
        question_id=question_id,
        run_id=context.run_id,
        invocation_id=invocation.invocation_id,
        principal_id=context.principal_id,
        principal_kind=context.principal_kind,
        authorization_subject_ref=context.authorization_subject_ref,
        delegation_ref=context.delegation_ref,
        tenant_id=context.tenant_id,
        session_id=context.session_id,
        run_kind=context.run_kind,
        task_query_id=context.task_query_id,
        parent_run_id=context.parent_run_id,
        parent_step_id=context.parent_step_id,
        questions=tuple(items),
        requested_at=format_utc(now),
        expires_at=format_utc(expiry),
    )


def validate_question_actor(
    question: AskUserQuestion,
    actor: CommandActor,
    *,
    task_query: TaskQueryRecord | None = None,
) -> None:
    """Only the direct user represented by the authorization subject may answer."""

    task_binding_matches = True
    if question.run_kind == "task":
        task_binding_matches = (
            task_query is not None
            and task_query.receipt.status is TaskQueryStatus.RUN_BOUND
            and task_query.receipt.query_id == question.task_query_id
            and task_query.receipt.run_id == question.run_id
            and task_query.authority.tenant_id == question.tenant_id
            and task_query.authority.principal_id == question.principal_id
            and task_query.authority.principal_kind == question.principal_kind
            and task_query.authority.authorization_subject_ref == question.authorization_subject_ref
            and task_query.authority.delegation_ref == question.delegation_ref
        )
    parent_binding_matches = question.run_kind != "child" or (
        actor.parent_run_id == question.parent_run_id
        and actor.parent_step_id == question.parent_step_id
    )
    if (
        not task_binding_matches
        or not parent_binding_matches
        or actor.principal_kind != "user"
        or actor.principal_id != question.authorization_subject_ref
        or actor.authorization_subject_ref != question.authorization_subject_ref
        or actor.delegation_ref is not None
        or actor.tenant_id != question.tenant_id
        or actor.run_kind != question.run_kind
        or actor.session_id != question.session_id
        or actor.task_query_id != question.task_query_id
    ):
        raise UserInputCommandError("user-input actor does not own the authorized subject")


def validate_question_binding(
    question: AskUserQuestion,
    invocation: ToolInvocation,
    definition: CapabilityDefinition,
    context: ExecutionContext,
    *,
    now: datetime,
    check_expiry: bool = True,
) -> None:
    """Revalidate a pending question against its trusted invocation and context."""

    if question.status is not QuestionStatus.PENDING:
        raise UserInputValidationError("question is not pending")
    if check_expiry and parse_utc(question.expires_at) <= now.astimezone(UTC):
        raise UserInputValidationError("question has expired")
    if (
        question.run_id != context.run_id
        or question.invocation_id != invocation.invocation_id
        or question.principal_id != context.principal_id
        or question.principal_kind != context.principal_kind
        or question.authorization_subject_ref != context.authorization_subject_ref
        or question.delegation_ref != context.delegation_ref
        or question.tenant_id != context.tenant_id
        or question.run_kind != context.run_kind
        or question.session_id != context.session_id
        or question.task_query_id != context.task_query_id
        or question.parent_run_id != context.parent_run_id
        or question.parent_step_id != context.parent_step_id
        or invocation.run_id != context.run_id
        or invocation.trusted_principal_id != context.principal_id
        or invocation.trusted_principal_kind != context.principal_kind
        or invocation.trusted_authorization_subject_ref != context.authorization_subject_ref
        or invocation.trusted_delegation_ref != context.delegation_ref
        or invocation.trusted_tenant_id != context.tenant_id
    ):
        raise UserInputValidationError("question subject or invocation does not match")
    if (
        definition.capability_id != ASK_USER_CAPABILITY_ID
        or invocation.capability_id != ASK_USER_CAPABILITY_ID
        or invocation.action_id != definition.action_id
    ):
        raise UserInputValidationError("question capability binding changed")


def answer_question(
    question: AskUserQuestion,
    answers: tuple[UserInputAnswer, ...],
    *,
    actor_id: str,
    command_id: str,
    now: datetime,
) -> AskUserQuestion:
    """Resolve a pending question with its complete validated answer set."""

    try:
        return resolve_question(
            question, answers, actor_id=actor_id, command_id=command_id, now=now
        )
    except ContractValidationError as error:
        raise UserInputValidationError(str(error)) from error


def expire_pending_question(
    question: AskUserQuestion, *, now: datetime, command_id: str | None = None
) -> AskUserQuestion:
    return expire_question(question, now=now, command_id=command_id)


def cancel_pending_question(
    question: AskUserQuestion, *, now: datetime, command_id: str | None = None
) -> AskUserQuestion:
    return cancel_question(question, now=now, command_id=command_id)


__all__ = [
    "QUESTION_TTL",
    "UserInputCommandError",
    "UserInputConflict",
    "UserInputExpired",
    "UserInputQuestionNotFound",
    "UserInputReplayConflict",
    "UserInputValidationError",
    "UserInputVersionConflict",
    "answer_question",
    "cancel_pending_question",
    "create_question",
    "expire_pending_question",
    "validate_question_actor",
    "validate_question_binding",
]
