from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from typing import Any

from otakuneko_infrastructure.providers.bangumi.images import poster_image
from otakuneko_services.provider_contracts import (
    ProviderEntity,
    ProviderEntityRef,
    ProviderField,
    ProviderImportManifest,
    ProviderRating,
    ProviderRelation,
    ProviderTitle,
)

_ALLOWED_RELATIONS = frozenset(
    {
        "contains",
        "edition_of",
        "adaptation_of",
        "sequel_of",
        "prequel_of",
        "side_story_of",
        "alternative_version_of",
    }
)
_TYPE_TO_MEDIA: dict[int, str] = {
    1: "book",
    2: "anime",
    3: "music",
    4: "game",
    6: "tv",
}


class BangumiArchiveImporter:
    """Reads a local, already-downloaded Archive snapshot. No network access."""

    def __init__(self, paths: Iterable[str]) -> None:
        self.paths = tuple(Path(path) for path in paths)
        if not self.paths:
            raise ValueError("Bangumi archive importer requires at least one path")
        for path in self.paths:
            if not path.is_file():
                raise ValueError(f"archive path is not a file: {path}")

    def manifest(self) -> ProviderImportManifest:
        digest = hashlib.sha256()
        count = 0
        for path in self.paths:
            raw = path.read_bytes()
            digest.update(raw)
            count += sum(1 for line in raw.splitlines() if line.strip())
        checksum = digest.hexdigest()
        return ProviderImportManifest(
            provider="bangumi",
            snapshot_version=checksum[:16],
            checksum=checksum,
            record_count_estimate=count,
        )

    async def read(self) -> AsyncIterator[ProviderEntity]:
        subjects: dict[str, dict[str, Any]] = {}
        relations_by_subject: dict[str, list[dict[str, Any]]] = {}
        episodes: list[dict[str, Any]] = []
        for path in self.paths:
            name = path.name.lower()
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(record, dict):
                    continue
                if "subject-relations" in name:
                    relations_by_subject.setdefault(str(record.get("subject_id")), []).append(
                        record
                    )
                elif "episode" in name:
                    episodes.append(record)
                elif "subject" in name:
                    external_id = _text(record.get("id"))
                    if external_id:
                        subjects[external_id] = record
        for external_id, record in subjects.items():
            episode_relations = [
                ProviderRelation(
                    "contains",
                    ProviderEntityRef("bangumi", "episode", episode_id),
                )
                for episode_id, parent_id in _episode_parents(episodes).items()
                if parent_id == external_id
            ]
            entity = _subject_entity(
                record, [*relations_by_subject.get(external_id, ()), *episode_relations]
            )
            if entity is not None:
                yield entity
        for record in episodes:
            entity = _episode_entity(record, subjects)
            if entity is not None:
                yield entity


def _subject_entity(record: dict[str, Any], relations: Iterable[Any]) -> ProviderEntity | None:
    external_id = _text(record.get("id"))
    title = _text(record.get("name"))
    if external_id is None or title is None:
        return None
    media_type = _media_type(record)
    titles = [ProviderTitle(title, None, "primary", True)]
    name_cn = _text(record.get("name_cn"))
    if name_cn and name_cn != title:
        titles.append(ProviderTitle(name_cn, "zh", "translated", False))
    fields: dict[str, ProviderField] = {}
    for name, field_type in (
        ("summary", "string"),
        ("date", "date"),
        ("platform", "string"),
        ("eps", "integer"),
        ("volumes", "integer"),
        ("rank", "integer"),
    ):
        value = record.get(name)
        if value is None or value == "":
            continue
        if field_type == "integer":
            parsed = _int(value)
            if parsed is None:
                continue
            fields[name] = ProviderField(parsed, "integer")
        else:
            fields[name] = ProviderField(str(value), field_type)  # type: ignore[arg-type]
    tags = record.get("tags")
    if isinstance(tags, list):
        names = [str(item["name"]) for item in tags if isinstance(item, dict) and item.get("name")]
        if names:
            fields["tags"] = ProviderField(names, "string_list")
    ratings = []
    score = _float(record.get("score"))
    if score is not None:
        ratings.append(ProviderRating(score, 0.0, 10.0, None))
    relation_entities = []
    for relation in relations:
        if isinstance(relation, ProviderRelation):
            relation_entities.append(relation)
            continue
        relation_type = relation.get("relation_type")
        target_id = _text(relation.get("related_subject_id") or relation.get("related_id"))
        if isinstance(relation_type, str) and relation_type in _ALLOWED_RELATIONS and target_id:
            relation_entities.append(
                ProviderRelation(
                    relation_type,
                    ProviderEntityRef("bangumi", "subject", target_id),
                )
            )
    images = []
    for key in ("images", "image", "cover"):
        poster = poster_image(record.get(key))
        if poster is not None:
            images.append(poster)
            break
    return ProviderEntity(
        ref=ProviderEntityRef(
            "bangumi", "subject", external_id, f"https://bgm.tv/subject/{external_id}"
        ),
        media_type=media_type,
        entity_kind="work",
        titles=tuple(titles),
        fields=fields,
        ratings=tuple(ratings),
        images=tuple(images),
        relations=tuple(relation_entities),
    )


def _episode_parents(episodes: Iterable[dict[str, Any]]) -> dict[str, str]:
    result: dict[str, str] = {}
    for record in episodes:
        episode_id = _text(record.get("id"))
        parent_id = _text(record.get("subject_id"))
        if episode_id and parent_id:
            result[episode_id] = parent_id
    return result


def _episode_entity(
    record: dict[str, Any], subjects: dict[str, dict[str, Any]]
) -> ProviderEntity | None:
    external_id = _text(record.get("id"))
    title = _text(record.get("name")) or _text(record.get("name_cn"))
    parent_id = _text(record.get("subject_id"))
    if external_id is None or title is None:
        return None
    parent = subjects.get(parent_id or "")
    media_type = _media_type(parent or {})
    return ProviderEntity(
        ref=ProviderEntityRef("bangumi", "episode", external_id),
        media_type=media_type,
        entity_kind="episode",
        titles=(ProviderTitle(title, None, "primary", True),),
        fields={"episode_number": ProviderField(_int(record.get("ep")), "integer")}
        if _int(record.get("ep")) is not None
        else {},
    )


def _media_type(record: dict[str, Any]) -> str:
    value = _int(record.get("type"))
    if value is None:
        return "anime"
    return _TYPE_TO_MEDIA.get(value, "other")


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None
