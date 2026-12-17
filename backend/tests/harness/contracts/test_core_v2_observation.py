"""Core v2 contract tests for persisted model-visible tool observations."""

from __future__ import annotations

import json
from dataclasses import replace

from harness_core.contracts.codec import digest_json
from harness_core.contracts.tools import ToolResult, ToolStatus
from harness_core.events.observations import Observation


def _result(output: dict[str, object]) -> ToolResult:
    return ToolResult(
        invocation_id="inv-observation-1",
        status=ToolStatus.SUCCEEDED,
        output=output,
    )


def test_observation_v2_digest_covers_the_complete_safe_projection() -> None:
    raw_output: dict[str, object] = {
        "query": "science fiction",
        "items": [{"title": "Example"}],
        "api_key": "remove-this-key",
        "nested": {"password": "remove-this-password", "label": "visible"},
    }
    expected_output = {
        "query": "science fiction",
        "items": [{"title": "Example"}],
        "nested": {"label": "visible"},
    }

    observation = Observation.from_result(
        capability_id="catalog",
        action_id="search",
        result=_result(raw_output),
    )

    payload = json.loads(observation.content)
    assert payload["output"] == expected_output
    assert observation.projection_version == "observation-projection-v2"
    assert observation.output_digest == digest_json(expected_output)
    assert observation.observation_digest == digest_json(
        {
            "projection_version": "observation-projection-v2",
            "invocation_id": observation.invocation_id,
            "capability_id": observation.capability_id,
            "action_id": observation.action_id,
            "status": observation.status.value,
            "content": observation.content,
            "output_digest": observation.output_digest,
            "error_code": observation.error_code,
        }
    )


def test_legacy_journal_result_keeps_its_stored_projection_and_digest() -> None:
    stored_output: dict[str, object] = {
        "query": "science fiction",
        "items": [{"title": "Example"}],
    }
    legacy_result = _result(stored_output)

    observation = Observation.from_journal_result(
        capability_id="catalog",
        action_id="search",
        result=legacy_result,
    )

    assert observation.projection_version == "observation-projection-v1"
    assert observation.content == (
        '{"output":{"items":[{"title":"Example"}],"query":"science fiction"},"status":"succeeded"}'
    )
    assert observation.output_digest == legacy_result.output_digest
    assert observation.observation_digest is None


def test_tool_result_projection_version_round_trips_without_changing_legacy_shape() -> None:
    legacy = _result({"query": "science fiction", "items": []})
    assert "output_projection_version" not in legacy.to_dict()

    projected = replace(
        legacy,
        output_projection_version="observation-projection-v2",
    )
    restored = ToolResult.from_dict(projected.to_dict())

    assert restored == projected
