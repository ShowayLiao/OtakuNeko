from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

from tests.backend.support.fake_provider import FakeLookup, fake_descriptor, search_item

from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.bangumi import BangumiService
from otakuneko_services.provider_contracts import (
    ProviderRegistration,
    ProviderTitle,
    SourceDescriptor,
    SourceRegistration,
)


def _service(
    *,
    enabled: frozenset[str],
    public: FakeLookup,
    archive: FakeLookup,
    archive_dataset: dict[str, object] | None = None,
) -> BangumiService:
    descriptor = fake_descriptor(
        "bangumi", capabilities=frozenset({"lookup_search", "lookup_detail"})
    )
    sources = (
        SourceRegistration(
            SourceDescriptor(
                source_id="bangumi.public",
                provider_id="bangumi",
                kind="online_api",
                capabilities=frozenset({"lookup_search", "lookup_detail"}),
                media_types=descriptor.media_types,
                entity_kinds=descriptor.entity_kinds,
                label="公开 API",
            ),
            lookup=public,
        ),
        SourceRegistration(
            SourceDescriptor(
                source_id="bangumi.archive",
                provider_id="bangumi",
                kind="offline_archive",
                capabilities=frozenset({"lookup_search", "lookup_detail"}),
                media_types=descriptor.media_types,
                entity_kinds=descriptor.entity_kinds,
                label="Archive",
            ),
            lookup=archive,
        ),
    )
    registry = ProviderRegistry(
        [ProviderRegistration(descriptor, sources=sources)],
        enabled_provider_ids=frozenset({"bangumi"}),
        enabled_source_ids=enabled,
    )

    class ArchiveState:
        def list_sources(self) -> list[dict[str, object]]:
            return [
                {
                    "source_id": "bangumi.archive",
                    "active_dataset": archive_dataset,
                    "freshness_seconds": 0 if archive_dataset else None,
                }
            ]

    return BangumiService(registry, archive_datasets=ArchiveState())


class _PlatformLookup(FakeLookup):
    def __init__(self, *, body: bytes = b'{"id":123,"name":"Bocchi"}') -> None:
        super().__init__()
        self.body = body
        self.requests: list[tuple[str, str, dict[str, Any] | None, dict[str, Any] | None]] = []

    async def request_readonly_endpoint(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None,
        json: dict[str, Any] | None,
        headers: dict[str, str],
        max_bytes: int,
    ) -> Any:
        self.requests.append((method, path, params, json))
        if self.body and len(self.body) > max_bytes:
            return type(
                "Response",
                (),
                {"status_code": 200, "content_length": len(self.body), "body": None},
            )()
        return type(
            "Response",
            (),
            {"status_code": 200, "content_length": len(self.body), "body": self.body},
        )()

    async def request_community_page(
        self,
        subject_id: int,
        section: str,
        page: int,
        *,
        interest_type: str,
        headers: dict[str, str],
        max_bytes: int,
    ) -> Any:
        self.requests.append(
            (
                "GET",
                f"/subject/{subject_id}/{section}",
                {"page": page, "interest_type": interest_type},
                None,
            )
        )
        return type(
            "Response",
            (),
            {"status_code": 200, "content_length": len(self.body), "body": self.body},
        )()


def test_api_call_uses_fixed_public_source_and_existing_allowlist(owner_and_context):
    _, _, _, context = owner_and_context
    context = replace(context, scopes=context.scopes | {"catalog.read"})
    public = _PlatformLookup(body=b'{"id":123,"name":"Bocchi"}')
    archive = _PlatformLookup()
    service = _service(
        enabled=frozenset({"bangumi.public", "bangumi.archive"}),
        public=public,
        archive=archive,
    )

    result = asyncio.run(
        service.api_call(context, endpoint="get_subject", params={"subject_id": 123})
    )

    assert result == {"endpoint": "get_subject", "data": {"id": 123, "name": "Bocchi"}}
    assert public.requests == [("GET", "/v0/subjects/123", None, None)]
    assert archive.requests == []


def test_api_call_rejects_unlisted_endpoint_before_network_call(owner_and_context):
    _, _, _, context = owner_and_context
    context = replace(context, scopes=context.scopes | {"catalog.read"})
    public = _PlatformLookup()
    service = _service(
        enabled=frozenset({"bangumi.public"}), public=public, archive=_PlatformLookup()
    )

    try:
        asyncio.run(service.api_call(context, endpoint="delete_subject", params={}))
    except Exception as error:
        assert getattr(error, "code", None) == "invalid_arguments"
    else:
        raise AssertionError("unlisted endpoints must be rejected")
    assert public.requests == []


