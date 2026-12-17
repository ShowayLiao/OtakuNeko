-- Media architecture rework: source-level metadata, business history, resumable
-- sync runs, business jobs and archive dataset registry.
--
-- media_source_values / media_ratings / media_images gain a source_id dimension so
-- bangumi.api and bangumi.archive can coexist for the same media item.  Legacy rows
-- were written before sources were separated and cannot be attributed reliably to
-- either feed, so they move to a stable "<provider>.legacy" source.
--
-- The migration runner disables SQLite foreign-key enforcement for migrations and
-- runs PRAGMA foreign_key_check before commit, which allows the merge tables that
-- are referenced by other tables to be rebuilt with relaxed CHECK constraints.

CREATE TABLE media_source_values_v0013 (
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    source_id TEXT NOT NULL CHECK(length(source_id) BETWEEN 1 AND 128),
    provider TEXT NOT NULL CHECK(length(provider) BETWEEN 1 AND 64),
    field_name TEXT NOT NULL CHECK(length(field_name) BETWEEN 1 AND 128),
    value_json TEXT NOT NULL CHECK(json_valid(value_json)),
    value_type TEXT NOT NULL CHECK(value_type IN ('string','integer','number','boolean','date','string_list')),
    fetched_at TEXT NOT NULL,
    source_updated_at TEXT NULL,
    storage_policy_ref TEXT NOT NULL,
    completeness TEXT NOT NULL DEFAULT 'complete' CHECK(completeness IN ('complete','partial')),
    PRIMARY KEY(media_id, source_id, field_name)
) STRICT;
INSERT INTO media_source_values_v0013(
    media_id, source_id, provider, field_name, value_json, value_type, fetched_at,
    source_updated_at, storage_policy_ref, completeness
)
SELECT media_id, provider || '.legacy', provider, field_name, value_json, value_type,
       fetched_at, source_updated_at, storage_policy_ref, completeness
FROM media_source_values;
DROP TABLE media_source_values;
ALTER TABLE media_source_values_v0013 RENAME TO media_source_values;
CREATE INDEX media_source_values_media ON media_source_values(media_id);

CREATE TABLE media_ratings_v0013 (
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    source_id TEXT NOT NULL CHECK(length(source_id) BETWEEN 1 AND 128),
    provider TEXT NOT NULL CHECK(length(provider) BETWEEN 1 AND 64),
    score REAL NOT NULL,
    scale_min REAL NOT NULL,
    scale_max REAL NOT NULL,
    vote_count INTEGER NULL CHECK(vote_count IS NULL OR vote_count >= 0),
    fetched_at TEXT NOT NULL,
    source_updated_at TEXT NULL,
    storage_policy_ref TEXT NOT NULL,
    PRIMARY KEY(media_id, source_id)
) STRICT;
INSERT INTO media_ratings_v0013(
    media_id, source_id, provider, score, scale_min, scale_max, vote_count, fetched_at,
    source_updated_at, storage_policy_ref
)
SELECT media_id, provider || '.legacy', provider, score, scale_min, scale_max, vote_count,
       fetched_at, source_updated_at, storage_policy_ref
FROM media_ratings;
DROP TABLE media_ratings;
ALTER TABLE media_ratings_v0013 RENAME TO media_ratings;

CREATE TABLE media_images_v0013 (
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    source_id TEXT NOT NULL CHECK(length(source_id) BETWEEN 1 AND 128),
    provider TEXT NOT NULL CHECK(length(provider) BETWEEN 1 AND 64),
    image_kind TEXT NOT NULL CHECK(image_kind IN ('poster','backdrop','cover','thumbnail')),
    url TEXT NOT NULL CHECK(length(url) BETWEEN 1 AND 2048),
    fetched_at TEXT NOT NULL,
    source_updated_at TEXT NULL,
    storage_policy_ref TEXT NOT NULL,
    PRIMARY KEY(media_id, source_id, image_kind)
) STRICT;
INSERT INTO media_images_v0013(
    media_id, source_id, provider, image_kind, url, fetched_at, storage_policy_ref
)
SELECT media_id, provider || '.legacy', provider, image_kind, url, fetched_at,
       storage_policy_ref
