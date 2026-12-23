"""Owner-scoped persistence for managed attachments and their message links.

Persistence stays in the business database so attachment bytes keep a single
owner and lifecycle authority. The service layer injects this repository; the
repository never touches the filesystem and never exposes object keys.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from otakuneko_infrastructure.database import PostgresDatabase, SqliteDatabase
from otakuneko_services.attachments import AttachmentRecord, AttachmentStatus

_COLUMNS = """
    attachment_id, owner_ref, tenant_id, filename, content_type, size_bytes,
    sha256, status, failure_reason, created_at, updated_at
"""
_LIVE_STATUSES = ("uploading", "processing", "ready")
_ORPHAN_STATUSES = ("ready", "failed")


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _as_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _as_record(row: Any) -> AttachmentRecord:
    return AttachmentRecord(
        attachment_id=str(row["attachment_id"]),
        owner_ref=str(row["owner_ref"]),
        tenant_id=str(row["tenant_id"]),
        filename=str(row["filename"]),
        content_type=str(row["content_type"]),
        size_bytes=int(row["size_bytes"]),
        sha256=str(row["sha256"]),
        status=AttachmentStatus(str(row["status"])),
        created_at=_as_datetime(row["created_at"]),
        updated_at=_as_datetime(row["updated_at"]),
        failure_reason=None if row["failure_reason"] is None else str(row["failure_reason"]),
    )


class AttachmentRepository:
    """Short-transaction attachment metadata access bound to one database."""

    def __init__(self, database: SqliteDatabase | PostgresDatabase) -> None:
        self.database = database

    def create(self, record: AttachmentRecord) -> None:
        with self.database.transaction() as executor:
            executor.execute(
                f"""
                INSERT INTO attachments ({_COLUMNS})
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.attachment_id,
                    record.owner_ref,
                    record.tenant_id,
                    record.filename,
                    record.content_type,
                    record.size_bytes,
                    record.sha256,
                    record.status.value,
                    record.failure_reason,
                    executor.date_value(_iso(record.created_at)),
                    executor.date_value(_iso(record.updated_at)),
                ),
            )

    def find(
        self, *, tenant_id: str, owner_ref: str, attachment_id: str
    ) -> AttachmentRecord | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                f"""
                SELECT {_COLUMNS} FROM attachments
                WHERE attachment_id = ? AND tenant_id = ? AND owner_ref = ?
                """,
                (attachment_id, tenant_id, owner_ref),
            ).fetchone()
        return None if row is None else _as_record(row)

    def quota_used(self, *, tenant_id: str, owner_ref: str) -> int:
        placeholders = ", ".join("?" for _ in _LIVE_STATUSES)
        with self.database.transaction() as executor:
            row = executor.execute(
                f"""
                SELECT COALESCE(SUM(size_bytes), 0) AS total FROM attachments
                WHERE tenant_id = ? AND owner_ref = ? AND status IN ({placeholders})
                """,
                (tenant_id, owner_ref, *_LIVE_STATUSES),
            ).fetchone()
        return int(row["total"]) if row is not None else 0

    def total_quota_used(self) -> int:
        placeholders = ", ".join("?" for _ in _LIVE_STATUSES)
        with self.database.transaction() as executor:
            row = executor.execute(
                f"""
                SELECT COALESCE(SUM(size_bytes), 0) AS total FROM attachments
                WHERE status IN ({placeholders})
                """,
                _LIVE_STATUSES,
            ).fetchone()
        return int(row["total"]) if row is not None else 0

    def linked_message_count(self, attachment_id: str) -> int:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT COUNT(*) AS total FROM attachment_links WHERE attachment_id = ?",
                (attachment_id,),
            ).fetchone()
        return int(row["total"]) if row is not None else 0

    def mark_cancelled(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        attachment_id: str,
        updated_at: datetime,
    ) -> bool:
        with self.database.transaction() as executor:
            cursor = executor.execute(
                """
                UPDATE attachments SET status = 'cancelled', updated_at = ?
                WHERE attachment_id = ? AND tenant_id = ? AND owner_ref = ?
                  AND status IN ('ready', 'failed')
                """,
                (executor.date_value(_iso(updated_at)), attachment_id, tenant_id, owner_ref),
            )
            return bool(cursor.rowcount)

    def link_many(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        run_id: str,
        entry_id: str,
        attachment_ids: list[str],
        created_at: datetime,
    ) -> None:
        with self.database.transaction() as executor:
            for attachment_id in attachment_ids:
                executor.execute(
                    """
                    INSERT INTO attachment_links
                        (attachment_id, run_id, entry_id, owner_ref, tenant_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(attachment_id, run_id, entry_id) DO NOTHING
                    """,
                    (
                        attachment_id,
                        run_id,
                        entry_id,
                        owner_ref,
                        tenant_id,
                        executor.date_value(_iso(created_at)),
                    ),
                )

    def links_for_runs(
        self, *, tenant_id: str, owner_ref: str, run_ids: list[str]
    ) -> dict[str, tuple[str, ...]]:
        if not run_ids:
            return {}
        placeholders = ", ".join("?" for _ in run_ids)
        with self.database.transaction() as executor:
            rows = executor.execute(
                f"""
                SELECT run_id, attachment_id FROM attachment_links
                WHERE tenant_id = ? AND owner_ref = ? AND run_id IN ({placeholders})
                ORDER BY created_at ASC, attachment_id ASC
                """,
                (tenant_id, owner_ref, *run_ids),
            ).fetchall()
        collected: dict[str, list[str]] = {}
        for row in rows:
            collected.setdefault(str(row["run_id"]), []).append(str(row["attachment_id"]))
        return {run_id: tuple(ids) for run_id, ids in collected.items()}

    def delete_links_for_runs(
        self, *, tenant_id: str, owner_ref: str, run_ids: tuple[str, ...] | list[str]
    ) -> int:
        if not run_ids:
            return 0
        placeholders = ", ".join("?" for _ in run_ids)
        with self.database.transaction() as executor:
            cursor = executor.execute(
                f"""
                DELETE FROM attachment_links
                WHERE tenant_id = ? AND owner_ref = ? AND run_id IN ({placeholders})
                """,
                (tenant_id, owner_ref, *run_ids),
            )
            return int(cursor.rowcount)

    def list_orphans(self, cutoff: datetime) -> list[AttachmentRecord]:
        status_placeholders = ", ".join("?" for _ in _ORPHAN_STATUSES)
        with self.database.transaction() as executor:
            rows = executor.execute(
                f"""
                SELECT {_COLUMNS} FROM attachments AS candidates
                WHERE candidates.status IN ({status_placeholders})
                  AND candidates.created_at < ?
                  AND NOT EXISTS (
                      SELECT 1 FROM attachment_links AS links
                      WHERE links.attachment_id = candidates.attachment_id
                  )
                ORDER BY candidates.created_at ASC
                """,
                (*_ORPHAN_STATUSES, executor.date_value(_iso(cutoff))),
            ).fetchall()
        return [_as_record(row) for row in rows]

    def delete_orphan(self, attachment_id: str, cutoff: datetime) -> bool:
        status_placeholders = ", ".join("?" for _ in _ORPHAN_STATUSES)
        with self.database.transaction() as executor:
            cursor = executor.execute(
                f"""
                DELETE FROM attachments
                WHERE attachment_id = ? AND status IN ({status_placeholders})
                  AND created_at < ?
                  AND NOT EXISTS (
                      SELECT 1 FROM attachment_links AS links
                      WHERE links.attachment_id = attachments.attachment_id
                  )
                """,
                (
                    attachment_id,
                    *_ORPHAN_STATUSES,
                    executor.date_value(_iso(cutoff)),
                ),
            )
            return bool(cursor.rowcount)

    def delete_owner(self, *, tenant_id: str, owner_ref: str) -> tuple[str, ...]:
        with self.database.transaction() as executor:
            rows = executor.execute(
                "SELECT attachment_id FROM attachments WHERE tenant_id = ? AND owner_ref = ?",
                (tenant_id, owner_ref),
            ).fetchall()
            attachment_ids = tuple(str(row["attachment_id"]) for row in rows)
            executor.execute(
                "DELETE FROM attachment_links WHERE tenant_id = ? AND owner_ref = ?",
                (tenant_id, owner_ref),
            )
            executor.execute(
                "DELETE FROM attachments WHERE tenant_id = ? AND owner_ref = ?",
                (tenant_id, owner_ref),
            )
        return attachment_ids
