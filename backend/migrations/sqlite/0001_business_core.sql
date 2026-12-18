CREATE TABLE users (
    user_id TEXT PRIMARY KEY CHECK(length(user_id) = 36),
    tenant_id TEXT NOT NULL,
    display_name TEXT NOT NULL CHECK(length(display_name) BETWEEN 1 AND 128),
    status TEXT NOT NULL CHECK(status IN ('active','disabled')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(tenant_id, user_id)
) STRICT;
CREATE TABLE local_owner_setup (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL UNIQUE,
    completed_at TEXT NOT NULL,
    FOREIGN KEY(tenant_id, user_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE TABLE external_identities (
    identity_id TEXT PRIMARY KEY CHECK(length(identity_id) = 36),
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    issuer TEXT NOT NULL CHECK(length(issuer) > 0),
    stable_subject TEXT NOT NULL CHECK(length(stable_subject) > 0),
    created_at TEXT NOT NULL,
    UNIQUE(issuer, stable_subject)
) STRICT;
CREATE TABLE auth_sessions (
    session_id TEXT PRIMARY KEY CHECK(length(session_id) = 36),
    user_id TEXT NOT NULL REFERENCES users(user_id),
    token_digest TEXT NOT NULL UNIQUE CHECK(length(token_digest) = 64),
    auth_method TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT NULL,
    last_seen_at TEXT NULL
) STRICT;
CREATE INDEX auth_sessions_user ON auth_sessions(user_id, revoked_at);
CREATE TABLE delegation_grants (
    delegation_id TEXT PRIMARY KEY CHECK(length(delegation_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    delegate_principal_id TEXT NOT NULL,
    scopes_json TEXT NOT NULL CHECK(json_valid(scopes_json)),
    authorization_source TEXT NOT NULL CHECK(length(authorization_source) BETWEEN 1 AND 128),
    audit_id TEXT NOT NULL UNIQUE CHECK(length(audit_id) = 36),
    expires_at TEXT NOT NULL,
    revoked_at TEXT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE INDEX delegation_grants_actor ON delegation_grants(tenant_id, delegate_principal_id, revoked_at);
CREATE TABLE user_profiles (
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    display_name TEXT NOT NULL CHECK(length(display_name) BETWEEN 1 AND 128),
    locale TEXT NULL,
    timezone TEXT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, owner_id),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE TABLE provider_profile_snapshots (
    snapshot_id TEXT PRIMARY KEY CHECK(length(snapshot_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    external_account_id TEXT NOT NULL,
    profile_json TEXT NOT NULL CHECK(json_valid(profile_json)),
    observed_at TEXT NOT NULL,
    source_version TEXT NULL,
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE TABLE user_settings (
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    setting_key TEXT NOT NULL,
    value_json TEXT NOT NULL CHECK(json_valid(value_json)),
    schema_version TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, owner_id, setting_key),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE TABLE media_types(code TEXT PRIMARY KEY, description TEXT NOT NULL) STRICT;
CREATE TABLE entity_kinds(code TEXT PRIMARY KEY, description TEXT NOT NULL) STRICT;
CREATE TABLE relation_types(code TEXT PRIMARY KEY, description TEXT NOT NULL, acyclic INTEGER NOT NULL CHECK(acyclic IN (0,1))) STRICT;
CREATE TABLE relation_type_rules(
    relation_type TEXT NOT NULL REFERENCES relation_types(code),
    source_kind TEXT NOT NULL REFERENCES entity_kinds(code),
    target_kind TEXT NOT NULL REFERENCES entity_kinds(code),
    PRIMARY KEY(relation_type,source_kind,target_kind)
) STRICT;
CREATE TABLE progress_kinds(code TEXT PRIMARY KEY, payload_version INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN ('active','reserved'))) STRICT;
INSERT INTO media_types VALUES ('anime','Anime'),('manga','Manga'),('movie','Movie'),('tv','TV'),('book','Book'),('game','Game'),('music','Music'),('other','Other');
INSERT INTO entity_kinds VALUES ('work','Work'),('series','Series'),('season','Season'),('episode','Episode'),('edition','Edition'),('volume','Volume'),('chapter','Chapter'),('track','Track');
INSERT INTO relation_types VALUES ('contains','Contains',0),('edition_of','Edition of',1),('adaptation_of','Adaptation of',1),('sequel_of','Sequel of',1),('prequel_of','Prequel of',1),('side_story_of','Side story of',1),('alternative_version_of','Alternative version of',1);
INSERT INTO relation_type_rules VALUES ('contains','series','season'),('contains','season','episode'),('contains','work','volume'),('contains','volume','chapter'),('contains','work','chapter'),('edition_of','edition','work'),('adaptation_of','work','work'),('adaptation_of','series','work'),('sequel_of','work','work'),('sequel_of','series','series'),('prequel_of','work','work'),('prequel_of','series','series'),('side_story_of','work','work'),('side_story_of','series','series'),('alternative_version_of','work','work'),('alternative_version_of','edition','edition');
INSERT INTO progress_kinds VALUES ('episodic',1,'active'),('completion',1,'active'),('reading',1,'active'),('playback',1,'reserved'),('duration',1,'reserved'),('custom',1,'reserved');
CREATE TABLE media_items (
    media_id TEXT PRIMARY KEY CHECK(length(media_id) = 36),
    media_type TEXT NOT NULL REFERENCES media_types(code),
    entity_kind TEXT NOT NULL REFERENCES entity_kinds(code),
    visibility TEXT NOT NULL CHECK(visibility IN ('public','private')),
    tenant_id TEXT NULL,
    owner_id TEXT NULL,
    canonical_title TEXT NOT NULL CHECK(length(canonical_title) BETWEEN 1 AND 512),
    lifecycle TEXT NOT NULL DEFAULT 'active' CHECK(lifecycle IN ('active','merged')),
    merged_into_media_id TEXT NULL REFERENCES media_items(media_id),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK((visibility='public' AND tenant_id IS NULL AND owner_id IS NULL) OR (visibility='private' AND tenant_id IS NOT NULL AND owner_id IS NOT NULL)),
    CHECK((lifecycle='active' AND merged_into_media_id IS NULL) OR (lifecycle='merged' AND merged_into_media_id IS NOT NULL AND merged_into_media_id <> media_id)),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE TABLE media_relations (
    relation_id TEXT PRIMARY KEY CHECK(length(relation_id) = 36),
    relation_type TEXT NOT NULL REFERENCES relation_types(code),
    source_media_id TEXT NOT NULL REFERENCES media_items(media_id),
    target_media_id TEXT NOT NULL REFERENCES media_items(media_id),
    ordinal INTEGER NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(relation_type, source_media_id, target_media_id),
    CHECK(source_media_id <> target_media_id)
) STRICT;
CREATE INDEX media_relations_source ON media_relations(relation_type, source_media_id);
CREATE TABLE library_items (
    library_item_id TEXT PRIMARY KEY CHECK(length(library_item_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    status TEXT NOT NULL CHECK(status IN ('planned','in_progress','completed','on_hold','dropped')),
    rating INTEGER NULL CHECK(rating BETWEEN 0 AND 10),
    notes TEXT NULL CHECK(length(notes) <= 16384),
    source TEXT NOT NULL CHECK(source IN ('local','import','agent')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(tenant_id, owner_id, media_id),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE INDEX library_items_owner_status ON library_items(tenant_id, owner_id, status);
CREATE TABLE library_tags (
    tag_id TEXT PRIMARY KEY CHECK(length(tag_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 64),
    normalized_name TEXT NOT NULL CHECK(length(normalized_name) BETWEEN 1 AND 256),
    created_at TEXT NOT NULL,
    UNIQUE(tenant_id, owner_id, normalized_name),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE TABLE library_item_tags (
    library_item_id TEXT NOT NULL REFERENCES library_items(library_item_id) ON DELETE CASCADE,
    tag_id TEXT NOT NULL REFERENCES library_tags(tag_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL DEFAULT 0 CHECK(ordinal >= 0),
    PRIMARY KEY(library_item_id, tag_id)
) STRICT;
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
    last_source TEXT NOT NULL CHECK(last_source IN ('local','import','agent','sync')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(tenant_id, owner_id, media_id, kind, unit_kind),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE TABLE progress_unit_states (
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    unit_kind TEXT NOT NULL CHECK(unit_kind IN ('episode','volume','chapter')),
    unit_media_id TEXT NOT NULL REFERENCES media_items(media_id),
    state TEXT NOT NULL CHECK(state IN ('watched','read','played','skipped')),
    position_json TEXT NULL CHECK(position_json IS NULL OR json_valid(position_json)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, owner_id, media_id, unit_kind, unit_media_id),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE INDEX progress_unit_states_owner_media ON progress_unit_states(tenant_id, owner_id, media_id);
CREATE TABLE media_plans (
    plan_id TEXT PRIMARY KEY CHECK(length(plan_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    plan_kind TEXT NOT NULL CHECK(length(plan_kind) BETWEEN 1 AND 64),
    plan_payload_json TEXT NOT NULL CHECK(json_valid(plan_payload_json)),
    status TEXT NOT NULL CHECK(status IN ('planned','active','on_hold','completed','cancelled')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE TABLE calendar_entries (
    entry_id TEXT PRIMARY KEY CHECK(length(entry_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    media_id TEXT NULL REFERENCES media_items(media_id),
    media_plan_id TEXT NULL REFERENCES media_plans(plan_id) ON DELETE SET NULL,
    event_kind TEXT NOT NULL CHECK(event_kind IN ('user_event','agent_proposal','agent_confirmed')),
    title TEXT NULL,
    starts_at TEXT NOT NULL,
    ends_at TEXT NULL,
    timezone TEXT NOT NULL,
    recurrence_rule TEXT NULL,
    status TEXT NOT NULL CHECK(status IN ('proposed','confirmed','cancelled')),
    proposal_ref TEXT NULL,
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    confirmed_at TEXT NULL,
    CHECK((event_kind='user_event' AND title IS NOT NULL AND status IN ('confirmed','cancelled') AND confirmed_at IS NOT NULL) OR (event_kind='agent_proposal' AND status IN ('proposed','cancelled') AND confirmed_at IS NULL) OR (event_kind='agent_confirmed' AND status IN ('confirmed','cancelled') AND confirmed_at IS NOT NULL)),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE INDEX calendar_entries_owner_start ON calendar_entries(tenant_id, owner_id, starts_at);
CREATE TABLE consumption_activities (
    activity_id TEXT PRIMARY KEY CHECK(length(activity_id) = 36),
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    media_id TEXT NOT NULL REFERENCES media_items(media_id),
    activity_kind TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    quantity REAL NULL CHECK(quantity IS NULL OR quantity >= 0),
    unit TEXT NULL,
    source TEXT NOT NULL CHECK(source IN ('local','import','agent','sync')),
    request_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(tenant_id, owner_id, request_key),
    FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, user_id)
) STRICT;
CREATE TABLE idempotency_records (
    record_id TEXT PRIMARY KEY CHECK(length(record_id) = 36),
    tenant_id TEXT NOT NULL,
    actor_principal_id TEXT NOT NULL,
    authorization_subject_ref TEXT NULL,
    authorization_subject_key TEXT NOT NULL,
    delegation_ref TEXT NULL,
    delegation_key TEXT NOT NULL,
    owner_id TEXT NULL,
    action TEXT NOT NULL,
    request_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('in_progress','completed')),
    result_json TEXT NULL CHECK(result_json IS NULL OR json_valid(result_json)),
    created_at TEXT NOT NULL,
    completed_at TEXT NULL,
    UNIQUE(tenant_id, actor_principal_id, authorization_subject_key, delegation_key, action, request_key)
) STRICT;
