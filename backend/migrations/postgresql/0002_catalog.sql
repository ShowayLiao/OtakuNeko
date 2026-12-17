ALTER TABLE media_items ADD COLUMN original_language TEXT NULL;
ALTER TABLE media_items ADD COLUMN release_year INTEGER NULL;

CREATE TABLE media_titles (
    media_title_id UUID PRIMARY KEY,
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    title TEXT NOT NULL CHECK(char_length(title) BETWEEN 1 AND 512),
    title_type TEXT NOT NULL CHECK(title_type IN ('primary','original','translated','alias','short')),
    language TEXT NOT NULL DEFAULT '',
    normalized_title TEXT NOT NULL CHECK(char_length(normalized_title) BETWEEN 1 AND 1024),
    source TEXT NOT NULL,
    is_primary BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE(media_id, title_type, language, title)
);
CREATE UNIQUE INDEX media_titles_one_primary ON media_titles(media_id) WHERE is_primary;
CREATE INDEX media_titles_normalized ON media_titles(normalized_title);
CREATE INDEX media_titles_media ON media_titles(media_id);

CREATE TABLE media_external_refs (
    provider TEXT NOT NULL CHECK(char_length(provider) BETWEEN 1 AND 64),
    entity_type TEXT NOT NULL CHECK(char_length(entity_type) BETWEEN 1 AND 64),
    external_id TEXT NOT NULL CHECK(char_length(external_id) BETWEEN 1 AND 256),
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    external_url TEXT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    source_updated_at TIMESTAMPTZ NULL,
    PRIMARY KEY(provider, entity_type, external_id)
);
CREATE INDEX media_external_refs_media ON media_external_refs(media_id);
CREATE INDEX media_external_refs_provider ON media_external_refs(provider, external_id);

CREATE TABLE media_source_values (
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    provider TEXT NOT NULL,
    field_name TEXT NOT NULL CHECK(char_length(field_name) BETWEEN 1 AND 128),
    value_json JSONB NOT NULL,
    value_type TEXT NOT NULL CHECK(value_type IN ('string','integer','number','boolean','date','string_list')),
    fetched_at TIMESTAMPTZ NOT NULL,
    source_updated_at TIMESTAMPTZ NULL,
    storage_policy_ref TEXT NOT NULL,
    completeness TEXT NOT NULL DEFAULT 'complete' CHECK(completeness IN ('complete','partial')),
    PRIMARY KEY(media_id, provider, field_name)
);

CREATE TABLE media_ratings (
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    provider TEXT NOT NULL,
    score DOUBLE PRECISION NOT NULL,
    scale_min DOUBLE PRECISION NOT NULL,
    scale_max DOUBLE PRECISION NOT NULL,
    vote_count INTEGER NULL CHECK(vote_count IS NULL OR vote_count >= 0),
    fetched_at TIMESTAMPTZ NOT NULL,
    source_updated_at TIMESTAMPTZ NULL,
    storage_policy_ref TEXT NOT NULL,
    PRIMARY KEY(media_id, provider)
);

CREATE TABLE media_images (
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    provider TEXT NOT NULL,
    image_kind TEXT NOT NULL CHECK(image_kind IN ('poster','backdrop','cover','thumbnail')),
    url TEXT NOT NULL CHECK(char_length(url) BETWEEN 1 AND 2048),
    fetched_at TIMESTAMPTZ NOT NULL,
    storage_policy_ref TEXT NOT NULL,
    PRIMARY KEY(media_id, provider, image_kind)
);

CREATE TABLE broadcast_slots (
    broadcast_id UUID PRIMARY KEY,
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    episode_media_id UUID NULL REFERENCES media_items(media_id),
    provider TEXT NOT NULL,
    external_slot_id TEXT NULL,
    slot_kind TEXT NOT NULL CHECK(slot_kind IN ('airing','release')),
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ NULL,
    timezone TEXT NULL,
    status TEXT NOT NULL CHECK(status IN ('scheduled','aired','cancelled')),
    fetched_at TIMESTAMPTZ NOT NULL,
    source_updated_at TIMESTAMPTZ NULL
);
CREATE UNIQUE INDEX broadcast_slots_external ON broadcast_slots(provider, external_slot_id) WHERE external_slot_id IS NOT NULL;
CREATE INDEX broadcast_slots_media ON broadcast_slots(media_id, starts_at);

CREATE TABLE catalog_imports (
    import_id UUID PRIMARY KEY,
    provider TEXT NOT NULL,
    snapshot_version TEXT NOT NULL CHECK(char_length(snapshot_version) BETWEEN 1 AND 128),
    status TEXT NOT NULL CHECK(status IN ('staging','active','superseded','failed')),
    record_count INTEGER NOT NULL DEFAULT 0 CHECK(record_count >= 0),
    checksum TEXT NULL,
    error_code TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    activated_at TIMESTAMPTZ NULL
);
CREATE UNIQUE INDEX catalog_imports_one_active ON catalog_imports(provider) WHERE status = 'active';
CREATE INDEX catalog_imports_provider ON catalog_imports(provider, status);

CREATE TABLE catalog_import_staging (
    import_id UUID NOT NULL REFERENCES catalog_imports(import_id) ON DELETE CASCADE,
    record_kind TEXT NOT NULL,
    external_id TEXT NOT NULL,
    payload_json JSONB NOT NULL,
    PRIMARY KEY(import_id, record_kind, external_id)
);
