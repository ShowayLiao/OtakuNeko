"""AskUser 协议的纯数据/契约 fixture 测试（Batch14 F4 / Interaction v1.2）。

这些 fixture 固定前端协议文档（docs/compatibility/frontend-protocol.md §3.1）
与 CONTRACTS.md §1.7 的 JSON 形状和字段边界；它们不发起 HTTP 请求，也不证明
答案路由已实现。实现与验收状态以 docs/reports/ 下的交互协议报告为准。
"""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from harness_core.contracts.codec import ContractValidationError, parse_utc
from harness_core.contracts.interaction import (
    INTERACTION_SCHEMA_VERSION,
    AskUserOption,
    AskUserQuestion,
    AskUserQuestionItem,
    QuestionKind,
    QuestionStatus,
    SubmitUserInputCommand,
    UserInputAnswer,
    UserInputCommandReceipt,
    command_digest,
    question_projection,
)

LEGACY_SCHEMA_VERSION = "1.0"

# Legacy (schema 1.0/1.1) single-question payload kept for compatibility tests.
BASE_QUESTION: dict[str, Any] = {
    "schema_version": LEGACY_SCHEMA_VERSION,
    "question_id": "question-001",
    "run_id": "run-001",
    "invocation_id": "invocation-001",
    "principal_id": "user-001",
    "principal_kind": "user",
    "tenant_id": "tenant-001",
    "session_id": "session-001",
    "run_kind": "conversation",
    "authorization_subject_ref": "user-001",
    "question": "Which title should I open?",
    "kind": "choice",
    "options": [
        {"schema_version": "1.0", "option_id": "option-1", "label": "First title"},
        {"schema_version": "1.0", "option_id": "option-2", "label": "Second title"},
    ],
    "requested_at": "2026-11-21T00:00:00Z",
    "expires_at": "2026-11-21T00:10:00Z",
    "status": "pending",
}

BASE_QUESTION_V12: dict[str, Any] = {
    "schema_version": INTERACTION_SCHEMA_VERSION,
    "question_id": "question-001",
    "run_id": "run-001",
    "invocation_id": "invocation-001",
    "principal_id": "user-001",
    "principal_kind": "user",
    "tenant_id": "tenant-001",
    "session_id": "session-001",
    "run_kind": "conversation",
    "authorization_subject_ref": "user-001",
    "questions": [
        {
            "question_id": "question-001",
            "question": "Which title should I open?",
            "kind": "choice",
            "options": [
                {"option_id": "option-1", "label": "First title"},
                {"option_id": "option-2", "label": "Second title"},
            ],
            "required": True,
            "allow_custom": False,
        }
    ],
    "requested_at": "2026-11-21T00:00:00Z",
    "expires_at": "2026-11-21T00:10:00Z",
    "status": "pending",
}

MULTI_QUESTION: dict[str, Any] = {
    **deepcopy(BASE_QUESTION_V12),
    "question_id": "question-multi",
    "questions": [
        {
            "question_id": "question-multi-q1",
            "question": "Which titles should I open?",
            "kind": "multi_choice",
            "options": [
                {"option_id": "option-1", "label": "First title"},
                {"option_id": "option-2", "label": "Second title"},
                {"option_id": "option-3", "label": "Third title"},
            ],
            "required": True,
            "allow_custom": False,
        },
        {
            "question_id": "question-multi-q2",
            "question": "Anything else I should know?",
            "kind": "text",
            "required": False,
            "allow_custom": False,
        },
    ],
}

PENDING_QUESTION_PROJECTION: dict[str, Any] = {
    "question_id": "question-001",
    "expires_at": "2026-11-21T00:10:00Z",
    "questions": [
        {
            "question_id": "question-001",
            "question": "Which title should I open?",
            "kind": "choice",
            "options": [
                {"option_id": "option-1", "label": "First title"},
                {"option_id": "option-2", "label": "Second title"},
            ],
            "required": True,
            "allow_custom": False,
        }
    ],
    # Legacy single-question projection for older clients.
    "kind": "choice",
    "question": "Which title should I open?",
    "options": [
        {"option_id": "option-1", "label": "First title"},
        {"option_id": "option-2", "label": "Second title"},
    ],
}

WAITING_INPUT_STATUS_VIEW: dict[str, Any] = {
    "schema_version": "1.0",
    "run_id": "run-001",
    "status": "waiting_input",
    "state_version": 7,
    "last_durable_sequence": 10,
    "pending_question": PENDING_QUESTION_PROJECTION,
}

