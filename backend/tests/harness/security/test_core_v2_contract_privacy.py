"""Privacy invariants for the W0 internal/public stream contract examples."""

from __future__ import annotations

import json
from pathlib import Path

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "runtime_loop_v2.json"


def test_public_progress_fixture_excludes_internal_tool_arguments() -> None:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    internal = fixture["internal_proposal_example"]
    public = fixture["public_progress_example"]

    serialized_public = json.dumps(public, ensure_ascii=False).casefold()
    assert internal["parsed_arguments"]["query"] not in serialized_public
    assert "proposal_json_chunk" not in serialized_public
    for forbidden in (
        "reasoning",
        "chain_of_thought",
        "api_key",
        "secret",
        "provider_payload",
    ):
        assert forbidden not in serialized_public
