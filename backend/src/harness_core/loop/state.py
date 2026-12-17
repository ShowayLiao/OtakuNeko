"""Loop 的不可变控制状态与纯状态转换。

Loop 不读时钟、不创建 ID、不做 I/O；Runtime 负责这些边界动作。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any

from harness_core.contracts.codec import (
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_sequence,
)
from harness_core.contracts.models import DecisionKind, ModelDecision, ToolProposal
from harness_core.contracts.tools import ToolStatus


class LoopStateError(RuntimeError):
    """Loop 状态与 Runtime 提交的事实不一致。"""


class ModelStreamStatus(StrEnum):
    OPEN = "open"
    COMPLETED = "completed"
    FAILED = "failed"


class StreamedProposalStatus(StrEnum):
    READY = "ready"
    IN_FLIGHT = "in_flight"
    WAITING_APPROVAL = "waiting_approval"
    WAITING_RECONCILIATION = "waiting_reconciliation"
    SETTLED = "settled"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True, kw_only=True)
class CommittedToolResultRef:
    """Control-only reference to a committed result; never includes model-visible output."""

    fact_id: str
    model_call_id: str
    invocation_id: str
    capability_id: str
    action_id: str
    status: ToolStatus

    def __post_init__(self) -> None:
        require_non_empty_str(self.fact_id, "fact_id")
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_non_empty_str(self.invocation_id, "invocation_id")
        require_non_empty_str(self.capability_id, "capability_id")
        require_non_empty_str(self.action_id, "action_id")
        if not isinstance(self.status, ToolStatus) or self.status is ToolStatus.UNKNOWN_OUTCOME:
            raise ValueError("a committed Loop tool result must have a resolved ToolStatus")

    def to_dict(self) -> dict[str, str]:
        return {
            "fact_id": self.fact_id,
            "model_call_id": self.model_call_id,
            "invocation_id": self.invocation_id,
            "capability_id": self.capability_id,
            "action_id": self.action_id,
            "status": self.status.value,
        }

    @classmethod
    def from_dict(cls, data: Any) -> CommittedToolResultRef:
        values = require_mapping(data, "committed tool result reference")
        reject_unknown_fields(
            values,
            {"fact_id", "model_call_id", "invocation_id", "capability_id", "action_id", "status"},
        )
        return cls(
            fact_id=require_non_empty_str(values.get("fact_id"), "fact_id"),
            model_call_id=require_non_empty_str(values.get("model_call_id"), "model_call_id"),
            invocation_id=require_non_empty_str(values.get("invocation_id"), "invocation_id"),
            capability_id=require_non_empty_str(values.get("capability_id"), "capability_id"),
            action_id=require_non_empty_str(values.get("action_id"), "action_id"),
            status=ToolStatus(require_non_empty_str(values.get("status"), "status")),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class StreamedProposalState:
    """Private ordered state for one accepted proposal in the active model call."""

    model_call_id: str
    proposal_index: int
    proposal: ToolProposal
    status: StreamedProposalStatus = StreamedProposalStatus.READY
    invocation_id: str | None = None

    def __post_init__(self) -> None:
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_int(self.proposal_index, "proposal_index", minimum=0)
        if not isinstance(self.proposal, ToolProposal):
            raise ValueError("proposal must be a ToolProposal")
        if not isinstance(self.status, StreamedProposalStatus):
            raise ValueError("status must be a StreamedProposalStatus")
        if self.invocation_id is not None:
            require_non_empty_str(self.invocation_id, "invocation_id")
        requires_invocation = self.status is not StreamedProposalStatus.READY
        if requires_invocation != (self.invocation_id is not None):
            raise ValueError("proposal status and invocation_id are inconsistent")

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_call_id": self.model_call_id,
            "proposal_index": self.proposal_index,
            "proposal": self.proposal.to_dict(),
            "status": self.status.value,
            "invocation_id": self.invocation_id,
        }

    @classmethod
    def from_dict(cls, data: Any) -> StreamedProposalState:
        values = require_mapping(data, "streamed proposal state")
        reject_unknown_fields(
            values,
            {"model_call_id", "proposal_index", "proposal", "status", "invocation_id"},
        )
        invocation_id = values.get("invocation_id")
        if invocation_id is not None:
            require_non_empty_str(invocation_id, "invocation_id")
        return cls(
            model_call_id=require_non_empty_str(values.get("model_call_id"), "model_call_id"),
            proposal_index=require_int(values.get("proposal_index"), "proposal_index", minimum=0),
            proposal=ToolProposal.from_dict(require_mapping(values.get("proposal"), "proposal")),
            status=StreamedProposalStatus(require_non_empty_str(values.get("status"), "status")),
            invocation_id=invocation_id,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class LoopState:
    decision: ModelDecision | None = None
    pending_proposals: tuple[ToolProposal, ...] = ()
    observation_refs: tuple[str, ...] = ()
    tool_result_refs: tuple[CommittedToolResultRef, ...] = ()
    last_model_call_id: str | None = None
    active_model_step_id: str | None = None
    model_calls: int = 0
    tool_calls: int = 0
    consumed_fact_sequence: int = 0
    active_model_call_id: str | None = None
    model_stream_status: ModelStreamStatus | None = None
    model_stream_error_code: str | None = None
    streamed_proposals: tuple[StreamedProposalState, ...] = ()
    accepted_fact_cursor: int = 0
    context_recovery_count: int = 0
    context_recovery_pending: bool = False
    context_summary_status: str = "not_required"
    context_summary_version: int = 0
    context_summary_source_version: str | None = None
    context_summary_entry_refs: tuple[str, ...] = ()
    context_summary_model_call_id: str | None = None
    context_summary_digest: str | None = None
    context_summary_request_fact_id: str | None = None
    context_summary_completed_model_calls: int | None = None
    continuation_count: int = 0
    continuation_prompt: str | None = None
    continuation_candidate_digest: str | None = None

    def __post_init__(self) -> None:
        if self.active_model_call_id is not None:
            require_non_empty_str(self.active_model_call_id, "active_model_call_id")
        if self.active_model_step_id is not None:
            require_non_empty_str(self.active_model_step_id, "active_model_step_id")
        if self.active_model_call_id is None and self.active_model_step_id is not None:
            raise ValueError("active model Step requires an active model call")
        if self.model_stream_status is not None and not isinstance(
            self.model_stream_status, ModelStreamStatus
        ):
            raise ValueError("model_stream_status must be a ModelStreamStatus")
        if self.model_stream_error_code is not None:
            require_non_empty_str(self.model_stream_error_code, "model_stream_error_code")
        if (self.active_model_call_id is None) != (self.model_stream_status is None):
            raise ValueError("active model call and stream status must be set together")
        if self.model_stream_status is not ModelStreamStatus.FAILED and (
            self.model_stream_error_code is not None
        ):
            raise ValueError("model_stream_error_code requires a failed stream")
        proposals = tuple(self.streamed_proposals)
        for index, proposal in enumerate(proposals):
            if proposal.proposal_index != index:
                raise ValueError("streamed proposals must be in contiguous proposal order")
            if proposal.model_call_id != self.active_model_call_id:
                raise ValueError("streamed proposal belongs to another model call")
        object.__setattr__(self, "streamed_proposals", proposals)
        require_int(self.accepted_fact_cursor, "accepted_fact_cursor", minimum=0)
        require_int(self.context_recovery_count, "context_recovery_count", minimum=0, maximum=1)
        if not isinstance(self.context_recovery_pending, bool):
            raise ValueError("context_recovery_pending must be a boolean")
        if self.context_recovery_pending and (
            self.context_recovery_count != 1
            or self.model_stream_status is not ModelStreamStatus.FAILED
            or self.model_stream_error_code != "context_length_exceeded"
            or self.streamed_proposals
        ):
            raise ValueError("pending context recovery requires one eligible failed stream")
        if self.context_summary_status not in {
            "not_required",
            "requested",
            "started",
            "completed",
            "failed",
        }:
            raise ValueError("invalid context_summary_status")
        require_int(self.context_summary_version, "context_summary_version", minimum=0)
        if self.context_summary_source_version is not None:
            require_non_empty_str(
                self.context_summary_source_version, "context_summary_source_version"
            )
        if self.context_summary_model_call_id is not None:
            require_non_empty_str(
                self.context_summary_model_call_id, "context_summary_model_call_id"
            )
        if self.context_summary_digest is not None:
            require_non_empty_str(self.context_summary_digest, "context_summary_digest")
        if self.context_summary_request_fact_id is not None:
            require_non_empty_str(
                self.context_summary_request_fact_id, "context_summary_request_fact_id"
            )
        summary_refs = tuple(
            require_non_empty_str(ref, "context_summary_entry_ref")
            for ref in self.context_summary_entry_refs
        )
        if len(set(summary_refs)) != len(summary_refs):
            raise ValueError("context summary entry refs must be unique")
        object.__setattr__(self, "context_summary_entry_refs", summary_refs)
        if self.context_summary_status != "not_required" and (
            self.context_summary_version < 1
            or self.context_summary_source_version is None
            or not self.context_summary_entry_refs
        ):
            raise ValueError("requested context summary requires source bindings")
        if self.context_summary_status in {"started", "completed"} and (
            self.context_summary_model_call_id is None
        ):
            raise ValueError("started context summary requires a model call id")
        if self.context_summary_status == "completed" and self.context_summary_digest is None:
            raise ValueError("completed context summary requires a digest")
        if self.context_summary_completed_model_calls is not None:
            require_int(
                self.context_summary_completed_model_calls,
                "context_summary_completed_model_calls",
                minimum=0,
            )
        require_int(self.continuation_count, "continuation_count", minimum=0)
        if self.continuation_prompt is not None:
            require_non_empty_str(self.continuation_prompt, "continuation_prompt")
        if self.continuation_candidate_digest is not None:
            require_non_empty_str(
                self.continuation_candidate_digest, "continuation_candidate_digest"
            )
            if self.continuation_count < 1:
                raise ValueError("continued candidate digest requires a continuation")

    def to_checkpoint_dict(self) -> dict[str, Any]:
        return {
            "decision": None if self.decision is None else self.decision.to_dict(),
            "pending_proposals": [proposal.to_dict() for proposal in self.pending_proposals],
            "last_model_call_id": self.last_model_call_id,
            "active_model_step_id": self.active_model_step_id,
            "model_calls": self.model_calls,
            "tool_calls": self.tool_calls,
            "consumed_fact_sequence": self.consumed_fact_sequence,
            "observation_refs": list(self.observation_refs),
            "tool_result_refs": [reference.to_dict() for reference in self.tool_result_refs],
            "active_model_call_id": self.active_model_call_id,
            "model_stream_status": (
                None if self.model_stream_status is None else self.model_stream_status.value
            ),
            "model_stream_error_code": self.model_stream_error_code,
            "streamed_proposals": [proposal.to_dict() for proposal in self.streamed_proposals],
            "accepted_fact_cursor": self.accepted_fact_cursor,
            "context_recovery_count": self.context_recovery_count,
            "context_recovery_pending": self.context_recovery_pending,
            "context_summary_status": self.context_summary_status,
            "context_summary_version": self.context_summary_version,
            "context_summary_source_version": self.context_summary_source_version,
            "context_summary_entry_refs": list(self.context_summary_entry_refs),
            "context_summary_model_call_id": self.context_summary_model_call_id,
            "context_summary_digest": self.context_summary_digest,
            "context_summary_request_fact_id": self.context_summary_request_fact_id,
            "context_summary_completed_model_calls": self.context_summary_completed_model_calls,
            "continuation_count": self.continuation_count,
            "continuation_prompt": self.continuation_prompt,
            "continuation_candidate_digest": self.continuation_candidate_digest,
        }

    @classmethod
    def from_checkpoint_dict(
        cls,
        data: Any,
    ) -> LoopState:
        values = require_mapping(data, "loop checkpoint state")
        reject_unknown_fields(
            values,
            {
                "decision",
                "pending_proposals",
                "last_model_call_id",
                "active_model_step_id",
                "model_calls",
                "tool_calls",
                "consumed_fact_sequence",
                "observation_refs",
                "tool_result_refs",
                "active_model_call_id",
                "model_stream_status",
                "model_stream_error_code",
                "streamed_proposals",
                "accepted_fact_cursor",
                "context_recovery_count",
                "context_recovery_pending",
                "context_summary_status",
                "context_summary_version",
                "context_summary_source_version",
                "context_summary_entry_refs",
                "context_summary_model_call_id",
                "context_summary_digest",
                "context_summary_request_fact_id",
                "context_summary_completed_model_calls",
                "continuation_count",
                "continuation_prompt",
                "continuation_candidate_digest",
            },
        )
        raw_decision = values.get("decision")
        decision = (
            None
            if raw_decision is None
            else ModelDecision.from_dict(require_mapping(raw_decision, "decision"))
        )
        proposals = tuple(
            ToolProposal.from_dict(require_mapping(item, "proposal"))
            for item in require_sequence(values.get("pending_proposals", []), "pending_proposals")
        )
        refs = tuple(
            require_non_empty_str(item, "observation_ref")
            for item in require_sequence(values.get("observation_refs", []), "observation_refs")
        )
        result_refs = tuple(
            CommittedToolResultRef.from_dict(item)
            for item in require_sequence(values.get("tool_result_refs", []), "tool_result_refs")
        )
        last_model_call_id = values.get("last_model_call_id")
        if last_model_call_id is not None:
            require_non_empty_str(last_model_call_id, "last_model_call_id")
        active_model_call_id = values.get("active_model_call_id")
        if active_model_call_id is not None:
            require_non_empty_str(active_model_call_id, "active_model_call_id")
        active_model_step_id = values.get("active_model_step_id")
        if active_model_step_id is not None:
            require_non_empty_str(active_model_step_id, "active_model_step_id")
        raw_stream_status = values.get("model_stream_status")
        stream_status = (
            None
            if raw_stream_status is None
            else ModelStreamStatus(require_non_empty_str(raw_stream_status, "model_stream_status"))
        )
        model_stream_error_code = values.get("model_stream_error_code")
        if model_stream_error_code is not None:
            require_non_empty_str(model_stream_error_code, "model_stream_error_code")
        return cls(
            decision=decision,
            pending_proposals=proposals,
            observation_refs=refs,
            tool_result_refs=result_refs,
            last_model_call_id=last_model_call_id,
            active_model_step_id=active_model_step_id,
            model_calls=require_int(values.get("model_calls", 0), "model_calls", minimum=0),
            tool_calls=require_int(values.get("tool_calls", 0), "tool_calls", minimum=0),
            consumed_fact_sequence=require_int(
                values.get("consumed_fact_sequence", 0),
                "consumed_fact_sequence",
                minimum=0,
            ),
            active_model_call_id=active_model_call_id,
            model_stream_status=stream_status,
            model_stream_error_code=model_stream_error_code,
            streamed_proposals=tuple(
                StreamedProposalState.from_dict(item)
                for item in require_sequence(
                    values.get("streamed_proposals", []), "streamed_proposals"
                )
            ),
            accepted_fact_cursor=require_int(
                values.get("accepted_fact_cursor", 0), "accepted_fact_cursor", minimum=0
            ),
            context_recovery_count=require_int(
                values.get("context_recovery_count", 0),
                "context_recovery_count",
                minimum=0,
                maximum=1,
            ),
            context_recovery_pending=values.get("context_recovery_pending", False),
            context_summary_status=values.get("context_summary_status", "not_required"),
            context_summary_version=require_int(
                values.get("context_summary_version", 0), "context_summary_version", minimum=0
            ),
            context_summary_source_version=values.get("context_summary_source_version"),
            context_summary_entry_refs=require_sequence(
                values.get("context_summary_entry_refs", []), "context_summary_entry_refs"
            ),
            context_summary_model_call_id=values.get("context_summary_model_call_id"),
            context_summary_digest=values.get("context_summary_digest"),
            context_summary_request_fact_id=values.get("context_summary_request_fact_id"),
            context_summary_completed_model_calls=(
                None
                if values.get("context_summary_completed_model_calls") is None
                else require_int(
                    values.get("context_summary_completed_model_calls"),
                    "context_summary_completed_model_calls",
                    minimum=0,
                )
            ),
            continuation_count=require_int(
                values.get("continuation_count", 0), "continuation_count", minimum=0
            ),
            continuation_prompt=values.get("continuation_prompt"),
            continuation_candidate_digest=values.get("continuation_candidate_digest"),
        )


def initial_loop_state() -> LoopState:
    return LoopState()


def record_model_response(
    state: LoopState,
    decision: ModelDecision,
    model_call_id: str,
) -> LoopState:
    if decision.kind is DecisionKind.FINAL:
        pending: tuple[ToolProposal, ...] = ()
    else:
        pending = tuple(decision.proposals)
    return replace(
        state,
        decision=decision,
        pending_proposals=pending,
        last_model_call_id=model_call_id,
        active_model_step_id=None,
        model_calls=state.model_calls + 1,
        active_model_call_id=None,
        model_stream_status=None,
        model_stream_error_code=None,
        streamed_proposals=(),
        context_recovery_pending=False,
    )


def record_model_call_started(
    state: LoopState,
    model_call_id: str,
    *,
    step_id: str | None = None,
) -> LoopState:
    return replace(
        state,
        decision=None,
        pending_proposals=(),
        last_model_call_id=model_call_id,
        active_model_step_id=step_id,
        model_calls=state.model_calls + 1,
        active_model_call_id=model_call_id,
        model_stream_status=ModelStreamStatus.OPEN,
        model_stream_error_code=None,
        streamed_proposals=(),
        context_recovery_pending=False,
        continuation_prompt=None,
    )


def record_continuation(
    state: LoopState,
    *,
    instruction: str,
    candidate_digest: str,
) -> LoopState:
    """记录一次已采纳的 Completion Hook 续跑决定；下一次模型调用消费指令。"""

    require_non_empty_str(instruction, "instruction")
    require_non_empty_str(candidate_digest, "candidate_digest")
    if state.decision is None or state.decision.kind is not DecisionKind.FINAL:
        raise LoopStateError("continuation requires a pending successful candidate")
    if state.continuation_candidate_digest == candidate_digest:
        raise LoopStateError("continuation candidate was already continued")
    return replace(
        state,
        decision=None,
        pending_proposals=(),
        continuation_count=state.continuation_count + 1,
        continuation_prompt=instruction,
        continuation_candidate_digest=candidate_digest,
    )


def record_streamed_proposal(
    state: LoopState,
    *,
    model_call_id: str,
    proposal_index: int,
    proposal: ToolProposal,
) -> LoopState:
    if (
        state.active_model_call_id != model_call_id
        or state.model_stream_status is not ModelStreamStatus.OPEN
    ):
        raise LoopStateError("tool proposal belongs to a model stream that is not open")
    if proposal_index != len(state.streamed_proposals):
        raise LoopStateError("streamed tool proposal index is not the next ordered proposal")
    return replace(
        state,
        streamed_proposals=state.streamed_proposals
        + (
            StreamedProposalState(
                model_call_id=model_call_id,
                proposal_index=proposal_index,
                proposal=proposal,
            ),
        ),
    )


def record_invocation_intent(
    state: LoopState,
    *,
    model_call_id: str,
    proposal_index: int,
    invocation_id: str,
    requires_approval: bool,
) -> LoopState:
    proposal = _streamed_proposal(state, model_call_id, proposal_index)
    if proposal.status in {
        StreamedProposalStatus.WAITING_APPROVAL,
        StreamedProposalStatus.WAITING_RECONCILIATION,
        StreamedProposalStatus.IN_FLIGHT,
    }:
        if requires_approval or proposal.invocation_id != invocation_id:
            raise LoopStateError("resumed dispatch does not match the pending Invocation")
    elif proposal.status is not StreamedProposalStatus.READY:
        raise LoopStateError("proposal already has a committed disposition")
    updated = replace(
        proposal,
        status=(
            StreamedProposalStatus.WAITING_APPROVAL
            if requires_approval
            else StreamedProposalStatus.IN_FLIGHT
        ),
        invocation_id=invocation_id,
    )
    return _replace_streamed_proposal(state, updated)


def record_model_completed(
    state: LoopState,
    *,
    model_call_id: str,
    decision: ModelDecision,
) -> LoopState:
    if (
        state.active_model_call_id != model_call_id
        or state.model_stream_status is not ModelStreamStatus.OPEN
    ):
        raise LoopStateError("completion does not match an open model stream")
    proposals = tuple(item.proposal for item in state.streamed_proposals)
    if decision.proposals != proposals:
        raise LoopStateError("completed model decision differs from accepted proposals")
    return replace(
        state,
        decision=decision,
        model_stream_status=ModelStreamStatus.COMPLETED,
        active_model_step_id=None,
    )


def record_model_stream_failed(
    state: LoopState,
    *,
    model_call_id: str,
    error_code: str,
) -> LoopState:
    if (
        state.active_model_call_id != model_call_id
        or state.model_stream_status is not ModelStreamStatus.OPEN
    ):
        raise LoopStateError("failure does not match an open model stream")
    eligible_context_recovery = (
        error_code == "context_length_exceeded"
        and state.context_recovery_count == 0
        and not state.streamed_proposals
    )
    return replace(
        state,
        model_stream_status=ModelStreamStatus.FAILED,
        model_stream_error_code=require_non_empty_str(error_code, "error_code"),
        active_model_step_id=None,
        context_recovery_count=(1 if eligible_context_recovery else state.context_recovery_count),
        context_recovery_pending=eligible_context_recovery,
    )


def _streamed_proposal(
    state: LoopState,
    model_call_id: str,
    proposal_index: int,
) -> StreamedProposalState:
    if state.active_model_call_id != model_call_id:
        raise LoopStateError("proposal fact belongs to another model call")
    if proposal_index < 0 or proposal_index >= len(state.streamed_proposals):
        raise LoopStateError("proposal fact references an unknown proposal index")
    return state.streamed_proposals[proposal_index]


def _replace_streamed_proposal(state: LoopState, updated: StreamedProposalState) -> LoopState:
    current = list(state.streamed_proposals)
    current[updated.proposal_index] = updated
    return replace(state, streamed_proposals=tuple(current))


def record_observation(state: LoopState, reference: CommittedToolResultRef) -> LoopState:
    if not state.pending_proposals:
        raise LoopStateError("observation arrived without a pending proposal")
    if not isinstance(reference, CommittedToolResultRef):
        raise TypeError("reference must be a CommittedToolResultRef")
    return replace(
        state,
        pending_proposals=state.pending_proposals[1:],
        observation_refs=state.observation_refs + (reference.invocation_id,),
        tool_result_refs=state.tool_result_refs + (reference,),
        tool_calls=state.tool_calls + 1,
    )


def record_streamed_observation(
    state: LoopState,
    reference: CommittedToolResultRef,
    *,
    proposal_index: int,
) -> LoopState:
    proposal = _streamed_proposal(state, reference.model_call_id, proposal_index)
    if proposal.invocation_id != reference.invocation_id:
        raise LoopStateError("committed result does not match its streamed Invocation")
    if proposal.status not in {
        StreamedProposalStatus.IN_FLIGHT,
        StreamedProposalStatus.WAITING_RECONCILIATION,
    }:
        raise LoopStateError("streamed result has no active Invocation")
    next_state = _replace_streamed_proposal(
        state,
        replace(proposal, status=StreamedProposalStatus.SETTLED),
    )
    result_refs = _insert_streamed_result_ref(next_state, reference, proposal_index)
    return replace(
        next_state,
        observation_refs=tuple(item.invocation_id for item in result_refs),
        tool_result_refs=result_refs,
        tool_calls=state.tool_calls + 1,
    )


def record_rejected_observation(state: LoopState, reference: CommittedToolResultRef) -> LoopState:
    """策略/校验拒绝不是一次工具调用，不计入 tool_calls。"""

    if not state.pending_proposals:
        raise LoopStateError("rejection arrived without a pending proposal")
    if not isinstance(reference, CommittedToolResultRef):
        raise TypeError("reference must be a CommittedToolResultRef")
    if reference.status is not ToolStatus.REJECTED:
        raise ValueError("a rejected proposal reference must have REJECTED status")
    return replace(
        state,
        pending_proposals=state.pending_proposals[1:],
        observation_refs=state.observation_refs + (reference.invocation_id,),
        tool_result_refs=state.tool_result_refs + (reference,),
    )


def record_streamed_rejection(
    state: LoopState,
    reference: CommittedToolResultRef,
    *,
    proposal_index: int,
) -> LoopState:
    proposal = _streamed_proposal(state, reference.model_call_id, proposal_index)
    if proposal.status not in {
        StreamedProposalStatus.READY,
        StreamedProposalStatus.WAITING_APPROVAL,
        StreamedProposalStatus.IN_FLIGHT,
        StreamedProposalStatus.WAITING_RECONCILIATION,
    }:
        raise LoopStateError("streamed proposal cannot be rejected in its current disposition")
    if proposal.invocation_id not in {None, reference.invocation_id}:
        raise LoopStateError("rejected proposal does not match its stable Invocation")
    updated = replace(
        proposal,
        status=StreamedProposalStatus.REJECTED,
        invocation_id=reference.invocation_id,
    )
    next_state = _replace_streamed_proposal(state, updated)
    result_refs = _insert_streamed_result_ref(next_state, reference, proposal_index)
    return replace(
        next_state,
        observation_refs=tuple(item.invocation_id for item in result_refs),
        tool_result_refs=result_refs,
    )


def _insert_streamed_result_ref(
    state: LoopState,
    reference: CommittedToolResultRef,
    proposal_index: int,
) -> tuple[CommittedToolResultRef, ...]:
    """Keep references from a streamed model call in source proposal order."""

    indexes = {
        item.invocation_id: item.proposal_index
        for item in state.streamed_proposals
        if item.invocation_id is not None
    }
    current_refs = [
        item for item in state.tool_result_refs if item.model_call_id == reference.model_call_id
    ]
    current_refs.append(reference)
    current_refs.sort(
        key=lambda item: indexes.get(
            item.invocation_id,
            proposal_index if item.invocation_id == reference.invocation_id else len(indexes),
        )
    )
    first_index = next(
        (
            index
            for index, item in enumerate(state.tool_result_refs)
            if item.model_call_id == reference.model_call_id
        ),
        len(state.tool_result_refs),
    )
    earlier_refs = tuple(
        item
        for item in state.tool_result_refs[:first_index]
        if item.model_call_id != reference.model_call_id
    )
    later_refs = tuple(
        item
        for item in state.tool_result_refs[first_index:]
        if item.model_call_id != reference.model_call_id
    )
    return earlier_refs + tuple(current_refs) + later_refs


def record_streamed_reconciliation_required(
    state: LoopState,
    *,
    model_call_id: str,
    proposal_index: int,
    invocation_id: str,
) -> LoopState:
    proposal = _streamed_proposal(state, model_call_id, proposal_index)
    if proposal.status is not StreamedProposalStatus.IN_FLIGHT:
        raise LoopStateError("only an in-flight streamed Invocation can require reconciliation")
    if proposal.invocation_id != invocation_id:
        raise LoopStateError("reconciliation reference does not match its streamed Invocation")
    return _replace_streamed_proposal(
        state,
        replace(proposal, status=StreamedProposalStatus.WAITING_RECONCILIATION),
    )


__all__ = [
    "CommittedToolResultRef",
    "LoopState",
    "LoopStateError",
    "ModelStreamStatus",
    "StreamedProposalState",
    "StreamedProposalStatus",
    "initial_loop_state",
    "record_invocation_intent",
    "record_model_call_started",
    "record_model_completed",
    "record_model_response",
    "record_model_stream_failed",
    "record_observation",
    "record_streamed_observation",
    "record_streamed_proposal",
    "record_streamed_rejection",
    "record_streamed_reconciliation_required",
    "record_rejected_observation",
]