COMMAND_ID = "answer-command-001"
CHOICE_ANSWER: dict[str, Any] = {
    "schema_version": INTERACTION_SCHEMA_VERSION,
    "question_id": "question-001",
    "kind": "choice",
    "option_id": "option-2",
}
CUSTOM_CHOICE_ANSWER: dict[str, Any] = {
    **CHOICE_ANSWER,
    "text": "Open the second title.",
}
MULTI_CHOICE_ANSWER: dict[str, Any] = {
    "schema_version": INTERACTION_SCHEMA_VERSION,
    "question_id": "question-multi-q1",
    "kind": "multi_choice",
    "option_ids": ["option-1", "option-3"],
}
TEXT_ANSWER: dict[str, Any] = {
    "schema_version": INTERACTION_SCHEMA_VERSION,
    "question_id": "question-001",
    "kind": "text",
    "text": "Open the first title.",
}

ANSWER_REQUEST: dict[str, Any] = {
    "schema_version": "1.0",
    "command_id": COMMAND_ID,
    "expected_state_version": 7,
    "answers": [CHOICE_ANSWER],
    "model": {
        "name": "example-model",
        "endpoint": "https://api.example.com/v1/chat/completions",
    },
}

LEGACY_ANSWER_REQUEST: dict[str, Any] = {
    "schema_version": "1.0",
    "command_id": COMMAND_ID,
    "expected_state_version": 7,
    "answer": CHOICE_ANSWER,
    "model": {
        "name": "example-model",
        "endpoint": "https://api.example.com/v1/chat/completions",
    },
}

ANSWER_HEADERS: dict[str, str] = {
    "Content-Type": "application/json",
    "Idempotency-Key": COMMAND_ID,
    "X-Model-Credential": "<browser-supplied-secret>",
}

ANSWER_RECEIPT: dict[str, Any] = {
    "schema_version": "1.0",
    "command_id": COMMAND_ID,
    "command_digest": "sha256:" + "a" * 64,
    "run_id": "run-001",
    "question_id": "question-001",
    "status": "answered",
}

ANSWER_RESPONSE: dict[str, Any] = {
    "schema_version": "1.0",
    "run_id": "run-001",
    "status": "recovering",
    "state_version": 8,
    "last_durable_sequence": 12,
    "receipt": ANSWER_RECEIPT,
}

COMMAND_ACTOR: dict[str, Any] = {
    "schema_version": "1.0",
    "principal_id": "user-001",
    "tenant_id": "tenant-001",
    "session_id": "session-001",
    "run_kind": "conversation",
    "principal_kind": "user",
    "authorization_subject_ref": "user-001",
}

SUBMIT_COMMAND: dict[str, Any] = {
    "schema_version": "1.0",
    "kind": "submit_user_input",
    "command_id": COMMAND_ID,
    "expected_state_version": 7,
    "actor": COMMAND_ACTOR,
    "run_id": "run-001",
    "question_id": "question-001",
    "answers": [CHOICE_ANSWER],
}

LEGACY_SUBMIT_COMMAND: dict[str, Any] = {
    **SUBMIT_COMMAND,
    "answer": CHOICE_ANSWER,
}
LEGACY_SUBMIT_COMMAND.pop("answers")

ANSWER_ROUTE = "/api/v2/agent/sessions/session-001/runs/run-001/questions/question-001/answer"

INVALID_ANSWER_PAYLOADS: list[dict[str, Any]] = [
    {"schema_version": "1.0", "question_id": "question-001", "kind": "choice"},
    {
        "schema_version": "1.0",
        "question_id": "question-001",
        "kind": "choice",
        "option_ids": ["option-1"],
    },
    {
        "schema_version": "1.0",
        "question_id": "question-001",
        "kind": "multi_choice",
        "option_ids": [],
    },
    {
        "schema_version": "1.0",
        "question_id": "question-001",
        "kind": "multi_choice",
        "option_ids": ["option-1", "option-1"],
    },
    {
        "schema_version": "1.0",
        "question_id": "question-001",
        "kind": "text",
        "option_id": "option-1",
    },
    {"schema_version": "1.0", "question_id": "question-001", "kind": "text", "text": "   "},
    {"schema_version": "1.0", "question_id": "question-001", "kind": "text", "text": "x" * 1001},
    {"schema_version": "1.0", "question_id": "question-001", "kind": "unknown"},
    {
        "schema_version": "1.0",
        "question_id": "question-001",
        "kind": "text",
        "text": "valid text",
        "unexpected": True,
    },
]


