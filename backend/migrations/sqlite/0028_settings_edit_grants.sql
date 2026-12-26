-- RFC-67 (U2) / ADR-0051 metadata-only temporary settings edit grants.
-- Stores ONLY authorization metadata (no draft plaintext, no credentials).

CREATE TABLE settings_edit_grants (
    grant_id TEXT PRIMARY KEY CHECK(length(grant_id) = 36),
    tenant_id TEXT NOT NULL CHECK(length(tenant_id) BETWEEN 1 AND 128),
    owner_ref TEXT NOT NULL CHECK(length(owner_ref) = 36),
    session_id TEXT NOT NULL CHECK(length(session_id) BETWEEN 1 AND 128),
    card_id TEXT NOT NULL CHECK(length(card_id) BETWEEN 1 AND 128),
    draft_id TEXT NOT NULL CHECK(length(draft_id) BETWEEN 1 AND 128),
    target_id TEXT NOT NULL CHECK(length(target_id) BETWEEN 1 AND 128),
    allowed_fields_json TEXT NOT NULL CHECK(json_valid(allowed_fields_json)),
    base_revision TEXT NULL,
    draft_version INTEGER NOT NULL CHECK(draft_version >= 1),
    issued_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT NULL,
    consumed_at TEXT NULL,
    FOREIGN KEY(tenant_id, owner_ref) REFERENCES users(tenant_id, user_id) ON DELETE CASCADE
) STRICT;

CREATE INDEX idx_settings_edit_grants_scope
    ON settings_edit_grants(tenant_id, owner_ref, session_id, card_id);
