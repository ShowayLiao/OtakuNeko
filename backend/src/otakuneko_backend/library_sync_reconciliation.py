"""Reconciliation for the Library sync apply capability.

``library_sync_apply`` is a high-risk write whose effect is keyed by the same
``request_key`` the model already generated. When the tool call times out the Runtime
asks this reconciler instead of blindly retrying:

* a finished receipt (``completed``/``partial``) proves the import already ran, so the
  observation reports success with the same result envelope;
* a receipt that is still pending while the apply is running in this process is
  unknown, because the original execution may still be writing;
* a pending receipt whose apply is no longer running is reported as not applied, so
  the Runtime re-sends the same invocation and the service finishes the pending
  entries under the same operation instead of importing them twice.
"""

from __future__ import annotations

from typing import Any

from harness_adapters.business.definitions import LIBRARY_SYNC_APPLY_CAPABILITY_ID
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.tools import ToolInvocation
from otakuneko_backend.internal_api import collection_sync_result_payload
from otakuneko_services.collection_sync import CollectionSyncService
from otakuneko_services.contracts import ServiceError, ServiceRequestContext

APPLY_SCOPE = "library.sync.apply"
_APPLY_ARGUMENTS = frozenset({"preview_id", "plan_digest", "request_key"})


class LibrarySyncReconciler:
    """Query the import receipt carried by the invocation's request key."""

    def __init__(self, collection_sync: CollectionSyncService) -> None:
        self._collection_sync = collection_sync

    async def query_outcome(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ReconciliationObservation:
        arguments: dict[str, Any] = dict(invocation.arguments)
        preview_id = arguments.get("preview_id")
        request_key = arguments.get("request_key")
        if (
            not _authorized(invocation, context)
            or not arguments.keys() <= _APPLY_ARGUMENTS
            or not isinstance(preview_id, str)
            or not 1 <= len(preview_id) <= 128
            or not isinstance(request_key, str)
            or not 1 <= len(request_key) <= 128
        ):
            return _unknown(invocation)
        if self._collection_sync.is_import_active(request_key):
            # The original execution is still writing; its outcome is not decided yet.
            return _unknown(invocation)
        try:
            result = await self._collection_sync.get_import_result(
                _request_context(invocation, context),
                preview_id=preview_id,
                request_key=request_key,
            )
        except ServiceError as error:
            if error.code == "not_found":
                # The receipt is committed in the same operation as the merge, so a
                # missing receipt proves the import never started.
                return ReconciliationObservation(
                    invocation_id=invocation.invocation_id,
                    outcome=ReconciliationOutcome.CONFIRMED_NOT_APPLIED,
                )
            return _unknown(invocation)
        except Exception:
            return _unknown(invocation)
        if result.status == "pending":
            # The execution stopped with item receipts still pending. Re-delivery
            # resumes only those items, so report it as not applied.
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.CONFIRMED_NOT_APPLIED,
            )
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
            output={
                "ok": True,
                "data": collection_sync_result_payload(result),
                "error": None,
            },
        )


def _authorized(invocation: ToolInvocation, context: ExecutionContext) -> bool:
    return (
        invocation.capability_id == LIBRARY_SYNC_APPLY_CAPABILITY_ID
        and invocation.trusted_principal_id == context.principal_id
        and invocation.trusted_principal_kind == context.principal_kind
        and invocation.trusted_authorization_subject_ref == context.authorization_subject_ref
        and invocation.trusted_delegation_ref == context.delegation_ref
        and invocation.trusted_tenant_id == context.tenant_id
        and APPLY_SCOPE in invocation.trusted_scopes
        and APPLY_SCOPE in context.scopes
        and context.allows_capability(LIBRARY_SYNC_APPLY_CAPABILITY_ID)
    )


def _request_context(
    invocation: ToolInvocation, context: ExecutionContext
) -> ServiceRequestContext:
    return ServiceRequestContext(
        principal_id=context.principal_id,
        principal_kind=context.principal_kind,
        tenant_id=context.tenant_id,
        # Reading the receipt needs no write grant.
        scopes=frozenset({"sync.read"}),
        auth_method="internal_harness",
        session_ref=None,
        authorization_subject_ref=context.authorization_subject_ref,
        request_id=f"reconcile:{invocation.invocation_id}",
        delegation_ref=context.delegation_ref,
    )


def _unknown(invocation: ToolInvocation) -> ReconciliationObservation:
    return ReconciliationObservation(
        invocation_id=invocation.invocation_id,
        outcome=ReconciliationOutcome.UNKNOWN,
    )