def _question_with(**overrides: Any) -> AskUserQuestion:
    values = deepcopy(BASE_QUESTION)
    values.update(overrides)
    return AskUserQuestion.from_dict(values)


def _six_options() -> list[dict[str, str]]:
    return [{"option_id": f"option-{index}", "label": f"Option {index}"} for index in range(1, 7)]


def test_waiting_input_projection_is_safe_and_minimal() -> None:
    question = AskUserQuestion.from_dict(BASE_QUESTION)

    assert question.status is QuestionStatus.PENDING
    projection = question_projection(question)
    assert projection == PENDING_QUESTION_PROJECTION
    assert WAITING_INPUT_STATUS_VIEW["status"] == "waiting_input"
    assert WAITING_INPUT_STATUS_VIEW["pending_question"] == PENDING_QUESTION_PROJECTION

    projection_keys = set(PENDING_QUESTION_PROJECTION)
    assert projection_keys == {
        "question_id",
        "expires_at",
        "questions",
        "kind",
        "question",
        "options",
    }
    item_keys = set(PENDING_QUESTION_PROJECTION["questions"][0])
    assert item_keys == {
        "question_id",
        "question",
        "kind",
        "options",
        "required",
        "allow_custom",
    }

    hidden = {
        "run_id",
        "invocation_id",
        "principal_id",
        "principal_kind",
        "tenant_id",
        "session_id",
        "authorization_subject_ref",
        "status",
        "answers",
        "answer",
    }
    serialized = json.dumps(WAITING_INPUT_STATUS_VIEW, sort_keys=True)
    assert projection_keys.isdisjoint(hidden)
    assert "user-001" not in serialized
    assert "authorization_subject_ref" not in serialized


def test_multi_question_projection_omits_legacy_single_question_fields() -> None:
    question = AskUserQuestion.from_dict(MULTI_QUESTION)
    projection = question_projection(question)

    assert set(projection) == {"question_id", "expires_at", "questions"}
    assert [item["kind"] for item in projection["questions"]] == ["multi_choice", "text"]
    assert projection["questions"][0]["required"] is True
    assert projection["questions"][1]["required"] is False
    assert projection["questions"][1]["options"] == []


def test_legacy_single_question_payload_is_normalized() -> None:
    question = AskUserQuestion.from_dict(BASE_QUESTION)

    assert question.schema_version == LEGACY_SCHEMA_VERSION
    assert len(question.questions) == 1
    assert question.questions[0].question_id == question.question_id
    assert question.questions[0].kind is QuestionKind.CHOICE
    assert question.question == "Which title should I open?"
    assert question.kind is QuestionKind.CHOICE
    assert len(question.options) == 2

    serialized = question.to_dict()
    assert "questions" in serialized and "answers" not in serialized
    assert "kind" not in serialized
    assert "question" not in serialized


def test_question_text_and_option_bounds_are_enforced() -> None:
    assert _question_with(question="q" * 1000).question == "q" * 1000
    with pytest.raises(ContractValidationError):
        _question_with(question="q" * 1001)

    assert len(_question_with(options=_six_options()).options) == 6
    with pytest.raises(ContractValidationError):
        _question_with(options=_six_options()[:1])
    with pytest.raises(ContractValidationError):
        _question_with(options=_six_options() + [{"option_id": "option-7"}])

    longest_label = _six_options()
    longest_label[0]["label"] = "L" * 120
    assert _question_with(options=longest_label).options[0].label == "L" * 120
    longest_label[0]["label"] = "L" * 121
    with pytest.raises(ContractValidationError):
        _question_with(options=longest_label)

    duplicate_label = _six_options()
    duplicate_label[1]["label"] = duplicate_label[0]["label"]
    with pytest.raises(ContractValidationError):
        _question_with(options=duplicate_label)
    duplicate_id = _six_options()
    duplicate_id[1]["option_id"] = duplicate_id[0]["option_id"]
    with pytest.raises(ContractValidationError):
        _question_with(options=duplicate_id)

    assert _question_with(kind="text", options=[]).options == ()
    with pytest.raises(ContractValidationError):
        _question_with(kind="text")

    with pytest.raises(ContractValidationError):
        _question_with(expires_at="2026-11-21T00:00:00Z")


