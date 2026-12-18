from __future__ import annotations

from dataclasses import replace
from typing import Any

from starlette.applications import Starlette
from starlette.testclient import TestClient

from otakuneko_backend.provider_api import create_provider_routes
from otakuneko_services.archive_datasets import MANAGE_SCOPE
from otakuneko_services.contracts import ServiceError, ServiceRequestContext


def _view(
    *,
    enabled: bool,
    configured: bool,
    revision: int,
    actions: list[str],
    configuration: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": "bangumi.public",
        "provider_id": "bangumi",
        "source_id": "bangumi.public",
        "name": "Bangumi",
        "kind": "online_api",
        "builtin": True,
        "registered": True,
        "enabled": enabled,
        "configured": configured,
        "availability": "available" if enabled else "disabled",
        "summary": "在线数据源",
        "capabilities": ["media_lookup", "account_connector"],
        "available_actions": [],
        "actions": actions,
        "configuration_schema": [
            {
                "key": "base_url",
                "label": "API 地址",
                "type": "string",
                "required": False,
                "default": "https://api.bgm.tv",
                "description": "Bangumi API 根地址",
                "locked": False,
                "secret": False,
                "value": "https://api.bgm.tv",
            }
        ],
        "configuration": configuration if configuration is not None else {},
        "revision": revision,
        "last_test": {
            "state": "untested",
            "ok": None,
            "error_code": None,
            "message": None,
            "checked_at": None,
        },
        "resource": {},
        "job": None,
        "detail_path": "/console/settings/data-sources/bangumi.public",
    }


