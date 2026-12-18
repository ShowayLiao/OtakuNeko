"""Loop 的已接纳事实与纯转换入口。

Runtime 将已提交的执行事实交给 ``LoopEngine``；Loop 只做纯状态转换并返回
候选控制状态与下一步意图，不访问 Journal、模型、工具、时钟或 ID 生成器。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from harness_core.contracts.child_run import ChildRunIntent, ChildRunObservation
from harness_core.contracts.codec import require_int, require_non_empty_str
from harness_core.contracts.journal import LoopFactRecord
from harness_core.contracts.models import ModelDecision, ToolProposal
from harness_core.contracts.tools import ToolStatus
from harness_core.loop.intents import LoopIntent
from harness_core.loop.state import (
    CommittedToolResultRef,
    LoopState,
    LoopStateError,
    record_continuation,
    record_invocation_intent,
    record_model_call_started,
    record_model_completed,
    record_model_response,
    record_model_stream_failed,
    record_observation,
    record_rejected_observation,
    record_streamed_observation,
    record_streamed_proposal,
    record_streamed_reconciliation_required,
    record_streamed_rejection,
)
from harness_core.loop.strategy import LoopStrategy


@dataclass(frozen=True, slots=True, kw_only=True)
class RunStarted:
    """Run 已由 Runtime 提交启动事实。"""

    fact_id: str

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelResponseCommitted:
    """一次模型调用已成功完成，并携带归一化 Decision。"""

    fact_id: str
    model_call_id: str
    decision: ModelDecision

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        if not isinstance(self.decision, ModelDecision):
            raise ValueError("decision must be a ModelDecision")


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelCallStarted:
    fact_id: str
    model_call_id: str
    step_id: str | None = None

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        if self.step_id is not None:
            require_non_empty_str(self.step_id, "step_id")


@dataclass(frozen=True, slots=True, kw_only=True)
class StreamedToolProposalCommitted:
    fact_id: str
    model_call_id: str
    proposal_index: int
    proposal: ToolProposal

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_int(self.proposal_index, "proposal_index", minimum=0)
        if not isinstance(self.proposal, ToolProposal):
            raise ValueError("proposal must be a ToolProposal")


@dataclass(frozen=True, slots=True, kw_only=True)
class InvocationIntentCommitted:
    fact_id: str
    model_call_id: str
    proposal_index: int
    invocation_id: str
    requires_approval: bool = False

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_int(self.proposal_index, "proposal_index", minimum=0)
        require_non_empty_str(self.invocation_id, "invocation_id")
        if not isinstance(self.requires_approval, bool):
            raise ValueError("requires_approval must be a boolean")


@dataclass(frozen=True, slots=True, kw_only=True)
class InvocationReconciliationRequiredCommitted:
    fact_id: str
    model_call_id: str
    proposal_index: int
    invocation_id: str

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_int(self.proposal_index, "proposal_index", minimum=0)
        require_non_empty_str(self.invocation_id, "invocation_id")


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildRunIntentCommitted:
    """A trusted, durable parent-to-child association has been accepted."""

    fact_id: str
    intent: ChildRunIntent
    proposal_index: int | None = None

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        if not isinstance(self.intent, ChildRunIntent):
            raise ValueError("intent must be a ChildRunIntent")
        if self.proposal_index is not None:
            require_int(self.proposal_index, "proposal_index", minimum=0)


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildRunCompletedCommitted:
    """A child terminal result has become an untrusted parent Observation."""

    fact_id: str
    model_call_id: str
    proposal_index: int | None
    observation: ChildRunObservation

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        if self.proposal_index is not None:
            require_int(self.proposal_index, "proposal_index", minimum=0)
        if not isinstance(self.observation, ChildRunObservation):
            raise ValueError("observation must be a ChildRunObservation")


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelCompletedCommitted:
    fact_id: str
    model_call_id: str
    decision: ModelDecision

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        if not isinstance(self.decision, ModelDecision):
            raise ValueError("decision must be a ModelDecision")


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelStreamFailedCommitted:
    fact_id: str
    model_call_id: str
    error_code: str

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_non_empty_str(self.error_code, "error_code")


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextSummaryRequestedCommitted:
    fact_id: str
    summary_version: int
    source_version: str
    entry_refs: tuple[str, ...]

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_int(self.summary_version, "summary_version", minimum=1)
        require_non_empty_str(self.source_version, "source_version")
        refs = tuple(require_non_empty_str(ref, "entry_ref") for ref in self.entry_refs)
        if not refs or len(set(refs)) != len(refs):
            raise ValueError("context summary request requires unique original entry refs")
        object.__setattr__(self, "entry_refs", refs)


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextSummaryStartedCommitted:
    fact_id: str
    model_call_id: str

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextSummaryCompletedCommitted:
    fact_id: str
    model_call_id: str
    summary_digest: str

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_non_empty_str(self.summary_digest, "summary_digest")


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextSummaryFailedCommitted:
    fact_id: str
    error_code: str

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.error_code, "error_code")


@dataclass(frozen=True, slots=True, kw_only=True)
class ContinuationCommitted:
    """一次 Completion Hook 续跑决定已提交；指令作为可信控制器上下文进入下一次模型调用。"""

    fact_id: str
    continuation_index: int
    extension_id: str
    reason_code: str
    candidate_digest: str
    instruction: str

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_int(self.continuation_index, "continuation_index", minimum=1)
        require_non_empty_str(self.extension_id, "extension_id")
        require_non_empty_str(self.reason_code, "reason_code")
        require_non_empty_str(self.candidate_digest, "candidate_digest")
        require_non_empty_str(self.instruction, "instruction")


CommittedLoopFact = (
    ModelCallStarted
    | StreamedToolProposalCommitted
    | InvocationIntentCommitted
    | ModelCompletedCommitted
    | ModelStreamFailedCommitted
    | InvocationReconciliationRequiredCommitted
    | ChildRunIntentCommitted
    | ChildRunCompletedCommitted
    | ContextSummaryRequestedCommitted
    | ContextSummaryStartedCommitted
    | ContextSummaryCompletedCommitted
    | ContextSummaryFailedCommitted
    | ContinuationCommitted
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolResultCommitted:
    """一次工具结果已提交；Loop 只消费关联、状态与稳定结果引用。"""

    fact_id: str
    model_call_id: str
    invocation_id: str
    capability_id: str
    action_id: str
    status: ToolStatus
    proposal_index: int | None = None

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_non_empty_str(self.invocation_id, "invocation_id")
        require_non_empty_str(self.capability_id, "capability_id")
        require_non_empty_str(self.action_id, "action_id")
        if not isinstance(self.status, ToolStatus) or self.status is ToolStatus.UNKNOWN_OUTCOME:
            raise ValueError("a committed Loop tool result must have a resolved ToolStatus")
        if self.proposal_index is not None:
            require_int(self.proposal_index, "proposal_index", minimum=0)


@dataclass(frozen=True, slots=True, kw_only=True)
class ProposalRejectedCommitted:
    """一次执行前拒绝已提交；它不是一次真实工具调用。"""

    fact_id: str
    model_call_id: str
    invocation_id: str
    capability_id: str
    action_id: str
    status: ToolStatus
    proposal_index: int | None = None

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_non_empty_str(self.invocation_id, "invocation_id")
        require_non_empty_str(self.capability_id, "capability_id")
        require_non_empty_str(self.action_id, "action_id")
        if self.status is not ToolStatus.REJECTED:
            raise ValueError("a rejected proposal fact must have REJECTED status")
        if self.proposal_index is not None:
            require_int(self.proposal_index, "proposal_index", minimum=0)


LoopFact = (
    RunStarted
    | ModelResponseCommitted
    | ToolResultCommitted
    | ProposalRejectedCommitted
    | CommittedLoopFact
)


def loop_fact_record(
    run_id: str,
    fact: LoopFact,
    *,
    evidence: Mapping[str, object] | None = None,
) -> LoopFactRecord:
    """Encode an accepted Loop fact for the Journal's private replay log."""

    fact_type: str
    payload: dict[str, Any]
    if isinstance(fact, RunStarted):
        fact_type, payload = "RunStarted", {}
    elif isinstance(fact, ModelResponseCommitted):
        fact_type, payload = (
            "ModelResponseCommitted",
            {
                "model_call_id": fact.model_call_id,
                "decision": fact.decision.to_dict(),
            },
        )
    elif isinstance(fact, ModelCallStarted):
        fact_type, payload = (
            "ModelCallStarted",
            {
                "model_call_id": fact.model_call_id,
                "step_id": fact.step_id,
            },
        )
    elif isinstance(fact, StreamedToolProposalCommitted):
        fact_type, payload = (
            "StreamedToolProposalCommitted",
            {
                "model_call_id": fact.model_call_id,
                "proposal_index": fact.proposal_index,
                "proposal": fact.proposal.to_dict(),
            },
        )
    elif isinstance(fact, InvocationIntentCommitted):
        fact_type, payload = (
            "InvocationIntentCommitted",
            {
                "model_call_id": fact.model_call_id,
                "proposal_index": fact.proposal_index,
                "invocation_id": fact.invocation_id,
                "requires_approval": fact.requires_approval,
            },
        )
    elif isinstance(fact, ChildRunIntentCommitted):
        fact_type, payload = (
            "ChildRunIntentCommitted",
            {"intent": fact.intent.to_dict(), "proposal_index": fact.proposal_index},
        )
    elif isinstance(fact, ChildRunCompletedCommitted):
        fact_type, payload = (
            "ChildRunCompletedCommitted",
            {
                "model_call_id": fact.model_call_id,
                "proposal_index": fact.proposal_index,
                "observation": fact.observation.to_dict(),
            },
        )
    elif isinstance(fact, InvocationReconciliationRequiredCommitted):
        fact_type, payload = (
            "InvocationReconciliationRequiredCommitted",
            {
                "model_call_id": fact.model_call_id,
                "proposal_index": fact.proposal_index,
                "invocation_id": fact.invocation_id,
            },
        )
    elif isinstance(fact, ModelCompletedCommitted):
        fact_type, payload = (
            "ModelCompletedCommitted",
            {
                "model_call_id": fact.model_call_id,
                "decision": fact.decision.to_dict(),
            },
        )
    elif isinstance(fact, ModelStreamFailedCommitted):
        fact_type, payload = (
            "ModelStreamFailedCommitted",
            {
                "model_call_id": fact.model_call_id,
                "error_code": fact.error_code,
            },
        )
    elif isinstance(fact, ContextSummaryRequestedCommitted):
        fact_type, payload = (
            "ContextSummaryRequestedCommitted",
            {
                "summary_version": fact.summary_version,
                "source_version": fact.source_version,
                "entry_refs": list(fact.entry_refs),
            },
        )
    elif isinstance(fact, ContextSummaryStartedCommitted):
        fact_type, payload = (
            "ContextSummaryStartedCommitted",
            {"model_call_id": fact.model_call_id},
        )
    elif isinstance(fact, ContextSummaryCompletedCommitted):
        fact_type, payload = (
            "ContextSummaryCompletedCommitted",
            {"model_call_id": fact.model_call_id, "summary_digest": fact.summary_digest},
        )
    elif isinstance(fact, ContextSummaryFailedCommitted):
        fact_type, payload = (
            "ContextSummaryFailedCommitted",
            {"error_code": fact.error_code},
        )
    elif isinstance(fact, ContinuationCommitted):
        fact_type, payload = (
            "ContinuationCommitted",
            {
                "continuation_index": fact.continuation_index,
                "extension_id": fact.extension_id,
                "reason_code": fact.reason_code,
                "candidate_digest": fact.candidate_digest,
                "instruction": fact.instruction,
            },
        )
    elif isinstance(fact, ToolResultCommitted):
        fact_type, payload = (
            "ToolResultCommitted",
            {
                "model_call_id": fact.model_call_id,
                "invocation_id": fact.invocation_id,
                "capability_id": fact.capability_id,
                "action_id": fact.action_id,
                "status": fact.status.value,
                "proposal_index": fact.proposal_index,
            },
        )
    elif isinstance(fact, ProposalRejectedCommitted):
        fact_type, payload = (
            "ProposalRejectedCommitted",
            {
                "model_call_id": fact.model_call_id,
                "invocation_id": fact.invocation_id,
                "capability_id": fact.capability_id,
                "action_id": fact.action_id,
                "status": fact.status.value,
                "proposal_index": fact.proposal_index,
            },
        )
    else:
        raise TypeError(f"unsupported Loop fact: {type(fact).__name__}")
    if evidence is not None:
        payload["_evidence"] = dict(evidence)
    return LoopFactRecord(
        run_id=run_id,
        fact_id=fact.fact_id,
        fact_type=fact_type,
        payload=payload,
    )


