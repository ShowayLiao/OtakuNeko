"""Regression tests for Issue #125 item 1: library status updates and chat lookup/update."""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient
from tests.backend.integration.test_browser_agent_media_tools import (
    _INTERNAL_SECRET,
    _ISSUER,
    _agent_config,
    _free_port,
    _tool_result_contents,
    _wait_for_mcp_server,
)
from tests.backend.integration.test_browser_agent_tools import (
    _MODEL_TARGET,
    _final_turn,
    _run_body,
    _setup_owner,
)
from tests.backend.integration.test_browser_agent_tools import (
    _client as _browser_client,
)
from tests.backend.integration.test_cloud_bangumi_account_http import _register
from tests.backend.integration.test_cloud_trial_http import (
    _client as _cloud_client,
)
from tests.backend.integration.test_cloud_trial_http import (
    _trial_config,
)
from tests.backend.integration.test_http_media import (
    _client as _local_client,
)
from tests.backend.integration.test_http_media import (
    _config,
)
from tests.backend.integration.test_internal_local_writes import (
    _internal_context,
    _seed_public_media,
)
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from harness_adapters.business.definitions import LIBRARY_UPDATE_CAPABILITY_ID
from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_core.contracts.models import (
    DecisionKind,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app
from otakuneko_backend.internal_api import create_internal_routes
from otakuneko_backend.mcp.internal_identity import InternalHarnessTokenVerifier
from otakuneko_backend.mcp.server import (
    LocalCalendarWrites,
    LocalLibrarySync,
    LocalLibraryWrites,
    MCPHTTPSettings,
    create_mcp_app,
)
from otakuneko_services.business_events import BusinessEventService
from otakuneko_services.contracts import (
    ServiceRequestContext,
    utc_now,
)
from otakuneko_services.normalization import normalize_catalog_title

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timed_out"})


def _backend_config(tmp_path: Path, backend: str, isolated_postgres_dsn: str | None) -> Any:
    if backend == "sqlite":
        return _config(tmp_path / "business.sqlite3")
    assert isolated_postgres_dsn is not None
    return replace(
        _trial_config(tmp_path),
        database_backend="postgresql",
        sqlite_path=None,
        postgres_dsn=isolated_postgres_dsn,
        harness_db_backend="postgresql",
        harness_postgres_dsn=isolated_postgres_dsn,
        agent_data_dir=tmp_path / "agent-data",
    )


def _create_app_and_client(
    tmp_path: Path, backend: str, request: pytest.FixtureRequest
) -> tuple[Any, TestClient, str]:
    pg_dsn = request.getfixturevalue("isolated_postgres_dsn") if backend == "postgresql" else None
    config = _backend_config(tmp_path, backend, pg_dsn)
    app = create_app(config=config)
    if backend == "sqlite":
        client = _local_client(app)
        return app, client, "sqlite"
    client = _cloud_client(app)
    return app, client, "postgresql"


def _auth_and_seed_media(app: Any, client: TestClient, mode: str, *, title: str) -> tuple[str, str]:
    services = app.state.backend_services
    if mode == "sqlite":
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Issue 125 Owner"},
        )
        assert setup.status_code == 201, setup.text
        with services.repositories.transaction() as tx:
            owner = tx.get_local_owner()
        assert owner is not None
        user_id = str(owner["user_id"])
    else:
        user_id = _register(client, f"issue125_{uuid4().hex[:10]}")

    media_id = str(uuid4())
    now = utc_now().isoformat()
    with services.repositories.transaction() as tx:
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
    return user_id, media_id


def _owner_read_context(services: Any, user_id: str) -> ServiceRequestContext:
    with services.repositories.transaction() as tx:
        user = tx.get_user_by_id(user_id)
    assert user is not None
    return services.identity.context_for_internal_principal(
        user_id,
        str(user["tenant_id"]),
    )


def _list_history(services: Any, user_id: str, media_id: str) -> list[Any]:
    context = _owner_read_context(services, user_id)
    page = asyncio.run(
        BusinessEventService(services.repositories).list_history(context, media_id, limit=50)
    )
    return list(page.events)


