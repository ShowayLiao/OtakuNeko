-- Media architecture rework (PostgreSQL).  Mirrors sqlite/0013_sources_events_jobs.sql.

CREATE TABLE media_source_values_v0012 (
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    source_id TEXT NOT NULL CHECK(char_length(source_id) BETWEEN 1 AND 128),
    provider TEXT NOT NULL CHECK(char_length(provider) BETWEEN 1 AND 64),
    field_name TEXT NOT NULL CHECK(char_length(field_name) BETWEEN 1 AND 128),
    value_json JSONB NOT NULL,
    value_type TEXT NOT NULL CHECK(value_type IN ('string','integer','number','boolean','date','string_list')),
    fetched_at TIMESTAMPTZ NOT NULL,
    source_updated_at TIMESTAMPTZ NULL,
    storage_policy_ref TEXT NOT NULL,
    completeness TEXT NOT NULL DEFAULT 'complete' CHECK(completeness IN ('complete','partial')),
    PRIMARY KEY(media_id, source_id, field_name)
);
INSERT INTO media_source_values_v0012(
    media_id, source_id, provider, field_name, value_json, value_type, fetched_at,
    source_updated_at, storage_policy_ref, completeness
)
SELECT media_id, provider || '.legacy', provider, field_name, value_json, value_type,
       fetched_at, source_updated_at, storage_policy_ref, completeness
FROM media_source_values;
DROP TABLE media_source_values;
ALTER TABLE media_source_values_v0012 RENAME TO media_source_values;
CREATE INDEX media_source_values_media ON media_source_values(media_id);

CREATE TABLE media_ratings_v0012 (
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    source_id TEXT NOT NULL CHECK(char_length(source_id) BETWEEN 1 AND 128),
    provider TEXT NOT NULL CHECK(char_length(provider) BETWEEN 1 AND 64),
    score DOUBLE PRECISION NOT NULL,
    scale_min DOUBLE PRECISION NOT NULL,
    scale_max DOUBLE PRECISION NOT NULL,
    vote_count INTEGER NULL CHECK(vote_count IS NULL OR vote_count >= 0),
    fetched_at TIMESTAMPTZ NOT NULL,
    source_updated_at TIMESTAMPTZ NULL,
    storage_policy_ref TEXT NOT NULL,
    PRIMARY KEY(media_id, source_id)
);
INSERT INTO media_ratings_v0012(
    media_id, source_id, provider, score, scale_min, scale_max, vote_count, fetched_at,
    source_updated_at, storage_policy_ref
)
SELECT media_id, provider || '.legacy', provider, score, scale_min, scale_max, vote_count,
       fetched_at, source_updated_at, storage_policy_ref
FROM media_ratings;
DROP TABLE media_ratings;
ALTER TABLE media_ratings_v0012 RENAME TO media_ratings;

CREATE TABLE media_images_v0012 (
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    source_id TEXT NOT NULL CHECK(char_length(source_id) BETWEEN 1 AND 128),
    provider TEXT NOT NULL CHECK(char_length(provider) BETWEEN 1 AND 64),
    image_kind TEXT NOT NULL CHECK(image_kind IN ('poster','backdrop','cover','thumbnail')),
    url TEXT NOT NULL CHECK(char_length(url) BETWEEN 1 AND 2048),
    fetched_at TIMESTAMPTZ NOT NULL,
    source_updated_at TIMESTAMPTZ NULL,
    storage_policy_ref TEXT NOT NULL,
    PRIMARY KEY(media_id, source_id, image_kind)
);
INSERT INTO media_images_v0012(
    media_id, source_id, provider, image_kind, url, fetched_at, storage_policy_ref
)
SELECT media_id, provider || '.legacy', provider, image_kind, url, fetched_at,
       storage_policy_ref
FROM media_images;
DROP TABLE media_images;
ALTER TABLE media_images_v0012 RENAME TO media_images;

ALTER TABLE remote_snapshots DROP CONSTRAINT IF EXISTS remote_snapshots_entry_count_check;
ALTER TABLE remote_snapshots ADD CONSTRAINT remote_snapshots_entry_count_check
    CHECK(entry_count >= 0);

ALTER TABLE remote_snapshot_items ADD COLUMN remote_title TEXT NULL
    CHECK(remote_title IS NULL OR char_length(remote_title) BETWEEN 1 AND 512);
ALTER TABLE remote_snapshot_items ADD COLUMN remote_media_type TEXT NULL
    CHECK(remote_media_type IS NULL OR char_length(remote_media_type) BETWEEN 1 AND 32);

ALTER TABLE merge_selections DROP CONSTRAINT IF EXISTS merge_selections_choice_check;
ALTER TABLE merge_selections ADD CONSTRAINT merge_selections_choice_check
    CHECK(choice IN ('keep_local','use_remote','skip','remove_local'));

ALTER TABLE merge_decisions DROP CONSTRAINT IF EXISTS merge_decisions_choice_check;
ALTER TABLE merge_decisions ADD CONSTRAINT merge_decisions_choice_check
    CHECK(choice IN ('keep_local','use_remote','skip','remove_local'));