def loop_fact_from_record(record: LoopFactRecord) -> LoopFact:
    """Decode a typed Loop fact from its private Journal representation."""

    payload: Any = record.payload
    common: dict[str, Any] = {"fact_id": record.fact_id}
    if record.fact_type == "RunStarted":
        return RunStarted(**common)
    if record.fact_type == "ModelResponseCommitted":
        return ModelResponseCommitted(
            **common,
            model_call_id=payload["model_call_id"],
            decision=ModelDecision.from_dict(payload["decision"]),
        )
    if record.fact_type == "ModelCallStarted":
        return ModelCallStarted(
            **common,
            model_call_id=payload["model_call_id"],
            step_id=payload.get("step_id"),
        )
    if record.fact_type == "StreamedToolProposalCommitted":
        return StreamedToolProposalCommitted(
            **common,
            model_call_id=payload["model_call_id"],
            proposal_index=payload["proposal_index"],
            proposal=ToolProposal.from_dict(payload["proposal"]),
        )
    if record.fact_type == "InvocationIntentCommitted":
        return InvocationIntentCommitted(
            **common,
            model_call_id=payload["model_call_id"],
            proposal_index=payload["proposal_index"],
            invocation_id=payload["invocation_id"],
            requires_approval=payload["requires_approval"],
        )
    if record.fact_type == "ChildRunIntentCommitted":
        return ChildRunIntentCommitted(
            **common,
            intent=ChildRunIntent.from_dict(payload["intent"]),
            proposal_index=payload.get("proposal_index"),
        )
    if record.fact_type == "ChildRunCompletedCommitted":
        return ChildRunCompletedCommitted(
            **common,
            model_call_id=payload["model_call_id"],
            proposal_index=payload.get("proposal_index"),
            observation=ChildRunObservation.from_dict(payload["observation"]),
        )
    if record.fact_type == "InvocationReconciliationRequiredCommitted":
        return InvocationReconciliationRequiredCommitted(
            **common,
            model_call_id=payload["model_call_id"],
            proposal_index=payload["proposal_index"],
            invocation_id=payload["invocation_id"],
        )
    if record.fact_type == "ModelCompletedCommitted":
        return ModelCompletedCommitted(
            **common,
            model_call_id=payload["model_call_id"],
            decision=ModelDecision.from_dict(payload["decision"]),
        )
    if record.fact_type == "ModelStreamFailedCommitted":
        return ModelStreamFailedCommitted(
            **common,
            model_call_id=payload["model_call_id"],
            error_code=payload["error_code"],
        )
    if record.fact_type == "ContextSummaryRequestedCommitted":
        return ContextSummaryRequestedCommitted(
            **common,
            summary_version=payload["summary_version"],
            source_version=payload["source_version"],
            entry_refs=tuple(payload["entry_refs"]),
        )
    if record.fact_type == "ContextSummaryStartedCommitted":
        return ContextSummaryStartedCommitted(
            **common,
            model_call_id=payload["model_call_id"],
        )
    if record.fact_type == "ContextSummaryCompletedCommitted":
        return ContextSummaryCompletedCommitted(
            **common,
            model_call_id=payload["model_call_id"],
            summary_digest=payload["summary_digest"],
        )
    if record.fact_type == "ContextSummaryFailedCommitted":
        return ContextSummaryFailedCommitted(**common, error_code=payload["error_code"])
    if record.fact_type == "ContinuationCommitted":
        return ContinuationCommitted(
            **common,
            continuation_index=payload["continuation_index"],
            extension_id=payload["extension_id"],
            reason_code=payload["reason_code"],
            candidate_digest=payload["candidate_digest"],
            instruction=payload["instruction"],
        )
    if record.fact_type == "ToolResultCommitted":
        return ToolResultCommitted(
            **common,
            model_call_id=payload["model_call_id"],
            invocation_id=payload["invocation_id"],
            capability_id=payload["capability_id"],
            action_id=payload["action_id"],
            status=ToolStatus(payload["status"]),
            proposal_index=payload.get("proposal_index"),
        )
    if record.fact_type == "ProposalRejectedCommitted":
        return ProposalRejectedCommitted(
            **common,
            model_call_id=payload["model_call_id"],
            invocation_id=payload["invocation_id"],
            capability_id=payload["capability_id"],
            action_id=payload["action_id"],
            status=ToolStatus(payload["status"]),
            proposal_index=payload.get("proposal_index"),
        )
    raise ValueError(f"unsupported stored Loop fact type: {record.fact_type}")


