"""Pure validation and budget settlement rules for durable Run recovery."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from harness_core.contracts.execution import ExecutionContext, RunBudget, RunState
from harness_core.state.checkpoint import RunCheckpoint


class RecoveryError(RuntimeError):
    """The durable facts do not support a safe automatic resume."""


def validate_checkpoint_authority(
    checkpoint: RunCheckpoint,
    state: RunState,
    context: ExecutionContext,
    *,
    strategy_id: str,
    strategy_version: str,
    capability_hashes: Mapping[str, str],
) -> None:
    checkpoint.verify_integrity()
    if checkpoint.run_id != state.run_id or context.run_id != state.run_id:
        raise RecoveryError("checkpoint, Journal, and ExecutionContext run IDs must match")
    if checkpoint.state_version > state.state_version:
        raise RecoveryError("checkpoint is newer than the authoritative Journal state")
    if checkpoint.last_durable_sequence > state.last_durable_sequence:
        raise RecoveryError("checkpoint sequence is newer than the authoritative Journal")
    if checkpoint.state_version == state.state_version:
        if checkpoint.last_durable_sequence != state.last_durable_sequence:
            raise RecoveryError("checkpoint sequence does not match the authoritative Journal")
        if checkpoint.budget_snapshot != state.budget_snapshot:
            raise RecoveryError("checkpoint budget does not match the authoritative Journal")
        if checkpoint.pending_invocation_ref != state.pending_invocation_ref:
            raise RecoveryError("checkpoint pending invocation does not match the Journal")
        if checkpoint.pending_approval_ref != state.pending_approval_ref:
            raise RecoveryError("checkpoint pending approval does not match the Journal")
        if checkpoint.pending_child_intent_ref != state.pending_child_intent_ref:
            raise RecoveryError("checkpoint pending child intent does not match the Journal")
        if checkpoint.pending_question_ref != state.pending_question_ref:
            raise RecoveryError("checkpoint pending question does not match the Journal")
    if state.policy_version is None or checkpoint.policy_version != state.policy_version:
        raise RecoveryError("checkpoint policy version does not match the Journal")
    if context.policy_version != state.policy_version:
        raise RecoveryError("current policy version differs from the Run policy version")
    if checkpoint.deadline != state.deadline or context.deadline != state.deadline:
        raise RecoveryError("recovery must retain the original absolute Run deadline")
    if checkpoint.strategy_id != strategy_id or checkpoint.strategy_version != strategy_version:
        raise RecoveryError("Loop strategy version changed since the checkpoint")
    # WEB-R1: removing a capability since the checkpoint is a narrowing of
    # authority, not a change of the frozen Run contract. The user can revoke a
    # deployment while a Run is waiting (for instance pausing web retrieval), and
    # the crash-safe recovery path still re-validates every pending Invocation
    # and approval against the current ExecutionContext before anything runs.
    # Adding or altering a visible capability remains a contract change.
    recorded_hashes = dict(checkpoint.capability_hashes)
    current_hashes = dict(capability_hashes)
    for capability_id, recorded_hash in recorded_hashes.items():
        current_hash = current_hashes.get(capability_id)
        if current_hash is not None and current_hash != recorded_hash:
            raise RecoveryError("visible capability definitions changed since the checkpoint")
    for capability_id in current_hashes:
        if capability_id not in recorded_hashes:
            raise RecoveryError("visible capability definitions changed since the checkpoint")


def settle_unknown_model_call(budget: RunBudget) -> RunBudget:
    if budget.reserved_model_calls < 1:
        raise RecoveryError("unknown model call has no reserved budget")
    if budget.schema_version.startswith("1."):
        return replace(
            budget,
            used_model_calls=budget.used_model_calls + 1,
            reserved_model_calls=budget.reserved_model_calls - 1,
            reserved_input_tokens=0,
            reserved_output_tokens=0,
        )
    return replace(
        budget,
        used_model_calls=budget.used_model_calls + 1,
        reserved_model_calls=budget.reserved_model_calls - 1,
        estimated_unknown_input_tokens=(
            budget.estimated_unknown_input_tokens + budget.reserved_input_tokens
        ),
        estimated_unknown_output_tokens=(
            budget.estimated_unknown_output_tokens + budget.reserved_output_tokens
        ),
        reserved_input_tokens=0,
        reserved_output_tokens=0,
        reserved_token_estimator_version=None,
    )


def settle_unknown_tool_call(budget: RunBudget) -> RunBudget:
    if budget.reserved_tool_calls < 1:
        raise RecoveryError("unknown tool call has no reserved budget")
    return replace(
        budget,
        used_tool_calls=budget.used_tool_calls + 1,
        reserved_tool_calls=budget.reserved_tool_calls - 1,
    )


__all__ = [
    "RecoveryError",
    "settle_unknown_model_call",
    "settle_unknown_tool_call",
    "validate_checkpoint_authority",
]
