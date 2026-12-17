"""Persistence adapter for application-level source settings (``source_settings``)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from otakuneko_infrastructure.repositories import BusinessRepositories, _dict
from otakuneko_services.provider_settings import SourceSettings, SourceSettingsConflict

_COLUMNS = ("source_id", "enabled", "configuration", "revision", "updated_at")
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM source_settings"


def _timestamp_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value.isoformat())


class SourceSettingsRepository(BusinessRepositories):
    """CAS-guarded access to persisted source settings; call inside one transaction."""

    def list_all(self) -> tuple[SourceSettings, ...]:
        rows = self.execute(f"{_SELECT} ORDER BY source_id").fetchall()
        return tuple(self._settings(row) for row in rows)

    def get(self, source_id: str) -> SourceSettings | None:
        row = _dict(self.execute(f"{_SELECT} WHERE source_id=?", (source_id,)).fetchone())
        return self._settings(row) if row is not None else None

    def upsert(
        self,
        settings: SourceSettings,
        *,
        expected_revision: int | None = None,
    ) -> SourceSettings:
        expected = settings.revision - 1 if expected_revision is None else expected_revision
        if settings.revision != expected + 1 or expected < 0:
            raise ValueError("revision must advance by exactly one")
        updated_at = settings.updated_at or datetime.now(UTC).isoformat()
        sql = (
            "INSERT INTO source_settings(source_id, enabled, configuration, revision, updated_at) "
            "VALUES(?, ?, ?, ?, ?) "
            "ON CONFLICT(source_id) DO UPDATE SET "
            "enabled=excluded.enabled, configuration=excluded.configuration, "
            "revision=excluded.revision, updated_at=excluded.updated_at "
            "WHERE source_settings.revision=?"
        )
        cursor = self.execute(
            sql,
            (
                settings.source_id,
                self._bool(settings.enabled),
                self._json(dict(settings.configuration)),
                settings.revision,
                self._date(updated_at),
                expected,
            ),
        )
        if cursor.rowcount != 1:
            current = self.get(settings.source_id)
            raise SourceSettingsConflict(
                settings.source_id,
                current_revision=current.revision if current is not None else None,
            )
        persisted = self.get(settings.source_id)
        if persisted is None:  # pragma: no cover - defensive
            raise RuntimeError("source settings were not persisted")
        return persisted

    def _settings(self, row: Any) -> SourceSettings:
        return SourceSettings(
            source_id=str(row["source_id"]),
            enabled=bool(row["enabled"]),
            configuration=self.executor.json_result(row["configuration"]) or {},
            revision=int(row["revision"]),
            updated_at=_timestamp_text(row["updated_at"]),
        )

    def _bool(self, value: bool) -> Any:
        return int(value) if self.dialect == "sqlite" else value


class RepositorySourceSettingsStore:
    """Transaction-per-call adapter implementing the ``SourceSettingsStore`` port."""

    def __init__(self, repositories: Any) -> None:
        self._repositories = repositories

    def list_all(self) -> tuple[SourceSettings, ...]:
        with self._repositories.transaction() as transaction:
            return SourceSettingsRepository(transaction.executor).list_all()

    def get(self, source_id: str) -> SourceSettings | None:
        with self._repositories.transaction() as transaction:
            return SourceSettingsRepository(transaction.executor).get(source_id)

    def upsert(
        self,
        settings: SourceSettings,
        *,
        expected_revision: int | None = None,
    ) -> SourceSettings:
        with self._repositories.transaction() as transaction:
            return SourceSettingsRepository(transaction.executor).upsert(
                settings, expected_revision=expected_revision
            )


__all__ = ["RepositorySourceSettingsStore", "SourceSettingsRepository"]
