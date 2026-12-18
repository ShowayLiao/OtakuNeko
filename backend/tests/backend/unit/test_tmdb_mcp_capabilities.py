"""Unit contracts for the read-only TMDB MCP capabilities (Batch15 P2)."""

from __future__ import annotations

import harness_adapters.business as business_adapters
from harness_adapters.business import (
    TMDB_MCP_CAPABILITIES,
    TMDB_TOOL_NAME_BY_CAPABILITY,
    TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY,
)
from harness_core.contracts.tools import (
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
)

_EXPECTED_CAPABILITY_IDS = (
    "tmdb.search",
    "tmdb.discover",
    "tmdb.work",
    "tmdb.season",
    "tmdb.episode",
)
_EXPECTED_WIRE_TOOL_NAMES = {
    "tmdb.search": "tmdb_search",
    "tmdb.discover": "tmdb_discover",
    "tmdb.work": "tmdb_get_work",
    "tmdb.season": "tmdb_get_season",
    "tmdb.episode": "tmdb_get_episode",
}
_EXPECTED_OUTPUT_BOUNDS = {
    "tmdb.search": 96 * 1024,
    "tmdb.discover": 96 * 1024,
    "tmdb.work": 64 * 1024,
    "tmdb.season": 192 * 1024,
    "tmdb.episode": 192 * 1024,
}
_EXPECTED_REQUIRED_FIELDS = {
    "tmdb.search": ["query"],
    "tmdb.discover": ["media_type"],
    "tmdb.work": ["media_type", "external_id"],
    "tmdb.season": ["external_id", "season_number"],
    "tmdb.episode": ["external_id", "season_number", "episode_number"],
}


def test_tmdb_capabilities_are_read_only_and_bounded() -> None:
    definitions = {definition.capability_id: definition for definition in TMDB_MCP_CAPABILITIES}
    assert tuple(definitions) == _EXPECTED_CAPABILITY_IDS

    for capability_id, definition in definitions.items():
        assert definition.capability_version == "1.0.0"
        assert definition.action_id == "read"
        assert definition.effect_class is EffectClass.READ
        assert definition.risk_class is RiskClass.LOW
        assert definition.permission_requirements == ("catalog.read",)
        assert definition.approval_policy_ref is None
        assert definition.timeout_seconds == 10.0
        assert definition.retry_class is RetryClass.READ_ONLY_RETRY
        assert definition.idempotency_requirement is IdempotencyRequirement.NONE
        assert definition.concurrency_class is ConcurrencyClass.PARALLEL_SAFE
        assert definition.input_bounds == 4 * 1024
        assert definition.output_bounds == _EXPECTED_OUTPUT_BOUNDS[capability_id]
        description = definition.description
        assert "TMDB" in description
        assert "read-only" in description
        assert "not endorsed or certified by TMDB" in description


def test_tmdb_capability_wire_schemas_stay_bounded_and_required() -> None:
    assert sorted(TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY) == sorted(_EXPECTED_CAPABILITY_IDS)
    for capability_id, definition in (
        (definition.capability_id, definition) for definition in TMDB_MCP_CAPABILITIES
    ):
        schema = TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY[capability_id]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert schema["required"] == _EXPECTED_REQUIRED_FIELDS[capability_id]
        properties = schema["properties"]
        assert (
            set(properties)
            - {
                "query",
                "media_type",
                "country",
                "category",
                "page",
                "language",
                "external_id",
                "season_number",
                "episode_number",
            }
            == set()
        )
        assert "principal_id" not in properties
        assert "tenant_id" not in properties
        assert "scopes" not in properties
        assert definition.input_schema["type"] == "object"
        assert definition.input_schema["additionalProperties"] is False

    search = TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY["tmdb.search"]
    assert search["properties"]["query"]["maxLength"] == 200
    assert search["properties"]["media_type"]["enum"] == ["all", "movie", "tv"]
    assert search["properties"]["page"]["minimum"] == 1
    assert search["properties"]["page"]["maximum"] == 500
    assert search["properties"]["media_type"]["default"] == "all"

    work = TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY["tmdb.work"]
    assert work["properties"]["external_id"]["pattern"] == "^[1-9][0-9]{0,31}$"

    episode = TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY["tmdb.episode"]
    assert episode["properties"]["season_number"]["minimum"] == 0
    assert episode["properties"]["episode_number"]["minimum"] == 1
    assert episode["properties"]["episode_number"]["maximum"] == 10000

    discover = TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY["tmdb.discover"]
    assert discover["properties"]["country"]["anyOf"][0]["pattern"] == "^[A-Z]{2}$"


def test_tmdb_projected_schemas_drop_constraints_the_core_cannot_validate() -> None:
    # The wire schemas keep JSON Schema ``pattern`` for the MCP SDK, but the core
    # capability projection must only keep constraints its validator understands.
    projected = {
        definition.capability_id: definition.input_schema for definition in TMDB_MCP_CAPABILITIES
    }
    for capability_id in ("tmdb.work", "tmdb.season", "tmdb.episode"):
        external_id = projected[capability_id]["properties"]["external_id"]
        assert external_id == {"type": "string"}
    assert projected["tmdb.discover"]["properties"]["country"] == {"type": "string"}
    for schema in projected.values():
        assert "pattern" not in repr(schema)


def test_tmdb_wire_tool_names_are_distinct_and_exported() -> None:
    assert TMDB_TOOL_NAME_BY_CAPABILITY == _EXPECTED_WIRE_TOOL_NAMES
    assert set(TMDB_TOOL_NAME_BY_CAPABILITY) == set(_EXPECTED_CAPABILITY_IDS)
    assert len(set(TMDB_TOOL_NAME_BY_CAPABILITY.values())) == len(_EXPECTED_WIRE_TOOL_NAMES)
    for name in (
        "TMDB_MCP_CAPABILITIES",
        "TMDB_TOOL_NAME_BY_CAPABILITY",
        "TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY",
    ):
        assert name in business_adapters.__all__
        assert getattr(business_adapters, name) is not None


def test_tmdb_capabilities_are_not_part_of_the_media_mcp_surface() -> None:
    media_capability_ids = {
        definition.capability_id for definition in business_adapters.MEDIA_MCP_CAPABILITIES
    }
    assert media_capability_ids.isdisjoint(_EXPECTED_CAPABILITY_IDS)
