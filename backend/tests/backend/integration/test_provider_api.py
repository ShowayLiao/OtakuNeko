from __future__ import annotations

from dataclasses import replace
from typing import Any

from starlette.applications import Starlette
from starlette.testclient import TestClient

from otakuneko_backend.provider_api import create_provider_routes
from otakuneko_services.archive_datasets import MANAGE_SCOPE
from otakuneko_services.contracts import ServiceError, ServiceRequestContext

ARCHIVE_VIEW: dict[str, Any] = {
    "id": "bangumi.archive",
    "name": "Bangumi Archive",
    "kind": "local_archive",
    "builtin": True,
    "registered": True,
    "enabled": True,
    "configured": True,
    "availability": "not_ready",
    "summary": "下载并导入后可用于本地作品检索。",
    "capabilities": ["dataset_manage", "local_search"],
    "available_actions": ["download"],
    "resource": {
        "installed": False,
        "imported": False,
        "version": None,
        "record_count": None,
        "freshness_seconds": None,
        "active_dataset": None,
        "last_error_code": None,
        "update_available": None,
        "latest_version": None,
    },
    "job": None,
    "detail_path": "/console/integrations/sources/bangumi.archive",
}


class _FakeManager:
    def __init__(self) -> None:
        self.actions: list[tuple[str, str, dict[str, Any]]] = []

    def list_providers(
        self,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        return [ARCHIVE_VIEW]

    def get_provider(
        self,
        provider_id: str,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        if provider_id != "bangumi.archive":
            raise ServiceError("not_found")
        return ARCHIVE_VIEW

    def configuration(
        self,
        provider_id: str,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        if provider_id != "bangumi.archive":
            raise ServiceError("not_found")
        return {
            "provider_id": provider_id,
            "configuration": {
                "type": "archive_resource",
                "summary": "本地离线数据集。",
                "fields": [],
                "auth": None,
                "actions": ["download"],
            },
        }

    async def perform_action(
        self,
        context: ServiceRequestContext,
        provider_id: str,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        authorized: frozenset[str] | None = None,
        credential: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        self.actions.append((provider_id, action, dict(payload or {})))
        if provider_id != "bangumi.archive":
            raise ServiceError("not_found")
        if action == "download":
            return 202, {
                "provider_id": provider_id,
                "action": "download",
                "job_id": "job-1",
                "status": "queued",
            }
        raise ServiceError("action_unavailable")


AUTHORIZE_VIEW: dict[str, Any] = {
    **ARCHIVE_VIEW,
    "id": "bangumi.account",
    "source_id": "bangumi.account",
    "available_actions": ["authorize"],
}


class _AuthorizeManager(_FakeManager):
    def list_providers(
        self,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        return [AUTHORIZE_VIEW]

    def get_provider(
        self,
        provider_id: str,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        if provider_id != "bangumi.account":
            raise ServiceError("not_found")
        return AUTHORIZE_VIEW


def _manage(context: ServiceRequestContext) -> ServiceRequestContext:
    return replace(context, scopes=frozenset(context.scopes) | {MANAGE_SCOPE})


def _client(
    context: ServiceRequestContext,
    *,
    error: ServiceError | None = None,
    manager: _FakeManager | None = None,
    authorize: Any = None,
) -> TestClient:
    manager = manager or _FakeManager()

    async def _context_factory(_request: Any) -> ServiceRequestContext:
        if error is not None:
            raise error
        return context

    routes = create_provider_routes(
        context_factory=_context_factory,
        manager=manager,
        authorize=authorize,
    )
    return TestClient(Starlette(routes=routes))


def test_provider_list_returns_registry_views(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client = _client(_manage(context))
    response = client.get("/api/v2/catalog/providers")
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == ["bangumi.archive"]
    assert items[0]["available_actions"] == ["download"]


def test_provider_list_requires_manage_scope(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client = _client(context)
    response = client.get("/api/v2/catalog/providers")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"


def test_provider_detail_and_configuration(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client = _client(_manage(context))
    detail = client.get("/api/v2/catalog/providers/bangumi.archive")
    assert detail.status_code == 200
    assert detail.json()["kind"] == "local_archive"

    missing = client.get("/api/v2/catalog/providers/missing")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"

    configuration = client.get("/api/v2/catalog/providers/bangumi.archive/configuration")
    assert configuration.status_code == 200
    assert configuration.json()["configuration"]["type"] == "archive_resource"


def test_provider_action_download_starts_job(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client = _client(_manage(context))
    response = client.post("/api/v2/catalog/providers/bangumi.archive/actions/download", json={})
    assert response.status_code == 202
    payload = response.json()
    assert payload["job_id"] == "job-1"
    assert payload["action"] == "download"


def test_provider_action_rejects_unknown_fields(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client = _client(_manage(context))
    response = client.post(
        "/api/v2/catalog/providers/bangumi.archive/actions/download",
        json={"unexpected": True},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


def test_provider_action_unavailable_maps_to_conflict(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client = _client(_manage(context))
    response = client.post("/api/v2/catalog/providers/bangumi.archive/actions/import", json={})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "action_unavailable"


def test_provider_routes_surface_authentication_errors(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client = _client(_manage(context), error=ServiceError("authentication_required"))
    response = client.get("/api/v2/catalog/providers")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"


def test_provider_authorize_action_returns_authorization_url(
    owner_and_context: Any,
) -> None:
    _, _, _, context = owner_and_context
    started: list[tuple[str, str]] = []

    async def _authorize(
        authorize_context: ServiceRequestContext, provider_id: str
    ) -> dict[str, Any]:
        started.append((authorize_context.principal_id, provider_id))
        return {"authorize_url": "https://bgm.tv/oauth/authorize?client_id=app"}

    client = _client(_manage(context), manager=_AuthorizeManager(), authorize=_authorize)
    response = client.post("/api/v2/catalog/providers/bangumi.account/actions/authorize", json={})
    assert response.status_code == 200
    payload = response.json()
    assert payload["authorize_url"].startswith("https://bgm.tv/oauth/authorize")
    assert started == [(context.principal_id, "bangumi.account")]


def test_provider_authorize_action_is_unavailable_without_authorization_flow(
    owner_and_context: Any,
) -> None:
    _, _, _, context = owner_and_context
    client = _client(_manage(context))
    response = client.post("/api/v2/catalog/providers/bangumi.archive/actions/authorize", json={})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "action_unavailable"