def test_multi_question_items_are_bounded_and_unique() -> None:
    assert len(AskUserQuestion.from_dict(MULTI_QUESTION).questions) == 2

    duplicated = deepcopy(MULTI_QUESTION)
    duplicated["questions"][1]["question_id"] = duplicated["questions"][0]["question_id"]
    with pytest.raises(ContractValidationError):
        AskUserQuestion.from_dict(duplicated)

    too_many = deepcopy(BASE_QUESTION_V12)
    too_many["questions"] = [
        {**BASE_QUESTION_V12["questions"][0], "question_id": f"question-{index}"}
        for index in range(11)
    ]
    with pytest.raises(ContractValidationError):
        AskUserQuestion.from_dict(too_many)

    item = AskUserQuestionItem.from_dict(
        {
            "question_id": "question-1",
            "question": "Pick one",
            "kind": "choice",
            "options": _six_options()[:2],
        }
    )
    assert item.required is True
    assert item.allow_custom is False


def test_answered_question_requires_resolution_and_matching_answers() -> None:
    resolved = {
        "status": "answered",
        "answer": CHOICE_ANSWER,
        "resolved_at": "2026-11-21T00:00:05Z",
        "resolved_by": "user-001",
        "command_id": COMMAND_ID,
    }
    answered = _question_with(**resolved)
    assert answered.status is QuestionStatus.ANSWERED
    assert answered.answer_observation() == {"kind": "choice", "option_id": "option-2"}

    with pytest.raises(ContractValidationError):
        _question_with(**{**resolved, "answer": {**CHOICE_ANSWER, "option_id": "option-9"}})
    with pytest.raises(ContractValidationError):
        _question_with(status="answered", answer=CHOICE_ANSWER)


def test_multi_question_answers_require_required_items() -> None:
    answers = [MULTI_CHOICE_ANSWER, TEXT_ANSWER | {"question_id": "question-multi-q2"}]
    answered = AskUserQuestion.from_dict(
        {
            **deepcopy(MULTI_QUESTION),
            "status": "answered",
            "answers": answers,
            "resolved_at": "2026-11-21T00:00:05Z",
            "resolved_by": "user-001",
            "command_id": COMMAND_ID,
        }
    )
    assert answered.answer_observation() == {
        "answers": [
            {
                "schema_version": INTERACTION_SCHEMA_VERSION,
                "question_id": "question-multi-q1",
                "kind": "multi_choice",
                "option_ids": ["option-1", "option-3"],
            },
            {
                "schema_version": INTERACTION_SCHEMA_VERSION,
                "question_id": "question-multi-q2",
                "kind": "text",
                "text": "Open the first title.",
            },
        ]
    }

    with pytest.raises(ContractValidationError):
        AskUserQuestion.from_dict(
            {
                **deepcopy(MULTI_QUESTION),
                "status": "answered",
                "answers": [answers[1]],
                "resolved_at": "2026-11-21T00:00:05Z",
                "resolved_by": "user-001",
                "command_id": COMMAND_ID,
            }
        )


def test_choice_custom_text_requires_allow_custom() -> None:
    allowed = deepcopy(BASE_QUESTION_V12)
    allowed["questions"][0]["allow_custom"] = True
    answered = AskUserQuestion.from_dict(
        {
            **allowed,
            "status": "answered",
            "answers": [CUSTOM_CHOICE_ANSWER],
            "resolved_at": "2026-11-21T00:00:05Z",
            "resolved_by": "user-001",
            "command_id": COMMAND_ID,
        }
    )
    assert answered.answer_observation() == {
        "kind": "choice",
        "option_id": "option-2",
    }

    with pytest.raises(ContractValidationError):
        AskUserQuestion.from_dict(
            {
                **deepcopy(BASE_QUESTION_V12),
                "status": "answered",
                "answers": [CUSTOM_CHOICE_ANSWER],
                "resolved_at": "2026-11-21T00:00:05Z",
                "resolved_by": "user-001",
                "command_id": COMMAND_ID,
            }
        )


def test_choice_multi_and_text_answers_are_exclusive() -> None:
    choice = UserInputAnswer.from_dict(CHOICE_ANSWER)
    assert choice.kind is QuestionKind.CHOICE
    assert choice.option_id == "option-2"
    assert choice.to_dict() == CHOICE_ANSWER

    multi = UserInputAnswer.from_dict(MULTI_CHOICE_ANSWER)
    assert multi.selected_option_ids() == ("option-1", "option-3")
    assert multi.to_dict() == MULTI_CHOICE_ANSWER

    text = UserInputAnswer.from_dict(TEXT_ANSWER)
    assert text.kind is QuestionKind.TEXT
    assert text.text == TEXT_ANSWER["text"]
    assert text.to_dict() == TEXT_ANSWER

    custom = UserInputAnswer.from_dict(CUSTOM_CHOICE_ANSWER)
    assert custom.option_id == "option-2"
    assert custom.text == "Open the second title."


