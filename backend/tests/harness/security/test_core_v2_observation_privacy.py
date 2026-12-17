"""Privacy boundaries for the versioned Observation projection."""

from __future__ import annotations

import json

from harness_core.contracts.tools import ToolResult, ToolStatus
from harness_core.events.observations import Observation


def test_projection_removes_sensitive_keys_but_does_not_scan_text_values() -> None:
    observation = Observation.from_result(
        capability_id="catalog",
        action_id="search",
        result=ToolResult(
            invocation_id="inv-privacy-1",
            status=ToolStatus.SUCCEEDED,
            output={
                "api_key": "credential-under-sensitive-key",
                "nested": {
                    "ACCESS_TOKEN": "token-under-sensitive-key",
                    "note": "literal text that resembles a secret remains unchanged",
                },
            },
        ),
    )

    content = json.loads(observation.content)
    assert content["output"] == {
        "nested": {"note": "literal text that resembles a secret remains unchanged"}
    }
    assert "credential-under-sensitive-key" not in observation.content
    assert "token-under-sensitive-key" not in observation.content
    assert "literal text that resembles a secret remains unchanged" in observation.content
