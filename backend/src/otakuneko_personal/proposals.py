from __future__ import annotations

from typing import Protocol

from otakuneko_personal.contracts import (
    Evidence,
    MemoryChangeProposal,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import (
    EvidenceConflict,
    PersonalAccessDenied,
    SourceConflict,
)
from otakuneko_personal.ports import PersonalRepository


class CurrentSourceAuthority(Protocol):
    """Owner-side check that returns the currently authorized source version."""

    def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None: ...


class MemoryProposalValidator:
    def __init__(self, source_authority: CurrentSourceAuthority | None) -> None:
        self._source_authority = source_authority

    def validate_authority(
        self,
        context: TrustedPersonalContext,
        proposal: MemoryChangeProposal,
        repository: PersonalRepository,
    ) -> tuple[Evidence, ...]:
        if len(proposal.source_refs) != len(set(proposal.source_refs)):
            raise SourceConflict("memory proposal contains duplicate source references")
        if len(proposal.evidence_refs) != len(set(proposal.evidence_refs)):
            raise EvidenceConflict("memory proposal contains duplicate evidence references")

        sources: list[SourceRef] = []
        for source_ref_id in proposal.source_refs:
            source = repository.get_source(context.tenant_id, context.subject_ref, source_ref_id)
            if source is None:
                raise SourceConflict(
                    "memory proposal references a source outside its subject scope"
                )
            sources.append(source)

        evidence: list[Evidence] = []
        for evidence_id in proposal.evidence_refs:
            item = repository.get_evidence(context.tenant_id, context.subject_ref, evidence_id)
            if item is None or item.valid_status != "valid":
                raise EvidenceConflict("memory proposal references unavailable evidence")
            if item.source_ref_id not in proposal.source_refs:
                raise EvidenceConflict("evidence source is missing from the proposal scope")
            evidence.append(item)

        if (proposal.source_refs or proposal.evidence_refs) and self._source_authority is None:
            raise PersonalAccessDenied("current source owner authorization is required")

        for source in sources:
            assert self._source_authority is not None
            current_version = self._source_authority.current_source_version(context, source)
            if current_version is None:
                raise PersonalAccessDenied("source owner denied current access")
            if current_version != source.source_version:
                raise SourceConflict("source version changed before memory proposal commit")
        return tuple(evidence)
