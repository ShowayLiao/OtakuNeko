from __future__ import annotations

from dataclasses import replace

import pytest

from otakuneko_backend.mcp.credentials import (
    CREDENTIAL_KEY_BYTES,
    CredentialCipher,
    CredentialStore,
)
from otakuneko_backend.mcp.ids import (
    EMPTY_CATALOG_DESCRIPTOR_SET_HASH,
    canonical_tool_descriptor,
    catalog_descriptor_set_hash,
    descriptor_digest,
    mcp_capability_id,
)
from otakuneko_backend.mcp.registration_store import (
    CatalogChange,
    McpServerRecord,
    McpToolRecord,
    RegistrationStore,
    StaleConfigRevisionError,
)
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet

KEY = bytes(range(CREDENTIAL_KEY_BYTES))
TS = "2026-11-23T00:00:00+00:00"
TS_LATER = "2026-11-23T01:00:00+00:00"
BEARER = {"kind": "bearer", "token": "secret-bearer-token"}
HEADERS = {"kind": "headers", "headers": [["X-Api-Key", "secret-header-value"]]}
OWNER = "owner-1"
OTHER_OWNER = "owner-2"


def _database(tmp_path) -> SqliteDatabase:
    repositories = SqliteRepositorySet(SqliteDatabase(tmp_path / "business.sqlite3"))
    repositories.migrate()
    return repositories.database


def _store(database: SqliteDatabase) -> tuple[CredentialStore, RegistrationStore]:
    credentials = CredentialStore(database, CredentialCipher(key=KEY))
    store = RegistrationStore(database, credentials=credentials)
    return credentials, store


def _server(
    *,
    server_id: str = "srv-1",
    owner_id: str = OWNER,
    enabled: bool = True,
    status: str = "available",
    auth_type: str = "none",
    header_names: tuple[str, ...] = (),
    credential_ref: str | None = None,
    timeout_seconds: float = 10.0,
    config_revision: int = 1,
    discovery_revision: int = 0,
) -> McpServerRecord:
    return McpServerRecord(
        server_id=server_id,
        owner_id=owner_id,
        display_name=f"Server {server_id}",
        endpoint=f"https://{server_id}.example.com/mcp",
        transport="streamable_http",
        auth_type=auth_type,
        credential_ref=credential_ref,
        header_names=header_names,
        auth_status="not_configured",
        enabled=enabled,
        status=status,
        timeout_seconds=timeout_seconds,
        config_revision=config_revision,
        discovery_revision=discovery_revision,
        last_error_code=None,
        last_checked_at=TS,
        last_success_at=TS,
        created_at=TS,
        updated_at=TS,
    )


def _tool(
    server_id: str,
    tool_name: str,
    *,
    revision: int = 1,
    title: str | None = None,
    description: str | None = None,
    input_schema: dict | None = None,
    read_only_hint: bool | None = True,
    discovered_at: str = TS,
) -> McpToolRecord:
    description = description or f"{tool_name} tool"
    input_schema = input_schema or {"type": "object", "properties": {}}
    descriptor = canonical_tool_descriptor(
        name=tool_name,
        title=title,
        description=description,
        input_schema=input_schema,
        read_only_hint=read_only_hint,
    )
    capability_id = mcp_capability_id(server_id, tool_name)
    return McpToolRecord(
        server_id=server_id,
        tool_name=tool_name,
        revision=revision,
        capability_id=capability_id,
        capability_version=f"1.0.{revision}",
        descriptor_hash=descriptor_digest(descriptor),
        title=title,
        description=description,
        input_schema=input_schema,
        read_only_hint=read_only_hint,
        descriptor=descriptor,
        discovered_at=discovered_at,
        is_current=True,
    )


def _expected_hash(tools: list[McpToolRecord]) -> str:
    entries = sorted(
        (tool.capability_id, tool.capability_version, tool.descriptor_hash) for tool in tools
    )
    return catalog_descriptor_set_hash(entries)


