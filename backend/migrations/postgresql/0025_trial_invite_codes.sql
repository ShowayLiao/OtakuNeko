-- Stateful short invite codes (NEKO-XXXX-XXXX) backed by keyed HMAC-SHA256 digests.
-- Plaintext short codes are never persisted. code_id shares the exact namespace
-- with trial_redemptions and revoked_invite_codes so single-code and batch-prefix
-- revocation work identically for both short codes and offline otk1 tokens.

CREATE TABLE trial_invite_codes (
    code_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    model_profile TEXT NOT NULL,
    budget_micro BIGINT NOT NULL,
    expires_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT trial_invite_codes_pkey PRIMARY KEY (code_id),
    CONSTRAINT trial_invite_codes_hash_key UNIQUE (code_hash),
    CONSTRAINT trial_invite_codes_code_id_length CHECK(char_length(code_id) BETWEEN 1 AND 128),
    CONSTRAINT trial_invite_codes_batch_id_length CHECK(char_length(batch_id) BETWEEN 1 AND 120),
    CONSTRAINT trial_invite_codes_hash_length CHECK(char_length(code_hash) = 64),
    CONSTRAINT trial_invite_codes_profile_length CHECK(char_length(model_profile) BETWEEN 1 AND 128),
    CONSTRAINT trial_invite_codes_budget_positive CHECK(budget_micro > 0)
);

CREATE INDEX trial_invite_codes_batch ON trial_invite_codes(batch_id);
