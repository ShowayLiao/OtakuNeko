CREATE TABLE users (
    user_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    display_name TEXT NOT NULL CHECK(char_length(display_name) BETWEEN 1 AND 128),
    status TEXT NOT NULL CHECK(status IN ('active','disabled')),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE(tenant_id, user_id)
);
CREATE TABLE local_owner_setup (
    singleton SMALLINT PRIMARY KEY CHECK(singleton = 1),
    tenant_id TEXT NOT NULL,
    user_id UUID NOT NULL UNIQUE,
    completed_at TIMESTAMPTZ NOT NULL,
    FOREIGN KEY(tenant_id, user_id) REFERENCES users(tenant_id, user_id)
);
CREATE TABLE external_identities (
    identity_id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    issuer TEXT NOT NULL CHECK(length(issuer) > 0),
    stable_subject TEXT NOT NULL CHECK(length(stable_subject) > 0),
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE(issuer, stable_subject)
);
CREATE TABLE auth_sessions (
    session_id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(user_id),
    token_digest TEXT NOT NULL UNIQUE CHECK(length(token_digest) = 64),
    auth_method TEXT NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ NULL,
    last_seen_at TIMESTAMPTZ NULL
);
CREATE INDEX auth_sessions_user ON auth_sessions(user_id, revoked_at);
CREATE TABLE delegation_grants (
    delegation_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    delegate_principal_id TEXT NOT NULL,
    scopes_json JSONB NOT NULL,
    authorization_source TEXT NOT NULL CHECK(char_length(authorization_source) BETWEEN 1 AND 128),
    audit_id UUID NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL,
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE INDEX delegation_grants_actor ON delegation_grants(tenant_id, delegate_principal_id, revoked_at);
CREATE TABLE user_profiles (
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    display_name TEXT NOT NULL CHECK(char_length(display_name) BETWEEN 1 AND 128),
    locale TEXT NULL,
    timezone TEXT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    updated_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY(tenant_id, owner_id),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE TABLE provider_profile_snapshots (
    snapshot_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    provider TEXT NOT NULL,
    external_account_id TEXT NOT NULL,
    profile_json JSONB NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    source_version TEXT NULL,
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE TABLE user_settings (
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    setting_key TEXT NOT NULL,
    value_json JSONB NOT NULL,
    schema_version TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY(tenant_id, owner_id, setting_key),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE TABLE media_types(code TEXT PRIMARY KEY, description TEXT NOT NULL);
CREATE TABLE entity_kinds(code TEXT PRIMARY KEY, description TEXT NOT NULL);
CREATE TABLE relation_types(code TEXT PRIMARY KEY, description TEXT NOT NULL, acyclic BOOLEAN NOT NULL);
CREATE TABLE relation_type_rules(
    relation_type TEXT NOT NULL REFERENCES relation_types(code),
    source_kind TEXT NOT NULL REFERENCES entity_kinds(code),
    target_kind TEXT NOT NULL REFERENCES entity_kinds(code),
    PRIMARY KEY(relation_type,source_kind,target_kind)
);
CREATE TABLE progress_kinds(code TEXT PRIMARY KEY, payload_version INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN ('active','reserved')));
INSERT INTO media_types VALUES ('anime','Anime'),('manga','Manga'),('movie','Movie'),('tv','TV'),('book','Book'),('game','Game'),('music','Music'),('other','Other');
INSERT INTO entity_kinds VALUES ('work','Work'),('series','Series'),('season','Season'),('episode','Episode'),('edition','Edition'),('volume','Volume'),('chapter','Chapter'),('track','Track');
INSERT INTO relation_types VALUES ('contains','Contains',FALSE),('edition_of','Edition of',TRUE),('adaptation_of','Adaptation of',TRUE),('sequel_of','Sequel of',TRUE),('prequel_of','Prequel of',TRUE),('side_story_of','Side story of',TRUE),('alternative_version_of','Alternative version of',TRUE);
INSERT INTO relation_type_rules VALUES ('contains','series','season'),('contains','season','episode'),('contains','work','volume'),('contains','volume','chapter'),('contains','work','chapter'),('edition_of','edition','work'),('adaptation_of','work','work'),('adaptation_of','series','work'),('sequel_of','work','work'),('sequel_of','series','series'),('prequel_of','work','work'),('prequel_of','series','series'),('side_story_of','work','work'),('side_story_of','series','series'),('alternative_version_of','work','work'),('alternative_version_of','edition','edition');
INSERT INTO progress_kinds VALUES ('episodic',1,'active'),('completion',1,'active'),('reading',1,'active'),('playback',1,'reserved'),('duration',1,'reserved'),('custom',1,'reserved');
CREATE TABLE media_items (
    media_id UUID PRIMARY KEY,
    media_type TEXT NOT NULL REFERENCES media_types(code),
    entity_kind TEXT NOT NULL REFERENCES entity_kinds(code),
    visibility TEXT NOT NULL CHECK(visibility IN ('public','private')),
    tenant_id TEXT NULL,
    owner_id UUID NULL,
    canonical_title TEXT NOT NULL CHECK(char_length(canonical_title) BETWEEN 1 AND 512),
    lifecycle TEXT NOT NULL DEFAULT 'active' CHECK(lifecycle IN ('active','merged')),
    merged_into_media_id UUID NULL REFERENCES media_items(media_id),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    CHECK((visibility='public' AND tenant_id IS NULL AND owner_id IS NULL) OR (visibility='private' AND tenant_id IS NOT NULL AND owner_id IS NOT NULL)),
    CHECK((lifecycle='active' AND merged_into_media_id IS NULL) OR (lifecycle='merged' AND merged_into_media_id IS NOT NULL AND merged_into_media_id <> media_id)),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE TABLE media_relations (
    relation_id UUID PRIMARY KEY,
    relation_type TEXT NOT NULL REFERENCES relation_types(code),
    source_media_id UUID NOT NULL REFERENCES media_items(media_id),
    target_media_id UUID NOT NULL REFERENCES media_items(media_id),
    ordinal INTEGER NULL,
    source TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE(relation_type, source_media_id, target_media_id),
    CHECK(source_media_id <> target_media_id)
);
CREATE INDEX media_relations_source ON media_relations(relation_type, source_media_id);
CREATE TABLE library_items (
    library_item_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    status TEXT NOT NULL CHECK(status IN ('planned','in_progress','completed','on_hold','dropped')),
    rating INTEGER NULL CHECK(rating BETWEEN 0 AND 10),
    notes TEXT NULL CHECK(char_length(notes) <= 16384),
    source TEXT NOT NULL CHECK(source IN ('local','import','agent')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE(tenant_id, owner_id, media_id),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE INDEX library_items_owner_status ON library_items(tenant_id, owner_id, status);
CREATE TABLE library_tags (
    tag_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    name TEXT NOT NULL CHECK(char_length(name) BETWEEN 1 AND 64),
    normalized_name TEXT NOT NULL CHECK(char_length(normalized_name) BETWEEN 1 AND 256),
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE(tenant_id, owner_id, normalized_name),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE TABLE library_item_tags (
    library_item_id UUID NOT NULL REFERENCES library_items(library_item_id) ON DELETE CASCADE,
    tag_id UUID NOT NULL REFERENCES library_tags(tag_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL DEFAULT 0 CHECK(ordinal >= 0),
    PRIMARY KEY(library_item_id, tag_id)
);
CREATE TABLE progress_records (
    progress_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    kind TEXT NOT NULL REFERENCES progress_kinds(code),
    unit_kind TEXT NOT NULL DEFAULT '',
    payload_version INTEGER NOT NULL DEFAULT 1,
    payload_json JSONB NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    last_source TEXT NOT NULL CHECK(last_source IN ('local','import','agent','sync')),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE(tenant_id, owner_id, media_id, kind, unit_kind),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE TABLE progress_unit_states (
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    unit_kind TEXT NOT NULL CHECK(unit_kind IN ('episode','volume','chapter')),
    unit_media_id UUID NOT NULL REFERENCES media_items(media_id),
    state TEXT NOT NULL CHECK(state IN ('watched','read','played','skipped')),
    position_json JSONB NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY(tenant_id, owner_id, media_id, unit_kind, unit_media_id),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE INDEX progress_unit_states_owner_media ON progress_unit_states(tenant_id, owner_id, media_id);
CREATE TABLE media_plans (
    plan_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    plan_kind TEXT NOT NULL CHECK(char_length(plan_kind) BETWEEN 1 AND 64),
    plan_payload_json JSONB NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('planned','active','on_hold','completed','cancelled')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE TABLE calendar_entries (
    entry_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    media_id UUID NULL REFERENCES media_items(media_id),
    media_plan_id UUID NULL REFERENCES media_plans(plan_id) ON DELETE SET NULL,
    event_kind TEXT NOT NULL CHECK(event_kind IN ('user_event','agent_proposal','agent_confirmed')),
    title TEXT NULL,
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ NULL,
    timezone TEXT NOT NULL,
    recurrence_rule TEXT NULL,
    status TEXT NOT NULL CHECK(status IN ('proposed','confirmed','cancelled')),
    proposal_ref TEXT NULL,
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    confirmed_at TIMESTAMPTZ NULL,
    CHECK((event_kind='user_event' AND title IS NOT NULL AND status IN ('confirmed','cancelled') AND confirmed_at IS NOT NULL) OR (event_kind='agent_proposal' AND status IN ('proposed','cancelled') AND confirmed_at IS NULL) OR (event_kind='agent_confirmed' AND status IN ('confirmed','cancelled') AND confirmed_at IS NOT NULL)),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE INDEX calendar_entries_owner_start ON calendar_entries(tenant_id, owner_id, starts_at);
CREATE TABLE consumption_activities (
    activity_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_id UUID NOT NULL,
    media_id UUID NOT NULL REFERENCES media_items(media_id),
    activity_kind TEXT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    quantity DOUBLE PRECISION NULL CHECK(quantity IS NULL OR quantity >= 0),
    unit TEXT NULL,
    source TEXT NOT NULL CHECK(source IN ('local','import','agent','sync')),
    request_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE(tenant_id, owner_id, request_key),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
);
CREATE TABLE idempotency_records (
    record_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    actor_principal_id TEXT NOT NULL,
    authorization_subject_ref TEXT NULL,
    authorization_subject_key TEXT NOT NULL,
    delegation_ref TEXT NULL,
    delegation_key TEXT NOT NULL,
    owner_id UUID NULL,
    action TEXT NOT NULL,
    request_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('in_progress','completed')),
    result_json JSONB NULL,
    created_at TIMESTAMPTZ NOT NULL,
    completed_at TIMESTAMPTZ NULL,
    UNIQUE(tenant_id, actor_principal_id, authorization_subject_key, delegation_key, action, request_key)
);
