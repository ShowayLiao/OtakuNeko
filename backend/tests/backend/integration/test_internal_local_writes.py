"""Internal Library/Progress write routes shared with the Media MCP tools.

These exercise the trusted internal API directly with the internal Harness
write grant, including revision checks, idempotent replay and the sessionless
write boundary.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from starlette.applications import Starlette
from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _config

from otakuneko_backend.composition import build_services
from otakuneko_backend.internal_api import create_internal_routes
from otakuneko_services.contracts import (
    CALENDAR_EVENT_WRITE_SCOPE,
    LIBRARY_COLLECT_SCOPE,
    LIBRARY_ITEM_WRITE_SCOPE,
    PLAN_WRITE_SCOPE,
    PROGRESS_RECORD_WRITE_SCOPE,
    ServiceError,
    utc_now,
)
from otakuneko_services.media_collection import CollectedMedia
from otakuneko_services.normalization import normalize_catalog_title

_MEDIA_ID = str(uuid4())
_MEDIA_TITLE = "Internal Write Book"
_SETUP_SECRET = "test-only-setup-secret"


def _services(tmp_path: Path):
    return build_services(_config(tmp_path / "business.sqlite3"))


def _seed_public_media(services, media_id: str = _MEDIA_ID) -> None:
    now = utc_now().isoformat()
    with services.repositories.transaction() as tx:
        tx.create_public_media(
            media_id,
            "book",
            "edition",
            _MEDIA_TITLE,
            "provider",
            original_language="en",
            release_year=2024,
            now=now,
        )
        tx.upsert_title(
            str(uuid4()),
            media_id,
            title=_MEDIA_TITLE,
            title_type="primary",
            language="",
            normalized_title=normalize_catalog_title(_MEDIA_TITLE),
            source="provider",
            source_updated_at=None,
            is_primary=True,
            now=now,
        )


def _internal_context(
    services,
    *,
    write_scopes: bool = True,
    auth_method: str = "internal_harness",
):
    identity = services.identity
    try:
        identity.initialize_local_owner(_SETUP_SECRET, display_name="Local Owner")
    except ServiceError as exc:
        if exc.code != "setup_already_completed":
            raise
    session = identity.issue_local_session()
    session_context = identity.context_from_session(session)
    context = identity.context_for_internal_principal(
        session_context.principal_id,
        session_context.tenant_id,
        auth_method=auth_method,
    )
    if write_scopes:
        context = replace(
            context,
            scopes=context.scopes
            | frozenset(
                {
                    LIBRARY_COLLECT_SCOPE,
                    LIBRARY_ITEM_WRITE_SCOPE,
                    PROGRESS_RECORD_WRITE_SCOPE,
                    PLAN_WRITE_SCOPE,
                    CALENDAR_EVENT_WRITE_SCOPE,
                }
            ),
        )
    return context


def _client(services, context) -> TestClient:
    async def resolve(request) -> object:
        return context

    routes = create_internal_routes(
        services=services,
        context_resolver=resolve,
        provider_manager=services.provider_manager,
    )
    return TestClient(Starlette(routes=routes))


def test_library_add_update_and_remove_round_trip(tmp_path: Path) -> None:
    services = _services(tmp_path)
    _seed_public_media(services)
    with _client(services, _internal_context(services)) as client:
        added = client.post(
            "/internal/v1/library/items",
            json={"media_id": _MEDIA_ID, "status": "planned", "request_key": "add-1"},
        )
        assert added.status_code == 200, added.text
        item = added.json()["data"]["library_item"]
        assert item["status"] == "planned"
        assert item["rating"] is None

        # The same request key replays the receipt instead of adding twice.
        replayed = client.post(
            "/internal/v1/library/items",
            json={"media_id": _MEDIA_ID, "status": "planned", "request_key": "add-1"},
        )
        assert replayed.status_code == 200, replayed.text
        assert replayed.json()["data"] == added.json()["data"]
        listed = client.get("/internal/v1/library/items")
        assert listed.status_code == 200, listed.text
        assert len(listed.json()["data"]["items"]) == 1

        updated = client.post(
            "/internal/v1/library/update",
            json={"media_id": _MEDIA_ID, "rating": 8, "request_key": "update-1"},
        )
        assert updated.status_code == 200, updated.text
        changed = updated.json()["data"]["library_item"]
        assert changed["rating"] == 8
        assert changed["revision"] > item["revision"]

        removed = client.post(
            "/internal/v1/library/remove",
            json={"media_id": _MEDIA_ID, "request_key": "remove-1"},
        )
        assert removed.status_code == 200, removed.text
        assert removed.json()["data"]["removed"] is True
        assert client.get("/internal/v1/library/items").json()["data"]["items"] == []


def test_progress_record_requires_a_library_item_and_replays_idempotently(
    tmp_path: Path,
) -> None:
    services = _services(tmp_path)
    _seed_public_media(services)
    with _client(services, _internal_context(services)) as client:
        missing = client.post(
            "/internal/v1/progress/record",
            json={"media_id": _MEDIA_ID, "watched_count": 5, "request_key": "progress-0"},
        )
        assert missing.status_code == 404, missing.text
        assert missing.json()["error"]["code"] == "not_found"

        added = client.post(
            "/internal/v1/library/items",
            json={"media_id": _MEDIA_ID, "status": "in_progress", "request_key": "add-2"},
        )
        assert added.status_code == 200, added.text

        recorded = client.post(
            "/internal/v1/progress/record",
            json={
                "media_id": _MEDIA_ID,
                "watched_count": 5,
                "unit_kind": "episode",
                "request_key": "progress-1",
            },
        )
        assert recorded.status_code == 200, recorded.text
        progress = recorded.json()["data"]["progress"]
        assert progress["kind"] == "episodic"
        assert progress["payload"]["watched_count"] == 5

        replayed = client.post(
            "/internal/v1/progress/record",
            json={
                "media_id": _MEDIA_ID,
                "watched_count": 5,
                "unit_kind": "episode",
                "request_key": "progress-1",
            },
        )
        assert replayed.status_code == 200, replayed.text
        assert replayed.json()["data"] == recorded.json()["data"]

        deleted = client.post(
            "/internal/v1/progress/delete",
            json={
                "media_id": _MEDIA_ID,
                "unit_kind": "episode",
                "request_key": "progress-delete-1",
            },
        )
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["data"]["deleted"] is True


def test_plan_and_calendar_write_routes_round_trip(tmp_path: Path) -> None:
    services = _services(tmp_path)
    _seed_public_media(services)
    with _client(services, _internal_context(services)) as client:
        created = client.post(
            "/internal/v1/plans",
            json={
                "media_id": _MEDIA_ID,
                "plan_kind": "schedule",
                "payload": {"episode": 1},
                "request_key": "plan-1",
            },
        )
        assert created.status_code == 200, created.text
        plan = created.json()["data"]["media_plan"]
        assert plan["plan_kind"] == "schedule"
        assert plan["status"] == "planned"

        replayed = client.post(
            "/internal/v1/plans",
            json={
                "media_id": _MEDIA_ID,
                "plan_kind": "schedule",
                "payload": {"episode": 1},
                "request_key": "plan-1",
            },
        )
        assert replayed.status_code == 200, replayed.text
        assert replayed.json()["data"] == created.json()["data"]

        updated = client.post(
            "/internal/v1/plans/update",
            json={
                "plan_id": plan["plan_id"],
                "status": "active",
                "request_key": "plan-update-1",
            },
        )
        assert updated.status_code == 200, updated.text
        active = updated.json()["data"]["media_plan"]
        assert active["status"] == "active"
        assert active["revision"] > plan["revision"]

        event = client.post(
            "/internal/v1/calendar/events",
            json={
                "title": "Watch episode 1",
                "starts_at": "2026-12-01T20:00:00+08:00",
                "timezone": "Asia/Shanghai",
                "media_id": _MEDIA_ID,
                "request_key": "event-1",
            },
        )
        assert event.status_code == 200, event.text
        entry = event.json()["data"]["calendar_entry"]
        assert entry["title"] == "Watch episode 1"
        assert entry["event_kind"] == "user_event"

        replayed_event = client.post(
            "/internal/v1/calendar/events",
            json={
                "title": "Watch episode 1",
                "starts_at": "2026-12-01T20:00:00+08:00",
                "timezone": "Asia/Shanghai",
                "media_id": _MEDIA_ID,
                "request_key": "event-1",
            },
        )
        assert replayed_event.status_code == 200, replayed_event.text
        assert replayed_event.json()["data"] == event.json()["data"]

        changed = client.post(
            "/internal/v1/calendar/update",
            json={
                "entry_id": entry["entry_id"],
                "title": "Watch episode 2",
                "request_key": "event-update-1",
            },
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["data"]["calendar_entry"]["title"] == "Watch episode 2"

        cancelled = client.post(
            "/internal/v1/calendar/cancel",
            json={"entry_id": entry["entry_id"], "request_key": "event-cancel-1"},
        )
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["data"]["calendar_entry"]["status"] == "cancelled"

        deleted = client.post(
            "/internal/v1/plans/delete",
            json={"plan_id": plan["plan_id"], "request_key": "plan-delete-1"},
        )
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["data"]["deleted"] is True


def test_write_routes_require_the_internal_write_grant(tmp_path: Path) -> None:
    services = _services(tmp_path)
    _seed_public_media(services)
    body = {"media_id": _MEDIA_ID, "request_key": "ungranted-1"}
    context = _internal_context(services, write_scopes=False)
    with _client(services, context) as client:
        response = client.post("/internal/v1/library/items", json=body)
        assert response.status_code == 401, response.text
        assert response.json()["error"]["code"] == "authentication_required"
        plan_response = client.post(
            "/internal/v1/plans",
            json={
                "media_id": _MEDIA_ID,
                "plan_kind": "schedule",
                "payload": {},
                "request_key": "ungranted-plan-1",
            },
        )
        assert plan_response.status_code == 401, plan_response.text
        # The read route still works with only the read scopes.
        assert client.get("/internal/v1/library/items").status_code == 200
    with _client(services, replace(context, auth_method="mcp_oauth2")) as client:
        response = client.post("/internal/v1/library/items", json=body)
        assert response.status_code == 401, response.text


def test_library_collect_route_materializes_and_collects(tmp_path: Path, monkeypatch) -> None:
    services = _services(tmp_path)
    _seed_public_media(services)
    observed_scopes: list[str | None] = []

    async def fake_collect(context, **kwargs) -> CollectedMedia:
        observed_scopes.append(kwargs.get("internal_scope"))
        item = await services.library.add(
            context,
            _MEDIA_ID,
            status=kwargs["status"],
            rating=kwargs["rating"],
            notes=kwargs["notes"],
            tags=kwargs["tags"],
            request_key=kwargs["request_key"],
            internal_scope=kwargs["internal_scope"],
        )
        return CollectedMedia(
            media_id=_MEDIA_ID,
            library_item_id=item.library_item_id,
            reused_media=False,
            materialization="created",
            completeness="complete",
            item=item,
        )

    monkeypatch.setattr(services.media_collection, "collect", fake_collect)
    body = {
        "provider": "fake",
        "entity_type": "subject",
        "external_id": "subject-1",
        "status": "completed",
        "rating": 9,
        "tags": ["favorite"],
        "request_key": "collect-1",
    }
    with _client(services, _internal_context(services)) as client:
        first = client.post("/internal/v1/library/collect", json=body)
        assert first.status_code == 200, first.text
        data = first.json()["data"]
        assert data["media_id"] == _MEDIA_ID
        assert data["materialization"] == "created"
        assert data["reused_media"] is False
        assert data["library_item"]["status"] == "completed"
        assert observed_scopes == ["library.collect"]

        replayed = client.post("/internal/v1/library/collect", json=body)
        assert replayed.status_code == 200, replayed.text
        assert replayed.json()["data"] == data

        missing_identity = client.post(
            "/internal/v1/library/collect",
            json={
                "provider": "fake",
                "entity_type": "subject",
                "request_key": "collect-2",
            },
        )
        assert missing_identity.status_code == 400, missing_identity.text
        assert missing_identity.json()["error"]["code"] == "invalid_arguments"

    with _client(services, _internal_context(services, write_scopes=False)) as client:
        denied = client.post("/internal/v1/library/collect", json=body)
        assert denied.status_code == 401, denied.text
        assert denied.json()["error"]["code"] == "authentication_required"
