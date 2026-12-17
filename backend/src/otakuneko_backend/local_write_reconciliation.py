"""Reconciliation for the controlled local write capabilities.

Every local write claims an idempotency reservation in the same database
transaction that commits its effect, so the receipt is authoritative when the
Runtime loses the tool outcome:

* no receipt: the write never reached its effect, report ``CONFIRMED_NOT_APPLIED``
  and let the Runtime decide about a retry;
* a ``completed`` receipt: the effect committed together with the stored result,
  so report ``CONFIRMED_SUCCEEDED`` with the same envelope the tool returns;
* a receipt that is still ``in_progress``: the original execution may still be
  writing, so the outcome stays unknown.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from harness_adapters.business.definitions import (
    BUSINESS_WRITE_CAPABILITY_IDS,
    CAPABILITIES_BY_ID,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.tools import ReconciliationMode, ToolInvocation
from otakuneko_services.ports import RepositorySet

# Tool capability -> the idempotency action its use case claims.
_WRITE_ACTIONS = {
    "otakuneko.library_add": "library.add_or_update",
    "otakuneko.library_collect": "library.add_or_update",
    "otakuneko.library_update": "library.update",
    "otakuneko.library_remove": "library.remove",
    "otakuneko.progress_record": "progress.put",
    "otakuneko.progress_set_units": "progress.set_unit_states",
    "otakuneko.progress_delete": "progress.delete",
    "otakuneko.plan_create": "plan.create",
    "otakuneko.plan_update": "plan.update",
    "otakuneko.plan_delete": "plan.delete",
    "otakuneko.calendar_create": "calendar.create_user_event",
    "otakuneko.calendar_update": "calendar.update_entry",
    "otakuneko.calendar_cancel": "calendar.cancel_entry",
}

# Capabilities whose stored result is the written entity under a named key.
_ENTITY_WRAPPERS = {
    "otakuneko.library_add": "library_item",
    "otakuneko.library_update": "library_item",
    "otakuneko.progress_record": "progress",
    "otakuneko.progress_set_units": "progress",
    "otakuneko.plan_create": "media_plan",
    "otakuneko.plan_update": "media_plan",
    "otakuneko.calendar_create": "calendar_entry",
    "otakuneko.calendar_update": "calendar_entry",
    "otakuneko.calendar_cancel": "calendar_entry",
}

# Capabilities whose stored result is ``{flag: True}``; the tool also echoes the
# identifiers from the original arguments.
_DELETIONS = {
    "otakuneko.library_remove": ("removed", ("media_id",)),
    "otakuneko.progress_delete": ("deleted", ("media_id", "unit_kind")),
    "otakuneko.plan_delete": ("deleted", ("plan_id",)),
}

# ``library_collect`` stores the created library item; the materialization
# metadata of its tool envelope is not part of the receipt.
_LIBRARY_COLLECT = "otakuneko.library_collect"
_COLLECT_LIBRARY_ITEM_FIELDS = (
    "library_item_id",
    "media_id",
    "status",
    "rating",
    "tags",
    "revision",
    "created_at",
    "updated_at",
    "media_title",
    "media_type",
    "entity_kind",
    "custom_title",
    "cover_url",
    "progress",
    "community_rating",
    "display_title",
    "bangumi_id",
    "pinned",
)


class LocalWriteReconciler:
    """Answer "did the unresolved local write apply?" from its idempotency receipt."""

    def __init__(self, repositories: RepositorySet) -> None:
        self._repositories = repositories

    async def query_outcome(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ReconciliationObservation:
        capability_id = invocation.capability_id
        action = _WRITE_ACTIONS.get(capability_id)
        request_key = invocation.arguments.get("request_key")
        if (
            action is None
            or not _authorized(invocation, context)
            or not isinstance(request_key, str)
            or not 1 <= len(request_key) <= 128
        ):
            return _unknown(invocation)
        try:
            with self._repositories.transaction() as transaction:
                record = transaction.get_idempotency(
                    context.tenant_id,
                    context.principal_id,
                    context.authorization_subject_ref,
                    context.delegation_ref,
                    action,
                    request_key,
                )
        except Exception:
            return _unknown(invocation)
        if record is None:
            # The reservation is committed before the effect, so a missing receipt
            # proves the write never applied.
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.CONFIRMED_NOT_APPLIED,
            )
        if record.get("status") != "completed":
            return _unknown(invocation)
        result = _stored_result(record.get("result_json"))
        data = (
            _tool_data(capability_id, result, invocation.arguments) if result is not None else None
        )
        if data is None:
            return _unknown(invocation)
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
            output={"ok": True, "data": data, "error": None},
        )


def _authorized(invocation: ToolInvocation, context: ExecutionContext) -> bool:
    definition = CAPABILITIES_BY_ID.get(invocation.capability_id)
    if (
        definition is None
        or definition.reconciliation_mode is not ReconciliationMode.QUERY
        or invocation.capability_id not in BUSINESS_WRITE_CAPABILITY_IDS
    ):
        return False
    scope = definition.permission_requirements[0]
    return (
        invocation.trusted_principal_id == context.principal_id
        and invocation.trusted_principal_kind == context.principal_kind
        and invocation.trusted_authorization_subject_ref == context.authorization_subject_ref
        and invocation.trusted_delegation_ref == context.delegation_ref
        and invocation.trusted_tenant_id == context.tenant_id
        and scope in invocation.trusted_scopes
        and scope in context.scopes
        and context.allows_capability(invocation.capability_id)
    )


def _stored_result(value: object) -> Any:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            return None
        return decoded if isinstance(decoded, dict) else None
    return None


def _tool_data(
    capability_id: str,
    result: dict[str, Any],
    arguments: Mapping[str, Any],
) -> dict[str, Any] | None:
    if capability_id == _LIBRARY_COLLECT:
        return _collect_data(result)
    wrapper = _ENTITY_WRAPPERS.get(capability_id)
    if wrapper is not None:
        return {wrapper: result} if result else None
    deletion = _DELETIONS.get(capability_id)
    if deletion is None:
        return None
    flag, echoed = deletion
    if result.get(flag) is not True:
        return None
    data: dict[str, Any] = {flag: True}
    for field in echoed:
        value = arguments.get(field)
        if not isinstance(value, str) or not value:
            return None
        data[field] = value
    return data


def _collect_data(result: dict[str, Any]) -> dict[str, Any] | None:
    """Rebuild the ``library_collect`` envelope from its stored library item."""

    media_id = result.get("media_id")
    library_item_id = result.get("library_item_id")
    if not isinstance(media_id, str) or not media_id:
        return None
    if not isinstance(library_item_id, str) or not library_item_id:
        return None
    return {
        "media_id": media_id,
        "library_item_id": library_item_id,
        "library_item": {field: result.get(field) for field in _COLLECT_LIBRARY_ITEM_FIELDS},
    }


def _unknown(invocation: ToolInvocation) -> ReconciliationObservation:
    return ReconciliationObservation(
        invocation_id=invocation.invocation_id,
        outcome=ReconciliationOutcome.UNKNOWN,
    )
