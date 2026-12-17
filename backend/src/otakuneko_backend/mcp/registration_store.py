"""Persistence for owner-registered MCP servers, discovered tools and catalog state.

Every mutation runs in a single transaction (see ``database.transaction``) and
recomputes the effective catalog revision in that same transaction.  The
effective catalog is exactly the set of current tools of servers that are both
``enabled`` and ``available``; a revision is bumped only when the descriptor-set
hash changes.

The SQL is parameterized and dialect-neutral: values that need JSON/time
adaptation go through :class:`SqlExecutor`, and booleans are normalized on the
way in and on the way out so SQLite (0/1) and PostgreSQL (BOOLEAN) behave the
same.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from otakuneko_backend.mcp.credentials import (
    CredentialStore,
    new_credential_id,
)
from otakuneko_backend.mcp.ids import (
    EMPTY_CATALOG_DESCRIPTOR_SET_HASH,
    capability_version_for_revision,
    catalog_descriptor_set_hash,
    mcp_capability_id,
)
from otakuneko_infrastructure.database import PostgresDatabase, SqlExecutor, SqliteDatabase

STATUSES = frozenset(
    {
        "pending_verification",
        "connecting",
        "available",
        "degraded",
        "reauth_required",
        "disabled",
        "error",
    }
)
AUTH_STATUSES = frozenset({"not_configured", "configured", "authorized", "reauth_required"})
AUTH_TYPES = frozenset({"none", "bearer", "headers", "oauth"})
TRANSPORTS = frozenset({"streamable_http"})
CREDENTIAL_ACTIONS = frozenset({"keep", "replace", "clear"})

_SERVER_COLUMNS = (
    "server_id, owner_id, display_name, endpoint, transport, auth_type, credential_ref, "
    "header_names, auth_status, enabled, status, timeout_seconds, config_revision, "
    "discovery_revision, last_error_code, last_checked_at, last_success_at, created_at, updated_at"
)
_TOOL_COLUMNS = (
    "server_id, tool_name, revision, capability_id, capability_version, descriptor_hash, "
    "title, description, input_schema, read_only_hint, descriptor, discovered_at, is_current"
)
_TOOL_COLUMNS_ALIASED = ", ".join(f"t.{column.strip()}" for column in _TOOL_COLUMNS.split(","))
_UPDATEABLE_SERVER_COLUMNS = frozenset(
    {
        "display_name",
        "endpoint",
        "transport",
        "auth_type",
        "credential_ref",
        "header_names",
        "auth_status",
        "enabled",
        "status",
        "timeout_seconds",
        "last_error_code",
        "last_checked_at",
        "last_success_at",
        "updated_at",
    }
)
_JSON_COLUMNS = frozenset({"header_names"})
_BOOL_COLUMNS = frozenset({"enabled"})
_TIMESTAMP_COLUMNS = frozenset({"last_checked_at", "last_success_at", "updated_at"})


@dataclass(frozen=True, slots=True)
class McpServerRecord:
    server_id: str
    owner_id: str
    display_name: str
    endpoint: str
    transport: str
    auth_type: str
    credential_ref: str | None
    header_names: tuple[str, ...]
    auth_status: str
    enabled: bool
    status: str
    timeout_seconds: float
    config_revision: int
    discovery_revision: int
    last_error_code: str | None
    last_checked_at: str | None
    last_success_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class ServerConfigFingerprint:
    """Configuration identity captured before a (possibly slow) discovery.

    Discovery runs against a snapshot of the server configuration; writing its
    outcome is only valid while endpoint, auth type, credential and revision are
    still the ones the probe started from.
    """

    config_revision: int
    endpoint: str
    auth_type: str
    credential_ref: str | None


@dataclass(frozen=True, slots=True)
class McpToolRecord:
    server_id: str
    tool_name: str
    revision: int
    capability_id: str
    capability_version: str
    descriptor_hash: str
    title: str | None
    description: str
    input_schema: Mapping[str, Any]
    read_only_hint: bool | None
    descriptor: Mapping[str, Any]
    discovered_at: str
    is_current: bool


@dataclass(frozen=True, slots=True)
class CatalogChange:
    revision: int
    descriptor_set_hash: str


class StaleConfigRevisionError(RuntimeError):
    """The caller's ``expected_config_revision`` no longer matches the row."""

    code = "stale_config_revision"

    def __init__(self, server_id: str, expected: int | None, current: int | None) -> None:
        super().__init__("MCP server configuration changed concurrently")
        self.server_id = server_id
        self.expected = expected
        self.current = current


