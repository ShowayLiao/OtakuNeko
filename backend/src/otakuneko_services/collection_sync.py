from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from otakuneko_services.account_sync import AccountSyncService, RemoteSnapshot
from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.media_merge import (
    MediaMergeService,
    MergeChoice,
    MergePreview,
    MergePreviewField,
    MergeReceipt,
)

IMPORT_ONLY_STRATEGY = "import_only"
MAPPING_FIELD = "__mapping__"
LIBRARY_ITEM_FIELD = "__library_item__"
REMOTE_PRESENCE_FIELD = "__remote_presence__"
SECTION_IMPORTABLE = "importable"
SECTION_DIFFERENCES = "differences"
SECTION_MANUAL = "manual"
SECTIONS = frozenset({SECTION_IMPORTABLE, SECTION_DIFFERENCES, SECTION_MANUAL})


class PreviewField(Protocol):
    @property
    def item_id(self) -> str: ...

    @property
    def snapshot_item_id(self) -> str: ...

    @property
    def external_id(self) -> str: ...

    @property
    def media_id(self) -> str | None: ...

    @property
    def field(self) -> str: ...

    @property
    def classification(self) -> str: ...

    @property
    def local_value(self) -> Any: ...

    @property
    def remote_value(self) -> Any: ...

    @property
    def permitted_choices(self) -> tuple[str, ...]: ...


class Preview(Protocol):
    @property
    def completeness(self) -> str: ...

    @property
    def fields(self) -> tuple[PreviewField, ...]: ...


@dataclass(frozen=True, slots=True)
class CollectionSyncSummary:
    completeness: str
    importable_items: int
    manual_items: int
    unchanged_fields: int
    existing_items: int = 0


@dataclass(frozen=True, slots=True)
class CollectionSyncPreview:
    snapshot: RemoteSnapshot
    preview: MergePreview
    summary: CollectionSyncSummary


@dataclass(frozen=True, slots=True)
class CollectionSyncPlanItem:
    item_id: str
    snapshot_item_id: str
    media_id: str | None
    title: str | None
    fields: tuple[str, ...]
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CollectionSyncDifference:
    item_id: str
    snapshot_item_id: str
    media_id: str | None
    title: str | None
    field: str
    classification: str
    local_value: Any
    remote_value: Any


@dataclass(frozen=True, slots=True)
class CollectionSyncPlan:
    preview_id: str
    snapshot_id: str
    preview_digest: str
    plan_digest: str
    strategy: str
    completeness: str
    importable: tuple[CollectionSyncPlanItem, ...]
    differences: tuple[CollectionSyncDifference, ...]
    manual: tuple[CollectionSyncPlanItem, ...]
    choices: tuple[MergeChoice, ...]
    summary: CollectionSyncSummary


@dataclass(frozen=True, slots=True)
class CollectionSyncResult:
    operation_id: str
    preview_id: str
    status: str
    imported_items: int
    skipped_items: int
    failed_items: int
    pending_items: int
    total_items: int


