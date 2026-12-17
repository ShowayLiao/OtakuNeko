from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest
from tests.backend.support.fake_provider import FakeImporter, entity, fake_registration

from otakuneko_infrastructure.provider_registry import ProviderConfig, ProviderRegistry
from otakuneko_infrastructure.providers.bangumi.archive import BangumiArchiveImporter
from otakuneko_infrastructure.providers.bangumi.registration import register
from otakuneko_services.catalog import CatalogService


def _run(awaitable):
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def _write_jsonl(path, records):
    path.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
        encoding="utf-8",
    )


def _archive_files(tmp_path):
    subjects = tmp_path / "subject.jsonlines"
    relations = tmp_path / "subject-relations.jsonlines"
    episodes = tmp_path / "episode.jsonlines"
    _write_jsonl(
        subjects,
        [
            {
                "id": 1,
                "type": 2,
                "name": "化物語",
                "name_cn": "化物语",
                "summary": "story",
                "date": "2009-07-03",
                "eps": 15,
                "tags": [{"name": "mystery"}],
                "score": 8.6,
            },
            {"id": 2, "type": 2, "name": "偽物語", "name_cn": "伪物语"},
        ],
    )
    _write_jsonl(
        relations,
        [{"subject_id": 1, "relation_type": "sequel_of", "related_subject_id": 2}],
    )
    _write_jsonl(
        episodes,
        [{"id": 100, "subject_id": 1, "name": "第一话", "ep": 1}],
    )
    return subjects, relations, episodes


def test_bangumi_archive_manifest_and_import(tmp_path, owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    paths = _archive_files(tmp_path)
    importer = BangumiArchiveImporter([str(path) for path in paths])
    manifest = importer.manifest()
    assert manifest.provider == "bangumi"
    assert manifest.record_count_estimate == 4
    assert manifest.checksum is not None

    async def collect():
        return [entity async for entity in importer.read()]

    entities = _run(collect())
    assert len(entities) == 3
    provider_config = ProviderConfig(
        provider_id="bangumi",
        enabled=True,
        archive_paths=tuple(str(path) for path in paths),
    )
    registration = register(provider_config)
    registry = ProviderRegistry(
        [registration, fake_registration("fake", importer=FakeImporter([]))],
        enabled_provider_ids=frozenset({"bangumi"}),
    )
    service = CatalogService(sqlite_repositories, registry)
    result = _run(
        service.import_entities(
            _maintain(context),
            provider_id="bangumi",
            snapshot_version=manifest.snapshot_version,
            entities=entities,
            checksum=manifest.checksum,
        )
    )
    assert result.record_count == 3
    assert result.created_media == 3
    with sqlite_repositories.transaction() as tx:
        media_count = tx.execute("SELECT count(*) AS n FROM media_items").fetchone()["n"]
        relation_count = tx.execute("SELECT count(*) AS n FROM media_relations").fetchone()["n"]
        titles = tx.execute("SELECT title FROM media_titles ORDER BY title").fetchall()
    assert media_count == 3
    assert relation_count == 1
    assert any(row["title"] == "化物语" for row in titles)
    assert any(row["title"] == "第一话" for row in titles)


def test_archive_import_failure_keeps_previous_catalog_active(
    tmp_path, owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    registration = fake_registration("fake", importer=FakeImporter([]))
    registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"fake"}))
    service = CatalogService(sqlite_repositories, registry)
    good = _run(
        service.import_entities(
            _maintain(context),
            provider_id="fake",
            snapshot_version="v1",
            entities=[entity("1")],
        )
    )
    with pytest.raises(ValueError):
        _run(
            service.import_entities(
                _maintain(context),
                provider_id="fake",
                snapshot_version="broken",
                entities=[entity("2", media_type="unsupported")],
            )
        )
    with sqlite_repositories.transaction() as tx:
        active = tx.execute(
            "SELECT import_id FROM catalog_imports WHERE status='active'"
        ).fetchone()
        media_count = tx.execute("SELECT count(*) AS n FROM media_items").fetchone()["n"]
    assert active is not None
    assert str(active["import_id"]) == good.import_id
    assert media_count == 1
