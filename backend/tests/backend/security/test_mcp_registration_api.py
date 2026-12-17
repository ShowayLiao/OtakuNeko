"""Security + contract tests for the MCP registration HTTP surface.

These tests exercise ``mcp/api.py`` through a real Starlette test client with injected
dependencies, mirroring how ``http_api`` wires the routes. They assert the P4 JSON shape,
the status-code mapping, strict body parsing and — most importantly — that credentials
never appear in responses, error bodies, serialized DTOs or captured logs.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.testclient import TestClient

from harness_adapters.business.remote_discovery import (
    DiscoveredTool,
    DiscoveryError,
    DiscoveryResult,
    McpAuthMaterial,
)
from otakuneko_backend.mcp.api import (
    MCP_ROUTE_PREFIX,
    McpHttpDeps,
    create_mcp_routes,
    server_view_payload,
    tool_view_payload,
)
from otakuneko_backend.mcp.credentials import CredentialCipher, CredentialStore
from otakuneko_backend.mcp.ids import (
    canonical_tool_descriptor,
    descriptor_digest,
)
from otakuneko_backend.mcp.registration_service import McpRegistrationService
from otakuneko_backend.mcp.registration_store import RegistrationStore
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_services.contracts import ServiceError, ServiceRequestContext

KEY = bytes(range(32))
NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
OWNER = "user-1"
ENDPOINT = "https://mcp.example.com/mcp"
MAX_REQUEST_BYTES = 256 * 1024


# --------------------------------------------------------------------------- helpers


class FakeDiscover:
    def __init__(self, result: DiscoveryResult | None = None, error: Exception | None = None):
        self.result = result if result is not None else _discovery(_discovered_tool("search"))
        self.error = error
        self.calls: list[tuple[str, McpAuthMaterial]] = []

    async def __call__(
        self,
        endpoint: str,
        auth: McpAuthMaterial,
        *,
        timeout_seconds: float = 10.0,
        allow_private_network: bool = False,
    ) -> DiscoveryResult:
        self.calls.append((endpoint, auth))
        if self.error is not None:
            raise self.error
        return self.result


def _discovered_tool(name: str) -> DiscoveredTool:
    schema = {"type": "object", "properties": {}}
    descriptor = canonical_tool_descriptor(
        name=name,
        title=f"{name} title",
        description=f"{name} description",
        input_schema=schema,
        read_only_hint=True,
    )
    return DiscoveredTool(
        name=name,
        title=str(descriptor["title"]),
        description=str(descriptor["description"]),
        input_schema=descriptor["input_schema"],
        read_only_hint=True,
        descriptor=descriptor,
        descriptor_hash=descriptor_digest(descriptor),
    )


def _discovery(*tools: DiscoveredTool) -> DiscoveryResult:
    return DiscoveryResult(
        server_name="fake-server",
        server_version="1.0.0",
        protocol_version="2025-06-18",
        tools=tuple(tools),
    )


def _context(owner_id: str = OWNER) -> ServiceRequestContext:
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


async def _read_payload(request):
    content_type = request.headers.get("content-type", "").lower()
    if not content_type.startswith("application/json"):
        raise ServiceError("invalid_arguments")
    raw = await request.body()
    if len(raw) > MAX_REQUEST_BYTES:
        raise ServiceError("invalid_arguments")
    try:
        value = json.loads(raw)
    except ValueError:
        raise ServiceError("invalid_arguments") from None
    if not isinstance(value, dict):
        raise ServiceError("invalid_arguments")
    return value


def _json_response(value, *, status_code: int = 200, headers=None):
    return JSONResponse(value, status_code=status_code, headers=headers)


def _no_content_response() -> Response:
    return Response(status_code=204)


def _build(database: SqliteDatabase, fake: FakeDiscover, **options):
    cipher = CredentialCipher(key=KEY)
    credentials = CredentialStore(database, cipher)
    store = RegistrationStore(database, credentials=credentials)
    service = McpRegistrationService(
        store=store,
        credentials=credentials,
        discover=fake,
        clock=lambda: NOW,
    )

    owner_error = options.get("owner_error")
    read_error = options.get("read_error")
    write_error = options.get("write_error")

    def owner_context(request):
        if owner_error is not None:
            raise ServiceError(owner_error)
        return _context(options.get("owner", OWNER))

    def request_context(request):
        if read_error is not None:
            raise ServiceError(read_error)
        return _context(options.get("owner", OWNER))

    def require_write(request):
        if write_error is not None:
            raise ServiceError(write_error)

    deps = McpHttpDeps(
        owner_context=owner_context,
        request_context=request_context,
        require_write=require_write,
        read_payload=_read_payload,
        json_response=_json_response,
        no_content_response=_no_content_response,
    )
    app = Starlette(routes=create_mcp_routes(deps=deps, service=service))
    client = TestClient(
        app,
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 43121),
        headers={"Origin": "http://127.0.0.1"},
    )
    return client, store, credentials, service


@pytest.fixture
def database(tmp_path):
    sqlite = SqliteDatabase(tmp_path / "business.sqlite3")
    SqliteRepositorySet(sqlite).migrate()
    return sqlite


def _candidate_body(**overrides):
    body = {
        "display_name": "Remote Media",
        "endpoint": "https://mcp.example.com/mcp",
        "transport": "streamable_http",
        "auth_type": "none",
    }
    body.update(overrides)
    return body


def _create(client, **overrides):
    response = client.post(f"{MCP_ROUTE_PREFIX}", json=_candidate_body(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


def _assert_no_store(response) -> None:
    assert response.headers.get("cache-control") == "no-store"


# --------------------------------------------------------------------------- lifecycle


def test_probe_route_is_side_effect_free(database):
    fake = FakeDiscover()
    client, store, _, _ = _build(database, fake)

    response = client.post(f"{MCP_ROUTE_PREFIX}/probe", json=_candidate_body())

    assert response.status_code == 200
    _assert_no_store(response)
    body = response.json()
    assert body["tool_count"] == 1
    assert body["tools"][0]["tool_name"] == "search"
    assert body["tools"][0]["capability_id"].startswith("mcp_")
    assert body["server"]["display_name"] == "Remote Media"
    assert body["server"]["endpoint"] == "https://mcp.example.com/mcp"
    assert body["server"]["server_name"] == "fake-server"
    assert body["server"]["protocol_version"] == "2025-06-18"
    assert body["server"]["status"] == "available"
    assert store.list_servers() == ()
    assert store.catalog_state().revision == 0


def test_create_get_and_tools_routes_return_server_view(database):
    fake = FakeDiscover(_discovery(_discovered_tool("search"), _discovered_tool("read_page")))
    client, store, _, _ = _build(database, fake)

    created = _create(
        client,
        auth_type="bearer",
        credential={"kind": "bearer", "token": "secret-token"},
    )
    server_id = created["server_id"]
    expected_keys = {
        "server_id",
        "display_name",
        "origin",
        "endpoint",
        "transport",
        "auth_type",
        "auth_status",
        "auth_configured",
        "enabled",
        "status",
        "tool_count",
        "tools",
        "last_error_code",
        "last_checked_at",
        "last_success_at",
        "config_revision",
        "discovery_revision",
        "created_at",
        "updated_at",
    }
    assert set(created) == expected_keys
    assert created["origin"] == "user_registered"
    assert created["auth_type"] == "bearer"
    assert created["auth_status"] == "configured"
    assert created["auth_configured"] is True
    assert created["tool_count"] == 2
    assert created["config_revision"] == 1
    assert created["discovery_revision"] == 1
    assert created["status"] == "available"
    assert "secret-token" not in json.dumps(created)
    assert set(created["tools"][0]) == {
        "tool_name",
        "capability_id",
        "capability_version",
        "title",
        "description",
        "input_schema",
        "read_only_hint",
    }
    _assert_no_store(response=client.get(f"{MCP_ROUTE_PREFIX}/{server_id}"))

    detail = client.get(f"{MCP_ROUTE_PREFIX}/{server_id}")
    assert detail.status_code == 200
    assert detail.json() == created
    assert "secret-token" not in detail.text

    tools = client.get(f"{MCP_ROUTE_PREFIX}/{server_id}/tools")
    assert tools.status_code == 200
    _assert_no_store(tools)
    tools_body = tools.json()
    assert tools_body["server_id"] == server_id
    assert tools_body["tool_count"] == 2
    assert [tool["tool_name"] for tool in tools_body["tools"]] == ["read_page", "search"]
    assert "secret-token" not in tools.text
    assert store.catalog_state().revision == 1


def test_patch_updates_display_name_without_reprobe(database):
    fake = FakeDiscover()
    client, store, _, _ = _build(database, fake)
    created = _create(client)
    fake.calls.clear()

    response = client.patch(
        f"{MCP_ROUTE_PREFIX}/{created['server_id']}", json={"display_name": "Renamed"}
    )

    assert response.status_code == 200
    _assert_no_store(response)
    assert response.json()["display_name"] == "Renamed"
    assert response.json()["config_revision"] == 2
    assert fake.calls == []
    record = store.get_server(created["server_id"])
    assert record is not None
    assert record.display_name == "Renamed"


def test_patch_stale_revision_returns_409(database):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake)
    created = _create(client)

    response = client.patch(
        f"{MCP_ROUTE_PREFIX}/{created['server_id']}",
        json={"display_name": "Renamed", "expected_config_revision": 99},
    )

    assert response.status_code == 409
    _assert_no_store(response)
    body = response.json()
    assert body["error"]["code"] == "stale_config_revision"
    assert body["error"]["message"]


def test_patch_credential_tristate_keeps_replaces_and_clears(database):
    fake = FakeDiscover()
    client, store, credentials, _ = _build(database, fake)
    created = _create(client, auth_type="bearer", credential={"kind": "bearer", "token": "token-1"})
    server_id = created["server_id"]

    # Absent credential = keep; changing the endpoint forces a re-probe with the stored token.
    fake.calls.clear()
    kept = client.patch(
        f"{MCP_ROUTE_PREFIX}/{server_id}", json={"endpoint": "https://mcp.example.org/mcp"}
    )
    assert kept.status_code == 200
    assert fake.calls[-1][1].bearer_token == "token-1"
    assert "token-1" not in kept.text

    # Object = replace.
    fake.calls.clear()
    replaced = client.patch(
        f"{MCP_ROUTE_PREFIX}/{server_id}",
        json={"credential": {"kind": "bearer", "token": "token-2"}},
    )
    assert replaced.status_code == 200
    assert fake.calls[-1][1].bearer_token == "token-2"
    record = store.get_server(server_id)
    assert record is not None
    assert record.credential_ref is not None
    assert credentials.load(record.credential_ref) == {"kind": "bearer", "token": "token-2"}
    assert "token-2" not in replaced.text

    # null = clear (requires switching to auth_type none).
    fake.calls.clear()
    cleared = client.patch(
        f"{MCP_ROUTE_PREFIX}/{server_id}", json={"auth_type": "none", "credential": None}
    )
    assert cleared.status_code == 200
    assert cleared.json()["auth_type"] == "none"
    assert "credential" not in cleared.json()
    assert fake.calls[-1][1].auth_type == "none"
    record = store.get_server(server_id)
    assert record is not None
    assert record.credential_ref is None
    assert "token-2" not in cleared.text


def test_delete_returns_204_and_then_404(database):
    fake = FakeDiscover()
    client, store, _, _ = _build(database, fake)
    created = _create(client, auth_type="bearer", credential={"kind": "bearer", "token": "gone"})
    server_id = created["server_id"]

    deleted = client.delete(f"{MCP_ROUTE_PREFIX}/{server_id}")

    assert deleted.status_code == 204
    _assert_no_store(deleted)
    assert store.get_server(server_id) is None

    missing = client.get(f"{MCP_ROUTE_PREFIX}/{server_id}")
    assert missing.status_code == 404
    _assert_no_store(missing)
    assert missing.json()["error"]["code"] == "not_found"
    assert missing.json()["error"]["message"]
    assert client.delete(f"{MCP_ROUTE_PREFIX}/{server_id}").status_code == 404


def test_refresh_and_probe_routes_return_server_view(database):
    fake = FakeDiscover(_discovery(_discovered_tool("search")))
    client, store, _, _ = _build(database, fake)
    created = _create(client)
    server_id = created["server_id"]
    fake.result = _discovery(_discovered_tool("search"), _discovered_tool("listen"))

    refreshed = client.post(f"{MCP_ROUTE_PREFIX}/{server_id}/refresh")
    assert refreshed.status_code == 200
    assert refreshed.json()["discovery_revision"] == 2
    assert refreshed.json()["tool_count"] == 2

    probed = client.post(f"{MCP_ROUTE_PREFIX}/{server_id}/probe")
    assert probed.status_code == 200
    assert probed.json()["server_id"] == server_id
    assert store.catalog_state().revision >= 2


def test_refresh_failure_returns_200_degraded_server_view(database):
    fake = FakeDiscover()
    client, store, _, _ = _build(database, fake)
    created = _create(client)
    fake.error = DiscoveryError("network_error", "upstream unreachable")

    response = client.post(f"{MCP_ROUTE_PREFIX}/{created['server_id']}/refresh")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["last_error_code"] == "network_error"
    assert store.current_tools(owner_id=OWNER) == ()


# --------------------------------------------------------------------------- errors


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("post", f"{MCP_ROUTE_PREFIX}/probe", {"endpoint": ENDPOINT, "owner_id": OWNER}),
        ("post", f"{MCP_ROUTE_PREFIX}/probe", {"display_name": "x"}),
        ("post", f"{MCP_ROUTE_PREFIX}/probe", {"endpoint": 42}),
        ("post", f"{MCP_ROUTE_PREFIX}/probe", {"endpoint": ENDPOINT, "credential": "raw"}),
        ("post", f"{MCP_ROUTE_PREFIX}/probe", {"endpoint": ENDPOINT, "headers": ["X-A: 1"]}),
        ("post", f"{MCP_ROUTE_PREFIX}/probe", {"endpoint": ENDPOINT, "timeout_seconds": "10"}),
        ("post", f"{MCP_ROUTE_PREFIX}", {"endpoint": ENDPOINT, "enabled": True}),
        ("patch", f"{MCP_ROUTE_PREFIX}/mcp-000000000000", {"display_name": "x", "unknown": 1}),
        ("patch", f"{MCP_ROUTE_PREFIX}/mcp-000000000000", {"enabled": "yes"}),
        ("patch", f"{MCP_ROUTE_PREFIX}/mcp-000000000000", {"expected_config_revision": True}),
        ("patch", f"{MCP_ROUTE_PREFIX}/mcp-000000000000", {"headers": "X-A: 1"}),
    ],
)
def test_invalid_bodies_return_400(database, method, path, body):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake)

    response = getattr(client, method)(path, json=body)

    assert response.status_code == 400, response.text
    _assert_no_store(response)
    assert response.json()["error"]["code"] == "invalid_arguments"
    assert fake.calls == []


def test_non_dict_json_and_wrong_content_type_return_400(database):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake)

    for response in (
        client.post(f"{MCP_ROUTE_PREFIX}/probe", json=["https://mcp.example.com/mcp"]),
        client.post(
            f"{MCP_ROUTE_PREFIX}/probe",
            content=b"not json",
            headers={"Content-Type": "text/plain"},
        ),
    ):
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_arguments"


def test_probe_invalid_endpoint_does_not_echo_credential(database):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake)

    response = client.post(
        f"{MCP_ROUTE_PREFIX}/probe",
        json={
            "display_name": "Bad",
            "endpoint": "not-a-url",
            "auth_type": "bearer",
            "credential": {"kind": "bearer", "token": "leak-me-not"},
        },
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_endpoint"
    assert "leak-me-not" not in response.text
    assert fake.calls == []


def test_probe_route_rejects_oauth_with_401(database):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake)

    response = client.post(
        f"{MCP_ROUTE_PREFIX}/probe",
        json=_candidate_body(auth_type="oauth"),
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"
    assert fake.calls == []


def test_discovery_error_message_is_redacted(database):
    fake = FakeDiscover(error=DiscoveryError("network_error", "token leak-me-not in detail"))
    client, _, _, _ = _build(database, fake)

    response = client.post(f"{MCP_ROUTE_PREFIX}", json=_candidate_body())

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "network_error"
    assert "leak-me-not" not in response.text
    assert response.json()["error"]["message"] == "MCP server could not be reached"


def test_write_guard_failure_maps_to_403(database):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake, write_error="csrf_rejected")

    response = client.post(f"{MCP_ROUTE_PREFIX}", json=_candidate_body())

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_rejected"
    _assert_no_store(response)
    assert fake.calls == []


def test_owner_context_failure_maps_to_403(database):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake, owner_error="permission_denied")

    response = client.post(f"{MCP_ROUTE_PREFIX}/probe", json=_candidate_body())

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"


def test_read_context_failure_maps_to_401(database):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake, read_error="authentication_required")

    response = client.get(f"{MCP_ROUTE_PREFIX}/mcp-000000000000")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"


# --------------------------------------------------------------------------- security


def test_routes_do_not_register_the_directory_get(database):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake)

    response = client.get(MCP_ROUTE_PREFIX)

    assert response.status_code == 405


def test_probe_route_does_not_echo_header_values(database):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake)

    response = client.post(
        f"{MCP_ROUTE_PREFIX}/probe",
        json=_candidate_body(auth_type="headers", headers={"X-Api-Key": "header-secret-value"}),
    )

    assert response.status_code == 200
    assert "header-secret-value" not in response.text
    assert "X-Api-Key" not in response.text


def test_database_ciphertext_contains_no_plaintext(database):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake)
    _create(client, auth_type="bearer", credential={"kind": "bearer", "token": "db-secret-token"})

    with database.transaction() as executor:
        row = executor.execute("SELECT ciphertext FROM mcp_credentials").fetchone()
    assert row is not None
    assert "db-secret-token" not in str(row["ciphertext"])


def test_serializers_expose_only_public_fields(database):
    fake = FakeDiscover(_discovery(_discovered_tool("search")))
    client, _, _, service = _build(database, fake)
    created = _create(client, auth_type="headers", headers={"X-Api-Key": "serializer-secret"})

    import asyncio

    view = asyncio.run(service.get_server(owner_id=OWNER, server_id=created["server_id"]))
    payload = server_view_payload(view)
    encoded = json.dumps(payload)
    assert "serializer-secret" not in encoded
    assert "X-Api-Key" not in encoded
    assert "credential_ref" not in payload
    assert "headers" not in payload
    tool_payload = tool_view_payload(view.tools[0])
    assert set(tool_payload) == {
        "tool_name",
        "capability_id",
        "capability_version",
        "title",
        "description",
        "input_schema",
        "read_only_hint",
    }


def test_logs_do_not_contain_credentials(database, caplog):
    fake = FakeDiscover()
    client, _, _, _ = _build(database, fake)

    with caplog.at_level(logging.DEBUG):
        _create(
            client,
            auth_type="bearer",
            credential={"kind": "bearer", "token": "log-secret-token"},
        )
        fake.error = DiscoveryError("network_error", "boom")
        client.post(f"{MCP_ROUTE_PREFIX}/missing/refresh")

    assert "log-secret-token" not in caplog.text