class _SettingsManager:
    """Duck-typed ProviderManager exercising the write routes and their status mapping."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.revision = 3
        self.enabled = True
        self.configuration: dict[str, Any] = {}
        self.conflict_on_apply = False

    def _current(self) -> dict[str, Any]:
        return _view(
            enabled=self.enabled,
            configured=bool(self.configuration),
            revision=self.revision,
            actions=["enable" if not self.enabled else "disable", "apply"],
            configuration=dict(self.configuration),
        )

    def list_providers(
        self,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        return [self._current()]

    def get_provider(
        self,
        provider_id: str,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        if provider_id != "bangumi.public":
            raise ServiceError("not_found")
        return self._current()

    def configuration(
        self,
        provider_id: str,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        return {"provider_id": provider_id, "configuration": {"revision": self.revision}}

    async def perform_action(
        self,
        context: ServiceRequestContext,
        provider_id: str,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
        credential: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        body = dict(payload or {})
        self.calls.append((provider_id, action, body))
        if provider_id != "bangumi.public":
            raise ServiceError("not_found")
        expected = body.get("expected_revision")
        if action == "apply":
            if self.conflict_on_apply or (expected is not None and expected != self.revision):
                raise ServiceError("conflict", current_revision=self.revision)
            self.revision += 1
            self.configuration = dict(body.get("configuration") or {})
        elif action in {"enable", "disable"}:
            if expected is not None and expected != self.revision:
                raise ServiceError("conflict", current_revision=self.revision)
            self.enabled = action == "enable"
        elif action == "test_connection":
            return 200, {
                "ok": True,
                "state": "success",
                "error_code": None,
                "message": None,
                "checked_at": "2026-01-01T00:00:00Z",
            }
        elif action == "locked":
            raise ServiceError("deployment_locked")
        else:
            raise ServiceError("action_unavailable")
        return 200, self._current()


def _client(context: ServiceRequestContext) -> tuple[TestClient, _SettingsManager]:
    manager = _SettingsManager()

    async def _context_factory(_request: Any) -> ServiceRequestContext:
        return context

    routes = create_provider_routes(context_factory=_context_factory, manager=manager)
    return TestClient(Starlette(routes=routes)), manager


def _manage(context: ServiceRequestContext) -> ServiceRequestContext:
    return replace(context, scopes=frozenset(context.scopes) | {MANAGE_SCOPE})


def test_provider_view_exposes_configuration_management_fields(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client, _ = _client(_manage(context))
    response = client.get("/api/v2/catalog/providers/bangumi.public")
    assert response.status_code == 200
    view = response.json()
    assert view["provider_id"] == "bangumi"
    assert view["source_id"] == "bangumi.public"
    assert view["registered"] is True
    assert view["enabled"] is True
    assert view["revision"] == 3
    assert view["actions"] == ["disable", "apply"]
    assert view["configuration_schema"][0]["key"] == "base_url"
    assert view["configuration"] == {}
    assert view["last_test"] == {
        "state": "untested",
        "ok": None,
        "error_code": None,
        "message": None,
        "checked_at": None,
    }
    assert view["detail_path"] == "/console/settings/data-sources/bangumi.public"


def test_provider_apply_configuration_route_returns_updated_view(
    owner_and_context: Any,
) -> None:
    _, _, _, context = owner_and_context
    client, manager = _client(_manage(context))
    response = client.post(
        "/api/v2/catalog/providers/bangumi.public/actions/apply",
        json={"configuration": {"language": "zh-CN"}, "expected_revision": 3},
    )
    assert response.status_code == 200
    view = response.json()
    assert view["revision"] == 4
    assert view["configuration"] == {"language": "zh-CN"}
    assert manager.calls == [
        (
            "bangumi.public",
            "apply",
            {"configuration": {"language": "zh-CN"}, "expected_revision": 3},
        )
    ]


def test_provider_apply_stale_revision_maps_to_conflict_with_current_revision(
    owner_and_context: Any,
) -> None:
    _, _, _, context = owner_and_context
    client, _ = _client(_manage(context))
    response = client.post(
        "/api/v2/catalog/providers/bangumi.public/actions/apply",
        json={"configuration": {}, "expected_revision": 1},
    )
    assert response.status_code == 409
    assert response.json()["error"] == {"code": "conflict", "current_revision": 3}


def test_provider_enable_and_disable_routes_toggle_enabled(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client, _ = _client(_manage(context))

    disabled = client.post("/api/v2/catalog/providers/bangumi.public/actions/disable", json={})
    assert disabled.status_code == 200
    assert disabled.json()["enabled"] is False
    assert disabled.json()["availability"] == "disabled"

    enabled = client.post(
        "/api/v2/catalog/providers/bangumi.public/actions/enable",
        json={"expected_revision": 3},
    )
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True


def test_provider_configuration_writes_require_manage_scope(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client, _ = _client(context)
    for action, body in (
        ("apply", {"configuration": {}}),
        ("enable", {}),
        ("disable", {}),
    ):
        response = client.post(
            f"/api/v2/catalog/providers/bangumi.public/actions/{action}", json=body
        )
        assert response.status_code == 403, action
        assert response.json()["error"]["code"] == "permission_denied"


def test_provider_action_body_allowlist_applies_to_configuration_actions(
    owner_and_context: Any,
) -> None:
    _, _, _, context = owner_and_context
    client, _ = _client(_manage(context))
    response = client.post(
        "/api/v2/catalog/providers/bangumi.public/actions/apply",
        json={"configuration": {}, "unexpected": True},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


def test_provider_deployment_locked_maps_to_conflict(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client, _ = _client(_manage(context))
    response = client.post("/api/v2/catalog/providers/bangumi.public/actions/locked", json={})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "deployment_locked"


def test_provider_test_connection_route_returns_last_test_payload(
    owner_and_context: Any,
) -> None:
    _, _, _, context = owner_and_context
    client, _ = _client(_manage(context))
    response = client.post(
        "/api/v2/catalog/providers/bangumi.public/actions/test_connection", json={}
    )
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "state": "success",
        "error_code": None,
        "message": None,
        "checked_at": "2026-01-01T00:00:00Z",
    }
