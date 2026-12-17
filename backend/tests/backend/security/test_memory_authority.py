from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import (
    Evidence,
    MemoryChangeProposal,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.repository import PersonalRepository

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"


class FakeCurrentSourceAuthority:
    def __init__(self, version: str | None) -> None:
        self.version = version

    def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        if (source.tenant_id, source.subject_ref) != (context.tenant_id, context.subject_ref):
            return None
        return self.version


def _setup(tmp_path: Path):
    fixture: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    context = TrustedPersonalContext(
        **{**fixture["context"], "scopes": frozenset(fixture["context"]["scopes"])}
    )
    repository = PersonalRepository(SqliteDatabase(tmp_path / "authority.sqlite3"))
    repository.migrate()
    source = SourceRef(**fixture["source"])
    repository.add_source(source)
    repository.add_evidence(Evidence(**fixture["evidence"]))
    authority = FakeCurrentSourceAuthority(source.source_version)
    service = PersonalMemoryService(
        repository,
        PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
        source_authority=authority,
    )
    service.register_builtin_types(context)
    memory = fixture["memory"]
    proposal = MemoryChangeProposal(
        schema_version="1.0",
        operation="create",
        memory_id=memory["memory_id"],
        type_id=memory["type_id"],
        type_version=memory["type_version"],
        payload=memory["payload"],
        source_refs=tuple(memory["source_refs"]),
        evidence_refs=tuple(memory["evidence_refs"]),
        applicability=memory["applicability"],
        expected_version=0,
        operation_key="authority-test",
    )
    return context, service, proposal, authority


def test_model_proposal_cannot_claim_user_asserted_origin(tmp_path: Path) -> None:
    context, service, proposal, _ = _setup(tmp_path)

    with pytest.raises(PersonalAccessDenied, match="user statement"):
        service.apply(context, replace(proposal, assertion_origin="user_statement"))


def test_untrusted_inference_without_evidence_is_never_labeled_user_fact(
    tmp_path: Path,
) -> None:
    context, service, proposal, _ = _setup(tmp_path)
    inference = replace(
        proposal,
        source_refs=(),
        evidence_refs=(),
        operation_key="unsupported-inference",
    )

    service.apply(context, inference)
    record = service.repository.get_memory(
        context.tenant_id, context.subject_ref, inference.memory_id
    )

    assert record is not None
    assert record.assertion_origin == "model_inference"
    assert record.verification_state == "unverified"


def test_explicit_user_statement_path_requires_trusted_host_scope(
    tmp_path: Path,
) -> None:
    context, service, proposal, _ = _setup(tmp_path)

    with pytest.raises(PersonalAccessDenied, match="personal.memory.write.user_asserted"):
        service.apply_user_statement(context, proposal)

    authorized = replace(
        context,
        scopes=context.scopes | {"personal.memory.write.user_asserted"},
    )
    receipt = service.apply_user_statement(authorized, proposal)
    record = service.repository.get_memory(
        context.tenant_id, context.subject_ref, proposal.memory_id
    )

    assert receipt.memory_version == 1
    assert record is not None and record.assertion_origin == "user_statement"


def test_source_reference_must_match_current_owner_version(tmp_path: Path) -> None:
    context, service, proposal, authority = _setup(tmp_path)
    authority.version = None

    with pytest.raises(PersonalAccessDenied, match="source owner"):
        service.apply(context, proposal)
