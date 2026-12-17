"""Production wiring for the first-party Bangumi MCP sidecar.

The Bangumi MCP is a real first-party sidecar (``OTAKUNEKO_MCP_CATALOG=bangumi``):
it serves its own audience, forwards the caller's token to the trusted internal
business API, and proves its own service identity there.  These tests cover the
two things that only exist in the production composition - the internal API
identity boundary that admits two distinct sidecars without letting either one
read the other's routes, and the catalog descriptor the console discovers when
``OTAKUNEKO_MCP_BANGUMI_URL`` is configured.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient
from tests.backend.integration.test_collection_sync_batch_import import (
    _library_count,
    _pages,
    _Stack,
)

from otakuneko_backend.composition import build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app
from otakuneko_backend.internal_api import internal_api_audience
from otakuneko_backend.mcp import bangumi_tools
from otakuneko_backend.mcp.business_client import (
    BANGUMI_MCP_SERVICE_ID,
    MEDIA_MCP_SERVICE_ID,
    BusinessApiClient,
    RemoteBangumiReads,
)
from otakuneko_backend.mcp.descriptor import BANGUMI_MCP_SERVER_ID
from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE, SYNC_APPLY_SCOPE, SYNC_PREVIEW_SCOPE
from otakuneko_backend.mcp.internal_identity import mint_internal_token
from otakuneko_backend.mcp.server import SafeMCPServer

SECRET = "internal-sidecar-secret-with-at-least-32-bytes"
SETUP_SECRET = "test-only-setup-secret"
MEDIA_URL = "http://127.0.0.1:18001/mcp"
BANGUMI_URL = "http://127.0.0.1:18002/mcp"
CALLER_SCOPES = frozenset({"catalog.read", "library.read", "progress.read", MCP_ACCESS_SCOPE})


@pytest.mark.parametrize(("status", "code"), [(400, "unsupported"), (503, "upstream_unavailable")])
def test_bangumi_mcp_preserves_safe_business_read_errors(
    monkeypatch: pytest.MonkeyPatch, status: int, code: str
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"ok": False, "error": {"code": code}})

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            reads = RemoteBangumiReads(
                BusinessApiClient(base_url="http://127.0.0.1", service_secret=SECRET, client=client)
            )
            server = SafeMCPServer("test-bangumi")
            bangumi_tools.register_bangumi_tools(server, reads)
            result = await server.call_tool(
                "bangumi_api", {"endpoint": "get_calendar", "params": {}}
            )
            assert result.is_error
            assert result.structured_content["error"]["code"] == code

    monkeypatch.setattr(bangumi_tools, "get_access_token", lambda: SimpleNamespace(token="test"))
    asyncio.run(run())


def _config(database_path: Path, *, bangumi_sidecar: bool) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=database_path,
        postgres_dsn=None,
        local_setup_secret=SETUP_SECRET,
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        http_cursor_secret="test-only-http-cursor-secret-with-32-bytes",
        mcp_internal_url=MEDIA_URL,
        mcp_internal_secret=SECRET,
        mcp_bangumi_url=BANGUMI_URL if bangumi_sidecar else None,
    )


def _client(app: Any) -> TestClient:
    return TestClient(
        app,
        client=("127.0.0.1", 43120),
        base_url="http://127.0.0.1",
        headers={"Origin": "http://127.0.0.1"},
    )


def _setup_owner(client: TestClient) -> dict[str, Any]:
    response = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": SETUP_SECRET},
        json={"display_name": "Sidecar Owner"},
    )
    assert response.status_code == 201
    return response.json()["user"]


def _service_token(service_id: str) -> str:
    return mint_internal_token(
        secret=SECRET,
        audience=internal_api_audience(),
        principal_id=service_id,
        principal_kind="internal_user",
        tenant_id="tenant-sidecar",
        authorization_subject_ref="sidecar",
        delegation_ref=None,
        run_id="run-sidecar",
        scopes={MCP_ACCESS_SCOPE},
        ttl_seconds=60,
    )


def _caller_token(
    owner: dict[str, Any],
    audience: str,
    *,
    scopes: frozenset[str] = CALLER_SCOPES,
) -> str:
    return mint_internal_token(
        secret=SECRET,
        audience=audience,
        principal_id=str(owner["user_id"]),
        principal_kind="internal_user",
        tenant_id=str(owner["tenant_id"]),
        authorization_subject_ref=str(owner["user_id"]),
        delegation_ref=None,
        run_id="run-sidecar",
        scopes=scopes,
        ttl_seconds=60,
    )


def _headers(service_id: str, caller_audience: str, owner: dict[str, Any]) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {_caller_token(owner, caller_audience)}",
        "X-OtakuNeko-Service": _service_token(service_id),
    }


def test_internal_api_admits_each_sidecar_only_for_its_own_routes(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "sidecars.sqlite3", bangumi_sidecar=True))
    with _client(app) as client:
        owner = _setup_owner(client)

        # The Media MCP may read the media routes with its own caller audience.
        media = client.get(
            "/internal/v1/library/stats",
            headers=_headers(MEDIA_MCP_SERVICE_ID, MEDIA_URL, owner),
        )
        assert media.status_code == 200, media.text

        # The Bangumi MCP is admitted for the Bangumi routes only.  The empty body
        # fails argument validation after authentication, which proves the request
        # crossed the identity boundary.
        bangumi = client.post(
            "/internal/v1/bangumi/api",
            headers=_headers(BANGUMI_MCP_SERVICE_ID, BANGUMI_URL, owner),
            json={},
        )
        assert bangumi.status_code == 400, bangumi.text

        # A caller token minted for another sidecar's audience is rejected even
        # though the service identity itself is known.
        cross_caller = client.post(
            "/internal/v1/bangumi/api",
            headers=_headers(BANGUMI_MCP_SERVICE_ID, MEDIA_URL, owner),
            json={"endpoint": "get_subject", "params": {"subject_id": 1}},
        )
        assert cross_caller.status_code == 401, cross_caller.text

        cross_media = client.get(
            "/internal/v1/library/stats",
            headers=_headers(MEDIA_MCP_SERVICE_ID, BANGUMI_URL, owner),
        )
        assert cross_media.status_code == 401, cross_media.text

        # Least privilege: the Bangumi sidecar may never read local media routes.
        least_privilege = client.get(
            "/internal/v1/library/stats",
            headers=_headers(BANGUMI_MCP_SERVICE_ID, BANGUMI_URL, owner),
        )
        assert least_privilege.status_code == 403, least_privilege.text

        # Without a service identity header the boundary rejects the request.
        anonymous = client.get(
            "/internal/v1/library/stats",
            headers={"Authorization": f"Bearer {_caller_token(owner, MEDIA_URL)}"},
        )
        assert anonymous.status_code == 401, anonymous.text


def test_mcp_catalog_discovery_lists_the_bangumi_sidecar_only_when_configured(
    tmp_path: Path,
) -> None:
    app = create_app(config=_config(tmp_path / "catalog.sqlite3", bangumi_sidecar=True))
    with _client(app) as client:
        _setup_owner(client)
        response = client.get("/api/v2/mcp/servers")
        assert response.status_code == 200, response.text
        payload = response.json()

        assert payload["core"]["bangumi_mcp_configured"] is True
        assert payload["core"]["bangumi_server_id"] == BANGUMI_MCP_SERVER_ID
        servers = {server["server_id"]: server for server in payload["servers"]}
        assert BANGUMI_MCP_SERVER_ID in servers
        bangumi = servers[BANGUMI_MCP_SERVER_ID]
        assert bangumi["origin"] == "builtin"
        assert bangumi["agent_enabled"] is True
        dependencies = bangumi["source_dependencies"]
        assert dependencies["provider_id"] == "bangumi"
        assert [source["source_id"] for source in dependencies["sources"]] == [
            "bangumi.public",
            "bangumi.archive",
        ]
        tool_sources = {tool["tool_name"]: tool["source_ids"] for tool in dependencies["tools"]}
        assert tool_sources == {
            "bangumi_api": ["bangumi.public"],
            "bangumi_reviews": ["bangumi.public"],
        }

    plain_app = create_app(config=_config(tmp_path / "plain.sqlite3", bangumi_sidecar=False))
    with _client(plain_app) as client:
        _setup_owner(client)
        payload = client.get("/api/v2/mcp/servers").json()
        assert payload["core"]["bangumi_mcp_configured"] is False
        assert BANGUMI_MCP_SERVER_ID not in {server["server_id"] for server in payload["servers"]}


def test_internal_sync_route_receives_the_delegated_preview_grant(tmp_path: Path) -> None:
    """The sidecar token carries only its tool grant; this route widens just that grant."""

    app = create_app(config=_config(tmp_path / "sync-grant.sqlite3", bangumi_sidecar=False))
    with _client(app) as client:
        owner = _setup_owner(client)
        headers = {
            "Authorization": "Bearer "
            + _caller_token(
                owner,
                MEDIA_URL,
                scopes=frozenset({SYNC_PREVIEW_SCOPE, MCP_ACCESS_SCOPE}),
            ),
            "X-OtakuNeko-Service": _service_token(MEDIA_MCP_SERVICE_ID),
        }
        response = client.post(
            "/internal/v1/library/sync/plan",
            headers=headers,
            json={"request_key": "plan-without-binding"},
        )
        # The delegated preview grant allows sync.read on this route; the
        # service then reports that no Bangumi account is connected instead of the
        # identity boundary rejecting the caller with permission_denied.
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "account_not_connected"

        # The preview grant must not unlock the apply route.
        denied = client.post(
            "/internal/v1/library/sync/apply",
            headers=headers,
            json={"preview_id": "preview", "plan_digest": "digest", "request_key": "apply"},
        )
        assert denied.status_code == 403, denied.text
        assert denied.json()["error"]["code"] == "permission_denied"


def test_signed_internal_sync_stages_preview_and_only_applies_with_separate_grant(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path / "sync.sqlite3", bangumi_sidecar=False)
    services = build_services(config)
    stack = _Stack(services.repositories, pages=_pages(["101"]))
    app = create_app(config=config, services=replace(services, collection_sync=stack.sync))
    with _client(app) as client:
        owner = _setup_owner(client)
        context = services.identity.context_from_session(services.identity.issue_local_session())
        stack.seed_catalog(context, ["101"])
        stack.register(context, request_key="bind-collection")

        def signed_headers(scope: str) -> dict[str, str]:
            caller = _caller_token(owner, MEDIA_URL, scopes=frozenset({scope, MCP_ACCESS_SCOPE}))
            return {
                "Authorization": f"Bearer {caller}",
                "X-OtakuNeko-Service": _service_token(MEDIA_MCP_SERVICE_ID),
            }

        plan_request = {"request_key": "sync-preview", "provider": "fake"}
        preview_headers = signed_headers(SYNC_PREVIEW_SCOPE)
        preview = client.post(
            "/internal/v1/library/sync/plan", headers=preview_headers, json=plan_request
        )
        assert preview.status_code == 200, preview.text
        plan = preview.json()["data"]
        assert plan["summary"]["importable_items"] == 1
        assert _library_count(services.repositories, context) == 0

        preview_replay = client.post(
            "/internal/v1/library/sync/plan", headers=preview_headers, json=plan_request
        )
        assert preview_replay.status_code == 200, preview_replay.text
        assert preview_replay.json()["data"]["preview_id"] == plan["preview_id"]

        apply_request = {
            "preview_id": plan["preview_id"],
            "plan_digest": plan["plan_digest"],
            "request_key": "sync-apply",
        }
        denied = client.post(
            "/internal/v1/library/sync/apply", headers=preview_headers, json=apply_request
        )
        assert denied.status_code == 403
        assert _library_count(services.repositories, context) == 0

        apply_headers = signed_headers(SYNC_APPLY_SCOPE)
        result = client.post(
            "/internal/v1/library/sync/apply", headers=apply_headers, json=apply_request
        )
        assert result.status_code == 200, result.text
        assert result.json()["data"]["imported_items"] == 1
        replay = client.post(
            "/internal/v1/library/sync/apply", headers=apply_headers, json=apply_request
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["data"] == result.json()["data"]
        assert _library_count(services.repositories, context) == 1
