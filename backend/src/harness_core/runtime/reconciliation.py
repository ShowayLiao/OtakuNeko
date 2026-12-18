"""Small Runtime-owned operations for durable reconciliation commands."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from harness_core.contracts.codec import digest_json
from harness_core.contracts.events import EventEnvelope, EventType
from harness_core.contracts.reconciliation import ReconcileInvocationCommand, ReconciliationOutcome
from harness_core.contracts.tools import ToolInvocation


def reconciliation_command_digest(command: ReconcileInvocationCommand) -> str:
    return digest_json(command.to_dict())


def next_reconciliation_attempt(invocation: ToolInvocation) -> ToolInvocation:
    """Increment an authorized retry while preserving its immutable invocation scope/key."""

    return replace(invocation, attempt=invocation.attempt + 1)


def confirmed_not_applied_needs_redelivery(
    events: Sequence[EventEnvelope],
    *,
    invocation_id: str,
) -> bool:
    """Return true only if no later tool intent was committed after confirmation."""

    last_reconciliation_index = -1
    last_tool_intent_index = -1
    confirmed_not_applied = False
    for index, event in enumerate(events):
        if event.invocation_id != invocation_id:
            continue
        if event.event_type == EventType.TOOL_INTENT:
            last_tool_intent_index = index
        elif event.event_type == EventType.TOOL_RECONCILED:
            last_reconciliation_index = index
            confirmed_not_applied = (
                event.payload.get("outcome") == ReconciliationOutcome.CONFIRMED_NOT_APPLIED.value
            )
    return confirmed_not_applied and last_reconciliation_index > last_tool_intent_index


__all__ = [
    "confirmed_not_applied_needs_redelivery",
    "next_reconciliation_attempt",
    "reconciliation_command_digest",
]
