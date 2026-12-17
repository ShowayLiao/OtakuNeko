"""Recovery policy and Journal-fact replay helpers used by AgentRuntime."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from harness_core.contracts.child_run import ChildRunObservation
from harness_core.contracts.codec import digest_json
from harness_core.contracts.events import EventEnvelope, EventType
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import ToolErrorCategory, ToolResult, ToolStatus
from harness_core.events.observations import Observation
from harness_core.loop.facts import (
    ChildRunCompletedCommitted,
    LoopEngine,
    ProposalRejectedCommitted,
    ToolResultCommitted,
    loop_fact_from_record,
    with_consumed_fact,
)
from harness_core.loop.state import LoopState
from harness_core.ports.journal import RunJournalPort
from harness_core.ports.tools import CapabilityRegistry
from harness_core.state.recovery import RecoveryError


@dataclass(frozen=True, slots=True, kw_only=True)
class RecoveryPolicy:
    """Controls the only automatic replay that can repeat provider cost."""

    retry_unknown_model_call: bool = False
    abandon_after_exhaustion: bool = False


def strategy_identity(strategy: Any) -> tuple[str, str]:
    strategy_id = getattr(strategy, "strategy_id", None)
    if not isinstance(strategy_id, str) or not strategy_id:
        strategy_id = f"{type(strategy).__module__}.{type(strategy).__qualname__}"
    version = getattr(strategy, "strategy_version", "1")
    if not isinstance(version, str) or not version:
        raise RecoveryError("Loop strategy must expose a non-empty strategy_version")
    return strategy_id, version


def capability_fingerprints(
    registry: CapabilityRegistry,
    context: ExecutionContext,
) -> dict[str, str]:
    fingerprints: dict[str, str] = {}
    for projection in registry.list_visible(context):
        definition = registry.get(
            projection.capability_id,
            projection.capability_version,
            projection.action_id,
        )
        if definition is None:
            raise RecoveryError("visible capability disappeared from its Registry")
        key = f"{definition.capability_id}@{definition.capability_version}/{definition.action_id}"
        fingerprints[key] = digest_json(definition.to_dict())
    return dict(sorted(fingerprints.items()))


async def restore_observations(
    journal: RunJournalPort,
    *,
    run_id: str,
    events: tuple[EventEnvelope, ...],
    invocation_refs: tuple[str, ...],
) -> tuple[Observation, ...]:
    by_invocation: dict[str, EventEnvelope] = {}
    for event in events:
        if event.run_id != run_id:
            raise RecoveryError("observation Journal event belongs to another Run")
        invocation_id = event.invocation_id
        if invocation_id is None and isinstance(event.payload, dict):
            raw_id = event.payload.get("invocation_id")
            invocation_id = raw_id if isinstance(raw_id, str) else None
        if invocation_id is not None:
            by_invocation[invocation_id] = event

    child_observations: dict[str, ChildRunObservation] = {}
    for record in await journal.list_facts(run_id):
        fact = loop_fact_from_record(record)
        if isinstance(fact, ChildRunCompletedCommitted):
            child_observations[fact.observation.child_run_id] = fact.observation

    observations: list[Observation] = []
    for invocation_id in invocation_refs:
        child_observation = child_observations.get(invocation_id)
        if child_observation is not None:
            observations.append(_child_context_observation(child_observation))
            continue
        invocation = await journal.load_invocation(invocation_id)
        result = await journal.load_result(invocation_id)
        if invocation is not None and invocation.run_id != run_id:
            raise RecoveryError("checkpoint observation invocation belongs to another Run")
        if invocation is not None and result is not None:
            if result.invocation_id != invocation_id:
                raise RecoveryError("checkpoint observation result reference is inconsistent")
            observations.append(
                Observation.from_journal_result(
                    capability_id=invocation.capability_id,
                    action_id=invocation.action_id,
                    result=result,
                )
            )
            continue
        found_event = by_invocation.get(invocation_id)
        if (
            found_event is not None
            and found_event.event_type == EventType.TOOL_FAILED
            and found_event.payload.get("status") == ToolStatus.REJECTED.value
        ):
            capability_id = found_event.payload.get("capability_id")
            action_id = found_event.payload.get("action_id")
            error_code = found_event.payload.get("error_code")
            category = found_event.payload.get("error_category")
            if not (
                isinstance(capability_id, str)
                and capability_id
                and isinstance(action_id, str)
                and action_id
                and isinstance(error_code, str)
                and error_code
                and isinstance(category, str)
                and category
            ):
                raise RecoveryError("rejected tool event lacks its safe observation fields")
            observations.append(
                Observation.rejected(
                    invocation_id=invocation_id,
                    capability_id=capability_id,
                    action_id=action_id,
                    error_code=error_code,
                    error_category=ToolErrorCategory(category),
                )
            )
            continue
        raise RecoveryError(f"checkpoint observation {invocation_id!r} has no Journal result")
    return tuple(observations)


def _child_context_observation(child: ChildRunObservation) -> Observation:
    status = {
        "succeeded": ToolStatus.SUCCEEDED,
        "failed": ToolStatus.FAILED,
        "cancelled": ToolStatus.CANCELLED,
        "timed_out": ToolStatus.TIMED_OUT,
    }[child.status.value]
    error_category = {
        ToolStatus.FAILED: ToolErrorCategory.INTERNAL,
        ToolStatus.CANCELLED: ToolErrorCategory.CANCELLED,
        ToolStatus.TIMED_OUT: ToolErrorCategory.TIMEOUT,
    }
    result = ToolResult(
        invocation_id=child.child_run_id,
        status=status,
        output=child.to_dict() if status is ToolStatus.SUCCEEDED else None,
        error_category=error_category.get(status),
        error_code=child.safe_error_code,
    )
    return Observation.from_result(
        capability_id="harness.delegate",
        action_id="start_child",
        result=result,
    )


async def replay_newer_tool_facts(
    *,
    journal: RunJournalPort,
    run_id: str,
    checkpoint_sequence: int,
    events: tuple[EventEnvelope, ...],
    loop: LoopState,
    loop_engine: LoopEngine,
) -> LoopState:
    known_refs = set(loop.observation_refs)
    for event in events:
        if event.sequence is None or event.sequence <= checkpoint_sequence:
            continue
        if event.event_type == EventType.MODEL_COMPLETED:
            raise RecoveryError("Journal has a model response newer than its Checkpoint")
        if event.event_type not in {
            EventType.TOOL_COMPLETED,
            EventType.TOOL_FAILED,
            EventType.TOOL_RECONCILED,
        }:
            continue
        invocation_id = event.invocation_id
        if invocation_id is None:
            raw_id = event.payload.get("invocation_id")
            invocation_id = raw_id if isinstance(raw_id, str) else None
        if invocation_id is None or invocation_id in known_refs:
            continue
        if not loop.pending_proposals:
            raise RecoveryError("newer Journal tool result has no pending Loop proposal")
        model_call_id = event.model_call_id or loop.last_model_call_id
        if model_call_id is None:
            raise RecoveryError("newer Journal tool result lacks its model call reference")
        invocation = await journal.load_invocation(invocation_id)
        result = await journal.load_result(invocation_id)
        if invocation is None:
            if not (
                event.event_type == EventType.TOOL_FAILED
                and event.payload.get("status") == ToolStatus.REJECTED.value
            ):
                raise RecoveryError("newer Journal tool result has no matching Invocation")
            capability_id = event.payload.get("capability_id")
            action_id = event.payload.get("action_id")
            if not (
                isinstance(capability_id, str)
                and capability_id
                and isinstance(action_id, str)
                and action_id
            ):
                raise RecoveryError("rejected proposal event lacks its capability association")
            fact: ToolResultCommitted | ProposalRejectedCommitted = ProposalRejectedCommitted(
                fact_id=event.event_id,
                model_call_id=model_call_id,
                invocation_id=invocation_id,
                capability_id=capability_id,
                action_id=action_id,
                status=ToolStatus.REJECTED,
            )
        else:
            if invocation.run_id != run_id or invocation.invocation_id != invocation_id:
                raise RecoveryError("newer Journal Invocation belongs to another Run")
            if result is None or result.invocation_id != invocation_id:
                raise RecoveryError("newer Journal tool result has no matching stored result")
            if result.status is ToolStatus.UNKNOWN_OUTCOME:
                continue
            fact = ToolResultCommitted(
                fact_id=event.event_id,
                model_call_id=model_call_id,
                invocation_id=invocation_id,
                capability_id=invocation.capability_id,
                action_id=invocation.action_id,
                status=result.status,
            )
        loop = with_consumed_fact(loop_engine.apply(loop, fact).next_state, event.sequence)
        known_refs.add(invocation_id)
    return loop


__all__ = [
    "RecoveryPolicy",
    "capability_fingerprints",
    "replay_newer_tool_facts",
    "restore_observations",
    "strategy_identity",
]
