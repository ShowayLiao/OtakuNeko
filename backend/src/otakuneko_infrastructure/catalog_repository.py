from __future__ import annotations

import json
from typing import Any

from otakuneko_infrastructure.repositories import BusinessRepositories


def _row(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    return dict(raw)


class CatalogRepository(BusinessRepositories):
    """Catalog-specific SQL kept inside Infrastructure; Service never sees SQL."""

    @staticmethod
    def _fts_phrase(value: str) -> str:
        return '"' + value.replace('"', '""') + '"'

    def get_media(self, media_id: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM media_items WHERE media_id=?", (self._id(media_id),)
            ).fetchone()
        )
        if row:
            row["media_id"] = str(row["media_id"])
            if row["owner_id"] is not None:
                row["owner_id"] = str(row["owner_id"])
            if row["merged_into_media_id"] is not None:
                row["merged_into_media_id"] = str(row["merged_into_media_id"])
        return row

    def find_by_external_ref(
        self, provider: str, entity_type: str, external_id: str
    ) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT m.* FROM media_external_refs r JOIN media_items m "
                "ON m.media_id=r.media_id WHERE r.provider=? AND r.entity_type=? "
                "AND r.external_id=?",
                (provider, entity_type, external_id),
            ).fetchone()
        )
        if row:
            row["media_id"] = str(row["media_id"])
            if row["owner_id"] is not None:
                row["owner_id"] = str(row["owner_id"])
        return row

    def get_external_ref(
        self, provider: str, entity_type: str, external_id: str
    ) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM media_external_refs WHERE provider=? AND entity_type=? "
                "AND external_id=?",
                (provider, entity_type, external_id),
            ).fetchone()
        )
        if row:
            row["media_id"] = str(row["media_id"])
        return row

    def list_external_refs(self, media_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT provider, entity_type, external_id, external_url FROM media_external_refs "
            "WHERE media_id=? ORDER BY provider, entity_type, external_id",
            (self._id(media_id),),
        ).fetchall()
        return [dict(row) for row in rows]

    def attach_external_ref(
        self,
        provider: str,
        entity_type: str,
        external_id: str,
        media_id: str,
        *,
        url: str | None,
        observed_at: str,
        source_updated_at: str | None,
    ) -> None:
        self.execute(
            "INSERT INTO media_external_refs(provider,entity_type,external_id,media_id,"
            "external_url,observed_at,source_updated_at) VALUES(?,?,?,?,?,?,?)",
            (
                provider,
                entity_type,
                external_id,
                self._id(media_id),
                url,
                self._date(observed_at),
                self._date(source_updated_at) if source_updated_at else None,
            ),
        )

    def create_public_media(
        self,
        media_id: str,
        media_type: str,
        entity_kind: str,
        canonical_title: str,
        canonical_title_source: str,
        *,
        original_language: str | None,
        release_year: int | None,
        now: str,
    ) -> None:
        self.execute(
            "INSERT INTO media_items(media_id,media_type,entity_kind,visibility,tenant_id,"
            "owner_id,canonical_title,canonical_title_source,original_language,release_year,lifecycle,revision,"
            "created_at,updated_at) "
            "VALUES(?,?,?,'public',NULL,NULL,?,?,?,?, 'active',1,?,?)",
            (
                self._id(media_id),
                media_type,
                entity_kind,
                canonical_title,
                canonical_title_source,
                original_language,
                release_year,
                self._date(now),
                self._date(now),
            ),
        )

    def update_media(
        self,
        media_id: str,
        *,
        canonical_title: str,
        canonical_title_source: str,
        original_language: str | None,
        release_year: int | None,
        now: str,
    ) -> None:
        self.execute(
            "UPDATE media_items SET canonical_title=?,canonical_title_source=?,"
            "original_language=?,release_year=?,"
            "revision=revision+1,updated_at=? WHERE media_id=?",
            (
                canonical_title,
                canonical_title_source,
                original_language,
                release_year,
                self._date(now),
                self._id(media_id),
            ),
        )

    def list_titles(self, media_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT title,language,title_type,is_primary,source,source_updated_at,updated_at "
            "FROM media_titles "
            "WHERE media_id=? ORDER BY is_primary DESC, title_type, language, title",
            (self._id(media_id),),
        ).fetchall()
        return [dict(row) for row in rows]

    def preferred_title(self, media_id: str) -> dict[str, Any] | None:
        row = self.execute(
            "SELECT title,source,language FROM media_titles WHERE media_id=? AND is_primary=? "
            "ORDER BY updated_at DESC,source,title_type,language,title LIMIT 1",
            (self._id(media_id), True),
        ).fetchone()
        return dict(row) if row is not None else None

    def clear_primary_titles(self, media_id: str, source: str) -> None:
        self.execute(
            "UPDATE media_titles SET is_primary=? WHERE media_id=? AND source=? AND is_primary=?",
            (False, self._id(media_id), source, True),
        )

    def upsert_title(
        self,
        media_title_id: str,
        media_id: str,
        *,
        title: str,
        title_type: str,
        language: str,
        normalized_title: str,
        source: str,
        source_updated_at: str | None,
        is_primary: bool,
        now: str,
    ) -> None:
        title_key = (self._id(media_id), source, title_type, language, title)
        previous_search_row = None
        if self.dialect == "sqlite":
            previous_search_row = self.execute(
                "SELECT rowid,media_id,normalized_title FROM media_titles WHERE media_id=? "
                "AND source=? AND title_type=? AND language=? AND title=?",
                title_key,
            ).fetchone()
            if previous_search_row is not None:
                self.execute(
                    "INSERT INTO media_title_search(media_title_search,rowid,media_id,"
                    "normalized_title) VALUES('delete',?,?,?)",
                    (
                        previous_search_row["rowid"],
                        previous_search_row["media_id"],
                        previous_search_row["normalized_title"],
                    ),
                )
        if is_primary:
            self.execute(
                "UPDATE media_titles SET is_primary=? WHERE media_id=? AND source=? "
                "AND is_primary=?",
                (False, self._id(media_id), source, True),
            )
        self.execute(
            "INSERT INTO media_titles(media_title_id,media_id,title,title_type,language,"
            "normalized_title,source,source_updated_at,is_primary,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(media_id,source,title_type,language,title) DO UPDATE SET "
            "normalized_title=excluded.normalized_title,source=excluded.source,"
            "source_updated_at=excluded.source_updated_at,"
            "is_primary=excluded.is_primary,updated_at=excluded.updated_at",
            (
                self._id(media_title_id),
                self._id(media_id),
                title,
                title_type,
                language,
                normalized_title,
                source,
                self._date(source_updated_at) if source_updated_at else None,
                is_primary,
                self._date(now),
                self._date(now),
            ),
        )
        if self.dialect == "sqlite":
            current_search_row = self.execute(
                "SELECT rowid,media_id,normalized_title FROM media_titles WHERE media_id=? "
                "AND source=? AND title_type=? AND language=? AND title=?",
                title_key,
            ).fetchone()
            if current_search_row is None:
                raise RuntimeError("catalog title upsert did not persist")
            self.execute(
                "INSERT INTO media_title_search(rowid,media_id,normalized_title) VALUES(?,?,?)",
                (
                    current_search_row["rowid"],
                    current_search_row["media_id"],
                    current_search_row["normalized_title"],
                ),
            )

    def list_source_values(self, media_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM media_source_values WHERE media_id=? ORDER BY source_id, field_name",
            (self._id(media_id),),
        ).fetchall()
        result = []
        for raw in rows:
            row = dict(raw)
            row["value"] = self.executor.json_result(row.pop("value_json"))
            row["media_id"] = str(row["media_id"])
            result.append(row)
        return result

    def upsert_source_value(
        self,
        media_id: str,
        source_id: str,
        field_name: str,
        value: Any,
        value_type: str,
        *,
        provider: str,
        fetched_at: str,
        source_updated_at: str | None,
        storage_policy_ref: str,
        completeness: str,
    ) -> None:
        self.execute(
            "INSERT INTO media_source_values(media_id,source_id,provider,field_name,value_json,"
            "value_type,fetched_at,source_updated_at,storage_policy_ref,completeness) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(media_id,source_id,field_name) DO UPDATE SET "
            "provider=excluded.provider,value_json=excluded.value_json,"
            "value_type=excluded.value_type,fetched_at=excluded.fetched_at,"
            "source_updated_at=excluded.source_updated_at,"
            "storage_policy_ref=excluded.storage_policy_ref,completeness=excluded.completeness",
            (
                self._id(media_id),
                source_id,
                provider,
                field_name,
                self._json(value),
                value_type,
                self._date(fetched_at),
                self._date(source_updated_at) if source_updated_at else None,
                storage_policy_ref,
                completeness,
            ),
        )

    def list_ratings(self, media_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT source_id,provider,score,scale_min,scale_max,vote_count,fetched_at,"
            "source_updated_at FROM media_ratings WHERE media_id=? ORDER BY source_id",
            (self._id(media_id),),
        ).fetchall()
        result = []
        for raw in rows:
            row = dict(raw)
            row["media_id"] = media_id
            result.append(row)
        return result

    def list_ratings_batch(self, media_ids: tuple[str, ...]) -> dict[str, list[dict[str, Any]]]:
        """Batch community-rating lookup for one Library page."""
        if not media_ids:
            return {}
        placeholders = ",".join("?" for _ in media_ids)
        rows = self.execute(
            "SELECT media_id,source_id,provider,score,scale_min,scale_max,vote_count "
            "FROM media_ratings WHERE media_id IN (" + placeholders + ") "
            "ORDER BY media_id,source_id",
            tuple(self._id(media_id) for media_id in media_ids),
        ).fetchall()
        output: dict[str, list[dict[str, Any]]] = {}
        for raw in rows:
            row = dict(raw)
            row["media_id"] = str(row["media_id"])
            output.setdefault(row["media_id"], []).append(row)
        return output

    def upsert_rating(
        self,
        media_id: str,
        source_id: str,
        *,
        provider: str,
        score: float,
        scale_min: float,
        scale_max: float,
        vote_count: int | None,
        fetched_at: str,
        source_updated_at: str | None,
        storage_policy_ref: str,
    ) -> None:
        self.execute(
            "INSERT INTO media_ratings(media_id,source_id,provider,score,scale_min,scale_max,"
            "vote_count,fetched_at,source_updated_at,storage_policy_ref) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(media_id,source_id) DO UPDATE SET "
            "provider=excluded.provider,score=excluded.score,"
            "scale_min=excluded.scale_min,scale_max=excluded.scale_max,"
            "vote_count=excluded.vote_count,fetched_at=excluded.fetched_at,"
            "source_updated_at=excluded.source_updated_at,"
            "storage_policy_ref=excluded.storage_policy_ref",
            (
                self._id(media_id),
                source_id,
                provider,
                score,
                scale_min,
                scale_max,
                vote_count,
                self._date(fetched_at),
                self._date(source_updated_at) if source_updated_at else None,
                storage_policy_ref,
            ),
        )

    def list_images(self, media_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT source_id,provider,image_kind,url,fetched_at,source_updated_at "
            "FROM media_images WHERE media_id=? ORDER BY image_kind,source_id",
            (self._id(media_id),),
        ).fetchall()
        return [dict(row) for row in rows]

    def list_translated_titles_batch(
        self, media_ids: tuple[str, ...]
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch localized-title lookup for one Library page (zh translations)."""
        if not media_ids:
            return {}
        placeholders = ",".join("?" for _ in media_ids)
        rows = self.execute(
            "SELECT media_id,title,language,title_type FROM media_titles "
            "WHERE media_id IN (" + placeholders + ") AND title_type='translated' "
            "ORDER BY media_id, language, title",
            tuple(self._id(media_id) for media_id in media_ids),
        ).fetchall()
        output: dict[str, list[dict[str, Any]]] = {}
        for raw in rows:
            row = dict(raw)
            row["media_id"] = str(row["media_id"])
            output.setdefault(row["media_id"], []).append(row)
        return output

    def list_external_refs_batch(self, media_ids: tuple[str, ...], provider: str) -> dict[str, str]:
        """Batch external-id lookup for one Library page (e.g. bangumi subject ids)."""
        if not media_ids:
            return {}
        placeholders = ",".join("?" for _ in media_ids)
        rows = self.execute(
            "SELECT media_id,external_id FROM media_external_refs "
            "WHERE media_id IN (" + placeholders + ") AND provider=? "
            "ORDER BY media_id, external_id",
            (*tuple(self._id(media_id) for media_id in media_ids), provider),
        ).fetchall()
        output: dict[str, str] = {}
        for raw in rows:
            row = dict(raw)
            external_id = row.get("external_id")
            if isinstance(external_id, str) and external_id:
                output.setdefault(str(row["media_id"]), external_id)
        return output

    def list_cover_images_batch(
        self, media_ids: tuple[str, ...]
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch poster/cover/thumbnail lookup for one Library page."""
        if not media_ids:
            return {}
        placeholders = ",".join("?" for _ in media_ids)
        rows = self.execute(
            "SELECT media_id,image_kind,url FROM media_images WHERE media_id IN ("
            + placeholders
            + ") AND image_kind IN ('poster','cover','thumbnail') "
            "ORDER BY media_id,image_kind,source_id",
            tuple(self._id(media_id) for media_id in media_ids),
        ).fetchall()
        output: dict[str, list[dict[str, Any]]] = {}
        for raw in rows:
            row = dict(raw)
            row["media_id"] = str(row["media_id"])
            output.setdefault(row["media_id"], []).append(row)
        return output

    def list_library_items_missing_covers(
        self, tenant_id: str, owner_id: str, limit: int
    ) -> list[str]:
        """Media ids of owned Library items that have refs but no stored cover."""
        rows = self.execute(
            "SELECT li.media_id FROM library_items li "
            "WHERE li.tenant_id=? AND li.owner_id=? "
            "AND EXISTS (SELECT 1 FROM media_external_refs ref WHERE ref.media_id=li.media_id) "
            "AND NOT EXISTS (SELECT 1 FROM media_images img WHERE img.media_id=li.media_id "
            "AND img.image_kind IN ('poster','cover','thumbnail')) "
            "ORDER BY li.created_at, li.library_item_id LIMIT ?",
            (tenant_id, self._id(owner_id), limit),
        ).fetchall()
        return [str(row["media_id"]) for row in rows]

    def count_library_items_missing_covers(self, tenant_id: str, owner_id: str) -> int:
        row = self.execute(
            "SELECT COUNT(*) AS total FROM library_items li "
            "WHERE li.tenant_id=? AND li.owner_id=? "
            "AND EXISTS (SELECT 1 FROM media_external_refs ref WHERE ref.media_id=li.media_id) "
            "AND NOT EXISTS (SELECT 1 FROM media_images img WHERE img.media_id=li.media_id "
            "AND img.image_kind IN ('poster','cover','thumbnail'))",
            (tenant_id, self._id(owner_id)),
        ).fetchone()
        return int(row["total"]) if row is not None else 0

    def upsert_image(
        self,
        media_id: str,
        source_id: str,
        image_kind: str,
        url: str,
        *,
        provider: str,
        fetched_at: str,
        source_updated_at: str | None,
        storage_policy_ref: str,
    ) -> None:
        self.execute(
            "INSERT INTO media_images(media_id,source_id,provider,image_kind,url,fetched_at,"
            "source_updated_at,storage_policy_ref) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(media_id,source_id,image_kind) DO UPDATE SET "
            "provider=excluded.provider,url=excluded.url,fetched_at=excluded.fetched_at,"
            "source_updated_at=excluded.source_updated_at,"
            "storage_policy_ref=excluded.storage_policy_ref",
            (
                self._id(media_id),
                source_id,
                provider,
                image_kind,
                url,
                self._date(fetched_at),
                self._date(source_updated_at) if source_updated_at else None,
                storage_policy_ref,
            ),
        )

    def search_local(
        self,
        *,
        tenant_id: str,
        owner_id: str,
        like_pattern: str,
        search_text: str,
        media_types: frozenset[str],
        entity_kinds: frozenset[str],
        languages: frozenset[str],
        include_private: bool,
        limit: int,
        offset: int,
    ) -> list[dict[str, Any]]:
        clauses = [
            "m.lifecycle='active'",
            "(m.visibility='public' OR (m.visibility='private' AND m.tenant_id=? AND m.owner_id=?))"
            if include_private
            else "m.visibility='public'",
        ]
        parameters: list[Any] = []
        if include_private:
            parameters.extend((tenant_id, self._id(owner_id)))
        if media_types:
            placeholders = ",".join("?" for _ in media_types)
            clauses.append(f"m.media_type IN ({placeholders})")
            parameters.extend(sorted(media_types))
        if entity_kinds:
            placeholders = ",".join("?" for _ in entity_kinds)
            clauses.append(f"m.entity_kind IN ({placeholders})")
            parameters.extend(sorted(entity_kinds))
        if languages:
            placeholders = ",".join("?" for _ in languages)
            clauses.append(
                f"EXISTS (SELECT 1 FROM media_titles lt WHERE lt.media_id=m.media_id "
                f"AND lt.language IN ({placeholders}))"
            )
            parameters.extend(sorted(languages))
        projection = (
            "m.media_id,m.media_type,m.entity_kind,m.canonical_title,"
            "m.canonical_title_source,m.original_language,m.release_year,m.visibility"
        )
        order = "m.updated_at DESC,m.media_id DESC"
        if self.dialect == "sqlite" and len(search_text) >= 3 and offset < 512:
            recent_rows = self.execute(
                "WITH candidates AS MATERIALIZED (SELECT "
                + projection
                + ",m.updated_at FROM media_items m WHERE "
                + " AND ".join(clauses)
                + f" ORDER BY {order} LIMIT ?) "
                + "SELECT "
                + projection
                + " FROM candidates m WHERE EXISTS (SELECT 1 FROM media_titles t "
                + "WHERE t.media_id=m.media_id AND t.normalized_title LIKE ? ESCAPE '\\')"
                + f" ORDER BY {order} LIMIT ? OFFSET ?",
                (*parameters, 512, like_pattern, limit, offset),
            ).fetchall()
            if len(recent_rows) == limit:
                return [dict(row) for row in recent_rows]
        if self.dialect == "sqlite" and len(search_text) >= 3:
            clauses.append(
                "m.media_id IN (SELECT media_id FROM media_title_search "
                "WHERE media_title_search MATCH ?)"
            )
            parameters.append(self._fts_phrase(search_text))
        else:
            clauses.append(
                "m.media_id IN (SELECT t.media_id FROM media_titles t "
                "WHERE t.normalized_title LIKE ? ESCAPE '\\')"
            )
            parameters.append(like_pattern)
        parameters.extend((limit, offset))
        rows = self.execute(
            "SELECT "
            + projection
            + " FROM media_items m WHERE "
            + " AND ".join(clauses)
            + f" ORDER BY {order} LIMIT ? OFFSET ?",
            tuple(parameters),
        ).fetchall()
        return [dict(row) for row in rows]

    def list_relations(
        self, media_id: str, *, tenant_id: str, owner_id: str
    ) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT r.relation_type,r.ordinal,r.source as relation_source,'outgoing' as direction,"
            "m.media_id,m.media_type,m.entity_kind,m.canonical_title,m.canonical_title_source,"
            "m.original_language,"
            "m.release_year,m.visibility FROM media_relations r JOIN media_items m "
            "ON m.media_id=r.target_media_id WHERE r.source_media_id=? AND m.lifecycle='active' "
            "AND (m.visibility='public' OR (m.visibility='private' AND m.tenant_id=? "
            "AND m.owner_id=?)) "
            "UNION ALL "
            "SELECT r.relation_type,r.ordinal,r.source as relation_source,'incoming' as direction,"
            "m.media_id,m.media_type,m.entity_kind,m.canonical_title,m.canonical_title_source,"
            "m.original_language,"
            "m.release_year,m.visibility FROM media_relations r JOIN media_items m "
            "ON m.media_id=r.source_media_id WHERE r.target_media_id=? AND m.lifecycle='active' "
            "AND (m.visibility='public' OR (m.visibility='private' AND m.tenant_id=? "
            "AND m.owner_id=?)) "
            "ORDER BY relation_type,direction,media_id",
            (
                self._id(media_id),
                tenant_id,
                self._id(owner_id),
                self._id(media_id),
                tenant_id,
                self._id(owner_id),
            ),
        ).fetchall()
        return [dict(row) for row in rows]

    def list_broadcast_slots(
        self, media_id: str, *, start: str | None = None, end: str | None = None
    ) -> list[dict[str, Any]]:
        clauses = ["media_id=?"]
        parameters: list[Any] = [self._id(media_id)]
        if start:
            clauses.append("starts_at>=?")
            parameters.append(self._date(start))
        if end:
            clauses.append("starts_at<?")
            parameters.append(self._date(end))
        rows = self.execute(
            "SELECT broadcast_id,media_id,episode_media_id,provider,external_slot_id,slot_kind,"
            "starts_at,ends_at,timezone,status,fetched_at,source_updated_at FROM broadcast_slots "
            "WHERE " + " AND ".join(clauses) + " ORDER BY starts_at,provider,external_slot_id",
            tuple(parameters),
        ).fetchall()
        result = []
        for raw in rows:
            row = dict(raw)
            row["broadcast_id"] = str(row["broadcast_id"])
            row["media_id"] = str(row["media_id"])
            if row["episode_media_id"] is not None:
                row["episode_media_id"] = str(row["episode_media_id"])
            result.append(row)
        return result

    def replace_broadcast_slot(
        self,
        broadcast_id: str,
        media_id: str,
        episode_media_id: str | None,
        *,
        provider: str,
        external_slot_id: str | None,
        slot_kind: str,
        starts_at: str,
        ends_at: str | None,
        timezone: str | None,
        status: str,
        fetched_at: str,
        source_updated_at: str | None,
    ) -> None:
        if external_slot_id is not None:
            self.execute(
                "DELETE FROM broadcast_slots WHERE provider=? AND external_slot_id=?",
                (provider, external_slot_id),
            )
        self.execute(
            "INSERT INTO broadcast_slots(broadcast_id,media_id,episode_media_id,provider,"
            "external_slot_id,slot_kind,starts_at,ends_at,timezone,status,fetched_at,"
            "source_updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self._id(broadcast_id),
                self._id(media_id),
                self._id(episode_media_id) if episode_media_id else None,
                provider,
                external_slot_id,
                slot_kind,
                self._date(starts_at),
                self._date(ends_at) if ends_at else None,
                timezone,
                status,
                self._date(fetched_at),
                self._date(source_updated_at) if source_updated_at else None,
            ),
        )

    def get_library_item_id(self, tenant_id: str, owner_id: str, media_id: str) -> str | None:
        row = self.execute(
            "SELECT library_item_id FROM library_items WHERE tenant_id=? "
            "AND owner_id=? AND media_id=?",
            (tenant_id, self._id(owner_id), self._id(media_id)),
        ).fetchone()
        return str(row["library_item_id"]) if row else None

    def create_import(
        self,
        import_id: str,
        provider: str,
        snapshot_version: str,
        *,
        record_count: int,
        checksum: str | None,
        now: str,
    ) -> None:
        self.execute(
            "INSERT INTO catalog_imports(import_id,provider,snapshot_version,status,record_count,"
            "checksum,error_code,created_at,activated_at) VALUES(?,?,?,'staging',?,?,NULL,?,NULL)",
            (
                self._id(import_id),
                provider,
                snapshot_version,
                record_count,
                checksum,
                self._date(now),
            ),
        )

    def add_staging_record(
        self, import_id: str, record_kind: str, external_id: str, payload: dict[str, Any]
    ) -> None:
        self.execute(
            "INSERT INTO catalog_import_staging(import_id,record_kind,external_id,payload_json) "
            "VALUES(?,?,?,?) ON CONFLICT(import_id,record_kind,external_id) DO UPDATE SET "
            "payload_json=excluded.payload_json",
            (self._id(import_id), record_kind, external_id, self._json(payload)),
        )

    def list_staging_records(self, import_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT record_kind,external_id,payload_json FROM catalog_import_staging "
            "WHERE import_id=? ORDER BY record_kind,external_id",
            (self._id(import_id),),
        ).fetchall()
        result = []
        for raw in rows:
            row = dict(raw)
            row["payload"] = self.executor.json_result(row.pop("payload_json"))
            result.append(row)
        return result

    def set_import_status(
        self, import_id: str, status: str, *, error_code: str | None = None, now: str
    ) -> None:
        self.execute(
            "UPDATE catalog_imports SET status=?,error_code=?,activated_at="
            "CASE WHEN ?='active' THEN ? ELSE activated_at END WHERE import_id=?",
            (status, error_code, status, self._date(now), self._id(import_id)),
        )

    def supersede_active_imports(self, provider: str, keep_import_id: str, now: str) -> None:
        self.execute(
            "UPDATE catalog_imports SET status='superseded' WHERE provider=? AND status='active' "
            "AND import_id<>?",
            (provider, self._id(keep_import_id)),
        )

    def get_import(self, import_id: str) -> dict[str, Any] | None:
        row = _row(
            self.execute(
                "SELECT * FROM catalog_imports WHERE import_id=?", (self._id(import_id),)
            ).fetchone()
        )
        if row:
            row["import_id"] = str(row["import_id"])
        return row


def decode_payload(row: dict[str, Any]) -> dict[str, Any]:
    payload = row.get("payload")
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, str):
        decoded = json.loads(payload)
        if isinstance(decoded, dict):
            return decoded
    raise ValueError("invalid import staging payload")