@pytest.mark.parametrize("backend", ["sqlite", "postgresql"])
def test_page_library_status_and_string_fields_update_with_events_and_idempotency(
    tmp_path: Path, backend: str, request: pytest.FixtureRequest
) -> None:
    app, client, mode = _create_app_and_client(tmp_path, backend, request)
    with client:
        user_id, media_id = _auth_and_seed_media(app, client, mode, title="Synthetic Work A")
        added = client.post(
            "/api/v2/library/items",
            headers={"Idempotency-Key": "add-work-a"},
            json={"media_id": media_id, "status": "planned"},
        )
        assert added.status_code == 201, added.text
        item = added.json()
        item_id = item["library_item_id"]
        assert item["status"] == "planned"
        assert item["revision"] == 1

        patch_body = {"status": "in_progress", "expected_revision": item["revision"]}
        updated = client.patch(
            f"/api/v2/library/items/{item_id}",
            headers={"Idempotency-Key": "status-work-a-1"},
            json=patch_body,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["status"] == "in_progress"
        assert updated.json()["revision"] == 2

        replayed = client.patch(
            f"/api/v2/library/items/{item_id}",
            headers={"Idempotency-Key": "status-work-a-1"},
            json=patch_body,
        )
        assert replayed.status_code == 200, replayed.text
        assert replayed.json() == updated.json()

        listed = client.get("/api/v2/library/items")
        assert listed.status_code == 200, listed.text
        rows = listed.json()["items"]
        assert len(rows) == 1
        assert rows[0]["library_item_id"] == item_id
        assert rows[0]["status"] == "in_progress"
        assert rows[0]["revision"] == 2

        events = _list_history(app.state.backend_services, user_id, media_id)
        status_events = [event for event in events if event.event_type == "library.status_changed"]
        assert len(status_events) == 1
        assert status_events[0].old_value == "planned"
        assert status_events[0].new_value == "in_progress"

        # JSON-shaped string values must stay strings when read back from JSONB.
        for index, (note_value, custom_title) in enumerate(
            (
                ("123", "Title 123"),
                ('{"k":1}', "true"),
            ),
            start=1,
        ):
            expected_revision = index + 1
            patched = client.patch(
                f"/api/v2/library/items/{item_id}",
                headers={"Idempotency-Key": f"strings-work-a-{index}"},
                json={
                    "notes": note_value,
                    "custom_title": custom_title,
                    "expected_revision": expected_revision,
                },
            )
            assert patched.status_code == 200, patched.text
            assert patched.json()["notes"] == note_value
            assert patched.json()["custom_title"] == custom_title

        events_after = _list_history(app.state.backend_services, user_id, media_id)
        note_events = [
            event for event in events_after if event.event_type == "library.notes_changed"
        ]
        title_events = [
            event for event in events_after if event.event_type == "library.custom_title_changed"
        ]
        assert [event.new_value for event in note_events] == ["123", '{"k":1}']
        assert all(isinstance(event.new_value, str) for event in note_events)
        assert [event.new_value for event in title_events] == ["Title 123", "true"]
        assert all(isinstance(event.new_value, str) for event in title_events)


def _create_internal_services(tmp_path: Path, backend: str, request: pytest.FixtureRequest) -> Any:
    if backend == "sqlite":
        return build_services(_config(tmp_path / "business.sqlite3"))
    dsn = request.getfixturevalue("isolated_postgres_dsn")
    config = replace(
        _trial_config(tmp_path),
        database_backend="postgresql",
        sqlite_path=None,
        postgres_dsn=dsn,
        harness_db_backend="postgresql",
        harness_postgres_dsn=dsn,
        agent_data_dir=tmp_path / "agent-data",
    )
    return build_services(config)


def _internal_client(services: Any, context: ServiceRequestContext) -> TestClient:
    async def resolve(_request: Any) -> ServiceRequestContext:
        return context

    routes = create_internal_routes(
        services=services,
        context_resolver=resolve,
        provider_manager=services.provider_manager,
    )
    return TestClient(Starlette(routes=routes))


def _seed_media_with_optional_ref(
    services: Any,
    *,
    title: str,
    bangumi_external_id: str | None = None,
) -> str:
    media_id = str(uuid4())
    now = utc_now().isoformat()
    with services.repositories.transaction() as tx:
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
        if bangumi_external_id is not None:
            tx.attach_external_ref(
                "bangumi",
                "subject",
                bangumi_external_id,
                media_id,
                url=f"https://bgm.tv/subject/{bangumi_external_id}",
                observed_at=now,
                source_updated_at=None,
            )
    return media_id


def _internal_owner_context(services: Any, backend: str) -> ServiceRequestContext:
    if backend == "sqlite":
        return _internal_context(services)
    username = f"chat125_{uuid4().hex[:10]}"
    user, _, _ = services.identity.register_with_password(
        username,
        "CorrectHorse1",
        "Chat 125 Owner",
        legal_consent=("2026-01-01", "2026-01-01"),
    )
    context = services.identity.context_for_internal_principal(
        user.user_id,
        user.tenant_id,
        auth_method="internal_harness",
    )
    return replace(
        context,
        scopes=context.scopes | frozenset({"library.item.write"}),
    )


@pytest.mark.parametrize("backend", ["sqlite", "postgresql"])
def test_chat_library_query_stats_negative_ids_and_update(
    tmp_path: Path, backend: str, request: pytest.FixtureRequest
) -> None:
    services = _create_internal_services(tmp_path, backend, request)
    context = _internal_owner_context(services, backend)
    media_1 = _seed_media_with_optional_ref(services, title="Planned Alpha")
    media_2 = _seed_media_with_optional_ref(
        services, title="Planned Beta", bangumi_external_id="425998"
    )
    media_3 = _seed_media_with_optional_ref(services, title="Planned Gamma")
    custom_title = "My Alias Gamma"

    with _internal_client(services, context) as client:
        items_by_media: dict[str, dict[str, Any]] = {}
        for index, media_id in enumerate((media_1, media_2, media_3), start=1):
            added = client.post(
                "/internal/v1/library/items",
                json={"media_id": media_id, "status": "planned", "request_key": f"seed-{index}"},
            )
            assert added.status_code == 200, added.text
            items_by_media[media_id] = added.json()["data"]["library_item"]

        titled = client.post(
            "/internal/v1/library/update",
            json={
                "media_id": media_3,
                "custom_title": custom_title,
                "request_key": "alias-gamma",
            },
        )
        assert titled.status_code == 200, titled.text
        items_by_media[media_3] = titled.json()["data"]["library_item"]

        stats = client.get("/internal/v1/library/stats")
        assert stats.status_code == 200, stats.text
        assert stats.json()["data"]["total"] == 3
        assert stats.json()["data"]["by_status"] == {"planned": 3}

        listed = client.get("/internal/v1/library/items", params={"status": "planned", "limit": 20})
        assert listed.status_code == 200, listed.text
        listed_items = listed.json()["data"]["items"]
        assert {item["media_id"] for item in listed_items} == {media_1, media_2, media_3}
        assert all(item["library_item_id"] for item in listed_items)

        queried = client.post(
            "/internal/v1/library/query",
            json={"statuses": ["planned"], "limit": 20},
        )
        assert queried.status_code == 200, queried.text
        assert {item["media_id"] for item in queried.json()["data"]["items"]} == {
            media_1,
            media_2,
            media_3,
        }

        page_1 = client.post(
            "/internal/v1/library/query",
            json={"statuses": ["planned"], "limit": 2},
        )
        assert page_1.status_code == 200, page_1.text
        cursor = page_1.json()["data"]["next_cursor"]
        assert isinstance(cursor, str) and cursor
        page_2 = client.post(
            "/internal/v1/library/query",
            json={"statuses": ["planned"], "limit": 2, "after": cursor},
        )
        assert page_2.status_code == 200, page_2.text
        paged_ids = {
            item["media_id"]
            for item in [*page_1.json()["data"]["items"], *page_2.json()["data"]["items"]]
        }
        assert paged_ids == {media_1, media_2, media_3}

        # Corrupted cursor fails with 400 invalid_cursor (never 500).
        bad_cursor = client.post(
            "/internal/v1/library/query",
            json={"statuses": ["planned"], "limit": 2, "after": "not-a-valid-cursor"},
        )
        assert bad_cursor.status_code == 400, bad_cursor.text
        assert bad_cursor.json()["error"]["code"] == "invalid_cursor"

        # Filtered empty lists must not imply empty library / lost data.
        assert (
            client.get("/internal/v1/library/items", params={"status": "in_progress"}).json()[
                "data"
            ]["items"]
            == []
        )
        assert (
            client.get("/internal/v1/library/items", params={"query": "不存在的标题"}).json()[
                "data"
            ]["items"]
            == []
        )
        assert (
            client.post("/internal/v1/library/query", json={"statuses": ["completed"]}).json()[
                "data"
            ]["items"]
            == []
        )
        assert client.get("/internal/v1/library/stats").json()["data"]["total"] == 3

        # Custom title search and whitespace-only query normalization.
        alias_hit = client.get("/internal/v1/library/items", params={"query": custom_title})
        assert alias_hit.status_code == 200, alias_hit.text
        assert [item["media_id"] for item in alias_hit.json()["data"]["items"]] == [media_3]

        blank_query = client.get("/internal/v1/library/items", params={"query": "   "})
        assert blank_query.status_code == 200, blank_query.text
        assert {item["media_id"] for item in blank_query.json()["data"]["items"]} == {
            media_1,
            media_2,
            media_3,
        }

        # Negative IDs must fail clearly with 404 not_found without mutating records.
        target_library_item_id = items_by_media[media_2]["library_item_id"]
        for bad_label, bad_id in (
            ("library-item-id", target_library_item_id),
            ("bangumi-id", "425998"),
            ("wrong-uuid", str(uuid4())),
            ("non-uuid", "not-a-uuid"),
        ):
            failed = client.post(
                "/internal/v1/library/update",
                json={
                    "media_id": bad_id,
                    "status": "in_progress",
                    "request_key": f"bad-{bad_label}",
                },
            )
            assert failed.status_code == 404, f"{bad_label}: {failed.text}"
            assert failed.json()["error"]["code"] == "not_found"

        after_bad = client.post("/internal/v1/library/query", json={"limit": 20}).json()["data"][
            "items"
        ]
        for row in after_bad:
            assert row["status"] == "planned"
            assert row["revision"] == items_by_media[row["media_id"]]["revision"]

        # Valid update using the returned local media_id succeeds once and replays idempotently.
        updated = client.post(
            "/internal/v1/library/update",
            json={
                "media_id": media_2,
                "status": "in_progress",
                "request_key": "update-beta-1",
            },
        )
        assert updated.status_code == 200, updated.text
        beta = updated.json()["data"]["library_item"]
        assert beta["media_id"] == media_2
        assert beta["status"] == "in_progress"
        assert beta["revision"] == 2

        replayed = client.post(
            "/internal/v1/library/update",
            json={
                "media_id": media_2,
                "status": "in_progress",
                "request_key": "update-beta-1",
            },
        )
        assert replayed.status_code == 200, replayed.text
        assert replayed.json()["data"] == updated.json()["data"]

        stats_after = client.get("/internal/v1/library/stats").json()["data"]
        assert stats_after["by_status"] == {"in_progress": 1, "planned": 2}
        events = _list_history(services, context.principal_id, media_2)
        status_events = [event for event in events if event.event_type == "library.status_changed"]
        assert len(status_events) == 1
        assert status_events[0].old_value == "planned"
        assert status_events[0].new_value == "in_progress"


def _invoke_tool(capability_id: str, arguments: dict[str, Any], *, action_id: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(
                ToolProposal(
                    proposal_id=f"proposal-{uuid4().hex[:8]}",
                    capability_id=capability_id,
                    capability_version="1.0.0",
                    action_id=action_id,
                    arguments=arguments,
                ),
            ),
        ),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )


