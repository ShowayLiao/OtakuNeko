"""Run Journal 提交契约。

Runtime 是唯一 Journal 写入协调者。一个 ``JournalCommit`` 表达一次原子事实
提交：RunState CAS、durable event append、InvocationIntent/Result。Batch01
只固化形状与不变量；真正的事务实现属于 Batch04，InMemory 实现不得被声称为
跨进程恢复。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from harness_core.state.checkpoint import RunCheckpoint

from .approval import ApprovalRequest, ApprovalStatus
from .codec import (
    CURRENT_SCHEMA_VERSION,
    ContractError,
    ContractValidationError,
    check_payload_limit,
    digest_json,
    freeze_json_object,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_sequence,
    require_supported_version,
    to_jsonable,
)
from .events import EventDurability, EventEnvelope, EventType
from .execution import (
    TERMINAL_RUN_STATUSES,
    RunResult,
    RunState,
    RunStatus,
    StepRecord,
)
from .interaction import AskUserQuestion, QuestionStatus, UserInputCommandReceipt
from .models import FinalAnswer
from .reasoning import ProviderContinuation
from .tools import ToolInvocation, ToolResult


class JournalError(ContractError):
    """Journal 提交被拒绝（非 CAS 冲突）。"""


class JournalConflict(JournalError):
    """RunState 版本与 ``expected_state_version`` 不一致。"""

    def __init__(
        self,
        *,
        run_id: str,
        expected_state_version: int,
        current_state_version: int,
    ) -> None:
        self.run_id = run_id
        self.expected_state_version = expected_state_version
        self.current_state_version = current_state_version
        super().__init__(
            f"run {run_id!r} state_version conflict: expected {expected_state_version}, "
            f"current {current_state_version}"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class LoopFactRecord:
    """Private replayable Loop fact; ``fact_sequence=0`` is an accept request."""

    run_id: str
    fact_id: str
    fact_type: str
    payload: Mapping[str, Any]
    fact_sequence: int = 0
    fact_digest: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.run_id, "run_id")
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.fact_type, "fact_type")
        require_int(self.fact_sequence, "fact_sequence", minimum=0)
        payload = freeze_json_object(
            require_mapping(self.payload, "payload"), label="loop fact payload"
        )
        check_payload_limit(payload, limit=512 * 1024, label="loop fact payload")
        digest = digest_json({"fact_type": self.fact_type, "payload": to_jsonable(payload)})
        if self.fact_digest is not None and self.fact_digest != digest:
            raise ContractValidationError("fact_digest does not match loop fact content")
        object.__setattr__(self, "payload", payload)
        object.__setattr__(self, "fact_digest", digest)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "fact_id": self.fact_id,
            "fact_type": self.fact_type,
            "fact_sequence": self.fact_sequence,
            "fact_digest": self.fact_digest,
            "payload": to_jsonable(self.payload),
        }

    @classmethod
    def from_dict(cls, data: Any) -> LoopFactRecord:
        values = require_mapping(data, "loop fact")
        reject_unknown_fields(
            values,
            {
                "schema_version",
                "run_id",
                "fact_id",
                "fact_type",
                "fact_sequence",
                "fact_digest",
                "payload",
            },
        )
        return cls(
            schema_version=values.get("schema_version", CURRENT_SCHEMA_VERSION),
            run_id=require_non_empty_str(values.get("run_id"), "run_id"),
            fact_id=require_non_empty_str(values.get("fact_id"), "fact_id"),
            fact_type=require_non_empty_str(values.get("fact_type"), "fact_type"),
            fact_sequence=values.get("fact_sequence", 0),
            fact_digest=values.get("fact_digest"),
            payload=require_mapping(values.get("payload"), "payload"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderContinuationRecord:
    """与某个已提交 MODEL_COMPLETED 事件绑定的 provider 私有续接状态。

    只允许与同一原子提交内的模型完成事件一起落库；不进入 RunState、
    Checkpoint、公共事件或 transcript。
    """

    run_id: str
    model_call_id: str
    continuation: ProviderContinuation
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.run_id, "run_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        if not isinstance(self.continuation, ProviderContinuation):
            raise ContractValidationError("continuation must be a ProviderContinuation")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "model_call_id": self.model_call_id,
            "continuation": self.continuation.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ProviderContinuationRecord:
        reject_unknown_fields(data, {"schema_version", "run_id", "model_call_id", "continuation"})
        values = require_mapping(data, "provider continuation record")
        return cls(
            schema_version=values.get("schema_version", CURRENT_SCHEMA_VERSION),
            run_id=require_non_empty_str(values.get("run_id"), "run_id"),
            model_call_id=require_non_empty_str(values.get("model_call_id"), "model_call_id"),
            continuation=ProviderContinuation.from_dict(
                require_mapping(values.get("continuation"), "continuation")
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class JournalCommit:
    run_id: str
    expected_state_version: int
    new_state: RunState
    events: tuple[EventEnvelope, ...] = ()
    steps: tuple[StepRecord, ...] = ()
    invocation_intents: tuple[ToolInvocation, ...] = ()
    invocation_results: tuple[ToolResult, ...] = ()
    checkpoint: RunCheckpoint | None = None
    run_result: RunResult | None = None
    final_answer: FinalAnswer | None = None
    approval_request: ApprovalRequest | None = None
    question: AskUserQuestion | None = None
    user_input_receipt: UserInputCommandReceipt | None = None
    provider_continuation: ProviderContinuationRecord | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.run_id, "run_id")
        require_int(self.expected_state_version, "expected_state_version", minimum=0)
        if not isinstance(self.new_state, RunState):
            raise ContractValidationError("new_state must be a RunState")
        if self.new_state.run_id != self.run_id:
            raise ContractValidationError("new_state.run_id must match commit.run_id")
        if self.new_state.state_version != self.expected_state_version + 1:
            raise ContractValidationError(
                "new_state.state_version must be expected_state_version + 1"
            )
        if self.checkpoint is not None:
            if not isinstance(self.checkpoint, RunCheckpoint):
                raise ContractValidationError("checkpoint must be a RunCheckpoint")
            if self.checkpoint.run_id != self.run_id:
                raise ContractValidationError("checkpoint.run_id must match commit.run_id")
            if self.checkpoint.state_version != self.new_state.state_version:
                raise ContractValidationError("checkpoint.state_version must match new_state")
            if self.checkpoint.last_durable_sequence != self.new_state.last_durable_sequence:
                raise ContractValidationError(
                    "checkpoint.last_durable_sequence must match new_state"
                )
            if self.checkpoint.pending_invocation_ref != self.new_state.pending_invocation_ref:
                raise ContractValidationError(
                    "checkpoint.pending_invocation_ref must match new_state"
                )
            if self.checkpoint.pending_approval_ref != self.new_state.pending_approval_ref:
                raise ContractValidationError(
                    "checkpoint.pending_approval_ref must match new_state"
                )
            if self.checkpoint.pending_child_intent_ref != self.new_state.pending_child_intent_ref:
                raise ContractValidationError(
                    "checkpoint.pending_child_intent_ref must match new_state"
                )
            if self.checkpoint.policy_version != self.new_state.policy_version:
                raise ContractValidationError("checkpoint policy_version must match new_state")
            if self.checkpoint.deadline != self.new_state.deadline:
                raise ContractValidationError("checkpoint deadline must match new_state")
            self.checkpoint.verify_integrity()
        events = tuple(require_sequence(self.events, "events"))
        if not all(isinstance(event, EventEnvelope) for event in events):
            raise ContractValidationError("events must contain EventEnvelope")
        event_ids: set[str] = set()
        last_sequence = 0
        for event in events:
            if event.run_id != self.run_id:
                raise ContractValidationError("event.run_id must match commit.run_id")
            if event.durability is not EventDurability.DURABLE_FACT:
                raise ContractValidationError("journal commits accept durable events only")
            if event.event_id in event_ids:
                raise ContractValidationError(f"duplicate event_id in commit: {event.event_id}")
            event_ids.add(event.event_id)
            assert event.sequence is not None
            if event.sequence <= last_sequence:
                raise ContractValidationError("durable event sequences must be strictly increasing")
            last_sequence = event.sequence
        object.__setattr__(self, "events", events)
        if events and self.new_state.last_durable_sequence != last_sequence:
            raise ContractValidationError(
                "new_state.last_durable_sequence must equal the last durable event sequence"
            )
        if self.provider_continuation is not None:
            record = self.provider_continuation
            if not isinstance(record, ProviderContinuationRecord):
                raise ContractValidationError(
                    "provider_continuation must be a ProviderContinuationRecord"
                )
            if record.run_id != self.run_id:
                raise ContractValidationError(
                    "provider_continuation.run_id must match commit.run_id"
                )
            paired = any(
                event.event_type == EventType.MODEL_COMPLETED
                and event.payload.get("model_call_id") == record.model_call_id
                for event in events
            )
            if not paired:
                raise ContractValidationError(
                    "provider_continuation must pair with a model_completed event "
                    "in the same commit"
                )
        steps = tuple(require_sequence(self.steps, "steps"))
        if not all(isinstance(step, StepRecord) for step in steps):
            raise ContractValidationError("steps must contain StepRecord")
        step_ids: set[str] = set()
        for step in steps:
            if step.run_id != self.run_id:
                raise ContractValidationError("step.run_id must match commit.run_id")
            if step.step_id in step_ids:
                raise ContractValidationError(f"duplicate step_id in commit: {step.step_id}")
            step_ids.add(step.step_id)
        object.__setattr__(self, "steps", steps)
        if self.run_result is not None:
            if not isinstance(self.run_result, RunResult):
                raise ContractValidationError("run_result must be a RunResult")
            if self.run_result.run_id != self.run_id:
                raise ContractValidationError("run_result.run_id must match commit.run_id")
            if (
                self.new_state.status not in TERMINAL_RUN_STATUSES
                or self.run_result.status is not self.new_state.status
            ):
                raise ContractValidationError("run_result must match a terminal new_state")
        elif self.new_state.status in TERMINAL_RUN_STATUSES:
            raise ContractValidationError("terminal new_state requires a matching RunResult")
        if self.final_answer is not None:
            if not isinstance(self.final_answer, FinalAnswer):
                raise ContractValidationError("final_answer must be a FinalAnswer")
            if self.new_state.status is not RunStatus.SUCCEEDED or self.run_result is None:
                raise ContractValidationError("final_answer requires a successful run_result")
        intents = tuple(require_sequence(self.invocation_intents, "invocation_intents"))
        if not all(isinstance(intent, ToolInvocation) for intent in intents):
            raise ContractValidationError("invocation_intents must contain ToolInvocation")
        intent_ids: set[str] = set()
        for intent in intents:
            if intent.run_id != self.run_id:
                raise ContractValidationError("invocation intent run_id must match commit.run_id")
            if intent.invocation_id in intent_ids:
                raise ContractValidationError(
                    f"duplicate invocation_id in commit: {intent.invocation_id}"
                )
            intent_ids.add(intent.invocation_id)
        object.__setattr__(self, "invocation_intents", intents)
        approval = self.approval_request
        if self.new_state.status is RunStatus.WAITING_APPROVAL:
            if (
                not isinstance(approval, ApprovalRequest)
                or approval.status is not ApprovalStatus.PENDING
                or self.new_state.pending_approval_ref != approval.approval_id
                or self.new_state.pending_invocation_ref != approval.invocation_id
            ):
                raise ContractValidationError(
                    "waiting_approval requires matching pending approval and invocation refs"
                )
            if approval.invocation_id not in intent_ids:
                raise ContractValidationError(
                    "approval request must be committed with its invocation intent"
                )
        elif approval is not None and not isinstance(approval, ApprovalRequest):
            raise ContractValidationError("approval_request must be an ApprovalRequest")
        if (
            approval is not None
            and approval.status is ApprovalStatus.PENDING
            and self.new_state.status is not RunStatus.WAITING_APPROVAL
        ):
            raise ContractValidationError("pending ApprovalRequest requires waiting_approval state")
        if approval is not None and approval.run_id != self.run_id:
            raise ContractValidationError("approval_request.run_id must match commit.run_id")
        question = self.question
        receipt = self.user_input_receipt
        if question is not None:
            if not isinstance(question, AskUserQuestion):
                raise ContractValidationError("question must be an AskUserQuestion")
            if question.run_id != self.run_id:
                raise ContractValidationError("question.run_id must match commit.run_id")
            if question.status is QuestionStatus.PENDING:
                if (
                    self.new_state.status is not RunStatus.WAITING_INPUT
                    or self.new_state.pending_question_ref != question.question_id
                    or self.new_state.pending_invocation_ref != question.invocation_id
                ):
                    raise ContractValidationError(
                        "waiting_input requires matching pending question and invocation refs"
                    )
                if question.invocation_id not in intent_ids:
                    raise ContractValidationError(
                        "question request must be committed with its invocation intent"
                    )
            elif self.new_state.status is RunStatus.WAITING_INPUT:
                raise ContractValidationError("waiting_input requires a pending question commit")
            elif question.status in {QuestionStatus.CANCELLED, QuestionStatus.EXPIRED}:
                if self.new_state.status not in TERMINAL_RUN_STATUSES:
                    raise ContractValidationError("resolved question requires a terminal run state")
            if receipt is not None:
                if not isinstance(receipt, UserInputCommandReceipt):
                    raise ContractValidationError(
                        "user_input_receipt must be a UserInputCommandReceipt"
                    )
                if receipt.run_id != self.run_id:
                    raise ContractValidationError(
                        "user_input_receipt.run_id must match commit.run_id"
                    )
                if receipt.question_id != question.question_id:
                    raise ContractValidationError(
                        "user_input_receipt.question_id must match the question"
                    )
                if (
                    question.status is not QuestionStatus.ANSWERED
                    or receipt.command_id != question.command_id
                ):
                    raise ContractValidationError(
                        "user_input_receipt must match an answered question"
                    )
            elif question.status is QuestionStatus.ANSWERED:
                raise ContractValidationError("answered question requires a command receipt")
        elif receipt is not None:
            raise ContractValidationError("user_input_receipt requires its question")
        results = tuple(require_sequence(self.invocation_results, "invocation_results"))
        if not all(isinstance(result, ToolResult) for result in results):
            raise ContractValidationError("invocation_results must contain ToolResult")
        result_ids: set[str] = set()
        for result in results:
            if result.invocation_id in result_ids:
                raise ContractValidationError(
                    f"duplicate invocation result in commit: {result.invocation_id}"
                )
            result_ids.add(result.invocation_id)
        object.__setattr__(self, "invocation_results", results)
        if (
            self.question is not None
            and self.question.status is QuestionStatus.ANSWERED
            and self.question.invocation_id not in result_ids
        ):
            raise ContractValidationError(
                "answered question must be committed with its invocation result"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "expected_state_version": self.expected_state_version,
            "new_state": self.new_state.to_dict(),
            "events": [event.to_dict() for event in self.events],
            "steps": [step.to_dict() for step in self.steps],
            "invocation_intents": [intent.to_dict() for intent in self.invocation_intents],
            "invocation_results": [result.to_dict() for result in self.invocation_results],
            "checkpoint": None if self.checkpoint is None else self.checkpoint.to_dict(),
            "run_result": None if self.run_result is None else self.run_result.to_dict(),
            "final_answer": None if self.final_answer is None else self.final_answer.to_dict(),
            "approval_request": None
            if self.approval_request is None
            else self.approval_request.to_dict(),
            "question": None if self.question is None else self.question.to_dict(),
            "user_input_receipt": None
            if self.user_input_receipt is None
            else self.user_input_receipt.to_dict(),
            "provider_continuation": None
            if self.provider_continuation is None
            else self.provider_continuation.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> JournalCommit:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "run_id",
                "expected_state_version",
                "new_state",
                "events",
                "steps",
                "invocation_intents",
                "invocation_results",
                "checkpoint",
                "run_result",
                "final_answer",
                "approval_request",
                "question",
                "user_input_receipt",
                "provider_continuation",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            run_id=data.get("run_id"),
            expected_state_version=data.get("expected_state_version"),
            new_state=RunState.from_dict(require_mapping(data.get("new_state"), "new_state")),
            events=tuple(
                EventEnvelope.from_dict(require_mapping(item, "event"))
                for item in require_sequence(data.get("events", []), "events")
            ),
            steps=tuple(
                StepRecord.from_dict(require_mapping(item, "step"))
                for item in require_sequence(data.get("steps", []), "steps")
            ),
            invocation_intents=tuple(
                ToolInvocation.from_dict(require_mapping(item, "invocation intent"))
                for item in require_sequence(
                    data.get("invocation_intents", []), "invocation_intents"
                )
            ),
            invocation_results=tuple(
                ToolResult.from_dict(require_mapping(item, "invocation result"))
                for item in require_sequence(
                    data.get("invocation_results", []), "invocation_results"
                )
            ),
            checkpoint=(
                None
                if data.get("checkpoint") is None
                else RunCheckpoint.from_dict(require_mapping(data.get("checkpoint"), "checkpoint"))
            ),
            run_result=(
                None
                if data.get("run_result") is None
                else RunResult.from_dict(require_mapping(data.get("run_result"), "run_result"))
            ),
            final_answer=(
                None
                if data.get("final_answer") is None
                else FinalAnswer.from_dict(
                    require_mapping(data.get("final_answer"), "final_answer")
                )
            ),
            approval_request=(
                None
                if data.get("approval_request") is None
                else ApprovalRequest.from_dict(
                    require_mapping(data.get("approval_request"), "approval_request")
                )
            ),
            provider_continuation=(
                None
                if data.get("provider_continuation") is None
                else ProviderContinuationRecord.from_dict(
                    require_mapping(data.get("provider_continuation"), "provider_continuation")
                )
            ),
            question=(
                None
                if data.get("question") is None
                else AskUserQuestion.from_dict(require_mapping(data.get("question"), "question"))
            ),
            user_input_receipt=(
                None
                if data.get("user_input_receipt") is None
                else UserInputCommandReceipt.from_dict(
                    require_mapping(data.get("user_input_receipt"), "user_input_receipt")
                )
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class CommitResult:
    run_id: str
    state_version: int
    last_durable_sequence: int
    events_accepted: int
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.run_id, "run_id")
        require_int(self.state_version, "state_version", minimum=1)
        require_int(self.last_durable_sequence, "last_durable_sequence", minimum=0)
        require_int(self.events_accepted, "events_accepted", minimum=0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "state_version": self.state_version,
            "last_durable_sequence": self.last_durable_sequence,
            "events_accepted": self.events_accepted,
        }

    @classmethod
    def from_dict(cls, data: Any) -> CommitResult:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "run_id",
                "state_version",
                "last_durable_sequence",
                "events_accepted",
            },
        )
        return cls(**dict(data))