FROM media_images;
DROP TABLE media_images;
ALTER TABLE media_images_v0013 RENAME TO media_images;

-- Merge flow: remote cancellation may now be resolved explicitly (remove_local),
-- and collection snapshots are no longer capped at 5000 entries.
CREATE TABLE remote_snapshots_v0013 (
    snapshot_id TEXT PRIMARY KEY CHECK(length(snapshot_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    binding_id TEXT NOT NULL REFERENCES account_bindings(binding_id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    external_account_id TEXT NOT NULL,
    request_key TEXT NOT NULL CHECK(length(request_key) BETWEEN 1 AND 256),
    content_digest TEXT NOT NULL CHECK(length(content_digest) = 64),
    completeness TEXT NOT NULL CHECK(completeness IN ('complete','partial')),
    mapping_version TEXT NOT NULL,
    remote_cursor TEXT NULL,
    entry_count INTEGER NOT NULL CHECK(entry_count >= 0),
    observed_at TEXT NOT NULL,
    UNIQUE(binding_id, request_key),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
INSERT INTO remote_snapshots_v0013(
    snapshot_id, tenant_id, owner_id, binding_id, provider, external_account_id,
    request_key, content_digest, completeness, mapping_version, remote_cursor,
    entry_count, observed_at
)
SELECT snapshot_id, tenant_id, owner_id, binding_id, provider, external_account_id,
       request_key, content_digest, completeness, mapping_version, remote_cursor,
       entry_count, observed_at
FROM remote_snapshots;
DROP TABLE remote_snapshots;
ALTER TABLE remote_snapshots_v0013 RENAME TO remote_snapshots;
CREATE INDEX remote_snapshots_binding_observed ON remote_snapshots(binding_id, observed_at DESC);

ALTER TABLE remote_snapshot_items ADD COLUMN remote_title TEXT NULL
    CHECK(remote_title IS NULL OR length(remote_title) BETWEEN 1 AND 512);
ALTER TABLE remote_snapshot_items ADD COLUMN remote_media_type TEXT NULL
    CHECK(remote_media_type IS NULL OR length(remote_media_type) BETWEEN 1 AND 32);

CREATE TABLE merge_selections_v0013 (
    selection_id TEXT PRIMARY KEY CHECK(length(selection_id) = 36),
    tenant_id TEXT NOT NULL,
    actor_principal_id TEXT NOT NULL,
    authorization_subject_ref TEXT NULL,
    delegation_ref TEXT NULL,
    preview_id TEXT NOT NULL REFERENCES merge_previews(preview_id) ON DELETE CASCADE,
    snapshot_item_id TEXT NOT NULL REFERENCES remote_snapshot_items(snapshot_item_id),
    field_name TEXT NOT NULL,
    local_revision INTEGER NOT NULL CHECK(local_revision >= 0),
    choice TEXT NOT NULL CHECK(choice IN ('keep_local','use_remote','skip','remove_local')),
    request_key TEXT NOT NULL,
    request_digest TEXT NOT NULL CHECK(length(request_digest) = 64),
    created_at TEXT NOT NULL,
    UNIQUE(preview_id, snapshot_item_id, field_name, request_key),
    FOREIGN KEY(tenant_id, authorization_subject_ref) REFERENCES users(tenant_id, user_id)
) STRICT;
INSERT INTO merge_selections_v0013(
    selection_id, tenant_id, actor_principal_id, authorization_subject_ref,
    delegation_ref, preview_id, snapshot_item_id, field_name, local_revision, choice,
    request_key, request_digest, created_at
)
SELECT selection_id, tenant_id, actor_principal_id, authorization_subject_ref,
       delegation_ref, preview_id, snapshot_item_id, field_name, local_revision, choice,
       request_key, request_digest, created_at
FROM merge_selections;
DROP TABLE merge_selections;
ALTER TABLE merge_selections_v0013 RENAME TO merge_selections;
CREATE INDEX merge_selections_preview ON merge_selections(preview_id, created_at);

CREATE TABLE merge_decisions_v0013 (
    decision_id TEXT PRIMARY KEY CHECK(length(decision_id) = 36),
    operation_id TEXT NOT NULL REFERENCES merge_operations(operation_id) ON DELETE CASCADE,
    item_receipt_id TEXT NOT NULL REFERENCES merge_item_receipts(item_receipt_id),
    binding_id TEXT NOT NULL REFERENCES account_bindings(binding_id),
    snapshot_id TEXT NOT NULL REFERENCES remote_snapshots(snapshot_id),
    snapshot_item_id TEXT NOT NULL REFERENCES remote_snapshot_items(snapshot_item_id),
    media_id TEXT NULL REFERENCES media_items(media_id),
    field_name TEXT NOT NULL,
    choice TEXT NOT NULL CHECK(choice IN ('keep_local','use_remote','skip','remove_local')),
    local_record_type TEXT NULL CHECK(local_record_type IS NULL OR local_record_type IN ('library_item','progress_record','library_item_control')),
    local_record_id TEXT NULL,
    local_revision_before INTEGER NOT NULL CHECK(local_revision_before >= 0),
    local_revision_after INTEGER NULL CHECK(local_revision_after >= 0),
    remote_value_json TEXT NULL CHECK(remote_value_json IS NULL OR json_valid(remote_value_json)),
    baseline_value_json TEXT NULL CHECK(baseline_value_json IS NULL OR json_valid(baseline_value_json)),
    override_value_json TEXT NULL CHECK(override_value_json IS NULL OR json_valid(override_value_json)),
    occurred_at TEXT NOT NULL,
    UNIQUE(operation_id, snapshot_item_id, field_name)
) STRICT;
INSERT INTO merge_decisions_v0013(
    decision_id, operation_id, item_receipt_id, binding_id, snapshot_id, snapshot_item_id,
    media_id, field_name, choice, local_record_type, local_record_id,
    local_revision_before, local_revision_after, remote_value_json,
    baseline_value_json, override_value_json, occurred_at
)
SELECT decision_id, operation_id, item_receipt_id, binding_id, snapshot_id, snapshot_item_id,
       media_id, field_name, choice, local_record_type, local_record_id,
       local_revision_before, local_revision_after, remote_value_json,
       baseline_value_json, override_value_json, occurred_at
FROM merge_decisions;
DROP TABLE merge_decisions;
ALTER TABLE merge_decisions_v0013 RENAME TO merge_decisions;
CREATE INDEX merge_decisions_binding_media
    ON merge_decisions(binding_id, media_id, field_name, occurred_at DESC);

-- Append-only personal business history.  The autoincrement sequence is the
-- incremental cursor for business event consumers (Personal Memory / Agent).
CREATE TABLE personal_business_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE CHECK(length(event_id) = 36),
    event_key TEXT NOT NULL UNIQUE CHECK(length(event_key) BETWEEN 1 AND 256),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    media_id TEXT NULL REFERENCES media_items(media_id),
    entity_kind TEXT NOT NULL CHECK(entity_kind IN ('library_item','progress_record','media')),
    entity_id TEXT NULL,
    event_type TEXT NOT NULL CHECK(event_type IN (
        'library.added','library.removed','library.status_changed',
        'library.rating_changed','library.tags_changed','library.notes_changed',
        'library.custom_title_changed','progress.updated','library.imported'
    )),
    old_value_json TEXT NULL CHECK(old_value_json IS NULL OR json_valid(old_value_json)),
    new_value_json TEXT NULL CHECK(new_value_json IS NULL OR json_valid(new_value_json)),
    occurred_at TEXT NULL,
    recorded_at TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('local','import','merge','agent','sync')),
    request_key TEXT NULL,
    operation_id TEXT NULL,
    source_reference_json TEXT NULL
        CHECK(source_reference_json IS NULL OR json_valid(source_reference_json)),
    payload_version INTEGER NOT NULL DEFAULT 1 CHECK(payload_version > 0),
    schema_version TEXT NOT NULL DEFAULT '1.0' CHECK(schema_version = '1.0'),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE INDEX personal_business_events_owner
    ON personal_business_events(tenant_id, owner_id, sequence);
CREATE INDEX personal_business_events_media
    ON personal_business_events(tenant_id, owner_id, media_id, sequence);
CREATE INDEX personal_business_events_type
    ON personal_business_events(tenant_id, owner_id, event_type, sequence);
CREATE INDEX personal_business_events_recorded
    ON personal_business_events(tenant_id, owner_id, recorded_at);

-- A resumable remote collection sync run.  Each page is fetched outside of a long
-- transaction, then the cursor and counters are persisted so an interrupted import
-- can be continued instead of restarting from an in-memory loop.
CREATE TABLE sync_runs (
    run_id TEXT PRIMARY KEY CHECK(length(run_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    binding_id TEXT NOT NULL REFERENCES account_bindings(binding_id) ON DELETE CASCADE,
    request_key TEXT NOT NULL CHECK(length(request_key) BETWEEN 1 AND 256),
    status TEXT NOT NULL CHECK(status IN ('running','completed','partial','failed')),
    phase TEXT NOT NULL DEFAULT 'fetching'
        CHECK(phase IN ('fetching','resolving','snapshot_created')),
    cursor TEXT NULL,
    page_count INTEGER NOT NULL DEFAULT 0 CHECK(page_count >= 0),
    entry_count INTEGER NOT NULL DEFAULT 0 CHECK(entry_count >= 0),
    completeness TEXT NULL CHECK(completeness IS NULL OR completeness IN ('complete','partial')),
    snapshot_id TEXT NULL REFERENCES remote_snapshots(snapshot_id),
    error_code TEXT NULL,
    request_digest TEXT NOT NULL CHECK(length(request_digest) = 64),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT NULL,
    UNIQUE(tenant_id, owner_id, binding_id, request_key),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE INDEX sync_runs_status ON sync_runs(status, updated_at);

-- Minimal persistent business job store for long running archive dataset work.
CREATE TABLE business_jobs (
    job_id TEXT PRIMARY KEY CHECK(length(job_id) = 36),
    tenant_id TEXT NULL,
    owner_id TEXT NULL,
    job_kind TEXT NOT NULL CHECK(length(job_kind) BETWEEN 1 AND 64),
    provider TEXT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed','cancelled')),
    phase TEXT NULL,
    progress_json TEXT NULL CHECK(progress_json IS NULL OR json_valid(progress_json)),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    result_json TEXT NULL CHECK(result_json IS NULL OR json_valid(result_json)),
    error_code TEXT NULL,
    attempt INTEGER NOT NULL DEFAULT 0 CHECK(attempt >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 3 CHECK(max_attempts > 0),
    request_key TEXT NULL,
    lease_owner TEXT NULL,
    lease_expires_at TEXT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT NULL,
    completed_at TEXT NULL
) STRICT;
CREATE UNIQUE INDEX business_jobs_one_active
    ON business_jobs(job_kind, provider) WHERE status IN ('queued','running');
CREATE INDEX business_jobs_status ON business_jobs(status, updated_at);

-- Installed archive datasets.  The index data itself lives in a separate SQLite
-- database file, while only the version/state registry lives in the business database.
CREATE TABLE catalog_datasets (
    dataset_id TEXT PRIMARY KEY CHECK(length(dataset_id) = 36),
    provider TEXT NOT NULL CHECK(length(provider) BETWEEN 1 AND 64),
    source_id TEXT NOT NULL CHECK(length(source_id) BETWEEN 1 AND 128),
    version TEXT NOT NULL CHECK(length(version) BETWEEN 1 AND 128),
    status TEXT NOT NULL CHECK(status IN ('staged','building','ready','active','failed','superseded','removed')),
    record_count INTEGER NOT NULL DEFAULT 0 CHECK(record_count >= 0),
    checksum TEXT NULL,
    index_path TEXT NULL,
    manifest_json TEXT NULL CHECK(manifest_json IS NULL OR json_valid(manifest_json)),
    error_code TEXT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    activated_at TEXT NULL,
    UNIQUE(source_id, version)
) STRICT;
CREATE UNIQUE INDEX catalog_datasets_one_active
    ON catalog_datasets(source_id) WHERE status = 'active';
CREATE INDEX catalog_datasets_source ON catalog_datasets(source_id, status);

CREATE INDEX library_items_owner_created
    ON library_items(tenant_id, owner_id, created_at DESC);
CREATE INDEX library_items_owner_rating
    ON library_items(tenant_id, owner_id, rating);