CREATE TABLE personal_business_events (
    sequence BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id UUID NOT NULL UNIQUE,
    event_key TEXT NOT NULL UNIQUE CHECK(char_length(event_key) BETWEEN 1 AND 256),
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    media_id UUID NULL REFERENCES media_items(media_id),
    entity_kind TEXT NOT NULL CHECK(entity_kind IN ('library_item','progress_record','media')),
    entity_id UUID NULL,
    event_type TEXT NOT NULL CHECK(event_type IN (
        'library.added','library.removed','library.status_changed',
        'library.rating_changed','library.tags_changed','library.notes_changed',
        'library.custom_title_changed','progress.updated','library.imported'
    )),
    old_value_json JSONB NULL,
    new_value_json JSONB NULL,
    occurred_at TIMESTAMPTZ NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('local','import','merge','agent','sync')),
    request_key TEXT NULL,
    operation_id UUID NULL,
    source_reference_json JSONB NULL,
    payload_version INTEGER NOT NULL DEFAULT 1 CHECK(payload_version > 0),
    schema_version TEXT NOT NULL DEFAULT '1.0' CHECK(schema_version = '1.0'),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE INDEX personal_business_events_owner
    ON personal_business_events(tenant_id, owner_id, sequence);
CREATE INDEX personal_business_events_media
    ON personal_business_events(tenant_id, owner_id, media_id, sequence);
CREATE INDEX personal_business_events_type
    ON personal_business_events(tenant_id, owner_id, event_type, sequence);
CREATE INDEX personal_business_events_recorded
    ON personal_business_events(tenant_id, owner_id, recorded_at);

CREATE TABLE sync_runs (
    run_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    binding_id UUID NOT NULL REFERENCES account_bindings(binding_id) ON DELETE CASCADE,
    request_key TEXT NOT NULL CHECK(char_length(request_key) BETWEEN 1 AND 256),
    status TEXT NOT NULL CHECK(status IN ('running','completed','partial','failed')),
    phase TEXT NOT NULL DEFAULT 'fetching'
        CHECK(phase IN ('fetching','resolving','snapshot_created')),
    cursor TEXT NULL,
    page_count INTEGER NOT NULL DEFAULT 0 CHECK(page_count >= 0),
    entry_count INTEGER NOT NULL DEFAULT 0 CHECK(entry_count >= 0),
    completeness TEXT NULL CHECK(completeness IS NULL OR completeness IN ('complete','partial')),
    snapshot_id UUID NULL REFERENCES remote_snapshots(snapshot_id),
    error_code TEXT NULL,
    request_digest TEXT NOT NULL CHECK(char_length(request_digest) = 64),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    completed_at TIMESTAMPTZ NULL,
    UNIQUE(tenant_id, owner_id, binding_id, request_key),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE INDEX sync_runs_status ON sync_runs(status, updated_at);

CREATE TABLE business_jobs (
    job_id UUID PRIMARY KEY,
    tenant_id TEXT NULL,
    owner_id UUID NULL,
    job_kind TEXT NOT NULL CHECK(char_length(job_kind) BETWEEN 1 AND 64),
    provider TEXT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed','cancelled')),
    phase TEXT NULL,
    progress_json JSONB NULL,
    payload_json JSONB NOT NULL,
    result_json JSONB NULL,
    error_code TEXT NULL,
    attempt INTEGER NOT NULL DEFAULT 0 CHECK(attempt >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 3 CHECK(max_attempts > 0),
    request_key TEXT NULL,
    lease_owner TEXT NULL,
    lease_expires_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    started_at TIMESTAMPTZ NULL,
    completed_at TIMESTAMPTZ NULL
);
CREATE UNIQUE INDEX business_jobs_one_active
    ON business_jobs(job_kind, provider) WHERE status IN ('queued','running');
CREATE INDEX business_jobs_status ON business_jobs(status, updated_at);

CREATE TABLE catalog_datasets (
    dataset_id UUID PRIMARY KEY,
    provider TEXT NOT NULL CHECK(char_length(provider) BETWEEN 1 AND 64),
    source_id TEXT NOT NULL CHECK(char_length(source_id) BETWEEN 1 AND 128),
    version TEXT NOT NULL CHECK(char_length(version) BETWEEN 1 AND 128),
    status TEXT NOT NULL CHECK(status IN ('staged','building','ready','active','failed','superseded','removed')),
    record_count INTEGER NOT NULL DEFAULT 0 CHECK(record_count >= 0),
    checksum TEXT NULL,
    index_path TEXT NULL,
    manifest_json JSONB NULL,
    error_code TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    activated_at TIMESTAMPTZ NULL,
    UNIQUE(source_id, version)
);
CREATE UNIQUE INDEX catalog_datasets_one_active
    ON catalog_datasets(source_id) WHERE status = 'active';
CREATE INDEX catalog_datasets_source ON catalog_datasets(source_id, status);

CREATE INDEX library_items_owner_created
    ON library_items(tenant_id, owner_id, created_at DESC);
CREATE INDEX library_items_owner_rating
    ON library_items(tenant_id, owner_id, rating);