class CollectionSyncService:
    def __init__(self, account_sync: AccountSyncService, media_merge: MediaMergeService) -> None:
        self.account_sync = account_sync
        self.media_merge = media_merge
        # Request keys whose apply is executing in this process.  A pending receipt
        # whose key is not in this set belongs to an execution that has stopped, so
        # continuing it cannot race the original writer.
        self._active_imports: set[str] = set()

    def is_import_active(self, request_key: str) -> bool:
        """Whether an apply for ``request_key`` is still running in this process."""
        return request_key in self._active_imports

    async def create_preview(
        self,
        context: ServiceRequestContext,
        *,
        binding_id: str,
        request_key: str,
    ) -> CollectionSyncPreview:
        snapshot = await self.account_sync.create_remote_snapshot(
            context,
            binding_id=binding_id,
            request_key=f"{request_key}:snapshot",
        )
        preview = await self.media_merge.create_preview(
            context,
            snapshot.snapshot_id,
            request_key=f"{request_key}:preview",
        )
        return CollectionSyncPreview(snapshot, preview, summarize_preview(preview))

    async def resolve_binding_id(
        self,
        context: ServiceRequestContext,
        *,
        provider: str | None = None,
    ) -> str:
        """Return the owner's single active sync binding.

        ``library_sync_preview`` is a session-scoped operation: the user authorizes the
        account once and the backend resolves the binding from that trusted session
        instead of making the model ask for an internal identifier. Callers that target
        one provider pass it so another provider's binding cannot be selected.
        """

        bindings = await self.account_sync.list_bindings(context)
        active = tuple(
            binding
            for binding in bindings
            if binding.status == "active" and (provider is None or binding.provider == provider)
        )
        if not active:
            raise ServiceError("account_not_connected")
        if len(active) > 1:
            raise ServiceError("binding_ambiguous")
        return active[0].binding_id

    async def create_import_plan(
        self,
        context: ServiceRequestContext,
        *,
        binding_id: str | None = None,
        request_key: str,
        provider: str | None = None,
    ) -> CollectionSyncPlan:
        resolved_binding_id = binding_id or await self.resolve_binding_id(
            context, provider=provider
        )
        result = await self.create_preview(
            context,
            binding_id=resolved_binding_id,
            request_key=request_key,
        )
        return _build_plan(result.snapshot, result.preview)

    async def get_import_plan(
        self,
        context: ServiceRequestContext,
        *,
        preview_id: str,
        allow_expired: bool = False,
    ) -> CollectionSyncPlan:
        preview = await self.media_merge.get_preview(
            context, preview_id, allow_expired=allow_expired
        )
        snapshot = await self.account_sync.get_remote_snapshot(context, preview.snapshot_id)
        return _build_plan(snapshot, preview)

    async def apply_import_plan(
        self,
        context: ServiceRequestContext,
        *,
        preview_id: str,
        plan_digest: str,
        request_key: str,
    ) -> CollectionSyncResult:
        # A timed-out apply can leave a committed receipt behind an expired
        # preview; the receipt lookup must still work for reconciliation.
        plan = await self.get_import_plan(context, preview_id=preview_id, allow_expired=True)
        if not hmac.compare_digest(plan.plan_digest, plan_digest):
            raise ServiceError("plan_changed")
        if not plan.choices:
            raise ServiceError("nothing_to_import")
        if request_key in self._active_imports:
            raise ServiceError("import_in_progress")
        self._active_imports.add(request_key)
        try:
            return await self._apply_import_plan_locked(
                context, plan=plan, preview_id=preview_id, request_key=request_key
            )
        finally:
            self._active_imports.discard(request_key)

    async def _apply_import_plan_locked(
        self,
        context: ServiceRequestContext,
        *,
        plan: CollectionSyncPlan,
        preview_id: str,
        request_key: str,
    ) -> CollectionSyncResult:
        replay = await self._receipt_or_none(context, request_key)
        if replay is not None and replay.status != "pending":
            # Replaying a finished operation must not write again; a pending one is
            # finished below, after its earlier execution was found to have stopped.
            return _result(plan, replay)

        selections = await self.media_merge.save_selection(
            context,
            preview_id=preview_id,
            choices=plan.choices,
            request_key=f"{request_key}:selection",
        )
        selection_ids = [selection.selection_id for selection in selections]
        if replay is not None:
            receipt = await self.media_merge.resume_commit(
                context,
                preview_id=preview_id,
                selection_ids=selection_ids,
                request_key=request_key,
            )
            return _result(plan, receipt)
        try:
            confirmation_ref = await self.media_merge.issue_confirmation(
                context,
                preview_id=preview_id,
                selection_ids=selection_ids,
                operation_key=request_key,
            )
        except ServiceError as error:
            if error.code != "confirmation_already_issued":
                raise
            # The confirmation exists but no operation was committed yet: continue
            # with the same request key instead of starting a second import.
            replay = await self._receipt_or_none(context, request_key)
            if replay is None:
                raise
            receipt = await self.media_merge.resume_commit(
                context,
                preview_id=preview_id,
                selection_ids=selection_ids,
                request_key=request_key,
            )
            return _result(plan, receipt)
        receipt = await self.media_merge.commit(
            context,
            preview_id=preview_id,
            selection_ids=selection_ids,
            confirmation_ref=confirmation_ref,
            request_key=request_key,
        )
        return _result(plan, receipt)

    async def get_import_result(
        self,
        context: ServiceRequestContext,
        *,
        preview_id: str,
        request_key: str,
    ) -> CollectionSyncResult:
        plan = await self.get_import_plan(context, preview_id=preview_id, allow_expired=True)
        receipt = await self.media_merge.get_receipt_by_key(context, request_key=request_key)
        return _result(plan, receipt)

    async def _receipt_or_none(
        self, context: ServiceRequestContext, request_key: str
    ) -> MergeReceipt | None:
        try:
            return await self.media_merge.get_receipt_by_key(context, request_key=request_key)
        except ServiceError as error:
            if error.code == "not_found":
                return None
            raise


def summarize_preview(preview: Preview) -> CollectionSyncSummary:
    importable: set[str] = set()
    manual: set[str] = set()
    unchanged_fields = 0
    items: set[str] = set()

    for field in preview.fields:
        items.add(field.item_id)
        if field.classification == "mapping_missing" and "use_remote" in field.permitted_choices:
            importable.add(field.item_id)
        elif field.classification in {"equal", "local_only", "unsupported"}:
            if field.classification == "equal":
                unchanged_fields += 1
        else:
            manual.add(field.item_id)

    return CollectionSyncSummary(
        completeness=preview.completeness,
        importable_items=len(importable),
        manual_items=len(manual),
        unchanged_fields=unchanged_fields,
        existing_items=len(items - importable - manual),
    )


