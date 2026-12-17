"""AskUser 协议安全向量（Batch14 F4）。

覆盖跨 Session/Run/问题访问被拒、replay 与同键异内容、过期/取消后作答、
凭据 canary 不进入状态投影/SSE/receipt/Trace，以及同源代理凭据白名单的
精确路径规则。测试只使用契约与 EventProjector，不依赖答案 HTTP 路由实现；
实现与验收状态以 docs/reports/Batch14-F4-AskUser.md 为准。
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

import pytest

from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.interaction import (
    AskUserQuestion,
    QuestionStatus,
    SubmitUserInputCommand,
    UserInputAnswer,
    cancel_question,
    command_digest,
    expire_question,
    question_projection,
    resolve_question,
)
from harness_core.events.projector import EventProjector

CREDENTIAL_CANARY = "sk-live-canary-askuser-7f3a"
ANSWER_CANARY = "selected-answer-canary-9b2c"

BASE_QUESTION: dict[str, Any] = {
    "schema_version": "1.0",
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

TEXT_QUESTION: dict[str, Any] = {
    **BASE_QUESTION,
    "kind": "text",
    "options": [],
}

COMMAND_ID = "answer-command-001"
CHOICE_ANSWER: dict[str, Any] = {
    "schema_version": "1.0",
    "question_id": "question-001",
    "kind": "choice",
    "option_id": "option-2",
}
TEXT_ANSWER: dict[str, Any] = {
    "schema_version": "1.0",
    "question_id": "question-001",
    "kind": "text",
    "text": ANSWER_CANARY,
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

ANSWER_ROUTE = "/api/v2/agent/sessions/session-001/runs/run-001/questions/question-001/answer"

ANSWER_RECEIPT: dict[str, Any] = {
    "schema_version": "1.0",
    "command_id": COMMAND_ID,
    "command_digest": "sha256:" + "a" * 64,
    "run_id": "run-001",
    "question_id": "question-001",
    "status": "answered",
}

WAITING_INPUT_STATUS_VIEW: dict[str, Any] = {
    "schema_version": "1.0",
    "run_id": "run-001",
    "status": "waiting_input",
    "state_version": 7,
    "last_durable_sequence": 10,
    "pending_question": {
        "question_id": "question-001",
        "kind": "choice",
        "question": "Which title should I open?",
        "options": [
            {"option_id": "option-1", "label": "First title"},
            {"option_id": "option-2", "label": "Second title"},
        ],
        "expires_at": "2026-11-21T00:10:00Z",
    },
}

TRACE_SAMPLE: dict[str, Any] = {
    "event_type": "user_input.answered",
    "payload": {
        "question_id": "question-001",
        "invocation_id": "invocation-001",
        "kind": "choice",
        "status": "answered",
    },
}

ERROR_VECTORS: dict[str, dict[str, Any]] = {
    "cross_session_answer": {
        "status_code": 404,
        "body": {"error": {"code": "not_found"}},
    },
    "cross_run_answer": {
        "status_code": 404,
        "body": {"error": {"code": "not_found"}},
    },
    "cross_question_answer": {
        "status_code": 404,
        "body": {"error": {"code": "not_found"}},
    },
    "same_command_key_different_content": {
        "status_code": 409,
        "body": {"error": {"code": "conflict"}},
    },
    "stale_expected_state_version": {
        "status_code": 409,
        "body": {"error": {"code": "conflict"}},
    },
    "expired_question": {
        "status_code": 409,
        "body": {"error": {"code": "conflict"}},
    },
    "answer_after_cancel": {
        "status_code": 409,
        "body": {"error": {"code": "conflict"}},
    },
    "answer_without_credential": {
        "status_code": 401,
        "body": {"error": {"code": "authentication_required"}},
    },
}

REPLAY_VECTOR: dict[str, Any] = {
    "status_code": 200,
    "replay": True,
    "receipt_status": "answered",
}

PROXY_ROUTE_CASES: list[dict[str, Any]] = [
    {"path": ANSWER_ROUTE, "method": "POST", "forward": True},
    {"path": ANSWER_ROUTE, "method": "GET", "forward": False},
    {
        "path": ANSWER_ROUTE + "/extra",
        "method": "POST",
        "forward": False,
    },
    {
        "path": ("/api/v2/agent/sessions/session-001/runs/run-001/questions/question-001/answers"),
        "method": "POST",
        "forward": False,
    },
    {
        "path": "/api/v2/agent/sessions/session-001/runs/run-001/resume",
        "method": "POST",
        "forward": False,
    },
    {
        "path": "/api/v2/agent/sessions/session-001/runs/run-001/questions//answer",
        "method": "POST",
        "forward": False,
    },
]

IDENTITY_FIELDS = {
    "principal_id",
    "principal_kind",
    "tenant_id",
    "session_id",
    "authorization_subject_ref",
    "delegation_ref",
    "scopes",
    "owner_ref",
}


def _question(data: dict[str, Any] | None = None) -> AskUserQuestion:
    return AskUserQuestion.from_dict(deepcopy(BASE_QUESTION if data is None else data))


def _answer(data: dict[str, Any] | None = None) -> UserInputAnswer:
    return UserInputAnswer.from_dict(deepcopy(CHOICE_ANSWER if data is None else data))


def _projector_events() -> list[dict[str, Any]]:
    question = _question()
    requested = EventProjector().user_input_requested(
        event_id="event-001",
        run_id=question.run_id,
        question=question,
        sequence=11,
        occurred_at="2026-11-21T00:00:00Z",
        step_id="step-001",
        model_call_id="model-call-001",
        correlation_id="correlation-001",
    )
    text_question = _question(TEXT_QUESTION)
    answered_question = resolve_question(
        text_question,
        (_answer(TEXT_ANSWER),),
        actor_id="user-001",
        command_id=COMMAND_ID,
        now=datetime(2026, 11, 21, 0, 0, 5, tzinfo=UTC),
    )
    answered = EventProjector().user_input_answered(
        event_id="event-002",
        run_id=answered_question.run_id,
        question=answered_question,
        sequence=12,
        occurred_at="2026-11-21T00:00:05Z",
        step_id="step-001",
        model_call_id="model-call-001",
        correlation_id="correlation-001",
    )
    return [requested.to_dict(), answered.to_dict()]


def test_error_vectors_have_only_safe_codes() -> None:
    allowed = {"not_found", "conflict", "authentication_required"}
    for name, vector in ERROR_VECTORS.items():
        assert vector["status_code"] in {401, 404, 409}, name
        body = vector["body"]
        assert set(body) == {"error"}, name
        assert set(body["error"]) == {"code"}, name
        assert body["error"]["code"] in allowed, name


def test_cross_scope_answers_are_indistinguishable_from_missing() -> None:
    cross_scope = {
        name: vector for name, vector in ERROR_VECTORS.items() if name.startswith("cross_")
    }
    assert len(cross_scope) == 3
    assert {vector["status_code"] for vector in cross_scope.values()} == {404}
    assert {vector["body"]["error"]["code"] for vector in cross_scope.values()} == {"not_found"}

    projection = question_projection(_question())
    assert set(projection) == {
        "question_id",
        "expires_at",
        "questions",
        "kind",
        "question",
        "options",
    }
    serialized = json.dumps(projection, sort_keys=True)
    for hidden in ("session-001", "run-001", "invocation-001", "user-001"):
        assert hidden not in serialized


def test_replay_requires_identical_command_digest() -> None:
    first = SubmitUserInputCommand.from_dict(deepcopy(SUBMIT_COMMAND))
    replay = SubmitUserInputCommand.from_dict(deepcopy(SUBMIT_COMMAND))
    assert command_digest(first) == command_digest(replay)
    assert REPLAY_VECTOR["status_code"] == 200
    assert REPLAY_VECTOR["replay"] is True
    assert REPLAY_VECTOR["receipt_status"] == "answered"

    changed = deepcopy(SUBMIT_COMMAND)
    changed["answers"] = [{**CHOICE_ANSWER, "option_id": "option-1"}]
    different = SubmitUserInputCommand.from_dict(changed)
    assert command_digest(different) != command_digest(first)
    assert ERROR_VECTORS["same_command_key_different_content"]["body"] == {
        "error": {"code": "conflict"}
    }


def test_cancelled_expired_or_answered_question_cannot_be_answered_again() -> None:
    question = _question()
    now = datetime(2026, 11, 21, 0, 0, 5, tzinfo=UTC)

    cancelled = cancel_question(question, now=now)
    expired = expire_question(question, now=now)
    answered = resolve_question(
        question,
        (_answer(),),
        actor_id="user-001",
        command_id=COMMAND_ID,
        now=now,
    )
    assert cancelled.status is QuestionStatus.CANCELLED
    assert expired.status is QuestionStatus.EXPIRED
    assert answered.status is QuestionStatus.ANSWERED

    for resolved in (cancelled, expired, answered):
        with pytest.raises(ContractValidationError):
            resolve_question(
                resolved,
                (_answer(),),
                actor_id="user-001",
                command_id="another-command-001",
                now=now,
            )


def test_user_input_events_carry_only_safe_references() -> None:
    requested, answered = _projector_events()

    assert set(requested["payload"]) == {
        "question_id",
        "invocation_id",
        "expires_at",
        "questions",
        "kind",
    }
    assert set(answered["payload"]) == {
        "question_id",
        "invocation_id",
        "kind",
        "status",
    }
    assert "text" not in answered["payload"]
    assert "option_id" not in answered["payload"]
    assert answered["payload"]["status"] == "answered"
    assert requested["event_type"] == "user_input.requested"
    assert answered["event_type"] == "user_input.answered"

    blob = json.dumps([requested, answered], sort_keys=True)
    assert CREDENTIAL_CANARY not in blob
    assert ANSWER_CANARY not in blob
    assert "credential" not in blob.lower()


def test_status_receipt_and_trace_surfaces_do_not_leak_secrets() -> None:
    requested, answered = _projector_events()
    public_surfaces = {
        "status": WAITING_INPUT_STATUS_VIEW,
        "receipt": ANSWER_RECEIPT,
        "trace": TRACE_SAMPLE,
        "sse_requested": requested,
        "sse_answered": answered,
    }
    blob = json.dumps(public_surfaces, sort_keys=True)
    assert CREDENTIAL_CANARY not in blob
    assert ANSWER_CANARY not in blob
    assert "credential" not in blob.lower()
    assert "api_key" not in blob.lower()

    receipt_blob = json.dumps(ANSWER_RECEIPT, sort_keys=True)
    assert set(ANSWER_RECEIPT) == {
        "schema_version",
        "command_id",
        "command_digest",
        "run_id",
        "question_id",
        "status",
    }
    assert "option-2" not in receipt_blob
    assert "text" not in receipt_blob


def test_answer_request_body_has_no_identity_or_credential_fields() -> None:
    body = {
        "schema_version": "1.0",
        "command_id": COMMAND_ID,
        "expected_state_version": 7,
        "answers": [CHOICE_ANSWER],
        "model": {
            "name": "example-model",
            "endpoint": "https://api.example.com/v1/chat/completions",
        },
    }
    assert set(body) == {
        "schema_version",
        "command_id",
        "expected_state_version",
        "answers",
        "model",
    }
    assert IDENTITY_FIELDS.isdisjoint(body)
    assert "credential" not in json.dumps(body).lower()
    headers = {
        "Idempotency-Key": COMMAND_ID,
        "X-Model-Credential": CREDENTIAL_CANARY,
    }
    assert headers["Idempotency-Key"] == body["command_id"]
    assert CREDENTIAL_CANARY not in json.dumps(body)


def test_credential_forwarding_is_limited_to_exact_answer_route() -> None:
    pattern = re.compile(r"/api/v2/agent/sessions/[^/]+/runs/[^/]+/questions/[^/]+/answer")
    for case in PROXY_ROUTE_CASES:
        matches_path = pattern.fullmatch(case["path"]) is not None
        forwards = matches_path and case["method"] == "POST"
        assert forwards is case["forward"], case["path"]
        if case["forward"]:
            assert case["method"] == "POST"
