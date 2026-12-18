from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from otakuneko_services.collection_sync import CollectionSyncService, summarize_preview
from otakuneko_services.contracts import ServiceError


@dataclass(frozen=True)
class Field:
    classification: str
    permitted_choices: tuple[str, ...]
    field: str = "__mapping__"
    item_id: str = "item-1"


@dataclass(frozen=True)
class Preview:
    completeness: str
    fields: tuple[Field, ...]


def test_summary_counts_importable_items_once_and_preserves_manual_differences() -> None:
    preview = Preview(
        completeness="complete",
        fields=(
            Field("mapping_missing", ("use_remote", "skip"), item_id="item-1"),
            Field("mapping_missing", ("use_remote", "skip"), item_id="item-2"),
            Field("both_changed", ("keep_local", "use_remote", "skip"), "rating"),
            Field("equal", ("keep_local", "use_remote", "skip"), "status"),
        ),
    )

    summary = summarize_preview(preview)

    assert summary.importable_items == 2
    assert summary.manual_items == 1
    assert summary.unchanged_fields == 1
    assert summary.completeness == "complete"


def test_create_preview_composes_snapshot_and_local_preview_with_stable_keys() -> None:
    class AccountSync:
        async def create_remote_snapshot(self, context, *, binding_id, request_key):
            calls.append(("snapshot", context, binding_id, request_key))
            return type("Snapshot", (), {"snapshot_id": "snapshot-1"})()

    class MediaMerge:
        async def create_preview(self, context, snapshot_id, *, request_key):
            calls.append(("preview", context, snapshot_id, request_key))
            return Preview("complete", (Field("mapping_missing", ("use_remote", "skip")),))

    calls = []
    context = object()
    service = CollectionSyncService(AccountSync(), MediaMerge())

    result = asyncio.run(
        service.create_preview(context, binding_id="binding-1", request_key="sync-1")
    )

    assert [call[0] for call in calls] == ["snapshot", "preview"]
    assert calls[0][1:] == (context, "binding-1", "sync-1:snapshot")
    assert calls[1][1:] == (context, "snapshot-1", "sync-1:preview")
    assert result.summary.importable_items == 1


@dataclass(frozen=True)
class _Binding:
    binding_id: str
    provider: str
    status: str


def _service_with_bindings(bindings: tuple[_Binding, ...]) -> CollectionSyncService:
    class AccountSync:
        async def list_bindings(self, context):
            return bindings

    return CollectionSyncService(AccountSync(), object())  # type: ignore[arg-type]


def test_resolve_binding_id_uses_the_active_bangumi_binding() -> None:
    service = _service_with_bindings(
        (
            _Binding("binding-other", "annict", "active"),
            _Binding("binding-bangumi", "bangumi", "active"),
        )
    )

    assert (
        asyncio.run(service.resolve_binding_id(object(), provider="bangumi")) == "binding-bangumi"
    )


def test_resolve_binding_id_rejects_an_unconnected_provider() -> None:
    service = _service_with_bindings((_Binding("binding-other", "annict", "active"),))

    with pytest.raises(ServiceError) as error:
        asyncio.run(service.resolve_binding_id(object(), provider="bangumi"))
    assert error.value.code == "account_not_connected"


def test_resolve_binding_id_requires_exactly_one_active_bangumi_binding() -> None:
    ambiguous = _service_with_bindings(
        (
            _Binding("binding-1", "bangumi", "active"),
            _Binding("binding-2", "bangumi", "active"),
        )
    )
    with pytest.raises(ServiceError) as ambiguous_error:
        asyncio.run(ambiguous.resolve_binding_id(object(), provider="bangumi"))
    assert ambiguous_error.value.code == "binding_ambiguous"
