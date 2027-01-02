"""Map trusted Harness identity into a narrow token-provider request."""

from __future__ import annotations

from dataclasses import dataclass

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import ToolInvocation

READ_SCOPES = frozenset({"catalog.read", "library.read", "progress.read"})
# Library sync tools carry their own delegated grant. Forward only the grant that the
# invoked capability actually requires: the MCP server turns it into the narrow service
# scopes (sync.read/sync.write) for that one tool call.
SYNC_SCOPE_BY_CAPABILITY = {
    "otakuneko.library_sync_preview": "library.sync.preview",
    "otakuneko.library_sync_apply": "library.sync.apply",
}
# Personal Goal/Schedule reads carry their own narrow scopes so neither business
# read scopes nor personal read scopes cross server boundaries.
PERSONAL_READ_SCOPE_BY_CAPABILITY = {
    "otakuneko.personal_goal_list": "personal.goal.read",
    "otakuneko.personal_goal_get": "personal.goal.read",
    "otakuneko.personal_goal_overdue": "personal.goal.read",
    "otakuneko.personal_schedule_list": "personal.schedule.read",
    "otakuneko.personal_schedule_get": "personal.schedule.read",
    "otakuneko.personal_schedule_upcoming": "personal.schedule.read",
}
# Controlled local writes have their own delegated grants too. Only the invoked
# capability's write grant is forwarded, and only for an internal Harness token.
WRITE_SCOPE_BY_CAPABILITY = {
    "otakuneko.library_collect": "library.collect",
    "otakuneko.library_add": "library.item.write",
    "otakuneko.library_update": "library.item.write",
    "otakuneko.library_remove": "library.item.write",
    "otakuneko.progress_record": "progress.record.write",
    "otakuneko.progress_set_units": "progress.record.write",
    "otakuneko.progress_delete": "progress.record.write",
    "otakuneko.plan_create": "calendar.plan.write",
    "otakuneko.plan_update": "calendar.plan.write",
    "otakuneko.plan_delete": "calendar.plan.write",
    "otakuneko.calendar_create": "calendar.event.write",
    "otakuneko.calendar_update": "calendar.event.write",
    "otakuneko.calendar_cancel": "calendar.event.write",
    "otakuneko.personal_goal_create": "personal.goal.write",
    "otakuneko.personal_goal_update": "personal.goal.write",
    "otakuneko.personal_schedule_create": "personal.schedule.write",
    "otakuneko.personal_schedule_update": "personal.schedule.write",
    "otakuneko.personal_schedule_cancel": "personal.schedule.write",
}


class MCPIdentityMappingError(ValueError):
    """The invocation's trusted identity binding does not match its context."""


@dataclass(frozen=True, slots=True)
class MCPIdentityBinding:
    principal_id: str
    principal_kind: str
    authorization_subject_ref: str
    tenant_id: str
    delegation_ref: str | None
    scopes: frozenset[str]
    run_id: str


def map_invocation_identity(
    invocation: ToolInvocation, context: ExecutionContext
) -> MCPIdentityBinding:
    if (
        invocation.run_id != context.run_id
        or invocation.trusted_principal_id != context.principal_id
        or invocation.trusted_principal_kind != context.principal_kind
        or invocation.trusted_authorization_subject_ref != context.authorization_subject_ref
        or invocation.trusted_delegation_ref != context.delegation_ref
        or invocation.trusted_tenant_id != context.tenant_id
        or invocation.trusted_scopes != context.scopes
    ):
        raise MCPIdentityMappingError("invocation identity does not match trusted context")

    subject = context.authorization_subject_ref
    if context.principal_kind == "user":
        if not subject:
            raise MCPIdentityMappingError("user identity has no authorization subject")
        if context.delegation_ref is None and subject != context.principal_id:
            raise MCPIdentityMappingError("invalid direct-user identity binding")
    elif context.principal_kind == "system":
        if not subject or not context.delegation_ref:
            raise MCPIdentityMappingError("system identity requires a current delegation")
    else:
        raise MCPIdentityMappingError("unsupported principal kind")

    sync_scope = SYNC_SCOPE_BY_CAPABILITY.get(invocation.capability_id)
    write_scope = WRITE_SCOPE_BY_CAPABILITY.get(invocation.capability_id)
    personal_read_scope = PERSONAL_READ_SCOPE_BY_CAPABILITY.get(invocation.capability_id)
    if write_scope is not None:
        scopes = context.scopes & {write_scope}
        if not scopes:
            raise MCPIdentityMappingError("no delegated write scope is available")
    elif sync_scope is not None:
        scopes = context.scopes & {sync_scope}
        if not scopes:
            raise MCPIdentityMappingError("no delegated sync scope is available")
    elif personal_read_scope is not None:
        scopes = context.scopes & {personal_read_scope}
        if not scopes:
            raise MCPIdentityMappingError("no personal read scope is available")
    else:
        scopes = context.scopes & READ_SCOPES
        if not scopes:
            raise MCPIdentityMappingError("no read-only business scope is available")
    return MCPIdentityBinding(
        principal_id=context.principal_id,
        principal_kind=context.principal_kind,
        authorization_subject_ref=subject,
        tenant_id=context.tenant_id,
        delegation_ref=context.delegation_ref,
        scopes=scopes,
        run_id=context.run_id,
    )


__all__ = ["MCPIdentityBinding", "MCPIdentityMappingError", "map_invocation_identity"]
