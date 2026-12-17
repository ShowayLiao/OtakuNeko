"""Contract tests for the first-party Personal MCP capabilities."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from harness_adapters.personal_definitions import (
    CAPABILITIES_BY_ID,
    PERSONAL_MCP_CAPABILITIES,
    PERSONAL_READ_CAPABILITIES,
    PERSONAL_WRITE_CAPABILITIES,
    WIRE_INPUT_SCHEMAS_BY_CAPABILITY,
)
from harness_core.contracts.tools import EffectClass
from harness_core.policy.digests import normalize_arguments
from harness_core.tools.validation import validate_arguments
from otakuneko_backend.mcp.personal_goals import register_personal_goal_tools
from otakuneko_backend.mcp.server import SafeMCPServer


def _strip_annotations(schema: dict[str, Any]) -> dict[str, Any]:
    """Drop the MCP SDK's title/description annotations before comparing schemas."""

    stripped: dict[str, Any] = {}
    for key, value in schema.items():
        if key in {"title", "description"}:
            continue
        if isinstance(value, dict):
            stripped[key] = _strip_annotations(value)
        elif isinstance(value, list):
            stripped[key] = [
                _strip_annotations(item) if isinstance(item, dict) else item for item in value
            ]
        else:
            stripped[key] = value
    return stripped


def test_personal_capabilities_match_the_live_mcp_tool_directory() -> None:
    async def run() -> None:
        server = SafeMCPServer(name="personal-test", version="0.0.0", instructions="")
        register_personal_goal_tools(server, SimpleNamespace(identity=None))
        tools = await server.list_tools()

        advertised = {tool.name: _strip_annotations(tool.input_schema) for tool in tools}
        expected_names = {
            capability_id.removeprefix("otakuneko.") for capability_id in CAPABILITIES_BY_ID
        }
        assert set(advertised) == expected_names
        for capability_id, wire_schema in WIRE_INPUT_SCHEMAS_BY_CAPABILITY.items():
            tool_name = capability_id.removeprefix("otakuneko.")
            assert wire_schema["additionalProperties"] is False
            assert advertised[tool_name] == _strip_annotations(dict(wire_schema))

    asyncio.run(run())


def test_personal_capability_schemas_are_supported_by_harness_core() -> None:
    examples = {
        "otakuneko.personal_goal_list": {},
        "otakuneko.personal_goal_get": {"goal_id": "goal-1"},
        "otakuneko.personal_goal_overdue": {},
        "otakuneko.personal_schedule_list": {},
        "otakuneko.personal_schedule_get": {"schedule_id": "schedule-1"},
        "otakuneko.personal_schedule_upcoming": {},
        "otakuneko.personal_goal_create": {
            "title": "Read more",
            "operation_key": "goal-create-1",
        },
        "otakuneko.personal_goal_update": {
            "goal_id": "goal-1",
            "expected_version": 1,
            "operation_key": "goal-update-1",
        },
        "otakuneko.personal_schedule_create": {
            "title": "Watch episode",
            "starts_at": "2026-12-01T20:00:00+08:00",
            "operation_key": "schedule-create-1",
        },
        "otakuneko.personal_schedule_update": {
            "schedule_id": "schedule-1",
            "expected_version": 1,
            "operation_key": "schedule-update-1",
        },
        "otakuneko.personal_schedule_cancel": {
            "schedule_id": "schedule-1",
            "expected_version": 1,
            "operation_key": "schedule-cancel-1",
        },
    }

    for capability_id, definition in CAPABILITIES_BY_ID.items():
        normalize_arguments(definition.input_schema, examples[capability_id])
        validate_arguments(
            definition.output_schema,
            {"ok": True, "data": {}, "error": None},
        )


def test_personal_read_and_write_capability_metadata() -> None:
    assert len(PERSONAL_MCP_CAPABILITIES) == 11
    assert len(PERSONAL_READ_CAPABILITIES) == 6
    assert len(PERSONAL_WRITE_CAPABILITIES) == 5

    for definition in PERSONAL_READ_CAPABILITIES:
        assert definition.effect_class is EffectClass.READ
        assert definition.timeout_seconds == 8.0
        assert definition.approval_policy_ref is None
        assert definition.permission_requirements in {
            ("personal.goal.read",),
            ("personal.schedule.read",),
        }

    for definition in PERSONAL_WRITE_CAPABILITIES:
        assert definition.effect_class is EffectClass.WRITE
        assert definition.timeout_seconds == 15.0
        assert definition.approval_policy_ref is not None
        assert definition.permission_requirements in {
            ("personal.goal.write",),
            ("personal.schedule.write",),
        }
