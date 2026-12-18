"""In-memory source-settings store for service/registry tests."""

from __future__ import annotations

from collections.abc import Sequence

from otakuneko_services.provider_settings import (
    SourceSettings,
    SourceSettingsConflict,
)


class MemorySourceSettingsStore:
    """CAS-guarded in-memory ``SourceSettingsStore``; mirrors repository semantics."""

    def __init__(self, settings: Sequence[SourceSettings] = ()) -> None:
        self._rows: dict[str, SourceSettings] = {item.source_id: item for item in settings}
        self.upserts: list[tuple[str, int]] = []

    def list_all(self) -> tuple[SourceSettings, ...]:
        return tuple(self._rows[source_id] for source_id in sorted(self._rows))

    def get(self, source_id: str) -> SourceSettings | None:
        return self._rows.get(source_id)

    def upsert(
        self,
        settings: SourceSettings,
        *,
        expected_revision: int | None = None,
    ) -> SourceSettings:
        current = self._rows.get(settings.source_id)
        current_revision = current.revision if current is not None else 0
        expected = settings.revision - 1 if expected_revision is None else expected_revision
        if expected != current_revision:
            raise SourceSettingsConflict(settings.source_id, current_revision=current_revision)
        self._rows[settings.source_id] = settings
        self.upserts.append((settings.source_id, settings.revision))
        return settings


__all__ = ["MemorySourceSettingsStore"]
