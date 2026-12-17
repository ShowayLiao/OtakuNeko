ALTER TABLE media_items ADD COLUMN original_language TEXT NULL;
ALTER TABLE media_items ADD COLUMN release_year INTEGER NULL;

CREATE TABLE media_titles (
    media_title_id TEXT PRIMARY KEY CHECK(length(media_title_id) = 36),
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 512),
    title_type TEXT NOT NULL CHECK(title_type IN ('primary','original','translated','alias','short')),
    language TEXT NOT NULL DEFAULT '',
    normalized_title TEXT NOT NULL CHECK(length(normalized_title) BETWEEN 1 AND 1024),
    source TEXT NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0 CHECK(is_primary IN (0,1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(media_id, title_type, language, title)
) STRICT;
CREATE UNIQUE INDEX media_titles_one_primary ON media_titles(media_id) WHERE is_primary = 1;
CREATE INDEX media_titles_normalized ON media_titles(normalized_title);
CREATE INDEX media_titles_media ON media_titles(media_id);

CREATE TABLE media_external_refs (
    provider TEXT NOT NULL CHECK(length(provider) BETWEEN 1 AND 64),
    entity_type TEXT NOT NULL CHECK(length(entity_type) BETWEEN 1 AND 64),
    external_id TEXT NOT NULL CHECK(length(external_id) BETWEEN 1 AND 256),
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    external_url TEXT NULL,
    observed_at TEXT NOT NULL,
    source_updated_at TEXT NULL,
    PRIMARY KEY(provider, entity_type, external_id)
) STRICT;
CREATE INDEX media_external_refs_media ON media_external_refs(media_id);
CREATE INDEX media_external_refs_provider ON media_external_refs(provider, external_id);

CREATE TABLE media_source_values (
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    provider TEXT NOT NULL,
    field_name TEXT NOT NULL CHECK(length(field_name) BETWEEN 1 AND 128),
    value_json TEXT NOT NULL CHECK(json_valid(value_json)),
    value_type TEXT NOT NULL CHECK(value_type IN ('string','integer','number','boolean','date','string_list')),
    fetched_at TEXT NOT NULL,
    source_updated_at TEXT NULL,
    storage_policy_ref TEXT NOT NULL,
    completeness TEXT NOT NULL DEFAULT 'complete' CHECK(completeness IN ('complete','partial')),
    PRIMARY KEY(media_id, provider, field_name)
) STRICT;

CREATE TABLE media_ratings (
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    provider TEXT NOT NULL,
    score REAL NOT NULL,
    scale_min REAL NOT NULL,
    scale_max REAL NOT NULL,
    vote_count INTEGER NULL CHECK(vote_count IS NULL OR vote_count >= 0),
    fetched_at TEXT NOT NULL,
    source_updated_at TEXT NULL,
    storage_policy_ref TEXT NOT NULL,
    PRIMARY KEY(media_id, provider)
) STRICT;

CREATE TABLE media_images (
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    provider TEXT NOT NULL,
    image_kind TEXT NOT NULL CHECK(image_kind IN ('poster','backdrop','cover','thumbnail')),
    url TEXT NOT NULL CHECK(length(url) BETWEEN 1 AND 2048),
    fetched_at TEXT NOT NULL,
    storage_policy_ref TEXT NOT NULL,
    PRIMARY KEY(media_id, provider, image_kind)
) STRICT;

CREATE TABLE broadcast_slots (
    broadcast_id TEXT PRIMARY KEY CHECK(length(broadcast_id) = 36),
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    episode_media_id TEXT NULL REFERENCES media_items(media_id),
    provider TEXT NOT NULL,
    external_slot_id TEXT NULL,
    slot_kind TEXT NOT NULL CHECK(slot_kind IN ('airing','release')),
    starts_at TEXT NOT NULL,
    ends_at TEXT NULL,
    timezone TEXT NULL,
    status TEXT NOT NULL CHECK(status IN ('scheduled','aired','cancelled')),
    fetched_at TEXT NOT NULL,
    source_updated_at TEXT NULL
) STRICT;
CREATE UNIQUE INDEX broadcast_slots_external ON broadcast_slots(provider, external_slot_id) WHERE external_slot_id IS NOT NULL;
CREATE INDEX broadcast_slots_media ON broadcast_slots(media_id, starts_at);

CREATE TABLE catalog_imports (
    import_id TEXT PRIMARY KEY CHECK(length(import_id) = 36),
    provider TEXT NOT NULL,
    snapshot_version TEXT NOT NULL CHECK(length(snapshot_version) BETWEEN 1 AND 128),
    status TEXT NOT NULL CHECK(status IN ('staging','active','superseded','failed')),
    record_count INTEGER NOT NULL DEFAULT 0 CHECK(record_count >= 0),
    checksum TEXT NULL,
    error_code TEXT NULL,
    created_at TEXT NOT NULL,
    activated_at TEXT NULL
) STRICT;
CREATE UNIQUE INDEX catalog_imports_one_active ON catalog_imports(provider) WHERE status = 'active';
CREATE INDEX catalog_imports_provider ON catalog_imports(provider, status);

CREATE TABLE catalog_import_staging (
    import_id TEXT NOT NULL REFERENCES catalog_imports(import_id) ON DELETE CASCADE,
    record_kind TEXT NOT NULL,
    external_id TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    PRIMARY KEY(import_id, record_kind, external_id)
) STRICT;
