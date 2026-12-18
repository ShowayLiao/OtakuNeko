ALTER TABLE library_items DROP CONSTRAINT library_items_source_check;
ALTER TABLE library_items ADD CONSTRAINT library_items_source_check
    CHECK(source IN ('local','import','agent','merge'));

ALTER TABLE progress_records DROP CONSTRAINT progress_records_last_source_check;
ALTER TABLE progress_records ADD CONSTRAINT progress_records_last_source_check
    CHECK(last_source IN ('local','import','agent','sync','merge'));

CREATE TABLE remote_snapshots (
    snapshot_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    binding_id UUID NOT NULL REFERENCES account_bindings(binding_id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    external_account_id TEXT NOT NULL,
    request_key TEXT NOT NULL CHECK(char_length(request_key) BETWEEN 1 AND 256),
    content_digest TEXT NOT NULL CHECK(char_length(content_digest) = 64),
    completeness TEXT NOT NULL CHECK(completeness IN ('complete','partial')),
    mapping_version TEXT NOT NULL,
    remote_cursor TEXT NULL,
    entry_count INTEGER NOT NULL CHECK(entry_count BETWEEN 0 AND 5000),
    observed_at TIMESTAMPTZ NOT NULL,
    UNIQUE(binding_id, request_key),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE INDEX remote_snapshots_binding_observed ON remote_snapshots(binding_id, observed_at DESC);

CREATE TABLE remote_snapshot_items (
    snapshot_item_id UUID PRIMARY KEY,
    snapshot_id UUID NOT NULL REFERENCES remote_snapshots(snapshot_id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    external_id TEXT NOT NULL,
    resolved_media_id UUID NULL REFERENCES media_items(media_id),
    remote_fields_json JSONB NOT NULL,
    remote_item_digest TEXT NOT NULL CHECK(char_length(remote_item_digest) = 64),
    remote_version TEXT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    UNIQUE(snapshot_id, provider, entity_type, external_id)
);
CREATE INDEX remote_snapshot_items_external ON remote_snapshot_items(provider, entity_type, external_id);

CREATE TABLE merge_previews (
    preview_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    actor_principal_id TEXT NOT NULL,
    authorization_subject_ref UUID NULL,
    delegation_ref UUID NULL,
    binding_id UUID NOT NULL REFERENCES account_bindings(binding_id),
    snapshot_id UUID NOT NULL REFERENCES remote_snapshots(snapshot_id),
    snapshot_digest TEXT NOT NULL CHECK(char_length(snapshot_digest) = 64),
    mapping_version TEXT NOT NULL,
    preview_digest TEXT NOT NULL CHECK(char_length(preview_digest) = 64),
    completeness TEXT NOT NULL CHECK(completeness IN ('complete','partial')),
    status TEXT NOT NULL CHECK(status IN ('active','expired')),
    created_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE INDEX merge_previews_owner ON merge_previews(tenant_id, owner_id, created_at DESC);

CREATE TABLE merge_preview_fields (
    preview_field_id UUID PRIMARY KEY,
    preview_id UUID NOT NULL REFERENCES merge_previews(preview_id) ON DELETE CASCADE,
    snapshot_item_id UUID NOT NULL REFERENCES remote_snapshot_items(snapshot_item_id),
    media_id UUID NULL REFERENCES media_items(media_id),
    field_name TEXT NOT NULL,
    local_record_type TEXT NULL CHECK(local_record_type IS NULL OR local_record_type IN ('library_item','progress_record','library_item_control')),
    local_record_id UUID NULL,
    local_revision INTEGER NOT NULL CHECK(local_revision >= 0),
    local_value_json JSONB NULL,
    remote_value_json JSONB NULL,
    baseline_value_json JSONB NULL,
    override_value_json JSONB NULL,
    classification TEXT NOT NULL CHECK(classification IN ('equal','remote_changed','local_changed','both_changed','no_baseline','unsupported','local_only','remote_only','mapping_missing','remote_missing','partial_unknown')),
    permitted_choices_json JSONB NOT NULL,
    UNIQUE(preview_id, snapshot_item_id, field_name)
);
CREATE INDEX merge_preview_fields_item ON merge_preview_fields(preview_id, snapshot_item_id);

CREATE TABLE merge_selections (
    selection_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    actor_principal_id TEXT NOT NULL,
    authorization_subject_ref UUID NULL,
    delegation_ref UUID NULL,
    preview_id UUID NOT NULL REFERENCES merge_previews(preview_id) ON DELETE CASCADE,
    snapshot_item_id UUID NOT NULL REFERENCES remote_snapshot_items(snapshot_item_id),
    field_name TEXT NOT NULL,
    local_revision INTEGER NOT NULL CHECK(local_revision >= 0),
    choice TEXT NOT NULL CHECK(choice IN ('keep_local','use_remote','skip')),
    request_key TEXT NOT NULL,
    request_digest TEXT NOT NULL CHECK(char_length(request_digest) = 64),
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE(preview_id, snapshot_item_id, field_name, request_key),
    FOREIGN KEY(tenant_id, authorization_subject_ref) REFERENCES users(tenant_id, user_id)
);
CREATE INDEX merge_selections_preview ON merge_selections(preview_id, created_at);

CREATE TABLE merge_confirmations (
    confirmation_id UUID PRIMARY KEY,
    confirmation_digest TEXT NOT NULL UNIQUE CHECK(char_length(confirmation_digest) = 64),
    tenant_id TEXT NOT NULL,
    actor_principal_id TEXT NOT NULL,
    authorization_subject_ref UUID NOT NULL,
    delegation_key TEXT NOT NULL,
    preview_id UUID NOT NULL REFERENCES merge_previews(preview_id),
    selection_digest TEXT NOT NULL CHECK(char_length(selection_digest) = 64),
    operation_key TEXT NOT NULL CHECK(char_length(operation_key) BETWEEN 1 AND 128),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ NULL,
    consumed_by_operation_id UUID NULL,
    created_at TIMESTAMPTZ NOT NULL,
    FOREIGN KEY(tenant_id, authorization_subject_ref) REFERENCES users(tenant_id, user_id),
    UNIQUE(preview_id, selection_digest, operation_key)
);
CREATE INDEX merge_confirmations_preview ON merge_confirmations(preview_id, expires_at);

CREATE TABLE merge_operations (
    operation_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    actor_principal_id TEXT NOT NULL,
    authorization_subject_ref UUID NULL,
    authorization_subject_key TEXT NOT NULL,
    delegation_ref UUID NULL,
    delegation_key TEXT NOT NULL,
    preview_id UUID NOT NULL REFERENCES merge_previews(preview_id),
    confirmation_id UUID NOT NULL REFERENCES merge_confirmations(confirmation_id),
    request_key TEXT NOT NULL,
    request_digest TEXT NOT NULL CHECK(char_length(request_digest) = 64),
    status TEXT NOT NULL CHECK(status IN ('pending','completed','partial')),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    completed_at TIMESTAMPTZ NULL,
    UNIQUE(tenant_id, actor_principal_id, authorization_subject_key, delegation_key, request_key),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE INDEX merge_operations_owner ON merge_operations(tenant_id, owner_id, created_at DESC);

CREATE TABLE merge_item_receipts (
    item_receipt_id UUID PRIMARY KEY,
    operation_id UUID NOT NULL REFERENCES merge_operations(operation_id) ON DELETE CASCADE,
    snapshot_item_id UUID NOT NULL REFERENCES remote_snapshot_items(snapshot_item_id),
    media_id UUID NULL REFERENCES media_items(media_id),
    status TEXT NOT NULL CHECK(status IN ('pending','completed','failed')),
    decision_ids_json JSONB NOT NULL,
    result_revisions_json JSONB NOT NULL,
    error_code TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    completed_at TIMESTAMPTZ NULL,
    UNIQUE(operation_id, snapshot_item_id)
);
CREATE INDEX merge_item_receipts_operation ON merge_item_receipts(operation_id, status);

CREATE TABLE merge_decisions (
    decision_id UUID PRIMARY KEY,
    operation_id UUID NOT NULL REFERENCES merge_operations(operation_id) ON DELETE CASCADE,
    item_receipt_id UUID NOT NULL REFERENCES merge_item_receipts(item_receipt_id),
    binding_id UUID NOT NULL REFERENCES account_bindings(binding_id),
    snapshot_id UUID NOT NULL REFERENCES remote_snapshots(snapshot_id),
    snapshot_item_id UUID NOT NULL REFERENCES remote_snapshot_items(snapshot_item_id),
    media_id UUID NULL REFERENCES media_items(media_id),
    field_name TEXT NOT NULL,
    choice TEXT NOT NULL CHECK(choice IN ('keep_local','use_remote','skip')),
    local_record_type TEXT NULL CHECK(local_record_type IS NULL OR local_record_type IN ('library_item','progress_record','library_item_control')),
    local_record_id UUID NULL,
    local_revision_before INTEGER NOT NULL CHECK(local_revision_before >= 0),
    local_revision_after INTEGER NULL CHECK(local_revision_after >= 0),
    remote_value_json JSONB NULL,
    baseline_value_json JSONB NULL,
    override_value_json JSONB NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    UNIQUE(operation_id, snapshot_item_id, field_name)
);
CREATE INDEX merge_decisions_binding_media ON merge_decisions(binding_id, media_id, field_name, occurred_at DESC);
