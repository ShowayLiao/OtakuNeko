from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from otakuneko_infrastructure.catalog_repository import CatalogRepository
from otakuneko_infrastructure.media_merge_repository import MediaMergeRepository


def _row(raw: Any) -> dict[str, Any] | None:
    return dict(raw) if raw is not None else None


class AccountSyncRepository:
    """Account-sync SQL, kept inside Infrastructure. Wraps the shared transaction."""

    def __init__(self, base: CatalogRepository) -> None:
        self.base = base
        self.execute = base.execute
        self._id = base._id
        self._date = base._date
        self._json = base._json
        self.executor = base.executor
        self.merge = MediaMergeRepository(base)

    def create_remote_snapshot(self, snapshot: dict[str, Any], items: list[dict[str, Any]]) -> None:
        self.merge.create_remote_snapshot(snapshot, items)

    def get_user(self, tenant_id: str, user_id: str) -> dict[str, Any] | None:
        """Expose the shared user lookup for non-session identity checks."""

        return self.base.get_user(tenant_id, user_id)

    def get_remote_snapshot_by_key(
        self, binding_id: str, request_key: str
    ) -> dict[str, Any] | None:
        return self.merge.get_remote_snapshot_by_key(binding_id, request_key)

    def get_remote_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        return self.merge.get_remote_snapshot(snapshot_id)

    def list_remote_snapshot_items(self, snapshot_id: str) -> list[dict[str, Any]]:
        return self.merge.list_remote_snapshot_items(snapshot_id)

    def latest_complete_snapshot(self, binding_id: str) -> dict[str, Any] | None:
        """Read the most recent complete snapshot persisted for one binding."""

        row = _row(
            self.execute(
                "SELECT * FROM remote_snapshots WHERE binding_id=? AND completeness='complete' "
                "ORDER BY observed_at DESC,snapshot_id DESC LIMIT 1",
                (self._id(binding_id),),
            ).fetchone()
        )
        if row is None:
            return None
        for key in ("snapshot_id", "owner_id", "binding_id"):
            row[key] = str(row[key])
        return row

    def list_latest_complete_snapshot_items(
        self,
        binding_id: str,
        *,
        excluding_snapshot_id: str,
        external_account_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.merge.list_latest_complete_snapshot_items(
            binding_id,
            excluding_snapshot_id=excluding_snapshot_id,
            external_account_id=external_account_id,
        )

    # Resumable snapshot runs.
    def get_sync_run_by_key(
        self, tenant_id: str, owner_id: str, binding_id: str, request_key: str
    ) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM sync_runs WHERE tenant_id=? AND owner_id=? AND binding_id=? "
                "AND request_key=?",
                (
                    tenant_id,
                    self._id(owner_id),
                    self._id(binding_id),
                    request_key,
                ),
            ).fetchone()
        )
        return _sync_run(row)

    def create_sync_run(self, run: dict[str, Any]) -> None:
        self.execute(
            "INSERT INTO sync_runs(run_id,tenant_id,owner_id,binding_id,request_key,status,"
            "phase,cursor,page_count,entry_count,completeness,snapshot_id,error_code,"
            "request_digest,created_at,updated_at,completed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(tenant_id,owner_id,binding_id,request_key) DO NOTHING",
            (
                self._id(run["run_id"]),
                run["tenant_id"],
                self._id(run["owner_id"]),
                self._id(run["binding_id"]),
                run["request_key"],
                run["status"],
                run["phase"],
                run.get("cursor"),
                run["page_count"],
                run["entry_count"],
                run.get("completeness"),
                self._id(run["snapshot_id"]) if run.get("snapshot_id") else None,
                run.get("error_code"),
                run["request_digest"],
                self._date(run["created_at"]),
                self._date(run["updated_at"]),
                self._date(run["completed_at"]) if run.get("completed_at") else None,
            ),
        )

    def insert_remote_snapshot(self, snapshot: dict[str, Any]) -> None:
        self.merge.insert_remote_snapshot(snapshot)

    def append_remote_snapshot_items(self, snapshot_id: str, items: list[dict[str, Any]]) -> None:
        self.merge.append_remote_snapshot_items(snapshot_id, items)

    def update_remote_snapshot_staging(
        self, snapshot_id: str, *, entry_count: int, remote_cursor: str | None
    ) -> None:
        self.merge.update_remote_snapshot_staging(
            snapshot_id, entry_count=entry_count, remote_cursor=remote_cursor
        )

    def update_remote_snapshot_item_resolution(
        self, snapshot_item_id: str, resolved_media_id: str | None
    ) -> None:
        self.merge.update_remote_snapshot_item_resolution(snapshot_item_id, resolved_media_id)

    def finalize_remote_snapshot(
        self,
        snapshot_id: str,
        *,
        content_digest: str,
        completeness: str,
        entry_count: int,
        remote_cursor: str | None,
    ) -> None:
        self.merge.finalize_remote_snapshot(
            snapshot_id,
            content_digest=content_digest,
            completeness=completeness,
            entry_count=entry_count,
            remote_cursor=remote_cursor,
        )

    def update_sync_run_progress(
        self,
        run_id: str,
        *,
        cursor: str | None,
        page_count: int,
        entry_count: int,
        now: str,
    ) -> int:
        result = self.execute(
            "UPDATE sync_runs SET cursor=?,page_count=?,entry_count=?,updated_at=? "
            "WHERE run_id=? AND status IN ('running','failed')",
            (cursor, page_count, entry_count, self._date(now), self._id(run_id)),
        )
        return int(result.rowcount or 0)

    def set_sync_run_phase(
        self, run_id: str, *, phase: str, completeness: str | None, now: str
    ) -> int:
        result = self.execute(
            "UPDATE sync_runs SET phase=?,completeness=?,updated_at=? "
            "WHERE run_id=? AND status IN ('running','failed')",
            (phase, completeness, self._date(now), self._id(run_id)),
        )
        return int(result.rowcount or 0)

    def mark_sync_run_running(self, run_id: str, now: str) -> int:
        result = self.execute(
            "UPDATE sync_runs SET status='running',error_code=NULL,updated_at=? "
            "WHERE run_id=? AND status IN ('running','failed')",
            (self._date(now), self._id(run_id)),
        )
        return int(result.rowcount or 0)

    def fail_sync_run(self, run_id: str, *, error_code: str, now: str) -> int:
        result = self.execute(
            "UPDATE sync_runs SET status='failed',error_code=?,updated_at=? "
            "WHERE run_id=? AND status IN ('running','failed')",
            (error_code, self._date(now), self._id(run_id)),
        )
        return int(result.rowcount or 0)

    def complete_sync_run(
        self,
        run_id: str,
        *,
        status: str,
        phase: str,
        completeness: str,
        snapshot_id: str,
        now: str,
    ) -> int:
        result = self.execute(
            "UPDATE sync_runs SET status=?,phase=?,completeness=?,snapshot_id=?,"
            "completed_at=?,updated_at=? WHERE run_id=? AND status IN ('running','failed')",
            (
                status,
                phase,
                completeness,
                self._id(snapshot_id),
                self._date(now),
                self._date(now),
                self._id(run_id),
            ),
        )
        return int(result.rowcount or 0)

    def find_by_external_ref(
        self, provider: str, entity_type: str, external_id: str
    ) -> dict[str, Any] | None:
        return self.base.find_by_external_ref(provider, entity_type, external_id)

    # ACL/idempotency methods used by shared service context helpers.
    def get_auth_session(self, session_id: str) -> dict[str, Any] | None:
        return self.base.get_auth_session(session_id)

    def get_delegation(self, delegation_id: str) -> dict[str, Any] | None:
        return self.base.get_delegation(delegation_id)

    def claim_idempotency(self, *args: Any, **kwargs: Any) -> bool:
        return self.base.claim_idempotency(*args, **kwargs)

    def get_idempotency(self, *args: Any, **kwargs: Any) -> dict[str, Any] | None:
        return self.base.get_idempotency(*args, **kwargs)

    def complete_idempotency(self, *args: Any, **kwargs: Any) -> int:
        return self.base.complete_idempotency(*args, **kwargs)

    def create_active_binding(
        self,
        binding_id: str,
        tenant_id: str,
        owner_id: str,
        provider: str,
        external_account_id: str,
        granted_scopes: list[str],
        now: str,
        *,
        credential_ref: str | None = None,
        authorization_state_ref: str | None = None,
        profile_json: dict[str, Any] | None = None,
    ) -> None:
        self.execute(
            "INSERT INTO account_bindings(binding_id,tenant_id,owner_id,provider,"
            "external_account_id,credential_ref,granted_scopes_json,pull_fields_json,"
            "authorization_state_ref,status,revision,created_at,updated_at,revoked_at,"
            "profile_json) "
            "VALUES(?,?,?,?,?,?,?,'[]',?,'active',1,?,?,NULL,?)",
            (
                self._id(binding_id),
                tenant_id,
                self._id(owner_id),
                provider,
                external_account_id,
                credential_ref,
                self._json(granted_scopes),
                authorization_state_ref,
                self._date(now),
                self._date(now),
                self._json(profile_json) if profile_json is not None else None,
            ),
        )

    def set_binding_credential(
        self,
        binding_id: str,
        credential_ref: str,
        *,
        authorization_state_ref: str | None,
        now: str,
        expected_revision: int | None = None,
        expected_credential_ref: str | None = None,
        bump_revision: bool = False,
    ) -> int:
        statement = (
            "UPDATE account_bindings SET credential_ref=?,authorization_state_ref=?,updated_at=?"
        )
        parameters: list[Any] = [
            credential_ref,
            authorization_state_ref,
            self._date(now),
        ]
        if bump_revision:
            statement += ",revision=revision+1"
        statement += " WHERE binding_id=? AND status IN ('pending','active')"
        parameters.append(self._id(binding_id))
        if expected_revision is not None:
            statement += " AND revision=?"
            parameters.append(expected_revision)
        if expected_credential_ref is not None:
            statement += " AND credential_ref=?"
            parameters.append(expected_credential_ref)
        result = self.execute(statement, tuple(parameters))
        return int(result.rowcount or 0)

    def clear_binding_credential(self, binding_id: str, now: str) -> int:
        result = self.execute(
            "UPDATE account_bindings SET credential_ref=NULL,authorization_state_ref=NULL,"
            "updated_at=? WHERE binding_id=?",
            (self._date(now), self._id(binding_id)),
        )
        return int(result.rowcount or 0)

    def get_binding(self, binding_id: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM account_bindings WHERE binding_id=?", (self._id(binding_id),)
            ).fetchone()
        )
        return _binding(row)

    def list_bindings(self, tenant_id: str, owner_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM account_bindings WHERE tenant_id=? AND owner_id=? "
            "ORDER BY created_at,binding_id",
            (tenant_id, self._id(owner_id)),
        ).fetchall()
        return [_binding(dict(row)) or {} for row in rows]

    def get_active_binding(
        self, tenant_id: str, owner_id: str, provider: str
    ) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM account_bindings WHERE tenant_id=? AND owner_id=? "
                "AND provider=? AND status='active' "
                "ORDER BY created_at DESC,binding_id DESC LIMIT 1",
                (tenant_id, self._id(owner_id), provider),
            ).fetchone()
        )
        return _binding(row)

    def get_current_binding(
        self, tenant_id: str, owner_id: str, provider: str
    ) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM account_bindings WHERE tenant_id=? AND owner_id=? "
                "AND provider=? AND status IN ('pending','active','expired') "
                "ORDER BY created_at DESC,binding_id DESC LIMIT 1",
                (tenant_id, self._id(owner_id), provider),
            ).fetchone()
        )
        return _binding(row)

    def lock_account_scope(self, tenant_id: str, owner_id: str, provider: str) -> None:
        """Serialize connect/disconnect state changes for one account owner/provider.

        PostgreSQL uses a transaction-scoped advisory lock so concurrent
        requests across connections cannot both create an active binding or
        revoke a binding that a newer request just reauthorized. SQLite uses an
        immediate write transaction for the same short local-only critical
        section. Neither lock is ever held across an upstream network call.
        """

        owner = str(self._id(owner_id))
        if self.executor.dialect == "postgresql":
            scope = f"account-sync:{tenant_id}:{owner}:{provider}"
            self.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(?, 0))",
                (scope,),
            )
            return
        connection = self.executor.connection
        if not connection.in_transaction:
            connection.execute("BEGIN IMMEDIATE")

    def reconnect_binding(
        self,
        binding_id: str,
        *,
        external_account_id: str,
        credential_ref: str | None,
        granted_scopes: list[str],
        profile_json: dict[str, Any] | None,
        now: str,
    ) -> dict[str, Any] | None:
        """Re-authorize an existing binding in place (stable ``binding_id``)."""
        result = self.execute(
            "UPDATE account_bindings SET external_account_id=?,credential_ref=?,"
            "granted_scopes_json=?,profile_json=?,authorization_state_ref=NULL,"
            "status='active',revision=revision+1,updated_at=?,revoked_at=NULL "
            "WHERE binding_id=? AND status IN ('pending','active','expired')",
            (
                external_account_id,
                credential_ref,
                self._json(granted_scopes),
                self._json(profile_json) if profile_json is not None else None,
                self._date(now),
                self._id(binding_id),
            ),
        )
        if int(result.rowcount or 0) != 1:
            return None
        return self.get_binding(binding_id)

    def mark_binding_reauth_required(self, binding_id: str, now: str) -> int:
        result = self.execute(
            "UPDATE account_bindings SET status='expired',revision=revision+1,"
            "updated_at=? WHERE binding_id=? AND status IN ('pending','active')",
            (self._date(now), self._id(binding_id)),
        )
        return int(result.rowcount or 0)

    def revoke_binding(self, binding_id: str, now: str) -> int:
        result = self.execute(
            "UPDATE account_bindings SET status='revoked',revoked_at=?,updated_at=?,"
            "revision=revision+1 WHERE binding_id=? "
            "AND status IN ('pending','active','expired')",
            (self._date(now), self._date(now), self._id(binding_id)),
        )
        return int(result.rowcount or 0)

    def update_pull_fields(
        self, binding_id: str, expected_revision: int, fields: list[str], now: str
    ) -> int:
        result = self.execute(
            "UPDATE account_bindings SET pull_fields_json=?,revision=revision+1,updated_at=? "
            "WHERE binding_id=? AND status='active' AND revision=?",
            (self._json(fields), self._date(now), self._id(binding_id), expected_revision),
        )
        return int(result.rowcount or 0)

    def upsert_mirror(
        self,
        mirror_id: str,
        binding_id: str,
        provider: str,
        entity_type: str,
        external_id: str,
        remote_state: Any,
        remote_version: str | None,
        remote_updated_at: str | None,
        observed_at: str,
        mirror_status: str,
    ) -> None:
        self.execute(
            "INSERT INTO external_collection_items(mirror_id,binding_id,provider,"
            "entity_type,external_id,resolved_media_id,resolution_status,remote_state_json,"
            "remote_version,remote_updated_at,observed_at,mirror_status) "
            "VALUES(?,?,?,?,?,NULL,'unresolved',?,?,?,?,?) "
            "ON CONFLICT(binding_id,provider,entity_type,external_id) DO UPDATE SET "
            "remote_state_json=excluded.remote_state_json,remote_version=excluded.remote_version,"
            "remote_updated_at=excluded.remote_updated_at,observed_at=excluded.observed_at,"
            "mirror_status=excluded.mirror_status",
            (
                self._id(mirror_id),
                self._id(binding_id),
                provider,
                entity_type,
                external_id,
                self._json(remote_state),
                remote_version,
                self._date(remote_updated_at) if remote_updated_at else None,
                self._date(observed_at),
                mirror_status,
            ),
        )

    def list_mirrors(self, binding_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM external_collection_items WHERE binding_id=? "
            "ORDER BY provider,entity_type,external_id",
            (self._id(binding_id),),
        ).fetchall()
        result = []
        for raw in rows:
            row = dict(raw)
            row["mirror_id"] = str(row["mirror_id"])
            row["binding_id"] = str(row["binding_id"])
            if row["resolved_media_id"] is not None:
                row["resolved_media_id"] = str(row["resolved_media_id"])
            row["remote_state"] = self.executor.json_result(row.pop("remote_state_json"))
            result.append(row)
        return result

    def update_mirror_resolution(
        self, mirror_id: str, media_id: str | None, resolution_status: str
    ) -> None:
        self.execute(
            "UPDATE external_collection_items SET resolved_media_id=?,resolution_status=? "
            "WHERE mirror_id=?",
            (
                self._id(media_id) if media_id else None,
                resolution_status,
                self._id(mirror_id),
            ),
        )

    def get_baseline(
        self, binding_id: str, media_id: str, field_name: str
    ) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM sync_baselines WHERE binding_id=? AND media_id=? AND field_name=?",
                (self._id(binding_id), self._id(media_id), field_name),
            ).fetchone()
        )
        if row:
            row["remote_value"] = self.executor.json_result(row.pop("remote_value_json"))
        return row

    def list_baselines(self, binding_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM sync_baselines WHERE binding_id=? ORDER BY media_id,field_name",
            (self._id(binding_id),),
        ).fetchall()
        result = []
        for raw in rows:
            row = dict(raw)
            row["remote_value"] = self.executor.json_result(row.pop("remote_value_json"))
            result.append(row)
        return result

    def upsert_baseline(
        self,
        baseline_id: str,
        binding_id: str,
        media_id: str,
        field_name: str,
        local_record_type: str,
        local_record_id: str,
        local_revision: int,
        remote_value: Any,
        remote_version: str | None,
        now: str,
    ) -> None:
        self.execute(
            "INSERT INTO sync_baselines(baseline_id,binding_id,media_id,field_name,"
            "local_record_type,local_record_id,local_revision,remote_value_json,"
            "remote_version,confirmed_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(binding_id,media_id,field_name) DO UPDATE SET "
            "local_record_type=excluded.local_record_type,local_record_id=excluded.local_record_id,"
            "local_revision=excluded.local_revision,remote_value_json=excluded.remote_value_json,"
            "remote_version=excluded.remote_version,confirmed_at=excluded.confirmed_at",
            (
                self._id(baseline_id),
                self._id(binding_id),
                self._id(media_id),
                field_name,
                local_record_type,
                local_record_id,
                local_revision,
                self._json(remote_value),
                remote_version,
                self._date(now),
            ),
        )

    def upsert_conflict(
        self,
        conflict_id: str,
        binding_id: str,
        media_id: str,
        field_name: str,
        local_record_type: str,
        local_record_id: str,
        local_value: Any,
        remote_value: Any,
        base_value: Any,
        now: str,
    ) -> str:
        existing = self.execute(
            "SELECT conflict_id FROM sync_conflicts WHERE binding_id=? AND media_id=? "
            "AND field_name=? AND status='open'",
            (self._id(binding_id), self._id(media_id), field_name),
        ).fetchone()
        if existing:
            conflict_id = str(existing["conflict_id"])
            self.execute(
                "UPDATE sync_conflicts SET local_record_type=?,local_record_id=?,"
                "local_value_json=?,remote_value_json=?,base_value_json=? WHERE conflict_id=?",
                (
                    local_record_type,
                    local_record_id,
                    self._json(local_value),
                    self._json(remote_value),
                    self._json(base_value) if base_value is not None else None,
                    self._id(conflict_id),
                ),
            )
            return conflict_id
        self.execute(
            "INSERT INTO sync_conflicts(conflict_id,binding_id,media_id,field_name,"
            "local_record_type,local_record_id,local_value_json,remote_value_json,"
            "base_value_json,status,resolution_json,created_at,resolved_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,'open',NULL,?,NULL)",
            (
                self._id(conflict_id),
                self._id(binding_id),
                self._id(media_id),
                field_name,
                local_record_type,
                local_record_id,
                self._json(local_value),
                self._json(remote_value),
                self._json(base_value) if base_value is not None else None,
                self._date(now),
            ),
        )
        return conflict_id

    def list_conflicts(self, binding_id: str, *, open_only: bool = True) -> list[dict[str, Any]]:
        clause = " AND status='open'" if open_only else ""
        rows = self.execute(
            "SELECT * FROM sync_conflicts WHERE binding_id=?" + clause + " ORDER BY created_at",
            (self._id(binding_id),),
        ).fetchall()
        return [self._conflict(dict(row)) for row in rows]

    def get_conflict(self, conflict_id: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM sync_conflicts WHERE conflict_id=?", (self._id(conflict_id),)
            ).fetchone()
        )
        return self._conflict(row) if row else None

    def _conflict(self, row: dict[str, Any]) -> dict[str, Any]:
        row["conflict_id"] = str(row["conflict_id"])
        row["binding_id"] = str(row["binding_id"])
        row["media_id"] = str(row["media_id"])
        for key in ("local_value", "remote_value", "base_value", "resolution"):
            source = f"{key}_json"
            if source in row:
                row[key] = self.executor.json_result(row.pop(source))
        return row

    def resolve_conflict(
        self,
        conflict_id: str,
        status: str,
        resolution: Any,
        now: str,
    ) -> int:
        result = self.execute(
            "UPDATE sync_conflicts SET status=?,resolution_json=?,resolved_at=? "
            "WHERE conflict_id=? AND status='open'",
            (
                status,
                self._json(resolution) if resolution is not None else None,
                self._date(now),
                self._id(conflict_id),
            ),
        )
        return int(result.rowcount or 0)

    def get_operation_by_key(self, binding_id: str, op_key: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM sync_operations WHERE binding_id=? AND op_key=?",
                (self._id(binding_id), op_key),
            ).fetchone()
        )
        return self._operation(row) if row else None

    def get_operation(self, operation_id: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM sync_operations WHERE operation_id=?",
                (self._id(operation_id),),
            ).fetchone()
        )
        return self._operation(row) if row else None

    def _operation(self, row: dict[str, Any]) -> dict[str, Any]:
        row["operation_id"] = str(row["operation_id"])
        row["binding_id"] = str(row["binding_id"])
        row["media_id"] = str(row["media_id"])
        row["field_patches"] = self.executor.json_result(row.pop("field_patches_json"))
        row["expected_baseline"] = (
            self.executor.json_result(row.pop("expected_baseline_json"))
            if row.get("expected_baseline_json") is not None
            else None
        )
        result = row.pop("result_json", None)
        row["result"] = self.executor.json_result(result) if result is not None else None
        return row

    def create_operation(
        self,
        operation_id: str,
        binding_id: str,
        media_id: str,
        action: str,
        op_key: str,
        request_digest: str,
        field_patches: Any,
        expected_baseline: Any,
        now: str,
    ) -> None:
        self.execute(
            "INSERT INTO sync_operations(operation_id,binding_id,media_id,action,op_key,"
            "request_digest,field_patches_json,expected_baseline_json,status,attempt,"
            "provider_operation_id,result_json,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,'pending',1,NULL,NULL,?,?)",
            (
                self._id(operation_id),
                self._id(binding_id),
                self._id(media_id),
                action,
                op_key,
                request_digest,
                self._json(field_patches),
                self._json(expected_baseline) if expected_baseline is not None else None,
                self._date(now),
                self._date(now),
            ),
        )

    def update_operation(
        self,
        operation_id: str,
        status: str,
        *,
        provider_operation_id: str | None,
        result: Any,
        now: str,
    ) -> None:
        self.execute(
            "UPDATE sync_operations SET status=?,provider_operation_id=COALESCE(?,"
            "provider_operation_id),result_json=?,updated_at=? WHERE operation_id=?",
            (
                status,
                provider_operation_id,
                self._json(result) if result is not None else None,
                self._date(now),
                self._id(operation_id),
            ),
        )


def _binding(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    row["binding_id"] = str(row["binding_id"])
    row["owner_id"] = str(row["owner_id"])
    row["profile_json"] = _profile(row.get("profile_json"))
    return row


def _profile(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        import json

        try:
            parsed = json.loads(value)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _sync_run(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    for key in ("run_id", "owner_id", "binding_id"):
        row[key] = str(row[key])
    if row.get("snapshot_id") is not None:
        row["snapshot_id"] = str(row["snapshot_id"])
    return row


class AccountSyncStore:
    """Transaction wrapper injected into AccountSyncService."""

    def __init__(self, repositories: Any) -> None:
        self.repositories = repositories

    @contextmanager
    def transaction(self) -> Iterator[AccountSyncRepository]:
        with self.repositories.transaction() as tx:
            yield AccountSyncRepository(tx)
