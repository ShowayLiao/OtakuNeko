from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any

from otakuneko_personal.contracts import (
    ForgetConstraint,
    MemoryChangeProposal,
    MemoryRecord,
    OperationReceipt,
    PersistedForgetConstraint,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import (
    EvidenceConflict,
    IdempotencyConflict,
    InvalidPersonalPayload,
    PersonalAccessDenied,
    PersonalTypeConflict,
    UnregisteredPersonalType,
    UnsupportedPersonalContractVersion,
    VersionConflict,
)
from otakuneko_personal.memory import InterestHypothesis, MemoryValidity
from otakuneko_personal.ports import PersonalRepository
from otakuneko_personal.proposals import CurrentSourceAuthority, MemoryProposalValidator
from otakuneko_personal.types import (
    BUILTIN_PERSONAL_TYPES,
    PersonalInformationTypeRegistry,
    TrustedPersonalTypeDefinition,
)


class PersonalMemoryService:
    """Validates proposals against trusted types and persists through the repository Port."""

    def __init__(
        self,
        repository: PersonalRepository,
        registry: PersonalInformationTypeRegistry | None = None,
        *,
        source_authority: CurrentSourceAuthority | None = None,
    ) -> None:
        self.repository = repository
        self.registry = registry or PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES)
        self._proposal_validator = MemoryProposalValidator(source_authority)

    def register_trusted_type(
        self, context: TrustedPersonalContext, definition: TrustedPersonalTypeDefinition
    ) -> None:
        _require_context(context, "personal.types.manage")
        if not isinstance(definition, TrustedPersonalTypeDefinition):
            raise TypeError("only trusted Personal type definitions can be registered")
        existing = self.registry.find(definition.type_id, definition.type_version)
        if existing is not None and existing != definition:
            raise PersonalTypeConflict("a registered type version is immutable")
        self.repository.register_type(definition, context=context)
        self.registry.register(definition)

    def register_builtin_types(self, context: TrustedPersonalContext) -> None:
        """Persist app-owned builtins during trusted Personal service bootstrap."""
        _require_context(context, "personal.types.manage")
        for definition in BUILTIN_PERSONAL_TYPES:
            self.register_trusted_type(context, definition)

    def apply(
        self, context: TrustedPersonalContext, proposal: MemoryChangeProposal
    ) -> OperationReceipt:
        if (
            isinstance(proposal, MemoryChangeProposal)
            and proposal.assertion_origin != "model_inference"
        ):
            raise PersonalAccessDenied("model proposals cannot claim a user statement")
        return self._apply(context, proposal)

    def apply_user_statement(
        self, context: TrustedPersonalContext, proposal: MemoryChangeProposal
    ) -> OperationReceipt:
        _require_context(context, "personal.memory.write.user_asserted")
        if not isinstance(proposal, MemoryChangeProposal):
            raise TypeError("Personal Memory Service requires a MemoryChangeProposal")
        if not proposal.evidence_refs:
            raise InvalidPersonalPayload("user assertions require source evidence")
        return self._apply(
            context,
            replace(proposal, assertion_origin="user_statement"),
        )

    def apply_user_edit(
        self, context: TrustedPersonalContext, proposal: MemoryChangeProposal
    ) -> OperationReceipt:
        """Persist a user-authored panel edit as a confirmed assertion."""
        _require_context(context, "personal.memory.write.user_asserted")
        if (
            not isinstance(proposal, MemoryChangeProposal)
            or proposal.assertion_origin != "user_statement"
            or not proposal.evidence_refs
        ):
            raise InvalidPersonalPayload("user edits require a cited user statement")
        return self._apply(context, proposal, user_edit=True)

    def _apply(
        self,
        context: TrustedPersonalContext,
        proposal: MemoryChangeProposal,
        *,
        user_edit: bool = False,
    ) -> OperationReceipt:
        _require_context(context, "personal.memory.write")
        if not isinstance(proposal, MemoryChangeProposal):
            raise TypeError("Personal Memory Service requires a MemoryChangeProposal")
        if proposal.schema_version != "1.0":
            raise UnsupportedPersonalContractVersion("unsupported MemoryChangeProposal version")
        MemoryValidity.from_data(dict(proposal.validity))
        persisted_definition = self.repository.get_type(proposal.type_id, proposal.type_version)
        if persisted_definition is None:
            raise UnregisteredPersonalType(
                f"unregistered Personal type {proposal.type_id}@{proposal.type_version}"
            )
        registered_definition = self.registry.find(proposal.type_id, proposal.type_version)
        if registered_definition is not None and registered_definition != persisted_definition:
            raise PersonalTypeConflict("the runtime and persisted type definitions differ")
        if registered_definition is None:
            self.registry.register(persisted_definition)
        definition = self.registry.validate(proposal)
        if definition.owner_service != "memory":
            raise InvalidPersonalPayload(f"type is owned by {definition.owner_service}, not memory")
        request_hash = _hash_request(_canonical_request(context, proposal))
        prior_receipt = self.repository.get_memory_operation_receipt(
            context, proposal.operation_key
        )
        if prior_receipt is not None:
            if prior_receipt.request_hash != request_hash:
                raise IdempotencyConflict("operation key was reused with different content")
            return prior_receipt
        evidence = self._proposal_validator.validate_authority(context, proposal, self.repository)
        self._validate_interest_transition(context, proposal)
        if proposal.assertion_origin == "user_statement" and any(
            item.relation != "support" for item in evidence
        ):
            raise EvidenceConflict("user assertions require supporting evidence only")
        if user_edit:
            request_hash = _hash_request({"request": request_hash, "user_edit": True})
        return self.repository.save_memory(
            context, proposal, request_hash=request_hash, user_edit=user_edit
        )

    def confirm(
        self,
        context: TrustedPersonalContext,
        memory_id: str,
        *,
        expected_version: int,
        operation_key: str,
    ) -> OperationReceipt:
        _require_context(context, "personal.memory.confirm")
        request_hash = _hash_request(
            {
                "action": "confirm",
                "tenant_id": context.tenant_id,
                "subject_ref": context.subject_ref,
                "memory_id": memory_id,
                "expected_version": expected_version,
                "operation_key": operation_key,
            }
        )
        prior_receipt = self.repository.get_memory_operation_receipt(context, operation_key)
        if prior_receipt is not None:
            if prior_receipt.request_hash != request_hash:
                raise IdempotencyConflict("operation key was reused with different content")
            return prior_receipt
        current = self.repository.get_memory(context.tenant_id, context.subject_ref, memory_id)
        if current is None:
            raise VersionConflict(current_version=None)
        if current.version != expected_version:
            raise VersionConflict(current_version=current.version)
        if current.status != "active" or current.verification_state in {
            "review_required",
            "retracted",
        }:
            raise InvalidPersonalPayload("memory cannot be confirmed in its current state")
        proposal = MemoryChangeProposal(
            schema_version=current.schema_version,
            operation="update",
            memory_id=current.memory_id,
            type_id=current.type_id,
            type_version=current.type_version,
            payload=current.payload,
            source_refs=current.source_refs,
            evidence_refs=current.evidence_refs,
            applicability=current.applicability,
            expected_version=expected_version,
            operation_key=operation_key,
            assertion_origin=(
                current.assertion_origin
                if current.assertion_origin != "unclassified"
                else "model_inference"
            ),
            validity=current.validity,
        )
        self._proposal_validator.validate_authority(context, proposal, self.repository)
        return self.repository.save_memory(
            context,
            proposal,
            request_hash=request_hash,
            verification_state_override="user_confirmed",
        )

    def _validate_interest_transition(
        self, context: TrustedPersonalContext, proposal: MemoryChangeProposal
    ) -> None:
        if proposal.type_id != "interest_hypothesis":
            return
        if not proposal.evidence_refs:
            raise InvalidPersonalPayload("InterestHypothesis requires evidence")
        payload_version = proposal.payload.get("evidence_set_version")
        if (
            not isinstance(payload_version, int)
            or isinstance(payload_version, bool)
            or payload_version < 1
        ):
            raise InvalidPersonalPayload("InterestHypothesis evidence set version must be positive")
        if proposal.operation != "update":
            if payload_version != 1:
                raise InvalidPersonalPayload(
                    "new InterestHypothesis evidence set starts at version 1"
                )
            return
        current = self.repository.get_memory(
            context.tenant_id, context.subject_ref, proposal.memory_id
        )
        if current is None or current.type_id != "interest_hypothesis":
            if payload_version != 1:
                raise InvalidPersonalPayload(
                    "new InterestHypothesis evidence set starts at version 1"
                )
            return
        previous = InterestHypothesis.from_record(current)
        evidence_changed = (
            proposal.evidence_refs != current.evidence_refs
            or proposal.source_refs != current.source_refs
        )
        next_hypothesis = InterestHypothesis(
            memory=current,
            confidence_level=proposal.payload["confidence_level"],
            evidence_set_version=payload_version,
        )
        if not evidence_changed and (
            next_hypothesis.confidence_level != previous.confidence_level
            or next_hypothesis.evidence_set_version != previous.evidence_set_version
        ):
            raise InvalidPersonalPayload(
                "InterestHypothesis confidence can change only with its evidence set"
            )
        if evidence_changed and payload_version != previous.evidence_set_version + 1:
            raise InvalidPersonalPayload(
                "InterestHypothesis evidence set version must advance exactly once"
            )

    def history(self, context: TrustedPersonalContext, memory_id: str) -> tuple[MemoryRecord, ...]:
        _require_context(context, "personal.memory.read")
        if not memory_id.strip():
            raise ValueError("memory_id must not be empty")
        return self.repository.list_memory_versions(
            context.tenant_id, context.subject_ref, memory_id
        )

    def record_forget_constraint(
        self, context: TrustedPersonalContext, constraint: ForgetConstraint
    ) -> PersistedForgetConstraint:
        """Persist an auditable Forget request; this does not perform Forget transitions."""
        _require_context(context, "personal.memory.forget")
        if not isinstance(constraint, ForgetConstraint):
            raise TypeError("Personal Memory Service requires a ForgetConstraint")
        return self.repository.add_forget_constraint(context, constraint)


def _require_context(context: TrustedPersonalContext, scope: str) -> None:
    if not isinstance(context, TrustedPersonalContext):
        raise TypeError("Personal service requires a trusted host context")
    if scope not in context.scopes:
        raise PersonalAccessDenied(f"missing required scope {scope}")


def _canonical_request(
    context: TrustedPersonalContext, proposal: MemoryChangeProposal
) -> dict[str, Any]:
    return {
        "tenant_id": context.tenant_id,
        "subject_ref": context.subject_ref,
        "schema_version": proposal.schema_version,
        "operation": proposal.operation,
        "memory_id": proposal.memory_id,
        "type_id": proposal.type_id,
        "type_version": proposal.type_version,
        "payload": proposal.payload,
        "source_refs": proposal.source_refs,
        "evidence_refs": proposal.evidence_refs,
        "applicability": proposal.applicability,
        "assertion_origin": proposal.assertion_origin,
        "validity": proposal.validity,
        "expected_version": proposal.expected_version,
    }


def _hash_request(request: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(request, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
