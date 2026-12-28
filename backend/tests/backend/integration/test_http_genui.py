"""HTTP contract tests for the GenUI interactive-output extension (task-2).

Covers: capability advertisement behind the deployment switch, strict
``genui`` request validation, stable rejection when the switch is off without
persisting a Run or calling the model, and the committed assistant transcript
row carrying ``genui: {"spec_version": 1}`` while old-client Runs stay plain.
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
from harness_application.sessions.service import SessionService
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole
from harness_core.contracts.rich_output import RICH_OUTPUT_PREFIX, encode_rich_document
from otakuneko_backend.http_api import create_app

_GENUI_LINE = (
    ':::otaku-ui-v1 {"specVersion":1,"root":{"type":"Stack","children":['
    '{"type":"ChoiceGroup","id":"genre","label":"电影类型","multiple":true,'
    '"options":[{"value":"mystery","label":"悬疑"},{"value":"scifi","label":"科幻"}]},'
    '{"type":"Button","label":"加入输入框","action":"addSelectionToComposer",'
    '"sources":["genre"]}]}}'
)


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
    client_request_id: str, *, genui: object = None, text: str = "先让我多选几个偏好。"
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "schema_version": "1.0",
        "client_request_id": client_request_id,
        "input": {"text": text},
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


def test_capabilities_advertise_genui_when_enabled(tmp_path: Path) -> None:
    model = _final_model("好的")
    harness = _service(model, _GatedReadTool())
    app = _app(_secure_agent_config(tmp_path / "business.sqlite3"), harness)
    with _client(app) as client:
        _setup_owner(client)
        client.headers.pop("x-model-credential", None)
        response = client.post(
            "/api/v2/agent/models/capabilities",
            json={"schema_version": "1.0", "model": _TEST_MODEL_TARGET},
        )
        assert response.status_code == 200, response.text
        assert response.json()["genui"] == {"spec_versions": [1, 2, 3]}


def test_capabilities_omit_genui_when_deployment_switch_is_off(tmp_path: Path) -> None:
    from tests.harness.integration.test_core_v2_early_dispatch import _service

    harness = _service(_final_model("好的"), _GatedReadTool())
    config = replace(_secure_agent_config(tmp_path / "business.sqlite3"), genui_enabled=False)
    app = _app(config, harness)
    with _client(app) as client:
        _setup_owner(client)
        client.headers.pop("x-model-credential", None)
        response = client.post(
            "/api/v2/agent/models/capabilities",
            json={"schema_version": "1.0", "model": _TEST_MODEL_TARGET},
        )
        assert response.status_code == 200, response.text
        assert "genui" not in response.json()


def test_accept_rejects_malformed_genui_with_invalid_request(tmp_path: Path) -> None:
    model = _final_model("好的")

    app = _app(
        _secure_agent_config(tmp_path / "business.sqlite3"),
        _service(model, _GatedReadTool()),
    )
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "genui-invalid-session")
        for index, value in enumerate(
            [
                {"spec_version": 4},
                {"spec_version": True},
                {"spec_version": 1, "extra": 1},
                {"spec_version": "1"},
                "genui",
            ]
        ):
            response = _accept(
                client,
                session_id,
                _accept_body(f"genui-invalid-{index}", genui=value),
            )
            assert response.status_code == 400, response.text
            assert response.json()["error"]["code"] == "invalid_request"
        entries = client.get(f"/api/v2/agent/sessions/{session_id}/transcript").json()
        assert entries["entries"] == []
        assert model.requests == ()


def test_accept_missing_genui_is_an_ordinary_run(tmp_path: Path) -> None:
    model = _final_model("好的")
    harness = _service(model, _GatedReadTool())
    app = _app(_secure_agent_config(tmp_path / "business.sqlite3"), harness)
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "genui-missing-session")
        response = _accept(client, session_id, _accept_body("genui-missing-run"))
        assert response.status_code == 202, response.text
        run_id = response.json()["run_id"]
        _wait_for_run_terminal(client, session_id, run_id)
        entries = _wait_for_entries(client, session_id, 2)
        assistant = [row for row in entries if row["role"] == "assistant"]
        assert len(assistant) == 1
        assert assistant[0].get("genui") is None
        request = asyncio.run(harness._admission.request_for_run(run_id))
        assert request is not None
        assert request.run_options == {}
        assert len(model.requests) == 1


def test_accept_rejects_explicit_null_floats_and_other_non_integer_spec_versions(
    tmp_path: Path,
) -> None:
    model = _final_model("好的")
    harness = _service(model, _GatedReadTool())
    app = _app(_secure_agent_config(tmp_path / "business.sqlite3"), harness)
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "genui-strict-malformed-session")
        for index, value in enumerate(
            [
                None,
                {"spec_version": 1.0},
                {"spec_version": 2.0},
                {"spec_version": 1.5},
                {"spec_version": True},
                {"spec_version": "1"},
                [],
                {},
            ]
        ):
            body = _accept_body(f"genui-strict-malformed-{index}")
            body["genui"] = value
            response = _accept(client, session_id, body)
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"]["code"] == "invalid_request", value
        entries = client.get(f"/api/v2/agent/sessions/{session_id}/transcript").json()
        assert entries["entries"] == []
        assert model.requests == ()


def test_disabled_deployment_rejects_malformed_genui_as_invalid_request(
    tmp_path: Path,
) -> None:
    model = _final_model("好的")
    harness = _service(model, _GatedReadTool())
    config = replace(_secure_agent_config(tmp_path / "business.sqlite3"), genui_enabled=False)
    app = _app(config, harness)
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "genui-disabled-strict-session")
        for index, (value, expected_code) in enumerate(
            [
                (None, "invalid_request"),
                ({"spec_version": 1.0}, "invalid_request"),
                ({"spec_version": 2.0}, "invalid_request"),
                ({"spec_version": True}, "invalid_request"),
                ({"spec_version": 2}, "genui_unavailable"),
                ({"spec_version": 1}, "genui_unavailable"),
            ]
        ):
            body = _accept_body(f"genui-disabled-strict-{index}")
            body["genui"] = value
            response = _accept(client, session_id, body)
            assert response.status_code == 400, (value, response.text)
            assert response.json()["error"]["code"] == expected_code, value
        entries = client.get(f"/api/v2/agent/sessions/{session_id}/transcript").json()
        assert entries["entries"] == []
        assert model.requests == ()


def test_ui_selection_reference_requires_genui_field(tmp_path: Path) -> None:
    model = _final_model("好的")
    harness = _service(model, _GatedReadTool())
    app = _app(_secure_agent_config(tmp_path / "business.sqlite3"), harness)
    reference = {
        "id": "ref-ui-1",
        "type": "ui_selection",
        "target": {
            "message_id": "run-old:assistant",
            "revision_id": "a" * 64,
            "block_index": 0,
            "control_id": "genre",
            "values": ["mystery"],
        },
    }
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "genui-ui-selection-gate-session")
        missing = _accept_body("genui-ui-gate-missing")
        missing["input"] = {"text": "选好了", "references": [reference]}
        response = _accept(client, session_id, missing)
        assert response.status_code == 400, response.text
        assert response.json()["error"]["code"] == "genui_unavailable"
        explicit_null = _accept_body("genui-ui-gate-null")
        explicit_null["input"] = {"text": "选好了", "references": [reference]}
        explicit_null["genui"] = None
        response = _accept(client, session_id, explicit_null)
        assert response.status_code == 400, response.text
        assert response.json()["error"]["code"] == "invalid_request"
        assert client.get(f"/api/v2/agent/sessions/{session_id}/transcript").json()["entries"] == []
        assert model.requests == ()


def test_disabled_deployment_transcript_keeps_historical_genui_version_marker(
    tmp_path: Path,
) -> None:
    model = _final_model("好的")
    harness = _service(model, _GatedReadTool())
    config = replace(_secure_agent_config(tmp_path / "business.sqlite3"), genui_enabled=False)
    app = _app(config, harness)
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "genui-disabled-history-session")
        assert harness._transcript.owner(session_id) is not None
        old_rows = (
            (
                1,
                "run-old-v1:assistant",
                "历史 v1 正文\n" + _GENUI_LINE,
            ),
            (
                2,
                "run-old-v2:assistant",
                "历史 v2 正文\n"
                + RICH_OUTPUT_PREFIX
                + '{"specVersion":2,"root":{"type":"Text","text":"旧卡片"}}',
            ),
        )
        for version, entry_id, content in old_rows:
            harness._transcript.append(
                session_id,
                TranscriptEntry(
                    entry_id=entry_id,
                    run_id=entry_id.split(":")[0],
                    role=MessageRole.ASSISTANT,
                    content=content,
                    interactive_ui_version=version,
                ),
            )
        rows = client.get(f"/api/v2/agent/sessions/{session_id}/transcript").json()["entries"]
        by_id = {row["entry_id"]: row for row in rows}
        assert by_id["run-old-v1:assistant"]["genui"] == {"spec_version": 1}
        assert by_id["run-old-v2:assistant"]["genui"] == {"spec_version": 2}
        assert _GENUI_LINE in by_id["run-old-v1:assistant"]["content"]
        assert RICH_OUTPUT_PREFIX in by_id["run-old-v2:assistant"]["content"]
        assert model.requests == ()


def test_accept_rejected_when_deployment_switch_is_off(tmp_path: Path) -> None:
    model = _final_model("好的")

    harness = _service(model, _GatedReadTool())
    config = replace(_secure_agent_config(tmp_path / "business.sqlite3"), genui_enabled=False)
    app = _app(config, harness)
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "genui-disabled-session")
        response = _accept(
            client,
            session_id,
            _accept_body("genui-disabled-run", genui={"spec_version": 1}),
        )
        assert response.status_code == 400, response.text
        assert response.json()["error"]["code"] == "genui_unavailable"
        entries = client.get(f"/api/v2/agent/sessions/{session_id}/transcript").json()
        assert entries["entries"] == []
        assert model.requests == ()


def _wait_for_entries(client: TestClient, session_id: str, expected: int) -> list[dict[str, Any]]:
    for _ in range(200):
        entries = client.get(f"/api/v2/agent/sessions/{session_id}/transcript").json()["entries"]
        if len(entries) >= expected:
            return entries
        time.sleep(0.02)
    raise AssertionError("transcript entries never appeared")


def test_enabled_run_commits_genui_version_and_old_client_stays_plain(
    tmp_path: Path,
) -> None:
    model = _final_model(f"先选喜欢的类型。\n{_GENUI_LINE}\n可以再选一天。", "好的")
    harness = _service(model, _GatedReadTool())
    app = _app(_secure_agent_config(tmp_path / "business.sqlite3"), harness)
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "genui-enabled-session")

        accepted = _accept(
            client,
            session_id,
            _accept_body("genui-enabled-run", genui={"spec_version": 1}),
        )
        assert accepted.status_code == 202, accepted.text
        run_id = accepted.json()["run_id"]
        _wait_for_run_terminal(client, session_id, run_id)

        persisted = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}").json()
        assert persisted["status"] == "succeeded"

        entries = _wait_for_entries(client, session_id, 2)
        assistant_rows = [row for row in entries if row["role"] == "assistant"]
        assert len(assistant_rows) == 1
        assert assistant_rows[0]["genui"] == {"spec_version": 1}
        assert ":::otaku-ui-v1 " in assistant_rows[0]["content"]
        # The persisted run admission reconstructs the negotiated option.
        request = asyncio.run(harness._admission.request_for_run(run_id))
        assert request is not None
        assert request.run_options == {"genui": {"spec_version": 1}}

        old_accepted = _accept(
            client, session_id, _accept_body("genui-old-client-run", text="普通消息")
        )
        assert old_accepted.status_code == 202, old_accepted.text
        old_run_id = old_accepted.json()["run_id"]
        _wait_for_run_terminal(client, session_id, old_run_id)
        entries = _wait_for_entries(client, session_id, 4)
        old_assistant = [
            row for row in entries if row["role"] == "assistant" and row["run_id"] == old_run_id
        ]
        assert len(old_assistant) == 1
        assert old_assistant[0].get("genui") is None
        old_request = asyncio.run(harness._admission.request_for_run(old_run_id))
        assert old_request is not None
        assert old_request.run_options == {}
        assert len(model.requests) == 2


def test_enabled_v2_run_commits_version_and_injects_rich_instruction(
    tmp_path: Path,
) -> None:
    rich_line = encode_rich_document(
        {
            "type": "Stack",
            "gap": 8,
            "children": [
                {"type": "Text", "text": "先选喜欢的类型。"},
                {
                    "type": "ChoiceGroup",
                    "id": "genre",
                    "label": "电影类型",
                    "multiple": False,
                    "options": [
                        {"value": "scifi", "label": "科幻"},
                        {"value": "drama", "label": "剧情"},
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
    model = _final_model(f"先选喜欢的类型。\n{rich_line}\n可以再选一天。")
    # The v2 instruction is ~2.5K chars; give this integration harness enough
    # context window and input budget (production browser runs use 64K windows).
    harness = _service(
        model,
        _GatedReadTool(),
        context_limit=8192,
        budget=make_budget(max_input_tokens=16384),
    )
    app = _app(_secure_agent_config(tmp_path / "business.sqlite3"), harness)
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "rich-enabled-session")

        accepted = _accept(
            client,
            session_id,
            _accept_body("rich-enabled-run", genui={"spec_version": 2}),
        )
        assert accepted.status_code == 202, accepted.text
        run_id = accepted.json()["run_id"]
        _wait_for_run_terminal(client, session_id, run_id)

        persisted = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}").json()
        assert persisted["status"] == "succeeded", persisted

        entries = _wait_for_entries(client, session_id, 2)
        assistant_rows = [row for row in entries if row["role"] == "assistant"]
        assert len(assistant_rows) == 1
        assert assistant_rows[0]["genui"] == {"spec_version": 2}
        assert RICH_OUTPUT_PREFIX in assistant_rows[0]["content"]

        request = asyncio.run(harness._admission.request_for_run(run_id))
        assert request is not None
        assert request.run_options == {"genui": {"spec_version": 2}}

        contents = [message.content for message in model.requests[0].messages]
        assert any(RICH_OUTPUT_PREFIX in content for content in contents)
        assert any("addSelectionToComposer" in content for content in contents)
