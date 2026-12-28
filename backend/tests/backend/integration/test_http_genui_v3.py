"""HTTP integration tests for Rich Content v3 negotiation, kill-switch & runtime wiring.

Covers:
* capability advertisement `[1, 2, 3]` vs `[1, 2]` (OTAKUNEKO_GENUI_V3_ENABLED=false);
* HTTP 400 `genui_unavailable` with zero silent downgrade when v3 is disabled;
* HTTP 400 `invalid_request` for malformed or unsupported (>3) spec versions;
* end-to-end Run with `genui: {"spec_version": 3}`: persists `run_options`,
  injects `rich-ui-v3` EXTENSION_PROTOCOL prompt instruction, persists
  `interactive_ui_version = 3`, projects fail-closed `schedule_provenance`
  (downgrading unverified `committed` to `plan_preview`), summarizes v3 history
  on follow-up turns, and resolves `ui_selection` on committed v3 cards.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient
from tests.backend.integration.test_http_agent_api import (
    _TEST_MODEL_TARGET,
    _client,
    _create_agent_session,
    _secure_agent_config,
    _setup_owner,
    _wait_for_run_terminal,
)
from tests.harness.integration.test_core_v2_early_dispatch import (
    _GatedReadTool,
    _service,
)
from tests.harness.support import make_budget

from harness_adapters.fakes.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_application.sessions.reference_resolution import SessionReferenceResolver
from harness_application.sessions.service import SessionService
from harness_core.contracts.rich_output_v3 import (
    RICH_V3_OUTPUT_PREFIX,
    encode_rich_v3_document,
)
from otakuneko_backend.http_api import create_app


def _final_model(*contents: str) -> ScriptedModel:
    return ScriptedModel(
        provider_id="browser-api-test",
        model_id="fixture-model",
        turns=tuple(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
                ),
                finish_reason=FinishReason.STOP,
            )
            for content in contents
        ),
        capabilities=fake_model_capabilities(),
    )


def _accept_body(
    client_request_id: str,
    *,
    genui: object = None,
    text: str = "帮我展示 v3 卡片。",
    references: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    input_payload: dict[str, Any] = {"text": text}
    if references is not None:
        input_payload["references"] = references
    body: dict[str, Any] = {
        "schema_version": "1.0",
        "client_request_id": client_request_id,
        "input": input_payload,
        "model": _TEST_MODEL_TARGET,
    }
    if genui is not None:
        body["genui"] = genui
    return body


def _accept(client: TestClient, session_id: str, body: dict[str, Any]) -> Any:
    return client.post(
        f"/api/v2/agent/sessions/{session_id}/runs",
        headers={"Idempotency-Key": body["client_request_id"]},
        json=body,
    )


def _app(config: Any, service: SessionService) -> Any:
    return create_app(config=config, agent_sessions=service, agent_writes_enabled=True)


def _wait_for_entries(client: TestClient, session_id: str, expected: int) -> list[dict[str, Any]]:
    for _ in range(200):
        entries = client.get(f"/api/v2/agent/sessions/{session_id}/transcript").json()["entries"]
        if len(entries) >= expected:
            return entries
        time.sleep(0.02)
    raise AssertionError("transcript entries never appeared")


def test_capabilities_advertise_v3_and_respect_independent_kill_switch(tmp_path: Path) -> None:
    harness = _service(_final_model("好的"), _GatedReadTool())
    # Default in Phase A: genui_enabled=True, genui_v3_enabled=False -> [1, 2]
    config_v3_off = _secure_agent_config(tmp_path / "v3off.sqlite3")
    app_off = _app(config_v3_off, harness)
    with _client(app_off) as client:
        _setup_owner(client)
        client.headers.pop("x-model-credential", None)
        res = client.post(
            "/api/v2/agent/models/capabilities",
            json={"schema_version": "1.0", "model": _TEST_MODEL_TARGET},
        )
        assert res.status_code == 200, res.text
        assert res.json()["genui"] == {"spec_versions": [1, 2]}

    # Explicitly enabling OTAKUNEKO_GENUI_V3_ENABLED -> [1, 2, 3]
    app_on = _app(
        replace(_secure_agent_config(tmp_path / "on.sqlite3"), genui_v3_enabled=True),
        harness,
    )
    with _client(app_on) as client:
        _setup_owner(client)
        client.headers.pop("x-model-credential", None)
        res = client.post(
            "/api/v2/agent/models/capabilities",
            json={"schema_version": "1.0", "model": _TEST_MODEL_TARGET},
        )
        assert res.status_code == 200, res.text
        assert res.json()["genui"] == {"spec_versions": [1, 2, 3]}


def test_v3_kill_switch_rejects_spec_version_3_without_silent_downgrade(tmp_path: Path) -> None:
    model = _final_model("好的")
    harness = _service(
        model,
        _GatedReadTool(),
        context_limit=8192,
        budget=make_budget(max_input_tokens=16384),
    )
    config = replace(_secure_agent_config(tmp_path / "business.sqlite3"), genui_v3_enabled=False)
    app = _app(config, harness)
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "v3-kill-switch-session")

        # Explicit v3 request returns HTTP 400 genui_unavailable (no silent downgrade!)
        res_v3 = _accept(
            client,
            session_id,
            _accept_body("v3-blocked-run", genui={"spec_version": 3}),
        )
        assert res_v3.status_code == 400, res_v3.text
        assert res_v3.json()["error"]["code"] == "genui_unavailable"
        assert client.get(f"/api/v2/agent/sessions/{session_id}/transcript").json()["entries"] == []
        assert model.requests == ()

        # Unsupported version 4 still returns invalid_request (shape check before switch)
        res_v4 = _accept(
            client,
            session_id,
            _accept_body("v4-invalid-run", genui={"spec_version": 4}),
        )
        assert res_v4.status_code == 400, res_v4.text
        assert res_v4.json()["error"]["code"] == "invalid_request"

        # v2 still succeeds cleanly while v3 is off
        res_v2 = _accept(
            client,
            session_id,
            _accept_body("v2-still-works-run", genui={"spec_version": 2}),
        )
        assert res_v2.status_code == 202, res_v2.text
        run_id = res_v2.json()["run_id"]
        _wait_for_run_terminal(client, session_id, run_id)
        entries = _wait_for_entries(client, session_id, 2)
        assistant = [row for row in entries if row["role"] == "assistant"]
        assert assistant[0]["genui"] == {"spec_version": 2}


def test_v3_run_end_to_end_instruction_provenance_history_and_ui_selection(
    tmp_path: Path,
) -> None:
    nav_line = encode_rich_v3_document(
        {"type": "Navigate", "target": "settings", "params": {"section": "ai.models"}}
    )
    # Model attempts to self-claim `committed` with NO server receipt -> must be downgraded!
    spoofed_schedule_line = encode_rich_v3_document(
        {
            "type": "ScheduleTimeline",
            "title": "周末观影",
            "provenance": "committed",
            "days": [
                {
                    "date": "2026-12-26",
                    "items": [{"title": "葬送的芙莉莲", "status": "confirmed"}],
                }
            ],
        }
    )
    interactive_line = encode_rich_v3_document(
        {
            "type": "Stack",
            "children": [
                {
                    "type": "ChoiceGroup",
                    "id": "genre",
                    "label": "偏好题材",
                    "multiple": False,
                    "options": [
                        {"value": "scifi", "label": "科幻"},
                        {"value": "mystery", "label": "悬疑"},
                    ],
                },
                {
                    "type": "Button",
                    "label": "加入输入框",
                    "action": "addSelectionToComposer",
                    "sources": ["genre"],
                },
            ],
        }
    )
    first_answer = f"给你整理好了：\n{nav_line}\n{spoofed_schedule_line}\n{interactive_line}"
    model = _final_model(first_answer, "收到你的选择！")
    harness = _service(
        model,
        _GatedReadTool(),
        context_limit=16384,
        budget=make_budget(max_input_tokens=32768),
    )
    harness._reference_resolver = SessionReferenceResolver(harness._transcript)
    app = _app(
        replace(_secure_agent_config(tmp_path / "business.sqlite3"), genui_v3_enabled=True),
        harness,
    )
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "rich-v3-e2e-session")

        # Turn 1: negotiate spec_version 3
        accepted = _accept(
            client,
            session_id,
            _accept_body("rich-v3-run-1", genui={"spec_version": 3}),
        )
        assert accepted.status_code == 202, accepted.text
        run_id = accepted.json()["run_id"]
        _wait_for_run_terminal(client, session_id, run_id)

        # Persisted run_options
        request = asyncio.run(harness._admission.request_for_run(run_id))
        assert request is not None
        assert request.run_options == {"genui": {"spec_version": 3}}

        # Verify rich-ui-v3 EXTENSION_PROTOCOL instruction was injected
        turn1_messages = [m.content for m in model.requests[0].messages]
        assert any(RICH_V3_OUTPUT_PREFIX in content for content in turn1_messages)
        assert any(
            "ScheduleTimeline" in content and "Navigate" in content for content in turn1_messages
        )

        # Verify transcript carries interactive_ui_version = 3 AND fail-closed schedule_provenance
        entries = _wait_for_entries(client, session_id, 2)
        assistant_rows = [row for row in entries if row["role"] == "assistant"]
        assert len(assistant_rows) == 1
        assistant_row = assistant_rows[0]
        assert assistant_row["genui"] == {"spec_version": 3}
        assert "schedule_provenance" in assistant_row
        sched_proj = assistant_row["schedule_provenance"]
        assert len(sched_proj) == 1
        assert sched_proj[0]["declared_provenance"] == "committed"
        assert sched_proj[0]["effective_provenance"] == "plan_preview"
        assert sched_proj[0]["server_verified"] is False
        assert sched_proj[0]["downgraded"] is True

        # Turn 2: submit ui_selection referencing block_index 2 of committed v3 assistant entry
        selection_ref = {
            "id": "ref-v3-ui-1",
            "type": "ui_selection",
            "target": {
                "message_id": assistant_row["entry_id"],
                "revision_id": assistant_row["source_version"],
                "block_index": 2,
                "control_id": "genre",
                "values": ["scifi"],
            },
        }
        accepted_2 = _accept(
            client,
            session_id,
            _accept_body(
                "rich-v3-run-2",
                genui={"spec_version": 3},
                text="就看这个",
                references=[selection_ref],
            ),
        )
        assert accepted_2.status_code == 202, accepted_2.text
        run_id_2 = accepted_2.json()["run_id"]
        _wait_for_run_terminal(client, session_id, run_id_2)

        # Verify Turn 2 history projected v3 blocks deterministically (no raw JSON replay!)
        turn2_history = [
            m.content for m in model.requests[1].messages if m.role.value == "assistant"
        ]
        assert len(turn2_history) == 1
        assert RICH_V3_OUTPUT_PREFIX not in turn2_history[0]
        assert "Navigate(settings:section=ai.models)" in turn2_history[0]
        assert "ScheduleTimeline《周末观影》" in turn2_history[0]
