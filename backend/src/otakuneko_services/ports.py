from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any, Protocol

from otakuneko_services.contracts import ExternalIdentityAssertion


class RepositorySet(Protocol):
    def migrate(self) -> None: ...

    def transaction(self) -> AbstractContextManager[Any]: ...


class ExternalIdentityVerifier(Protocol):
    def verify(self, credential: str) -> ExternalIdentityAssertion: ...


class IdentityRepository(Protocol):
    def get_user(self, tenant_id: str, user_id: str) -> Any | None: ...

    def get_identity(self, issuer: str, stable_subject: str) -> Any | None: ...


class MediaRepository(Protocol):
    def get_local_media(self, tenant_id: str, owner_id: str, media_id: str) -> Any | None: ...


class LibraryRepository(Protocol):
    def get_library_item(self, tenant_id: str, owner_id: str, media_id: str) -> Any | None: ...


class ProgressRepository(Protocol):
    def get_progress(
        self, tenant_id: str, owner_id: str, media_id: str, kind: str, unit_kind: str
    ) -> Any | None: ...


class CalendarRepository(Protocol):
    def get_calendar_entry(self, tenant_id: str, owner_id: str, entry_id: str) -> Any | None: ...