def _build_plan(snapshot: RemoteSnapshot, preview: MergePreview) -> CollectionSyncPlan:
    titles = {item.snapshot_item_id: item.remote_title for item in snapshot.items}
    grouped: dict[str, list[MergePreviewField]] = {}
    for field in preview.fields:
        grouped.setdefault(field.item_id, []).append(field)

    importable: list[CollectionSyncPlanItem] = []
    differences: list[CollectionSyncDifference] = []
    manual: list[CollectionSyncPlanItem] = []
    choices: list[MergeChoice] = []
    existing_items = 0

    for item_id in sorted(grouped):
        fields = grouped[item_id]
        by_name = {field.field: field for field in fields}
        snapshot_item_id = fields[0].snapshot_item_id
        media_id = next((field.media_id for field in fields if field.media_id is not None), None)
        title = titles.get(snapshot_item_id)
        mapping = by_name.get(MAPPING_FIELD)
        library_item = by_name.get(LIBRARY_ITEM_FIELD)
        presence = by_name.get(REMOTE_PRESENCE_FIELD)

        create_field = None
        import_fields: tuple[str, ...] = ()
        if mapping is not None and "use_remote" in mapping.permitted_choices:
            create_field = mapping
            import_fields = (mapping.field,)
        elif library_item is not None and "use_remote" in library_item.permitted_choices:
            create_field = library_item
            # The new library row starts from the remote values: creating it only
            # from ``__library_item__`` would insert a placeholder "planned" entry.
            import_fields = (
                library_item.field,
                *(
                    field.field
                    for field in fields
                    if field.field not in {MAPPING_FIELD, LIBRARY_ITEM_FIELD, REMOTE_PRESENCE_FIELD}
                    and field.local_value is None
                    and "use_remote" in field.permitted_choices
                ),
            )

        if create_field is not None:
            importable.append(
                CollectionSyncPlanItem(
                    item_id=item_id,
                    snapshot_item_id=snapshot_item_id,
                    media_id=media_id,
                    title=title,
                    fields=import_fields,
                )
            )
            choices.extend(
                MergeChoice(item_id=item_id, field=name, choice="use_remote")
                for name in import_fields
            )
            continue

        reasons: list[str] = []
        if mapping is not None:
            reasons.append("mapping_unresolved")
        if library_item is not None:
            reasons.append("import_choice_unavailable")
        if presence is not None:
            reasons.append(
                "remote_entry_missing"
                if presence.classification == "remote_missing"
                else "snapshot_partial"
            )
        if any(field.classification == "unsupported" for field in fields):
            reasons.append("unsupported_remote_field")
        if reasons:
            manual.append(
                CollectionSyncPlanItem(
                    item_id=item_id,
                    snapshot_item_id=snapshot_item_id,
                    media_id=media_id,
                    title=title,
                    fields=(),
                    reasons=tuple(reasons),
                )
            )
            continue

        existing_items += 1
        for field in fields:
            if field.classification == "equal":
                continue
            differences.append(
                CollectionSyncDifference(
                    item_id=item_id,
                    snapshot_item_id=snapshot_item_id,
                    media_id=media_id,
                    title=title,
                    field=field.field,
                    classification=field.classification,
                    local_value=field.local_value,
                    remote_value=field.remote_value,
                )
            )

    plan_digest = _plan_digest(preview, choices)
    return CollectionSyncPlan(
        preview_id=preview.preview_id,
        snapshot_id=preview.snapshot_id,
        preview_digest=preview.preview_digest,
        plan_digest=plan_digest,
        strategy=IMPORT_ONLY_STRATEGY,
        completeness=preview.completeness,
        importable=tuple(importable),
        differences=tuple(differences),
        manual=tuple(manual),
        choices=tuple(choices),
        summary=CollectionSyncSummary(
            completeness=preview.completeness,
            importable_items=len(importable),
            manual_items=len(manual),
            unchanged_fields=sum(1 for field in preview.fields if field.classification == "equal"),
            existing_items=existing_items,
        ),
    )


def _plan_digest(preview: MergePreview, choices: Sequence[MergeChoice]) -> str:
    payload = json.dumps(
        {
            "preview_id": preview.preview_id,
            "preview_digest": preview.preview_digest,
            "strategy": IMPORT_ONLY_STRATEGY,
            "choices": [
                {"item_id": choice.item_id, "field": choice.field, "choice": choice.choice}
                for choice in choices
            ],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _result(plan: CollectionSyncPlan, receipt: MergeReceipt) -> CollectionSyncResult:
    imported = sum(1 for item in receipt.items if item.status == "completed")
    failed = sum(1 for item in receipt.items if item.status == "failed")
    pending = sum(1 for item in receipt.items if item.status == "pending")
    total = len(plan.importable) + plan.summary.existing_items + plan.summary.manual_items
    skipped = max(total - imported - failed - pending, 0)
    return CollectionSyncResult(
        operation_id=receipt.operation_id,
        preview_id=plan.preview_id,
        status=receipt.status,
        imported_items=imported,
        skipped_items=skipped,
        failed_items=failed,
        pending_items=pending,
        total_items=total,
    )
