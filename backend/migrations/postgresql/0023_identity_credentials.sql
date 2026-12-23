-- RFC-01 password identity credentials and sliding/absolute session expiry.
-- Recovery codes and passwords are stored only as hashes.

CREATE TABLE password_credentials (
    credential_id UUID PRIMARY KEY,
    user_id UUID NOT NULL UNIQUE REFERENCES users(user_id) ON DELETE CASCADE,
    username TEXT NOT NULL CHECK(char_length(username) BETWEEN 3 AND 32),
    normalized_username TEXT NOT NULL UNIQUE CHECK(
        char_length(normalized_username) BETWEEN 3 AND 32
    ),
    password_hash TEXT NOT NULL CHECK(char_length(password_hash) BETWEEN 1 AND 512),
    recovery_code_hash TEXT NULL CHECK(
        recovery_code_hash IS NULL OR char_length(recovery_code_hash) BETWEEN 1 AND 512
    ),
    failed_attempts INTEGER NOT NULL DEFAULT 0 CHECK(failed_attempts >= 0),
    locked_until TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

ALTER TABLE auth_sessions ADD COLUMN absolute_expires_at TIMESTAMPTZ NULL;
UPDATE auth_sessions SET absolute_expires_at = expires_at WHERE absolute_expires_at IS NULL;
