"""Trusted host bridge from Harness proposals into the Personal Memory Service."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Protocol
from uuid import NAMESPACE_URL, UUID, uuid5

from otakuneko_personal.contracts import (
    MemoryChangeProposal,
    OperationReceipt,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import PersonalAccessDenied, PersonalError
from otakuneko_personal.service import PersonalMemoryService

_PROPOSAL_FIELDS = frozenset(
    {
        "operation",
        "memory_id",
        "type_id",
        "type_version",
        "payload",
        "source_refs",
        "evidence_refs",
        "applicability",
        "expected_version",
        "validity",
        "operation_key",
    }
)
_REQUIRED_PROPOSAL_FIELDS = _PROPOSAL_FIELDS - {"validity"}
_SAFE_ACCESS_DENIED_CODES = frozenset(
    {
        "online_learning_disabled_explicit_intent_required",
        "memory_source_unavailable",
    }
)


class PersonalMemoryPermissionDenied(PermissionError):
    """Permission error carrying only an allowlisted non-sensitive denial code."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class PersonalExecutionContextAuthority(Protocol):
    """Host resolver that verifies ExecutionContext against current Personal grants."""

    def trusted_personal_context(self, execution_context: object) -> TrustedPersonalContext: ...


class PersonalProposalAuthority(Protocol):
    """Bind a model proposal to currently authorized, server-owned evidence."""

    async def authorize_proposal(
        self,
        execution_context: object,
        context: TrustedPersonalContext,
        proposal: MemoryChangeProposal,
    ) -> tuple[TrustedPersonalContext, MemoryChangeProposal]: ...


class PersonalMemoryProposalToolService:
    """Builds model-inference proposals and calls the application-owned Memory Service."""

    def __init__(
        self,
        service: PersonalMemoryService,
        context_authority: PersonalExecutionContextAuthority,
        proposal_authority: PersonalProposalAuthority | None = None,
    ) -> None:
        self._service = service
        self._context_authority = context_authority
        self._proposal_authority = proposal_authority

    async def apply_agent_proposal(
        self, execution_context: object, proposal: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        if not isinstance(proposal, Mapping):
            raise ValueError("memory proposal must be an object")
        if (
            not proposal.keys() >= _REQUIRED_PROPOSAL_FIELDS
            or not proposal.keys() <= _PROPOSAL_FIELDS
        ):
            raise ValueError("memory proposal fields are invalid")
        values = dict(proposal)
        values.setdefault("validity", {})
        values["memory_id"] = _normalized_memory_id(
            values.get("memory_id"), values.get("operation_key")
        )
        memory_proposal = MemoryChangeProposal(schema_version="1.0", **values)
        try:
            context = self._context_authority.trusted_personal_context(execution_context)
            if self._proposal_authority is not None:
                context, memory_proposal = await self._proposal_authority.authorize_proposal(
                    execution_context, context, memory_proposal
                )
            if "personal.memory.write.user_asserted" in context.scopes:
                receipt = await asyncio.to_thread(
                    self._service.apply_user_statement,
                    context,
                    replace(memory_proposal, assertion_origin="user_statement"),
                )
            else:
                receipt = await asyncio.to_thread(self._service.apply, context, memory_proposal)
        except PersonalAccessDenied as error:
            code = error.code if error.code in _SAFE_ACCESS_DENIED_CODES else None
            raise PersonalMemoryPermissionDenied(
                "Personal Memory authorization was denied",
                code=code,
            ) from error
        except PersonalError as error:
            raise ValueError("Personal Memory proposal was rejected") from error
        return _receipt_projection(receipt)

    async def find_agent_proposal_receipt(
        self, execution_context: object, proposal: Mapping[str, Any]
    ) -> Mapping[str, Any] | None:
        """Read the stable operation receipt without replaying an uncertain write."""
        if not isinstance(proposal, Mapping):
            raise ValueError("memory proposal must be an object")
        if (
            not proposal.keys() >= _REQUIRED_PROPOSAL_FIELDS
            or not proposal.keys() <= _PROPOSAL_FIELDS
        ):
            raise ValueError("memory proposal fields are invalid")
        values = dict(proposal)
        values.setdefault("validity", {})
        values["memory_id"] = _normalized_memory_id(
            values.get("memory_id"), values.get("operation_key")
        )
        memory_proposal = MemoryChangeProposal(schema_version="1.0", **values)
        try:
            context = self._context_authority.trusted_personal_context(execution_context)
            if self._proposal_authority is not None:
                context, memory_proposal = await self._proposal_authority.authorize_proposal(
                    execution_context, context, memory_proposal
                )
        except PersonalAccessDenied as error:
            code = error.code if error.code in _SAFE_ACCESS_DENIED_CODES else None
            raise PersonalMemoryPermissionDenied(
                "Personal Memory authorization was denied",
                code=code,
            ) from error
        except PersonalError as error:
            raise ValueError("Personal Memory proposal was rejected") from error
        receipt = await asyncio.to_thread(
            self._service.repository.get_memory_operation_receipt,
            context,
            memory_proposal.operation_key,
        )
        return None if receipt is None else _receipt_projection(receipt)


def _normalized_memory_id(value: Any, operation_key: Any) -> str:
    """Return a UUID the proposal contract accepts.

    The memory contract requires UUID ids, but model proposals arrive with
    readable ids such as ``interest_anime``.  Background learning replaces the
    id with its task-scoped UUID after authorization, yet construction happens
    first and used to fail the whole proposal on formatting.  Normalize here so
    only payload/evidence/authority problems can reject a proposal.
    """

    text = value if isinstance(value, str) else ""
    try:
        return str(UUID(text))
    except ValueError:
        pass
    seed = operation_key if isinstance(operation_key, str) and operation_key else text
    return str(uuid5(NAMESPACE_URL, f"otakuneko:proposal:{seed}"))


def _receipt_projection(receipt: OperationReceipt) -> dict[str, Any]:
    return {
        "receipt_id": receipt.receipt_id,
        "effect_id": receipt.effect_id,
        "memory_id": receipt.memory_id,
        "memory_version": receipt.memory_version,
        "evidence_refs": list(receipt.evidence_refs),
    }


__all__ = [
    "PersonalExecutionContextAuthority",
    "PersonalMemoryPermissionDenied",
    "PersonalMemoryProposalToolService",
    "PersonalProposalAuthority",
]
