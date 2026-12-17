-- External account credentials (OAuth tokens for bound external accounts).
-- Ciphertext is AES-256-GCM. The key lives outside the database and the
-- value is only ever decrypted inside the business service layer.

CREATE TABLE account_credentials (
    credential_id TEXT PRIMARY KEY CHECK(length(credential_id) BETWEEN 1 AND 64),
    ciphertext TEXT NOT NULL CHECK(length(ciphertext) BETWEEN 1 AND 65536),
    key_version TEXT NOT NULL CHECK(length(key_version) = 8),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;