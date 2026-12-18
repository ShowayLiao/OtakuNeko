"""Versioned child Run requests, durable intents, observations, and scope derivation."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from harness_core.contracts.codec import (
    ContractValidationError,
    check_payload_limit,
    format_utc,
    freeze_json_object,
    parse_utc,
    reject_unknown_fields,
    require_mapping,
    require_non_empty_str,
    require_supported_version,
    to_jsonable,
)
from harness_core.contracts.execution import (
    TERMINAL_RUN_STATUSES,
    ExecutionContext,
    RunBudget,
    RunStatus,
)
from harness_core.contracts.models import ToolProposal
from harness_core.contracts.profile import Profile, ProfileRef

CHILD_RUN_CAPABILITY_ID = "harness.delegate"
CHILD_RUN_ACTION_ID = "start_child"


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildRunRequest:
    """Untrusted model proposal data; it contains no authority or resource limits."""

    profile_ref: ProfileRef
    input_text: str

    def __post_init__(self) -> None:
        if not isinstance(self.profile_ref, ProfileRef):
            raise ContractValidationError("profile_ref must be a ProfileRef")
        require_non_empty_str(self.input_text, "child input_text")
        check_payload_limit(self.to_dict(), limit=65_536, label="child request")

    def to_dict(self) -> dict[str, Any]:
        return {"profile_ref": self.profile_ref.to_dict(), "input_text": self.input_text}

    @classmethod
    def from_proposal(cls, proposal: ToolProposal) -> ChildRunRequest:
        if (
            proposal.capability_id != CHILD_RUN_CAPABILITY_ID
            or proposal.action_id != CHILD_RUN_ACTION_ID
        ):
            raise ContractValidationError("proposal is not a Child Run request")
        arguments = require_mapping(proposal.arguments, "child proposal arguments")
        reject_unknown_fields(arguments, {"profile_id", "profile_version", "input_text"})
        return cls(
            profile_ref=ProfileRef(
                profile_id=require_non_empty_str(arguments.get("profile_id"), "profile_id"),
                version=require_non_empty_str(arguments.get("profile_version"), "profile_version"),
            ),
            input_text=require_non_empty_str(arguments.get("input_text"), "input_text"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildRunIntent:
    """Durable stable association between a parent proposal and one child Run."""

    intent_id: str
    parent_run_id: str
    parent_step_id: str
    model_call_id: str
    proposal_id: str
    child_run_id: str
    profile_id: str
    profile_version: str
    input_text: str
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in (
            "intent_id",
            "parent_run_id",
            "parent_step_id",
            "model_call_id",
            "proposal_id",
            "child_run_id",
            "profile_id",
            "profile_version",
            "input_text",
        ):
            require_non_empty_str(getattr(self, name), name)
        if self.parent_run_id == self.child_run_id:
            raise ContractValidationError("a Run cannot be its own child")
        check_payload_limit(self.to_dict(), limit=65_536, label="ChildRunIntent")

    @property
    def profile_ref(self) -> ProfileRef:
        return ProfileRef(profile_id=self.profile_id, version=self.profile_version)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "intent_id": self.intent_id,
            "parent_run_id": self.parent_run_id,
            "parent_step_id": self.parent_step_id,
            "model_call_id": self.model_call_id,
            "proposal_id": self.proposal_id,
            "child_run_id": self.child_run_id,
            "profile_id": self.profile_id,
            "profile_version": self.profile_version,
            "input_text": self.input_text,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ChildRunIntent:
        values = require_mapping(data, "ChildRunIntent")
        reject_unknown_fields(
            values,
            {
                "schema_version",
                "intent_id",
                "parent_run_id",
                "parent_step_id",
                "model_call_id",
                "proposal_id",
                "child_run_id",
                "profile_id",
                "profile_version",
                "input_text",
            },
        )
        return cls(**values)


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildRunObservation:
    child_run_id: str
    profile_ref: ProfileRef
    status: RunStatus
    output: Any = None
    safe_error_code: str | None = None
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.child_run_id, "child_run_id")
        if not isinstance(self.profile_ref, ProfileRef):
            raise ContractValidationError("profile_ref must be a ProfileRef")
        if not isinstance(self.status, RunStatus):
            raise ContractValidationError("status must be a RunStatus")
        if self.status not in TERMINAL_RUN_STATUSES:
            raise ContractValidationError("ChildRunObservation must describe a terminal Run")
        if self.safe_error_code is not None:
            require_non_empty_str(self.safe_error_code, "safe_error_code")
        if self.status is RunStatus.SUCCEEDED and self.safe_error_code is not None:
            raise ContractValidationError("successful child observation cannot have an error code")
        output = self.output
        if output is not None:
            output = freeze_json_object({"value": output}, label="child observation output")[
                "value"
            ]
            object.__setattr__(self, "output", output)
        check_payload_limit(self.to_dict(), limit=65_536, label="ChildRunObservation")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "child_run_id": self.child_run_id,
            "profile_ref": self.profile_ref.to_dict(),
            "status": self.status.value,
            "output": to_jsonable(self.output),
            "safe_error_code": self.safe_error_code,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ChildRunObservation:
        values = require_mapping(data, "ChildRunObservation")
        reject_unknown_fields(
            values,
            {
                "schema_version",
                "child_run_id",
                "profile_ref",
                "status",
                "output",
                "safe_error_code",
            },
        )
        return cls(
            schema_version=values.get("schema_version", "1.0"),
            child_run_id=require_non_empty_str(values.get("child_run_id"), "child_run_id"),
            profile_ref=ProfileRef.from_dict(
                require_mapping(values.get("profile_ref"), "profile_ref")
            ),
            status=RunStatus(require_non_empty_str(values.get("status"), "status")),
            output=values.get("output"),
            safe_error_code=values.get("safe_error_code"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildRunScope:
    context: ExecutionContext
    budget: RunBudget
    source_allowlist: frozenset[str]
    depth: int


def _minimum_budget(*budgets: RunBudget | None, parent: RunBudget) -> RunBudget:
    limits = tuple(budget for budget in budgets if budget is not None)

    def min_optional(name: str, parent_value: int | None) -> int | None:
        values = [getattr(budget, name) for budget in limits]
        values.append(parent_value)
        finite = [value for value in values if value is not None]
        return min(finite) if finite else None

    max_model_calls = min_optional("max_model_calls", parent.remaining_model_calls)
    max_tool_calls = min_optional("max_tool_calls", parent.remaining_tool_calls)
    max_steps = min_optional("max_steps", parent.remaining_steps)
    return RunBudget(
        max_model_calls=max_model_calls,
        max_tool_calls=max_tool_calls,
        max_steps=max_steps,
        max_input_tokens=min_optional("max_input_tokens", parent.remaining_input_tokens),
        max_output_tokens=min_optional("max_output_tokens", parent.remaining_output_tokens),
        schema_version=(
            "3.0"
            if max_model_calls is None or max_tool_calls is None or max_steps is None
            else "2.0"
        ),
    )


def derive_child_scope(
    parent: ExecutionContext,
    *,
    parent_profile: Profile,
    child_profile: Profile,
    child_run_id: str,
    parent_step_id: str,
    parent_budget: RunBudget,
    child_deadline_limit: str | None = None,
) -> ChildRunScope:
    """Derive a child Context with only profile/parent authority intersections."""

    delegation = parent_profile.child_delegation
    if child_profile.ref not in delegation.allowed_profiles:
        raise ContractValidationError("child Profile is not allowed by the trusted parent Profile")
    if parent.run_kind == "child" and not delegation.allow_recursive:
        raise ContractValidationError("recursive child delegation is not allowed")
    depth = parent.child_depth + 1
    if depth > delegation.max_depth:
        raise ContractValidationError("child depth exceeds the trusted Profile limit")

    capabilities = (
        parent.capability_allowlist
        & parent_profile.capability_allowlist
        & delegation.capability_allowlist
        & child_profile.capability_allowlist
    )
    if not child_profile.required_capabilities <= capabilities:
        raise ContractValidationError(
            "child Profile requires a capability outside the parent scope"
        )
    parent_sources = parent.source_allowlist
    if parent.run_kind != "child" and not parent_sources:
        parent_sources = parent_profile.context_policy.source_allowlist
    sources = (
        parent_sources
        & parent_profile.context_policy.source_allowlist
        & delegation.source_allowlist
        & child_profile.context_policy.source_allowlist
    )
    budget = _minimum_budget(
        delegation.budget_limit,
        child_profile.budget_limit,
        parent=parent_budget,
    )
    deadline = parent.deadline
    if child_deadline_limit is not None:
        child_deadline_limit = format_utc(parse_utc(child_deadline_limit, "child_deadline_limit"))
        if deadline is None or parse_utc(child_deadline_limit) < parse_utc(deadline):
            deadline = child_deadline_limit
    context = replace(
        parent,
        run_kind="child",
        run_id=require_non_empty_str(child_run_id, "child_run_id"),
        session_id=None,
        task_query_id=None,
        parent_run_id=parent.run_id,
        parent_step_id=require_non_empty_str(parent_step_id, "parent_step_id"),
        child_depth=depth,
        profile_id=child_profile.profile_id,
        profile_version=child_profile.version,
        capability_allowlist=frozenset(capabilities),
        source_allowlist=frozenset(sources),
        deadline=deadline,
    )
    return ChildRunScope(
        context=context,
        budget=budget,
        source_allowlist=frozenset(sources),
        depth=depth,
    )


__all__ = [
    "CHILD_RUN_ACTION_ID",
    "CHILD_RUN_CAPABILITY_ID",
    "ChildRunIntent",
    "ChildRunObservation",
    "ChildRunRequest",
    "ChildRunScope",
    "derive_child_scope",
]
