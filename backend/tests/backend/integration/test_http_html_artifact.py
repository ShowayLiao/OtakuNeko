from dataclasses import replace
from pathlib import Path

from tests.backend.integration.test_http_agent_api import (
    _TEST_MODEL_TARGET,
    _client,
    _create_agent_session,
    _secure_agent_config,
    _setup_owner,
    _wait_for_run_terminal,
)
from tests.backend.integration.test_http_genui import (
    _accept,
    _accept_body,
    _app,
    _final_model,
    _wait_for_entries,
)
from tests.harness.integration.test_html_artifact import ANSWER, OPTIONS, artifact_service


def test_http_artifact_negotiation(tmp_path: Path) -> None:
    model = _final_model(ANSWER)
    app = _app(_secure_agent_config(tmp_path / "business.sqlite3"), artifact_service(model))
    with _client(app) as client:
        _setup_owner(client)
        session_id = _create_agent_session(client, "artifact-session")
        request = _accept_body("artifact-run", text="做一个可筛选的图表") | OPTIONS
        for value in (
            None,
            {},
            {"spec_version": 1},
            {"spec_version": True, "kit_version": "1.0"},
            {"spec_version": 1.0, "kit_version": "1.0"},
            {"spec_version": 1, "kit_version": "2.0"},
            OPTIONS["html_artifact"] | {"extra": True},
        ):
            assert (
                _accept(client, session_id, request | {"html_artifact": value}).status_code == 400
            )
        for version in (None, 1):
            invalid = _accept_body(
                "artifact-run", genui={"spec_version": version} if version else None
            )
            invalid["html_artifact"] = OPTIONS["html_artifact"]
            assert _accept(client, session_id, invalid).status_code == 400
        assert not model.requests
        response = _accept(client, session_id, request)
        assert response.status_code == 202, response.text
        run_id = response.json()["run_id"]
        _wait_for_run_terminal(client, session_id, run_id)
        rows = _wait_for_entries(client, session_id, 2)
        assert "html_artifact" not in rows[0]
        row = rows[1]
        assert row["genui"] == {"spec_version": 2} and row["content"] == ANSWER
        assert row["source_version"] and row["run_id"] == run_id
        assert row["html_artifact"] == OPTIONS["html_artifact"] | {
            "status": "ready",
            "mode": "kit",
            "title": "作品",
            "first_line": 2,
            "last_line": 3,
        }
        assert len(model.requests) == 1
        assert any(
            "data-list" in msg.content and "data-chart" in msg.content
            for msg in model.requests[0].messages
        )


def test_capabilities_follow_genui_switch(tmp_path: Path) -> None:
    for enabled in (True, False):
        config = replace(
            _secure_agent_config(tmp_path / f"{enabled}.sqlite3"), genui_enabled=enabled
        )
        with _client(_app(config, artifact_service(_final_model("ok")))) as client:
            _setup_owner(client)
            if not enabled:
                session_id = _create_agent_session(client, "disabled-session")
                assert (
                    _accept(client, session_id, _accept_body("disabled-run") | OPTIONS).status_code
                    == 400
                )
            client.headers.pop("x-model-credential", None)
            response = client.post(
                "/api/v2/agent/models/capabilities",
                json={"schema_version": "1.0", "model": _TEST_MODEL_TARGET},
            )
            assert response.status_code == 200
            if enabled:
                assert response.json()["html_artifact"] == {
                    "spec_versions": [1],
                    "kit_version": "1.0",
                }
            else:
                assert "html_artifact" not in response.json()
