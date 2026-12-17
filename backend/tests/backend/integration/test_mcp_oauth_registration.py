"""End-to-end tests for the P5 OAuth registration wiring (P5 integration).

These tests exercise the real HTTP OAuth fixture from ``scripts/mcp_oauth_fixture``
together with the real SQLite repositories and the registration, API and catalog
services.  The fixture runs on ``127.0.0.1`` only; nothing leaves the loopback
interface.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Coroutine
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from scripts.mcp_oauth_fixture import _free_port, run_fixture
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response

from harness_adapters.business.remote_executor import RemoteMcpToolExecutor
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import CapabilityDefinition, ToolInvocation
from otakuneko_backend.mcp.api import McpHttpDeps, create_mcp_routes
from otakuneko_backend.mcp.catalog_service import McpCatalogService
from otakuneko_backend.mcp.credentials import (
    CredentialCipher,
    CredentialError,
    CredentialStore,
)
from otakuneko_backend.mcp.oauth_flow import McpOAuthService
from otakuneko_backend.mcp.oauth_store import (
    OAUTH_REDIRECT_PATH,
    OAuthStore,
    oauth_credential_id,
)
from otakuneko_backend.mcp.registration_service import (
    McpRegistrationService,
    McpServerCandidate,
)
from otakuneko_backend.mcp.registration_store import RegistrationStore
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_services.contracts import ServiceError, ServiceRequestContext

OWNER = "user-owner"
PUBLIC_ORIGIN = "http://127.0.0.1:18000"
REDIRECT_URI = f"{PUBLIC_ORIGIN}{OAUTH_REDIRECT_PATH}"
KEY = bytes(range(32))


def _run(coro: Coroutine[Any, Any, None]) -> None:
    asyncio.run(coro)


class _UnusedResolver:
    async def resolve_mcp_call(self, invocation: Any, context: Any) -> Any:
        raise AssertionError("catalog.invoke must not be reached in these tests")


class _Harness:
    """Wire the real store, OAuth flow, registration service and catalog."""

    def __init__(self, tmp_path: Any) -> None:
        self.database = SqliteDatabase(tmp_path / "business.sqlite3")
        SqliteRepositorySet(self.database).migrate()
        self.credentials = CredentialStore(self.database, CredentialCipher(key=KEY))
        self.store = RegistrationStore(self.database, credentials=self.credentials)
        self.oauth_store = OAuthStore(self.database, credentials=self.credentials)
        self.oauth = McpOAuthService(
            store=self.oauth_store,
            credentials=self.credentials,
            redirect_uri=REDIRECT_URI,
        )
        self.service = McpRegistrationService(
            store=self.store,
            credentials=self.credentials,
            oauth=self.oauth,
        )
        self.catalog = McpCatalogService(
            store=self.store,
            credentials=self.credentials,
            executor=RemoteMcpToolExecutor(_UnusedResolver()),
            oauth=self.oauth,
        )


def _candidate(fixture: Any) -> McpServerCandidate:
    return McpServerCandidate(
        display_name="OAuth fixture",
        endpoint=fixture.resource_url,
        auth_type="oauth",
    )


def _service_context(owner_id: str = OWNER) -> ServiceRequestContext:
    return ServiceRequestContext(
        principal_id=owner_id,
        principal_kind="user",
        tenant_id="tenant-test",
        scopes=frozenset(),
        auth_method="local_owner",
        session_ref="session-1",
        authorization_subject_ref=owner_id,
        request_id="request-1",
    )


def _execution_context(run_id: str = "run-oauth") -> ExecutionContext:
    return ExecutionContext(
        principal_id=OWNER,
        principal_kind="user",
        tenant_id="tenant-test",
        roles=frozenset(),
        scopes=frozenset({"catalog.read"}),
        run_id=run_id,
        trace_id=f"trace-{run_id}",
        session_id="session-1",
        capability_allowlist=frozenset({"mcp_*"}),
        policy_version="policy-v1",
        authorization_subject_ref=OWNER,
    )


def _invocation(definition: CapabilityDefinition) -> ToolInvocation:
    return ToolInvocation(
        invocation_id="invocation-1",
        run_id="run-oauth",
        step_id="step-1",
        model_call_id="model-call-1",
        capability_id=definition.capability_id,
        capability_version=definition.capability_version,
        action_id=definition.action_id,
        arguments={},
        trusted_principal_id=OWNER,
        trusted_tenant_id="tenant-test",
        trusted_scopes=frozenset({"catalog.read"}),
        idempotency_key="idem-1",
        trusted_authorization_subject_ref=OWNER,
    )


def _deps(**options: Any) -> McpHttpDeps:
    def owner_context(request: Any) -> ServiceRequestContext:
        error = options.get("owner_error")
        if error is not None:
            raise ServiceError(error)
        return _service_context()

    def require_write(request: Any) -> None:
        error = options.get("write_error")
        if error is not None:
            raise ServiceError(error)

    async def read_payload(request: Any) -> dict[str, Any]:
        raw = await request.body()
        if not raw:
            return {}
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}

    def json_response(value: Any, *, status_code: int = 200, headers: Any = None):
        return JSONResponse(value, status_code=status_code, headers=headers)

    def no_content_response() -> Response:
        return Response(status_code=204)

    return McpHttpDeps(
        owner_context=owner_context,
        request_context=lambda request: _service_context(),
        require_write=require_write,
        read_payload=read_payload,
        json_response=json_response,
        no_content_response=no_content_response,
    )


def _app(harness: _Harness, *, with_oauth: bool = True, **options: Any) -> Starlette:
    routes = create_mcp_routes(
        deps=_deps(**options),
        service=harness.service,
        oauth=harness.oauth if with_oauth else None,
        public_origin=PUBLIC_ORIGIN,
    )
    return Starlette(routes=routes)


def _client(app: Starlette) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url=PUBLIC_ORIGIN,
    )


async def _browser_grant(authorization_url: str) -> tuple[str, str]:
    """Visit the fixture authorize URL without following its redirect."""

    async with httpx2.AsyncClient(follow_redirects=False) as browser:
        response = await browser.get(authorization_url)
    assert response.status_code == 302
    query = parse_qs(urlsplit(response.headers["location"]).query)
    return query["code"][0], query["state"][0]


def _assert_no_credentials(text: str, access_token: str, refresh_token: str) -> None:
    assert access_token not in text
    assert refresh_token not in text


def test_oauth_registration_flow_activates_tools_and_catalog(tmp_path: Any) -> None:
    _run(_oauth_registration_flow(tmp_path))


async def _oauth_registration_flow(tmp_path: Any) -> None:
    harness = _Harness(tmp_path)
    async with run_fixture(port=_free_port()) as fixture:
        created = await harness.service.create_server(owner_id=OWNER, candidate=_candidate(fixture))
        server_id = created.server.server_id
        assert created.server.auth_type == "oauth"
        assert created.server.status == "reauth_required"
        assert created.server.auth_status == "reauth_required"
        assert created.server.credential_ref is None
        assert created.tools == ()
        assert harness.catalog.current_capability_ids(OWNER) == frozenset()

        app = _app(harness)
        async with _client(app) as client:
            response = await client.post(f"/api/v2/mcp/servers/{server_id}/authorize")
            assert response.status_code == 200
            body = response.json()
            assert body["server_id"] == server_id
            assert "at-" not in response.text
            assert "rt-" not in response.text

            query = parse_qs(urlsplit(body["authorization_url"]).query)
            assert query["response_type"] == ["code"]
            assert query["redirect_uri"] == [REDIRECT_URI]
            assert query["code_challenge_method"] == ["S256"]
            assert query["resource"] == [fixture.resource_url]
            assert query["state"] == [body["state"]]
            assert len(body["state"]) >= 16

            code, state = await _browser_grant(body["authorization_url"])
            assert state == body["state"]

            callback = await client.get(OAUTH_REDIRECT_PATH, params={"state": state, "code": code})
        assert callback.status_code == 302
        location = callback.headers["location"]
        assert location.startswith(f"{PUBLIC_ORIGIN}/console/integrations/mcp/{server_id}")
        assert "mcp_authorization=success" in location
        assert "code=" not in location
        assert "state=" not in location
        assert "at-" not in location
        assert "rt-" not in location

        view = await harness.service.get_server(owner_id=OWNER, server_id=server_id)
        assert view.server.status == "available"
        assert view.server.auth_status == "authorized"
        credential_ref = oauth_credential_id(server_id)
        assert view.server.credential_ref == credential_ref
        assert len(view.tools) == 1
        assert view.tools[0].tool_name == "ping"

        payload = harness.credentials.load(credential_ref)
        assert payload["kind"] == "oauth"
        assert payload["server_id"] == server_id
        assert payload["access_token"].startswith("at-")
        assert payload["refresh_token"].startswith("rt-")
        assert payload["resource"] == fixture.resource_url
        assert payload["issuer"] == fixture.issuer

        with harness.database.transaction() as executor:
            credential_row = executor.execute(
                "SELECT ciphertext FROM mcp_credentials WHERE credential_id = ?",
                (credential_ref,),
            ).fetchone()
            client_row = executor.execute(
                "SELECT client_secret_ref FROM mcp_oauth_clients WHERE server_id = ?",
                (server_id,),
            ).fetchone()
        ciphertext = credential_row["ciphertext"]
        assert ciphertext.startswith("v1.")
        _assert_no_credentials(ciphertext, payload["access_token"], payload["refresh_token"])
        # The token_endpoint_auth_method=none client keeps no client secret at all.
        assert client_row["client_secret_ref"] is None

        capability_ids = harness.catalog.current_capability_ids(OWNER)
        assert len(capability_ids) == 1
        definitions = harness.catalog.visible_definitions(_execution_context())
        assert len(definitions) == 1
        definition = definitions[0]
        assert definition.capability_id in capability_ids
        assert harness.catalog.blocking_reason(definition, _execution_context()) is None

        resolved = await harness.catalog.resolve_mcp_call(
            _invocation(definition), _execution_context()
        )
        assert resolved.auth.auth_type == "bearer"
        assert resolved.auth.bearer_token == payload["access_token"]

        stale_payload = dict(payload)
        stale_payload["expires_at"] = "2020-01-01T00:00:00.000000+00:00"
        harness.credentials.save(credential_ref, stale_payload)
        refreshed = await harness.oauth.credential_payload(server_id)
        assert refreshed["access_token"] != payload["access_token"]
        assert fixture.state.counters["refresh_requests"] == 1
        resolved_after_refresh = await harness.catalog.resolve_mcp_call(
            _invocation(definition), _execution_context()
        )
        assert resolved_after_refresh.auth.bearer_token == refreshed["access_token"]

        async with _client(app) as client:
            revoked_response = await client.post(f"/api/v2/mcp/servers/{server_id}/revoke")
        assert revoked_response.status_code == 200
        revoked_payload = revoked_response.json()
        assert revoked_payload["status"] == "reauth_required"
        assert revoked_payload["auth_status"] == "not_configured"
        assert revoked_payload["auth_configured"] is False
        # Registration views retain the last discovered tools for unavailable
        # servers; availability is enforced by the catalog gate instead.
        assert revoked_payload["tool_count"] == 1
        assert "access_token" not in revoked_response.text
        assert "refresh_token" not in revoked_response.text

        revoked = await harness.service.get_server(owner_id=OWNER, server_id=server_id)
        assert revoked.server.credential_ref is None
        assert len(revoked.tools) == 1
        assert harness.catalog.current_capability_ids(OWNER) == frozenset()
        assert (
            harness.catalog.blocking_reason(definition, _execution_context())
            == "tool_auth_required"
        )
        with pytest.raises(CredentialError):
            harness.credentials.load(credential_ref)


def test_callback_denied_redirects_without_owner_session(tmp_path: Any) -> None:
    _run(_callback_denied(tmp_path))


async def _callback_denied(tmp_path: Any) -> None:
    harness = _Harness(tmp_path)
    async with run_fixture(port=_free_port()) as fixture:
        created = await harness.service.create_server(owner_id=OWNER, candidate=_candidate(fixture))
        start = await harness.service.authorize(owner_id=OWNER, server_id=created.server.server_id)
        # The callback route must not consult the session/owner deps at all.
        app = _app(harness, owner_error="permission_denied", write_error="csrf_rejected")
        async with _client(app) as client:
            denied = await client.get(
                OAUTH_REDIRECT_PATH,
                params={"state": start.state, "error": "access_denied"},
            )
        assert denied.status_code == 302
        location = denied.headers["location"]
        assert f"/console/integrations/mcp/{created.server.server_id}" in location
        assert "mcp_authorization=error" in location
        assert "error_code=oauth_authorization_denied" in location
        assert start.state not in location

        view = await harness.service.get_server(owner_id=OWNER, server_id=created.server.server_id)
        assert view.server.status == "reauth_required"
        assert view.server.auth_status == "reauth_required"
        assert view.server.credential_ref is None


def test_callback_state_replay_is_rejected(tmp_path: Any) -> None:
    _run(_callback_replay(tmp_path))


async def _callback_replay(tmp_path: Any) -> None:
    harness = _Harness(tmp_path)
    async with run_fixture(port=_free_port()) as fixture:
        created = await harness.service.create_server(owner_id=OWNER, candidate=_candidate(fixture))
        server_id = created.server.server_id
        start = await harness.service.authorize(owner_id=OWNER, server_id=server_id)
        code, state = await _browser_grant(start.authorization_url)
        app = _app(harness)
        async with _client(app) as client:
            first = await client.get(OAUTH_REDIRECT_PATH, params={"state": state, "code": code})
            replay = await client.get(OAUTH_REDIRECT_PATH, params={"state": state, "code": code})
        assert first.status_code == 302
        assert "mcp_authorization=success" in first.headers["location"]
        assert replay.status_code == 302
        assert "mcp_authorization=error" in replay.headers["location"]
        assert "error_code=oauth_state_invalid" in replay.headers["location"]

        view = await harness.service.get_server(owner_id=OWNER, server_id=server_id)
        assert view.server.status == "available"


def test_callback_without_state_redirects_error(tmp_path: Any) -> None:
    _run(_callback_without_state(tmp_path))


async def _callback_without_state(tmp_path: Any) -> None:
    harness = _Harness(tmp_path)
    app = _app(harness)
    async with _client(app) as client:
        missing = await client.get(OAUTH_REDIRECT_PATH)
        unknown = await client.get(OAUTH_REDIRECT_PATH, params={"state": "u" * 43, "code": "code"})
    assert missing.status_code == 302
    assert "mcp_authorization=error" in missing.headers["location"]
    assert "error_code=oauth_state_invalid" in missing.headers["location"]
    assert unknown.status_code == 302
    assert "error_code=oauth_state_invalid" in unknown.headers["location"]


def test_oauth_routes_enforce_write_and_owner_deps(tmp_path: Any) -> None:
    _run(_oauth_route_permissions(tmp_path))


async def _oauth_route_permissions(tmp_path: Any) -> None:
    harness = _Harness(tmp_path)
    server_id = "mcp-does-not-exist"
    app = _app(harness, write_error="csrf_rejected")
    async with _client(app) as client:
        authorize = await client.post(f"/api/v2/mcp/servers/{server_id}/authorize")
        revoke = await client.post(f"/api/v2/mcp/servers/{server_id}/revoke")
    assert authorize.status_code == 403
    assert authorize.json()["error"]["code"] == "csrf_rejected"
    assert revoke.status_code == 403
    assert revoke.json()["error"]["code"] == "csrf_rejected"

    app = _app(harness, owner_error="permission_denied")
    async with _client(app) as client:
        authorize = await client.post(f"/api/v2/mcp/servers/{server_id}/authorize")
    assert authorize.status_code == 403
    assert authorize.json()["error"]["code"] == "permission_denied"

    app = _app(harness)
    async with _client(app) as client:
        missing = await client.post(f"/api/v2/mcp/servers/{server_id}/authorize")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_oauth_routes_absent_without_service(tmp_path: Any) -> None:
    _run(_oauth_routes_absent(tmp_path))


async def _oauth_routes_absent(tmp_path: Any) -> None:
    harness = _Harness(tmp_path)
    app = _app(harness, with_oauth=False)
    async with _client(app) as client:
        authorize = await client.post("/api/v2/mcp/servers/mcp-1/authorize")
        revoke = await client.post("/api/v2/mcp/servers/mcp-1/revoke")
        callback = await client.get(OAUTH_REDIRECT_PATH)
    assert authorize.status_code == 404
    assert revoke.status_code == 404
    assert callback.status_code == 404
