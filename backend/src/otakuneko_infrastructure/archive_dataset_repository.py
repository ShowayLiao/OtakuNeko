"""Persistence for installed catalog datasets (``catalog_datasets`` table)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from otakuneko_infrastructure.repositories import BusinessRepositories, _dict

_DATASET_COLUMNS = (
    "dataset_id",
    "provider",
    "source_id",
    "version",
    "status",
    "record_count",
    "checksum",
    "index_path",
    "manifest_json",
    "error_code",
    "created_at",
    "updated_at",
    "activated_at",
)
_MUTABLE_COLUMNS = (
    "status",
    "record_count",
    "checksum",
    "index_path",
    "manifest_json",
    "error_code",
    "activated_at",
)


class DatasetConflictError(RuntimeError):
    """A dataset row conflicts with the requested (source_id, version)."""

    def __init__(self, code: str = "conflict") -> None:
        super().__init__(code)
        self.code = code


class CatalogDatasetRepository(BusinessRepositories):
    """Dataset registry; every method is meant to run inside one transaction."""

    def create_dataset(
        self,
        *,
        provider: str,
        source_id: str,
        version: str,
        checksum: str | None,
        now: str,
        dataset_id: str | None = None,
        status: str = "staged",
        index_path: str | None = None,
    ) -> dict[str, Any]:
        dataset_id = dataset_id or str(uuid4())
        parameters = (
            self._id(dataset_id),
            provider,
            source_id,
            version,
            status,
            0,
            checksum,
            index_path,
            None,
            None,
            self._date(now),
            self._date(now),
            None,
        )
        sql = (
            f"INSERT INTO catalog_datasets({', '.join(_DATASET_COLUMNS)}) "
            f"VALUES({', '.join('?' for _ in _DATASET_COLUMNS)})"
        )
        try:
            self.execute(sql, parameters)
        except Exception as error:
            if _is_unique_violation(error):
                raise DatasetConflictError() from error
            raise
        created = self.get_dataset(dataset_id)
        if created is None:  # pragma: no cover - defensive
            raise RuntimeError("dataset was not persisted")
        return created

    def get_dataset(self, dataset_id: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM catalog_datasets WHERE dataset_id = ?",
                (self._id(dataset_id),),
            ).fetchone()
        )
        return _dataset_result(self, row)

    def get_by_version(self, source_id: str, version: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM catalog_datasets WHERE source_id = ? AND version = ?",
                (source_id, version),
            ).fetchone()
        )
        return _dataset_result(self, row)

    def get_active(self, source_id: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM catalog_datasets WHERE source_id = ? AND status = 'active' LIMIT 1",
                (source_id,),
            ).fetchone()
        )
        return _dataset_result(self, row)

    def list_datasets(
        self, *, source_id: str | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        if source_id is None:
            rows = self.execute(
                "SELECT * FROM catalog_datasets ORDER BY source_id, created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        else:
            rows = self.execute(
                "SELECT * FROM catalog_datasets WHERE source_id = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (source_id, int(limit)),
            ).fetchall()
        return [
            result
            for row in rows
            if row is not None and (result := _dataset_result(self, _dict(row))) is not None
        ]

    def update_dataset(
        self,
        dataset_id: str,
        *,
        now: str,
        status: str | None = None,
        record_count: int | None = None,
        checksum: str | None = None,
        index_path: str | None = None,
        manifest: dict[str, Any] | None = None,
        manifest_present: bool = False,
        error_code: str | None = None,
        error_present: bool = False,
        activated_at: str | None = None,
        activated_present: bool = False,
    ) -> dict[str, Any] | None:
        assignments: list[str] = ["updated_at = ?"]
        parameters: list[Any] = [self._date(now)]
        if status is not None:
            assignments.append("status = ?")
            parameters.append(status)
        if record_count is not None:
            assignments.append("record_count = ?")
            parameters.append(int(record_count))
        if checksum is not None:
            assignments.append("checksum = ?")
            parameters.append(checksum)
        if index_path is not None:
            assignments.append("index_path = ?")
            parameters.append(index_path)
        if manifest_present:
            assignments.append("manifest_json = ?")
            parameters.append(self._json(manifest) if manifest is not None else None)
        if error_present:
            assignments.append("error_code = ?")
            parameters.append(error_code)
        if activated_present:
            assignments.append("activated_at = ?")
            parameters.append(None if activated_at is None else self._date(activated_at))
        parameters.append(self._id(dataset_id))
        cursor = self.execute(
            f"UPDATE catalog_datasets SET {', '.join(assignments)} WHERE dataset_id = ?",
            tuple(parameters),
        )
        if not _rowcount(cursor):
            return None
        return self.get_dataset(dataset_id)

    def activate(self, dataset_id: str, *, source_id: str, now: str) -> dict[str, Any] | None:
        """Atomically supersede the previous active row and mark this one active."""
        self.execute(
            "UPDATE catalog_datasets SET status = 'superseded', updated_at = ? "
            "WHERE source_id = ? AND status = 'active' AND dataset_id <> ?",
            (self._date(now), source_id, self._id(dataset_id)),
        )
        cursor = self.execute(
            "UPDATE catalog_datasets SET status = 'active', activated_at = ?, updated_at = ? "
            "WHERE dataset_id = ? AND status IN ('staged','building','ready','active')",
            (self._date(now), self._date(now), self._id(dataset_id)),
        )
        if not _rowcount(cursor):
            return None
        return self.get_dataset(dataset_id)

    def superseded_with_index(self, source_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM catalog_datasets WHERE source_id = ? AND status = 'superseded' "
            "AND index_path IS NOT NULL ORDER BY activated_at",
            (source_id,),
        ).fetchall()
        return [
            result
            for row in rows
            if row is not None and (result := _dataset_result(self, _dict(row))) is not None
        ]

    def remove_dataset(
        self, dataset_id: str, *, now: str, error_code: str = "removed"
    ) -> dict[str, Any] | None:
        cursor = self.execute(
            "UPDATE catalog_datasets SET status = 'removed', error_code = ?, updated_at = ? "
            "WHERE dataset_id = ? AND status <> 'removed'",
            (error_code, self._date(now), self._id(dataset_id)),
        )
        if not _rowcount(cursor):
            return None
        return self.get_dataset(dataset_id)


def _dataset_result(
    repository: CatalogDatasetRepository, row: dict[str, Any] | None
) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    result["manifest"] = repository.executor.json_result(result.pop("manifest_json"))
    result["dataset_id"] = str(result["dataset_id"])
    for column in ("created_at", "updated_at", "activated_at"):
        result[column] = _iso(result.get(column))
    result["record_count"] = int(result.get("record_count") or 0)
    return result


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _rowcount(cursor: Any) -> bool:
    count = getattr(cursor, "rowcount", None)
    if count is None:
        return True
    try:
        return int(count) > 0
    except (TypeError, ValueError):
        return True


def _is_unique_violation(error: Exception) -> bool:
    if type(error).__name__ in {"IntegrityError", "UniqueViolation"}:
        return True
    return getattr(error, "sqlstate", None) == "23505"


__all__ = ["CatalogDatasetRepository", "DatasetConflictError"]
