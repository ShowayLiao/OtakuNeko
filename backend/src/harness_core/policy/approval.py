"""Approval policy classification and safe fixed-argument display projection."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from harness_core.contracts.approval import APPROVAL_DISPLAY_SENSITIVE_KEY_FRAGMENTS
from harness_core.contracts.events import strip_sensitive_payload_fields
from harness_core.contracts.tools import CapabilityDefinition, EffectClass, RiskClass
from harness_core.policy.digests import canonical_approval_json


def requires_human_approval(definition: CapabilityDefinition) -> bool:
    # INTERACTION capabilities are served by the Runtime itself and never reach
    # an external tool port; their suspension is the user's approval-equivalent
    # step, so they must not additionally require an operator approval.
    if definition.effect_class is EffectClass.INTERACTION:
        return False
    return (
        definition.approval_policy_ref is not None
        or definition.effect_class is not EffectClass.READ
        or definition.risk_class is RiskClass.HIGH
    )


def approval_display_arguments(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Project the exact bound parameters with sensitive-key fields removed."""

    canonical_approval_json(arguments)
    projected = _redact_display(strip_sensitive_payload_fields(dict(arguments)))
    if not isinstance(projected, dict):
        raise ValueError("approval arguments must be an object")
    return projected


def _redact_display(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _redact_display(item)
            for key, item in value.items()
            if not any(
                fragment in key.lower() for fragment in APPROVAL_DISPLAY_SENSITIVE_KEY_FRAGMENTS
            )
        }
    if isinstance(value, (list, tuple)):
        return [_redact_display(item) for item in value]
    return value


__all__ = ["approval_display_arguments", "requires_human_approval"]
