"""Validation helpers for adapter observations about uncertain tool effects."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from harness_core.contracts.codec import ContractError, payload_size
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.tools.validation import ToolArgumentException, validate_arguments


def normalize_reconciliation_observation(
    observation: object,
    *,
    invocation_id: str,
    output_schema: Mapping[str, Any],
    output_bounds: int,
) -> ReconciliationObservation:
    """Treat invalid or mismatched adapter data as unknown, never as success."""

    unknown = ReconciliationObservation(
        invocation_id=invocation_id,
        outcome=ReconciliationOutcome.UNKNOWN,
    )
    if (
        not isinstance(observation, ReconciliationObservation)
        or observation.invocation_id != invocation_id
    ):
        return unknown
    if observation.outcome is not ReconciliationOutcome.CONFIRMED_SUCCEEDED:
        return observation
    try:
        assert observation.output is not None
        validate_arguments(output_schema, observation.output)
        if payload_size(observation.output) > output_bounds:
            return unknown
    except (ContractError, ToolArgumentException):
        return unknown
    return observation


__all__ = ["normalize_reconciliation_observation"]