def _create_available_server(
    store: RegistrationStore, *, server_id: str = "srv-1", owner_id: str = OWNER
) -> tuple[McpServerRecord, list[McpToolRecord]]:
    tools = [_tool(server_id, "search"), _tool(server_id, "read")]
    record = store.create_server(
        _server(server_id=server_id, owner_id=owner_id),
        tools=tools,
        credential=None,
        credential_payload=None,
    )
    return record, tools


def test_migrations_apply_and_empty_catalog_state(tmp_path) -> None:
    database = _database(tmp_path)
    _, store = _store(database)
    with database.transaction() as executor:
        tables = {
            str(row["name"])
            for row in executor.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    assert {
        "mcp_servers",
        "mcp_credentials",
        "mcp_server_tools",
        "mcp_catalog_state",
        "mcp_run_tool_snapshots",
    } <= tables
    assert store.catalog_state() == CatalogChange(0, EMPTY_CATALOG_DESCRIPTOR_SET_HASH)
    assert store.list_servers() == ()
    assert store.current_tools() == ()


def test_create_server_persists_encrypted_credential(tmp_path) -> None:
    database = _database(tmp_path)
    credentials, store = _store(database)
    tool = _tool("srv-1", "search")
    record = store.create_server(
        _server(auth_type="bearer", header_names=()),
        tools=[tool],
        credential_payload=BEARER,
    )
    assert record.credential_ref is not None
    assert record.credential_ref.startswith("mcpcred_")
    assert record.config_revision == 1
    stored = store.get_server("srv-1")
    assert stored is not None
    assert stored.credential_ref == record.credential_ref
    assert credentials.load(record.credential_ref) == BEARER
    with database.transaction() as executor:
        ciphertext = executor.execute(
            "SELECT ciphertext FROM mcp_credentials WHERE credential_id = ?",
            (record.credential_ref,),
        ).fetchone()["ciphertext"]
    assert "secret-bearer-token" not in str(ciphertext)
    assert store.current_tools(owner_id=OWNER)[0].tool_name == "search"
    assert store.catalog_state() == CatalogChange(1, _expected_hash([tool]))


def test_create_server_rejects_credential_ref_without_payload(tmp_path) -> None:
    _, store = _store(_database(tmp_path))
    with pytest.raises(ValueError):
        store.create_server(_server(credential_ref="mcpcred_x"))


def test_create_server_is_atomic_on_tool_failure(tmp_path) -> None:
    database = _database(tmp_path)
    _, store = _store(database)
    duplicate = [_tool("srv-1", "search"), _tool("srv-1", "search")]
    with pytest.raises(ValueError):
        store.create_server(_server(), tools=duplicate)
    assert store.get_server("srv-1") is None
    assert store.catalog_state().revision == 0


def test_list_and_get_servers_are_owner_scoped(tmp_path) -> None:
    _, store = _store(_database(tmp_path))
    _create_available_server(store, server_id="srv-1", owner_id=OWNER)
    _create_available_server(store, server_id="srv-2", owner_id=OTHER_OWNER)
    assert {record.server_id for record in store.list_servers()} == {"srv-1", "srv-2"}
    assert [record.server_id for record in store.list_servers(owner_id=OWNER)] == ["srv-1"]
    assert [record.server_id for record in store.list_servers(owner_id=OTHER_OWNER)] == ["srv-2"]
    assert {tool.server_id for tool in store.current_tools(owner_id=OWNER)} == {"srv-1"}


def test_update_server_bumps_config_revision(tmp_path) -> None:
    _, store = _store(_database(tmp_path))
    _create_available_server(store)
    updated = store.update_server(
        "srv-1", fields={"display_name": "Renamed"}, expected_config_revision=1
    )
    assert updated.display_name == "Renamed"
    assert updated.config_revision == 2
    assert store.get_server("srv-1").display_name == "Renamed"
    with pytest.raises(StaleConfigRevisionError) as error:
        store.update_server("srv-1", fields={"display_name": "Again"}, expected_config_revision=1)
    assert error.value.code == "stale_config_revision"
    assert store.get_server("srv-1").display_name == "Renamed"


def test_update_server_rejects_unknown_columns(tmp_path) -> None:
    _, store = _store(_database(tmp_path))
    _create_available_server(store)
    with pytest.raises(ValueError):
        store.update_server("srv-1", fields={"owner_id": OTHER_OWNER})
    with pytest.raises(KeyError):
        store.update_server("missing", fields={"display_name": "x"})


def test_update_config_with_tools_replaces_tools_and_catalog(tmp_path) -> None:
    database = _database(tmp_path)
    credentials, store = _store(database)
    old_tools = [_tool("srv-1", "search"), _tool("srv-1", "read")]
    store.create_server(
        _server(auth_type="bearer"),
        tools=old_tools,
        credential_payload=BEARER,
    )
    assert store.catalog_state().revision == 1

    new_tools = [_tool("srv-1", "search"), _tool("srv-1", "read", description="v2")]
    record, catalog = store.update_config_with_tools(
        "srv-1",
        fields={"auth_status": "configured", "status": "available"},
        tools=new_tools,
        credential_action="replace",
        credential_payload={"kind": "bearer", "token": "rotated-token"},
        expected_config_revision=1,
    )
    assert record.config_revision == 2
    assert record.discovery_revision == 1
    assert catalog.revision == 2
    assert catalog.descriptor_set_hash == _expected_hash(
        [
            new_tools[0],
            replace(new_tools[1], capability_version="1.0.2"),
        ]
    )
    current = store.current_tools_for_server("srv-1")
    assert {tool.tool_name for tool in current} == {"search", "read"}
    read_current = next(tool for tool in current if tool.tool_name == "read")
    assert read_current.revision == 2
    assert store.tool_at_revision(read_current.capability_id, 1) is not None
    assert credentials.load(record.credential_ref) == {
        "kind": "bearer",
        "token": "rotated-token",
    }


def test_update_config_with_tools_clear_removes_credential(tmp_path) -> None:
    database = _database(tmp_path)
    credentials, store = _store(database)
    created = store.create_server(
        _server(auth_type="headers"),
        tools=[_tool("srv-1", "search")],
        credential_payload=HEADERS,
    )
    assert created.credential_ref is not None
    record, _ = store.update_config_with_tools(
        "srv-1",
        fields={"auth_type": "none", "auth_status": "configured"},
        tools=[_tool("srv-1", "search")],
        credential_action="clear",
        expected_config_revision=1,
    )
    assert record.credential_ref is None
    with database.transaction() as executor:
        count = executor.execute("SELECT COUNT(*) AS total FROM mcp_credentials").fetchone()[
            "total"
        ]
    assert int(count) == 0


def test_update_config_with_tools_rolls_back_on_stale_revision(tmp_path) -> None:
    database = _database(tmp_path)
    credentials, store = _store(database)
    created = store.create_server(
        _server(auth_type="bearer"),
        tools=[_tool("srv-1", "search")],
        credential_payload=BEARER,
    )
    original_ref = created.credential_ref
    with pytest.raises(StaleConfigRevisionError):
        store.update_config_with_tools(
            "srv-1",
            fields={"status": "available"},
            tools=[_tool("srv-1", "other")],
            credential_action="replace",
            credential_payload={"kind": "bearer", "token": "should-not-persist"},
            expected_config_revision=99,
        )
    stored = store.get_server("srv-1")
    assert stored is not None
    assert stored.credential_ref == original_ref
    assert stored.config_revision == 1
    assert [tool.tool_name for tool in store.current_tools_for_server("srv-1")] == ["search"]
    assert credentials.load(original_ref) == BEARER
    with database.transaction() as executor:
        count = executor.execute("SELECT COUNT(*) AS total FROM mcp_credentials").fetchone()[
            "total"
        ]
    assert int(count) == 1


def test_catalog_revision_tracks_effective_tool_set(tmp_path) -> None:
    _, store = _store(_database(tmp_path))
    _create_available_server(store, server_id="srv-1")
    first = store.catalog_state()
    assert first.revision == 1
    disabled = store.create_server(
        _server(server_id="srv-2", enabled=False, status="disabled"),
        tools=[_tool("srv-2", "search")],
    )
    assert disabled.server_id == "srv-2"
    assert store.catalog_state() == first
    change = store.set_health("srv-1", status="degraded", error_code="network_error")
    assert change is not None
    assert change.revision == 2
    assert change.descriptor_set_hash == EMPTY_CATALOG_DESCRIPTOR_SET_HASH
    assert store.current_tools() == ()
    assert len(store.current_tools_for_server("srv-1")) == 2
    recovered = store.set_health("srv-1", status="available", error_code=None, success_at=TS_LATER)
    assert recovered is not None
    assert recovered.revision == 3
    assert recovered.descriptor_set_hash == first.descriptor_set_hash
    assert store.set_health("srv-1", status="available", error_code=None) is None


def test_disabled_server_tools_leave_catalog(tmp_path) -> None:
    _, store = _store(_database(tmp_path))
    _create_available_server(store)
    assert store.catalog_state().revision == 1
    store.update_server("srv-1", fields={"enabled": False, "status": "disabled"})
    state = store.catalog_state()
    assert state.descriptor_set_hash == EMPTY_CATALOG_DESCRIPTOR_SET_HASH
    assert state.revision == 2
    assert store.current_tools() == ()


def test_replace_discovery_reuses_identical_descriptor_revision(tmp_path) -> None:
    _, store = _store(_database(tmp_path))
    store.create_server(_server(), tools=[_tool("srv-1", "search")])
    before = store.current_tools_for_server("srv-1")[0]
    change, current = store.replace_discovery(
        "srv-1",
        tools=[_tool("srv-1", "search")],
        status="available",
        auth_status="configured",
    )
    assert change is None
    assert len(current) == 1
    assert current[0].revision == before.revision == 1
    assert current[0].descriptor_hash == before.descriptor_hash


def test_replace_discovery_adds_history_and_drops_missing_tools(tmp_path) -> None:
    _, store = _store(_database(tmp_path))
    store.create_server(_server(), tools=[_tool("srv-1", "search"), _tool("srv-1", "read")])
    search_id = mcp_capability_id("srv-1", "search")
    read_id = mcp_capability_id("srv-1", "read")
    change, current = store.replace_discovery(
        "srv-1",
        tools=[
            _tool("srv-1", "search", description="search v2"),
            _tool("srv-1", "write"),
        ],
        status="available",
        auth_status="configured",
    )
    assert change is not None
    assert change.revision == 2
    names = {tool.tool_name for tool in current}
    assert names == {"search", "write"}
    assert next(tool for tool in current if tool.tool_name == "search").revision == 2
    assert store.tool_at_revision(search_id, 1) is not None
    assert store.tool_at_revision(search_id, 2) is not None
    assert store.tool_current(search_id).revision == 2
    assert store.tool_current(read_id) is None
    assert store.tool_at_revision(read_id, 1) is not None
    with pytest.raises(KeyError):
        store.replace_discovery("missing", tools=[])


def test_replace_discovery_failure_keeps_tools_but_hides_catalog(tmp_path) -> None:
    _, store = _store(_database(tmp_path))
    store.create_server(_server(), tools=[_tool("srv-1", "search")])
    before_tools = store.current_tools_for_server("srv-1")
    change, current = store.replace_discovery(
        "srv-1",
        tools=[],
        status="degraded",
        error_code="network_error",
    )
    assert change is not None
    assert change.descriptor_set_hash == EMPTY_CATALOG_DESCRIPTOR_SET_HASH
    assert [tool.tool_name for tool in current] == ["search"]
    assert [tool.tool_name for tool in store.current_tools_for_server("srv-1")] == ["search"]
    assert store.current_tools() == ()
    record = store.get_server("srv-1")
    assert record.status == "degraded"
    assert record.last_error_code == "network_error"
    assert record.last_success_at == TS
    assert len(before_tools) == 1


def test_replace_discovery_clears_error_on_success(tmp_path) -> None:
    _, store = _store(_database(tmp_path))
    store.create_server(_server(), tools=[_tool("srv-1", "search")])
    store.set_health("srv-1", status="degraded", error_code="timeout")
    change, current = store.replace_discovery(
        "srv-1",
        tools=[_tool("srv-1", "search")],
        status="available",
        auth_status="configured",
        now=TS_LATER,
    )
    assert change is not None
    assert len(current) == 1
    record = store.get_server("srv-1")
    assert record.status == "available"
    assert record.last_error_code is None
    assert record.last_success_at == TS_LATER
    assert record.discovery_revision == 1


def test_delete_server_removes_credential_tools_and_catalog_entries(tmp_path) -> None:
    database = _database(tmp_path)
    _, store = _store(database)
    created = store.create_server(
        _server(auth_type="bearer"),
        tools=[_tool("srv-1", "search")],
        credential_payload=BEARER,
    )
    assert store.catalog_state().revision == 1
    change = store.delete_server("srv-1")
    assert change.descriptor_set_hash == EMPTY_CATALOG_DESCRIPTOR_SET_HASH
    assert change.revision == 2
    assert store.get_server("srv-1") is None
    assert store.current_tools_for_server("srv-1") == ()
    with database.transaction() as executor:
        assert (
            executor.execute(
                "SELECT COUNT(*) AS total FROM mcp_credentials WHERE credential_id = ?",
                (created.credential_ref,),
            ).fetchone()["total"]
            == 0
        )
        assert (
            executor.execute("SELECT COUNT(*) AS total FROM mcp_server_tools").fetchone()["total"]
            == 0
        )


def test_run_snapshots_are_idempotent_and_prunable(tmp_path) -> None:
    _, store = _store(_database(tmp_path))
    snapshot = {"tools": [{"capability_id": "mcp_srv_1_search", "version": "1.0.1"}]}
    snapshot_id = store.save_run_snapshot(
        "run-1",
        snapshot=snapshot,
        catalog_revision=3,
        descriptor_set_hash="a" * 64,
    )
    assert len(snapshot_id) == 64
    assert store.load_run_snapshot("run-1") == snapshot
    again = store.save_run_snapshot(
        "run-1",
        snapshot={"tools": []},
        catalog_revision=9,
        descriptor_set_hash="b" * 64,
    )
    assert again == snapshot_id
    assert store.load_run_snapshot("run-1") == snapshot
    assert store.load_run_snapshot("run-missing") is None
    other = store.save_run_snapshot(
        "run-2", snapshot={"tools": []}, catalog_revision=4, descriptor_set_hash="c" * 64
    )
    assert other != snapshot_id
    deleted = store.prune_run_snapshots(keep_after="2999-01-01T00:00:00+00:00")
    assert deleted == 2
    assert store.load_run_snapshot("run-1") is None


def test_store_reopens_existing_database_file(tmp_path) -> None:
    database = _database(tmp_path)
    _, store = _store(database)
    _create_available_server(store)
    reopened = SqliteDatabase(tmp_path / "business.sqlite3")
    _, second = _store(reopened)
    record = second.get_server("srv-1")
    assert record is not None
    assert record.display_name == "Server srv-1"
    assert len(second.current_tools_for_server("srv-1")) == 2
    assert second.catalog_state().revision == 1
