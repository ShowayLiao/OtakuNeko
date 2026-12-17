from __future__ import annotations

import json
from pathlib import Path

import pytest

from otakuneko_personal.contracts import (
    AnalysisTask,
    Evidence,
    ForgetConstraint,
    MemoryRecord,
    OperationReceipt,
    SourceRef,
)
from otakuneko_personal.errors import InvalidPersonalPayload
from otakuneko_personal.types import (
    BUILTIN_PERSONAL_TYPES,
    PersonalInformationTypeRegistry,
    UnregisteredPersonalType,
)

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"


def _fixture() -> dict[str, object]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def test_personal_v1_fixture_loads_all_versioned_contracts() -> None:
    fixture = _fixture()

    source = SourceRef(**fixture["source"])
    evidence = Evidence(**fixture["evidence"])
    memory = MemoryRecord(**fixture["memory"])
    task = AnalysisTask(**fixture["task"])
    receipt = OperationReceipt(**fixture["receipt"])
    forget = ForgetConstraint(**fixture["forget_constraint"])

    assert fixture["fixture_schema_version"] == "1.0"
    assert fixture["type_registry"]["schema_version"] == "1.0"
    assert {
        value.schema_version for value in (source, evidence, memory, task, receipt, forget)
    } == {"1.0"}
    assert (
        len(
            {
                source.tenant_id,
                evidence.tenant_id,
                memory.tenant_id,
                task.tenant_id,
                receipt.tenant_id,
            }
        )
        == 1
    )
    assert evidence.source_ref_id == source.source_ref_id
    assert memory.evidence_refs == (evidence.evidence_id,)
    assert receipt.memory_version == memory.version
    assert forget.target_id == evidence.evidence_id
    assert forget.target_version == str(evidence.version)
    assert task.workflow_profile_version == 1
    assert task.authorization_version == 1
    assert task.exact_evidence_refs[0].version == evidence.version
    assert task.source_scope[0].source_version == source.source_version


def test_registry_uses_only_trusted_versioned_definitions() -> None:
    registry = PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES)

    assert registry.require("personal_fact", 1).owner_service == "memory"
    assert registry.require("interest_hypothesis", 1).type_version == 1
    assert registry.require("personal_fact", 1).schema_version == "1.0"
    with pytest.raises(UnregisteredPersonalType):
        registry.require("model_defined", 1)
    with pytest.raises(TypeError, match="trusted"):
        registry.register({"type_id": "model_defined", "type_version": 1})


def test_interest_hypothesis_confidence_is_one_of_five_levels() -> None:
    registry = PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES)
    definition = registry.require("interest_hypothesis", 1)
    confidence = next(
        field for field in definition.payload_schema if field.name == "confidence_level"
    )

    assert confidence.allowed_values == ("极低", "低", "中", "高", "极高")
    for value in confidence.allowed_values:
        definition.validate_payload(
            {
                "topic": "synthetic topic",
                "confidence_level": value,
                "evidence_set_version": 1,
            }
        )
    with pytest.raises(InvalidPersonalPayload):
        definition.validate_payload(
            {
                "topic": "synthetic topic",
                "confidence_level": "certain",
                "evidence_set_version": 1,
            }
        )


def test_request_shape_has_no_type_or_schema_registration_fields() -> None:
    from otakuneko_personal.contracts import MemoryChangeProposal

    values = {
        "schema_version": "1.0",
        "operation": "create",
        "memory_id": "60000000-0000-4000-8000-000000000002",
        "type_id": "personal_fact",
        "type_version": 1,
        "payload": {"statement": "A fact."},
        "source_refs": (),
        "evidence_refs": (),
        "applicability": {},
        "expected_version": 0,
        "operation_key": "memory-change-002",
    }
    for forbidden_field in (
        "subject_ref",
        "tenant_id",
        "schema",
        "owner_service",
        "allowed_operations",
        "status",
        "verification_state",
    ):
        with pytest.raises(TypeError, match=forbidden_field):
            MemoryChangeProposal(**{**values, forbidden_field: "model-controlled"})