@dataclass(frozen=True, slots=True, kw_only=True)
class LoopTransition:
    """纯转换结果：候选控制状态与下一步意图（v1 只有一个意图）。"""

    next_state: LoopState
    intents: tuple[LoopIntent, ...]


def with_consumed_fact(state: LoopState, fact_sequence: int) -> LoopState:
    """记录 Runtime 已提交的 Loop 事实游标；Loop 自身不生成序号。"""

    return replace(
        state,
        consumed_fact_sequence=require_int(fact_sequence, "fact_sequence", minimum=0),
    )


class LoopEngine:
    """把已接纳事实纯转换到下一控制状态，并请求策略给出意图。"""

    def __init__(self, strategy: LoopStrategy) -> None:
        self._strategy = strategy

    def plan(self, state: LoopState) -> LoopTransition:
        """未消费新事实时，仅根据当前已提交控制状态规划下一步。"""

        return LoopTransition(next_state=state, intents=(self._strategy.next_intent(state),))

    def apply(self, state: LoopState, fact: LoopFact) -> LoopTransition:
        if isinstance(fact, RunStarted):
            next_state = state
        elif isinstance(fact, ModelCallStarted):
            next_state = record_model_call_started(
                state,
                fact.model_call_id,
                step_id=fact.step_id,
            )
        elif isinstance(fact, StreamedToolProposalCommitted):
            next_state = record_streamed_proposal(
                state,
                model_call_id=fact.model_call_id,
                proposal_index=fact.proposal_index,
                proposal=fact.proposal,
            )
        elif isinstance(fact, InvocationIntentCommitted):
            next_state = record_invocation_intent(
                state,
                model_call_id=fact.model_call_id,
                proposal_index=fact.proposal_index,
                invocation_id=fact.invocation_id,
                requires_approval=fact.requires_approval,
            )
        elif isinstance(fact, ChildRunIntentCommitted):
            next_state = (
                state
                if fact.proposal_index is None
                else record_invocation_intent(
                    state,
                    model_call_id=fact.intent.model_call_id,
                    proposal_index=fact.proposal_index,
                    invocation_id=fact.intent.child_run_id,
                    requires_approval=False,
                )
            )
        elif isinstance(fact, ChildRunCompletedCommitted):
            observation = fact.observation
            status = {
                "succeeded": ToolStatus.SUCCEEDED,
                "failed": ToolStatus.FAILED,
                "cancelled": ToolStatus.CANCELLED,
                "timed_out": ToolStatus.TIMED_OUT,
            }[observation.status.value]
            reference = CommittedToolResultRef(
                fact_id=fact.fact_id,
                model_call_id=fact.model_call_id,
                invocation_id=observation.child_run_id,
                capability_id="harness.delegate",
                action_id="start_child",
                status=status,
            )
            next_state = (
                record_streamed_observation(
                    state,
                    reference,
                    proposal_index=fact.proposal_index,
                )
                if fact.proposal_index is not None
                else record_observation(state, reference)
            )
        elif isinstance(fact, InvocationReconciliationRequiredCommitted):
            next_state = record_streamed_reconciliation_required(
                state,
                model_call_id=fact.model_call_id,
                proposal_index=fact.proposal_index,
                invocation_id=fact.invocation_id,
            )
        elif isinstance(fact, ModelCompletedCommitted):
            next_state = record_model_completed(
                state,
                model_call_id=fact.model_call_id,
                decision=fact.decision,
            )
        elif isinstance(fact, ModelStreamFailedCommitted):
            next_state = record_model_stream_failed(
                state,
                model_call_id=fact.model_call_id,
                error_code=fact.error_code,
            )
        elif isinstance(fact, ContextSummaryRequestedCommitted):
            if state.context_summary_status not in {"not_required", "completed", "failed"}:
                raise LoopStateError("a context summary request is already active")
            if fact.summary_version <= state.context_summary_version:
                raise LoopStateError(
                    "a new context summary request requires a higher summary version"
                )
            next_state = replace(
                state,
                context_summary_status="requested",
                context_summary_version=fact.summary_version,
                context_summary_source_version=fact.source_version,
                context_summary_entry_refs=fact.entry_refs,
                context_summary_model_call_id=None,
                context_summary_digest=None,
                context_summary_request_fact_id=fact.fact_id,
                context_summary_completed_model_calls=None,
            )
        elif isinstance(fact, ContextSummaryStartedCommitted):
            if state.context_summary_status != "requested":
                raise LoopStateError("context summary is not requested")
            next_state = replace(
                state,
                context_summary_status="started",
                context_summary_model_call_id=fact.model_call_id,
            )
        elif isinstance(fact, ContextSummaryCompletedCommitted):
            if (
                state.context_summary_status != "started"
                or state.context_summary_model_call_id != fact.model_call_id
            ):
                raise LoopStateError("context summary completion does not match its started call")
            next_state = replace(
                state,
                context_summary_status="completed",
                context_summary_digest=fact.summary_digest,
                # Durable anti-thrash floor: resume restores this value rather
                # than the Run's later model_calls counter.
                context_summary_completed_model_calls=state.model_calls,
            )
        elif isinstance(fact, ContextSummaryFailedCommitted):
            if state.context_summary_status not in {"requested", "started"}:
                raise LoopStateError("context summary cannot fail in its current state")
            next_state = replace(state, context_summary_status="failed")
        elif isinstance(fact, ModelResponseCommitted):
            next_state = record_model_response(state, fact.decision, fact.model_call_id)
        elif isinstance(fact, ContinuationCommitted):
            if fact.continuation_index != state.continuation_count + 1:
                raise LoopStateError("continuation index is not the next ordered continuation")
            next_state = record_continuation(
                state,
                instruction=fact.instruction,
                candidate_digest=fact.candidate_digest,
            )
        elif isinstance(fact, ToolResultCommitted):
            reference = self._associated(state, fact)
            next_state = (
                record_streamed_observation(
                    state,
                    reference,
                    proposal_index=fact.proposal_index,
                )
                if fact.proposal_index is not None
                else record_observation(state, reference)
            )
        elif isinstance(fact, ProposalRejectedCommitted):
            reference = self._associated(state, fact)
            next_state = (
                record_streamed_rejection(
                    state,
                    reference,
                    proposal_index=fact.proposal_index,
                )
                if fact.proposal_index is not None
                else record_rejected_observation(state, reference)
            )
        else:
            raise TypeError(f"unsupported loop fact: {type(fact).__name__}")
        return LoopTransition(
            next_state=next_state,
            intents=(self._strategy.next_intent(next_state),),
        )

    @staticmethod
    def _associated(
        state: LoopState,
        fact: ToolResultCommitted | ProposalRejectedCommitted,
    ) -> CommittedToolResultRef:
        if fact.proposal_index is not None:
            if state.active_model_call_id != fact.model_call_id:
                raise LoopStateError("committed tool fact belongs to another model call")
            if fact.proposal_index >= len(state.streamed_proposals):
                raise LoopStateError("committed tool fact references an unknown proposal")
            proposal = state.streamed_proposals[fact.proposal_index].proposal
        else:
            if not state.pending_proposals:
                raise LoopStateError("committed tool fact has no pending Loop proposal")
            proposal = state.pending_proposals[0]
        if proposal.capability_id != fact.capability_id or proposal.action_id != fact.action_id:
            raise LoopStateError("committed tool fact does not match the pending proposal")
        if fact.proposal_index is None and state.last_model_call_id != fact.model_call_id:
            raise LoopStateError("committed tool fact belongs to another model call")
        return CommittedToolResultRef(
            fact_id=fact.fact_id,
            model_call_id=fact.model_call_id,
            invocation_id=fact.invocation_id,
            capability_id=fact.capability_id,
            action_id=fact.action_id,
            status=fact.status,
        )


__all__ = [
    "LoopEngine",
    "LoopFact",
    "LoopTransition",
    "ContextSummaryCompletedCommitted",
    "ContextSummaryFailedCommitted",
    "ContextSummaryRequestedCommitted",
    "ContinuationCommitted",
    "ContextSummaryStartedCommitted",
    "ChildRunCompletedCommitted",
    "ChildRunIntentCommitted",
    "InvocationIntentCommitted",
    "InvocationReconciliationRequiredCommitted",
    "ModelCallStarted",
    "ModelCompletedCommitted",
    "ModelResponseCommitted",
    "ModelStreamFailedCommitted",
    "ProposalRejectedCommitted",
    "RunStarted",
    "StreamedToolProposalCommitted",
    "ToolResultCommitted",
    "with_consumed_fact",
    "loop_fact_from_record",
    "loop_fact_record",
]