def test_reviews_read_is_parsed_and_rechecks_public_source(owner_and_context):
    _, _, _, context = owner_and_context
    context = replace(context, scopes=context.scopes | {"catalog.read"})
    html = (
        b'<div id="comment_box"><div class="item"><div class="text">'
        b'<a class="l">alice</a><p class="comment">hello</p></div></div></div>'
        b'<span class="p_edge">(1 / 3)</span>'
    )
    public = _PlatformLookup(body=html)
    service = _service(
        enabled=frozenset({"bangumi.public"}), public=public, archive=_PlatformLookup()
    )

    result = asyncio.run(
        service.reviews(context, arguments={"subject_id": 123, "page": 1, "section": "comments"})
    )

    assert result["subject_id"] == 123
    assert result["total_pages"] == 3
    assert result["has_more"] is True
    assert result["comments"] == [
        {"author": "alice", "status": "", "posted": "", "content": "hello"}
    ]
    assert public.requests == [
        (
            "GET",
            "/subject/123/comments",
            {"page": 1, "interest_type": "all"},
            None,
        )
    ]


def test_disabled_public_source_blocks_rest_and_reviews(owner_and_context):
    _, _, _, context = owner_and_context
    context = replace(context, scopes=context.scopes | {"catalog.read"})
    public = _PlatformLookup()
    service = _service(enabled=frozenset(), public=public, archive=_PlatformLookup())

    for operation in (
        lambda: service.api_call(context, endpoint="get_subject", params={"subject_id": 123}),
        lambda: service.reviews(context, arguments={"subject_id": 123}),
    ):
        try:
            asyncio.run(operation())
        except Exception as error:
            assert getattr(error, "code", None) == "source_disabled"
        else:
            raise AssertionError("disabled public Source must reject new requests")
    assert public.requests == []


def test_search_uses_only_the_explicit_source_and_returns_stable_external_identity(
    owner_and_context,
):
    _, _, _, context = owner_and_context
    context = replace(context, scopes=context.scopes | {"catalog.read"})
    public = FakeLookup(
        search_items=(
            search_item(
                "123",
                provider="bangumi",
                title="Bocchi",
                cover_url="https://img.test/bocchi.jpg",
            ),
        )
    )
    archive = FakeLookup(search_items=(search_item("456", provider="bangumi", title="Offline"),))
    service = _service(
        enabled=frozenset({"bangumi.public", "bangumi.archive"}),
        public=public,
        archive=archive,
    )

    result = asyncio.run(
        service.search(context, query="Bocchi", source_id="bangumi.public", limit=10)
    )

    assert result.status == "ok"
    assert result.source_id == "bangumi.public"
    assert result.items[0].external_id == "123"
    assert result.items[0].provider_id == "bangumi"
    assert result.items[0].source_id == "bangumi.public"
    assert result.items[0].cover_url == "https://img.test/bocchi.jpg"
    assert len(public.calls) == 1
    assert archive.calls == []


def test_search_prefers_the_chinese_translated_title(owner_and_context):
    _, _, _, context = owner_and_context
    context = replace(context, scopes=context.scopes | {"catalog.read"})
    item = replace(
        search_item("253", provider="bangumi", title="Cowboy Bebop"),
        titles=(
            ProviderTitle("Cowboy Bebop", "ja", "original", True),
            ProviderTitle("星际牛仔", "zh", "translated", False),
        ),
    )
    public = FakeLookup(search_items=(item,))
    service = _service(
        enabled=frozenset({"bangumi.public"}),
        public=public,
        archive=FakeLookup(),
    )

    result = asyncio.run(
        service.search(context, query="Cowboy", source_id="bangumi.public", limit=10)
    )

    assert result.items[0].title == "星际牛仔"


def test_disabled_source_reports_reason_without_calling_its_lookup(owner_and_context):
    _, _, _, context = owner_and_context
    context = replace(context, scopes=context.scopes | {"catalog.read"})
    public = FakeLookup(search_items=(search_item("123", provider="bangumi"),))
    archive = FakeLookup()
    service = _service(enabled=frozenset({"bangumi.archive"}), public=public, archive=archive)

    result = asyncio.run(
        service.search(context, query="title", source_id="bangumi.public", limit=10)
    )

    assert result.status == "disabled"
    assert result.error_code == "source_disabled"
    assert result.items == ()
    assert public.calls == []


def test_archive_requires_an_active_dataset_and_reports_its_version(owner_and_context):
    _, _, _, context = owner_and_context
    context = replace(context, scopes=context.scopes | {"catalog.read"})
    archive = FakeLookup(search_items=(search_item("456", provider="bangumi"),))
    service = _service(
        enabled=frozenset({"bangumi.archive"}),
        public=FakeLookup(),
        archive=archive,
        archive_dataset={"version": "2026.11", "installed_at": "2026-11-20T00:00:00Z"},
    )

    result = asyncio.run(
        service.search(context, query="title", source_id="bangumi.archive", limit=10)
    )

    assert result.status == "ok"
    assert result.freshness == "snapshot"
    assert result.dataset_version == "2026.11"
    assert result.items[0].source_id == "bangumi.archive"
    assert len(archive.calls) == 1
