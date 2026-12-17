CREATE TABLE account_bindings (
    binding_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    provider TEXT NOT NULL,
    external_account_id TEXT NULL,
    credential_ref TEXT NULL,
    granted_scopes_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    pull_fields_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    authorization_state_ref TEXT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','active','revoked','expired')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ NULL,
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE UNIQUE INDEX account_bindings_active_account ON account_bindings(tenant_id, owner_id, provider, external_account_id) WHERE external_account_id IS NOT NULL AND status = 'active';
CREATE INDEX account_bindings_owner ON account_bindings(tenant_id, owner_id, status);

CREATE TABLE external_collection_items (
    mirror_id UUID PRIMARY KEY,
    binding_id UUID NOT NULL REFERENCES account_bindings(binding_id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    external_id TEXT NOT NULL,
    resolved_media_id UUID NULL REFERENCES media_items(media_id),
    resolution_status TEXT NOT NULL CHECK(resolution_status IN ('resolved','unresolved','ignored')),
    remote_state_json JSONB NOT NULL,
    remote_version TEXT NULL,
    remote_updated_at TIMESTAMPTZ NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    mirror_status TEXT NOT NULL CHECK(mirror_status IN ('present','absent_unconfirmed','remote_deleted','stale')),
    UNIQUE(binding_id, provider, entity_type, external_id)
);
CREATE INDEX external_collection_mirror_binding ON external_collection_items(binding_id, mirror_status);

CREATE TABLE sync_baselines (
    baseline_id UUID PRIMARY KEY,
    binding_id UUID NOT NULL REFERENCES account_bindings(binding_id) ON DELETE CASCADE,
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    field_name TEXT NOT NULL,
    local_record_type TEXT NOT NULL CHECK(local_record_type IN ('library_item','progress_record')),
    local_record_id TEXT NOT NULL,
    local_revision INTEGER NOT NULL CHECK(local_revision >= 1),
    remote_value_json JSONB NOT NULL,
    remote_version TEXT NULL,
    confirmed_at TIMESTAMPTZ NOT NULL,
    UNIQUE(binding_id, media_id, field_name)
);

CREATE TABLE sync_conflicts (
    conflict_id UUID PRIMARY KEY,
    binding_id UUID NOT NULL REFERENCES account_bindings(binding_id) ON DELETE CASCADE,
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    field_name TEXT NOT NULL,
    local_record_type TEXT NOT NULL CHECK(local_record_type IN ('library_item','progress_record')),
    local_record_id TEXT NOT NULL,
    local_value_json JSONB NOT NULL,
    remote_value_json JSONB NOT NULL,
    base_value_json JSONB NULL,
    status TEXT NOT NULL CHECK(status IN ('open','resolved_local','resolved_remote','resolved_manual','dismissed')),
    resolution_json JSONB NULL,
    created_at TIMESTAMPTZ NOT NULL,
    resolved_at TIMESTAMPTZ NULL
);
CREATE UNIQUE INDEX sync_conflicts_one_open ON sync_conflicts(binding_id, media_id, field_name) WHERE status = 'open';
CREATE INDEX sync_conflicts_binding ON sync_conflicts(binding_id, status);

CREATE TABLE sync_operations (
    operation_id UUID PRIMARY KEY,
    binding_id UUID NOT NULL REFERENCES account_bindings(binding_id) ON DELETE CASCADE,
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    action TEXT NOT NULL,
    op_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    field_patches_json JSONB NOT NULL,
    expected_baseline_json JSONB NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','delivered','succeeded','failed','unknown','cancelled')),
    attempt INTEGER NOT NULL DEFAULT 1 CHECK(attempt >= 1),
    provider_operation_id TEXT NULL,
    result_json JSONB NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE(binding_id, op_key)
);
CREATE INDEX sync_operations_binding ON sync_operations(binding_id, status);
