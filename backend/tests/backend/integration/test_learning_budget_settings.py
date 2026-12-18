"""HTTP contract for user-tunable background learning budgets."""

from __future__ import annotations

from pathlib import Path

from tests.backend.integration.test_browser_agent_tools import (
    _agent_config,
    _client,
    _setup_owner,
)

from harness_adapters.fakes.models import FakeModelB
from otakuneko_backend.http_api import create_app


def test_learning_settings_exposes_budget_limits_and_accepts_budget_only_update(
    tmp_path: Path,
) -> None:
    app = create_app(config=_agent_config(tmp_path), agent_model=FakeModelB())
    with _client(app) as client:
        assert _setup_owner(client)
        settings = client.get("/api/v2/personal/learning-settings")
        assert settings.status_code == 200, settings.text
        body = settings.json()
        assert body["background_budget_limits"] == {
            "max_evidence_items_per_run": 100,
            "max_runs_per_day": 1000,
        }
        assert body["effective_budget"]["max_evidence_items_per_run"] == 20

        updated = client.patch(
            "/api/v2/personal/learning-settings",
            headers={"Idempotency-Key": "budget-only-update"},
            json={
                "expected_version": body["settings"]["version"],
                "changes": {},
                "background_budget": {
                    "max_evidence_items_per_run": 6,
                    "max_runs_per_day": 2,
                },
            },
        )
        assert updated.status_code == 200, updated.text
        updated_body = updated.json()
        assert updated_body["settings"]["background_budget"] == {
            "max_evidence_items_per_run": 6,
            "max_runs_per_day": 2,
        }
        assert updated_body["settings"]["incremental_enabled"] is False
        assert updated_body["effective_budget"]["remaining_runs_today"] == 2

        raised = client.patch(
            "/api/v2/personal/learning-settings",
            headers={"Idempotency-Key": "budget-raise"},
            json={
                "expected_version": updated_body["settings"]["version"],
                "changes": {},
                "background_budget": {"max_runs_per_day": 24},
            },
        )
        assert raised.status_code == 200, raised.text
        raised_body = raised.json()
        assert raised_body["settings"]["background_budget"] == {
            "max_evidence_items_per_run": 6,
            "max_runs_per_day": 24,
        }
        assert raised_body["effective_budget"]["remaining_runs_today"] == 24

        rejected = client.patch(
            "/api/v2/personal/learning-settings",
            headers={"Idempotency-Key": "budget-ceiling"},
            json={
                "expected_version": raised_body["settings"]["version"],
                "changes": {},
                "background_budget": {"max_runs_per_day": 1001},
            },
        )
        assert rejected.status_code == 400, rejected.text