def _timestamp(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _fingerprint_matches(record: McpServerRecord, expected: ServerConfigFingerprint) -> bool:
    return (
        record.config_revision == expected.config_revision
        and record.endpoint == expected.endpoint
        and record.auth_type == expected.auth_type
        and record.credential_ref == expected.credential_ref
    )


class RegistrationStore:
    """Owner-scoped persistence for dynamic MCP registrations."""

    def __init__(
        self,
        database: SqliteDatabase | PostgresDatabase,
        *,
        credentials: CredentialStore | None = None,
    ) -> None:
        self.database = database
        self.credentials = credentials

    # ------------------------------------------------------------------ reads

    def list_servers(self, *, owner_id: str | None = None) -> tuple[McpServerRecord, ...]:
        with self.database.transaction() as executor:
            return self._list_servers(executor, owner_id)

    def _list_servers(
        self, executor: SqlExecutor, owner_id: str | None
    ) -> tuple[McpServerRecord, ...]:
        sql = f"SELECT {_SERVER_COLUMNS} FROM mcp_servers"
        parameters: list[Any] = []
        if owner_id is not None:
            sql += " WHERE owner_id = ?"
            parameters.append(owner_id)
        sql += " ORDER BY created_at, server_id"
        rows = executor.execute(sql, tuple(parameters)).fetchall()
        return tuple(self._server_record(executor, row) for row in rows)

    def get_server(self, server_id: str) -> McpServerRecord | None:
        with self.database.transaction() as executor:
            return self._get_server(executor, server_id)

    def _get_server(self, executor: SqlExecutor, server_id: str) -> McpServerRecord | None:
        row = executor.execute(
            f"SELECT {_SERVER_COLUMNS} FROM mcp_servers WHERE server_id = ?", (server_id,)
        ).fetchone()
        return None if row is None else self._server_record(executor, row)

    def current_tools(
        self, *, owner_id: str | None = None, server_id: str | None = None
    ) -> tuple[McpToolRecord, ...]:
        """Current tools of servers that are enabled and available, ordered by capability id."""

        with self.database.transaction() as executor:
            return self._current_tools(executor, owner_id=owner_id, server_id=server_id)

    def _current_tools(
        self,
        executor: SqlExecutor,
        *,
        owner_id: str | None = None,
        server_id: str | None = None,
    ) -> tuple[McpToolRecord, ...]:
        sql = (
            f"SELECT {_TOOL_COLUMNS_ALIASED} FROM mcp_server_tools t "
            "JOIN mcp_servers s ON s.server_id = t.server_id "
            "WHERE t.is_current = ? AND s.enabled = ? AND s.status = ?"
        )
        parameters: list[Any] = [self._bool(True), self._bool(True), "available"]
        if owner_id is not None:
            sql += " AND s.owner_id = ?"
            parameters.append(owner_id)
        if server_id is not None:
            sql += " AND t.server_id = ?"
            parameters.append(server_id)
        sql += " ORDER BY t.capability_id"
        rows = executor.execute(sql, tuple(parameters)).fetchall()
        return tuple(self._tool_record(executor, row) for row in rows)

    def current_tools_for_server(self, server_id: str) -> tuple[McpToolRecord, ...]:
        """Every current tool of one server, even when the server is unavailable.

        Registration views keep showing the last successfully discovered tools
        while a server is degraded or disabled.
        """

        with self.database.transaction() as executor:
            return self._current_tools_for_server(executor, server_id)

    def _current_tools_for_server(
        self, executor: SqlExecutor, server_id: str
    ) -> tuple[McpToolRecord, ...]:
        rows = executor.execute(
            f"SELECT {_TOOL_COLUMNS} FROM mcp_server_tools "
            "WHERE server_id = ? AND is_current = ? ORDER BY capability_id",
            (server_id, self._bool(True)),
        ).fetchall()
        return tuple(self._tool_record(executor, row) for row in rows)

    def tool_at_revision(self, capability_id: str, revision: int) -> McpToolRecord | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                f"SELECT {_TOOL_COLUMNS} FROM mcp_server_tools "
                "WHERE capability_id = ? AND revision = ?",
                (capability_id, revision),
            ).fetchone()
            return None if row is None else self._tool_record(executor, row)

    def tool_current(self, capability_id: str) -> McpToolRecord | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                f"SELECT {_TOOL_COLUMNS} FROM mcp_server_tools "
                "WHERE capability_id = ? AND is_current = ?",
                (capability_id, self._bool(True)),
            ).fetchone()
            return None if row is None else self._tool_record(executor, row)

    def catalog_state(self) -> CatalogChange:
        with self.database.transaction() as executor:
            return self._catalog_state(executor)

    def _catalog_state(self, executor: SqlExecutor) -> CatalogChange:
        row = executor.execute(
            "SELECT revision, descriptor_set_hash FROM mcp_catalog_state WHERE singleton = ?",
            (1,),
        ).fetchone()
        if row is None:
            return CatalogChange(0, EMPTY_CATALOG_DESCRIPTOR_SET_HASH)
        return CatalogChange(int(row["revision"]), str(row["descriptor_set_hash"]))

    # ------------------------------------------------------------------ writes

    def create_server(
        self,
        record: McpServerRecord,
        *,
        tools: Sequence[McpToolRecord] = (),
        credential: CredentialStore | None = None,
        credential_payload: Mapping[str, Any] | None = None,
    ) -> McpServerRecord:
        """Insert a server, its tools and (optionally) its encrypted credential atomically."""

        names = [tool.tool_name for tool in tools]
        if len(names) != len(set(names)):
            raise ValueError("duplicate MCP tool name")
        with self.database.transaction() as executor:
            credential_ref = record.credential_ref
            if credential_payload is not None:
                store = credential or self.credentials
                if store is None:
                    raise ValueError("a credential store is required to save a credential")
                credential_ref = credential_ref or new_credential_id()
                store.save(credential_ref, credential_payload, executor=executor)
            elif credential_ref is not None:
                raise ValueError("credential_ref requires a credential payload")
            now = record.created_at or _now_iso()
            executor.execute(
                "INSERT INTO mcp_servers "
                "(server_id, owner_id, display_name, endpoint, transport, auth_type, "
                "credential_ref, header_names, auth_status, enabled, status, timeout_seconds, "
                "config_revision, discovery_revision, last_error_code, last_checked_at, "
                "last_success_at, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record.server_id,
                    record.owner_id,
                    record.display_name,
                    record.endpoint,
                    record.transport,
                    record.auth_type,
                    credential_ref,
                    executor.json_value(list(record.header_names)),
                    record.auth_status,
                    self._bool(record.enabled),
                    record.status,
                    float(record.timeout_seconds),
                    record.config_revision,
                    record.discovery_revision,
                    record.last_error_code,
                    executor.date_value(record.last_checked_at) if record.last_checked_at else None,
                    executor.date_value(record.last_success_at) if record.last_success_at else None,
                    executor.date_value(record.created_at or now),
                    executor.date_value(record.updated_at or now),
                ),
            )
            for tool in tools:
                self._insert_tool(executor, tool)
            self._refresh_catalog(executor, now)
            stored = self._get_server(executor, record.server_id)
            if stored is None:  # pragma: no cover - insert just succeeded
                raise RuntimeError("MCP server row disappeared after insert")
            return stored

    def update_server(
        self,
        server_id: str,
        *,
        fields: Mapping[str, Any],
        expected_config_revision: int | None = None,
    ) -> McpServerRecord:
        """Update configuration columns and bump ``config_revision`` atomically."""

        if not fields:
            raise ValueError("at least one field is required")
        with self.database.transaction() as executor:
            current = self._get_server(executor, server_id)
            if current is None:
                raise KeyError(server_id)
            now = _now_iso()
            assignments, values = self._assignments(executor, fields, now)
            parameters: list[Any] = [*values, server_id, current.config_revision]
            if expected_config_revision is not None:
                parameters[-1] = expected_config_revision
            cursor = executor.execute(
                f"UPDATE mcp_servers SET {assignments}, "
                "config_revision = config_revision + 1 "
                "WHERE server_id = ? AND config_revision = ?",
                tuple(parameters),
            )
            if cursor.rowcount == 0:
                raise StaleConfigRevisionError(
                    server_id, expected_config_revision, current.config_revision
                )
            self._refresh_catalog(executor, now)
            stored = self._get_server(executor, server_id)
            if stored is None:  # pragma: no cover - row cannot vanish in this transaction
                raise KeyError(server_id)
            return stored

    def update_config_with_tools(
        self,
        server_id: str,
        *,
        fields: Mapping[str, Any],
        tools: Sequence[McpToolRecord],
        credential_action: str = "keep",
        credential_payload: Mapping[str, Any] | None = None,
        expected_config_revision: int | None = None,
        credential: CredentialStore | None = None,
    ) -> tuple[McpServerRecord, CatalogChange]:
        """Apply a re-discovered configuration and its tools in one transaction."""

        if credential_action not in CREDENTIAL_ACTIONS:
            raise ValueError("credential_action must be keep, replace or clear")
        with self.database.transaction() as executor:
            current = self._get_server(executor, server_id)
            if current is None:
                raise KeyError(server_id)
            update_fields = dict(fields)
            store = credential or self.credentials
            credential_ref = current.credential_ref
            if credential_action == "replace":
                if credential_payload is None:
                    raise ValueError("credential_payload is required when replacing")
                if store is None:
                    raise ValueError("a credential store is required to replace a credential")
                credential_ref = credential_ref or new_credential_id()
                store.save(credential_ref, credential_payload, executor=executor)
                update_fields["credential_ref"] = credential_ref
            elif credential_action == "clear":
                if credential_ref is not None:
                    if store is None:
                        raise ValueError("a credential store is required to clear a credential")
                    store.delete(credential_ref, executor=executor)
                update_fields["credential_ref"] = None
            now = update_fields.get("updated_at") or _now_iso()
            update_fields["updated_at"] = now
            self._replace_tools(executor, server_id=server_id, tools=tools, now=now)
            assignments, values = self._assignments(executor, update_fields, now)
            expected = (
                current.config_revision
                if expected_config_revision is None
                else expected_config_revision
            )
            cursor = executor.execute(
                f"UPDATE mcp_servers SET {assignments}, "
                "config_revision = config_revision + 1, "
                "discovery_revision = discovery_revision + 1 "
                "WHERE server_id = ? AND config_revision = ?",
                (*values, server_id, expected),
            )
            if cursor.rowcount == 0:
                raise StaleConfigRevisionError(
                    server_id, expected_config_revision, current.config_revision
                )
            catalog, _ = self._refresh_catalog(executor, now)
            stored = self._get_server(executor, server_id)
            if stored is None:  # pragma: no cover
                raise KeyError(server_id)
            return stored, catalog

    def set_health(
        self,
        server_id: str,
        *,
        status: str,
        auth_status: str | None = None,
        error_code: str | None = None,
        checked_at: str | None = None,
        success_at: str | None = None,
        expected: ServerConfigFingerprint | None = None,
    ) -> CatalogChange | None:
        """Record a health transition; returns a catalog change only when it moved.

        Like :meth:`replace_discovery`, ``expected`` discards a stale outcome
        whose configuration no longer matches the probed snapshot.
        """

        with self.database.transaction() as executor:
            current = self._get_server(executor, server_id)
            if current is None:
                raise KeyError(server_id)
            if expected is not None and not _fingerprint_matches(current, expected):
                return None
            now = checked_at or _now_iso()
            assignments = [
                "status = ?",
                "last_error_code = ?",
                "last_checked_at = ?",
                "updated_at = ?",
            ]
            values: list[Any] = [
                status,
                error_code,
                executor.date_value(now),
                executor.date_value(now),
            ]
            if auth_status is not None:
                assignments.append("auth_status = ?")
                values.append(auth_status)
            if success_at is not None:
                assignments.append("last_success_at = ?")
                values.append(executor.date_value(success_at))
            executor.execute(
                f"UPDATE mcp_servers SET {', '.join(assignments)} WHERE server_id = ?",
                (*values, server_id),
            )
            catalog, changed = self._refresh_catalog(executor, now)
            return catalog if changed else None

    def set_oauth_credential(
        self,
        server_id: str,
        *,
        credential_ref: str | None,
        auth_status: str,
        status: str,
    ) -> McpServerRecord:
        """Point an OAuth server at an exchanged credential and reset its health."""

        with self.database.transaction() as executor:
            current = self._get_server(executor, server_id)
            if current is None:
                raise KeyError(server_id)
            now = _now_iso()
            executor.execute(
                "UPDATE mcp_servers SET credential_ref = ?, auth_status = ?, status = ?, "
                "last_error_code = ?, last_checked_at = ?, updated_at = ? "
                "WHERE server_id = ?",
                (
                    credential_ref,
                    auth_status,
                    status,
                    None,
                    executor.date_value(now),
                    executor.date_value(now),
                    server_id,
                ),
            )
            self._refresh_catalog(executor, now)
            updated = self._get_server(executor, server_id)
            if updated is None:  # pragma: no cover - removed by a concurrent delete
                raise KeyError(server_id)
            return updated

    def delete_server(self, server_id: str) -> CatalogChange:
        """Delete a server, its encrypted credential and (by cascade) its tools."""

        with self.database.transaction() as executor:
            current = self._get_server(executor, server_id)
            if current is not None:
                if current.credential_ref is not None:
                    executor.execute(
                        "DELETE FROM mcp_credentials WHERE credential_id = ?",
                        (current.credential_ref,),
                    )
                executor.execute("DELETE FROM mcp_servers WHERE server_id = ?", (server_id,))
            now = _now_iso()
            catalog, _ = self._refresh_catalog(executor, now)
            return catalog

    def replace_discovery(
        self,
        server_id: str,
        *,
        tools: Sequence[McpToolRecord] = (),
        status: str = "available",
        auth_status: str | None = None,
        error_code: str | None = None,
        now: str | None = None,
        expected: ServerConfigFingerprint | None = None,
    ) -> tuple[CatalogChange | None, tuple[McpToolRecord, ...]]:
        """Apply a discovery outcome.

        On success the tool set is replaced (identical descriptors keep their
        revision).  On failure only health moves and the previous current tool
        rows stay, still flagged ``is_current``, but they leave the effective
        catalog because the server is no longer ``available``.

        ``expected`` pins the configuration the discovery started from.  If the
        owner changed endpoint/auth/credential or wrote a newer revision while
        the probe was running, the outcome is stale: it is discarded and the
        current tools are returned unchanged.
        """

        observed_at = now or _now_iso()
        with self.database.transaction() as executor:
            current = self._get_server(executor, server_id)
            if current is None:
                raise KeyError(server_id)
            if expected is not None and not _fingerprint_matches(current, expected):
                return None, self._current_tools_for_server(executor, server_id)
            if status == "available":
                self._replace_tools(executor, server_id=server_id, tools=tools, now=observed_at)
                executor.execute(
                    "UPDATE mcp_servers SET status = ?, auth_status = COALESCE(?, auth_status), "
                    "last_error_code = ?, last_checked_at = ?, last_success_at = ?, "
                    "discovery_revision = discovery_revision + 1, updated_at = ? "
                    "WHERE server_id = ?",
                    (
                        status,
                        auth_status,
                        error_code,
                        executor.date_value(observed_at),
                        executor.date_value(observed_at),
                        executor.date_value(observed_at),
                        server_id,
                    ),
                )
            else:
                executor.execute(
                    "UPDATE mcp_servers SET status = ?, auth_status = COALESCE(?, auth_status), "
                    "last_error_code = ?, last_checked_at = ?, updated_at = ? "
                    "WHERE server_id = ?",
                    (
                        status,
                        auth_status,
                        error_code,
                        executor.date_value(observed_at),
                        executor.date_value(observed_at),
                        server_id,
                    ),
                )
            catalog, changed = self._refresh_catalog(executor, observed_at)
            current_tools = self._current_tools_for_server(executor, server_id)
            return (catalog if changed else None), current_tools

    # --------------------------------------------------------------- snapshots

    def save_run_snapshot(
        self,
        run_id: str,
        *,
        snapshot: Mapping[str, Any],
        catalog_revision: int,
        descriptor_set_hash: str,
    ) -> str:
        """Persist the tool snapshot pinned by a run; idempotent per run."""

        canonical = json.dumps(
            {
                "run_id": run_id,
                "catalog_revision": catalog_revision,
                "descriptor_set_hash": descriptor_set_hash,
                "snapshot": snapshot,
            },
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        snapshot_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        now = _now_iso()
        with self.database.transaction() as executor:
            executor.execute(
                "INSERT INTO mcp_run_tool_snapshots "
                "(run_id, snapshot_id, catalog_revision, descriptor_set_hash, snapshot, "
                "created_at) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (run_id) DO NOTHING",
                (
                    run_id,
                    snapshot_id,
                    catalog_revision,
                    descriptor_set_hash,
                    executor.json_value(dict(snapshot)),
                    executor.date_value(now),
                ),
            )
            row = executor.execute(
                "SELECT snapshot_id FROM mcp_run_tool_snapshots WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:  # pragma: no cover
                raise RuntimeError("MCP run tool snapshot was not stored")
            return str(row["snapshot_id"])

    def load_run_snapshot(self, run_id: str) -> dict[str, Any] | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT snapshot FROM mcp_run_tool_snapshots WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                return None
            return dict(executor.json_result(row["snapshot"]))

    def prune_run_snapshots(self, *, keep_after: str) -> int:
        """Delete snapshots created before ``keep_after``; returns the deleted count."""

        with self.database.transaction() as executor:
            cursor = executor.execute(
                "DELETE FROM mcp_run_tool_snapshots WHERE created_at < ?",
                (executor.date_value(keep_after),),
            )
            return int(cursor.rowcount or 0)

    # ---------------------------------------------------------------- internals

    def _bool(self, value: bool) -> bool | int:
        return value if self.database.dialect == "postgresql" else int(value)

    def _assignments(
        self,
        executor: SqlExecutor,
        fields: Mapping[str, Any],
        now: str,
    ) -> tuple[str, list[Any]]:
        unknown = set(fields) - _UPDATEABLE_SERVER_COLUMNS
        if unknown:
            raise ValueError(f"unsupported MCP server columns: {sorted(unknown)}")
        if "updated_at" not in fields:
            fields = {**fields, "updated_at": now}
        parts: list[str] = []
        values: list[Any] = []
        for column in sorted(fields):
            value = fields[column]
            if column in _JSON_COLUMNS:
                value = executor.json_value(list(value) if value is not None else [])
            elif column in _BOOL_COLUMNS:
                value = self._bool(bool(value))
            elif column in _TIMESTAMP_COLUMNS:
                value = None if value is None else executor.date_value(str(value))
            parts.append(f"{column} = ?")
            values.append(value)
        return ", ".join(parts), values

    def _refresh_catalog(self, executor: SqlExecutor, now: str) -> tuple[CatalogChange, bool]:
        rows = executor.execute(
            "SELECT t.capability_id, t.capability_version, t.descriptor_hash "
            "FROM mcp_server_tools t JOIN mcp_servers s ON s.server_id = t.server_id "
            "WHERE t.is_current = ? AND s.enabled = ? AND s.status = ? "
            "ORDER BY t.capability_id",
            (self._bool(True), self._bool(True), "available"),
        ).fetchall()
        entries = [
            (
                str(row["capability_id"]),
                str(row["capability_version"]),
                str(row["descriptor_hash"]),
            )
            for row in rows
        ]
        descriptor_set_hash = catalog_descriptor_set_hash(entries)
        current = self._catalog_state(executor)
        if descriptor_set_hash == current.descriptor_set_hash:
            return current, False
        revision = current.revision + 1
        executor.execute(
            "INSERT INTO mcp_catalog_state "
            "(singleton, revision, descriptor_set_hash, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (singleton) DO UPDATE SET revision = excluded.revision, "
            "descriptor_set_hash = excluded.descriptor_set_hash, "
            "updated_at = excluded.updated_at",
            (1, revision, descriptor_set_hash, executor.date_value(now)),
        )
        return CatalogChange(revision, descriptor_set_hash), True

    def _replace_tools(
        self,
        executor: SqlExecutor,
        *,
        server_id: str,
        tools: Sequence[McpToolRecord],
        now: str,
    ) -> None:
        names: set[str] = set()
        current_rows = executor.execute(
            "SELECT tool_name, revision, descriptor_hash FROM mcp_server_tools "
            "WHERE server_id = ? AND is_current = ?",
            (server_id, self._bool(True)),
        ).fetchall()
        current = {str(row["tool_name"]): row for row in current_rows}
        executor.execute(
            "UPDATE mcp_server_tools SET is_current = ? WHERE server_id = ? AND is_current = ?",
            (self._bool(False), server_id, self._bool(True)),
        )
        for tool in tools:
            if tool.tool_name in names:
                raise ValueError(f"duplicate MCP tool name: {tool.tool_name}")
            names.add(tool.tool_name)
            existing = current.get(tool.tool_name)
            if existing is not None and str(existing["descriptor_hash"]) == tool.descriptor_hash:
                executor.execute(
                    "UPDATE mcp_server_tools SET is_current = ? "
                    "WHERE server_id = ? AND tool_name = ? AND revision = ?",
                    (
                        self._bool(True),
                        server_id,
                        tool.tool_name,
                        int(existing["revision"]),
                    ),
                )
                continue
            revision = self._next_tool_revision(executor, server_id, tool.tool_name)
            self._insert_tool(
                executor,
                McpToolRecord(
                    server_id=server_id,
                    tool_name=tool.tool_name,
                    revision=revision,
                    capability_id="",
                    capability_version="",
                    descriptor_hash=tool.descriptor_hash,
                    title=tool.title,
                    description=tool.description,
                    input_schema=tool.input_schema,
                    read_only_hint=tool.read_only_hint,
                    descriptor=tool.descriptor,
                    discovered_at=now,
                    is_current=True,
                ),
            )

    def _next_tool_revision(self, executor: SqlExecutor, server_id: str, tool_name: str) -> int:
        row = executor.execute(
            "SELECT MAX(revision) AS revision FROM mcp_server_tools "
            "WHERE server_id = ? AND tool_name = ?",
            (server_id, tool_name),
        ).fetchone()
        highest = 0 if row is None or row["revision"] is None else int(row["revision"])
        return highest + 1

    def _insert_tool(self, executor: SqlExecutor, tool: McpToolRecord) -> None:
        if not 1 <= len(tool.tool_name) <= 120:
            raise ValueError("MCP tool name length is invalid")
        if len(tool.descriptor_hash) != 64:
            raise ValueError("MCP tool descriptor hash is invalid")
        if tool.revision < 1:
            raise ValueError("MCP tool revision must be positive")
        capability_id = mcp_capability_id(tool.server_id, tool.tool_name)
        if tool.capability_id and tool.capability_id != capability_id:
            raise ValueError("MCP tool capability id is inconsistent")
        capability_version = capability_version_for_revision(tool.revision)
        if tool.capability_version and tool.capability_version != capability_version:
            raise ValueError("MCP tool capability version is inconsistent")
        executor.execute(
            "INSERT INTO mcp_server_tools "
            "(server_id, tool_name, revision, capability_id, capability_version, "
            "descriptor_hash, title, description, input_schema, read_only_hint, "
            "descriptor, discovered_at, is_current) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tool.server_id,
                tool.tool_name,
                tool.revision,
                capability_id,
                capability_version,
                tool.descriptor_hash,
                tool.title,
                tool.description,
                executor.json_value(dict(tool.input_schema)),
                None if tool.read_only_hint is None else self._bool(tool.read_only_hint),
                executor.json_value(dict(tool.descriptor)),
                executor.date_value(tool.discovered_at),
                self._bool(tool.is_current),
            ),
        )

    def _server_record(self, executor: SqlExecutor, row: Mapping[str, Any]) -> McpServerRecord:
        header_names = executor.json_result(row["header_names"]) or []
        return McpServerRecord(
            server_id=str(row["server_id"]),
            owner_id=str(row["owner_id"]),
            display_name=str(row["display_name"]),
            endpoint=str(row["endpoint"]),
            transport=str(row["transport"]),
            auth_type=str(row["auth_type"]),
            credential_ref=None if row["credential_ref"] is None else str(row["credential_ref"]),
            header_names=tuple(str(name) for name in header_names),
            auth_status=str(row["auth_status"]),
            enabled=bool(row["enabled"]),
            status=str(row["status"]),
            timeout_seconds=float(row["timeout_seconds"]),
            config_revision=int(row["config_revision"]),
            discovery_revision=int(row["discovery_revision"]),
            last_error_code=None if row["last_error_code"] is None else str(row["last_error_code"]),
            last_checked_at=_timestamp(row["last_checked_at"]),
            last_success_at=_timestamp(row["last_success_at"]),
            created_at=_timestamp(row["created_at"]) or "",
            updated_at=_timestamp(row["updated_at"]) or "",
        )

    def _tool_record(self, executor: SqlExecutor, row: Mapping[str, Any]) -> McpToolRecord:
        return McpToolRecord(
            server_id=str(row["server_id"]),
            tool_name=str(row["tool_name"]),
            revision=int(row["revision"]),
            capability_id=str(row["capability_id"]),
            capability_version=str(row["capability_version"]),
            descriptor_hash=str(row["descriptor_hash"]),
            title=None if row["title"] is None else str(row["title"]),
            description=str(row["description"]),
            input_schema=dict(executor.json_result(row["input_schema"])),
            read_only_hint=(None if row["read_only_hint"] is None else bool(row["read_only_hint"])),
            descriptor=dict(executor.json_result(row["descriptor"])),
            discovered_at=_timestamp(row["discovered_at"]) or "",
            is_current=bool(row["is_current"]),
        )


__all__ = [
    "AUTH_STATUSES",
    "AUTH_TYPES",
    "CREDENTIAL_ACTIONS",
    "CatalogChange",
    "McpServerRecord",
    "McpToolRecord",
    "RegistrationStore",
    "STATUSES",
    "ServerConfigFingerprint",
    "StaleConfigRevisionError",
    "TRANSPORTS",
]
