from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import httpx
from tests.backend.support.fake_provider import FakeImporter, entity, fake_registration

from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_infrastructure.providers.bangumi.archive import BangumiArchiveImporter
from otakuneko_infrastructure.providers.bangumi.images import poster_image
from otakuneko_infrastructure.providers.bangumi.lookup import BangumiLookup
from otakuneko_infrastructure.providers.bangumi.registration import BANGUMI_POLICY
from otakuneko_services.catalog import CatalogService
from otakuneko_services.provider_contracts import (
    ProviderDetailRequest,
    ProviderEntityRef,
    ProviderImage,
    ProviderSearchRequest,
)


def _run(awaitable):
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def test_poster_image_prefers_bangumi_size_order_and_requires_http_urls() -> None:
    assert poster_image(
        {"grid": "https://img.test/grid.jpg", "large": "https://img.test/large.jpg"}
    ) == ProviderImage("poster", "https://img.test/large.jpg")
    assert poster_image(
        {"small": "https://img.test/small.jpg", "common": "https://img.test/common.jpg"}
    ) == ProviderImage("poster", "https://img.test/common.jpg")
    assert poster_image({"medium": "  https://img.test/medium.jpg  "}) == ProviderImage(
        "poster", "https://img.test/medium.jpg"
    )
    assert poster_image("https://img.test/plain.jpg") == ProviderImage(
        "poster", "https://img.test/plain.jpg"
    )
    # Only real http(s) URLs are accepted; nothing is fabricated.
    assert poster_image({"large": "ftp://img.test/large.jpg"}) is None
    assert poster_image({"large": "", "grid": "not-a-url"}) is None
    assert poster_image(None) is None
    assert poster_image({}) is None


def test_bangumi_lookup_maps_subject_images_to_poster() -> None:
    detail_payload = {
        "id": 42,
        "type": 2,
        "name": "化物語",
        "name_cn": "化物语",
        "images": {
            "large": "https://lain.bgm.tv/pic/cover/l/42.jpg",
            "common": "https://lain.bgm.tv/pic/cover/c/42.jpg",
            "grid": "https://lain.bgm.tv/pic/cover/g/42.jpg",
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v0/subjects/42":
            return httpx.Response(200, json=detail_payload)
        return httpx.Response(404)

    async def scenario() -> tuple[ProviderImage, ...]:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        lookup = BangumiLookup(
            base_url="https://api.bgm.tv",
            user_agent="OtakuNeko/0.1 (test)",
            http_client=client,
        )
        detail = await lookup.get_entity(
            ProviderDetailRequest(ProviderEntityRef("bangumi", "subject", "42"))
        )
        await client.aclose()
        return detail.images

    assert _run(scenario()) == (ProviderImage("poster", "https://lain.bgm.tv/pic/cover/l/42.jpg"),)


def test_bangumi_lookup_search_items_carry_poster_cover() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v0/search/subjects":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": 42,
                            "type": 2,
                            "name": "化物語",
                            "images": {
                                "large": "https://lain.bgm.tv/pic/cover/l/42.jpg",
                                "grid": "https://lain.bgm.tv/pic/cover/g/42.jpg",
                            },
                        },
                        {"id": 43, "type": 2, "name": "偽物語"},
                    ]
                },
            )
        return httpx.Response(404)

    async def scenario() -> tuple[str | None, ...]:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        lookup = BangumiLookup(
            base_url="https://api.bgm.tv",
            user_agent="OtakuNeko/0.1 (test)",
            http_client=client,
        )
        page = await lookup.search(ProviderSearchRequest(query="物語"))
        await client.aclose()
        return tuple(item.cover_url for item in page.items)

    assert _run(scenario()) == (
        "https://lain.bgm.tv/pic/cover/l/42.jpg",
        None,
    )


def test_bangumi_lookup_without_images_does_not_fabricate_a_cover() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v0/subjects/42":
            return httpx.Response(200, json={"id": 42, "type": 2, "name": "化物語"})
        return httpx.Response(404)

    async def scenario() -> tuple[ProviderImage, ...]:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        lookup = BangumiLookup(
            base_url="https://api.bgm.tv",
            user_agent="OtakuNeko/0.1 (test)",
            http_client=client,
        )
        detail = await lookup.get_entity(
            ProviderDetailRequest(ProviderEntityRef("bangumi", "subject", "42"))
        )
        await client.aclose()
        return detail.images

    assert _run(scenario()) == ()


def _write_jsonl(path, records) -> None:
    path.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
        encoding="utf-8",
    )


def test_bangumi_archive_subject_images_become_posters(tmp_path) -> None:
    subjects = tmp_path / "subject.jsonlines"
    _write_jsonl(
        subjects,
        [
            {
                "id": 1,
                "type": 2,
                "name": "化物語",
                "images": {
                    "large": "https://lain.bgm.tv/pic/cover/l/1.jpg",
                    "grid": "https://lain.bgm.tv/pic/cover/g/1.jpg",
                },
            },
            {"id": 2, "type": 2, "name": "偽物語", "image": "https://img.test/2.jpg"},
            {"id": 3, "type": 2, "name": "猫物語", "cover": "not-a-url"},
            {"id": 4, "type": 2, "name": "無封面"},
        ],
    )
    importer = BangumiArchiveImporter([str(subjects)])

    async def collect():
        return [item async for item in importer.read()]

    by_id = {item.ref.external_id: item for item in _run(collect())}
    assert by_id["1"].images == (ProviderImage("poster", "https://lain.bgm.tv/pic/cover/l/1.jpg"),)
    assert by_id["2"].images == (ProviderImage("poster", "https://img.test/2.jpg"),)
    assert by_id["3"].images == ()
    assert by_id["4"].images == ()


def test_bangumi_policy_and_import_persist_media_images(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    assert BANGUMI_POLICY.persist_images is True

    registration = fake_registration("fake", importer=FakeImporter([]))
    registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"fake"}))
    service = CatalogService(sqlite_repositories, registry)
    _run(
        service.import_entities(
            _maintain(context),
            provider_id="fake",
            snapshot_version="covers-v1",
            entities=[
                entity(
                    "covered",
                    title="Covered",
                    images=(ProviderImage("poster", "https://img.test/covered.jpg"),),
                ),
                entity("uncovered", title="Uncovered"),
            ],
        )
    )
    with sqlite_repositories.transaction() as tx:
        refs = {
            str(row["external_id"]): str(row["media_id"])
            for row in tx.execute(
                "SELECT external_id, media_id FROM media_external_refs"
            ).fetchall()
        }
        images = tx.list_images(refs["covered"])
    assert len(images) == 1
    assert images[0]["image_kind"] == "poster"
    assert images[0]["url"] == "https://img.test/covered.jpg"

    covered_details = _run(service.get_media(context, refs["covered"]))
    assert covered_details.cover_url == "https://img.test/covered.jpg"
    uncovered_details = _run(service.get_media(context, refs["uncovered"]))
    assert uncovered_details.cover_url is None
