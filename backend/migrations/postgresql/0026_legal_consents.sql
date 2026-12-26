-- RFC-59 / RFC-67 (U5) minimal cloud legal agreement consent record.
-- Stores only non-secret acceptance metadata bound to the local user_id.

CREATE TABLE legal_consents (
    consent_id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    terms_version TEXT NOT NULL CHECK(char_length(terms_version) BETWEEN 1 AND 64),
    privacy_version TEXT NOT NULL CHECK(char_length(privacy_version) BETWEEN 1 AND 64),
    accepted_at TIMESTAMPTZ NOT NULL,
    scene TEXT NOT NULL CHECK(scene IN ('register', 'login'))
);

CREATE INDEX idx_legal_consents_user_accepted ON legal_consents(user_id, accepted_at DESC);
