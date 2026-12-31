"""Regression tests for Issue #125 item 4: personal schedule postpone + watch plan isolation."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from tests.backend.integration.test_browser_agent_tools import _client
from tests.backend.integration.test_http_media import _config

from otakuneko_backend.http_api import create_app
from otakuneko_services.contracts import utc_now
from otakuneko_services.normalization import normalize_catalog_title


def _personal_app_config(tmp_path: Path):
    return replace(
        _config(tmp_path / "business.sqlite3"),
        agent_data_dir=tmp_path / "agent-data",
        agent_model_endpoints=("https://provider.example/v1",),
        public_origin="https://localhost:3443",
        frontend_proxy_secret="synthetic-frontend-proxy-secret-with-32-bytes",
        allow_local_auth_via_proxy=True,
    )


def _seed_media(app, *, title: str) -> str:
    media_id = str(uuid4())
    now = utc_now().isoformat()
    with app.state.backend_services.repositories.transaction() as tx:
        tx.create_public_media(
            media_id,
            "anime",
            "work",
            title,
            "provider",
            original_language="ja",
            release_year=2025,
            now=now,
        )
        tx.upsert_title(
            str(uuid4()),
            media_id,
            title=title,
            title_type="primary",
            language="",
            normalized_title=normalize_catalog_title(title),
            source="provider",
            source_updated_at=None,
            is_primary=True,
            now=now,
        )
    return media_id


def test_postpone_personal_schedule_keeps_same_day_watch_plan_and_sync_is_requested_only(
    tmp_path: Path,
) -> None:
    app = create_app(config=_personal_app_config(tmp_path))
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Schedule Owner"},
        )
        assert setup.status_code == 201, setup.text

        media_id = _seed_media(app, title="Same Day Watch Anime")
        watch_created = client.post(
            "/api/v2/plans",
            headers={"Idempotency-Key": "watch-plan-create-1"},
            json={
                "media_id": media_id,
                "plan_kind": "watch",
                "payload": {
                    "scheduled_date": "2026-12-01",
                    "period": "晚上",
                    "episode": 1,
                    "unit": "episode",
                },
            },
        )
        assert watch_created.status_code == 201, watch_created.text
        watch_plan = watch_created.json()

        sched_created = client.post(
            "/api/v2/personal/schedules",
            headers={"Idempotency-Key": "personal-sched-create-1"},
            json={
                "title": "整理番剧笔记",
                "starts_at": "2026-12-01T12:00:00Z",
                "duration_minutes": 45,
                "time_zone": "Asia/Shanghai",
                "schedule_kind": "once",
            },
        )
        assert sched_created.status_code == 201, sched_created.text
        created_schedule = sched_created.json()["schedule"]
        schedule_id = created_schedule["schedule_id"]
        assert created_schedule["local_start"].startswith("2026-12-01T20:00")
        assert created_schedule["time_zone"] == "Asia/Shanghai"
        assert created_schedule["duration_minutes"] == 45

        postponed = client.patch(
            f"/api/v2/personal/schedules/{schedule_id}",
            headers={"Idempotency-Key": "personal-sched-postpone-1"},
            json={
                "expected_version": created_schedule["version"],
                "changes": {"starts_at": "2026-12-02T12:00:00Z"},
            },
        )
        assert postponed.status_code == 200, postponed.text
        updated_schedule = postponed.json()["schedule"]
        assert updated_schedule["version"] == created_schedule["version"] + 1
        assert updated_schedule["local_start"].startswith("2026-12-02T20:00")
        assert updated_schedule["time_zone"] == "Asia/Shanghai"
        assert updated_schedule["duration_minutes"] == 45

        # Read back both stores independently.
        listed_schedules = client.get("/api/v2/personal/schedules")
        assert listed_schedules.status_code == 200, listed_schedules.text
        items = listed_schedules.json()["items"]
        assert len(items) == 1
        assert items[0]["schedule_id"] == schedule_id
        assert items[0]["local_start"].startswith("2026-12-02T20:00")
        assert items[0]["time_zone"] == "Asia/Shanghai"
        assert items[0]["duration_minutes"] == 45

        listed_plans = client.get(
            "/api/v2/plans",
            params={
                "plan_kind": "watch",
                "scheduled_from": "2026-12-01",
                "scheduled_to": "2026-12-02",
            },
        )
        assert listed_plans.status_code == 200, listed_plans.text
        plans = listed_plans.json()
        assert len(plans) == 1
        assert plans[0]["plan_id"] == watch_plan["plan_id"]
        assert plans[0]["revision"] == watch_plan["revision"]
        assert plans[0]["payload"]["scheduled_date"] == "2026-12-01"
        assert plans[0]["payload"]["period"] == "晚上"

        # Requesting external calendar sync records 'requested', never 'synced'.
        sync = client.post(
            f"/api/v2/personal/schedules/{schedule_id}/sync",
            headers={"Idempotency-Key": "personal-sched-sync-1"},
            json={"target": "calendar"},
        )
        assert sync.status_code == 202, sync.text
        receipt = sync.json()["receipt"]
        assert receipt["sync_status"] == "requested"
        assert receipt["sync_target"] == "calendar"