def _drive_run_approving_writes(client: TestClient, session_id: str, run_id: str) -> dict[str, Any]:
    approved_ids: set[str] = set()
    last_status: dict[str, Any] = {}
    for _ in range(2000):
        response = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        assert response.status_code == 200, response.text
        status = response.json()
        last_status = status
        if status["status"] in _TERMINAL_STATUSES:
            return status
        approval_id = status.get("pending_approval_ref")
        if (
            status["status"] == "waiting_approval"
            and isinstance(approval_id, str)
            and approval_id not in approved_ids
        ):
            expected_version = status["state_version"]
            approved = None
            for attempt in range(5):
                command_id = (
                    f"approve-{approval_id}" if attempt == 0 else f"approve-{approval_id}-{attempt}"
                )
                approved = client.post(
                    f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/approvals/{approval_id}",
                    headers={"Idempotency-Key": command_id},
                    json={
                        "schema_version": "1.0",
                        "command_id": command_id,
                        "expected_state_version": expected_version,
                        "decision": "approve",
                    },
                )
                if approved.status_code != 409:
                    break
                latest = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
                assert latest.status_code == 200, latest.text
                latest_body = latest.json()
                if (
                    latest_body["status"] != "waiting_approval"
                    or latest_body.get("pending_approval_ref") != approval_id
                ):
                    break
                expected_version = latest_body["state_version"]
                time.sleep(0.01)
            assert approved is not None and approved.status_code == 200, (
                approved.text if approved is not None else "no approval response"
            )
            waiting = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
            assert waiting.status_code == 200, waiting.text
            resumed = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/resume",
                headers={"Idempotency-Key": f"resume-{approval_id}"},
                json={
                    "schema_version": "1.0",
                    "command_id": f"resume-{approval_id}",
                    "expected_state_version": waiting.json()["state_version"],
                    "model": _MODEL_TARGET,
                },
            )
            assert resumed.status_code == 200, resumed.text
            approved_ids.add(approval_id)
        time.sleep(0.01)
    raise AssertionError(f"run did not finish: {last_status}")


