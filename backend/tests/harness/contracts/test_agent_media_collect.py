"""Contract tests for the Agent media-collect capability (ADR-0034)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from harness_adapters.business.definitions import (
    BUSINESS_WRITE_CAPABILITY_IDS,
    CAPABILITIES_BY_ID,
    MEDIA_MCP_CAPABILITIES,
    TOOL_NAME_BY_CAPABILITY,
    WIRE_INPUT_SCHEMAS_BY_CAPABILITY,
)
from harness_core.contracts.tools import (
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
)
from harness_core.policy.approval import requires_human_approval
from harness_core.policy.digests import normalize_arguments
from harness_core.tools.validation import validate_arguments
from otakuneko_backend.mcp.write_tools import _normalize_write_error_code

_FIXTURE = Path(__file__).parent.parent / "fixtures/contracts/agent_media_collect_v1.json"
_CAPABILITY_ID = "otakuneko.library_collect"


def _fixture() -> dict[str, Any]:
    return json.loads(_FIXTURE.read_text(encoding="utf-8"))


def test_catalog_exposes_collect_as_the_thirteenth_controlled_write() -> None:
    fixture = _fixture()
    definition = CAPABILITIES_BY_ID[_CAPABILITY_ID]

    writes = [
        item
        for item in MEDIA_MCP_CAPABILITIES
        if item.capability_id in BUSINESS_WRITE_CAPABILITY_IDS
    ]
    assert len(MEDIA_MCP_CAPABILITIES) == 25
    assert len(writes) == 13
    assert TOOL_NAME_BY_CAPABILITY[_CAPABILITY_ID] == fixture["tool_name"]
    assert definition.effect_class is EffectClass.WRITE
    assert definition.risk_class is RiskClass.MEDIUM
    assert definition.timeout_seconds == fixture["timeout_seconds"]
    assert definition.retry_class is RetryClass.NO_RETRY
    assert definition.idempotency_requirement is IdempotencyRequirement.REQUIRED
    assert definition.concurrency_class is ConcurrencyClass.SERIAL
    assert definition.reconciliation_mode is ReconciliationMode.QUERY
    assert definition.approval_policy_ref == fixture["approval_policy_ref"]
    assert definition.permission_requirements == (fixture["permission_requirement"],)
    assert definition.input_bounds == fixture["input_bounds_bytes"]
    assert requires_human_approval(definition) is True


def test_collect_input_schema_accepts_the_fixture_and_validates_output() -> None:
    fixture = _fixture()
    definition = CAPABILITIES_BY_ID[_CAPABILITY_ID]

    normalize_arguments(definition.input_schema, fixture["input"])
    validate_arguments(
        definition.output_schema,
        {"ok": True, "data": fixture["output"], "error": None},
    )

    wire = WIRE_INPUT_SCHEMAS_BY_CAPABILITY[_CAPABILITY_ID]
    assert wire["required"] == ["provider", "entity_type", "external_id", "request_key"]
    assert wire["properties"]["status"]["default"] == "planned"
    assert wire["additionalProperties"] is False


def test_collect_error_codes_are_normalized_to_the_frozen_mapping() -> None:
    for business_code, stable_code in _fixture()["error_codes"].items():
        assert _normalize_write_error_code(business_code) == stable_code

    assert _normalize_write_error_code("revision_mismatch") == "conflict"
    assert _normalize_write_error_code("revision_conflict") == "conflict"
    assert _normalize_write_error_code("unexpected_backend_code") == "internal_error"
