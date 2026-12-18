CREATE TABLE library_items_v0004 (
    library_item_id TEXT PRIMARY KEY CHECK(length(library_item_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    status TEXT NOT NULL CHECK(status IN ('planned','in_progress','completed','on_hold','dropped')),
    rating INTEGER NULL CHECK(rating BETWEEN 0 AND 10),
    notes TEXT NULL CHECK(length(notes) <= 16384),
    source TEXT NOT NULL CHECK(source IN ('local','import','agent','merge')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(tenant_id, owner_id, media_id),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE TABLE library_item_tags_v0004 (
    library_item_id TEXT NOT NULL REFERENCES library_items_v0004(library_item_id) ON DELETE CASCADE,
    tag_id TEXT NOT NULL REFERENCES library_tags(tag_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL DEFAULT 0 CHECK(ordinal >= 0),
    PRIMARY KEY(library_item_id, tag_id)
) STRICT;
INSERT INTO library_items_v0004(
    library_item_id,tenant_id,owner_id,media_id,status,rating,notes,source,revision,created_at,
    updated_at
)
SELECT library_item_id,tenant_id,owner_id,media_id,status,rating,notes,source,revision,created_at,
       updated_at
FROM library_items;
INSERT INTO library_item_tags_v0004(library_item_id,tag_id,ordinal)
SELECT library_item_id,tag_id,ordinal FROM library_item_tags;
DROP TABLE library_item_tags;
DROP TABLE library_items;
ALTER TABLE library_items_v0004 RENAME TO library_items;
ALTER TABLE library_item_tags_v0004 RENAME TO library_item_tags;
CREATE INDEX library_items_owner_status ON library_items(tenant_id, owner_id, status);

ALTER TABLE progress_records RENAME TO progress_records_legacy_0003;
CREATE TABLE progress_records (
    progress_id TEXT PRIMARY KEY CHECK(length(progress_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    kind TEXT NOT NULL REFERENCES progress_kinds(code),
    unit_kind TEXT NOT NULL DEFAULT '',
    payload_version INTEGER NOT NULL DEFAULT 1,
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    last_source TEXT NOT NULL CHECK(last_source IN ('local','import','agent','sync','merge')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(tenant_id, owner_id, media_id, kind, unit_kind),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
INSERT INTO progress_records(
    progress_id,tenant_id,owner_id,media_id,kind,unit_kind,payload_version,payload_json,
    revision,last_source,created_at,updated_at
)
SELECT progress_id,tenant_id,owner_id,media_id,kind,unit_kind,payload_version,payload_json,
       revision,last_source,created_at,updated_at
FROM progress_records_legacy_0003;
DROP TABLE progress_records_legacy_0003;

CREATE TABLE remote_snapshots (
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
    entry_count INTEGER NOT NULL CHECK(entry_count BETWEEN 0 AND 5000),
    observed_at TEXT NOT NULL,
    UNIQUE(binding_id, request_key),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE INDEX remote_snapshots_binding_observed ON remote_snapshots(binding_id, observed_at DESC);

CREATE TABLE remote_snapshot_items (
    snapshot_item_id TEXT PRIMARY KEY CHECK(length(snapshot_item_id) = 36),
    snapshot_id TEXT NOT NULL REFERENCES remote_snapshots(snapshot_id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    external_id TEXT NOT NULL,
    resolved_media_id TEXT NULL REFERENCES media_items(media_id),
    remote_fields_json TEXT NOT NULL CHECK(json_valid(remote_fields_json)),
    remote_item_digest TEXT NOT NULL CHECK(length(remote_item_digest) = 64),
    remote_version TEXT NULL,
    observed_at TEXT NOT NULL,
    UNIQUE(snapshot_id, provider, entity_type, external_id)
) STRICT;
CREATE INDEX remote_snapshot_items_external ON remote_snapshot_items(provider, entity_type, external_id);

CREATE TABLE merge_previews (
    preview_id TEXT PRIMARY KEY CHECK(length(preview_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    actor_principal_id TEXT NOT NULL,
    authorization_subject_ref TEXT NULL,
    delegation_ref TEXT NULL,
    binding_id TEXT NOT NULL REFERENCES account_bindings(binding_id),
    snapshot_id TEXT NOT NULL REFERENCES remote_snapshots(snapshot_id),
    snapshot_digest TEXT NOT NULL CHECK(length(snapshot_digest) = 64),
    mapping_version TEXT NOT NULL,
    preview_digest TEXT NOT NULL CHECK(length(preview_digest) = 64),
    completeness TEXT NOT NULL CHECK(completeness IN ('complete','partial')),
    status TEXT NOT NULL CHECK(status IN ('active','expired')),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE INDEX merge_previews_owner ON merge_previews(tenant_id, owner_id, created_at DESC);

CREATE TABLE merge_preview_fields (
    preview_field_id TEXT PRIMARY KEY CHECK(length(preview_field_id) = 36),
    preview_id TEXT NOT NULL REFERENCES merge_previews(preview_id) ON DELETE CASCADE,
    snapshot_item_id TEXT NOT NULL REFERENCES remote_snapshot_items(snapshot_item_id),
    media_id TEXT NULL REFERENCES media_items(media_id),
    field_name TEXT NOT NULL,
    local_record_type TEXT NULL CHECK(local_record_type IS NULL OR local_record_type IN ('library_item','progress_record','library_item_control')),
    local_record_id TEXT NULL,
    local_revision INTEGER NOT NULL CHECK(local_revision >= 0),
    local_value_json TEXT NULL CHECK(local_value_json IS NULL OR json_valid(local_value_json)),
    remote_value_json TEXT NULL CHECK(remote_value_json IS NULL OR json_valid(remote_value_json)),
    baseline_value_json TEXT NULL CHECK(baseline_value_json IS NULL OR json_valid(baseline_value_json)),
    override_value_json TEXT NULL CHECK(override_value_json IS NULL OR json_valid(override_value_json)),
    classification TEXT NOT NULL CHECK(classification IN ('equal','remote_changed','local_changed','both_changed','no_baseline','unsupported','local_only','remote_only','mapping_missing','remote_missing','partial_unknown')),
    permitted_choices_json TEXT NOT NULL CHECK(json_valid(permitted_choices_json)),
    UNIQUE(preview_id, snapshot_item_id, field_name)
) STRICT;
CREATE INDEX merge_preview_fields_item ON merge_preview_fields(preview_id, snapshot_item_id);

CREATE TABLE merge_selections (
    selection_id TEXT PRIMARY KEY CHECK(length(selection_id) = 36),
    tenant_id TEXT NOT NULL,
    actor_principal_id TEXT NOT NULL,
    authorization_subject_ref TEXT NULL,
    delegation_ref TEXT NULL,
    preview_id TEXT NOT NULL REFERENCES merge_previews(preview_id) ON DELETE CASCADE,
    snapshot_item_id TEXT NOT NULL REFERENCES remote_snapshot_items(snapshot_item_id),
    field_name TEXT NOT NULL,
    local_revision INTEGER NOT NULL CHECK(local_revision >= 0),
    choice TEXT NOT NULL CHECK(choice IN ('keep_local','use_remote','skip')),
    request_key TEXT NOT NULL,
    request_digest TEXT NOT NULL CHECK(length(request_digest) = 64),
    created_at TEXT NOT NULL,
    UNIQUE(preview_id, snapshot_item_id, field_name, request_key),
    FOREIGN KEY(tenant_id, authorization_subject_ref) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE INDEX merge_selections_preview ON merge_selections(preview_id, created_at);

CREATE TABLE merge_confirmations (
    confirmation_id TEXT PRIMARY KEY CHECK(length(confirmation_id) = 36),
    confirmation_digest TEXT NOT NULL UNIQUE CHECK(length(confirmation_digest) = 64),
    tenant_id TEXT NOT NULL,
    actor_principal_id TEXT NOT NULL,
    authorization_subject_ref TEXT NOT NULL,
    delegation_key TEXT NOT NULL,
    preview_id TEXT NOT NULL REFERENCES merge_previews(preview_id),
    selection_digest TEXT NOT NULL CHECK(length(selection_digest) = 64),
    operation_key TEXT NOT NULL CHECK(length(operation_key) BETWEEN 1 AND 128),
    expires_at TEXT NOT NULL,
    consumed_at TEXT NULL,
    consumed_by_operation_id TEXT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(tenant_id, authorization_subject_ref) REFERENCES users(tenant_id, user_id),
    UNIQUE(preview_id, selection_digest, operation_key)
) STRICT;
CREATE INDEX merge_confirmations_preview ON merge_confirmations(preview_id, expires_at);

CREATE TABLE merge_operations (
    operation_id TEXT PRIMARY KEY CHECK(length(operation_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    actor_principal_id TEXT NOT NULL,
    authorization_subject_ref TEXT NULL,
    authorization_subject_key TEXT NOT NULL,
    delegation_ref TEXT NULL,
    delegation_key TEXT NOT NULL,
    preview_id TEXT NOT NULL REFERENCES merge_previews(preview_id),
    confirmation_id TEXT NOT NULL REFERENCES merge_confirmations(confirmation_id),
    request_key TEXT NOT NULL,
    request_digest TEXT NOT NULL CHECK(length(request_digest) = 64),
    status TEXT NOT NULL CHECK(status IN ('pending','completed','partial')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT NULL,
    UNIQUE(tenant_id, actor_principal_id, authorization_subject_key, delegation_key, request_key),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE INDEX merge_operations_owner ON merge_operations(tenant_id, owner_id, created_at DESC);

CREATE TABLE merge_item_receipts (
    item_receipt_id TEXT PRIMARY KEY CHECK(length(item_receipt_id) = 36),
    operation_id TEXT NOT NULL REFERENCES merge_operations(operation_id) ON DELETE CASCADE,
    snapshot_item_id TEXT NOT NULL REFERENCES remote_snapshot_items(snapshot_item_id),
    media_id TEXT NULL REFERENCES media_items(media_id),
    status TEXT NOT NULL CHECK(status IN ('pending','completed','failed')),
    decision_ids_json TEXT NOT NULL CHECK(json_valid(decision_ids_json)),
    result_revisions_json TEXT NOT NULL CHECK(json_valid(result_revisions_json)),
    error_code TEXT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT NULL,
    UNIQUE(operation_id, snapshot_item_id)
) STRICT;
CREATE INDEX merge_item_receipts_operation ON merge_item_receipts(operation_id, status);

CREATE TABLE merge_decisions (
    decision_id TEXT PRIMARY KEY CHECK(length(decision_id) = 36),
    operation_id TEXT NOT NULL REFERENCES merge_operations(operation_id) ON DELETE CASCADE,
    item_receipt_id TEXT NOT NULL REFERENCES merge_item_receipts(item_receipt_id),
    binding_id TEXT NOT NULL REFERENCES account_bindings(binding_id),
    snapshot_id TEXT NOT NULL REFERENCES remote_snapshots(snapshot_id),
    snapshot_item_id TEXT NOT NULL REFERENCES remote_snapshot_items(snapshot_item_id),
    media_id TEXT NULL REFERENCES media_items(media_id),
    field_name TEXT NOT NULL,
    choice TEXT NOT NULL CHECK(choice IN ('keep_local','use_remote','skip')),
    local_record_type TEXT NULL CHECK(local_record_type IS NULL OR local_record_type IN ('library_item','progress_record','library_item_control')),
    local_record_id TEXT NULL,
    local_revision_before INTEGER NOT NULL CHECK(local_revision_before >= 0),
    local_revision_after INTEGER NULL CHECK(local_revision_after IS NULL OR local_revision_after >= 0),
    remote_value_json TEXT NULL CHECK(remote_value_json IS NULL OR json_valid(remote_value_json)),
    baseline_value_json TEXT NULL CHECK(baseline_value_json IS NULL OR json_valid(baseline_value_json)),
    override_value_json TEXT NULL CHECK(override_value_json IS NULL OR json_valid(override_value_json)),
    occurred_at TEXT NOT NULL,
    UNIQUE(operation_id, snapshot_item_id, field_name)
) STRICT;
CREATE INDEX merge_decisions_binding_media ON merge_decisions(binding_id, media_id, field_name, occurred_at DESC);
