"""Runtime helpers for creating and revalidating invocation-bound approvals."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from harness_core.contracts.approval import (
    ApprovalDecision,
    ApprovalRequest,
    ApprovalReviewRecord,
    ApprovalStatus,
)
from harness_core.contracts.codec import format_utc, parse_utc
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.session import CommandActor
from harness_core.contracts.task_query import TaskQueryRecord, TaskQueryStatus
from harness_core.contracts.tools import CapabilityDefinition, ToolInvocation
from harness_core.policy.approval import approval_display_arguments
from harness_core.policy.digests import approval_digest, resource_digest

APPROVAL_TTL = timedelta(minutes=15)


class ApprovalValidationError(ValueError):
    """A pending approval no longer matches its original trusted invocation."""


class ApprovalCommandError(RuntimeError):
    """A trusted approval command does not match the pending Run request."""


class ApprovalReplayConflict(ApprovalCommandError):
    """An approval command id was reused with different content."""


def validate_approval_actor(
    approval: ApprovalRequest,
    actor: CommandActor,
    *,
    task_query: TaskQueryRecord | None = None,
) -> None:
    """Only the direct user represented by the authorization subject may decide."""

    task_binding_matches = True
    if approval.run_kind == "task":
        task_binding_matches = (
            task_query is not None
            and task_query.receipt.status is TaskQueryStatus.RUN_BOUND
            and task_query.receipt.query_id == approval.task_query_id
            and task_query.receipt.run_id == approval.run_id
            and task_query.authority.tenant_id == approval.tenant_id
            and task_query.authority.principal_id == approval.principal_id
            and task_query.authority.principal_kind == approval.principal_kind
            and task_query.authority.authorization_subject_ref == approval.authorization_subject_ref
            and task_query.authority.delegation_ref == approval.delegation_ref
        )
    parent_binding_matches = approval.run_kind != "child" or (
        actor.parent_run_id == approval.parent_run_id
        and actor.parent_step_id == approval.parent_step_id
    )
    if (
        not task_binding_matches
        or not parent_binding_matches
        or actor.principal_kind != "user"
        or actor.principal_id != approval.authorization_subject_ref
        or actor.authorization_subject_ref != approval.authorization_subject_ref
        or actor.delegation_ref is not None
        or actor.tenant_id != approval.tenant_id
        or actor.run_kind != approval.run_kind
        or actor.session_id != approval.session_id
        or actor.task_query_id != approval.task_query_id
    ):
        raise ApprovalCommandError("approval actor does not own the authorized subject")


def create_approval_request(
    *,
    approval_id: str,
    invocation: ToolInvocation,
    definition: CapabilityDefinition,
    context: ExecutionContext,
    now: datetime,
    capability_description: str | None = None,
    review: ApprovalReviewRecord | None = None,
) -> ApprovalRequest:
    now = now.astimezone(UTC)
    expiry = now + APPROVAL_TTL
    if context.deadline is not None:
        expiry = min(expiry, parse_utc(context.deadline))
    if expiry <= now:
        raise ApprovalValidationError("run deadline has passed")
    arguments = dict(invocation.arguments)
    safe_display = approval_display_arguments(arguments)
    normalized_description: str | None = None
    if capability_description is not None:
        stripped = capability_description.strip()
        if stripped:
            normalized_description = stripped if len(stripped) <= 1_000 else f"{stripped[:999]}…"
    return ApprovalRequest(
        approval_id=approval_id,
        run_id=context.run_id,
        invocation_id=invocation.invocation_id,
        principal_id=context.principal_id,
        principal_kind=context.principal_kind,
        authorization_subject_ref=context.authorization_subject_ref,
        delegation_ref=context.delegation_ref,
        tenant_id=context.tenant_id,
        session_id=context.session_id,
        run_kind=context.run_kind,
        task_query_id=context.task_query_id,
        parent_run_id=context.parent_run_id,
        parent_step_id=context.parent_step_id,
        capability_id=definition.capability_id,
        capability_version=definition.capability_version,
        action_id=definition.action_id,
        arguments_digest=approval_digest(arguments),
        resource_digest=resource_digest(arguments),
        policy_version=context.policy_version,
        requested_at=format_utc(now),
        expires_at=format_utc(expiry),
        display_arguments=safe_display,
        capability_description=normalized_description,
        review=review,
    )


def resolve_approval(
    approval: ApprovalRequest,
    *,
    decision: ApprovalDecision,
    actor_id: str,
    command_id: str,
    now: datetime,
) -> ApprovalRequest:
    if parse_utc(approval.expires_at) <= now.astimezone(UTC):
        target = ApprovalStatus.EXPIRED
    elif decision is ApprovalDecision.APPROVE:
        target = ApprovalStatus.APPROVED
    elif decision is ApprovalDecision.REJECT:
        target = ApprovalStatus.REJECTED
    else:
        target = ApprovalStatus.REVOKED
    return replace(
        approval,
        status=target,
        resolved_at=format_utc(now),
        resolved_by=actor_id,
        command_id=command_id,
    )


def expire_approval(
    approval: ApprovalRequest,
    *,
    now: datetime,
    actor_id: str = "runtime",
    command_id: str | None = None,
) -> ApprovalRequest:
    return replace(
        approval,
        status=ApprovalStatus.EXPIRED,
        resolved_at=format_utc(now),
        resolved_by=actor_id,
        command_id=command_id or f"system-expire:{approval.approval_id}",
    )


def validate_approval_binding(
    approval: ApprovalRequest,
    invocation: ToolInvocation,
    definition: CapabilityDefinition,
    context: ExecutionContext,
    *,
    now: datetime,
    check_expiry: bool = True,
) -> None:
    if approval.status is not ApprovalStatus.APPROVED:
        raise ApprovalValidationError("approval is not approved")
    if check_expiry and parse_utc(approval.expires_at) <= now.astimezone(UTC):
        raise ApprovalValidationError("approval has expired")
    if (
        approval.run_id != context.run_id
        or approval.invocation_id != invocation.invocation_id
        or approval.principal_id != context.principal_id
        or approval.principal_kind != context.principal_kind
        or approval.authorization_subject_ref != context.authorization_subject_ref
        or approval.delegation_ref != context.delegation_ref
        or approval.tenant_id != context.tenant_id
        or approval.run_kind != context.run_kind
        or approval.session_id != context.session_id
        or approval.task_query_id != context.task_query_id
        or approval.parent_run_id != context.parent_run_id
        or approval.parent_step_id != context.parent_step_id
        or invocation.run_id != context.run_id
        or invocation.trusted_principal_id != context.principal_id
        or invocation.trusted_principal_kind != context.principal_kind
        or invocation.trusted_authorization_subject_ref != context.authorization_subject_ref
        or invocation.trusted_delegation_ref != context.delegation_ref
        or invocation.trusted_tenant_id != context.tenant_id
    ):
        raise ApprovalValidationError("approval subject or invocation does not match")
    if (
        approval.capability_id != definition.capability_id
        or approval.capability_version != definition.capability_version
        or approval.action_id != definition.action_id
        or approval.policy_version != context.policy_version
        or invocation.capability_id != definition.capability_id
        or invocation.capability_version != definition.capability_version
        or invocation.action_id != definition.action_id
        or invocation.approval_ref != approval.approval_id
    ):
        raise ApprovalValidationError("approval capability or policy binding changed")
    arguments = dict(invocation.arguments)
    if approval.arguments_digest != approval_digest(
        arguments
    ) or approval.resource_digest != resource_digest(arguments):
        raise ApprovalValidationError("approval arguments or resource binding changed")


__all__ = [
    "APPROVAL_TTL",
    "ApprovalCommandError",
    "ApprovalReplayConflict",
    "ApprovalValidationError",
    "create_approval_request",
    "expire_approval",
    "resolve_approval",
    "validate_approval_actor",
    "validate_approval_binding",
]
