"""Stable whole-turn selection; callers have already authorized the sources."""

from collections.abc import Sequence

from harness_core.contracts.context import ContextMessage, MessageRole
from harness_core.contracts.session import validate_history_projection

SELECTION_POLICY_VERSION = "recent-turns-v1"


def history_turns(history: Sequence[ContextMessage]) -> tuple[tuple[ContextMessage, ...], ...]:
    validate_history_projection(tuple(history))
    turns: list[list[ContextMessage]] = []
    for message in history:
        if message.role is MessageRole.USER or not turns:
            turns.append([])
        turns[-1].append(message)
    return tuple(tuple(turn) for turn in turns)
