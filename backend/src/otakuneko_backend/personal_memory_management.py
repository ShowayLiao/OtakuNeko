"""Authenticated user operations for Personal preferences and temporary notes."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import NAMESPACE_URL, uuid5

from otakuneko_personal.contracts import (
    Evidence,
    ForgetOutcome,
    ForgetRequest,
    MemoryChangeProposal,
    MemoryRecord,
    OperationReceipt,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import InvalidPersonalPayload, PersonalNotFound, VersionConflict
from otakuneko_personal.forget import PersonalForgetService
from otakuneko_personal.memory import MemoryValidity
from otakuneko_personal.ports import PersonalRepository
from otakuneko_personal.service import PersonalMemoryService

READ_SCOPE = "personal.memory.read"
WRITE_SCOPE = "personal.memory.write"
FORGET_SCOPE = "personal.memory.forget"
USER_ASSERTED_SCOPE = "personal.memory.write.user_asserted"
MANAGED_MEMORY_TYPES = frozenset({"preference", "temporary_note"})
LEARNING_MEMORY_TYPES = frozenset({"personal_fact", "preference", "habit", "interest_hypothesis"})
MAX_MANAGED_MEMORIES = 50
MAX_NOTE_CHARS = 2_000
MAX_PREFERENCE_TOPIC_CHARS = 120
MAX_PREFERENCE_CHARS = 500
_SOURCE_NAMESPACE = "urn:otakuneko:personal-memory-ui:v1"


class PersonalAccessAuthority(Protocol):
    def ensure_current(self, context: TrustedPersonalContext, scope: str) -> None: ...


class _ManagedMemorySourceAuthority:
    """Validate immutable provenance minted by this authenticated management API."""

    def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        if (
            source.owner_service != "otakuneko_personal"
            or source.source_kind != "user_managed_memory"
            or source.tenant_id != context.tenant_id
            or source.subject_ref != context.subject_ref
            or source.access_scope != WRITE_SCOPE
        ):
            return None
        return source.source_version


def build_personal_memory_service(repository: PersonalRepository) -> PersonalMemoryService:
    return PersonalMemoryService(repository, source_authority=_ManagedMemorySourceAuthority())


class PersonalMemoryManagementService:
    """Expose a bounded, owner-scoped view over user-editable Personal records."""

    def __init__(
        self,
        repository: PersonalRepository,
        memory_service: PersonalMemoryService,
        access_authority: PersonalAccessAuthority,
    ) -> None:
        self._repository = repository
        self._memory_service = memory_service
        self._access_authority = access_authority
        self._forget_service = PersonalForgetService(repository)

    def list_memories(
        self, context: TrustedPersonalContext, type_id: str
    ) -> tuple[MemoryRecord, ...]:
        if type_id not in MANAGED_MEMORY_TYPES:
            raise InvalidPersonalPayload("unsupported managed Personal memory type")
        _require_scope(context, READ_SCOPE)
        self._access_authority.ensure_current(context, READ_SCOPE)
        return tuple(
            memory
            for memory in self._repository.list_memories_by_type(
                context.tenant_id, context.subject_ref, type_id, limit=MAX_MANAGED_MEMORIES
            )
            if memory.status == "active"
        )

    def list_learning_memories(self, context: TrustedPersonalContext) -> tuple[MemoryRecord, ...]:
        """Background-learning writes, read-only.

        Only model-inferred records are returned: they are produced by the
        background analysis Run and must not be edited as if the user had
        asserted them.
        """

        _require_scope(context, READ_SCOPE)
        self._access_authority.ensure_current(context, READ_SCOPE)
        return tuple(
            memory
            for memory in self._repository.list_memories(
                context.tenant_id, context.subject_ref, limit=MAX_MANAGED_MEMORIES
            )
            if memory.status == "active"
            and memory.type_id in LEARNING_MEMORY_TYPES
            and memory.assertion_origin == "model_inference"
        )

    def create(
        self,
        context: TrustedPersonalContext,
        *,
        type_id: str,
        payload: dict[str, Any],
        valid_until: str | None,
        operation_key: str,
    ) -> tuple[MemoryRecord, OperationReceipt]:
        self._authorize_write(context)
        validity = _validity(type_id, valid_until)
        normalized_payload = _validate_payload(type_id, payload)
        memory_id = _stable_id("memory", context, operation_key)
        source, evidence = self._user_evidence(
            context, memory_id=memory_id, operation_key=operation_key, payload=normalized_payload
        )
        self._repository.add_source(source)
        stored_evidence = self._repository.add_evidence(evidence)
        proposal = MemoryChangeProposal(
            schema_version="1.0",
            operation="create",
            memory_id=memory_id,
            type_id=type_id,
            type_version=1,
            payload=normalized_payload,
            source_refs=(source.source_ref_id,),
            evidence_refs=(stored_evidence.evidence_id,),
            applicability={},
            expected_version=0,
            operation_key=operation_key,
            assertion_origin="user_statement",
            validity=validity,
        )
        write_context = replace(context, scopes=context.scopes | {USER_ASSERTED_SCOPE})
        receipt = self._memory_service.apply_user_edit(write_context, proposal)
        memory = self._repository.get_memory(context.tenant_id, context.subject_ref, memory_id)
        if memory is None:
            raise PersonalNotFound("saved Personal memory is unavailable")
        return memory, receipt

    def update(
        self,
        context: TrustedPersonalContext,
        *,
        memory_id: str,
        expected_version: int,
        payload: dict[str, Any] | None,
        valid_until: str | None,
        operation_key: str,
    ) -> tuple[MemoryRecord, OperationReceipt]:
        self._authorize_write(context)
        current = self._get_managed_memory(context, memory_id)
        if current.version != expected_version:
            raise VersionConflict(current_version=current.version)
        updated_payload = _validate_payload(
            current.type_id,
            payload if payload is not None else dict(current.payload),
        )
        if current.type_id == "temporary_note":
            if valid_until is None:
                raise InvalidPersonalPayload("temporary notes require an expiry")
            validity = _validity(current.type_id, valid_until)
        else:
            if valid_until is not None:
                raise InvalidPersonalPayload("preferences do not support an expiry")
            validity = dict(current.validity)

        source, evidence = self._user_evidence(
            context,
            memory_id=memory_id,
            operation_key=operation_key,
            payload=updated_payload,
        )
        self._repository.add_source(source)
        stored_evidence = self._repository.add_evidence(evidence)
        proposal = MemoryChangeProposal(
            schema_version=current.schema_version,
            operation="update",
            memory_id=current.memory_id,
            type_id=current.type_id,
            type_version=current.type_version,
            payload=updated_payload,
            source_refs=(source.source_ref_id,),
            evidence_refs=(stored_evidence.evidence_id,),
            applicability=current.applicability,
            expected_version=expected_version,
            operation_key=operation_key,
            assertion_origin="user_statement",
            validity=validity,
        )
        write_context = replace(context, scopes=context.scopes | {USER_ASSERTED_SCOPE})
        receipt = self._memory_service.apply_user_edit(write_context, proposal)
        memory = self._repository.get_memory(context.tenant_id, context.subject_ref, memory_id)
        if memory is None:
            raise PersonalNotFound("updated Personal memory is unavailable")
        return memory, receipt

    def forget(
        self,
        context: TrustedPersonalContext,
        *,
        memory_id: str,
        expected_version: int,
        operation_key: str,
    ) -> ForgetOutcome:
        self._authorize(context, FORGET_SCOPE)
        current = self._get_managed_memory(context, memory_id)
        if current.version != expected_version:
            raise VersionConflict(current_version=current.version)
        return self._forget_service.forget(
            context,
            ForgetRequest(
                schema_version="1.0",
                target_kind="memory",
                target_id=memory_id,
                operation_key=operation_key,
                expected_target_version=expected_version,
            ),
        )

    def _authorize_write(self, context: TrustedPersonalContext) -> None:
        self._authorize(context, WRITE_SCOPE)

    def _authorize(self, context: TrustedPersonalContext, scope: str) -> None:
        _require_scope(context, scope)
        self._access_authority.ensure_current(context, scope)

    def _get_managed_memory(self, context: TrustedPersonalContext, memory_id: str) -> MemoryRecord:
        memory = self._repository.get_memory(context.tenant_id, context.subject_ref, memory_id)
        if memory is None or memory.type_id not in MANAGED_MEMORY_TYPES:
            raise PersonalNotFound("managed Personal memory does not exist")
        if memory.status != "active":
            raise PersonalNotFound("managed Personal memory is not active")
        return memory

    def _user_evidence(
        self,
        context: TrustedPersonalContext,
        *,
        memory_id: str,
        operation_key: str,
        payload: dict[str, Any],
    ) -> tuple[SourceRef, Evidence]:
        now = _utc_now()
        source_id = _stable_id("source-id", context, operation_key)
        source_ref_id = _stable_id("source-ref", context, operation_key)
        evidence_id = _stable_id("evidence", context, operation_key)
        source = SourceRef(
            schema_version="1.0",
            tenant_id=context.tenant_id,
            source_ref_id=source_ref_id,
            subject_ref=context.subject_ref,
            owner_service="otakuneko_personal",
            source_kind="user_managed_memory",
            source_id=source_id,
            source_version="1",
            access_scope=WRITE_SCOPE,
            occurred_at=now,
            observed_at=now,
            source_updated_at=None,
            audit_ref=context.audit_ref,
        )
        digest = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
        evidence = Evidence(
            schema_version="1.0",
            evidence_id=evidence_id,
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            source_ref_id=source_ref_id,
            source_span_ref=memory_id,
            relation="support",
            excerpt_or_digest=f"sha256:{digest}",
            valid_status="valid",
            version=1,
            registered_at=now,
            audit_ref=context.audit_ref,
        )
        return source, evidence


def memory_projection(memory: MemoryRecord) -> dict[str, Any]:
    status = memory.status
    valid_until = memory.validity.get("valid_until") or memory.validity.get("fallback_valid_until")
    if status == "active" and valid_until is not None:
        validity = MemoryValidity.from_data(dict(memory.validity))
        if validity.is_expired(datetime.now(UTC)):
            status = "expired"
    return {
        "memory_id": memory.memory_id,
        "type_id": memory.type_id,
        "type_version": memory.type_version,
        "payload": dict(memory.payload),
        "valid_until": valid_until,
        "status": status,
        "version": memory.version,
        "assertion_origin": memory.assertion_origin,
        "updated_at": memory.updated_at,
    }


def _validate_payload(type_id: str, payload: dict[str, Any]) -> dict[str, str]:
    if not isinstance(payload, dict):
        raise InvalidPersonalPayload("memory payload must be an object")
    if type_id == "preference":
        if set(payload) != {"topic", "preference"}:
            raise InvalidPersonalPayload("preference payload must contain topic and preference")
        topic = payload.get("topic")
        preference = payload.get("preference")
        if (
            not isinstance(topic, str)
            or not topic.strip()
            or len(topic.strip()) > MAX_PREFERENCE_TOPIC_CHARS
            or not isinstance(preference, str)
            or not preference.strip()
            or len(preference.strip()) > MAX_PREFERENCE_CHARS
        ):
            raise InvalidPersonalPayload("preference text is empty or too long")
        return {"topic": topic.strip(), "preference": preference.strip()}
    if type_id == "temporary_note":
        if set(payload) != {"statement"}:
            raise InvalidPersonalPayload("temporary note payload must contain statement")
        statement = payload.get("statement")
        if (
            not isinstance(statement, str)
            or not statement.strip()
            or len(statement.strip()) > MAX_NOTE_CHARS
        ):
            raise InvalidPersonalPayload("temporary note text is empty or too long")
        return {"statement": statement.strip()}
    raise InvalidPersonalPayload("unsupported managed Personal memory type")


def _validity(type_id: str, valid_until: str | None) -> dict[str, str]:
    if type_id == "preference":
        if valid_until is not None:
            raise InvalidPersonalPayload("preferences do not support an expiry")
        return {"validity_basis": "user"}
    if not isinstance(valid_until, str) or not valid_until:
        raise InvalidPersonalPayload("temporary notes require an expiry")
    try:
        deadline = datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
    except ValueError as error:
        raise InvalidPersonalPayload("expiry must be an ISO-8601 UTC timestamp") from error
    if deadline.tzinfo is None or deadline.utcoffset() != UTC.utcoffset(deadline):
        raise InvalidPersonalPayload("expiry must be an ISO-8601 UTC timestamp")
    deadline = deadline.astimezone(UTC)
    if deadline <= datetime.now(UTC):
        raise InvalidPersonalPayload("expiry must be in the future")
    return {
        "valid_until": deadline.isoformat().replace("+00:00", "Z"),
        "validity_basis": "user",
    }


def _require_scope(context: TrustedPersonalContext, scope: str) -> None:
    if not isinstance(context, TrustedPersonalContext) or scope not in context.scopes:
        from otakuneko_personal.errors import PersonalAccessDenied

        raise PersonalAccessDenied(f"missing required scope {scope}")


def _stable_id(kind: str, context: TrustedPersonalContext, operation_key: str) -> str:
    value = ":".join(
        (_SOURCE_NAMESPACE, kind, context.tenant_id, context.subject_ref, operation_key)
    )
    return str(uuid5(NAMESPACE_URL, value))


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "PersonalMemoryManagementService",
    "build_personal_memory_service",
    "memory_projection",
]
