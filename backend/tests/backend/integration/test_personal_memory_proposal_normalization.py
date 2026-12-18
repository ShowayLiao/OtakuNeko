from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import (
    Evidence,
    MemoryChangeProposal,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.tool import PersonalMemoryProposalToolService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.repository import PersonalRepository

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"
TASK_MEMORY_ID = str(uuid5(NAMESPACE_URL, "otakuneko:personal-task-memory:task-1"))


class _CurrentSourceAuthority:
    def __init__(self, versions: dict[str, str]) -> None:
        self.versions = versions

    def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        del context
        return self.versions.get(source.source_ref_id)


class _ContextAuthority:
    def __init__(self, context: TrustedPersonalContext) -> None:
        self.context = context

    def trusted_personal_context(self, execution_context: object) -> TrustedPersonalContext:
        del execution_context
        return self.context


class _TaskScopedAuthority:
    """Mirrors PersonalTaskProposalAuthority: frozen evidence and a task-scoped id."""

    def __init__(
        self,
        *,
        source_refs: tuple[str, ...],
        evidence_refs: tuple[str, ...],
    ) -> None:
        self.source_refs = source_refs
        self.evidence_refs = evidence_refs

    async def authorize_proposal(
        self,
        execution_context: object,
        context: TrustedPersonalContext,
        proposal: MemoryChangeProposal,
    ) -> tuple[TrustedPersonalContext, MemoryChangeProposal]:
        del execution_context
        UUID(proposal.memory_id)  # the model's readable id is normalized before this point
        return context, replace(
            proposal,
            operation="create",
            memory_id=TASK_MEMORY_ID,
            source_refs=self.source_refs,
            evidence_refs=self.evidence_refs,
            expected_version=0,
            operation_key="personal-task-memory:task-1",
            assertion_origin="model_inference",
            validity={"validity_basis": "model_inference"},
        )


def _service(
    tmp_path: Path,
) -> tuple[TrustedPersonalContext, PersonalRepository, PersonalMemoryService]:
    fixture: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    context = TrustedPersonalContext(
        **{**fixture["context"], "scopes": frozenset(fixture["context"]["scopes"])}
    )
    database = SqliteDatabase(tmp_path / "proposal-normalization.sqlite3")
    repository = PersonalRepository(database)
    repository.migrate()
    source = SourceRef(**fixture["source"])
    evidence = Evidence(**fixture["evidence"])
    repository.add_source(source)
    repository.add_evidence(evidence)
    service = PersonalMemoryService(
        repository,
        PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
        source_authority=_CurrentSourceAuthority({source.source_ref_id: source.source_version}),
    )
    service.register_builtin_types(context)
    return context, repository, service


def _proposal(**payload: Any) -> dict[str, Any]:
    return {
        "operation": "create",
        "memory_id": "interest_anime_readable",
        "type_id": "interest_hypothesis",
        "type_version": 1,
        "payload": payload,
        "source_refs": ["model-supplied-source"],
        "evidence_refs": ["model-supplied-evidence"],
        "applicability": {},
        "expected_version": 0,
        "operation_key": "stream-invocation-1",
    }


def test_learning_proposal_with_readable_memory_id_is_applied(tmp_path: Path) -> None:
    context, repository, service = _service(tmp_path)
    tool = PersonalMemoryProposalToolService(
        service,
        _ContextAuthority(context),
        proposal_authority=_TaskScopedAuthority(
            source_refs=("30000000-0000-4000-8000-000000000001",),
            evidence_refs=("50000000-0000-4000-8000-000000000001",),
        ),
    )

    receipt = asyncio.run(
        tool.apply_agent_proposal(
            object(),
            _proposal(topic="anime", confidence_level="低", evidence_set_version=1),
        )
    )

    assert receipt["memory_id"] == TASK_MEMORY_ID
    record = repository.get_memory(context.tenant_id, context.subject_ref, TASK_MEMORY_ID)
    assert record is not None
    assert record.assertion_origin == "model_inference"
    assert record.payload == {
        "topic": "anime",
        "confidence_level": "低",
        "evidence_set_version": 1,
    }


def test_learning_proposal_with_wrong_payload_fields_is_still_rejected(tmp_path: Path) -> None:
    context, _, service = _service(tmp_path)
    tool = PersonalMemoryProposalToolService(
        service,
        _ContextAuthority(context),
        proposal_authority=_TaskScopedAuthority(
            source_refs=("30000000-0000-4000-8000-000000000001",),
            evidence_refs=("50000000-0000-4000-8000-000000000001",),
        ),
    )

    with pytest.raises(ValueError):
        asyncio.run(
            tool.apply_agent_proposal(
                object(),
                _proposal(topic="anime", confidence=0.4, hypothesis="User likes anime."),
            )
        )
