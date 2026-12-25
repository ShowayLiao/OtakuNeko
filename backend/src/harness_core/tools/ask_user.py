"""Core built-in AskUser capability (INTERACTION effect).

The capability never reaches an external ``ToolExecutionPort``. The Runtime
turns its validated invocation arguments into typed question intents, commits
the question with the Journal, and resumes the same Run when a trusted answer
command arrives. One interaction request may carry several questions; the Run
resumes only after the complete answer set is submitted.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from harness_core.contracts.codec import ContractValidationError, require_mapping, require_sequence
from harness_core.contracts.interaction import (
    MAX_OPTIONS,
    MAX_QUESTIONS,
    MIN_OPTIONS,
    OPTION_LABEL_MAX_CHARS,
    QUESTION_MAX_CHARS,
    AskUserQuestion,
    QuestionKind,
    UserInputAnswer,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
)

ASK_USER_CAPABILITY_ID = "ask_user"
ASK_USER_ACTION_ID = "ask_user"
ASK_USER_CAPABILITY_VERSION = "1.1.0"
ASK_USER_PERMISSION = "session:ask_user"

_QUESTION_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "question": {
            "type": "string",
            "minLength": 1,
            "maxLength": QUESTION_MAX_CHARS,
        },
        "kind": {"type": "string", "enum": ["choice", "multi_choice", "text"]},
        "options": {
            "type": "array",
            "items": {
                "type": "string",
                "minLength": 1,
                "maxLength": OPTION_LABEL_MAX_CHARS,
            },
        },
        "required": {"type": "boolean"},
        "allow_custom": {"type": "boolean"},
    },
    "required": ["question", "kind"],
    "additionalProperties": False,
}

_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "items": _QUESTION_ITEM_SCHEMA,
        },
        # Legacy single-question form, still accepted for compatibility.
        "question": {
            "type": "string",
            "minLength": 1,
            "maxLength": QUESTION_MAX_CHARS,
        },
        "kind": {"type": "string", "enum": ["choice", "multi_choice", "text"]},
        "options": {
            "type": "array",
            "items": {
                "type": "string",
                "minLength": 1,
                "maxLength": OPTION_LABEL_MAX_CHARS,
            },
        },
    },
    "additionalProperties": False,
}

_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question_id": {"type": "string"},
                    "kind": {"type": "string", "enum": ["choice", "multi_choice", "text"]},
                    "option_id": {"type": "string"},
                    "option_ids": {"type": "array", "items": {"type": "string"}},
                    "text": {"type": "string"},
                },
                "required": ["question_id", "kind"],
                "additionalProperties": False,
            },
        },
        # Legacy single-question projection of the first answer.
        "kind": {"type": "string", "enum": ["choice", "multi_choice", "text"]},
        "option_id": {"type": "string"},
        "text": {"type": "string"},
    },
    "required": ["answers"],
    "additionalProperties": False,
}


def ask_user_definition() -> CapabilityDefinition:
    """The single server-owned definition allowed to declare INTERACTION."""

    return CapabilityDefinition(
        capability_id=ASK_USER_CAPABILITY_ID,
        capability_version=ASK_USER_CAPABILITY_VERSION,
        action_id=ASK_USER_ACTION_ID,
        description=(
            "Ask the user one or more structured questions and pause the current run "
            "until they answer. Use only when the request cannot be completed without "
            "a decision from the user. Must be called alone in its own turn, never "
            "alongside other tool calls."
        ),
        input_schema=_INPUT_SCHEMA,
        output_schema=_OUTPUT_SCHEMA,
        effect_class=EffectClass.INTERACTION,
        risk_class=RiskClass.LOW,
        permission_requirements=(ASK_USER_PERMISSION,),
        timeout_seconds=10 * 60,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref=None,
        reconciliation_mode=ReconciliationMode.MANUAL,
    )


ASK_USER_DEFINITION = ask_user_definition()


@dataclass(frozen=True, slots=True, kw_only=True)
class AskUserIntentItem:
    """One validated question inside an AskUser interaction request."""

    question: str
    kind: QuestionKind
    option_texts: tuple[str, ...] = ()
    required: bool = True
    allow_custom: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.kind, QuestionKind):
            raise ContractValidationError("kind must be a QuestionKind")
        if not isinstance(self.required, bool) or not isinstance(self.allow_custom, bool):
            raise ContractValidationError("required and allow_custom must be booleans")
        if self.kind in (QuestionKind.CHOICE, QuestionKind.MULTI_CHOICE):
            if not MIN_OPTIONS <= len(self.option_texts) <= MAX_OPTIONS:
                raise ContractValidationError(
                    f"{self.kind.value} question requires {MIN_OPTIONS}..{MAX_OPTIONS} options"
                )
        elif self.option_texts:
            raise ContractValidationError("text question must not carry options")
        if self.kind is QuestionKind.TEXT and self.allow_custom:
            raise ContractValidationError("text question is already a free-form answer")
        if not 0 < len(self.question) <= QUESTION_MAX_CHARS:
            raise ContractValidationError("question length is out of bounds")


@dataclass(frozen=True, slots=True, kw_only=True)
class AskUserIntent:
    """Typed, server-validated interaction intent derived from tool arguments."""

    questions: tuple[AskUserIntentItem, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.questions, tuple) or not self.questions:
            raise ContractValidationError("at least one question is required")
        if len(self.questions) > MAX_QUESTIONS:
            raise ContractValidationError(f"at most {MAX_QUESTIONS} questions are supported")

    # Legacy accessors used by transcript rendering for single-question requests.
    @property
    def question(self) -> str:
        return self.questions[0].question

    @property
    def kind(self) -> QuestionKind:
        return self.questions[0].kind

    @property
    def option_texts(self) -> tuple[str, ...]:
        return self.questions[0].option_texts


def _parse_kind(value: Any) -> QuestionKind:
    if not isinstance(value, str):
        raise ContractValidationError("kind must be a string")
    try:
        return QuestionKind(value)
    except ValueError as error:
        raise ContractValidationError("kind must be 'choice', 'multi_choice', or 'text'") from error


def _parse_question_text(value: Any) -> str:
    if not isinstance(value, str):
        raise ContractValidationError("question must be a string")
    text = value.strip()
    if not text:
        raise ContractValidationError("question must not be blank")
    if len(text) > QUESTION_MAX_CHARS:
        raise ContractValidationError("question is too long")
    return text


def _parse_option_labels(value: Any, kind: QuestionKind) -> tuple[str, ...]:
    if kind is QuestionKind.TEXT:
        if value is not None:
            raise ContractValidationError("text question must not carry options")
        return ()
    if value is None:
        raise ContractValidationError("choice question requires options")
    options = tuple(require_sequence(value, "options"))
    if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
        raise ContractValidationError(
            f"choice question requires {MIN_OPTIONS}..{MAX_OPTIONS} options"
        )
    labels: list[str] = []
    for item in options:
        if not isinstance(item, str):
            raise ContractValidationError("option labels must be strings")
        label = item.strip()
        if not label:
            raise ContractValidationError("option labels must not be blank")
        if len(label) > OPTION_LABEL_MAX_CHARS:
            raise ContractValidationError("option label is too long")
        labels.append(label)
    if len(set(labels)) != len(labels):
        raise ContractValidationError("option labels must be unique")
    return tuple(labels)


def _parse_question_item(value: Any) -> AskUserIntentItem:
    values = require_mapping(value, "question")
    unknown = set(values) - {"question", "kind", "options", "required", "allow_custom"}
    if unknown:
        raise ContractValidationError("question carries unsupported fields")
    kind = _parse_kind(values.get("kind"))
    text = _parse_question_text(values.get("question"))
    labels = _parse_option_labels(values.get("options"), kind)
    required = values.get("required", True)
    allow_custom = values.get("allow_custom", False)
    if not isinstance(required, bool) or not isinstance(allow_custom, bool):
        raise ContractValidationError("required and allow_custom must be booleans")
    return AskUserIntentItem(
        question=text,
        kind=kind,
        option_texts=labels,
        required=required,
        allow_custom=allow_custom,
    )


def parse_ask_user_intent(arguments: Mapping[str, Any]) -> AskUserIntent:
    """Convert schema-validated model arguments into typed question intents.

    Both the structured ``questions`` form and the legacy single-question form
    are accepted; the resulting intent always contains an explicit list.
    """

    values = require_mapping(arguments, "ask_user arguments")
    raw_questions = values.get("questions")
    if raw_questions is not None:
        if "question" in values or "kind" in values or "options" in values:
            raise ContractValidationError("questions cannot be mixed with legacy single fields")
        items = tuple(
            _parse_question_item(item) for item in require_sequence(raw_questions, "questions")
        )
        return AskUserIntent(questions=items)
    if "question" not in values or "kind" not in values:
        raise ContractValidationError("ask_user requires questions or question+kind")
    kind = _parse_kind(values.get("kind"))
    text = _parse_question_text(values.get("question"))
    labels = _parse_option_labels(values.get("options"), kind)
    return AskUserIntent(
        questions=(AskUserIntentItem(question=text, kind=kind, option_texts=labels),)
    )


def build_ask_user_output(
    question: AskUserQuestion,
    answers: Sequence[UserInputAnswer],
) -> dict[str, Any]:
    """The ToolResult output committed when the user answers."""

    entries: list[dict[str, Any]] = []
    for answer in answers:
        entry: dict[str, Any] = {"question_id": answer.question_id, "kind": answer.kind.value}
        if answer.option_id is not None:
            entry["option_id"] = answer.option_id
        if answer.option_ids:
            entry["option_ids"] = list(answer.option_ids)
        if answer.text is not None:
            entry["text"] = answer.text
        entries.append(entry)
    output: dict[str, Any] = {"answers": entries}
    if len(question.questions) == 1 and answers:
        first = answers[0]
        output["kind"] = first.kind.value
        if first.option_id is not None:
            output["option_id"] = first.option_id
        if first.option_ids:
            output["option_ids"] = list(first.option_ids)
        if first.text is not None:
            output["text"] = first.text
    return output


__all__ = [
    "ASK_USER_ACTION_ID",
    "ASK_USER_CAPABILITY_ID",
    "ASK_USER_CAPABILITY_VERSION",
    "ASK_USER_DEFINITION",
    "ASK_USER_PERMISSION",
    "AskUserIntent",
    "AskUserIntentItem",
    "ask_user_definition",
    "build_ask_user_output",
    "parse_ask_user_intent",
]
