-- Stateful short invite codes (NEKO-XXXX-XXXX) backed by keyed HMAC-SHA256 digests.
-- Plaintext short codes are never persisted. code_id shares the exact namespace
-- with trial_redemptions and revoked_invite_codes so single-code and batch-prefix
-- revocation work identically for both short codes and offline otk1 tokens.

CREATE TABLE trial_invite_codes (
    code_id TEXT PRIMARY KEY CHECK(length(code_id) BETWEEN 1 AND 128),
    batch_id TEXT NOT NULL CHECK(length(batch_id) BETWEEN 1 AND 120),
    code_hash TEXT NOT NULL UNIQUE CHECK(length(code_hash) = 64),
    model_profile TEXT NOT NULL CHECK(length(model_profile) BETWEEN 1 AND 128),
    budget_micro INTEGER NOT NULL CHECK(budget_micro > 0),
    expires_at TEXT NULL,
    created_at TEXT NOT NULL
) STRICT;

CREATE INDEX trial_invite_codes_batch ON trial_invite_codes(batch_id);
