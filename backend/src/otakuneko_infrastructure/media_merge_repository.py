from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any


def _row(raw: Any | None) -> dict[str, Any] | None:
    return dict(raw) if raw is not None else None


def _decode_json(executor: Any, row: dict[str, Any], *keys: str) -> dict[str, Any]:
    for key in keys:
        if key in row and row[key] is not None:
            row[key] = executor.json_result(row[key])
    return row


class MediaMergeRepository:
    """Merge persistence over the same transaction-scoped business repository."""

    def __init__(self, base: Any) -> None:
        self.base = base
        self.executor = base.executor
        self.execute = base.execute
        self._id = base._id
        self._date = base._date
        self._json = base._json

    def __getattr__(self, name: str) -> Any:
        return getattr(self.base, name)

    def get_binding(self, binding_id: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM account_bindings WHERE binding_id=?", (self._id(binding_id),)
            ).fetchone()
        )
        if row is not None:
            row["binding_id"] = str(row["binding_id"])
            row["owner_id"] = str(row["owner_id"])
        return row

    def _insert_snapshot_row(self, snapshot: dict[str, Any]) -> None:
        self.execute(
            "INSERT INTO remote_snapshots(snapshot_id,tenant_id,owner_id,binding_id,provider,"
            "external_account_id,request_key,content_digest,completeness,mapping_version,"
            "remote_cursor,entry_count,observed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(binding_id,request_key) DO NOTHING",
            (
                self._id(snapshot["snapshot_id"]),
                snapshot["tenant_id"],
                self._id(snapshot["owner_id"]),
                self._id(snapshot["binding_id"]),
                snapshot["provider"],
                snapshot["external_account_id"],
                snapshot["request_key"],
                snapshot["content_digest"],
                snapshot["completeness"],
                snapshot["mapping_version"],
                snapshot.get("remote_cursor"),
                snapshot["entry_count"],
                self._date(snapshot["observed_at"]),
            ),
        )

    def _insert_snapshot_item(self, snapshot_id: str, item: dict[str, Any]) -> None:
        self.execute(
            "INSERT INTO remote_snapshot_items(snapshot_item_id,snapshot_id,provider,"
            "entity_type,external_id,resolved_media_id,remote_title,remote_media_type,"
            "remote_fields_json,remote_item_digest,remote_version,observed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self._id(item["snapshot_item_id"]),
                self._id(snapshot_id),
                item["provider"],
                item["entity_type"],
                item["external_id"],
                self._id(item["resolved_media_id"]) if item.get("resolved_media_id") else None,
                item.get("remote_title"),
                item.get("remote_media_type"),
                self._json(item["remote_fields"]),
                item["remote_item_digest"],
                item.get("remote_version"),
                self._date(item["observed_at"]),
            ),
        )

    def create_remote_snapshot(
        self, snapshot: dict[str, Any], items: Sequence[dict[str, Any]]
    ) -> None:
        self._insert_snapshot_row(snapshot)
        stored = self.get_remote_snapshot_by_key(
            str(snapshot["binding_id"]), str(snapshot["request_key"])
        )
        if stored is None or stored["content_digest"] != snapshot["content_digest"]:
            return
        if stored["snapshot_id"] != snapshot["snapshot_id"]:
            return
        for item in items:
            self._insert_snapshot_item(str(snapshot["snapshot_id"]), item)

    def insert_remote_snapshot(self, snapshot: dict[str, Any]) -> None:
        """Inserts the staging snapshot row for a resumable sync run."""
        self._insert_snapshot_row(snapshot)

    def append_remote_snapshot_items(
        self, snapshot_id: str, items: Sequence[dict[str, Any]]
    ) -> None:
        for item in items:
            self.execute(
                "INSERT INTO remote_snapshot_items(snapshot_item_id,snapshot_id,provider,"
                "entity_type,external_id,resolved_media_id,remote_title,remote_media_type,"
                "remote_fields_json,remote_item_digest,remote_version,observed_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(snapshot_id,provider,entity_type,external_id) DO NOTHING",
                (
                    self._id(item["snapshot_item_id"]),
                    self._id(snapshot_id),
                    item["provider"],
                    item["entity_type"],
                    item["external_id"],
                    None,
                    item.get("remote_title"),
                    item.get("remote_media_type"),
                    self._json(item["remote_fields"]),
                    item["remote_item_digest"],
                    item.get("remote_version"),
                    self._date(item["observed_at"]),
                ),
            )

    def update_remote_snapshot_staging(
        self,
        snapshot_id: str,
        *,
        entry_count: int,
        remote_cursor: str | None,
    ) -> None:
        self.execute(
            "UPDATE remote_snapshots SET entry_count=?,remote_cursor=? WHERE snapshot_id=?",
            (entry_count, remote_cursor, self._id(snapshot_id)),
        )

    def update_remote_snapshot_item_resolution(
        self, snapshot_item_id: str, resolved_media_id: str | None
    ) -> None:
        self.execute(
            "UPDATE remote_snapshot_items SET resolved_media_id=? WHERE snapshot_item_id=?",
            (
                self._id(resolved_media_id) if resolved_media_id is not None else None,
                self._id(snapshot_item_id),
            ),
        )

    def finalize_remote_snapshot(
        self,
        snapshot_id: str,
        *,
        content_digest: str,
        completeness: str,
        entry_count: int,
        remote_cursor: str | None,
    ) -> None:
        self.execute(
            "UPDATE remote_snapshots SET content_digest=?,completeness=?,entry_count=?,"
            "remote_cursor=? WHERE snapshot_id=?",
            (
                content_digest,
                completeness,
                entry_count,
                remote_cursor,
                self._id(snapshot_id),
            ),
        )

    def get_remote_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM remote_snapshots WHERE snapshot_id=?", (self._id(snapshot_id),)
            ).fetchone()
        )
        return self._snapshot_row(row)

    def _snapshot_row(self, row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is not None:
            for key in ("snapshot_id", "owner_id", "binding_id"):
                row[key] = str(row[key])
        return row

    def get_remote_snapshot_by_key(
        self, binding_id: str, request_key: str
    ) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM remote_snapshots WHERE binding_id=? AND request_key=?",
                (self._id(binding_id), request_key),
            ).fetchone()
        )
        return self._snapshot_row(row)

    def list_remote_snapshot_items(self, snapshot_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM remote_snapshot_items WHERE snapshot_id=? "
            "ORDER BY provider,entity_type,external_id",
            (self._id(snapshot_id),),
        ).fetchall()
        result = []
        for raw in rows:
            row = _decode_json(self.executor, dict(raw), "remote_fields_json")
            row["remote_fields"] = row.pop("remote_fields_json")
            for key in ("snapshot_item_id", "snapshot_id"):
                row[key] = str(row[key])
            if row.get("resolved_media_id") is not None:
                row["resolved_media_id"] = str(row["resolved_media_id"])
            result.append(row)
        return result

    def get_remote_snapshot_item(self, snapshot_item_id: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM remote_snapshot_items WHERE snapshot_item_id=?",
                (self._id(snapshot_item_id),),
            ).fetchone()
        )
        if row is None:
            return None
        decoded = _decode_json(self.executor, row, "remote_fields_json")
        decoded["remote_fields"] = decoded.pop("remote_fields_json")
        for key in ("snapshot_item_id", "snapshot_id"):
            decoded[key] = str(decoded[key])
        if decoded.get("resolved_media_id") is not None:
            decoded["resolved_media_id"] = str(decoded["resolved_media_id"])
        return decoded

    def list_latest_complete_snapshot_items(
        self,
        binding_id: str,
        *,
        excluding_snapshot_id: str,
        external_account_id: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT snapshot_id FROM remote_snapshots WHERE binding_id=? AND snapshot_id<>? "
            "AND completeness='complete'"
        )
        parameters: list[Any] = [self._id(binding_id), self._id(excluding_snapshot_id)]
        if external_account_id is not None:
            # A merged baseline belongs to the external account that produced it:
            # re-authorizing a different Bangumi account must not look like a
            # remote removal of every item the previous account owned.
            sql += " AND external_account_id=?"
            parameters.append(external_account_id)
        sql += " ORDER BY observed_at DESC,snapshot_id DESC LIMIT 1"
        prior = self.execute(sql, tuple(parameters)).fetchone()
        return self.list_remote_snapshot_items(str(prior["snapshot_id"])) if prior else []

    def create_merge_preview(
        self, preview: dict[str, Any], fields: Sequence[dict[str, Any]]
    ) -> None:
        self.execute(
            "INSERT INTO merge_previews(preview_id,tenant_id,owner_id,actor_principal_id,"
            "authorization_subject_ref,delegation_ref,binding_id,snapshot_id,snapshot_digest,"
            "mapping_version,preview_digest,completeness,status,created_at,expires_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'active',?,?)",
            (
                self._id(preview["preview_id"]),
                preview["tenant_id"],
                self._id(preview["owner_id"]),
                preview["actor_principal_id"],
                self._id(preview["authorization_subject_ref"])
                if preview.get("authorization_subject_ref")
                else None,
                self._id(preview["delegation_ref"]) if preview.get("delegation_ref") else None,
                self._id(preview["binding_id"]),
                self._id(preview["snapshot_id"]),
                preview["snapshot_digest"],
                preview["mapping_version"],
                preview["preview_digest"],
                preview["completeness"],
                self._date(preview["created_at"]),
                self._date(preview["expires_at"]),
            ),
        )
        for item in fields:
            self.execute(
                "INSERT INTO merge_preview_fields(preview_field_id,preview_id,snapshot_item_id,"
                "media_id,field_name,local_record_type,local_record_id,local_revision,"
                "local_value_json,remote_value_json,baseline_value_json,override_value_json,"
                "classification,permitted_choices_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    self._id(item["preview_field_id"]),
                    self._id(preview["preview_id"]),
                    self._id(item["snapshot_item_id"]),
                    self._id(item["media_id"]) if item.get("media_id") else None,
                    item["field"],
                    item.get("local_record_type"),
                    self._id(item["local_record_id"]) if item.get("local_record_id") else None,
                    item["local_revision"],
                    self._json(item["local_value"])
                    if item.get("local_value") is not None
                    else None,
                    self._json(item["remote_value"])
                    if item.get("remote_value") is not None
                    else None,
                    self._json(item["baseline_value"])
                    if item.get("baseline_value") is not None
                    else None,
                    self._json(item["override_value"])
                    if item.get("override_value") is not None
                    else None,
                    item["classification"],
                    self._json(item["permitted_choices"]),
                ),
            )

    def get_merge_preview(self, preview_id: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM merge_previews WHERE preview_id=?", (self._id(preview_id),)
            ).fetchone()
        )
        if row:
            for key in (
                "preview_id",
                "owner_id",
                "authorization_subject_ref",
                "delegation_ref",
                "binding_id",
                "snapshot_id",
            ):
                if row.get(key) is not None:
                    row[key] = str(row[key])
        return row

    def list_merge_preview_fields(self, preview_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT f.*,s.external_id FROM merge_preview_fields AS f "
            "JOIN remote_snapshot_items AS s ON s.snapshot_item_id=f.snapshot_item_id "
            "WHERE f.preview_id=? ORDER BY f.snapshot_item_id,f.field_name",
            (self._id(preview_id),),
        ).fetchall()
        result = []
        for raw in rows:
            row = _decode_json(
                self.executor,
                dict(raw),
                "local_value_json",
                "remote_value_json",
                "baseline_value_json",
                "override_value_json",
                "permitted_choices_json",
            )
            for source, target in (
                ("local_value_json", "local_value"),
                ("remote_value_json", "remote_value"),
                ("baseline_value_json", "baseline_value"),
                ("override_value_json", "override_value"),
                ("permitted_choices_json", "permitted_choices"),
            ):
                row[target] = row.pop(source)
            for key in ("preview_field_id", "preview_id", "snapshot_item_id"):
                row[key] = str(row[key])
            if row.get("media_id") is not None:
                row["media_id"] = str(row["media_id"])
            if row.get("local_record_id") is not None:
                row["local_record_id"] = str(row["local_record_id"])
            result.append(row)
        return result

    def get_latest_merge_decision(
        self, binding_id: str, media_id: str, field: str
    ) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM merge_decisions WHERE binding_id=? AND media_id=? "
                "AND field_name=? ORDER BY occurred_at DESC,decision_id DESC LIMIT 1",
                (self._id(binding_id), self._id(media_id), field),
            ).fetchone()
        )
        return (
            _decode_json(
                self.executor,
                row,
                "remote_value_json",
                "baseline_value_json",
                "override_value_json",
            )
            if row
            else None
        )

    def create_merge_selection(self, selection: dict[str, Any]) -> None:
        self.execute(
            "INSERT INTO merge_selections(selection_id,tenant_id,actor_principal_id,"
            "authorization_subject_ref,delegation_ref,preview_id,snapshot_item_id,field_name,"
            "local_revision,choice,request_key,request_digest,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self._id(selection["selection_id"]),
                selection["tenant_id"],
                selection["actor_principal_id"],
                self._id(selection["authorization_subject_ref"])
                if selection.get("authorization_subject_ref")
                else None,
                self._id(selection["delegation_ref"]) if selection.get("delegation_ref") else None,
                self._id(selection["preview_id"]),
                self._id(selection["snapshot_item_id"]),
                selection["field"],
                selection["local_revision"],
                selection["choice"],
                selection["request_key"],
                selection["request_digest"],
                self._date(selection["created_at"]),
            ),
        )

    def list_merge_selections(
        self, preview_id: str, selection_ids: Sequence[str]
    ) -> list[dict[str, Any]]:
        if not selection_ids:
            return []
        placeholders = ",".join("?" for _ in selection_ids)
        rows = self.execute(
            "SELECT * FROM merge_selections WHERE preview_id=? AND selection_id IN ("
            + placeholders
            + ")",
            (self._id(preview_id), *(self._id(value) for value in selection_ids)),
        ).fetchall()
        result = []
        for raw in rows:
            row = dict(raw)
            for key in (
                "selection_id",
                "authorization_subject_ref",
                "delegation_ref",
                "preview_id",
                "snapshot_item_id",
            ):
                if row.get(key) is not None:
                    row[key] = str(row[key])
            result.append(row)
        return result

    def create_merge_confirmation(self, confirmation: dict[str, Any]) -> None:
        self.execute(
            "INSERT INTO merge_confirmations(confirmation_id,confirmation_digest,tenant_id,"
            "actor_principal_id,authorization_subject_ref,delegation_key,preview_id,"
            "selection_digest,operation_key,expires_at,consumed_at,consumed_by_operation_id,"
            "created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,NULL,NULL,?)",
            (
                self._id(confirmation["confirmation_id"]),
                confirmation["confirmation_digest"],
                confirmation["tenant_id"],
                confirmation["actor_principal_id"],
                self._id(confirmation["authorization_subject_ref"]),
                confirmation["delegation_key"],
                self._id(confirmation["preview_id"]),
                confirmation["selection_digest"],
                confirmation["operation_key"],
                self._date(confirmation["expires_at"]),
                self._date(confirmation["created_at"]),
            ),
        )

    def get_merge_confirmation(self, confirmation_digest: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM merge_confirmations WHERE confirmation_digest=?",
                (confirmation_digest,),
            ).fetchone()
        )
        if row:
            for key in (
                "confirmation_id",
                "authorization_subject_ref",
                "preview_id",
                "consumed_by_operation_id",
            ):
                if row.get(key) is not None:
                    row[key] = str(row[key])
        return row

    def get_merge_confirmation_by_selection(
        self, preview_id: str, selection_digest: str, operation_key: str
    ) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM merge_confirmations WHERE preview_id=? AND selection_digest=? "
                "AND operation_key=?",
                (self._id(preview_id), selection_digest, operation_key),
            ).fetchone()
        )
        if row:
            for key in ("confirmation_id", "authorization_subject_ref", "preview_id"):
                if row.get(key) is not None:
                    row[key] = str(row[key])
        return row

    def consume_merge_confirmation(self, confirmation_id: str, operation_id: str, now: str) -> int:
        result = self.execute(
            "UPDATE merge_confirmations SET consumed_at=?,consumed_by_operation_id=? "
            "WHERE confirmation_id=? AND consumed_at IS NULL",
            (self._date(now), self._id(operation_id), self._id(confirmation_id)),
        )
        return int(result.rowcount or 0)

    def get_merge_operation_by_key(
        self,
        *,
        tenant_id: str,
        actor_principal_id: str,
        authorization_subject_key: str,
        delegation_key: str,
        request_key: str,
    ) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM merge_operations WHERE tenant_id=? AND actor_principal_id=? "
                "AND authorization_subject_key=? AND delegation_key=? AND request_key=?",
                (
                    tenant_id,
                    actor_principal_id,
                    authorization_subject_key,
                    delegation_key,
                    request_key,
                ),
            ).fetchone()
        )
        return self._operation_row(row)

    def create_merge_operation(self, operation: dict[str, Any]) -> bool:
        result = self.execute(
            "INSERT INTO merge_operations(operation_id,tenant_id,owner_id,actor_principal_id,"
            "authorization_subject_ref,authorization_subject_key,delegation_ref,delegation_key,"
            "preview_id,confirmation_id,request_key,request_digest,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?) ON CONFLICT(tenant_id,"
            "actor_principal_id,authorization_subject_key,delegation_key,request_key) DO NOTHING",
            (
                self._id(operation["operation_id"]),
                operation["tenant_id"],
                self._id(operation["owner_id"]),
                operation["actor_principal_id"],
                self._id(operation["authorization_subject_ref"])
                if operation.get("authorization_subject_ref")
                else None,
                operation["authorization_subject_key"],
                self._id(operation["delegation_ref"]) if operation.get("delegation_ref") else None,
                operation["delegation_key"],
                self._id(operation["preview_id"]),
                self._id(operation["confirmation_id"]),
                operation["request_key"],
                operation["request_digest"],
                self._date(operation["created_at"]),
                self._date(operation["updated_at"]),
            ),
        )
        return bool(result.rowcount)

    def _operation_row(self, row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row:
            for key in (
                "operation_id",
                "owner_id",
                "authorization_subject_ref",
                "delegation_ref",
                "preview_id",
                "confirmation_id",
            ):
                if row.get(key) is not None:
                    row[key] = str(row[key])
        return row

    def get_merge_operation(self, operation_id: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM merge_operations WHERE operation_id=?", (self._id(operation_id),)
            ).fetchone()
        )
        return self._operation_row(row)

    def lock_merge_operation(self, operation_id: str) -> None:
        if self.executor.dialect == "postgresql":
            self.execute(
                "SELECT operation_id FROM merge_operations WHERE operation_id=? FOR UPDATE",
                (self._id(operation_id),),
            ).fetchone()
        else:
            self.execute(
                "UPDATE merge_operations SET operation_id=operation_id WHERE operation_id=?",
                (self._id(operation_id),),
            )

    def create_merge_item_receipt(self, receipt: dict[str, Any]) -> None:
        self.execute(
            "INSERT INTO merge_item_receipts(item_receipt_id,operation_id,snapshot_item_id,"
            "media_id,status,decision_ids_json,result_revisions_json,error_code,created_at,"
            "completed_at) VALUES(?,?,?,?,'pending','[]','{}',NULL,?,NULL)",
            (
                self._id(receipt["item_receipt_id"]),
                self._id(receipt["operation_id"]),
                self._id(receipt["snapshot_item_id"]),
                self._id(receipt["media_id"]) if receipt.get("media_id") else None,
                self._date(receipt["created_at"]),
            ),
        )

    def list_merge_item_receipts(self, operation_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM merge_item_receipts WHERE operation_id=? ORDER BY item_receipt_id",
            (self._id(operation_id),),
        ).fetchall()
        result = []
        for raw in rows:
            row = _decode_json(
                self.executor, dict(raw), "decision_ids_json", "result_revisions_json"
            )
            for source, target in (
                ("decision_ids_json", "decision_ids"),
                ("result_revisions_json", "result_revisions"),
            ):
                row[target] = row.pop(source)
            for key in ("item_receipt_id", "operation_id", "snapshot_item_id"):
                row[key] = str(row[key])
            if row.get("media_id") is not None:
                row["media_id"] = str(row["media_id"])
            result.append(row)
        return result

    def get_merge_item_receipt_status(self, item_receipt_id: str) -> str | None:
        row = _row(
            self.execute(
                "SELECT status FROM merge_item_receipts WHERE item_receipt_id=?",
                (self._id(item_receipt_id),),
            ).fetchone()
        )
        return str(row["status"]) if row is not None else None

    def finish_merge_item_receipt(
        self,
        item_receipt_id: str,
        *,
        status: str,
        decision_ids: Sequence[str],
        result_revisions: dict[str, int],
        error_code: str | None,
        now: str,
        media_id: str | None = None,
    ) -> int:
        result = self.execute(
            "UPDATE merge_item_receipts SET status=?,decision_ids_json=?,"
            "result_revisions_json=?,error_code=?,completed_at=?,media_id=COALESCE(?,media_id) "
            "WHERE item_receipt_id=? AND status='pending'",
            (
                status,
                self._json(list(decision_ids)),
                self._json(result_revisions),
                error_code,
                self._date(now),
                self._id(media_id) if media_id else None,
                self._id(item_receipt_id),
            ),
        )
        return int(result.rowcount or 0)

    def update_merge_operation_status(self, operation_id: str, status: str, now: str) -> None:
        self.execute(
            "UPDATE merge_operations SET status=?,updated_at=?,completed_at=? WHERE operation_id=?",
            (
                status,
                self._date(now),
                self._date(now) if status != "pending" else None,
                self._id(operation_id),
            ),
        )

    def create_merge_decision(self, decision: dict[str, Any]) -> None:
        self.execute(
            "INSERT INTO merge_decisions(decision_id,operation_id,item_receipt_id,binding_id,"
            "snapshot_id,snapshot_item_id,media_id,field_name,choice,local_record_type,"
            "local_record_id,local_revision_before,local_revision_after,remote_value_json,"
            "baseline_value_json,override_value_json,occurred_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self._id(decision["decision_id"]),
                self._id(decision["operation_id"]),
                self._id(decision["item_receipt_id"]),
                self._id(decision["binding_id"]),
                self._id(decision["snapshot_id"]),
                self._id(decision["snapshot_item_id"]),
                self._id(decision["media_id"]) if decision.get("media_id") else None,
                decision["field"],
                decision["choice"],
                decision.get("local_record_type"),
                self._id(decision["local_record_id"]) if decision.get("local_record_id") else None,
                decision["local_revision_before"],
                decision.get("local_revision_after"),
                self._json(decision["remote_value"])
                if decision.get("remote_value") is not None
                else None,
                self._json(decision["baseline_value"])
                if decision.get("baseline_value") is not None
                else None,
                self._json(decision["override_value"])
                if decision.get("override_value") is not None
                else None,
                self._date(decision["occurred_at"]),
            ),
        )


class MediaMergeStore:
    """Creates one merge repository on the selected business database transaction."""

    def __init__(self, repositories: Any) -> None:
        self.repositories = repositories

    @contextmanager
    def transaction(self) -> Iterator[MediaMergeRepository]:
        with self.repositories.transaction() as tx:
            yield MediaMergeRepository(tx)
