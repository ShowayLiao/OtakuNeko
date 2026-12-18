"""Effective Forget / source revocation for Personal memory (Personal-P6).

A Forget request only names stable refs: a memory id, an evidence id, a source
ref (optionally with a stable span) or a trusted information type range. The
request is committed together with its effects in one repository transaction:
the target memory is revoked (or the target evidence invalidated), affected
queue-only analysis tasks are cancelled, and the constraint is persisted. Every
read path filters on the persisted constraints, so the target disappears from
L0 projections, retrieval search/expand, evidence search and MCP memory tools
immediately, including after a restart.

This service never claims physical erasure: the original Session transcript and
other business records are outside the Memory authority boundary. The receipt is
deterministic and derived from the persisted constraint because migrations for a
dedicated receipt table are outside this work package.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from typing import Any, Protocol, cast

from .contracts import (
    FORGET_SCOPE_EXACT,
    FORGET_SCOPE_SOURCE,
    FORGET_SCOPE_TYPE,
    ForgetApplication,
    ForgetCandidate,
    ForgetClarification,
    ForgetConstraint,
    ForgetOutcome,
    ForgetReceipt,
    ForgetRequest,
    MemoryRecord,
    PersistedForgetConstraint,
    TrustedPersonalContext,
    source_identity_key,
    source_span_scope,
)
from .errors import (
    ForgetClarificationRequired,
    ForgetConflict,
    InvalidPersonalPayload,
    PersonalAccessDenied,
    PersonalNotFound,
    VersionConflict,
)
from .ports import PersonalRepository
from .retrieval import EvidenceSearchPage


class _ForgetLookup(Protocol):
    """Read capability the repository already exposes for bounded clarification."""

    def search_memories(
        self,
        tenant_id: str,
        subject_ref: str,
        keywords: tuple[str, ...],
        *,
        limit: int,
    ) -> tuple[MemoryRecord, ...]: ...

    def search_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        keywords: tuple[str, ...],
        *,
        after: tuple[str, str] | None,
        limit: int,
    ) -> EvidenceSearchPage: ...


FORGET_SCOPE = "personal.memory.forget"
SCHEMA_VERSION = "1.0"
MAX_TOPIC_CHARS = 500
MAX_CLARIFY_KEYWORDS = 8
MAX_KEYWORD_CHARS = 128
MAX_CLARIFY_CANDIDATES_PER_KIND = 5
MAX_CANDIDATE_EXCERPT_CHARS = 256


def _require_context(context: TrustedPersonalContext, scope: str) -> None:
    if not isinstance(context, TrustedPersonalContext):
        raise PersonalAccessDenied("trusted Personal host context is required")
    if scope not in context.scopes:
        raise PersonalAccessDenied(f"missing required scope {scope}")


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _request_hash(request: ForgetRequest) -> str:
    payload = {
        "schema_version": request.schema_version,
        "target_kind": request.target_kind,
        "target_id": request.target_id,
        "source_span_ref": request.source_span_ref,
        "type_version": request.type_version,
        "expected_target_version": request.expected_target_version,
    }
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _keywords(topic: str) -> tuple[str, ...]:
    words = (word for word in topic.casefold().split() if word)
    bounded = tuple(dict.fromkeys(word[:MAX_KEYWORD_CHARS] for word in words))
    return bounded[:MAX_CLARIFY_KEYWORDS]


def _payload_excerpt(payload: Mapping[str, Any]) -> str:
    statement = payload.get("statement")
    excerpt = statement if isinstance(statement, str) and statement else _canonical(payload)
    return excerpt[:MAX_CANDIDATE_EXCERPT_CHARS]


class PersonalForgetService:
    """Resolve, apply and replay effective Forget constraints."""

    def __init__(self, repository: PersonalRepository) -> None:
        self._repository = repository

    def forget(self, context: TrustedPersonalContext, request: ForgetRequest) -> ForgetOutcome:
        _require_context(context, FORGET_SCOPE)
        if not isinstance(request, ForgetRequest):
            raise InvalidPersonalPayload("forget requires a resolved ForgetRequest")
        request_hash = _request_hash(request)
        prior = self._repository.get_forget_constraint_by_operation_key(
            context.tenant_id, context.subject_ref, request.operation_key
        )
        if prior is not None:
            self._require_same_request(context, request, prior)
            application = ForgetApplication(prior, False)
        else:
            constraint = self.resolve(context, request)
            application = self._repository.apply_forget(context, constraint)
        return self._outcome(context, request_hash, application)

    def resolve(self, context: TrustedPersonalContext, request: ForgetRequest) -> ForgetConstraint:
        _require_context(context, FORGET_SCOPE)
        if not isinstance(request, ForgetRequest):
            raise InvalidPersonalPayload("forget requires a resolved ForgetRequest")
        constraint_id = request.constraint_id or str(uuid.uuid4())
        target_id = request.target_id
        if request.target_kind == "memory":
            memory = self._repository.get_memory(
                context.tenant_id, context.subject_ref, target_id, include_forgotten=True
            )
            if memory is None:
                raise PersonalNotFound("forget target does not exist")
            if (
                request.expected_target_version is not None
                and memory.version != request.expected_target_version
            ):
                raise VersionConflict(current_version=memory.version)
            target_version = str(memory.version)
            scope = FORGET_SCOPE_EXACT
        elif request.target_kind == "evidence":
            evidence = self._repository.get_evidence(
                context.tenant_id, context.subject_ref, target_id, include_forgotten=True
            )
            if evidence is None:
                raise PersonalNotFound("forget target does not exist")
            target_version = str(evidence.version)
            scope = FORGET_SCOPE_EXACT
        elif request.target_kind == "source":
            source = self._repository.get_source(
                context.tenant_id, context.subject_ref, target_id, include_forgotten=True
            )
            if source is None:
                raise PersonalNotFound("forget target does not exist")
            target_id = source_identity_key(
                source.owner_service, source.source_kind, source.source_id
            )
            target_version = source.source_version
            scope = (
                FORGET_SCOPE_SOURCE
                if request.source_span_ref is None
                else source_span_scope(request.source_span_ref)
            )
        elif request.target_kind == "type":
            type_version = request.type_version
            assert type_version is not None
            definition = self._repository.get_type(target_id, type_version)
            if definition is None:
                raise PersonalNotFound("forget target does not exist")
            target_version = str(type_version)
            scope = FORGET_SCOPE_TYPE
        else:
            raise InvalidPersonalPayload("unsupported forget target kind")
        return ForgetConstraint(
            schema_version=SCHEMA_VERSION,
            constraint_id=constraint_id,
            target_kind=request.target_kind,
            target_id=target_id,
            target_version=target_version,
            scope=scope,
            operation_key=request.operation_key,
            version=request.version,
        )

    def clarify(self, context: TrustedPersonalContext, topic: str) -> ForgetClarification:
        _require_context(context, FORGET_SCOPE)
        if not isinstance(topic, str) or not topic.strip():
            raise InvalidPersonalPayload("forget topic must be a non-empty string")
        bounded_topic = topic.strip()
        if len(bounded_topic) > MAX_TOPIC_CHARS:
            raise InvalidPersonalPayload("forget topic must be bounded")
        keywords = _keywords(bounded_topic)
        if not keywords:
            raise ForgetClarificationRequired("forget topic cannot be resolved to stable refs")
        memories = cast(_ForgetLookup, self._repository).search_memories(
            context.tenant_id,
            context.subject_ref,
            keywords,
            limit=MAX_CLARIFY_CANDIDATES_PER_KIND,
        )
        evidence_page = cast(_ForgetLookup, self._repository).search_evidence(
            context.tenant_id,
            context.subject_ref,
            keywords,
            after=None,
            limit=MAX_CLARIFY_CANDIDATES_PER_KIND,
        )
        candidates: list[ForgetCandidate] = [
            ForgetCandidate(
                target_kind="memory",
                target_id=record.memory_id,
                target_version=str(record.version),
                excerpt=_payload_excerpt(record.payload),
            )
            for record in memories
        ]
        candidates.extend(
            ForgetCandidate(
                target_kind="evidence",
                target_id=evidence.evidence_id,
                target_version=str(evidence.version),
                excerpt=evidence.excerpt_or_digest[:MAX_CANDIDATE_EXCERPT_CHARS],
            )
            for evidence in evidence_page.items
        )
        if not candidates:
            raise ForgetClarificationRequired("forget topic has no trusted candidate to resolve")
        return ForgetClarification(
            schema_version=SCHEMA_VERSION,
            topic=bounded_topic,
            candidates=tuple(candidates),
        )

    def _require_same_request(
        self,
        context: TrustedPersonalContext,
        request: ForgetRequest,
        prior: PersistedForgetConstraint,
    ) -> None:
        if prior.target_kind != request.target_kind or prior.operation_key != request.operation_key:
            raise ForgetConflict("forget operation key was reused with different content")
        if request.target_kind in ("memory", "evidence"):
            if prior.target_id != request.target_id:
                raise ForgetConflict("forget operation key was reused with different content")
            if request.expected_target_version is not None and prior.target_version != str(
                request.expected_target_version
            ):
                raise ForgetConflict("forget operation key was reused with different content")
            return
        if request.target_kind == "type":
            if prior.target_id != request.target_id or prior.target_version != str(
                request.type_version
            ):
                raise ForgetConflict("forget operation key was reused with different content")
            return
        source = self._repository.get_source(
            context.tenant_id,
            context.subject_ref,
            request.target_id,
            include_forgotten=True,
        )
        if source is None:
            raise PersonalNotFound("forget target does not exist")
        identity = source_identity_key(source.owner_service, source.source_kind, source.source_id)
        expected_scope = (
            FORGET_SCOPE_SOURCE
            if request.source_span_ref is None
            else source_span_scope(request.source_span_ref)
        )
        if prior.target_id != identity or prior.scope != expected_scope:
            raise ForgetConflict("forget operation key was reused with different content")

    @staticmethod
    def _outcome(
        context: TrustedPersonalContext,
        request_hash: str,
        application: ForgetApplication,
    ) -> ForgetOutcome:
        constraint = application.constraint
        receipt = ForgetReceipt(
            schema_version=constraint.schema_version,
            receipt_id=f"forget:{constraint.constraint_id}",
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            actor_ref=context.actor_ref,
            authorization_ref=context.authorization_ref,
            authorization_version=context.authorization_version,
            operation_key=constraint.operation_key,
            request_hash=request_hash,
            constraint_id=constraint.constraint_id,
            target_kind=constraint.target_kind,
            target_id=constraint.target_id,
            target_version=constraint.target_version,
            scope=constraint.scope,
            version=constraint.version,
            created_at=constraint.created_at,
            audit_ref=context.audit_ref,
            delegation_ref=context.delegation_ref,
        )
        return ForgetOutcome(
            receipt=receipt,
            replayed=not application.applied,
            revoked_memory_ids=application.revoked_memory_ids,
            invalidated_evidence_ids=application.invalidated_evidence_ids,
            cancelled_task_ids=application.cancelled_task_ids,
        )
