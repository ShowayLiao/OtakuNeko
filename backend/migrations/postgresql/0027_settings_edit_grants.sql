-- RFC-67 (U2) / ADR-0051 metadata-only temporary settings edit grants.
-- Stores ONLY authorization metadata (no draft plaintext, no credentials).

CREATE TABLE settings_edit_grants (
    grant_id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL CHECK(char_length(tenant_id) BETWEEN 1 AND 128),
    owner_ref UUID NOT NULL,
    session_id TEXT NOT NULL CHECK(char_length(session_id) BETWEEN 1 AND 128),
    card_id TEXT NOT NULL CHECK(char_length(card_id) BETWEEN 1 AND 128),
    draft_id TEXT NOT NULL CHECK(char_length(draft_id) BETWEEN 1 AND 128),
    target_id TEXT NOT NULL CHECK(char_length(target_id) BETWEEN 1 AND 128),
    allowed_fields_json JSONB NOT NULL,
    base_revision TEXT NULL,
    draft_version INTEGER NOT NULL CHECK(draft_version >= 1),
    issued_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ NULL,
    consumed_at TIMESTAMPTZ NULL,
    FOREIGN KEY(tenant_id, owner_ref) REFERENCES users(tenant_id, user_id) ON DELETE CASCADE
);

CREATE INDEX idx_settings_edit_grants_scope
    ON settings_edit_grants(tenant_id, owner_ref, session_id, card_id);
