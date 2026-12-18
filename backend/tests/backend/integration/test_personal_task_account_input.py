"""Account-snapshot evidence is readable as frozen Personal task input."""

from __future__ import annotations

import asyncio
from typing import Any

from personal_p5_support import context, fixture

from harness_adapters.personal_task_query import CompositePersonalTaskTranscriptReader
from otakuneko_backend.personal_task_input import (
    AccountSnapshotItemText,
    AccountSnapshotTaskReader,
    AccountSnapshotTextReader,
)
from otakuneko_personal.account_snapshot_evidence import (
    ACCOUNT_SNAPSHOT_OWNER_SERVICE,
    account_snapshot_scope,
)
from otakuneko_personal.contracts import SourceRef, TrustedPersonalContext

_BINDING_ID = "042c73fd-d4ae-4c82-9290-d456702fc06c"


class _FakeItemReader(AccountSnapshotTextReader):
    def __init__(self, item: AccountSnapshotItemText | None) -> None:
        self.item = item
        self.calls: list[tuple[str, str, str, str, str]] = []

    def read_item_text(
        self,
        tenant_id: str,
        owner_id: str,
        provider: str,
        entity_type: str,
        external_id: str,
    ) -> AccountSnapshotItemText | None:
        self.calls.append((tenant_id, owner_id, provider, entity_type, external_id))
        return self.item


def _source(
    *,
    owner_service: str = ACCOUNT_SNAPSHOT_OWNER_SERVICE,
    source_kind: str = "bangumi.account.subject",
    source_id: str = f"{_BINDING_ID}:607340",
    source_version: str = "sha256:fa294029",
    access_scope: str = account_snapshot_scope(),
) -> SourceRef:
    value: dict[str, Any] = dict(fixture()["source"])
    value.update(
        owner_service=owner_service,
        source_kind=source_kind,
        source_id=source_id,
        source_version=source_version,
        access_scope=access_scope,
    )
    return SourceRef(**value)


def _trusted(*, scopes: frozenset[str] | None = None) -> TrustedPersonalContext:
    if scopes is None:
        scopes = frozenset(
            {"personal.learning.read", "personal.learning.write", account_snapshot_scope()}
        )
    return context(scopes=scopes)


_ITEM = AccountSnapshotItemText(
    binding_id=_BINDING_ID,
    digest="sha256:fa294029",
    text='subject:607340 | 葬送的芙莉莲 | anime | {"rating": 8, "status": "completed"}',
)


def test_reads_the_stored_snapshot_item_as_untrusted_user_input() -> None:
    trusted = _trusted()
    source = _source()
    reader = AccountSnapshotTaskReader(_FakeItemReader(_ITEM))

    version = asyncio.run(reader.current_source_version(trusted, source))
    hit = asyncio.run(reader.read_authorized_source(trusted, source, "subject:607340"))

    assert version == _ITEM.digest
    assert hit is not None
    assert hit.role == "user"
    assert "葬送的芙莉莲" in hit.text


def test_rejects_a_rotated_snapshot_digest() -> None:
    trusted = _trusted()
    stale = _source(source_version="sha256:olddigest")
    reader = AccountSnapshotTaskReader(_FakeItemReader(_ITEM))

    assert asyncio.run(reader.read_authorized_source(trusted, stale, "subject:607340")) is None


def test_rejects_a_snapshot_from_a_replaced_binding() -> None:
    trusted = _trusted()
    source = _source(source_id="00000000-0000-4000-8000-000000000000:607340")
    item = AccountSnapshotItemText(binding_id=_BINDING_ID, digest=source.source_version, text="x")
    reader = AccountSnapshotTaskReader(_FakeItemReader(item))

    assert asyncio.run(reader.read_authorized_source(trusted, source, "subject:607340")) is None


def test_requires_the_external_source_read_scope() -> None:
    trusted = _trusted(scopes=frozenset({"personal.learning.read", "personal.learning.write"}))
    reader = AccountSnapshotTaskReader(_FakeItemReader(_ITEM))

    assert asyncio.run(reader.current_source_version(trusted, _source())) is None
    assert asyncio.run(reader.read_authorized_source(trusted, _source(), "subject:607340")) is None


def test_missing_snapshot_item_stays_unreadable() -> None:
    trusted = _trusted()
    reader = AccountSnapshotTaskReader(_FakeItemReader(None))

    assert asyncio.run(reader.current_source_version(trusted, _source())) is None


def test_composite_reader_routes_by_owner_service() -> None:
    trusted = _trusted()
    account_reader = AccountSnapshotTaskReader(_FakeItemReader(_ITEM))
    composite = CompositePersonalTaskTranscriptReader(
        {ACCOUNT_SNAPSHOT_OWNER_SERVICE: account_reader}
    )
    session_source = _source(owner_service="session", access_scope="session:read")

    assert asyncio.run(composite.current_source_version(trusted, _source())) == _ITEM.digest
    assert asyncio.run(composite.current_source_version(trusted, session_source)) is None
