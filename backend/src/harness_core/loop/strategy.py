"""唯一 P1 Loop 策略：只根据模型 Decision 和待处理提案产生意图。"""

from __future__ import annotations

from typing import Protocol

from harness_core.contracts.child_run import CHILD_RUN_ACTION_ID, CHILD_RUN_CAPABILITY_ID
from harness_core.contracts.models import DecisionKind, ToolProposal
from harness_core.loop.intents import (
    CallModel,
    Fail,
    Finish,
    InvokeTool,
    LoopIntent,
    RecoverContext,
    StartChildRun,
    SummarizeContext,
    WaitForInFlight,
)
from harness_core.loop.state import LoopState, ModelStreamStatus, StreamedProposalStatus


class LoopStrategy(Protocol):
    def next_intent(self, state: LoopState) -> LoopIntent: ...


class DefaultLoopStrategy:
    strategy_id = "default"
    strategy_version = "2"

    def next_intent(self, state: LoopState) -> LoopIntent:
        if state.context_summary_status == "started":
            return Fail(error_code="context_summary_unknown")
        if state.context_summary_status == "requested" and state.model_calls > 0:
            if state.active_model_call_id is not None:
                current = self._next_stream_intent(state)
                if not isinstance(current, (CallModel, Finish)):
                    return current
            if state.pending_proposals:
                return DefaultLoopStrategy._proposal_intent(
                    state.pending_proposals[0], state.last_model_call_id
                )
            return SummarizeContext(
                summary_version=state.context_summary_version,
                source_version=state.context_summary_source_version or "",
                entry_refs=state.context_summary_entry_refs,
            )
        if state.active_model_call_id is not None:
            return self._next_stream_intent(state)
        if state.decision is None:
            return CallModel()
        if state.decision.kind is DecisionKind.FINAL:
            final = state.decision.final
            if final is None:
                return Fail(error_code="invalid_loop_state")
            return Finish(final=final)
        if state.pending_proposals:
            return DefaultLoopStrategy._proposal_intent(
                state.pending_proposals[0], state.last_model_call_id
            )
        return CallModel()

    @staticmethod
    def _proposal_intent(proposal: ToolProposal, model_call_id: str | None) -> LoopIntent:
        if (
            proposal.capability_id == CHILD_RUN_CAPABILITY_ID
            and proposal.action_id == CHILD_RUN_ACTION_ID
        ):
            return StartChildRun(proposal=proposal, model_call_id=model_call_id)
        return InvokeTool(proposal=proposal, model_call_id=model_call_id)

    @staticmethod
    def _next_stream_intent(state: LoopState) -> LoopIntent:
        if state.model_stream_status is ModelStreamStatus.FAILED:
            if any(
                proposal.status
                in {
                    StreamedProposalStatus.IN_FLIGHT,
                    StreamedProposalStatus.WAITING_APPROVAL,
                    StreamedProposalStatus.WAITING_RECONCILIATION,
                }
                for proposal in state.streamed_proposals
            ):
                return WaitForInFlight()
            if state.context_recovery_pending:
                return RecoverContext()
            if (
                state.model_stream_error_code == "context_length_exceeded"
                and state.context_recovery_count > 0
            ):
                return Fail(error_code="context_recovery_exhausted")
            return Fail(error_code=state.model_stream_error_code or "model_error")
        for proposal in state.streamed_proposals:
            if proposal.status is StreamedProposalStatus.READY:
                return (
                    StartChildRun(
                        proposal=proposal.proposal,
                        model_call_id=proposal.model_call_id,
                        proposal_index=proposal.proposal_index,
                    )
                    if proposal.proposal.capability_id == CHILD_RUN_CAPABILITY_ID
                    and proposal.proposal.action_id == CHILD_RUN_ACTION_ID
                    else InvokeTool(
                        proposal=proposal.proposal,
                        model_call_id=proposal.model_call_id,
                        proposal_index=proposal.proposal_index,
                    )
                )
            if proposal.status in {
                StreamedProposalStatus.IN_FLIGHT,
                StreamedProposalStatus.WAITING_APPROVAL,
                StreamedProposalStatus.WAITING_RECONCILIATION,
            }:
                return WaitForInFlight()

        if state.model_stream_status is ModelStreamStatus.OPEN:
            return WaitForInFlight()
        if state.model_stream_status is ModelStreamStatus.COMPLETED:
            if state.decision is None:
                return Fail(error_code="invalid_loop_state")
            if state.decision.kind is DecisionKind.FINAL:
                final = state.decision.final
                return (
                    Fail(error_code="invalid_loop_state") if final is None else Finish(final=final)
                )
            return CallModel()
        return Fail(error_code="invalid_loop_state")


__all__ = ["DefaultLoopStrategy", "LoopStrategy"]
