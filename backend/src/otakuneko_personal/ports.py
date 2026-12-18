from __future__ import annotations

from typing import Literal, Protocol

from otakuneko_personal.contracts import (
    Evidence,
    ForgetApplication,
    ForgetConstraint,
    MemoryChangeProposal,
    MemoryRecord,
    OperationReceipt,
    PersistedForgetConstraint,
    PersonalEventCursor,
    PersonalEventProgress,
    PersonalHistoryCursor,
    PersonalTask,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.types import TrustedPersonalTypeDefinition


class PersonalRepository(Protocol):
    def register_type(
        self,
        definition: TrustedPersonalTypeDefinition,
        *,
        context: TrustedPersonalContext,
    ) -> None: ...

    def get_type(self, type_id: str, type_version: int) -> TrustedPersonalTypeDefinition | None: ...

    def list_type_definitions(self) -> tuple[TrustedPersonalTypeDefinition, ...]: ...

    def save_memory(
        self,
        context: TrustedPersonalContext,
        proposal: MemoryChangeProposal,
        *,
        request_hash: str,
        verification_state_override: Literal["user_confirmed"] | None = None,
        user_edit: bool = False,
    ) -> OperationReceipt: ...

    def get_memory_operation_receipt(
        self, context: TrustedPersonalContext, operation_key: str
    ) -> OperationReceipt | None: ...

    def get_memory(
        self,
        tenant_id: str,
        subject_ref: str,
        memory_id: str,
        *,
        include_forgotten: bool = False,
    ) -> MemoryRecord | None: ...

    def list_memory_versions(
        self, tenant_id: str, subject_ref: str, memory_id: str
    ) -> tuple[MemoryRecord, ...]: ...

    def list_memories(
        self, tenant_id: str, subject_ref: str, *, limit: int | None = None
    ) -> tuple[MemoryRecord, ...]: ...

    def list_memories_by_type(
        self, tenant_id: str, subject_ref: str, type_id: str, *, limit: int
    ) -> tuple[MemoryRecord, ...]: ...

    def add_source(self, source: SourceRef) -> SourceRef: ...

    def get_source(
        self,
        tenant_id: str,
        subject_ref: str,
        source_ref_id: str,
        *,
        include_forgotten: bool = False,
    ) -> SourceRef | None: ...

    def list_sources(
        self,
        tenant_id: str,
        subject_ref: str,
        source_ref_ids: tuple[str, ...],
        *,
        include_forgotten: bool = False,
    ) -> tuple[SourceRef, ...]: ...

    def add_evidence(self, evidence: Evidence) -> Evidence: ...

    def get_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        evidence_id: str,
        *,
        include_forgotten: bool = False,
    ) -> Evidence | None: ...

    def invalidate_source_version_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        owner_service: str,
        source_kind: str,
        source_id: str,
        source_version: str,
        *,
        audit_ref: str,
    ) -> None: ...

    def invalidate_stale_source_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        owner_service: str,
        source_kind: str,
        source_id: str,
        current_source_version: str,
        *,
        audit_ref: str,
    ) -> None: ...

    def invalidate_account_snapshot_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        *,
        owner_service: str,
        active_binding_ids: tuple[str, ...],
        audit_ref: str,
    ) -> int: ...

    def get_source_event_progress(
        self, tenant_id: str, subject_ref: str, owner_service: str, event_id: str
    ) -> PersonalEventProgress | None: ...

    def get_source_event_cursor(
        self, tenant_id: str, subject_ref: str, owner_service: str
    ) -> PersonalEventCursor | None: ...

    def initialize_source_event_cursor(self, cursor: PersonalEventCursor) -> None: ...

    def record_source_event_progress(self, progress: PersonalEventProgress) -> None: ...

    def commit_source_event_progress(
        self,
        progress: PersonalEventProgress,
        *,
        source: SourceRef | None = None,
        evidence: Evidence | None = None,
        invalidate_source_version: str | None = None,
        invalidate_stale_source_version: str | None = None,
    ) -> Evidence | None: ...

    def get_history_cursor(
        self, tenant_id: str, subject_ref: str, owner_service: str
    ) -> PersonalHistoryCursor | None: ...

    def initialize_history_cursor(self, cursor: PersonalHistoryCursor) -> None: ...

    def commit_history_event_progress(
        self,
        progress: PersonalEventProgress,
        *,
        anchor_outbox_sequence: int,
        source: SourceRef | None = None,
        evidence: Evidence | None = None,
        invalidate_source_version: str | None = None,
        invalidate_stale_source_version: str | None = None,
    ) -> Evidence | None: ...

    def add_task(self, task: PersonalTask) -> None: ...

    def get_task(self, tenant_id: str, subject_ref: str, task_id: str) -> PersonalTask | None: ...

    def add_forget_constraint(
        self, context: TrustedPersonalContext, constraint: ForgetConstraint
    ) -> PersistedForgetConstraint: ...

    def get_forget_constraint(
        self, tenant_id: str, subject_ref: str, constraint_id: str
    ) -> PersistedForgetConstraint | None: ...

    def get_forget_constraint_by_operation_key(
        self, tenant_id: str, subject_ref: str, operation_key: str
    ) -> PersistedForgetConstraint | None: ...

    def list_forget_constraints(
        self, tenant_id: str, subject_ref: str
    ) -> tuple[PersistedForgetConstraint, ...]: ...

    def apply_forget(
        self, context: TrustedPersonalContext, constraint: ForgetConstraint
    ) -> ForgetApplication: ...

    def is_forgotten_source(
        self,
        tenant_id: str,
        subject_ref: str,
        *,
        owner_service: str,
        source_kind: str,
        source_id: str,
        source_span_ref: str | None,
    ) -> bool: ...

    def is_forgotten_source_span(
        self, tenant_id: str, subject_ref: str, source_ref_id: str, source_span_ref: str
    ) -> bool: ...


class MemoryProjectionReader(Protocol):
    """Read-only input required by the rebuildable L0 projection."""

    def list_l1(self, tenant_id: str, subject_ref: str) -> tuple[MemoryRecord, ...]: ...

    def list_l1_bounded(
        self, tenant_id: str, subject_ref: str, *, limit: int
    ) -> tuple[MemoryRecord, ...]: ...

    def search_l1(
        self,
        tenant_id: str,
        subject_ref: str,
        keywords: tuple[str, ...],
        *,
        limit: int,
    ) -> tuple[MemoryRecord, ...]: ...

    def get_l1(self, tenant_id: str, subject_ref: str, memory_id: str) -> MemoryRecord | None: ...

    def evidence_statuses(
        self, tenant_id: str, subject_ref: str, evidence_refs: tuple[str, ...]
    ) -> dict[str, str]: ...

    def sources_by_ids(
        self, tenant_id: str, subject_ref: str, source_ref_ids: tuple[str, ...]
    ) -> dict[str, SourceRef]: ...

    def is_forgotten_source_span(
        self, tenant_id: str, subject_ref: str, source_ref_id: str, source_span_ref: str
    ) -> bool: ...
