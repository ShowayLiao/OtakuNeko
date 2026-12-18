"""Integration tests for MCP dynamic registration service (P1: discovery injected)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from harness_adapters.business.remote_discovery import (
    DiscoveredTool,
    DiscoveryError,
    DiscoveryResult,
    McpAuthMaterial,
)
from otakuneko_backend.mcp.credentials import CredentialCipher, CredentialError, CredentialStore
from otakuneko_backend.mcp.ids import (
    canonical_tool_descriptor,
    descriptor_digest,
    mcp_capability_id,
)
from otakuneko_backend.mcp.registration_service import (
    UNSET,
    McpRegistrationError,
    McpRegistrationService,
    McpServerCandidate,
    McpServerPatch,
)
from otakuneko_backend.mcp.registration_store import RegistrationStore
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet

KEY = bytes(range(32))
NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
NOW_ISO = "2026-11-23T12:00:00+00:00"
OWNER = "user-1"
OTHER_OWNER = "user-2"


# --------------------------------------------------------------------------- fixtures


class FakeDiscover:
    """Scripted discovery callable recording every invocation."""

    def __init__(self, result: DiscoveryResult | None = None, error: Exception | None = None):
        self.result = result if result is not None else discovery()
        self.error = error
        self.calls: list[SimpleNamespace] = []
        self.gate: tuple[asyncio.Event, asyncio.Event] | None = None

    async def __call__(
        self,
        endpoint: str,
        auth: McpAuthMaterial,
        *,
        timeout_seconds: float = 10.0,
        allow_private_network: bool = False,
    ) -> DiscoveryResult:
        self.calls.append(
            SimpleNamespace(
                endpoint=endpoint,
                auth=auth,
                timeout_seconds=timeout_seconds,
                allow_private_network=allow_private_network,
            )
        )
        if self.gate is not None:
            entered, release = self.gate
            entered.set()
            await release.wait()
        if self.error is not None:
            raise self.error
        return self.result


class FakeOAuth:
    """Minimal OAuth service double exposing the refresh surface used by the service."""

    def __init__(self, payload: dict[str, object] | None = None, error: Exception | None = None):
        self.payload = payload if payload is not None else {"access_token": "oauth-token"}
        self.error = error
        self.payload_calls: list[str] = []

    async def credential_payload(self, server_id: str) -> dict[str, object]:
        self.payload_calls.append(server_id)
        if self.error is not None:
            raise self.error
        return self.payload


@pytest.fixture
def database(tmp_path):
    sqlite = SqliteDatabase(tmp_path / "business.sqlite3")
    SqliteRepositorySet(sqlite).migrate()
    return sqlite


def _service(database: SqliteDatabase, discover: FakeDiscover, *, oauth: object | None = None):
    cipher = CredentialCipher(key=KEY)
    credentials = CredentialStore(database, cipher)
    store = RegistrationStore(database, credentials=credentials)
    service = McpRegistrationService(
        store=store,
        credentials=credentials,
        discover=discover,
        clock=lambda: NOW,
        oauth=oauth,  # type: ignore[arg-type]
    )
    return service, store, credentials


def _count(database: SqliteDatabase, table: str) -> int:
    with database.transaction() as executor:
        row = executor.execute(f"SELECT COUNT(*) AS total FROM {table}").fetchone()
    assert row is not None
    return int(row["total"])


def _tool(
    name: str,
    *,
    title: str = "",
    description: str = "",
    read_only_hint: bool | None = True,
    input_schema: dict | None = None,
) -> DiscoveredTool:
    schema = input_schema if input_schema is not None else {"type": "object", "properties": {}}
    descriptor = canonical_tool_descriptor(
        name=name,
        title=title,
        description=description or f"{name} helper",
        input_schema=schema,
        read_only_hint=read_only_hint,
    )
    return DiscoveredTool(
        name=name,
        title=title,
        description=str(descriptor["description"]),
        input_schema=descriptor["input_schema"],
        read_only_hint=read_only_hint,
        descriptor=descriptor,
        descriptor_hash=descriptor_digest(descriptor),
    )


def discovery(*tools: DiscoveredTool, server_name: str = "fake-server") -> DiscoveryResult:
    return DiscoveryResult(
        server_name=server_name,
        server_version="1.2.3",
        protocol_version="2025-06-18",
        tools=tuple(tools),
    )


def _candidate(**overrides: object) -> McpServerCandidate:
    values: dict[str, object] = {
        "display_name": "Remote Media",
        "endpoint": "https://mcp.example.com/mcp",
        "auth_type": "none",
    }
    values.update(overrides)
    return McpServerCandidate(**values)  # type: ignore[arg-type]


def _patch(**overrides: object) -> McpServerPatch:
    return McpServerPatch(**overrides)  # type: ignore[arg-type]


async def _created(database: SqliteDatabase, fake: FakeDiscover, **overrides: object):
    service, store, credentials = _service(database, fake)
    view = await service.create_server(owner_id=OWNER, candidate=_candidate(**overrides))
    return service, store, credentials, view


def _bearer(token: str) -> dict[str, object]:
    return {"kind": "bearer", "token": token}


def _headers(**values: str) -> dict[str, object]:
    return {"kind": "headers", "headers": [[name, value] for name, value in values.items()]}


# --------------------------------------------------------------------------- probe


def test_probe_candidate_returns_tools_without_persisting(database):
    fake = FakeDiscover(discovery(_tool("search"), _tool("read_page")))
    service, store, _ = _service(database, fake)

    result = asyncio.run(service.probe_candidate(owner_id=OWNER, candidate=_candidate()))

    assert result.server_name == "fake-server"
    assert result.server_version == "1.2.3"
    assert result.protocol_version == "2025-06-18"
    assert [tool.tool_name for tool in result.tools] == ["search", "read_page"]
    assert all(tool.capability_version == "1.0.1" for tool in result.tools)
    assert all(tool.capability_id.startswith("mcp_") for tool in result.tools)
    assert store.list_servers() == ()
    assert store.catalog_state().revision == 0
    assert _count(database, "mcp_servers") == 0
    assert len(fake.calls) == 1
    assert fake.calls[0].endpoint == "https://mcp.example.com/mcp"
    assert fake.calls[0].auth.auth_type == "none"


def test_probe_passes_bearer_material_to_discovery(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _ = _service(database, fake)

    asyncio.run(
        service.probe_candidate(
            owner_id=OWNER,
            candidate=_candidate(auth_type="bearer", credential=_bearer("probe-token")),
        )
    )

    call = fake.calls[0]
    assert isinstance(call.auth, McpAuthMaterial)
    assert call.auth.auth_type == "bearer"
    assert call.auth.bearer_token == "probe-token"
    assert call.timeout_seconds == 10.0
    assert call.allow_private_network is False


def test_probe_rejects_oauth_in_p1(database):
    fake = FakeDiscover()
    service, _, _ = _service(database, fake)

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.probe_candidate(owner_id=OWNER, candidate=_candidate(auth_type="oauth"))
        )

    assert excinfo.value.code == "authentication_required"
    assert fake.calls == []


def test_probe_rejects_invalid_endpoint_without_discovery(database):
    fake = FakeDiscover()
    service, _, _ = _service(database, fake)

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.probe_candidate(owner_id=OWNER, candidate=_candidate(endpoint="not-a-url"))
        )

    assert excinfo.value.code == "invalid_endpoint"
    assert fake.calls == []


def test_probe_rejects_insecure_public_endpoint(database):
    fake = FakeDiscover()
    service, _, _ = _service(database, fake)

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.probe_candidate(
                owner_id=OWNER, candidate=_candidate(endpoint="http://mcp.example.com/mcp")
            )
        )

    assert excinfo.value.code == "endpoint_not_allowed"
    assert fake.calls == []


# --------------------------------------------------------------------------- create


def test_create_server_persists_available_server_and_tools(database):
    fake = FakeDiscover(discovery(_tool("search", title="Search"), _tool("read_page")))
    service, store, _, view = asyncio.run(_created(database, fake))

    server = view.server
    assert server.server_id.startswith("mcp-")
    assert len(server.server_id) == 16
    assert server.owner_id == OWNER
    assert server.display_name == "Remote Media"
    assert server.endpoint == "https://mcp.example.com/mcp"
    assert server.transport == "streamable_http"
    assert server.auth_type == "none"
    assert server.auth_status == "configured"
    assert server.enabled is True
    assert server.status == "available"
    assert server.config_revision == 1
    assert server.discovery_revision == 1
    assert server.last_error_code is None
    assert server.last_checked_at == NOW_ISO
    assert server.last_success_at == NOW_ISO
    assert server.created_at == NOW_ISO
    assert server.updated_at == NOW_ISO
    assert server.credential_ref is None
    assert view.auth_configured is True
    assert [tool.tool_name for tool in view.tools] == ["read_page", "search"]
    assert view.tools[0].capability_id == mcp_capability_id(server.server_id, "read_page")
    assert view.tools[1].capability_id == mcp_capability_id(server.server_id, "search")
    assert view.tools[1].capability_version == "1.0.1"
    assert view.tools[1].title == "Search"
    assert view.tools[1].read_only_hint is True

    assert store.catalog_state().revision == 1
    current = store.current_tools(owner_id=OWNER)
    assert [tool.tool_name for tool in current] == ["read_page", "search"]
    assert [record.display_name for record in store.list_servers()] == ["Remote Media"]


def test_create_server_encrypts_bearer_credential(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, credentials, view = asyncio.run(
        _created(database, fake, auth_type="bearer", credential=_bearer("secret-token"))
    )

    server = view.server
    assert server.auth_status == "configured"
    assert server.credential_ref is not None
    assert view.auth_configured is True
    assert fake.calls[0].auth.bearer_token == "secret-token"
    assert credentials.load(server.credential_ref) == _bearer("secret-token")

    with database.transaction() as executor:
        row = executor.execute("SELECT ciphertext FROM mcp_credentials").fetchone()
    assert row is not None
    assert "secret-token" not in str(row["ciphertext"])


def test_create_server_stores_custom_header_names_only(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, credentials, view = asyncio.run(
        _created(database, fake, auth_type="headers", headers={"X-Api-Key": "header-secret"})
    )

    server = view.server
    assert server.auth_type == "headers"
    assert server.auth_status == "configured"
    assert server.header_names == ("X-Api-Key",)
    assert view.auth_configured is True
    assert fake.calls[0].auth.auth_type == "headers"
    assert fake.calls[0].auth.headers == (("X-Api-Key", "header-secret"),)
    assert server.credential_ref is not None
    assert credentials.load(server.credential_ref) == _headers(**{"X-Api-Key": "header-secret"})

    with database.transaction() as executor:
        row = executor.execute("SELECT ciphertext FROM mcp_credentials").fetchone()
    assert row is not None
    assert "header-secret" not in str(row["ciphertext"])


def test_create_server_without_tools_succeeds(database):
    fake = FakeDiscover(discovery())
    service, store, _, view = asyncio.run(_created(database, fake))

    assert view.server.status == "available"
    assert view.tools == ()
    assert store.current_tools(owner_id=OWNER) == ()
    assert store.catalog_state().revision == 0


def test_create_server_disabled_stays_out_of_catalog(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, _, view = asyncio.run(_created(database, fake, enabled=False))

    assert view.server.enabled is False
    assert view.server.status == "disabled"
    assert view.tools[0].tool_name == "search"
    assert store.current_tools(owner_id=OWNER) == ()
    assert store.current_tools_for_server(view.server.server_id)[0].tool_name == "search"
    assert store.catalog_state().revision == 0


def test_create_discovery_failure_leaves_no_rows(database):
    fake = FakeDiscover(error=DiscoveryError("network_error", "upstream unreachable"))
    service, _, _ = _service(database, fake)

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.create_server(owner_id=OWNER, candidate=_candidate()))

    assert excinfo.value.code == "network_error"
    assert _count(database, "mcp_servers") == 0
    assert _count(database, "mcp_credentials") == 0
    assert _count(database, "mcp_server_tools") == 0


@pytest.mark.parametrize("code", ["timeout", "authentication_required", "protocol_error"])
def test_create_maps_discovery_errors(database, code):
    fake = FakeDiscover(error=DiscoveryError(code, "boom"))
    service, _, _ = _service(database, fake)

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.create_server(owner_id=OWNER, candidate=_candidate()))

    assert excinfo.value.code == code
    assert _count(database, "mcp_servers") == 0


def test_create_unexpected_discovery_exception_is_internal_error(database):
    fake = FakeDiscover(error=RuntimeError("kaboom"))
    service, _, _ = _service(database, fake)

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.create_server(owner_id=OWNER, candidate=_candidate()))

    assert excinfo.value.code == "internal_error"
    assert _count(database, "mcp_servers") == 0


def test_create_rejects_oauth_without_persisting(database):
    fake = FakeDiscover()
    service, _, _ = _service(database, fake)

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.create_server(owner_id=OWNER, candidate=_candidate(auth_type="oauth")))

    assert excinfo.value.code == "authentication_required"
    assert fake.calls == []
    assert _count(database, "mcp_servers") == 0


def test_create_rejects_forbidden_header(database):
    fake = FakeDiscover()
    service, _, _ = _service(database, fake)

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.create_server(
                owner_id=OWNER,
                candidate=_candidate(auth_type="headers", headers={"Host": "evil"}),
            )
        )

    assert excinfo.value.code == "invalid_headers"
    assert fake.calls == []


def test_create_requires_bearer_credential(database):
    fake = FakeDiscover()
    service, _, _ = _service(database, fake)

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.create_server(owner_id=OWNER, candidate=_candidate(auth_type="bearer")))

    assert excinfo.value.code == "invalid_credential"
    assert fake.calls == []


def test_create_rejects_credentials_for_none_auth(database):
    fake = FakeDiscover()
    service, _, _ = _service(database, fake)

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.create_server(
                owner_id=OWNER, candidate=_candidate(credential=_bearer("unused"))
            )
        )

    assert excinfo.value.code == "invalid_credential"
    assert fake.calls == []


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"display_name": ""}, "invalid_request"),
        ({"display_name": "x" * 121}, "invalid_request"),
        ({"timeout_seconds": 0}, "invalid_request"),
        ({"timeout_seconds": 121}, "invalid_request"),
        ({"transport": "sse"}, "invalid_request"),
        ({"auth_type": "basic"}, "invalid_request"),
    ],
)
def test_create_validates_candidate(database, overrides, code):
    fake = FakeDiscover()
    service, _, _ = _service(database, fake)

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.create_server(owner_id=OWNER, candidate=_candidate(**overrides)))

    assert excinfo.value.code == code
    assert fake.calls == []


# --------------------------------------------------------------------------- read/owner


def test_list_and_get_are_owner_scoped(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _, view = asyncio.run(_created(database, fake))
    server_id = view.server.server_id

    listed = asyncio.run(service.list_servers(owner_id=OWNER))
    assert [item.server.server_id for item in listed] == [server_id]
    assert asyncio.run(service.list_servers(owner_id=OTHER_OWNER)) == ()

    fetched = asyncio.run(service.get_server(owner_id=OWNER, server_id=server_id))
    assert fetched.server.server_id == server_id

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.get_server(owner_id=OTHER_OWNER, server_id=server_id))
    assert excinfo.value.code == "not_found"

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.get_server(owner_id=OWNER, server_id="mcp-missing"))
    assert excinfo.value.code == "not_found"


def test_tools_for_server_is_owner_scoped(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _, view = asyncio.run(_created(database, fake))
    server_id = view.server.server_id

    tools = asyncio.run(service.tools_for_server(owner_id=OWNER, server_id=server_id))
    assert [tool.tool_name for tool in tools] == ["search"]

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.tools_for_server(owner_id=OTHER_OWNER, server_id=server_id))
    assert excinfo.value.code == "not_found"


# --------------------------------------------------------------------------- update


def test_update_display_name_does_not_reprobe(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, _, view = asyncio.run(_created(database, fake))
    fake.calls.clear()

    updated = asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(display_name="Renamed"),
        )
    )

    assert updated.server.display_name == "Renamed"
    assert updated.server.config_revision == 2
    assert updated.server.status == "available"
    assert fake.calls == []
    assert [tool.tool_name for tool in updated.tools] == ["search"]


def test_update_timeout_does_not_reprobe(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _, view = asyncio.run(_created(database, fake))
    fake.calls.clear()

    updated = asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(timeout_seconds=30.0),
        )
    )

    assert updated.server.timeout_seconds == 30.0
    assert updated.server.config_revision == 2
    assert fake.calls == []


def test_update_endpoint_reprobes_and_applies_new_tools(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, _, view = asyncio.run(_created(database, fake))
    fake.calls.clear()
    fake.result = discovery(_tool("search"), _tool("listen"))

    updated = asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(endpoint="https://mcp.example.org/mcp"),
        )
    )

    assert len(fake.calls) == 1
    assert fake.calls[0].endpoint == "https://mcp.example.org/mcp"
    assert updated.server.endpoint == "https://mcp.example.org/mcp"
    assert updated.server.config_revision == 2
    assert updated.server.discovery_revision == 2
    assert updated.server.status == "available"
    assert [tool.tool_name for tool in updated.tools] == ["listen", "search"]
    assert store.catalog_state().revision == 2


def test_update_switches_auth_to_bearer_and_stores_credential(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, credentials, view = asyncio.run(_created(database, fake))
    fake.calls.clear()
    fake.result = discovery(_tool("search"))

    updated = asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(auth_type="bearer", credential=_bearer("switch-token")),
        )
    )

    assert len(fake.calls) == 1
    assert fake.calls[0].auth.auth_type == "bearer"
    assert fake.calls[0].auth.bearer_token == "switch-token"
    assert updated.server.auth_type == "bearer"
    assert updated.server.auth_status == "configured"
    assert updated.server.credential_ref is not None
    assert updated.auth_configured is True
    assert credentials.load(updated.server.credential_ref) == _bearer("switch-token")
    assert store.catalog_state().revision == 1


def test_update_rotates_bearer_credential(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, credentials, view = asyncio.run(
        _created(database, fake, auth_type="bearer", credential=_bearer("token-1"))
    )
    fake.calls.clear()
    fake.result = discovery(_tool("search"))

    updated = asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(credential=_bearer("token-2")),
        )
    )

    assert fake.calls[0].auth.bearer_token == "token-2"
    assert updated.server.config_revision == 2
    assert updated.server.credential_ref is not None
    assert credentials.load(updated.server.credential_ref) == _bearer("token-2")


def test_update_clears_credential_when_switching_to_none(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, credentials, view = asyncio.run(
        _created(database, fake, auth_type="bearer", credential=_bearer("token-1"))
    )
    old_ref = view.server.credential_ref
    assert old_ref is not None
    fake.calls.clear()
    fake.result = discovery(_tool("search"))

    updated = asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(auth_type="none", credential=None),
        )
    )

    assert updated.server.auth_type == "none"
    assert updated.server.credential_ref is None
    assert updated.server.auth_status == "configured"
    assert updated.auth_configured is True
    assert fake.calls[0].auth.auth_type == "none"
    assert _count(database, "mcp_credentials") == 0
    with pytest.raises(CredentialError):
        credentials.load(old_ref)


def test_update_custom_headers_rotates_and_narrows_names(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, credentials, view = asyncio.run(
        _created(database, fake, auth_type="headers", headers={"X-Old": "old-secret"})
    )
    fake.calls.clear()
    fake.result = discovery(_tool("search"))

    updated = asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(headers={"X-New": "new-secret"}),
        )
    )

    assert fake.calls[0].auth.headers == (("X-New", "new-secret"),)
    assert updated.server.header_names == ("X-New",)
    assert updated.server.credential_ref is not None
    assert credentials.load(updated.server.credential_ref) == _headers(**{"X-New": "new-secret"})


def test_update_keeps_stored_credential_when_only_endpoint_changes(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, creds, view = asyncio.run(
        _created(database, fake, auth_type="bearer", credential=_bearer("kept-token"))
    )
    fake.calls.clear()
    fake.result = discovery(_tool("search"))

    asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(endpoint="https://mcp.example.org/mcp", credential=UNSET),
        )
    )

    assert fake.calls[0].auth.bearer_token == "kept-token"


def test_update_stale_config_revision_rejected_without_probe(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _, view = asyncio.run(_created(database, fake))
    fake.calls.clear()

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.update_server(
                owner_id=OWNER,
                server_id=view.server.server_id,
                patch=_patch(display_name="Renamed", expected_config_revision=99),
            )
        )

    assert excinfo.value.code == "stale_config_revision"
    assert fake.calls == []


def test_update_reprobe_failure_keeps_configuration(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, _, view = asyncio.run(_created(database, fake))
    fake.calls.clear()
    fake.error = DiscoveryError("network_error", "boom")

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.update_server(
                owner_id=OWNER,
                server_id=view.server.server_id,
                patch=_patch(endpoint="https://mcp.example.org/mcp"),
            )
        )

    assert excinfo.value.code == "network_error"
    record = store.get_server(view.server.server_id)
    assert record is not None
    assert record.endpoint == "https://mcp.example.com/mcp"
    assert record.config_revision == 1
    assert record.status == "available"
    assert [tool.tool_name for tool in store.current_tools_for_server(record.server_id)] == [
        "search"
    ]


def test_update_disables_without_probe_and_enables_with_probe(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, _, view = asyncio.run(_created(database, fake))
    fake.calls.clear()

    disabled = asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(enabled=False),
        )
    )
    assert disabled.server.enabled is False
    assert disabled.server.status == "disabled"
    assert fake.calls == []
    assert store.current_tools(owner_id=OWNER) == ()
    assert store.catalog_state().revision == 2

    fake.result = discovery(_tool("search"))
    enabled = asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(enabled=True),
        )
    )
    assert len(fake.calls) == 1
    assert enabled.server.enabled is True
    assert enabled.server.status == "available"
    assert enabled.server.config_revision == 3
    assert store.catalog_state().revision == 3


def test_update_rejects_oauth_auth_type(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _, view = asyncio.run(_created(database, fake))
    fake.calls.clear()

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.update_server(
                owner_id=OWNER,
                server_id=view.server.server_id,
                patch=_patch(auth_type="oauth"),
            )
        )

    assert excinfo.value.code == "authentication_required"
    assert fake.calls == []


async def _created_oauth(database: SqliteDatabase, fake: FakeDiscover, oauth: FakeOAuth):
    service, store, credentials = _service(database, fake, oauth=oauth)
    view = await service.create_server(owner_id=OWNER, candidate=_candidate(auth_type="oauth"))
    return service, store, credentials, view


def test_update_oauth_metadata_saves_display_name_and_timeout(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _, view = asyncio.run(_created_oauth(database, fake, FakeOAuth()))
    fake.calls.clear()

    updated = asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(display_name="OAuth Renamed", timeout_seconds=45.0),
        )
    )

    assert updated.server.display_name == "OAuth Renamed"
    assert updated.server.timeout_seconds == 45.0
    assert updated.server.auth_type == "oauth"
    assert updated.server.config_revision == 2
    assert updated.server.status == "reauth_required"
    assert fake.calls == []


def test_update_oauth_metadata_rejects_endpoint_and_credential_edits(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _, view = asyncio.run(_created_oauth(database, fake, FakeOAuth()))
    server_id = view.server.server_id
    fake.calls.clear()

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.update_server(
                owner_id=OWNER,
                server_id=server_id,
                patch=_patch(endpoint="https://mcp.example.org/mcp"),
            )
        )
    assert excinfo.value.code == "authentication_required"

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.update_server(
                owner_id=OWNER,
                server_id=server_id,
                patch=_patch(credential=_bearer("new-token")),
            )
        )
    assert excinfo.value.code == "authentication_required"

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.update_server(
                owner_id=OWNER,
                server_id=server_id,
                patch=_patch(auth_type="bearer", credential=_bearer("new-token")),
            )
        )
    assert excinfo.value.code == "invalid_request"
    assert fake.calls == []


def test_update_oauth_disable_and_reenable_refreshes_with_stored_token(database):
    fake = FakeDiscover(discovery(_tool("search")))
    oauth = FakeOAuth({"access_token": "stored-oauth-token"})
    service, store, _, view = asyncio.run(_created_oauth(database, fake, oauth))
    server_id = view.server.server_id
    store.set_oauth_credential(
        server_id,
        credential_ref="mcpoauthcred_test",
        auth_status="authorized",
        status="available",
    )
    fake.calls.clear()
    fake.result = discovery(_tool("search"), _tool("listen"))

    disabled = asyncio.run(
        service.update_server(owner_id=OWNER, server_id=server_id, patch=_patch(enabled=False))
    )
    assert disabled.server.enabled is False
    assert disabled.server.status == "disabled"
    assert fake.calls == []

    enabled = asyncio.run(
        service.update_server(owner_id=OWNER, server_id=server_id, patch=_patch(enabled=True))
    )
    assert oauth.payload_calls == [server_id]
    assert len(fake.calls) == 1
    assert fake.calls[0].auth.auth_type == "bearer"
    assert fake.calls[0].auth.bearer_token == "stored-oauth-token"
    assert enabled.server.enabled is True
    assert enabled.server.status == "available"
    assert [tool.tool_name for tool in enabled.tools] == ["listen", "search"]


def test_refresh_discards_result_when_configuration_changes_mid_probe(database):
    async def scenario():
        fake = FakeDiscover(discovery(_tool("search")))
        service, store, _, view = await _created(database, fake)
        server_id = view.server.server_id
        fake.calls.clear()
        fake.result = discovery(_tool("search"), _tool("listen"))
        entered = asyncio.Event()
        release = asyncio.Event()
        fake.gate = (entered, release)

        refresh = asyncio.create_task(service.refresh_server(owner_id=OWNER, server_id=server_id))
        await asyncio.wait_for(entered.wait(), timeout=5.0)
        renamed = await service.update_server(
            owner_id=OWNER,
            server_id=server_id,
            patch=_patch(display_name="Renamed During Refresh"),
        )
        assert renamed.server.config_revision == 2

        release.set()
        refreshed = await asyncio.wait_for(refresh, timeout=5.0)
        return store, refreshed

    store, refreshed = asyncio.run(scenario())

    assert refreshed.server.display_name == "Renamed During Refresh"
    assert refreshed.server.config_revision == 2
    assert refreshed.server.discovery_revision == 1
    assert refreshed.server.status == "available"
    assert [tool.tool_name for tool in refreshed.tools] == ["search"]
    assert store.catalog_state().revision == 1


def test_update_server_not_found_for_other_owner(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _, view = asyncio.run(_created(database, fake))

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(
            service.update_server(
                owner_id=OTHER_OWNER,
                server_id=view.server.server_id,
                patch=_patch(display_name="Nope"),
            )
        )

    assert excinfo.value.code == "not_found"


# --------------------------------------------------------------------------- refresh


def test_refresh_success_updates_tools_and_revision(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, _, view = asyncio.run(_created(database, fake))
    fake.calls.clear()
    fake.result = discovery(_tool("search"), _tool("listen"))

    refreshed = asyncio.run(service.refresh_server(owner_id=OWNER, server_id=view.server.server_id))

    assert len(fake.calls) == 1
    assert fake.calls[0].endpoint == "https://mcp.example.com/mcp"
    assert refreshed.server.status == "available"
    assert refreshed.server.config_revision == 1
    assert refreshed.server.discovery_revision == 2
    assert refreshed.server.last_error_code is None
    assert [tool.tool_name for tool in refreshed.tools] == ["listen", "search"]
    assert store.catalog_state().revision == 2


def test_refresh_success_reuses_revisions_for_unchanged_descriptors(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, _, view = asyncio.run(_created(database, fake))
    fake.calls.clear()

    asyncio.run(service.refresh_server(owner_id=OWNER, server_id=view.server.server_id))

    tools = store.current_tools_for_server(view.server.server_id)
    assert [tool.revision for tool in tools] == [1]
    assert store.catalog_state().revision == 1


def test_refresh_uses_stored_bearer_credential(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _, view = asyncio.run(
        _created(database, fake, auth_type="bearer", credential=_bearer("refresh-token"))
    )
    fake.calls.clear()

    asyncio.run(service.refresh_server(owner_id=OWNER, server_id=view.server.server_id))

    assert fake.calls[0].auth.bearer_token == "refresh-token"


def test_refresh_without_credential_reports_credential_unavailable(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, credentials, view = asyncio.run(
        _created(database, fake, auth_type="bearer", credential=_bearer("refresh-token"))
    )
    ref = view.server.credential_ref
    assert ref is not None
    credentials.delete(ref)
    fake.calls.clear()

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.refresh_server(owner_id=OWNER, server_id=view.server.server_id))

    assert excinfo.value.code == "credential_unavailable"
    assert fake.calls == []


def test_refresh_failure_marks_degraded_and_keeps_tools(database):
    fake = FakeDiscover(discovery(_tool("search"), _tool("listen")))
    service, store, _, view = asyncio.run(_created(database, fake))
    fake.calls.clear()
    fake.error = DiscoveryError("network_error", "upstream unreachable")

    refreshed = asyncio.run(service.refresh_server(owner_id=OWNER, server_id=view.server.server_id))

    assert refreshed.server.status == "degraded"
    assert refreshed.server.last_error_code == "network_error"
    assert refreshed.server.last_checked_at == NOW_ISO
    assert [tool.tool_name for tool in refreshed.tools] == ["listen", "search"]
    assert store.current_tools(owner_id=OWNER) == ()
    assert store.current_tools_for_server(view.server.server_id) != ()
    assert store.catalog_state().revision == 2


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (DiscoveryError("authentication_required", "denied"), "reauth_required"),
        (DiscoveryError("schema_invalid", "bad schema"), "error"),
        (DiscoveryError("too_many_tools", "too many"), "error"),
        (DiscoveryError("response_too_large", "huge"), "error"),
        (DiscoveryError("protocol_error", "bad protocol"), "degraded"),
        (DiscoveryError("timeout", "slow"), "degraded"),
    ],
)
def test_refresh_failure_maps_status(database, error, status):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, _, view = asyncio.run(_created(database, fake))
    fake.error = error

    refreshed = asyncio.run(service.refresh_server(owner_id=OWNER, server_id=view.server.server_id))

    assert refreshed.server.status == status
    assert refreshed.server.last_error_code == error.code
    if status == "reauth_required":
        assert refreshed.server.auth_status == "reauth_required"
    assert store.current_tools(owner_id=OWNER) == ()


def test_refresh_recovers_after_failure(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, _, view = asyncio.run(_created(database, fake))
    fake.error = DiscoveryError("network_error", "boom")
    asyncio.run(service.refresh_server(owner_id=OWNER, server_id=view.server.server_id))
    assert store.current_tools(owner_id=OWNER) == ()

    fake.error = None
    fake.result = discovery(_tool("search"), _tool("listen"))
    recovered = asyncio.run(service.refresh_server(owner_id=OWNER, server_id=view.server.server_id))

    assert recovered.server.status == "available"
    assert recovered.server.last_error_code is None
    assert [tool.tool_name for tool in recovered.tools] == ["listen", "search"]
    assert len(store.current_tools(owner_id=OWNER)) == 2
    assert store.catalog_state().revision == 3


def test_refresh_disabled_server_keeps_disabled_status(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, _, view = asyncio.run(_created(database, fake))
    asyncio.run(
        service.update_server(
            owner_id=OWNER,
            server_id=view.server.server_id,
            patch=_patch(enabled=False),
        )
    )
    fake.calls.clear()
    fake.result = discovery(_tool("search"), _tool("listen"))

    refreshed = asyncio.run(service.refresh_server(owner_id=OWNER, server_id=view.server.server_id))

    assert len(fake.calls) == 1
    assert refreshed.server.enabled is False
    assert refreshed.server.status == "disabled"
    assert [tool.tool_name for tool in refreshed.tools] == ["search"]
    assert store.current_tools(owner_id=OWNER) == ()


def test_refresh_owner_scope(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _, view = asyncio.run(_created(database, fake))

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.refresh_server(owner_id=OTHER_OWNER, server_id=view.server.server_id))

    assert excinfo.value.code == "not_found"


# --------------------------------------------------------------------------- delete


def test_delete_server_removes_rows_and_updates_catalog(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, store, _, view = asyncio.run(
        _created(database, fake, auth_type="bearer", credential=_bearer("deleted-token"))
    )
    server_id = view.server.server_id
    assert store.catalog_state().revision == 1

    asyncio.run(service.delete_server(owner_id=OWNER, server_id=server_id))

    assert store.get_server(server_id) is None
    assert _count(database, "mcp_servers") == 0
    assert _count(database, "mcp_server_tools") == 0
    assert _count(database, "mcp_credentials") == 0
    assert store.current_tools(owner_id=OWNER) == ()
    assert store.catalog_state().revision == 2
    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.delete_server(owner_id=OWNER, server_id=server_id))
    assert excinfo.value.code == "not_found"


def test_delete_server_owner_scope(database):
    fake = FakeDiscover(discovery(_tool("search")))
    service, _, _, view = asyncio.run(_created(database, fake))

    with pytest.raises(McpRegistrationError) as excinfo:
        asyncio.run(service.delete_server(owner_id=OTHER_OWNER, server_id=view.server.server_id))

    assert excinfo.value.code == "not_found"
    assert _count(database, "mcp_servers") == 1
