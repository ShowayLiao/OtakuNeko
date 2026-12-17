"""Run-level user interaction contract (AskUser).

A built-in INTERACTION capability can pause a Run with a structured set of
typed questions. The request and its answers are durable Run facts: the Runtime
owns their state transitions and only a trusted answer command resolved from a
verified browser identity may complete the pending interaction.

The contract remains backward compatible with the original single-question
payload (schema ``1.0``): ``from_dict`` accepts the legacy ``question``/``kind``/
``options``/``answer`` keys and normalizes them into the multi-question shape.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any

from .codec import (
    CURRENT_SCHEMA_VERSION,
    ContractValidationError,
    digest_json,
    parse_utc,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_sequence,
    require_supported_version,
    validate_utc_timestamp,
)
from .session import CommandActor

QUESTION_MAX_CHARS = 1_000
ANSWER_MAX_CHARS = 1_000
OPTION_LABEL_MAX_CHARS = 120
MIN_OPTIONS = 2
MAX_OPTIONS = 6
MAX_QUESTIONS = 10
MAX_ANSWERS = MAX_QUESTIONS

#: Minor version that introduced the structured ``questions`` collection.
INTERACTION_SCHEMA_VERSION = "1.2"


class QuestionKind(StrEnum):
    CHOICE = "choice"
    MULTI_CHOICE = "multi_choice"
    TEXT = "text"


class QuestionStatus(StrEnum):
    PENDING = "pending"
    ANSWERED = "answered"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


_QUESTION_TRANSITIONS: Mapping[QuestionStatus, frozenset[QuestionStatus]] = {
    QuestionStatus.PENDING: frozenset(
        {QuestionStatus.ANSWERED, QuestionStatus.CANCELLED, QuestionStatus.EXPIRED}
    ),
    QuestionStatus.ANSWERED: frozenset(),
    QuestionStatus.CANCELLED: frozenset(),
    QuestionStatus.EXPIRED: frozenset(),
}


def _require_bounded_text(value: Any, label: str, *, maximum: int) -> str:
    text = require_non_empty_str(value, label).strip()
    if not text:
        raise ContractValidationError(f"{label} must not be blank")
    if len(text) > maximum:
        raise ContractValidationError(f"{label} must be at most {maximum} characters")
    return text


@dataclass(frozen=True, slots=True, kw_only=True)
class AskUserOption:
    """One stable, server-assigned choice of a choice question."""

    option_id: str
    label: str
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.option_id, "option_id")
        object.__setattr__(
            self,
            "label",
            _require_bounded_text(self.label, "option label", maximum=OPTION_LABEL_MAX_CHARS),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "option_id": self.option_id,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data: Any) -> AskUserOption:
        reject_unknown_fields(data, {"schema_version", "option_id", "label"})
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            option_id=data.get("option_id"),
            label=data.get("label"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class UserInputAnswer:
    """One submitted answer bound to one question item.

    ``choice`` carries exactly one ``option_id``; ``multi_choice`` carries one
    or more ``option_ids``; ``text`` carries free text. A choice/multi-choice
    answer may additionally carry ``text`` when the question allows a custom
    answer.
    """

    question_id: str
    kind: QuestionKind
    option_id: str | None = None
    option_ids: tuple[str, ...] = ()
    text: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.question_id, "question_id")
        if not isinstance(self.kind, QuestionKind):
            raise ContractValidationError("kind must be a QuestionKind")
        option_ids = tuple(self.option_ids)
        if not all(isinstance(item, str) and item.strip() for item in option_ids):
            raise ContractValidationError("option_ids must contain non-empty strings")
        if len(set(option_ids)) != len(option_ids):
            raise ContractValidationError("option_ids must be unique")
        object.__setattr__(self, "option_ids", option_ids)
        if self.text is not None:
            object.__setattr__(
                self,
                "text",
                _require_bounded_text(self.text, "answer text", maximum=ANSWER_MAX_CHARS),
            )
        if self.kind is QuestionKind.TEXT:
            if self.option_id is not None or option_ids:
                raise ContractValidationError("text answer must not carry options")
            if self.text is None:
                raise ContractValidationError("text answer requires exactly one text")
            return
        if self.kind is QuestionKind.CHOICE:
            if option_ids:
                raise ContractValidationError("choice answer requires option_id, not option_ids")
            if self.option_id is not None:
                require_non_empty_str(self.option_id, "option_id")
            elif self.text is None:
                raise ContractValidationError("choice answer requires an option_id or custom text")
            return
        if self.option_id is not None:
            raise ContractValidationError("multi-choice answer requires option_ids")
        if not option_ids and self.text is None:
            raise ContractValidationError(
                "multi-choice answer requires an option_id or custom text"
            )

    def selected_option_ids(self) -> tuple[str, ...]:
        if self.kind is QuestionKind.MULTI_CHOICE:
            return self.option_ids
        if self.kind is QuestionKind.CHOICE and self.option_id is not None:
            return (self.option_id,)
        return ()

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "question_id": self.question_id,
            "kind": self.kind.value,
        }
        if self.option_id is not None:
            payload["option_id"] = self.option_id
        if self.option_ids:
            payload["option_ids"] = list(self.option_ids)
        if self.text is not None:
            payload["text"] = self.text
        return payload

    @classmethod
    def from_dict(cls, data: Any) -> UserInputAnswer:
        values: Any = require_mapping(data, "user input answer")
        reject_unknown_fields(
            values,
            {"schema_version", "question_id", "kind", "option_id", "option_ids", "text"},
        )
        return cls(
            schema_version=values.get("schema_version", CURRENT_SCHEMA_VERSION),
            question_id=values.get("question_id"),
            kind=QuestionKind(require_non_empty_str(values.get("kind"), "kind")),
            option_id=values.get("option_id"),
            option_ids=tuple(require_sequence(values.get("option_ids", []), "option_ids")),
            text=values.get("text"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class AskUserQuestionItem:
    """One question inside a structured Ask User request."""

    question_id: str
    question: str
    kind: QuestionKind
    options: tuple[AskUserOption, ...] = ()
    required: bool = True
    allow_custom: bool = False
    schema_version: str = INTERACTION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.question_id, "item question_id")
        object.__setattr__(
            self,
            "question",
            _require_bounded_text(self.question, "question", maximum=QUESTION_MAX_CHARS),
        )
        if not isinstance(self.kind, QuestionKind):
            raise ContractValidationError("kind must be a QuestionKind")
        if not isinstance(self.required, bool):
            raise ContractValidationError("required must be a boolean")
        if not isinstance(self.allow_custom, bool):
            raise ContractValidationError("allow_custom must be a boolean")
        options = tuple(self.options)
        if not all(isinstance(option, AskUserOption) for option in options):
            raise ContractValidationError("options must contain AskUserOption")
        if self.kind in {QuestionKind.CHOICE, QuestionKind.MULTI_CHOICE}:
            if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
                raise ContractValidationError(
                    f"choice question requires {MIN_OPTIONS}..{MAX_OPTIONS} options"
                )
            if len({option.option_id for option in options}) != len(options):
                raise ContractValidationError("option ids must be unique")
            if len({option.label for option in options}) != len(options):
                raise ContractValidationError("option labels must be unique")
        else:
            if options:
                raise ContractValidationError("text question must not carry options")
            if self.allow_custom:
                raise ContractValidationError("text question already accepts free text")
        object.__setattr__(self, "options", options)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "question_id": self.question_id,
            "question": self.question,
            "kind": self.kind.value,
            "options": [option.to_dict() for option in self.options],
            "required": self.required,
            "allow_custom": self.allow_custom,
        }

    @classmethod
    def from_dict(cls, data: Any) -> AskUserQuestionItem:
        values: Any = require_mapping(data, "question item")
        reject_unknown_fields(
            values,
            {
                "schema_version",
                "question_id",
                "question",
                "kind",
                "options",
                "required",
                "allow_custom",
            },
        )
        return cls(
            schema_version=values.get("schema_version", INTERACTION_SCHEMA_VERSION),
            question_id=values.get("question_id"),
            question=values.get("question"),
            kind=QuestionKind(require_non_empty_str(values.get("kind"), "kind")),
            options=tuple(
                AskUserOption.from_dict(require_mapping(item, "option"))
                for item in require_sequence(values.get("options", []), "options")
            ),
            required=values.get("required", True),
            allow_custom=values.get("allow_custom", False),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class AskUserQuestion:
    """Durable interaction request attached to one waiting Run invocation."""

    question_id: str
    run_id: str
    invocation_id: str
    principal_id: str
    tenant_id: str
    session_id: str
    questions: tuple[AskUserQuestionItem, ...]
    requested_at: str
    expires_at: str
    principal_kind: str = "user"
    authorization_subject_ref: str | None = None
    delegation_ref: str | None = None
    run_kind: str | None = None
    task_query_id: str | None = None
    parent_run_id: str | None = None
    parent_step_id: str | None = None
    status: QuestionStatus = QuestionStatus.PENDING
    answers: tuple[UserInputAnswer, ...] = ()
    resolved_at: str | None = None
    resolved_by: str | None = None
    command_id: str | None = None
    schema_version: str = INTERACTION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in (
            "question_id",
            "run_id",
            "invocation_id",
            "principal_id",
            "tenant_id",
            "session_id",
            "principal_kind",
            "requested_at",
            "expires_at",
        ):
            require_non_empty_str(getattr(self, name), name)
        if self.principal_kind not in {"user", "task", "child"}:
            raise ContractValidationError("invalid principal_kind")
        for name in (
            "authorization_subject_ref",
            "delegation_ref",
            "task_query_id",
            "parent_run_id",
            "parent_step_id",
        ):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)
        if self.run_kind is not None and self.run_kind not in {"conversation", "task", "child"}:
            raise ContractValidationError("invalid run_kind")
        questions = tuple(self.questions)
        if not 1 <= len(questions) <= MAX_QUESTIONS:
            raise ContractValidationError(f"question request requires 1..{MAX_QUESTIONS} questions")
        if not all(isinstance(item, AskUserQuestionItem) for item in questions):
            raise ContractValidationError("questions must contain AskUserQuestionItem")
        if len({item.question_id for item in questions}) != len(questions):
            raise ContractValidationError("question item ids must be unique")
        object.__setattr__(self, "questions", questions)
        validate_utc_timestamp(self.requested_at, "requested_at")
        validate_utc_timestamp(self.expires_at, "expires_at")
        if parse_utc(self.expires_at) <= parse_utc(self.requested_at):
            raise ContractValidationError("expires_at must be after requested_at")
        if not isinstance(self.status, QuestionStatus):
            raise ContractValidationError("status must be a QuestionStatus")
        answers = tuple(self.answers)
        if not all(isinstance(answer, UserInputAnswer) for answer in answers):
            raise ContractValidationError("answers must contain UserInputAnswer")
        if len({answer.question_id for answer in answers}) != len(answers):
            raise ContractValidationError("answers must be unique per question")
        item_by_id = {item.question_id: item for item in questions}
        for answer in answers:
            item = item_by_id.get(answer.question_id)
            if item is None:
                raise ContractValidationError("answer references an unknown question")
            _validate_answer_for_item(item, answer)
        if self.status is QuestionStatus.PENDING:
            if answers or self.resolved_at is not None:
                raise ContractValidationError("pending question must not carry a resolution")
            if self.resolved_by is not None or self.command_id is not None:
                raise ContractValidationError("pending question must not carry a resolution")
        else:
            if self.resolved_at is None or self.resolved_by is None or self.command_id is None:
                raise ContractValidationError("resolved question requires resolution fields")
            validate_utc_timestamp(self.resolved_at, "resolved_at")
            require_non_empty_str(self.resolved_by, "resolved_by")
            require_non_empty_str(self.command_id, "command_id")
            if self.status is QuestionStatus.ANSWERED:
                missing = [
                    item.question_id
                    for item in questions
                    if item.required and item.question_id not in {a.question_id for a in answers}
                ]
                if missing:
                    raise ContractValidationError("required questions are not answered")
        object.__setattr__(self, "answers", answers)

    @property
    def question(self) -> str:
        """Legacy single-question view (first item)."""

        return self.questions[0].question

    @property
    def kind(self) -> QuestionKind:
        """Legacy single-question view (first item)."""

        return self.questions[0].kind

    @property
    def options(self) -> tuple[AskUserOption, ...]:
        """Legacy single-question view (first item)."""

        return self.questions[0].options

    @property
    def answer(self) -> UserInputAnswer | None:
        """Legacy single-question view (first answer)."""

        return self.answers[0] if self.answers else None

    def answer_observation(self) -> dict[str, Any]:
        """The model-visible untrusted observation payload for an answered request."""

        if not self.answers:
            raise ContractValidationError("question has no answer")
        if len(self.questions) == 1:
            answer = self.answers[0]
            if answer.kind is QuestionKind.TEXT:
                return {"kind": "text", "text": answer.text}
            if answer.kind is QuestionKind.MULTI_CHOICE:
                return {"kind": "multi_choice", "option_ids": list(answer.option_ids)}
            return {"kind": "choice", "option_id": answer.option_id}
        return {"answers": [_answer_observation(answer) for answer in self.answers]}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "question_id": self.question_id,
            "run_id": self.run_id,
            "invocation_id": self.invocation_id,
            "principal_id": self.principal_id,
            "principal_kind": self.principal_kind,
            "tenant_id": self.tenant_id,
            "session_id": self.session_id,
            "questions": [item.to_dict() for item in self.questions],
            "requested_at": self.requested_at,
            "expires_at": self.expires_at,
            "status": self.status.value,
        }
        for name in (
            "authorization_subject_ref",
            "delegation_ref",
            "run_kind",
            "task_query_id",
            "parent_run_id",
            "parent_step_id",
            "resolved_at",
            "resolved_by",
            "command_id",
        ):
            value = getattr(self, name)
            if value is not None:
                payload[name] = value
        if self.answers:
            payload["answers"] = [answer.to_dict() for answer in self.answers]
        return payload

    @classmethod
    def from_dict(cls, data: Any) -> AskUserQuestion:
        values: Any = require_mapping(data, "question")
        allowed = {
            "schema_version",
            "question_id",
            "run_id",
            "invocation_id",
            "principal_id",
            "principal_kind",
            "tenant_id",
            "session_id",
            "questions",
            "requested_at",
            "expires_at",
            "status",
            "answers",
            "resolved_at",
            "resolved_by",
            "command_id",
            "authorization_subject_ref",
            "delegation_ref",
            "run_kind",
            "task_query_id",
            "parent_run_id",
            "parent_step_id",
            # Legacy single-question keys (schema 1.0/1.1).
            "question",
            "kind",
            "options",
            "answer",
        }
        reject_unknown_fields(values, allowed)
        schema_version = values.get("schema_version", CURRENT_SCHEMA_VERSION)
        if "questions" in values:
            questions = tuple(
                AskUserQuestionItem.from_dict(require_mapping(item, "question item"))
                for item in require_sequence(values.get("questions"), "questions")
            )
        else:
            questions = (
                AskUserQuestionItem(
                    question_id=values.get("question_id"),
                    question=values.get("question"),
                    kind=QuestionKind(require_non_empty_str(values.get("kind"), "kind")),
                    options=tuple(
                        AskUserOption.from_dict(require_mapping(item, "option"))
                        for item in require_sequence(values.get("options", []), "options")
                    ),
                ),
            )
        raw_answers = values.get("answers")
        if raw_answers is not None:
            answers = tuple(
                UserInputAnswer.from_dict(require_mapping(item, "answer"))
                for item in require_sequence(raw_answers, "answers")
            )
        elif values.get("answer") is not None:
            answers = (UserInputAnswer.from_dict(require_mapping(values.get("answer"), "answer")),)
        else:
            answers = ()
        return cls(
            schema_version=schema_version,
            question_id=values.get("question_id"),
            run_id=values.get("run_id"),
            invocation_id=values.get("invocation_id"),
            principal_id=values.get("principal_id"),
            principal_kind=values.get("principal_kind", "user"),
            tenant_id=values.get("tenant_id"),
            session_id=values.get("session_id"),
            questions=questions,
            requested_at=values.get("requested_at"),
            expires_at=values.get("expires_at"),
            status=QuestionStatus(require_non_empty_str(values.get("status"), "status")),
            answers=answers,
            resolved_at=values.get("resolved_at"),
            resolved_by=values.get("resolved_by"),
            command_id=values.get("command_id"),
            authorization_subject_ref=values.get("authorization_subject_ref"),
            delegation_ref=values.get("delegation_ref"),
            run_kind=values.get("run_kind"),
            task_query_id=values.get("task_query_id"),
            parent_run_id=values.get("parent_run_id"),
            parent_step_id=values.get("parent_step_id"),
        )


def _answer_observation(answer: UserInputAnswer) -> dict[str, Any]:
    return answer.to_dict()


def _validate_answer_for_item(item: AskUserQuestionItem, answer: UserInputAnswer) -> None:
    if answer.kind is not item.kind:
        raise ContractValidationError("answer.kind must match the question kind")
    selected = answer.selected_option_ids()
    option_ids = {option.option_id for option in item.options}
    if selected:
        unknown = [option_id for option_id in selected if option_id not in option_ids]
        if unknown:
            raise ContractValidationError("answer selects an unknown option")
    elif item.kind is not QuestionKind.TEXT and answer.text is None:
        raise ContractValidationError("answer must select an option or provide custom text")
    if answer.text is not None and item.kind is not QuestionKind.TEXT and not item.allow_custom:
        raise ContractValidationError("question does not allow a custom answer")
    if answer.kind is QuestionKind.MULTI_CHOICE and item.kind is not QuestionKind.MULTI_CHOICE:
        raise ContractValidationError("answer kind mismatch")


@dataclass(frozen=True, slots=True, kw_only=True)
class SubmitUserInputCommand:
    """Trusted command crossing the Runtime boundary to answer one request."""

    command_id: str
    expected_state_version: int
    actor: CommandActor
    run_id: str
    question_id: str
    answers: tuple[UserInputAnswer, ...]
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.command_id, "command_id")
        require_int(self.expected_state_version, "expected_state_version", minimum=1)
        if not isinstance(self.actor, CommandActor):
            raise ContractValidationError("actor must be a CommandActor")
        require_non_empty_str(self.run_id, "run_id")
        require_non_empty_str(self.question_id, "question_id")
        answers = tuple(self.answers)
        if not 1 <= len(answers) <= MAX_ANSWERS:
            raise ContractValidationError(f"answer command requires 1..{MAX_ANSWERS} answers")
        if not all(isinstance(answer, UserInputAnswer) for answer in answers):
            raise ContractValidationError("answers must contain UserInputAnswer")
        if len({answer.question_id for answer in answers}) != len(answers):
            raise ContractValidationError("answers must be unique per question")
        object.__setattr__(self, "answers", answers)

    @property
    def answer(self) -> UserInputAnswer:
        return self.answers[0]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "kind": "submit_user_input",
            "command_id": self.command_id,
            "expected_state_version": self.expected_state_version,
            "actor": self.actor.to_dict(),
            "run_id": self.run_id,
            "question_id": self.question_id,
            "answers": [answer.to_dict() for answer in self.answers],
        }

    @classmethod
    def from_dict(cls, data: Any) -> SubmitUserInputCommand:
        values: Any = require_mapping(data, "user input command")
        reject_unknown_fields(
            values,
            {
                "schema_version",
                "kind",
                "command_id",
                "expected_state_version",
                "actor",
                "run_id",
                "question_id",
                "answers",
                "answer",
            },
        )
        if values.get("kind") != "submit_user_input":
            raise ContractValidationError("kind must be 'submit_user_input'")
        raw_answers = values.get("answers")
        if raw_answers is not None:
            answers = tuple(
                UserInputAnswer.from_dict(require_mapping(item, "answer"))
                for item in require_sequence(raw_answers, "answers")
            )
        else:
            answers = (UserInputAnswer.from_dict(require_mapping(values.get("answer"), "answer")),)
        return cls(
            schema_version=values.get("schema_version", CURRENT_SCHEMA_VERSION),
            command_id=values.get("command_id"),
            expected_state_version=values.get("expected_state_version"),
            actor=CommandActor.from_dict(require_mapping(values.get("actor"), "actor")),
            run_id=values.get("run_id"),
            question_id=values.get("question_id"),
            answers=answers,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class UserInputCommandReceipt:
    """Idempotency receipt for one accepted answer command."""

    command_id: str
    command_digest: str
    run_id: str
    question_id: str
    status: QuestionStatus
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.command_id, "command_id")
        require_non_empty_str(self.command_digest, "command_digest")
        require_non_empty_str(self.run_id, "run_id")
        require_non_empty_str(self.question_id, "question_id")
        if not isinstance(self.status, QuestionStatus):
            raise ContractValidationError("status must be a QuestionStatus")
        if self.status is QuestionStatus.PENDING:
            raise ContractValidationError("an accepted receipt cannot still be pending")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command_id": self.command_id,
            "command_digest": self.command_digest,
            "run_id": self.run_id,
            "question_id": self.question_id,
            "status": self.status.value,
        }

    @classmethod
    def from_dict(cls, data: Any) -> UserInputCommandReceipt:
        values: Any = require_mapping(data, "user input command receipt")
        reject_unknown_fields(
            values,
            {
                "schema_version",
                "command_id",
                "command_digest",
                "run_id",
                "question_id",
                "status",
            },
        )
        return cls(
            schema_version=values.get("schema_version", CURRENT_SCHEMA_VERSION),
            command_id=values.get("command_id"),
            command_digest=values.get("command_digest"),
            run_id=values.get("run_id"),
            question_id=values.get("question_id"),
            status=QuestionStatus(require_non_empty_str(values.get("status"), "status")),
        )


def command_digest(command: SubmitUserInputCommand) -> str:
    return digest_json(command.to_dict())


def validate_question_update(previous: AskUserQuestion, updated: AskUserQuestion) -> None:
    """Only status/resolution fields may change after a question is created."""

    binding_fields = (
        "question_id",
        "run_id",
        "invocation_id",
        "principal_id",
        "principal_kind",
        "authorization_subject_ref",
        "delegation_ref",
        "tenant_id",
        "session_id",
        "run_kind",
        "task_query_id",
        "parent_run_id",
        "parent_step_id",
        "questions",
        "requested_at",
        "expires_at",
    )
    if any(getattr(previous, name) != getattr(updated, name) for name in binding_fields):
        raise ContractValidationError("question binding fields are immutable")
    if previous.status is updated.status:
        if previous != updated:
            raise ContractValidationError("question changed without a status transition")
        return
    if updated.status not in _QUESTION_TRANSITIONS[previous.status]:
        raise ContractValidationError(
            f"question cannot transition {previous.status.value} -> {updated.status.value}"
        )


def resolve_question(
    question: AskUserQuestion,
    answers: tuple[UserInputAnswer, ...],
    *,
    actor_id: str,
    command_id: str,
    now: datetime,
) -> AskUserQuestion:
    """Mark a pending question answered by a trusted command."""

    if question.status is not QuestionStatus.PENDING:
        raise ContractValidationError("only a pending question can be answered")
    return replace(
        question,
        status=QuestionStatus.ANSWERED,
        answers=tuple(answers),
        resolved_at=_format(now),
        resolved_by=require_non_empty_str(actor_id, "actor_id"),
        command_id=command_id,
    )


def expire_question(
    question: AskUserQuestion,
    *,
    now: datetime,
    command_id: str | None = None,
) -> AskUserQuestion:
    return replace(
        question,
        status=QuestionStatus.EXPIRED,
        resolved_at=_format(now),
        resolved_by="runtime",
        command_id=command_id or f"system-expire:{question.question_id}",
    )


def cancel_question(
    question: AskUserQuestion,
    *,
    now: datetime,
    command_id: str | None = None,
) -> AskUserQuestion:
    return replace(
        question,
        status=QuestionStatus.CANCELLED,
        resolved_at=_format(now),
        resolved_by="runtime",
        command_id=command_id or f"system-cancel:{question.question_id}",
    )


def _format(value: datetime) -> str:
    from .codec import format_utc

    return format_utc(value)


def question_projection(question: AskUserQuestion) -> dict[str, Any]:
    """Safe public projection for the authenticated Run status endpoint."""

    items = [
        {
            "question_id": item.question_id,
            "question": item.question,
            "kind": item.kind.value,
            "options": [
                {"option_id": option.option_id, "label": option.label} for option in item.options
            ],
            "required": item.required,
            "allow_custom": item.allow_custom,
        }
        for item in question.questions
    ]
    projection: dict[str, Any] = {
        "question_id": question.question_id,
        "expires_at": question.expires_at,
        "questions": items,
    }
    if len(items) == 1:
        # Keep the original single-question shape for older clients.
        projection.update(
            {
                "kind": items[0]["kind"],
                "question": items[0]["question"],
                "options": items[0]["options"],
            }
        )
    return projection


def canonical_question_json(question: AskUserQuestion) -> str:
    return json.dumps(question.to_dict(), sort_keys=True, separators=(",", ":"))


__all__ = [
    "ANSWER_MAX_CHARS",
    "INTERACTION_SCHEMA_VERSION",
    "MAX_ANSWERS",
    "MAX_OPTIONS",
    "MAX_QUESTIONS",
    "MIN_OPTIONS",
    "OPTION_LABEL_MAX_CHARS",
    "QUESTION_MAX_CHARS",
    "AskUserOption",
    "AskUserQuestion",
    "AskUserQuestionItem",
    "QuestionKind",
    "QuestionStatus",
    "SubmitUserInputCommand",
    "UserInputAnswer",
    "UserInputCommandReceipt",
    "cancel_question",
    "canonical_question_json",
    "command_digest",
    "expire_question",
    "question_projection",
    "resolve_question",
    "validate_question_update",
]