@pytest.mark.parametrize("payload", INVALID_ANSWER_PAYLOADS)
def test_invalid_answer_payloads_are_rejected(payload: dict[str, Any]) -> None:
    with pytest.raises((ContractValidationError, ValueError)):
        UserInputAnswer.from_dict(payload)


def test_answer_request_envelope_and_idempotency_key_match() -> None:
    assert set(ANSWER_REQUEST) == {
        "schema_version",
        "command_id",
        "expected_state_version",
        "answers",
        "model",
    }
    assert ANSWER_HEADERS["Idempotency-Key"] == ANSWER_REQUEST["command_id"]
    assert ANSWER_HEADERS["X-Model-Credential"]
    assert "credential" not in json.dumps(ANSWER_REQUEST).lower()

    command = SubmitUserInputCommand.from_dict(SUBMIT_COMMAND)
    assert command.command_id == ANSWER_REQUEST["command_id"]
    assert command.expected_state_version == ANSWER_REQUEST["expected_state_version"]
    assert len(command.answers) == 1
    assert command.to_dict()["kind"] == "submit_user_input"
    assert "answers" in command.to_dict()
    assert command.answer is not None and command.answer.option_id == "option-2"

    legacy = SubmitUserInputCommand.from_dict(LEGACY_SUBMIT_COMMAND)
    assert legacy.answers == command.answers
    assert "answer" not in legacy.to_dict()

    digest = command_digest(command)
    assert digest.startswith("sha256:")
    assert len(digest) == len("sha256:") + 64
    int(digest.split(":", 1)[1], 16)


def test_answer_receipt_and_run_status_response_are_safe() -> None:
    receipt = UserInputCommandReceipt.from_dict(ANSWER_RECEIPT)
    assert receipt.status is QuestionStatus.ANSWERED
    assert set(ANSWER_RECEIPT) == {
        "schema_version",
        "command_id",
        "command_digest",
        "run_id",
        "question_id",
        "status",
    }
    assert set(ANSWER_RESPONSE) == {
        "schema_version",
        "run_id",
        "status",
        "state_version",
        "last_durable_sequence",
        "receipt",
    }
    assert ANSWER_RESPONSE["status"] == "recovering"
    assert "pending_question" not in ANSWER_RESPONSE
    serialized = json.dumps(ANSWER_RESPONSE, sort_keys=True).lower()
    assert "credential" not in serialized
    assert "option-2" not in serialized


def test_question_ttl_matches_ten_minute_contract() -> None:
    question = AskUserQuestion.from_dict(BASE_QUESTION)
    lifetime = parse_utc(question.expires_at) - parse_utc(question.requested_at)
    assert lifetime == timedelta(minutes=10)


def test_answer_route_binds_session_run_and_question_path_segments() -> None:
    segments = ANSWER_ROUTE.strip("/").split("/")
    assert segments[:4] == ["api", "v2", "agent", "sessions"]
    assert segments[4] == "session-001"
    assert segments[5] == "runs" and segments[6] == "run-001"
    assert segments[7] == "questions" and segments[8] == "question-001"
    assert segments[9] == "answer"


def test_waiting_input_is_a_documented_run_status() -> None:
    documented = {
        "queued",
        "running",
        "waiting_approval",
        "waiting_input",
        "waiting_reconciliation",
        "interrupted",
        "recovering",
        "succeeded",
        "failed",
        "cancelled",
        "timed_out",
    }
    assert WAITING_INPUT_STATUS_VIEW["status"] in documented


def test_question_option_projection_rejects_unknown_fields() -> None:
    projection = AskUserOption.from_dict({"option_id": "option-1", "label": "First"})
    assert projection.to_dict()["option_id"] == "option-1"
    with pytest.raises(ContractValidationError):
        AskUserOption.from_dict({"option_id": "option-1", "label": "First", "extra": True})


def test_replace_keeps_answer_projection_consistent() -> None:
    answered = replace(
        AskUserQuestion.from_dict(BASE_QUESTION),
        status=QuestionStatus.ANSWERED,
        answers=(UserInputAnswer.from_dict(CHOICE_ANSWER),),
        resolved_at="2026-11-21T00:00:05Z",
        resolved_by="user-001",
        command_id=COMMAND_ID,
    )
    assert answered.answer_observation() == {"kind": "choice", "option_id": "option-2"}
    assert question_projection(answered)["question_id"] == answered.question_id