def test_browser_agent_chat_library_update_rejects_item_id_then_updates_media_id(
    tmp_path: Path,
) -> None:
    port = _free_port()
    resource_url = f"http://127.0.0.1:{port}/mcp"
    base_config = _config(tmp_path / "business.sqlite3")
    mcp_services = build_services(base_config)
    media_a = str(uuid4())
    media_b = str(uuid4())
    _seed_public_media(mcp_services, media_a)
    _seed_public_media(mcp_services, media_b)
    mcp_app = create_mcp_app(
        mcp_services,
        MCPHTTPSettings(
            _ISSUER,
            resource_url,
            port=port,
            internal_secret=_INTERNAL_SECRET,
        ),
        InternalHarnessTokenVerifier(secret=_INTERNAL_SECRET, audience=resource_url),
        sync=LocalLibrarySync(mcp_services.collection_sync, mcp_services.identity),
        writes=LocalLibraryWrites(
            mcp_services.library,
            mcp_services.progress,
            mcp_services.identity,
            media_collection=mcp_services.media_collection,
        ),
        calendar_writes=LocalCalendarWrites(
            mcp_services.plans, mcp_services.calendar, mcp_services.identity
        ),
    )
    server = UvicornServer(
        UvicornConfig(mcp_app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _wait_for_mcp_server(server, thread)
    try:
        config = _agent_config(tmp_path, tmp_path / "business.sqlite3", mcp_url=resource_url)
        # First create the app and seed items before turning on the scripted turns.
        placeholder_model = ScriptedModel(
            provider_id="issue125-placeholder",
            model_id="fixture-model",
            turns=(_final_turn("ok"),),
            capabilities=fake_model_capabilities(),
        )
        # Seed through the real browser HTTP API on the same SQLite database.
        seed_app = create_app(config=config, agent_model=placeholder_model)
        with _browser_client(seed_app) as client:
            assert _setup_owner(client)
            added_a = client.post(
                "/api/v2/library/items",
                headers={"Idempotency-Key": "chat-seed-a"},
                json={"media_id": media_a, "status": "planned"},
            )
            assert added_a.status_code == 201, added_a.text
            item_id_a = added_a.json()["library_item_id"]
            added_b = client.post(
                "/api/v2/library/items",
                headers={"Idempotency-Key": "chat-seed-b"},
                json={"media_id": media_b, "status": "planned"},
            )
            assert added_b.status_code == 201, added_b.text

            model = ScriptedModel(
                provider_id="issue125-chat-test",
                model_id="fixture-model",
                turns=(
                    _invoke_tool("otakuneko.library_stats", {}, action_id="read"),
                    _invoke_tool(
                        "otakuneko.library_query", {"statuses": ["planned"]}, action_id="read"
                    ),
                    _invoke_tool(
                        LIBRARY_UPDATE_CAPABILITY_ID,
                        {
                            "media_id": item_id_a,
                            "status": "in_progress",
                            "request_key": "chat-bad-item-id",
                        },
                        action_id="write",
                    ),
                    _invoke_tool(
                        LIBRARY_UPDATE_CAPABILITY_ID,
                        {
                            "media_id": media_a,
                            "status": "in_progress",
                            "request_key": "chat-good-media-id",
                        },
                        action_id="write",
                    ),
                    _final_turn("Updated media A to in_progress."),
                ),
                capabilities=fake_model_capabilities(),
            )
            # Re-bind the model on the fresh app instance using the same DB.
            chat_app = create_app(config=config, agent_model=model)
            with _browser_client(chat_app) as chat_client:
                login = chat_client.post(
                    "/api/v2/auth/setup",
                    headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
                    json={"display_name": "Ignored"},
                )
                assert login.status_code in (201, 409)
                # Copy authenticated session cookie from seed client.
                chat_client.cookies.update(client.cookies)
                session = chat_client.post(
                    "/api/v2/agent/sessions",
                    headers={"Idempotency-Key": "chat-125-session"},
                    json={},
                )
                assert session.status_code == 201, session.text
                session_id = session.json()["session_id"]

                started = chat_client.post(
                    f"/api/v2/agent/sessions/{session_id}/runs",
                    headers={"Idempotency-Key": "chat-125-run"},
                    json=_run_body("chat-125-run", "Move one planned item to in_progress."),
                )
                assert started.status_code == 202, started.text
                terminal = _drive_run_approving_writes(
                    chat_client, session_id, started.json()["run_id"]
                )
                assert terminal["status"] == "succeeded", terminal

                items = chat_client.get("/api/v2/library/items").json()["items"]
                by_media = {row["media_id"]: row for row in items}
                assert by_media[media_a]["status"] == "in_progress"
                assert by_media[media_a]["revision"] == 2
                assert by_media[media_b]["status"] == "planned"
                assert by_media[media_b]["revision"] == 1

        assert len(model.requests) == 5
        stats_text = " ".join(_tool_result_contents(model.requests[1])).replace('\\"', '"')
        assert '"total":2' in stats_text or '"total": 2' in stats_text
        query_text = " ".join(_tool_result_contents(model.requests[2])).replace('\\"', '"')
        assert media_a in query_text and item_id_a in query_text
        bad_update_text = " ".join(_tool_result_contents(model.requests[3])).replace('\\"', '"')
        assert "not_found" in bad_update_text
        good_update_text = " ".join(_tool_result_contents(model.requests[4])).replace('\\"', '"')
        assert "in_progress" in good_update_text
    finally:
        server.should_exit = True
        thread.join(timeout=10)
