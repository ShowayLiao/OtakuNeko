"""Contract tests for the first-party TMDB MCP read capabilities (Batch15).

The TMDB sidecar is a deliberately tiny, read-only surface over a third-party
data source. These tests pin the contract other work packages build on: five
capabilities, read-only metadata, the `catalog.read` scope, the wire tool names,
the bounded input schemas and the oversized-output guards.
"""

from __future__ import annotations

from typing import Any

from harness_adapters.business import (
    TMDB_MCP_CAPABILITIES,
    TMDB_TOOL_NAME_BY_CAPABILITY,
    TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY,
)
from harness_adapters.business.definitions import (
    CAPABILITIES_BY_ID,
    TOOL_NAME_BY_CAPABILITY,
)
from harness_core.contracts.tools import (
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
)
from harness_core.policy.digests import normalize_arguments
from harness_core.tools.validation import validate_arguments

_TMDB_CAPABILITY_IDS = (
    "tmdb.search",
    "tmdb.discover",
    "tmdb.work",
    "tmdb.season",
    "tmdb.episode",
)

_EXPECTED_WIRE_NAMES = {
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

_EXPECTED_PROPERTY_CONSTRAINTS: dict[str, dict[str, dict[str, Any]]] = {
    "tmdb.search": {
        "query": {"minLength": 1, "maxLength": 200},
        "media_type": {"enum": ["all", "movie", "tv"]},
        "page": {"minimum": 1, "maximum": 500},
    },
    "tmdb.discover": {
        "media_type": {"enum": ["movie", "tv"]},
        "page": {"minimum": 1, "maximum": 500},
    },
    "tmdb.work": {
        "media_type": {"enum": ["movie", "tv"]},
        "external_id": {"type": "string"},
    },
    "tmdb.season": {
        "external_id": {"type": "string"},
        "season_number": {"minimum": 0, "maximum": 1000},
    },
    "tmdb.episode": {
        "external_id": {"type": "string"},
        "season_number": {"minimum": 0, "maximum": 1000},
        "episode_number": {"minimum": 1, "maximum": 10000},
    },
}

_EXAMPLE_ARGUMENTS: dict[str, dict[str, Any]] = {
    "tmdb.search": {"query": "Dune"},
    "tmdb.discover": {"media_type": "movie"},
    "tmdb.work": {"media_type": "movie", "external_id": "603"},
    "tmdb.season": {"external_id": "1396", "season_number": 1},
    "tmdb.episode": {"external_id": "1396", "season_number": 1, "episode_number": 1},
}


def test_tmdb_capability_directory_is_read_only_and_bounded() -> None:
    assert tuple(definition.capability_id for definition in TMDB_MCP_CAPABILITIES) == (
        _TMDB_CAPABILITY_IDS
    )
    assert len(TMDB_MCP_CAPABILITIES) == len(_TMDB_CAPABILITY_IDS)
    for definition in TMDB_MCP_CAPABILITIES:
        assert definition.effect_class is EffectClass.READ
        assert definition.risk_class is RiskClass.LOW
        assert definition.permission_requirements == ("catalog.read",)
        assert definition.approval_policy_ref is None
        assert definition.retry_class is RetryClass.READ_ONLY_RETRY
        assert definition.idempotency_requirement is IdempotencyRequirement.NONE
        assert definition.concurrency_class is ConcurrencyClass.PARALLEL_SAFE
        assert definition.timeout_seconds == 10.0
        assert definition.input_bounds == 4 * 1024
        assert definition.output_bounds == _EXPECTED_OUTPUT_BOUNDS[definition.capability_id]
        assert definition.capability_version
        assert definition.action_id
        # TMDB payloads are untrusted third-party text, so the tool description has
        # to say so and keep the read-only, no-local-state contract visible.
        assert "third-party TMDB data" in definition.description
        assert "read-only" in definition.description


def test_tmdb_wire_names_and_input_schemas_match_the_capability_contract() -> None:
    assert set(TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY) == set(_TMDB_CAPABILITY_IDS)
    assert TMDB_TOOL_NAME_BY_CAPABILITY == _EXPECTED_WIRE_NAMES

    definitions = {definition.capability_id: definition for definition in TMDB_MCP_CAPABILITIES}
    for capability_id in _TMDB_CAPABILITY_IDS:
        schema = TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY[capability_id]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert schema["required"] == _EXPECTED_REQUIRED_FIELDS[capability_id]
        for field, constraints in _EXPECTED_PROPERTY_CONSTRAINTS[capability_id].items():
            for key, expected in constraints.items():
                assert schema["properties"][field][key] == expected
        # The wire schema carries MCP-facing nullable annotations; the capability
        # input schema uses the harness-core projection and must accept the args.
        normalize_arguments(
            definitions[capability_id].input_schema,
            _EXAMPLE_ARGUMENTS[capability_id],
        )

    for definition in TMDB_MCP_CAPABILITIES:
        assert definition.input_schema["type"] == "object"
        assert definition.input_schema["additionalProperties"] is False
        validate_arguments(
            definition.output_schema,
            {"ok": True, "data": {}, "error": None},
        )


def test_tmdb_capabilities_stay_out_of_the_media_capability_directory() -> None:
    # The TMDB sidecar has its own capability directory; the Media/business
    # capability directory and tool names must stay unchanged.
    assert all(capability_id not in CAPABILITIES_BY_ID for capability_id in _TMDB_CAPABILITY_IDS)
    assert set(TMDB_TOOL_NAME_BY_CAPABILITY).isdisjoint(TOOL_NAME_BY_CAPABILITY)
