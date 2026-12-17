"""Contracts for reconciling uncertain external tool effects."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .codec import (
    CURRENT_SCHEMA_VERSION,
    ContractValidationError,
    freeze_json_object,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_supported_version,
    to_jsonable,
)
from .session import CommandActor
from .tools import ToolResult, ToolStatus


class ReconciliationOutcome(StrEnum):
    CONFIRMED_SUCCEEDED = "confirmed_succeeded"
    CONFIRMED_NOT_APPLIED = "confirmed_not_applied"
    UNKNOWN = "unknown"


class ReconciliationSource(StrEnum):
    ADAPTER_QUERY = "adapter_query"
    MANUAL = "manual"


@dataclass(frozen=True, slots=True, kw_only=True)
class ReconciliationObservation:
    """Untrusted result-query observation returned by a tool adapter."""

    invocation_id: str
    outcome: ReconciliationOutcome
    output: Mapping[str, Any] | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.invocation_id, "invocation_id")
        if not isinstance(self.outcome, ReconciliationOutcome):
            raise ContractValidationError("outcome must be a ReconciliationOutcome")
        if self.outcome is ReconciliationOutcome.CONFIRMED_SUCCEEDED:
            if self.output is None:
                raise ContractValidationError("confirmed success requires output")
            normalized = ToolResult(
                invocation_id=self.invocation_id,
                status=ToolStatus.SUCCEEDED,
                output=require_mapping(self.output, "output"),
            )
            object.__setattr__(self, "output", normalized.output)
        elif self.output is not None:
            raise ContractValidationError("only confirmed success may carry output")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "invocation_id": self.invocation_id,
            "outcome": self.outcome.value,
            "output": None if self.output is None else to_jsonable(self.output),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ReconciliationObservation:
        reject_unknown_fields(data, {"schema_version", "invocation_id", "outcome", "output"})
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            invocation_id=data.get("invocation_id"),
            outcome=ReconciliationOutcome(data.get("outcome")),
            output=(
                None
                if data.get("output") is None
                else require_mapping(data.get("output"), "output")
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ReconcileInvocationCommand:
    """Owner-scoped manual reconciliation request; the Runtime owns its effect."""

    command_id: str
    expected_state_version: int
    actor: CommandActor
    run_id: str
    invocation_id: str
    outcome: ReconciliationOutcome | None = None
    output: Mapping[str, Any] | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("command_id", "run_id", "invocation_id"):
            require_non_empty_str(getattr(self, name), name)
        require_int(self.expected_state_version, "expected_state_version", minimum=1)
        if not isinstance(self.actor, CommandActor):
            raise ContractValidationError("actor must be a CommandActor")
        if self.outcome is not None and not isinstance(self.outcome, ReconciliationOutcome):
            raise ContractValidationError("outcome must be a ReconciliationOutcome or None")
        if self.output is not None:
            object.__setattr__(
                self,
                "output",
                freeze_json_object(require_mapping(self.output, "output"), label="output"),
            )
        if self.outcome is ReconciliationOutcome.CONFIRMED_SUCCEEDED:
            if self.output is None:
                raise ContractValidationError("confirmed success requires output")
            ToolResult(
                invocation_id=self.invocation_id,
                status=ToolStatus.SUCCEEDED,
                output=self.output,
            )
        elif self.output is not None:
            raise ContractValidationError("only confirmed success may carry output")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command_id": self.command_id,
            "expected_state_version": self.expected_state_version,
            "actor": self.actor.to_dict(),
            "run_id": self.run_id,
            "invocation_id": self.invocation_id,
            "outcome": None if self.outcome is None else self.outcome.value,
            "output": None if self.output is None else to_jsonable(self.output),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ReconcileInvocationCommand:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "command_id",
                "expected_state_version",
                "actor",
                "run_id",
                "invocation_id",
                "outcome",
                "output",
            },
        )
        raw_outcome = data.get("outcome")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            command_id=data.get("command_id"),
            expected_state_version=data.get("expected_state_version"),
            actor=CommandActor.from_dict(data.get("actor")),
            run_id=data.get("run_id"),
            invocation_id=data.get("invocation_id"),
            outcome=None if raw_outcome is None else ReconciliationOutcome(raw_outcome),
            output=(
                None
                if data.get("output") is None
                else require_mapping(data.get("output"), "output")
            ),
        )


__all__ = [
    "ReconcileInvocationCommand",
    "ReconciliationObservation",
    "ReconciliationOutcome",
    "ReconciliationSource",
]
